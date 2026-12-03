"""주간 Copilot 도입 요약을 Teams 채널에 Adaptive Card(1.5)로 게시한다.

흐름: 도입 지표 API(읽기 전용, JSON) → 카드 작성 → Teams Workflows의
"When a Teams webhook request is received" 트리거 URL로 POST.

- 표준 라이브러리만 쓴다. adoption-kit의 다른 모듈은 import하지 않고 HTTP로만 읽는다.
- 환경 변수
    ADOPTION_API_BASE      지표 API 주소 (기본 http://127.0.0.1:8000)
    TEAMS_WORKFLOW_URL     Workflows 웹훅 URL. 비밀값이다(URL만 알면 누구나 게시 가능).
                           로그·오류 메시지·예외 어디에도 출력하지 않는다.
    ADOPTION_DASHBOARD_URL 카드의 "대시보드 열기" 링크 (기본: ADOPTION_API_BASE + "/")
- 요청 본문 형식(Microsoft Learn, Teams 커넥터 참조 "Microsoft Teams Webhook" 절):
    {"type": "message",
     "attachments": [{"contentType": "application/vnd.microsoft.card.adaptive",
                      "contentUrl": null, "content": {...Adaptive Card...}}]}
  https://learn.microsoft.com/en-us/connectors/teams/#microsoft-teams-webhook
- Workflows 웹훅 메시지 한도 28 KB, 초당 4건 초과 시 제한(429) → 지수 백오프로 재시도.
  https://learn.microsoft.com/en-us/microsoftteams/platform/webhooks-and-connectors/how-to/add-incoming-webhook

사용:
    python -m notify.digest --dry-run          # 카드 JSON만 출력 (게시 안 함)
    TEAMS_WORKFLOW_URL=... python -m notify.digest
"""

from __future__ import annotations

import argparse
import http.client
import json
import logging
import os
import random
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Callable

log = logging.getLogger("notify.digest")

DEFAULT_API_BASE = "http://127.0.0.1:8000"
PERIODS = ("D7", "D28", "D90", "D180")
PERIOD_KO = {"D7": "최근 7일", "D28": "최근 28일", "D90": "최근 90일", "D180": "최근 180일"}
CARD_CONTENT_TYPE = "application/vnd.microsoft.card.adaptive"
MAX_PAYLOAD_BYTES = 28 * 1024  # Teams webhook message size limit
RETRY_STATUSES = {408, 429, 500, 502, 503, 504}
USER_AGENT = "adoption-kit-notify/1.0"
LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}

# Insight types in the order they become "이번 주 할 일" when the API returns several.
ACTION_PRIORITY = ("stalled", "not_started", "training_gap", "champion")
# Used only when the API returns fewer than three insights. Grounded in the Copilot
# Success Kit practices (champions, scenario-based training, office hours, leader message).
FALLBACK_ACTIONS = (
    ("오피스아워 열기", "정체 학교마다 2주에 한 번 30분 질의응답 시간을 엽니다."),
    ("시나리오 연수", "기능 소개 대신 가정통신문 초안, 협의회 회의록 요약 같은 실제 업무로 15분 실습을 합니다."),
    ("리더 메시지", "교육장·교장이 Copilot을 쓰는 목적과 기대를 직접 안내합니다."),
)


class DigestError(RuntimeError):
    """사용자에게 보여 줄 한국어 메시지를 담는다. 비밀값(URL)은 절대 넣지 않는다."""

    def __init__(self, message: str, exit_code: int = 1, code: str | None = None):
        super().__init__(message)
        self.exit_code = exit_code
        self.code = code


# ---------------------------------------------------------------------------
# HTTP
# ---------------------------------------------------------------------------
@dataclass
class HttpPolicy:
    timeout: float = 10.0
    retries: int = 3  # attempts after the first one
    backoff: float = 1.0  # seconds; doubles each retry, plus jitter
    max_wait: float = 30.0
    sleep: Callable[[float], None] = field(default=time.sleep, repr=False)

    def wait(self, attempt: int, retry_after: str | None) -> None:
        delay = self.backoff * (2 ** attempt) + random.uniform(0, self.backoff / 2)
        if retry_after:
            try:
                delay = max(delay, float(retry_after))
            except ValueError:
                pass  # HTTP-date form: fall back to backoff
        self.sleep(min(delay, self.max_wait))


