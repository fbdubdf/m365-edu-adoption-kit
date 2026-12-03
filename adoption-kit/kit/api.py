"""읽기 전용 도입 지표 API (PLAN.md의 A↔B 계약).

- GET /api/v1/summary, /api/v1/schools, /api/v1/schools/{schoolId}, /api/v1/insights, /healthz
- 요청 파라미터는 평평한 쿼리 문자열만. 잘못된 값은 400 + {error(한국어), code}.
- FastAPI 자동 OpenAPI(3.1)는 끄고 손으로 쓴 3.0.3 문서를 /openapi.json, /openapi.yaml로 준다.
- CORS는 기본으로 끔. 보안 헤더를 모든 응답에 붙이고, /api/ 경로는 IP당 분당 요청 수를 제한한다.
- 대시보드(web/)를 / 에서 같은 출처로 제공한다.
"""

from __future__ import annotations

import logging
import threading
import time
from collections import OrderedDict
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, Response
from starlette.exceptions import HTTPException as StarletteHTTPException

from . import openapi_spec, schema
from .config import KIT_ROOT, load_config
from .metrics import Metrics, NoData

log = logging.getLogger("kit.api")
WEB_DIR = KIT_ROOT / "web"
STATIC_FILES = {"app.js": "text/javascript; charset=utf-8", "styles.css": "text/css; charset=utf-8",
                "favicon.svg": "image/svg+xml", "privacy.css": "text/css; charset=utf-8"}

SECURITY_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
        "connect-src 'self'; font-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
    ),
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Strict-Transport-Security": "max-age=31536000",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=(), payment=(), usb=()",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Cross-Origin-Resource-Policy": "same-origin",
    # 2026-11-11 사용자 지시("도입 지표 키트는 살짝 숨겨줘"): 주소를 아는 사람은 그대로 보고, 검색 결과에는 나오지 않게 한다.
    "X-Robots-Tag": "noindex, nofollow",
}


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str, headers: dict[str, str] | None = None):
        self.status, self.code, self.message, self.headers = status, code, message, headers or {}


def _err(status: int, code: str, message: str, headers: dict[str, str] | None = None) -> JSONResponse:
    return JSONResponse({"error": message, "code": code}, status_code=status, headers=headers)


# ---------------------------------------------------------------------------
# 파라미터 검증(한국어 메시지)
# ---------------------------------------------------------------------------
def _enum(request: Request, name: str, allowed: tuple[str, ...], default: str) -> str:
    value = request.query_params.get(name)
    if value is None or value == "":
        return default
    if value not in allowed:
        raise ApiError(400, "invalid_parameter", f"{name} 값은 {', '.join(allowed)} 중 하나여야 합니다.")
    return value


def _int(request: Request, name: str, lo: int, hi: int, default: int) -> int:
    value = request.query_params.get(name)
    if value is None or value == "":
        return default
    if not value.isdigit():
        raise ApiError(400, "invalid_parameter", f"{name} 값은 {lo}~{hi} 사이의 정수여야 합니다.")
    n = int(value)
    if not lo <= n <= hi:
        raise ApiError(400, "invalid_parameter", f"{name} 값은 {lo}~{hi} 사이의 정수여야 합니다.")
    return n


def _period(request: Request) -> str:
    return _enum(request, "period", tuple(schema.API_PERIODS), "D28")


