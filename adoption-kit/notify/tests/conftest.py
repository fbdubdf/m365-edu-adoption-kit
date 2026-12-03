"""Local HTTP doubles: a fake adoption API that serves fixture JSON and a mock Workflows
webhook receiver. Both bind to 127.0.0.1 on an ephemeral port (no network access)."""

from __future__ import annotations

import json
import sys
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

HERE = Path(__file__).resolve().parent
FIXTURES = HERE / "fixtures"
API = FIXTURES / "api"
sys.path.insert(0, str(HERE.parent.parent))  # adoption-kit/ so `import notify` works


def load(name: str) -> Any:
    return json.loads((API / name).read_text(encoding="utf-8"))


class _QuietServer(ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, request, client_address):  # client hung up (timeout tests)
        if isinstance(sys.exc_info()[1], (BrokenPipeError, ConnectionResetError)):
            return
        super().handle_error(request, client_address)


class _Server:
    def __init__(self, handler_cls):
        self.httpd = _QuietServer(("127.0.0.1", 0), handler_cls)
        self.httpd.owner = self  # type: ignore[attr-defined]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    @property
    def base(self) -> str:
        host, port = self.httpd.server_address[:2]
        return f"http://{host}:{port}"

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.httpd.shutdown()
        self.httpd.server_close()


class FakeApi(_Server):
    """Routes like the real API. Override per test with `routes` or `delay`."""

    def __init__(self):
        self.requests: list[tuple[str, dict[str, list[str]]]] = []
        self.overrides: dict[str, tuple[int, Any]] = {}
        self.delay = 0.0
        self.fail_first: dict[str, int] = {}  # path -> number of 503s before success
        super().__init__(_ApiHandler)

    def respond(self, path: str, query: dict[str, list[str]]) -> tuple[int, Any]:
        if path in self.overrides:
            return self.overrides[path]
        status = query.get("status", ["all"])[0]
        period = query.get("period", ["D28"])[0]
        if period not in ("D7", "D28", "D90", "D180"):
            return 400, {"error": "period 값은 D7, D28, D90, D180 중 하나여야 합니다.", "code": "invalid_parameter"}
        if path == "/api/v1/summary":
            return 200, {**load("summary.json"), "period": period}
        if path == "/api/v1/schools" and status == "stalled":
            return 200, load("schools.stalled.json")
        if path == "/api/v1/schools" and status == "leading":
            return 200, load("schools.leading.json")
        if path == "/api/v1/insights":
            return 200, load("insights.json")
        if path == "/healthz":
            return 200, {"ok": True}
        return 404, {"error": "찾을 수 없습니다.", "code": "not_found"}


class _ApiHandler(BaseHTTPRequestHandler):
    def log_message(self, *args):  # keep pytest output clean
        pass

    def do_GET(self):
        api: FakeApi = self.server.owner  # type: ignore[attr-defined]
        u = urllib.parse.urlsplit(self.path)
        q = urllib.parse.parse_qs(u.query)
        api.requests.append((u.path, q))
        if api.delay:
            time.sleep(api.delay)
        if api.fail_first.get(u.path, 0) > 0:
            api.fail_first[u.path] -= 1
            code, body = 503, {"error": "아직 집계된 데이터가 없습니다.", "code": "no_data"}
        else:
            code, body = api.respond(u.path, q)
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


class MockWebhook(_Server):
    """Records POSTs. `responses` is a queue of (status, headers); default 202 Accepted,
    which is what the Workflows trigger returns when it accepts a request."""

    SECRET_PATH = "/workflows/abc123/triggers/manual/paths/invoke?api-version=1&sp=%2Ftriggers%2Fmanual%2Frun&sv=1.0&sig=SUPERSECRETSIGNATURE"

    def __init__(self):
        self.received: list[dict[str, Any]] = []
        self.responses: list[tuple[int, dict[str, str]]] = []
        super().__init__(_HookHandler)

    @property
    def url(self) -> str:
        return self.base + self.SECRET_PATH


class _HookHandler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        hook: MockWebhook = self.server.owner  # type: ignore[attr-defined]
        n = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(n)
        hook.received.append({
            "path": self.path,
            "headers": {k.lower(): v for k, v in self.headers.items()},
            "raw": raw,
            "json": json.loads(raw.decode("utf-8")),
        })
        code, headers = hook.responses.pop(0) if hook.responses else (202, {})
        self.send_response(code)
        for k, v in headers.items():
            self.send_header(k, v)
        self.send_header("Content-Length", "0")
        self.end_headers()


@pytest.fixture
def fake_api():
    with FakeApi() as api:
        yield api


@pytest.fixture
def webhook():
    with MockWebhook() as hook:
        yield hook


@pytest.fixture
def card_schema():
    return json.loads((FIXTURES / "adaptive-card-1.5.0.schema.json").read_text(encoding="utf-8"))


@pytest.fixture
def no_sleep():
    from notify.digest import HttpPolicy

    waits: list[float] = []
    return HttpPolicy(timeout=2.0, retries=3, backoff=0.01, sleep=waits.append), waits
