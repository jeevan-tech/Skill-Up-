"""SQLite persistence layer (standard library only)."""
import os
import sqlite3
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


def default_db_path() -> str:
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.environ.get("APEXHIRE_DB", os.path.join(root, "data", "apexhire.db"))


def init_db(path: str) -> None:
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