def _describe_target(url: str) -> str:
    """Host only, for logs about the (non-secret) API. Never used for the webhook URL."""
    p = urllib.parse.urlsplit(url)
    return f"{p.scheme}://{p.netloc}"


def get_json(base: str, path: str, params: dict[str, Any] | None, policy: HttpPolicy) -> dict[str, Any]:
    """GET {base}{path}?params and return JSON. Retries timeouts, connection errors, 429/5xx."""
    query = urllib.parse.urlencode({k: v for k, v in (params or {}).items() if v is not None})
    url = f"{base.rstrip('/')}{path}" + (f"?{query}" if query else "")
    last: str = ""
    for attempt in range(policy.retries + 1):
        req = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": USER_AGENT})
        try:
            with urllib.request.urlopen(req, timeout=policy.timeout) as res:
                return json.loads(res.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            body = _read_error_body(e)
            if e.code in RETRY_STATUSES and attempt < policy.retries:
                log.warning("지표 API %s %s 응답 %s, 재시도 %d/%d", _describe_target(base), path, e.code, attempt + 1, policy.retries)
                policy.wait(attempt, e.headers.get("Retry-After") if e.headers else None)
                continue
            msg = body.get("error") if isinstance(body, dict) else None
            raise DigestError(
                f"지표 API 오류({path}, HTTP {e.code}): {msg or '응답을 해석할 수 없습니다.'}",
                exit_code=1,
                code=body.get("code") if isinstance(body, dict) else None,
            ) from None
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as e:
            last = type(e).__name__ if not getattr(e, "reason", None) else str(e.reason)
            if attempt < policy.retries:
                log.warning("지표 API %s 연결 실패(%s), 재시도 %d/%d", _describe_target(base), last, attempt + 1, policy.retries)
                policy.wait(attempt, None)
                continue
        except json.JSONDecodeError:
            raise DigestError(f"지표 API 응답이 JSON이 아닙니다({path}).") from None
    raise DigestError(f"지표 API에 연결하지 못했습니다({_describe_target(base)}{path}): {last}", exit_code=1)


def _read_error_body(e: urllib.error.HTTPError) -> Any:
    try:
        return json.loads(e.read().decode("utf-8"))
    except Exception:  # noqa: BLE001 - error body is best effort
        return None


def validate_webhook_url(url: str | None) -> str:
    if not url:
        raise DigestError("TEAMS_WORKFLOW_URL 환경 변수가 없습니다. --dry-run으로 카드만 확인하거나 웹훅 URL을 설정하세요.", exit_code=2)
    p = urllib.parse.urlsplit(url)
    try:
        p.port  # noqa: B018 - raises ValueError for a non-numeric/out-of-range port
    except ValueError:
        raise DigestError("TEAMS_WORKFLOW_URL 형식이 잘못됐습니다(값은 보안상 출력하지 않습니다).", exit_code=2) from None
    if p.scheme == "https" and p.netloc:
        return url
    if p.scheme == "http" and p.hostname in LOCAL_HOSTS:
        return url  # local mock receiver in tests
    raise DigestError("TEAMS_WORKFLOW_URL은 https 주소여야 합니다(값은 보안상 출력하지 않습니다).", exit_code=2)


def post_to_workflow(webhook_url: str, payload: dict[str, Any], policy: HttpPolicy) -> int:
    """POST the payload to the Workflows trigger. Returns the HTTP status (2xx).

    The URL embeds a signature (sig=...) and works as a bearer secret, so it never appears
    in logs or exceptions. Retries 408/429/5xx and network errors with exponential backoff,
    honouring Retry-After. Note: a retry after an ambiguous timeout can post twice; for a
    weekly digest a rare duplicate is better than a missed post.
    """
    url = validate_webhook_url(webhook_url)
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    if len(data) > MAX_PAYLOAD_BYTES:
        raise DigestError(f"카드가 Teams 웹훅 한도(28 KB)를 넘습니다: {len(data)} bytes", exit_code=3)
    last = ""
    for attempt in range(policy.retries + 1):
        req = urllib.request.Request(
            url,
            data=data,
            method="POST",
            headers={"Content-Type": "application/json; charset=utf-8", "User-Agent": USER_AGENT},
        )
        try:
            with urllib.request.urlopen(req, timeout=policy.timeout) as res:
                log.info("Workflows 웹훅 게시 완료(HTTP %s, %d bytes)", res.status, len(data))
                return res.status
        except urllib.error.HTTPError as e:
            last = f"HTTP {e.code}"
            if e.code in RETRY_STATUSES and attempt < policy.retries:
                log.warning("Workflows 웹훅 응답 %s, 재시도 %d/%d", e.code, attempt + 1, policy.retries)
                policy.wait(attempt, e.headers.get("Retry-After") if e.headers else None)
                continue
            if e.code not in RETRY_STATUSES:
                raise DigestError(
                    f"Workflows 웹훅이 요청을 거부했습니다({last}). 흐름이 꺼졌거나 URL이 바뀌었는지, "
                    "트리거의 '누가 흐름을 실행할 수 있는지' 설정을 확인하세요.",
                    exit_code=3,
                ) from None
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as e:
            # str(e) for URLError never contains the URL, but keep only the class/reason anyway.
            last = type(e).__name__ if not getattr(e, "reason", None) else type(e.reason).__name__
            if attempt < policy.retries:
                log.warning("Workflows 웹훅 연결 실패(%s), 재시도 %d/%d", last, attempt + 1, policy.retries)
                policy.wait(attempt, None)
                continue
        except (ValueError, http.client.HTTPException) as e:  # e.g. InvalidURL echoes part of the URL
            raise DigestError(f"TEAMS_WORKFLOW_URL 형식이 잘못됐습니다({type(e).__name__}).", exit_code=2) from None
    raise DigestError(f"Workflows 웹훅 게시 실패({last}, {policy.retries + 1}회 시도).", exit_code=3)


# ---------------------------------------------------------------------------
# Data
# ---------------------------------------------------------------------------
@dataclass
class DigestData:
    period: str
    summary: dict[str, Any]
    stalled: list[dict[str, Any]]
    stalled_total: int
    champions: list[dict[str, Any]]
    champions_total: int
    insights: list[dict[str, Any]]
    school_note: str | None = None  # set when the API has no school breakdown


def collect(api_base: str, period: str, policy: HttpPolicy) -> DigestData:
    if period not in PERIODS:
        raise DigestError(f"period는 {', '.join(PERIODS)} 중 하나여야 합니다.", exit_code=2)
    summary = get_json(api_base, "/api/v1/summary", {"period": period}, policy)
    note = None
    try:
        stalled = get_json(api_base, "/api/v1/schools",
                           {"period": period, "status": "stalled", "sort": "trendDelta", "order": "asc", "limit": 3}, policy)
        champs = get_json(api_base, "/api/v1/schools",
                          {"period": period, "status": "leading", "sort": "habitualRate", "order": "desc", "limit": 3}, policy)
    except DigestError as e:
        if e.code != "school_breakdown_unavailable":
            raise
        note = "보고서의 사용자 이름이 숨김 처리되어 학교별 집계가 없습니다. 교육청 전체 요약만 표시합니다."
        stalled = champs = {"items": [], "total": 0}
    insights = get_json(api_base, "/api/v1/insights", {"period": period, "limit": 20}, policy)
    return DigestData(
        period=period,
        summary=summary,
        stalled=list(stalled.get("items", []))[:3],
        stalled_total=int(stalled.get("total", 0) or 0),
        champions=list(champs.get("items", []))[:3],
        champions_total=int(champs.get("total", 0) or 0),
        insights=list(insights.get("items", [])),
        school_note=note,
    )


def pick_actions(insights: list[dict[str, Any]], n: int = 3) -> list[tuple[str, str]]:
    """One action per insight type in ACTION_PRIORITY order, then fill with fallbacks."""
    chosen: list[tuple[str, str]] = []
    for t in ACTION_PRIORITY:
        for ins in insights:
            if ins.get("type") == t and ins.get("action_ko"):
                chosen.append((str(ins.get("title_ko") or ""), str(ins["action_ko"])))
                break
        if len(chosen) == n:
            return chosen
    for fb in FALLBACK_ACTIONS:
        if len(chosen) == n:
            break
        chosen.append(fb)
    return chosen


# ---------------------------------------------------------------------------
# Formatting (rates are percentages 0-100, deltas percentage points: PLAN.md contract
# as implemented by adoption-kit)
# ---------------------------------------------------------------------------
def fmt_pct(v: Any) -> str:
    return "비공개" if v is None else f"{float(v):.1f}%"


def fmt_pp(v: Any) -> str:
    if v is None:
        return "-"
    v = float(v)
    sign = "+" if v > 0 else ("−" if v < 0 else "±")
    return f"{sign}{abs(v):.1f}%p"


def fmt_int(v: Any) -> str:
    return "-" if v is None else f"{int(v):,}"


def fmt_num(v: Any) -> str:
    return "-" if v is None else f"{float(v):.1f}"


def fmt_date(iso: str | None) -> str:
    if not iso:
        return "-"
    try:
        return datetime.fromisoformat(iso.replace("Z", "+00:00")).strftime("%Y-%m-%d")
    except ValueError:
        return iso[:10]


def delta_color(v: Any) -> str:
    if v is None or float(v) == 0:
        return "Default"
    return "Good" if float(v) > 0 else "Attention"


# ---------------------------------------------------------------------------
# Adaptive Card 1.5
# ---------------------------------------------------------------------------
def _text(text: str, **kw: Any) -> dict[str, Any]:
    return {"type": "TextBlock", "text": text, "wrap": True, **kw}


def _kpi(label: str, value: str, sub: str, sub_color: str | None = None) -> dict[str, Any]:
    sub_style: dict[str, Any] = {"color": sub_color} if sub_color and sub_color != "Default" else {"isSubtle": True}
    return {
        "type": "Column",
        "width": "stretch",
        "items": [
            _text(label, size="Small", isSubtle=True),
            _text(value, size="ExtraLarge", weight="Bolder", spacing="None"),
            _text(sub, size="Small", spacing="None", **sub_style),
        ],
    }


def _section_title(text: str, color: str) -> dict[str, Any]:
    return _text(text, size="Medium", weight="Bolder", color=color, separator=True, spacing="Medium")


def _school_row(s: dict[str, Any], highlight: str) -> dict[str, Any]:
    # School names already end in 초등학교/중학교/고등학교, so the level is not repeated.
    if s.get("suppressed"):
        metrics = "비공개(k 미만)"
        trend = ""
    else:
        metrics = f"활성 {fmt_pct(s.get('activeRate'))} · 습관화 {fmt_pct(s.get('habitualRate'))}"
        trend = f"전주 대비 {fmt_pp(s.get('trendDelta'))}"
    right = [_text(metrics, horizontalAlignment="Right", size="Small")]
    if trend:
        right.append(_text(trend, horizontalAlignment="Right", size="Small", spacing="None",
                           color=delta_color(s.get("trendDelta")) if highlight == "stalled" else "Default"))
    return {
        "type": "ColumnSet",
        "spacing": "Small",
        "columns": [
            {"type": "Column", "width": "stretch", "verticalContentAlignment": "Center", "items": [
                _text(f"{s.get('name', '-')}", weight="Bolder"),
                _text(f"라이선스 {fmt_int(s.get('licensedUsers'))}명", size="Small", isSubtle=True, spacing="None"),
            ]},
            {"type": "Column", "width": "auto", "verticalContentAlignment": "Center", "items": right},
        ],
    }


def build_card(d: DigestData, dashboard_url: str) -> dict[str, Any]:
    s = d.summary
    synthetic = s.get("dataMode") == "synthetic"
    k = s.get("kAnonymity")
    k_text = f"k={k}" if isinstance(k, int) else "k"

    header_items: list[dict[str, Any]] = [
        _text("주간 Copilot 도입 요약", size="Large", weight="Bolder"),
        _text(f"{s.get('district', '-')} · {PERIOD_KO.get(d.period, d.period)} · {fmt_date(s.get('generatedAt'))} 집계",
              isSubtle=True, spacing="None"),
    ]
    if synthetic:
        header_items.append(_text("합성(가상) 데이터 데모입니다. 실제 학교·교직원 정보가 아닙니다.",
                                  size="Small", color="Warning", spacing="Small"))

    body: list[dict[str, Any]] = [
        {"type": "Container", "style": "emphasis", "bleed": True, "items": header_items},
        {
            "type": "ColumnSet",
            "spacing": "Medium",
            "columns": [
                _kpi("활성률", fmt_pct(s.get("activeRate")), f"전주 대비 {fmt_pp(s.get('weekOverWeekDelta'))}",
                     delta_color(s.get("weekOverWeekDelta"))),
                _kpi("습관화율", fmt_pct(s.get("habitualRate")), "28일 중 8일 이상"),
            ],
        },
        {
            "type": "ColumnSet",
            "spacing": "Small",
            "columns": [
                _kpi("활성 사용자", f"{fmt_int(s.get('activeUsers'))}명", f"라이선스 {fmt_int(s.get('licensedUsers'))}명"),
                _kpi("1인당 프롬프트", fmt_num(s.get("promptsPerActiveUser")), f"학교 {fmt_int(s.get('schoolCount'))}곳"),
            ],
        },
    ]

    # Stalled
    title = "정체 학교 TOP 3" + (f" (전체 {d.stalled_total}곳, 하락 폭 큰 순)" if d.stalled_total else "")
    body.append(_section_title(title, "Warning"))
    if d.school_note:
        body.append(_text(d.school_note, size="Small", isSubtle=True))
    elif d.stalled:
        body.extend(_school_row(x, "stalled") for x in d.stalled)
    else:
        body.append(_text("정체 학교가 없습니다.", size="Small", isSubtle=True))

    # Champions
    title = "챔피언 학교 TOP 3" + (f" (전체 {d.champions_total}곳, 습관화율 높은 순)" if d.champions_total else "")
    body.append(_section_title(title, "Good"))
    if d.school_note:
        body.append(_text(d.school_note, size="Small", isSubtle=True))
    elif d.champions:
        body.extend(_school_row(x, "champion") for x in d.champions)
    else:
        body.append(_text("아직 선도 기준(활성 60%·습관화 35% 이상)을 넘은 학교가 없습니다.", size="Small", isSubtle=True))

    # Actions
    body.append(_section_title("이번 주 할 일 3가지", "Accent"))
    for i, (t, a) in enumerate(pick_actions(d.insights), start=1):
        body.append(_text(f"**{i}. {t}**" if t else f"**{i}.**", spacing="Small"))
        body.append(_text(a, size="Small", spacing="None"))

    body.append(_text(f"학교 단위 집계입니다. 라이선스 사용자 {k_text}명 미만 학교는 비율을 숨깁니다.",
                      size="Small", isSubtle=True, separator=True, spacing="Medium"))
    body.append(_text("개인 교직원·학생 데이터는 담지 않습니다.", size="Small", isSubtle=True, spacing="None"))

    fallback = (f"주간 Copilot 도입 요약 ({PERIOD_KO.get(d.period, d.period)}): 활성률 {fmt_pct(s.get('activeRate'))}, "
                f"습관화율 {fmt_pct(s.get('habitualRate'))}, 정체 {d.stalled_total}곳, 챔피언 {d.champions_total}곳.")
    return {
        "type": "AdaptiveCard",
        "$schema": "http://adaptivecards.io/schemas/adaptive-card.json",
        "version": "1.5",
        "lang": "ko",
        "fallbackText": fallback,
        "body": body,
        "actions": [{"type": "Action.OpenUrl", "title": "대시보드 열기", "url": dashboard_url}],
    }


def build_payload(card: dict[str, Any]) -> dict[str, Any]:
    """Envelope expected by the Workflows 'When a Teams webhook request is received' trigger."""
    return {
        "type": "message",
        "attachments": [{"contentType": CARD_CONTENT_TYPE, "contentUrl": None, "content": card}],
    }


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def parse_args(argv: list[str] | None) -> argparse.Namespace:
    p = argparse.ArgumentParser(prog="python -m notify.digest", description="주간 Copilot 도입 요약을 Teams 채널에 게시합니다.")
    p.add_argument("--dry-run", action="store_true", help="게시하지 않고 웹훅 요청 본문(JSON)을 출력")
    p.add_argument("--period", default="D28", choices=PERIODS, help="집계 기간 (기본 D28)")
    p.add_argument("--api-base", default=os.environ.get("ADOPTION_API_BASE", DEFAULT_API_BASE), help="지표 API 주소")
    p.add_argument("--dashboard-url", default=os.environ.get("ADOPTION_DASHBOARD_URL"), help="카드의 대시보드 링크")
    p.add_argument("--timeout", type=float, default=10.0, help="요청당 제한 시간(초)")
    p.add_argument("--retries", type=int, default=3, help="실패 시 재시도 횟수")
    p.add_argument("--out", help="요청 본문 JSON을 이 파일에도 저장")
    p.add_argument("-v", "--verbose", action="store_true")
    return p.parse_args(argv)


def main(argv: list[str] | None = None, *, policy: HttpPolicy | None = None) -> int:
    args = parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(levelname)s %(name)s: %(message)s", stream=sys.stderr)
    policy = policy or HttpPolicy(timeout=args.timeout, retries=max(0, args.retries))
    dashboard = args.dashboard_url or f"{args.api_base.rstrip('/')}/"
    try:
        if not args.dry_run:
            validate_webhook_url(os.environ.get("TEAMS_WORKFLOW_URL"))  # fail fast before API calls
        data = collect(args.api_base, args.period, policy)
        payload = build_payload(build_card(data, dashboard))
        text = json.dumps(payload, ensure_ascii=False, indent=2)
        if args.out:
            with open(args.out, "w", encoding="utf-8") as f:
                f.write(text + "\n")
        if args.dry_run:
            print(text)
            log.info("dry-run: 게시하지 않았습니다(%d bytes).", len(text.encode("utf-8")))
            return 0
        if not dashboard.startswith("https://"):
            log.warning("대시보드 링크가 https가 아닙니다. Teams 사용자가 열 수 있도록 ADOPTION_DASHBOARD_URL을 설정하세요.")
        post_to_workflow(os.environ["TEAMS_WORKFLOW_URL"], payload, policy)
        return 0
    except DigestError as e:
        log.error("%s", e)
        return e.exit_code
    except Exception as e:  # noqa: BLE001 - last line of defence so no traceback can print the secret
        log.error("예상하지 못한 오류(%s): %s", type(e).__name__, redact(str(e), os.environ.get("TEAMS_WORKFLOW_URL")))
        return 1


def redact(text: str, secret: str | None) -> str:
    """Remove the webhook URL and its pieces (host, port, path, query and its values)."""
    if not secret:
        return text
    p = urllib.parse.urlsplit(secret)
    parts = {secret, p.netloc, p.path, p.query, p.netloc + p.path}
    parts |= set(p.netloc.split(":"))
    parts |= {v for _, v in urllib.parse.parse_qsl(p.query, keep_blank_values=True)}
    for part in sorted({x for x in parts if len(x) >= 4}, key=len, reverse=True):
        text = text.replace(part, "[REDACTED]")
    return text


if __name__ == "__main__":
    sys.exit(main())
