import json

from apexhire import interview, sql_lab
from apexhire.db import connect
from apexhire.errors import ApiError
from apexhire.growth import build_roadmap, passport_eligibility, set_progress
from apexhire.profile import AXES
from tests.conftest import call

import pytest

PAID_2026 = (
    "SELECT u.country, SUM(o.amount_cents) AS revenue_cents FROM orders o "
    "JOIN users u ON u.id = o.user_id WHERE o.status = 'paid' AND o.created_at LIKE '2026-%' "
    "GROUP BY u.country ORDER BY u.country"
)


def test_sql_correct_answer_with_index_scores_100():
    result = sql_lab.run_challenge("paid-revenue-by-country", PAID_2026)
    assert result["correct"] is True
    assert result["uses_index"] is True, result["plan"]
    assert result["score"] == 100


def test_sql_correct_but_unindexed_scores_80():
    # Wrapping the column in an expression stops the planner using idx_orders_status.
    query = PAID_2026.replace("o.status = 'paid'", "(o.status || '') = 'paid'")
    result = sql_lab.run_challenge("paid-revenue-by-country", query)
    assert result["correct"] is True
    assert result["uses_index"] is False, result["plan"]
    assert result["score"] == 80


def test_sql_wrong_answer_is_marked_incorrect():
    result = sql_lab.run_challenge("paid-revenue-by-country", "SELECT country FROM users")
    assert result["correct"] is False
    assert result["score"] == 0


def test_sql_anti_join_challenge():
    query = ("SELECT COUNT(*) AS count_unposted FROM orders o WHERE NOT EXISTS "
             "(SELECT 1 FROM ledger_entries l WHERE l.order_id = o.id)")
    result = sql_lab.run_challenge("orders-without-ledger", query)
    assert result["correct"] is True
    assert result["uses_index"] is True, result["plan"]


@pytest.mark.parametrize("query", [
    "DELETE FROM users",
    "SELECT 1; DROP TABLE users",
    "ATTACH DATABASE '/tmp/x.db' AS x",
    "PRAGMA table_info(users)",
    "",
])
def test_sql_rejects_writes_and_multiple_statements(query):
    with pytest.raises(ApiError) as err:
        sql_lab.run_challenge("paid-revenue-by-country", query)
    assert err.value.status == 400


def test_sql_write_hidden_in_cte_is_blocked_not_executed():
    result = sql_lab.run_challenge("paid-revenue-by-country",
                                   "WITH x AS (SELECT 1) DELETE FROM users")
    assert result["correct"] is False
    assert result["error"]


def test_sql_unknown_challenge_is_404():
    with pytest.raises(ApiError) as err:
        sql_lab.run_challenge("nope", "SELECT 1")
    assert err.value.status == 404


def test_sql_endpoint_round_trip(user):
    db, token, _ = user
    status, body = call(db, "POST", "/api/sql/run", {"challenge_id": "paid-revenue-by-country", "query": PAID_2026}, token=token)
    assert status == 200 and body["correct"] is True
    status, listing = call(db, "GET", "/api/sql/challenges", token=token)
    assert status == 200 and len(listing["challenges"]) == 2


def test_idempotency_answer_scores_high_on_its_own_template():
    template = interview.TEMPLATE_BY_ID["be-idem"]
    answer = (
        "Previously we had duplicate charges during client retries. I added an idempotency key on every create request, "
        "enforced by a unique constraint in PostgreSQL. A replay with the same key returns the stored response, so the "
        "customer is charged once. On timeouts the write is atomic, which means we trade a little latency for correctness. "
        "The result was zero duplicate charges across 40 million requests last quarter."
    )
    result = interview.score_answer(template, answer)
    assert result["score"] >= 80
    assert result["breakdown"]["concepts"] == 50


def test_roadmap_has_fourteen_days_of_three_unique_tasks():
    skill = {a: 50 for a in AXES}
    days = build_roadmap([{"column_state": "critical", "title": "No email"}], skill)
    assert len(days) == 14
    keys = [t["key"] for d in days for t in d["tasks"]]
    assert len(keys) == 42 and len(set(keys)) == 42
    assert days[0]["tasks"][0]["label"] == "Fix: No email"


def test_roadmap_progress_persists_and_rejects_bad_keys(user):
    db, token, _ = user
    assert call(db, "POST", "/api/roadmap/progress", {"item_key": "d1t0", "done": True}, token=token)[0] == 200
    status, roadmap = call(db, "GET", "/api/roadmap", token=token)
    assert status == 200
    assert roadmap["progress"]["d1t0"] is True
    assert roadmap["done"] == 1 and roadmap["total"] == 42
    assert call(db, "POST", "/api/roadmap/progress", {"item_key": "d99t0", "done": True}, token=token)[0] == 400
    assert call(db, "POST", "/api/roadmap/progress", {"item_key": "'; DROP", "done": True}, token=token)[0] == 400


def test_passport_requires_eligibility_then_verifies(user):
    db, token, user_id = user
    assert call(db, "POST", "/api/passport/issue", {}, token=token)[0] == 403

    with connect(db) as conn:
        conn.execute("UPDATE profiles SET skill_scores_json = ? WHERE user_id = ?",
                     (json.dumps({a: 92 for a in AXES}), user_id))
        for i in range(3):
            conn.execute(
                """INSERT INTO qa_items (user_id, question_hash, question_id, track_id, axis, question_text,
                   candidate_answer, score, answered_at) VALUES (?, ?, 'be-lru', 'backend', 'code', 'q',
                   'a', 92, datetime('now'))""",
                (user_id, f"{i:064x}"),
            )

    status, issued = call(db, "POST", "/api/passport/issue", {}, token=token)
    assert status == 200, issued
    digest = issued["hash"]
    assert len(digest) == 64
    assert "email" not in json.dumps(issued["payload"])

    status, verified = call(db, "GET", f"/api/passport/{digest}")
    assert status == 200 and verified["valid"] is True

    with connect(db) as conn:
        conn.execute("UPDATE passports SET payload_json = REPLACE(payload_json, '92', '99') WHERE hash = ?", (digest,))
    status, tampered = call(db, "GET", f"/api/passport/{digest}")
    assert status == 200 and tampered["valid"] is False

    assert call(db, "GET", "/api/passport/" + "0" * 64)[0] == 404
    assert call(db, "GET", "/api/passport/not-hex")[0] == 400


def test_passport_eligibility_reasons_are_explicit():
    result = passport_eligibility({a: 50 for a in AXES}, 50, 0)
    assert result["eligible"] is False
    assert len(result["reasons"]) == 3


def test_set_progress_rejects_out_of_range(db):
    with connect(db) as conn:
        conn.execute("INSERT INTO users (id, email, name, pw_salt, pw_hash) VALUES ('u1','a@b.co','A','s','h')")
        with pytest.raises(ApiError):
            set_progress(conn, "u1", "d15t0", True)
        with pytest.raises(ApiError):
            set_progress(conn, "u1", "d1t3", True)