# ---------------------------------------------------------------------------
# IP당 요청 제한(메모리, 고정 1분 창)
# ---------------------------------------------------------------------------
class RateLimiter:
    def __init__(self, per_minute: int, max_clients: int = 10_000):
        self.per_minute = per_minute
        self.max_clients = max_clients
        self._buckets: OrderedDict[str, tuple[int, int]] = OrderedDict()
        self._lock = threading.Lock()

    def check(self, client: str, now: float | None = None) -> int | None:
        """허용이면 None, 거부면 Retry-After 초."""
        if self.per_minute <= 0:
            return None
        now = time.time() if now is None else now
        window = int(now // 60)
        with self._lock:
            start, count = self._buckets.get(client, (window, 0))
            if start != window:
                start, count = window, 0
            count += 1
            self._buckets[client] = (start, count)
            self._buckets.move_to_end(client)
            while len(self._buckets) > self.max_clients:
                self._buckets.popitem(last=False)
            if count > self.per_minute:
                return max(1, int(60 - (now % 60)))
        return None


# ---------------------------------------------------------------------------
# 앱
# ---------------------------------------------------------------------------
def create_app(store: str | Path | None = None, cfg: dict[str, Any] | None = None,
               web_dir: Path = WEB_DIR) -> FastAPI:
    cfg = cfg or load_config()
    store_path = Path(store) if store else KIT_ROOT / "out" / "store"
    api_cfg = cfg["api"]
    limiter = RateLimiter(int(api_cfg.get("rate_limit_per_minute", 120)))
    ip_header = (api_cfg.get("trusted_client_ip_header") or "").strip().lower()
    public_origin = (api_cfg.get("public_origin") or "").strip().rstrip("/")
    if not public_origin.startswith("https://"):
        public_origin = ""

    app = FastAPI(title="Copilot 도입 지표 API", openapi_url=None, docs_url=None, redoc_url=None)
    state: dict[str, Any] = {"metrics": None, "mtime": None, "lock": threading.Lock()}

    def metrics() -> Metrics:
        """집계 저장소를 읽는다. ingest가 meta.json을 새로 쓰면 다음 요청에서 다시 읽는다."""
        meta_file = store_path / "meta.json"
        with state["lock"]:
            mtime = meta_file.stat().st_mtime_ns if meta_file.exists() else None
            if state["metrics"] is None or mtime != state["mtime"]:
                try:
                    state["metrics"] = Metrics(store_path, cfg)
                    state["mtime"] = mtime
                except NoData as exc:
                    state["metrics"] = None
                    raise ApiError(503, "no_data", "아직 집계된 데이터가 없습니다. 먼저 python -m kit ingest를 실행하세요.") from exc
            return state["metrics"]

    origins = list(api_cfg.get("cors_origins") or [])
    if origins:
        from fastapi.middleware.cors import CORSMiddleware

        app.add_middleware(CORSMiddleware, allow_origins=origins, allow_methods=["GET"], allow_headers=[],
                           allow_credentials=False, max_age=600)

    @app.middleware("http")
    async def guard(request: Request, call_next):
        # 2026-11-10 점검: Cloudflare가 http:// 로 받은 요청은 https 공개 주소로 넘긴다(전에는 http로도 같은 화면이 열렸다).
        # 호스트는 요청 헤더가 아니라 설정의 public_origin만 쓴다. 이 헤더가 없는 서버 안 직접 요청은 그대로 둔다.
        if public_origin and (request.headers.get("x-forwarded-proto", "").strip().lower() == "http"
                              or '"scheme":"http"' in request.headers.get("cf-visitor", "").replace(" ", "").lower()):
            path = request.url.path if request.url.path.startswith("/") and not request.url.path.startswith("//") else "/"
            query = f"?{request.url.query}" if request.url.query else ""
            resp = Response(status_code=308, headers={"Location": public_origin + path + query})
            for k, v in SECURITY_HEADERS.items():
                resp.headers.setdefault(k, v)
            return resp
        if request.url.path.startswith("/api/"):
            client = request.client.host if request.client else "unknown"
            if ip_header:
                client = request.headers.get(ip_header, client).split(",")[0].strip() or client
            retry = limiter.check(client)
            if retry is not None:
                resp = _err(429, "rate_limited", "요청이 너무 많습니다. 잠시 후 다시 시도하세요.", {"Retry-After": str(retry)})
            else:
                resp = await call_next(request)
        else:
            resp = await call_next(request)
        for k, v in SECURITY_HEADERS.items():
            resp.headers.setdefault(k, v)
        if request.url.path.startswith("/api/") or request.url.path in ("/healthz", "/openapi.json", "/openapi.yaml"):
            resp.headers.setdefault("Cache-Control", "no-store")
        if resp.headers.get("content-type", "").startswith("text/html"):
            # Cloudflare 분석 스크립트가 끼어들지 못하게 한다(CSP가 막아 콘솔 오류만 남던 것, 2026-11-06).
            resp.headers["Cache-Control"] = "no-cache, no-transform"
        return resp

    @app.exception_handler(ApiError)
    async def api_error(_: Request, exc: ApiError):
        return _err(exc.status, exc.code, exc.message, exc.headers)

    @app.exception_handler(RequestValidationError)
    async def validation_error(_: Request, exc: RequestValidationError):
        return _err(400, "invalid_parameter", "요청 값이 올바르지 않습니다.")

    @app.exception_handler(StarletteHTTPException)
    async def http_error(_: Request, exc: StarletteHTTPException):
        if exc.status_code == 404:
            return _err(404, "not_found", "요청한 주소를 찾을 수 없습니다.")
        if exc.status_code == 405:
            return _err(405, "method_not_allowed", "이 주소는 GET 요청만 받습니다.", {"Allow": "GET"})
        return _err(exc.status_code, "http_error", "요청을 처리할 수 없습니다.")

    @app.exception_handler(Exception)
    async def unexpected(_: Request, exc: Exception):
        log.exception("처리하지 못한 오류: %s", type(exc).__name__)
        return _err(500, "internal_error", "서버 내부 오류가 발생했습니다.")

    # ---- 계약 엔드포인트 ----------------------------------------------------
    @app.get("/api/v1/summary")
    def get_summary(request: Request):
        return metrics().summary(_period(request))

    @app.get("/api/v1/schools")
    def list_schools(request: Request):
        period = _period(request)
        level = _enum(request, "level", ("all", *schema.LEVELS), "all")
        status = _enum(request, "status", ("all", *schema.STATUSES), "all")
        sort = _enum(request, "sort", ("activeRate", "habitualRate", "trendDelta", "name"), "activeRate")
        order = _enum(request, "order", ("asc", "desc"), "desc")
        limit = _int(request, "limit", 1, 50, 20)
        offset = _int(request, "offset", 0, 100_000, 0)
        m = metrics()
        _require_school_breakdown(m)
        return m.schools(period, level, status, sort, order, limit, offset)

    @app.get("/api/v1/schools/{schoolId}")
    def get_school(schoolId: str, request: Request):  # noqa: N803 (계약의 경로 변수 이름을 그대로 쓴다)
        period = _period(request)
        school_id = schoolId
        if not (1 <= len(school_id) <= 32 and school_id.isascii()
                and all(c.isalnum() or c in "-_" for c in school_id)):
            raise ApiError(400, "invalid_parameter", "schoolId 형식이 올바르지 않습니다(영문·숫자·-·_ 1~32자).")
        m = metrics()
        _require_school_breakdown(m)
        detail = m.school(period, school_id)
        if detail is None:
            raise ApiError(404, "not_found", f"학교를 찾을 수 없습니다: {school_id}")
        return detail

    @app.get("/api/v1/insights")
    def list_insights(request: Request):
        period = _period(request)
        limit = _int(request, "limit", 1, 20, 10)
        m = metrics()
        if m.concealed:
            return {"items": []}
        return m.insights(period, limit)

    @app.api_route("/healthz", methods=["GET", "HEAD"])
    def healthz():
        return {"ok": True}

    @app.api_route("/robots.txt", methods=["GET", "HEAD"], include_in_schema=False)
    def robots():
        # 화면은 모든 응답의 X-Robots-Tag(noindex)로 검색에서 뺀다. 로봇이 그 머리말을 읽을 수 있도록 화면 주소는 막지 않고,
        # API와 문서 파일만 가져가지 않게 한다.
        return PlainTextResponse("User-agent: *\nDisallow: /api/\nDisallow: /openapi.json\nDisallow: /openapi.yaml\n",
                                 media_type="text/plain; charset=utf-8")

    # ---- 문서·대시보드 -------------------------------------------------------
    @app.get("/openapi.json", include_in_schema=False)
    def openapi_json():
        return Response(openapi_spec.spec_json(), media_type="application/json; charset=utf-8")

    @app.get("/openapi.yaml", include_in_schema=False)
    def openapi_yaml():
        return PlainTextResponse(openapi_spec.spec_yaml(), media_type="application/yaml; charset=utf-8")

    # 화면·파일 주소는 HEAD도 받는다(링크 확인 도구가 HEAD를 쓴다. 전에는 405였다)
    @app.api_route("/", methods=["GET", "HEAD"], include_in_schema=False)
    def index():
        return FileResponse(web_dir / "index.html", media_type="text/html; charset=utf-8")

    @app.api_route("/privacy.html", methods=["GET", "HEAD"], include_in_schema=False)
    def privacy_page():
        return FileResponse(web_dir / "privacy.html", media_type="text/html; charset=utf-8")

    @app.api_route("/assets/{name}", methods=["GET", "HEAD"], include_in_schema=False)
    def asset(name: str):
        if name not in STATIC_FILES or not (web_dir / name).is_file():
            raise ApiError(404, "not_found", "파일을 찾을 수 없습니다.")
        return FileResponse(web_dir / name, media_type=STATIC_FILES[name])

    return app


def _require_school_breakdown(m: Metrics) -> None:
    if m.concealed:
        raise ApiError(409, "school_breakdown_unavailable",
                       "보고서의 사용자 이름이 숨김 처리되어 있어 학교 명단과 결합할 수 없습니다. 교육청 전체 지표(/api/v1/summary)만 제공합니다.")
