"""Skill Up server. Standard library only: python3 server.py  (then open http://localhost:8080)."""
import mimetypes
import os
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import unquote, urlsplit

ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ROOT)

from apexhire.api import MAX_BODY_BYTES, handle  # noqa: E402
from apexhire.db import default_db_path, init_db  # noqa: E402

WEB_ROOT = os.path.join(ROOT, "web")
SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Content-Security-Policy": (
        "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
        "img-src 'self' data:; media-src 'self' blob:; connect-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'"
    ),
}


def make_handler(db_path: str):
    class Handler(BaseHTTPRequestHandler):
        server_version = "SkillUp/1.0"

        def log_message(self, fmt, *args):  # keep test output quiet; errors still surface
            if os.environ.get("APEXHIRE_LOG"):
                super().log_message(fmt, *args)

        def _send(self, status: int, body: bytes, content_type: str, extra: dict | None = None):
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            for key, value in {**SECURITY_HEADERS, **(extra or {})}.items():
                self.send_header(key, value)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def _json(self, status: int, payload: dict):
            import json

            self._send(status, json.dumps(payload).encode("utf-8"), "application/json; charset=utf-8",
                       {"Cache-Control": "no-store"})

        def _api(self, method: str):
            path = urlsplit(self.path).path
            length = self.headers.get("Content-Length")
            try:
                size = int(length or 0)
            except ValueError:
                return self._json(400, {"error": "Invalid Content-Length."})
            if size < 0:
                return self._json(400, {"error": "Invalid Content-Length."})
            if size > MAX_BODY_BYTES:
                return self._json(413, {"error": "Request is too large."})
            raw = self.rfile.read(size) if size else b""
            status, payload = handle(db_path, method, path, raw, self.headers.get("Authorization"))
            self._json(status, payload)

        def _static(self):
            path = unquote(urlsplit(self.path).path)
            relative = "index.html" if path in ("/", "") else path.lstrip("/")
            target = os.path.realpath(os.path.join(WEB_ROOT, relative))
            if not target.startswith(os.path.realpath(WEB_ROOT) + os.sep) or not os.path.isfile(target):
                # Single-page app: unknown paths fall back to index.html.
                target = os.path.join(WEB_ROOT, "index.html")
            with open(target, "rb") as handle_file:
                body = handle_file.read()
            content_type = mimetypes.guess_type(target)[0] or "application/octet-stream"
            if content_type.startswith("text/") or content_type in ("application/javascript",):
                content_type += "; charset=utf-8"
            self._send(200, body, content_type, {"Cache-Control": "no-cache"})

        def do_GET(self):  # noqa: N802
            if self.path.startswith("/api/"):
                return self._api("GET")
            return self._static()

        def do_HEAD(self):  # noqa: N802
            return self.do_GET()

        def do_POST(self):  # noqa: N802
            return self._api("POST")

        def do_PUT(self):  # noqa: N802
            return self._api("PUT")

        def do_PATCH(self):  # noqa: N802
            return self._api("PATCH")

    return Handler


def make_server(host: str, port: int, db_path: str) -> ThreadingHTTPServer:
    init_db(db_path)
    return ThreadingHTTPServer((host, port), make_handler(db_path))


if __name__ == "__main__":
    host = os.environ.get("HOST", "127.0.0.1")
    port = int(os.environ.get("PORT", "8080"))
    db = default_db_path()
    server = make_server(host, port, db)
    print(f"Skill Up running at http://{host}:{port}  (database: {db})", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        server.server_close()
