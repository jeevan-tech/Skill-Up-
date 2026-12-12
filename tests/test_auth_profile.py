import sqlite3

from apexhire import auth
from apexhire.db import connect
from tests.conftest import PASSWORD, call


def test_register_returns_token_and_default_profile(db):
    status, body = call(db, "POST", "/api/auth/register",
                        {"email": "New.User@Example.com", "name": "New", "password": PASSWORD})
    assert status == 200
    assert body["user"]["email"] == "new.user@example.com"  # normalised
    assert body["token"]
    assert body["profile"]["readiness_index"] == 50
    assert set(body["profile"]["skill_scores"]) == {"problem", "code", "bigo", "system", "comms", "ai"}


def test_duplicate_email_is_rejected(user):
    db, _, _ = user
    status, body = call(db, "POST", "/api/auth/register",
                        {"email": "ANA@example.com", "name": "Other", "password": PASSWORD})
    assert status == 409
    assert "already exists" in body["error"]


def test_weak_and_invalid_registrations_are_rejected(db):
    assert call(db, "POST", "/api/auth/register", {"email": "bad", "name": "x", "password": PASSWORD})[0] == 400
    assert call(db, "POST", "/api/auth/register", {"email": "a@b.co", "name": "x", "password": "short"})[0] == 400
    assert call(db, "POST", "/api/auth/register", {"email": "a@b.co", "name": "x", "password": "onlyletters"})[0] == 400
    assert call(db, "POST", "/api/auth/register", {"email": "a@b.co", "name": "", "password": PASSWORD})[0] == 400


def test_password_is_stored_as_salted_hash(user):
    db, _, _ = user
    with connect(db) as conn:
        row = conn.execute("SELECT pw_salt, pw_hash FROM users").fetchone()
    assert PASSWORD not in row["pw_hash"]
    assert row["pw_salt"] and len(row["pw_hash"]) == 64
    assert auth.verify_password(PASSWORD, row["pw_salt"], row["pw_hash"])
    assert not auth.verify_password(PASSWORD + "x", row["pw_salt"], row["pw_hash"])


def test_login_success_and_generic_failure(user):
    db, _, _ = user
    ok_status, ok = call(db, "POST", "/api/auth/login", {"email": "ana@example.com", "password": PASSWORD})
    assert ok_status == 200 and ok["token"]
    bad_status, bad = call(db, "POST", "/api/auth/login", {"email": "ana@example.com", "password": "wrong-Pass-1"})
    missing_status, missing = call(db, "POST", "/api/auth/login", {"email": "nobody@example.com", "password": "x"})
    assert bad_status == missing_status == 401
    assert bad["error"] == missing["error"] == "Email or password is incorrect."


def test_lockout_after_repeated_failures(user):
    db, _, _ = user
    for _ in range(5):
        call(db, "POST", "/api/auth/login", {"email": "ana@example.com", "password": "nope-nope-1"})
    status, body = call(db, "POST", "/api/auth/login", {"email": "ana@example.com", "password": PASSWORD})
    assert status == 429
    assert "15 minutes" in body["error"]


def test_protected_routes_require_token(user):
    db, _, _ = user
    assert call(db, "GET", "/api/profile")[0] == 401
    assert call(db, "GET", "/api/profile", token="not-a-real-token")[0] == 401


def test_logout_revokes_token(user):
    db, token, _ = user
    assert call(db, "GET", "/api/me", token=token)[0] == 200
    assert call(db, "POST", "/api/auth/logout", token=token)[0] == 200
    assert call(db, "GET", "/api/me", token=token)[0] == 401


def test_expired_token_is_rejected(user):
    db, token, _ = user
    with connect(db) as conn:
        conn.execute("UPDATE auth_tokens SET expires_at = 0")
    assert call(db, "GET", "/api/me", token=token)[0] == 401


def test_profile_saves_and_survives_new_login(user):
    db, _, _ = user
    _, login = call(db, "POST", "/api/auth/login", {"email": "ana@example.com", "password": PASSWORD})
    token = login["token"]
    status, saved = call(db, "PUT", "/api/profile", {
        "target_company": "Acme Cloud", "target_role": "Senior Backend Engineer",
        "company_tier": "FAANG", "level": "Senior", "track_id": "devops",
    }, token=token)
    assert status == 200
    assert saved["target_company"] == "Acme Cloud"
    assert saved["track_label"] == "Cloud / DevOps / SRE"

    _, relogin = call(db, "POST", "/api/auth/login", {"email": "ana@example.com", "password": PASSWORD})
    status, loaded = call(db, "GET", "/api/profile", token=relogin["token"])
    assert loaded["target_company"] == "Acme Cloud"
    assert loaded["company_tier"] == "FAANG"
    assert loaded["track_id"] == "devops"


def test_profile_rejects_bad_values_and_cannot_forge_skill_scores(user):
    db, token, _ = user
    assert call(db, "PUT", "/api/profile", {"track_id": "wizardry"}, token=token)[0] == 400
    assert call(db, "PUT", "/api/profile", {"company_tier": "MEGA"}, token=token)[0] == 400
    assert call(db, "PUT", "/api/profile", {"level": "God"}, token=token)[0] == 400
    assert call(db, "PUT", "/api/profile", {"target_company": "x" * 500}, token=token)[0] == 400
    status, body = call(db, "PUT", "/api/profile", {
        "track_id": "backend", "skill_scores": {"problem": 100, "code": 100, "bigo": 100,
                                                  "system": 100, "comms": 100, "ai": 100}}, token=token)
    assert status == 200
    assert body["readiness_index"] == 50  # client-supplied scores are ignored
