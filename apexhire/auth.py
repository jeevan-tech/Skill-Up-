"""Accounts, password hashing, expiring bearer tokens, and login lockout."""
import hashlib
import hmac
import re
import secrets
import threading
import time
import uuid

from .db import INTEGRITY_ERRORS
from .errors import ApiError

PBKDF2_ITERATIONS = 310_000
TOKEN_TTL_SECONDS = 14 * 24 * 3600
MAX_FAILED_LOGINS = 5
LOCKOUT_WINDOW_SECONDS = 15 * 60

EMAIL_RE = re.compile(r"^[^@\s]{1,64}@[^@\s]+\.[^@\s]{2,}$")

_failed_logins: dict[str, list[float]] = {}
_lock = threading.Lock()


def hash_password(password: str, salt: str | None = None) -> tuple[str, str]:
    salt = salt or secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), PBKDF2_ITERATIONS)
    return salt, digest.hex()


def verify_password(password: str, salt: str, expected_hash: str) -> bool:
    _, candidate = hash_password(password, salt)
    return hmac.compare_digest(candidate, expected_hash)


def validate_registration(email: str, name: str, password: str) -> tuple[str, str]:
    if not all(isinstance(v, str) for v in (email, name, password)):
        raise ApiError(400, "Email, name, and password must be text.")
    email = email.strip().lower()
    name = name.strip()
    if not EMAIL_RE.match(email) or len(email) > 160:
        raise ApiError(400, "Enter a valid email address.")
    if not 1 <= len(name) <= 80:
        raise ApiError(400, "Name must be 1 to 80 characters.")
    if not isinstance(password, str) or not 8 <= len(password) <= 200:
        raise ApiError(400, "Password must be 8 to 200 characters.")
    classes = sum(
        [
            any(c.islower() for c in password),
            any(c.isupper() for c in password),
            any(c.isdigit() for c in password),
            any(not c.isalnum() for c in password),
        ]
    )
    if classes < 2:
        raise ApiError(400, "Password needs at least two of: lower case, upper case, digits, symbols.")
    return email, name


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def issue_token(conn, user_id: str, now: float | None = None) -> str:
    now = time.time() if now is None else now
    token = secrets.token_urlsafe(32)
    conn.execute(
        "INSERT INTO auth_tokens (token_hash, user_id, expires_at) VALUES (?, ?, ?)",
        (_token_hash(token), user_id, now + TOKEN_TTL_SECONDS),
    )
    return token


def user_for_token(conn, token: str | None, now: float | None = None) -> str:
    now = time.time() if now is None else now
    if not token:
        raise ApiError(401, "Please sign in.")
    row = conn.execute(
        "SELECT user_id, expires_at FROM auth_tokens WHERE token_hash = ?", (_token_hash(token),)
    ).fetchone()
    if row is None or row["expires_at"] < now:
        if row is not None:
            conn.execute("DELETE FROM auth_tokens WHERE token_hash = ?", (_token_hash(token),))
        raise ApiError(401, "Your session expired. Please sign in again.")
    return row["user_id"]


def revoke_token(conn, token: str | None) -> None:
    if token:
        conn.execute("DELETE FROM auth_tokens WHERE token_hash = ?", (_token_hash(token),))


def register(conn, email: str, name: str, password: str) -> dict:
    email, name = validate_registration(email, name, password)
    if conn.execute("SELECT 1 FROM users WHERE email = ?", (email,)).fetchone():
        raise ApiError(409, "An account with this email already exists.")
    user_id = str(uuid.uuid4())
    salt, pw_hash = hash_password(password)
    try:
        conn.execute(
            "INSERT INTO users (id, email, name, pw_salt, pw_hash) VALUES (?, ?, ?, ?, ?)",
            (user_id, email, name, salt, pw_hash),
        )
    except INTEGRITY_ERRORS as exc:  # lost a race with a concurrent registration
        raise ApiError(409, "An account with this email already exists.") from exc
    from .profile import ensure_profile

    ensure_profile(conn, user_id)
    token = issue_token(conn, user_id)
    return {"token": token, "user": {"id": user_id, "email": email, "name": name}}


def _is_locked(email: str, now: float) -> bool:
    with _lock:
        attempts = [t for t in _failed_logins.get(email, []) if now - t < LOCKOUT_WINDOW_SECONDS]
        _failed_logins[email] = attempts
        return len(attempts) >= MAX_FAILED_LOGINS


def _record_failure(email: str, now: float) -> None:
    with _lock:
        _failed_logins.setdefault(email, []).append(now)


def _clear_failures(email: str) -> None:
    with _lock:
        _failed_logins.pop(email, None)


def login(conn, email: str, password: str, now: float | None = None) -> dict:
    now = time.time() if now is None else now
    if not isinstance(email, str) or not isinstance(password, str):
        raise ApiError(401, "Email or password is incorrect.")
    email = email.strip().lower()
    if _is_locked(email, now):
        raise ApiError(429, "Too many failed attempts. Try again in 15 minutes.")
    row = conn.execute("SELECT id, email, name, pw_salt, pw_hash FROM users WHERE email = ?", (email,)).fetchone()
    # Always run one hash so response timing does not reveal whether the email exists.
    if row is None:
        hash_password(password or "")
        _record_failure(email, now)
        raise ApiError(401, "Email or password is incorrect.")
    if not verify_password(password or "", row["pw_salt"], row["pw_hash"]):
        _record_failure(email, now)
        raise ApiError(401, "Email or password is incorrect.")
    _clear_failures(email)
    token = issue_token(conn, row["id"], now)
    return {"token": token, "user": {"id": row["id"], "email": row["email"], "name": row["name"]}}
