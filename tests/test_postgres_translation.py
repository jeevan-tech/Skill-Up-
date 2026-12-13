"""SQL translation for the PostgreSQL path. These run without a database server."""
from apexhire import db


def test_placeholders_become_format_markers():
    sql = db.pg_sql("SELECT * FROM users WHERE id = ? AND email = ?", ("a", "b"))
    assert sql == "SELECT * FROM users WHERE id = %s AND email = %s"


def test_percent_signs_are_escaped_only_when_parameters_are_passed():
    assert db.pg_sql("SELECT 'a%' WHERE id = ?", ("x",)) == "SELECT 'a%%' WHERE id = %s"
    assert db.pg_sql("SELECT 'a%'", has_params=False) == "SELECT 'a%'"


def test_question_marks_inside_string_literals_are_kept():
    assert db.pg_sql("SELECT 'why?' WHERE id = ?", ("x",)) == "SELECT 'why?' WHERE id = %s"


def test_utc_timestamp_function_is_translated():
    sql = db.pg_sql("UPDATE profiles SET updated_at = datetime('now') WHERE user_id = ?", ("u",))
    assert "datetime(" not in sql
    assert db.NOW_UTC_SQL in sql
    assert sql.endswith("WHERE user_id = %s")


def test_insert_or_ignore_becomes_on_conflict_do_nothing():
    sql = db.pg_sql("INSERT OR IGNORE INTO profiles (user_id, skill_scores_json) VALUES (?, ?)", ("u", "{}"))
    assert sql == "INSERT INTO profiles (user_id, skill_scores_json) VALUES (%s, %s) ON CONFLICT DO NOTHING"


def test_schema_uses_double_precision_for_epoch_seconds():
    statements = db._pg_statements(db.SCHEMA)
    joined = "\n".join(statements)
    assert "expires_at DOUBLE PRECISION NOT NULL" in joined
    assert "REAL" not in joined
    assert all("datetime('now')" not in db.pg_sql(s, has_params=False) for s in statements)


def test_every_table_is_created():
    statements = db._pg_statements(db.SCHEMA)
    created = [s for s in statements if s.startswith("CREATE TABLE")]
    assert len(created) == db.SCHEMA.count("CREATE TABLE")


def test_backend_is_chosen_by_url_prefix():
    assert db.is_postgres("postgresql://skillup:pw@/skillup?host=/cloudsql/p:r:i")
    assert db.is_postgres("postgres://u@h/db")
    assert not db.is_postgres("/tmp/apexhire.db")


def test_default_path_prefers_database_url(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql://u@/d?host=/cloudsql/x")
    assert db.default_db_path() == "postgresql://u@/d?host=/cloudsql/x"
    monkeypatch.delenv("DATABASE_URL")
    monkeypatch.setenv("APEXHIRE_DB", "/tmp/custom.db")
    assert db.default_db_path() == "/tmp/custom.db"


class _FakeRaw:
    def __init__(self):
        self.calls = []

    def commit(self):
        self.calls.append("commit")

    def rollback(self):
        self.calls.append("rollback")

    def close(self):
        self.calls.append("close")


def test_pg_connection_with_block_commits_and_stays_open():
    raw = _FakeRaw()
    conn = db._PgConnection(raw)
    with conn as inner:
        assert inner is conn
    assert raw.calls == ["commit"]


def test_pg_connection_with_block_rolls_back_on_error():
    raw = _FakeRaw()
    conn = db._PgConnection(raw)
    try:
        with conn:
            raise ValueError("boom")
    except ValueError:
        pass
    else:
        raise AssertionError("exception was swallowed")
    assert raw.calls == ["rollback"]
