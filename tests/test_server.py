import json
import threading
import urllib.error
import urllib.request

import pytest

from server import make_server
from tests.conftest import PASSWORD


@pytest.fixture()
def live_server(db):
    server = make_server("127.0.0.1", 0, db)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    yield base
    server.shutdown()
    server.server_close()


def _request(base, method, path, body=None, token=None):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(base + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            return resp.status, dict(resp.headers), resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, dict(exc.headers), exc.read()


def test_serves_app_shell_with_security_headers(live_server):
    status, headers, body = _request(live_server, "GET", "/")
    assert status == 200
    assert b"Skill Up" in body
    assert headers["X-Frame-Options"] == "DENY"
    assert "default-src 'self'" in headers["Content-Security-Policy"]


def test_register_login_and_profile_over_http(live_server):
    status, _, raw = _request(live_server, "POST", "/api/auth/register",
                              {"email": "http@example.com", "name": "Http", "password": PASSWORD})
    assert status == 200
    token = json.loads(raw)["token"]

    status, _, raw = _request(live_server, "PUT", "/api/profile",
                              {"target_company": "Globex", "track_id": "qa"}, token=token)
    assert status == 200 and json.loads(raw)["target_company"] == "Globex"

    status, _, raw = _request(live_server, "POST", "/api/auth/login",
                              {"email": "http@example.com", "password": PASSWORD})
    assert status == 200
    status, _, raw = _request(live_server, "GET", "/api/profile", token=json.loads(raw)["token"])
    assert json.loads(raw)["target_company"] == "Globex"


def test_path_traversal_never_leaks_server_source(live_server):
    status, _, body = _request(live_server, "GET", "/..%2F..%2Fserver.py")
    assert status == 200
    assert b"make_server" not in body
    assert b"Skill Up" in body  # falls back to the app shell


def test_api_errors_are_json(live_server):
    status, _, raw = _request(live_server, "GET", "/api/me")
    assert status == 401
    assert "error" in json.loads(raw)


def test_oversized_body_is_refused(live_server):
    req = urllib.request.Request(live_server + "/api/auth/login", data=b"{}", method="POST")
    req.add_header("Content-Length", str(7 * 1024 * 1024))
    req.add_header("Content-Type", "application/json")
    try:
        urllib.request.urlopen(req, timeout=10)
        status = 200
    except urllib.error.HTTPError as exc:
        status = exc.code
    except (urllib.error.URLError, ConnectionError):
        status = 413  # server may close the connection after refusing the body
    assert status in (413,)
