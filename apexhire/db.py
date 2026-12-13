"""SQLite persistence layer (standard library only)."""
import os
import re
import sqlite3
import time
from contextlib import contextmanager

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id TEXT PRIMARY KEY,
    email TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    pw_salt TEXT NOT NULL,
    pw_hash TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS auth_tokens (
    token_hash TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    expires_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS profiles (
    user_id TEXT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    target_company TEXT NOT NULL DEFAULT '',
    company_tier TEXT NOT NULL DEFAULT 'HIGH_GROWTH',
    target_role TEXT NOT NULL DEFAULT '',
    level TEXT NOT NULL DEFAULT 'Mid',
    track_id TEXT NOT NULL DEFAULT 'backend',
    skill_scores_json TEXT NOT NULL,
    passport_hash TEXT,
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS resume_audits (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    company TEXT NOT NULL,
    role TEXT NOT NULL,
    resume_text TEXT NOT NULL DEFAULT '',
    jd_text TEXT NOT NULL DEFAULT '',
    match_score INTEGER NOT NULL,
    verdict TEXT NOT NULL,
    mistakes_json TEXT NOT NULL,
    missing_keywords_json TEXT NOT NULL,
    matched_keywords_json TEXT NOT NULL DEFAULT '[]',
    improvements_json TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS board_items (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    column_state TEXT NOT NULL CHECK (column_state IN ('critical', 'improve', 'fixed')),
    source_label TEXT NOT NULL,
    title TEXT NOT NULL,
    detail TEXT NOT NULL,
    dedupe_key TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE (user_id, dedupe_key)
);
CREATE TABLE IF NOT EXISTS qa_items (
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    question_hash TEXT NOT NULL,
    question_id TEXT NOT NULL,
    track_id TEXT NOT NULL,
    axis TEXT NOT NULL,
    question_text TEXT NOT NULL,
    served_at TEXT NOT NULL DEFAULT (datetime('now')),
    candidate_answer TEXT,
    score INTEGER,
    category TEXT,
    strength_note TEXT,
    improvement_area TEXT,
    answered_at TEXT,
    PRIMARY KEY (user_id, question_hash)
);
CREATE TABLE IF NOT EXISTS roadmap_progress (
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    item_key TEXT NOT NULL,
    done INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (user_id, item_key)
);
CREATE TABLE IF NOT EXISTS passports (
    hash TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    payload_json TEXT NOT NULL,
    issued_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_qa_answered ON qa_items (user_id, answered_at);

CREATE TABLE IF NOT EXISTS interview_rounds (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id),
    created_at TEXT NOT NULL,
    completed_at TEXT,
    company TEXT NOT NULL,
    role TEXT NOT NULL,
    level TEXT NOT NULL,
    jd_text TEXT NOT NULL,
    resume_text TEXT NOT NULL,
    plan_json TEXT NOT NULL,
    setup_json TEXT NOT NULL DEFAULT '{}',
    feedback_json TEXT,
    total_score INTEGER,
    summary_json TEXT
);
CREATE TABLE IF NOT EXISTS interview_turns (
    round_id TEXT NOT NULL REFERENCES interview_rounds(id),
    idx INTEGER NOT NULL,
    kind TEXT NOT NULL,
    topic TEXT NOT NULL,
    difficulty TEXT NOT NULL,
    axis TEXT NOT NULL,
    question TEXT NOT NULL,
    source TEXT NOT NULL,
    answer TEXT,
    score INTEGER,
    feedback_json TEXT,
    answered_at TEXT,
    PRIMARY KEY (round_id, idx)
);
CREATE INDEX IF NOT EXISTS idx_rounds_user ON interview_rounds(user_id, created_at);
"""


PG_PREFIXES = ("postgres://", "postgresql://")
NOW_UTC_SQL = "to_char(now() AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI:SS')"
_LITERAL = re.compile(r"('(?:[^']|'')*')")

try:  # The PostgreSQL driver is optional: local development and tests run on SQLite.
    import psycopg
    from psycopg.rows import dict_row
    INTEGRITY_ERRORS = (sqlite3.IntegrityError, psycopg.IntegrityError)
except ImportError:  # pragma: no cover - depends on installed packages
    psycopg = None
    dict_row = None
    INTEGRITY_ERRORS = (sqlite3.IntegrityError,)


def is_postgres(target: str) -> bool:
    return str(target).startswith(PG_PREFIXES)


def pg_sql(sql: str, has_params: bool = True) -> str:
    """Translate the SQLite dialect this app uses into PostgreSQL."""
    sql = sql.replace("datetime('now')", NOW_UTC_SQL)
    if re.search(r"INSERT\s+OR\s+IGNORE\s+INTO", sql, re.IGNORECASE):
        sql = re.sub(r"INSERT\s+OR\s+IGNORE\s+INTO", "INSERT INTO", sql, flags=re.IGNORECASE)
        sql = sql.rstrip().rstrip(";") + " ON CONFLICT DO NOTHING"
    if not has_params:
        return sql
    out = []
    for index, piece in enumerate(_LITERAL.split(sql)):
        if index % 2:  # inside a '...' literal: only escape % for the driver
            out.append(piece.replace("%", "%%"))
        else:
            out.append(piece.replace("%", "%%").replace("?", "%s"))
    return "".join(out)


def _pg_statements(script: str) -> list:
    script = re.sub(r"\bREAL\b", "DOUBLE PRECISION", script)
    return [part.strip() for part in script.split(";") if part.strip()]


class _PgConnection:
    """Gives a PostgreSQL connection the same execute/commit surface as sqlite3."""

    def __init__(self, raw):
        self._raw = raw

    def execute(self, sql, params=()):
        params = tuple(params)
        cur = self._raw.cursor()
        if params:
            cur.execute(pg_sql(sql), params)
        else:
            cur.execute(pg_sql(sql, has_params=False))
        return cur

    def commit(self):
        self._raw.commit()

    def rollback(self):
        self._raw.rollback()

    def close(self):
        self._raw.close()

    # `with conn:` works like sqlite3: commit on success, roll back on error,
    # and leave the connection open (connect() closes it).
    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        if exc_type is None:
            self.commit()
        else:
            self.rollback()
        return False


def _require_driver() -> None:
    if psycopg is None:
        raise RuntimeError("DATABASE_URL points at PostgreSQL but the psycopg package is not installed.")


def init_db(path: str) -> None:
    if is_postgres(path):
        _require_driver()
        for attempt in range(3):  # several instances may start at once and race on CREATE ... IF NOT EXISTS
            try:
                with psycopg.connect(path) as raw:
                    with raw.cursor() as cur:
                        for statement in _pg_statements(SCHEMA):
                            cur.execute(pg_sql(statement, has_params=False))
                return
            except psycopg.Error:
                if attempt == 2:
                    raise
                time.sleep(0.5 * (attempt + 1))
    if path != ":memory:":
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    conn = sqlite3.connect(path)
    try:
        if path != ":memory:":
            conn.execute("PRAGMA journal_mode=WAL")
        conn.executescript(SCHEMA)
        conn.commit()
    finally:
        conn.close()


@contextmanager
def connect(path: str):
    if is_postgres(path):
        _require_driver()
        conn = _PgConnection(psycopg.connect(path, row_factory=dict_row, connect_timeout=10))
    else:
        conn = sqlite3.connect(path, timeout=10)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def default_db_path() -> str:
    url = os.environ.get("DATABASE_URL", "").strip()
    if url:
        return url
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.environ.get("APEXHIRE_DB", os.path.join(root, "data", "apexhire.db"))
