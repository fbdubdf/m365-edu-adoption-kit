"""실데이터 모드: MSAL 클라이언트 자격 증명 → Microsoft Graph v1.0 사용량 보고서.

- 권한: Reports.Read.All(애플리케이션 권한, 관리자 동의).
- CSV(기본): Graph가 302로 짧게 유효한 사전 인증 다운로드 URL을 준다. 그 URL은 Authorization 헤더 없이
  받는다(토큰을 다른 호스트로 보내지 않는다). Copilot 보고서처럼 200으로 바로 CSV를 주는 경우도 처리한다.
- JSON: ?$format=application/json, 페이지당 200건, @odata.nextLink를 따라간다(graph.microsoft.com만).
- 429·503·504는 Retry-After(초 또는 HTTP 날짜)를 따르고, 없으면 지수 백오프+지터로 다시 시도한다.
- 로그에는 보고서 이름·상태 코드·행 수만 남긴다. 토큰, UPN, 사전 인증 URL은 남기지 않는다.

문서:
- https://learn.microsoft.com/en-us/graph/api/reportroot-getm365appuserdetail?view=graph-rest-1.0
- https://learn.microsoft.com/en-us/graph/api/reportroot-getteamsuseractivityuserdetail?view=graph-rest-1.0
- https://learn.microsoft.com/en-us/microsoft-365-copilot/extensibility/api/admin-settings/reports/copilotreportroot-getmicrosoft365copilotusageuserdetail
- https://learn.microsoft.com/en-us/graph/throttling
"""

from __future__ import annotations

import csv
import email.utils
import io
import logging
import os
import random
import re
import time
from dataclasses import dataclass
from typing import Any, Callable, Iterator
from urllib.parse import urlparse

import httpx

from . import schema

log = logging.getLogger("kit.graph")

GRAPH_BASE = "https://graph.microsoft.com/v1.0"
GRAPH_HOST = "graph.microsoft.com"
SCOPE = ["https://graph.microsoft.com/.default"]

REPORT_PATHS = {
    schema.COPILOT_REPORT: "/copilot/reports/getMicrosoft365CopilotUsageUserDetail(period='{period}')",
    schema.M365_APP_REPORT: "/reports/getM365AppUserDetail(period='{period}')",
    schema.TEAMS_REPORT: "/reports/getTeamsUserActivityUserDetail(period='{period}')",
}
VALID_PERIODS = {
    schema.COPILOT_REPORT: {"D7", "D28", "D90", "D180"},  # v2(기본)
    schema.M365_APP_REPORT: {"D7", "D30", "D90", "D180"},
    schema.TEAMS_REPORT: {"D7", "D30", "D90", "D180"},
}
HEADERS_FOR = {
    schema.COPILOT_REPORT: schema.COPILOT_V2_HEADERS,
    schema.M365_APP_REPORT: schema.M365_APP_HEADERS,
    schema.TEAMS_REPORT: schema.TEAMS_USER_ACTIVITY_HEADERS,
}
# JSON 응답에서 기간별 값이 들어 있는 중첩 배열 이름
NESTED_PERIOD_KEYS = ("details", "copilotActivityUserDetailsByPeriod", "userActivityDetailsByPeriod")
RETRY_STATUS = {429, 503, 504}


class GraphError(RuntimeError):
    pass


# ---------------------------------------------------------------------------
# 로그 가림 필터: 혹시 다른 라이브러리가 남기더라도 이메일·토큰 모양 문자열을 가린다.
# ---------------------------------------------------------------------------
_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_BEARER = re.compile(r"(?i)bearer\s+[A-Za-z0-9._~+/=-]+")
_JWT = re.compile(r"eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}")


def redact(text: str) -> str:
    return _JWT.sub("[토큰 가림]", _BEARER.sub("Bearer [토큰 가림]", _EMAIL.sub("[이메일 가림]", text)))


class RedactingFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        try:
            msg = record.getMessage()
        except Exception:  # noqa: BLE001
            return True
        clean = redact(msg)
        if clean != msg:
            record.msg, record.args = clean, ()
        return True


