import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from apexhire import api, auth  # noqa: E402
from apexhire.db import init_db  # noqa: E402

PASSWORD = "Sup3r-secret-pass"


@pytest.fixture()
def db(tmp_path):
    path = str(tmp_path / "test.db")
    init_db(path)
    auth._failed_logins.clear()
    return path


def call(db, method, path, body=None, token=None):
    import json

    raw = json.dumps(body).encode("utf-8") if body is not None else b""
    headers = f"Bearer {token}" if token else None
    return api.handle(db, method, path, raw, headers)


@pytest.fixture()
def user(db):
    """A registered user: returns (db, token, user_id)."""
    status, payload = call(db, "POST", "/api/auth/register",
                           {"email": "ana@example.com", "name": "Ana", "password": PASSWORD})
    assert status == 200, payload
    return db, payload["token"], payload["user"]["id"]
