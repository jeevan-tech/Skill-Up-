"""SQL lab: read-only, sandboxed SQLite. Grades result correctness and index use.

Safety layers: single SELECT/WITH statement only, a SQLite authorizer that denies every
action except reads, a progress-handler time limit, and a fresh in-memory database per run.
"""
import sqlite3
import time

from .errors import ApiError

MAX_QUERY_CHARS = 4000
MAX_ROWS = 500
TIME_LIMIT_SECONDS = 2.0

SEED_SQL = """
CREATE TABLE users (id INTEGER PRIMARY KEY, country TEXT NOT NULL);
CREATE TABLE orders (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id),
    amount_cents INTEGER NOT NULL,
    status TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE ledger_entries (
    id INTEGER PRIMARY KEY,
    order_id INTEGER NOT NULL REFERENCES orders(id),
    debit_cents INTEGER NOT NULL DEFAULT 0,
    credit_cents INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX idx_orders_status ON orders(status);
CREATE INDEX idx_ledger_order ON ledger_entries(order_id);
"""

CHALLENGES = [
    {
        "id": "paid-revenue-by-country",
        "title": "Paid revenue per country in 2026",
        "prompt": "Return country and total paid revenue in cents (column revenue_cents) for orders with status 'paid' created in 2026. Sort by country.",
        "reference": (
            "SELECT u.country, SUM(o.amount_cents) AS revenue_cents FROM orders o "
            "JOIN users u ON u.id = o.user_id WHERE o.status = 'paid' AND o.created_at LIKE '2026-%' "
            "GROUP BY u.country ORDER BY u.country"
        ),
        "index_names": ["idx_orders_status"],
        "concept": "Join, filter on an indexed column, aggregate, group",
    },
    {
        "id": "orders-without-ledger",
        "title": "Orders with no ledger entry",
        "prompt": "Return the number of orders that have no matching row in ledger_entries. Name the single column count_unposted.",
        "reference": (
            "SELECT COUNT(*) AS count_unposted FROM orders o WHERE NOT EXISTS "
            "(SELECT 1 FROM ledger_entries l WHERE l.order_id = o.id)"
        ),
        "index_names": ["idx_ledger_order"],
        "concept": "Anti-join with NOT EXISTS, index on the foreign key",
    },
]
_CHALLENGE_BY_ID = {c["id"]: c for c in CHALLENGES}


def _seed(conn: sqlite3.Connection) -> None:
    conn.executescript(SEED_SQL)
    countries = ["US", "IN", "DE", "BR"]
    conn.executemany("INSERT INTO users (id, country) VALUES (?, ?)",
                     [(i, countries[(i - 1) % 4]) for i in range(1, 41)])
    orders = []
    for j in range(1, 201):
        user_id = (j * 7) % 40 + 1
        amount = (j * 37) % 9000 + 100
        status = ["paid", "refunded", "pending"][j % 3]
        created = f"2026-{(j % 12) + 1:02d}-{(j % 27) + 1:02d}" if j % 5 else f"2025-{(j % 12) + 1:02d}-15"
        orders.append((j, user_id, amount, status, created))
    conn.executemany("INSERT INTO orders (id, user_id, amount_cents, status, created_at) VALUES (?, ?, ?, ?, ?)", orders)
    ledger = [(k, k, 0, o[2]) for k, o in enumerate(orders, start=1) if o[0] % 4 != 0]
    conn.executemany("INSERT INTO ledger_entries (id, order_id, debit_cents, credit_cents) VALUES (?, ?, ?, ?)", ledger)
    conn.commit()


def _fresh_db() -> sqlite3.Connection:
    conn = sqlite3.connect(":memory:", check_same_thread=False)
    _seed(conn)
    return conn


_ALLOWED_ACTIONS = {
    getattr(sqlite3, name)
    for name in ("SQLITE_SELECT", "SQLITE_READ", "SQLITE_FUNCTION", "SQLITE_RECURSIVE")
    if hasattr(sqlite3, name)
}


def _authorizer(action, *_args):
    return sqlite3.SQLITE_OK if action in _ALLOWED_ACTIONS else sqlite3.SQLITE_DENY


def validate_query(query: str) -> str:
    if not isinstance(query, str) or not query.strip():
        raise ApiError(400, "Write a SELECT query first.")
    if len(query) > MAX_QUERY_CHARS:
        raise ApiError(413, "Query is too long.")
    cleaned = query.strip().rstrip(";").strip()
    if ";" in cleaned:
        raise ApiError(400, "Submit one statement at a time.")
    if not cleaned.lower().startswith(("select", "with")):
        raise ApiError(400, "Only read queries (SELECT or WITH) are allowed in the lab.")
    return cleaned


def _run(conn, sql: str, deadline: float):
    conn.set_progress_handler(lambda: 1 if time.monotonic() > deadline else 0, 10_000)
    cur = conn.execute(sql)
    rows = cur.fetchmany(MAX_ROWS)
    columns = [d[0] for d in cur.description] if cur.description else []
    return columns, rows


def run_challenge(challenge_id: str, query: str) -> dict:
    challenge = _CHALLENGE_BY_ID.get(challenge_id)
    if challenge is None:
        raise ApiError(404, "Unknown challenge.")
    cleaned = validate_query(query)

    conn = _fresh_db()
    try:
        conn.set_authorizer(None)
        ref_cols, ref_rows = _run(conn, challenge["reference"], time.monotonic() + 5)
        conn.set_authorizer(_authorizer)
        deadline = time.monotonic() + TIME_LIMIT_SECONDS
        try:
            cols, rows = _run(conn, cleaned, deadline)
            plan = [r[3] for r in conn.execute("EXPLAIN QUERY PLAN " + cleaned).fetchall()]
        except sqlite3.DatabaseError as exc:
            message = str(exc)
            if "not authorized" in message:
                message = "That statement touches something the lab does not allow. Use only SELECT over the given tables."
            elif "interrupted" in message:
                message = f"Query ran longer than {TIME_LIMIT_SECONDS:.0f} seconds. Simplify the joins or filters."
            return {"correct": False, "score": 0, "error": message, "plan": [], "uses_index": False}
    finally:
        conn.close()

    # Column names may differ; compare the shape and the values.
    same_shape = len(cols) == len(ref_cols) and len(rows) == len(ref_rows)
    correct = same_shape and sorted(map(tuple, rows), key=repr) == sorted(map(tuple, ref_rows), key=repr)
    uses_index = any(name in " ".join(plan) for name in challenge["index_names"])
    score = 0
    if correct:
        score = 80 + (20 if uses_index else 0)
    return {
        "correct": correct,
        "score": score,
        "error": None,
        "columns": cols,
        "rows": [list(r) for r in rows[:5]],
        "row_count": len(rows),
        "expected_row_count": len(ref_rows),
        "plan": plan,
        "uses_index": uses_index,
        "tip": (
            "Correct and index-efficient." if correct and uses_index
            else "Correct. Filter or join on the indexed column so the planner uses the index." if correct
            else "Not yet. Check join keys, filters, and grouping against the prompt."
        ),
    }


def public_challenges() -> list[dict]:
    return [{"id": c["id"], "title": c["title"], "prompt": c["prompt"], "concept": c["concept"]} for c in CHALLENGES]