# ---------------------------------------------------------------------------
# 인증
# ---------------------------------------------------------------------------
@dataclass
class GraphSettings:
    tenant_id: str
    client_id: str
    client_secret: str | None = None
    cert_key_path: str | None = None
    cert_thumbprint: str | None = None

    @classmethod
    def from_env(cls) -> "GraphSettings":
        env = os.environ
        tenant, client = env.get("ADOPTION_KIT_TENANT_ID"), env.get("ADOPTION_KIT_CLIENT_ID")
        if not tenant or not client:
            raise GraphError("ADOPTION_KIT_TENANT_ID와 ADOPTION_KIT_CLIENT_ID를 설정하세요.")
        s = cls(tenant, client, env.get("ADOPTION_KIT_CLIENT_SECRET"),
                env.get("ADOPTION_KIT_CERT_KEY_PATH"), env.get("ADOPTION_KIT_CERT_THUMBPRINT"))
        if not s.client_secret and not (s.cert_key_path and s.cert_thumbprint):
            raise GraphError("ADOPTION_KIT_CLIENT_SECRET 또는 ADOPTION_KIT_CERT_KEY_PATH+ADOPTION_KIT_CERT_THUMBPRINT가 필요합니다.")
        return s

    def __repr__(self) -> str:  # 비밀값이 찍히지 않게
        return f"GraphSettings(tenant_id={self.tenant_id!r}, client_id={self.client_id!r}, credential=<hidden>)"


def msal_token_provider(settings: GraphSettings) -> Callable[[], str]:
    """MSAL ConfidentialClientApplication으로 앱 전용 토큰을 받는 함수(토큰 캐시는 MSAL이 관리)."""
    import msal

    if settings.cert_key_path and settings.cert_thumbprint:
        with open(settings.cert_key_path, "r", encoding="utf-8") as fh:
            credential: Any = {"private_key": fh.read(), "thumbprint": settings.cert_thumbprint}
    else:
        credential = settings.client_secret
    app = msal.ConfidentialClientApplication(
        settings.client_id,
        authority=f"https://login.microsoftonline.com/{settings.tenant_id}",
        client_credential=credential,
    )

    def get_token() -> str:
        result = app.acquire_token_for_client(scopes=SCOPE)
        if "access_token" not in result:
            # error_description에는 토큰이 없지만 상관관계 ID 등만 남긴다.
            raise GraphError(f"토큰을 받지 못했습니다: {result.get('error', 'unknown_error')}")
        return result["access_token"]

    return get_token


# ---------------------------------------------------------------------------
# 클라이언트
# ---------------------------------------------------------------------------
def _retry_after_seconds(value: str | None) -> float | None:
    if not value:
        return None
    v = value.strip()
    if v.isdigit():
        return float(v)
    try:
        dt = email.utils.parsedate_to_datetime(v)
        return max(0.0, dt.timestamp() - time.time())
    except (TypeError, ValueError):
        return None


class GraphReportsClient:
    def __init__(self, token_provider: Callable[[], str], *, transport: httpx.BaseTransport | None = None,
                 base_url: str = GRAPH_BASE, max_attempts: int = 6, max_backoff: float = 60.0,
                 sleep: Callable[[float], None] = time.sleep, timeout: float = 60.0):
        self._token = token_provider
        self._base = base_url.rstrip("/")
        self._base_host = urlparse(self._base).hostname
        self._max_attempts = max_attempts
        self._max_backoff = max_backoff
        self._sleep = sleep
        # 리디렉션은 직접 처리한다(사전 인증 URL에 Authorization을 보내지 않기 위해).
        self._http = httpx.Client(transport=transport, follow_redirects=False, timeout=timeout,
                                  headers={"User-Agent": "adoption-kit/0.1"})
        # httpx는 INFO 로그에 요청 URL 전체를 남긴다. 사전 인증 다운로드 URL은 몇 분 동안 비밀번호와 같으므로 막는다.
        for name in ("httpx", "httpcore"):
            lg = logging.getLogger(name)
            if lg.level < logging.WARNING:
                lg.setLevel(logging.WARNING)

    def close(self) -> None:
        self._http.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    # -- HTTP --------------------------------------------------------------
    def _send(self, url: str, *, auth: bool, label: str) -> httpx.Response:
        attempt = 0
        while True:
            attempt += 1
            headers = {"Authorization": f"Bearer {self._token()}"} if auth else {}
            try:
                resp = self._http.get(url, headers=headers)
            except httpx.TransportError as exc:
                if attempt >= self._max_attempts:
                    raise GraphError(f"{label}: 네트워크 오류({type(exc).__name__})") from None
                self._sleep(self._backoff(attempt, None))
                continue
            if resp.status_code in RETRY_STATUS and attempt < self._max_attempts:
                wait = self._backoff(attempt, _retry_after_seconds(resp.headers.get("Retry-After")))
                log.warning("%s: HTTP %d, %.1f초 뒤 다시 시도(%d/%d)", label, resp.status_code, wait, attempt, self._max_attempts)
                self._sleep(wait)
                continue
            log.info("%s: HTTP %d", label, resp.status_code)
            return resp

    def _backoff(self, attempt: int, retry_after: float | None) -> float:
        if retry_after is not None:
            return min(retry_after, self._max_backoff)
        return min(self._max_backoff, (2 ** (attempt - 1)) + random.uniform(0, 1))

    def _check_graph_url(self, url: str) -> None:
        p = urlparse(url)
        if p.scheme != "https" or p.hostname not in (GRAPH_HOST, self._base_host):
            raise GraphError("nextLink가 Graph 주소가 아닙니다. 토큰을 보내지 않고 중단합니다.")

    # -- 보고서 ------------------------------------------------------------
    def report_url(self, report: str, period: str, fmt: str) -> str:
        if report not in REPORT_PATHS:
            raise GraphError(f"알 수 없는 보고서: {report}")
        if period not in VALID_PERIODS[report]:
            raise GraphError(f"{report}는 period={period}를 지원하지 않습니다.")
        url = self._base + REPORT_PATHS[report].format(period=period)
        if fmt == "json":
            url += "?$format=application/json"
        return url

    def fetch_csv(self, report: str, period: str) -> tuple[list[str], list[dict[str, str]]]:
        """CSV 보고서 → (헤더, 행). 302면 Location을 인증 없이 받는다."""
        label = f"{report}(period='{period}') CSV"
        resp = self._send(self.report_url(report, period, "csv"), auth=True, label=label)
        if resp.status_code in (301, 302, 303, 307, 308):
            location = resp.headers.get("Location")
            if not location or urlparse(location).scheme != "https":
                raise GraphError(f"{label}: 리디렉션 주소가 없거나 https가 아닙니다.")
            resp = self._send(location, auth=False, label=f"{label} 다운로드")
        if resp.status_code != 200:
            raise GraphError(f"{label}: HTTP {resp.status_code} {_graph_error_code(resp)}")
        text = resp.content.decode("utf-8-sig")
        reader = csv.reader(io.StringIO(text))
        try:
            headers = [h.strip() for h in next(reader)]
        except StopIteration:
            return [], []
        rows = [dict(zip(headers, r)) for r in reader if r]
        log.info("%s: %d행", label, len(rows))
        return headers, rows

    def iter_json(self, report: str, period: str) -> Iterator[dict[str, Any]]:
        """JSON 보고서의 value 항목을 페이지를 넘기며 돌려준다."""
        url: str | None = self.report_url(report, period, "json")
        label = f"{report}(period='{period}') JSON"
        pages = 0
        while url:
            resp = self._send(url, auth=True, label=f"{label} p{pages + 1}")
            if resp.status_code != 200:
                raise GraphError(f"{label}: HTTP {resp.status_code} {_graph_error_code(resp)}")
            body = resp.json()
            pages += 1
            yield from body.get("value", [])
            url = body.get("@odata.nextLink")
            if url:
                self._check_graph_url(url)

    def fetch_json(self, report: str, period: str) -> tuple[list[str], list[dict[str, str]]]:
        """JSON 보고서 → CSV 열 이름 기준 (헤더, 행)으로 바꾼다(가명처리 코드가 같은 경로를 쓰게).

        JSON 속성 이름이 문서의 CSV 열과 맞지 않으면 그 열은 '없는 열'로 취급한다(0으로 채우지 않음).
        """
        days = int(period[1:])
        rows = [json_row_to_csv(item, HEADERS_FOR[report], days) for item in self.iter_json(report, period)]
        present = {h for r in rows for h in r}
        headers = [h for h in HEADERS_FOR[report] if h in present]
        log.info("%s(period='%s') JSON: %d행, 열 %d개", report, period, len(rows), len(headers))
        return headers, rows

    def fetch(self, report: str, period: str, fmt: str = "csv") -> tuple[list[str], list[dict[str, str]]]:
        return self.fetch_json(report, period) if fmt == "json" else self.fetch_csv(report, period)


def _graph_error_code(resp: httpx.Response) -> str:
    try:
        return str(resp.json().get("error", {}).get("code", ""))
    except Exception:  # noqa: BLE001
        return ""


def json_row_to_csv(item: dict[str, Any], headers: list[str], days: int) -> dict[str, str]:
    """JSON 항목(camelCase, 기간별 중첩 배열) → CSV 열 이름 dict.

    'powerPointWindows' 와 'PowerPoint (Windows)' 처럼 영숫자만 남긴 소문자 키가 같으면 같은 열로 본다.
    중첩 배열(details 등)에서는 요청한 기간(reportPeriod)과 같은 항목을 고른다.
    """
    flat: dict[str, Any] = {k: v for k, v in item.items() if not isinstance(v, (list, dict))}
    for key in NESTED_PERIOD_KEYS:
        nested = item.get(key)
        if isinstance(nested, list) and nested:
            chosen = next((n for n in nested if isinstance(n, dict) and str(n.get("reportPeriod")) == str(days)), nested[0])
            if isinstance(chosen, dict):
                flat.update({k: v for k, v in chosen.items() if not isinstance(v, (list, dict))})
    by_norm = {schema.normalize_key(k): v for k, v in flat.items()}
    out: dict[str, str] = {}
    for h in headers:
        v = by_norm.get(schema.normalize_key(h))
        if v is None:
            if h == "Report Period":
                v = days
            else:
                continue
        out[h] = ("Yes" if v else "No") if isinstance(v, bool) else str(v)
    return out


# ---------------------------------------------------------------------------
# 실데이터 수집 → 가명 배치
# ---------------------------------------------------------------------------
DEFAULT_PULL = {
    schema.COPILOT_REPORT: ["D7", "D28", "D90", "D180"],
    schema.M365_APP_REPORT: ["D7", "D30", "D90", "D180"],
    schema.TEAMS_REPORT: ["D7", "D30", "D90", "D180"],
}


def pull_batch(client: GraphReportsClient, pseudo, fmt: str = "csv",
               plan: dict[str, list[str]] | None = None):
    """보고서를 받아 즉시 가명 배치로 바꾼다. 원본 행 목록은 함수 안에서만 존재한다."""
    from .privacy import ReportBatch, add_rows, classify_headers

    batch = ReportBatch()
    # Copilot을 먼저 받아 라이선스 사용자 집합을 만든다.
    for report in (schema.COPILOT_REPORT, schema.M365_APP_REPORT, schema.TEAMS_REPORT):
        for period in (plan or DEFAULT_PULL)[report]:
            headers, rows = client.fetch(report, period, fmt)
            if not rows:
                log.warning("%s(period='%s'): 행이 없습니다.", report, period)
                continue
            kind = classify_headers(headers) or {schema.COPILOT_REPORT: "copilot", schema.M365_APP_REPORT: "m365app",
                                                 schema.TEAMS_REPORT: "teams"}[report]
            add_rows(batch, kind, headers, rows, pseudo)
            rows.clear()
            del rows
    return batch
