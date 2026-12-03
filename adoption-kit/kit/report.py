"""교육청 보고서: 인쇄용(A4) 단일 HTML 파일 하나. 외부 CSS·JS·글꼴·이미지를 쓰지 않는다."""

from __future__ import annotations

from datetime import date
from html import escape
from pathlib import Path
from typing import Any

from . import schema
from .metrics import Metrics

STATUS_KO = {"leading": "선도", "growing": "성장", "stalled": "정체", "not_started": "미시작", None: "숨김"}
TYPE_KO = {"not_started": "미시작", "stalled": "정체", "training_gap": "연수 공백", "champion": "챔피언 후보"}


def _n(x: int | None) -> str:
    return "-" if x is None else f"{x:,}"


def _p(x: float | None) -> str:
    return "-" if x is None else f"{x:.1f}%"


def _pp(x: float | None) -> str:
    if x is None:
        return "-"
    return "0.0%p" if x == 0 else f"{x:+.1f}%p"


def _num(x: float | None) -> str:
    return "-" if x is None else f"{x:.1f}"


def _date_ko(iso: str) -> str:
    d = date.fromisoformat(iso[:10])
    return f"{d.year}년 {d.month}월 {d.day}일"


def trend_svg(points: list[dict[str, Any]], width: int = 360, height: int = 190, label: str = "주간 활성률") -> str:
    """주간 활성률 꺾은선(인라인 SVG). 값이 없는 주는 선을 끊는다."""
    pad_l, pad_r, pad_t, pad_b = 34, 14, 10, 24
    w, h = width - pad_l - pad_r, height - pad_t - pad_b
    vals = [p["activeRate"] for p in points]
    top = max([v for v in vals if v is not None] + [10])
    top = min(100, ((int(top) // 10) + 1) * 10)
    n = max(1, len(points) - 1)

    def xy(i: int, v: float) -> tuple[float, float]:
        return pad_l + w * i / n, pad_t + h * (1 - v / top)

    grid = []
    for g in range(0, top + 1, 10 if top <= 50 else 20):
        y = pad_t + h * (1 - g / top)
        grid.append(f'<line x1="{pad_l}" y1="{y:.1f}" x2="{width - pad_r}" y2="{y:.1f}" class="grid"/>'
                    f'<text x="{pad_l - 6}" y="{y + 3:.1f}" class="axis" text-anchor="end">{g}%</text>')
    segs, cur = [], []
    for i, v in enumerate(vals):
        if v is None:
            if cur:
                segs.append(cur)
            cur = []
        else:
            cur.append(xy(i, v))
    if cur:
        segs.append(cur)
    lines = "".join('<polyline class="line" points="' + " ".join(f"{x:.1f},{y:.1f}" for x, y in s) + '"/>' for s in segs)
    dots = "".join(f'<circle class="dot" cx="{x:.1f}" cy="{y:.1f}" r="2.6"/>' for s in segs for x, y in s)
    ticks = []
    for i, p in enumerate(points):
        if i % 2 == 1 or i == len(points) - 1:
            x = pad_l + w * i / n
            d = date.fromisoformat(p["week"])
            anchor = "end" if i == len(points) - 1 else "middle"
            ticks.append(f'<text x="{x + (4 if anchor == "end" else 0):.1f}" y="{height - 7}" class="axis" text-anchor="{anchor}">{d.month}/{d.day}</text>')
    desc = ", ".join(f"{p['week']} {_p(p['activeRate'])}" for p in points)
    return (f'<svg class="chart" viewBox="0 0 {width} {height}" role="img" aria-label="{escape(label)}">'
            f"<title>{escape(label)}</title><desc>{escape(desc)}</desc>"
            + "".join(grid) + lines + dots + "".join(ticks) + "</svg>")


def funnel_html(licensed: int, active: int | None, habitual_rate: float | None, active_rate: float | None) -> str:
    habitual = round(licensed * habitual_rate / 100) if habitual_rate is not None else None
    rows = [("라이선스 사용자", licensed, 100.0), ("활성 사용자", active, active_rate), ("습관 사용자(주 2회+)", habitual, habitual_rate)]
    out = []
    for name, count, rate in rows:
        width = 0 if rate is None else max(1.5, rate)
        out.append(f'<div class="frow"><div class="flabel">{escape(name)}</div>'
                   f'<div class="fbar"><span style="width:{width:.1f}%"></span></div>'
                   f'<div class="fval">{_n(count)}명 · {_p(rate)}</div></div>')
    return '<div class="funnel">' + "".join(out) + "</div>"


def _school_table(items: list[dict[str, Any]], caption: str) -> str:
    if not items:
        return f"<p class='muted'>{escape(caption)}: 해당 학교가 없습니다.</p>"
    head = ("<tr><th scope='col'>학교</th><th scope='col'>학교급</th><th scope='col' class='r'>라이선스</th>"
            "<th scope='col' class='r'>활성률</th><th scope='col' class='r'>습관화율</th><th scope='col' class='r'>전주 대비</th>"
            "<th scope='col'>상태</th></tr>")
    body = "".join(
        f"<tr><td>{escape(s['name'])}</td><td>{schema.LEVEL_KO[s['level']]}</td><td class='r'>{_n(s['licensedUsers'])}</td>"
        f"<td class='r'>{_p(s['activeRate'])}</td><td class='r'>{_p(s['habitualRate'])}</td><td class='r'>{_pp(s['trendDelta'])}</td>"
        f"<td><span class='badge {s['status'] or 'hidden'}'>{STATUS_KO[s['status']]}</span></td></tr>"
        for s in items
    )
    return f"<table><caption>{escape(caption)}</caption><thead>{head}</thead><tbody>{body}</tbody></table>"


CSS = """
@page { size: A4; margin: 15mm 14mm 16mm; }
* { box-sizing: border-box; }
body { margin: 0; color: #1b2430; font: 10.5pt/1.55 "Apple SD Gothic Neo", "Malgun Gothic", "Noto Sans KR", system-ui, sans-serif; background: #fff; }
main { max-width: 182mm; margin: 0 auto; padding: 8mm 0; }
h1 { font-size: 18pt; margin: 0 0 2mm; color: #0b3a6e; letter-spacing: -0.02em; }
h2 { font-size: 12.5pt; margin: 7mm 0 2.5mm; padding-bottom: 1.5mm; border-bottom: 1.5px solid #0b3a6e; color: #0b3a6e; }
h3 { font-size: 11pt; margin: 4mm 0 1.5mm; }
p { margin: 1.5mm 0; }
.meta { color: #4a5565; font-size: 9.5pt; }
.banner { margin: 4mm 0; padding: 2.5mm 3.5mm; border: 1.5px solid #b45309; background: #fff7ed; color: #7c2d12; font-weight: 700; border-radius: 2mm; }
.cards { display: grid; grid-template-columns: repeat(5, 1fr); gap: 2.5mm; margin: 3mm 0; }
.card { border: 1px solid #c9d3df; border-radius: 2mm; padding: 2.5mm 3mm; }
.card .k { font-size: 8.5pt; color: #4a5565; }
.card .v { font-size: 15pt; font-weight: 700; color: #0b3a6e; }
.card .s { font-size: 8.5pt; color: #4a5565; }
.funnel { margin: 2mm 0 1mm; }
.frow { display: grid; grid-template-columns: 1fr auto; grid-template-areas: "label val" "bar bar"; gap: 0.8mm 3mm; margin: 2mm 0; }
.flabel { grid-area: label; font-weight: 700; }
.fval { grid-area: val; }
.fbar { grid-area: bar; height: 4.5mm; background: #e8eef5; border-radius: 1mm; overflow: hidden; }
.fbar span { display: block; height: 100%; background: #1d5fa8; }
.frow:nth-child(3) .fbar span { background: #0f766e; }
.fval { text-align: right; font-variant-numeric: tabular-nums; }
table { width: 100%; border-collapse: collapse; margin: 2mm 0 3mm; font-size: 9.5pt; page-break-inside: auto; }
caption { text-align: left; font-weight: 700; margin-bottom: 1mm; }
th, td { border-bottom: 1px solid #d8dee6; padding: 1.4mm 1.8mm; text-align: left; vertical-align: top; }
th { background: #f1f5f9; font-weight: 700; }
tr { page-break-inside: avoid; }
.r { text-align: right; font-variant-numeric: tabular-nums; }
.badge { display: inline-block; padding: 0 2mm; border-radius: 1mm; font-size: 8.5pt; font-weight: 700; border: 1px solid; }
.badge.leading { color: #065f46; border-color: #10b981; background: #ecfdf5; }
.badge.growing { color: #1e40af; border-color: #60a5fa; background: #eff6ff; }
.badge.stalled { color: #92400e; border-color: #f59e0b; background: #fffbeb; }
.badge.not_started { color: #991b1b; border-color: #f87171; background: #fef2f2; }
.badge.hidden { color: #374151; border-color: #9ca3af; background: #f3f4f6; }
.chart { width: 100%; height: auto; max-height: 70mm; }
.chart .grid { stroke: #e2e8f0; stroke-width: 1; }
.chart .axis { fill: #4a5565; font-size: 10px; }
.chart .line { fill: none; stroke: #1d5fa8; stroke-width: 2.2; }
.chart .dot { fill: #1d5fa8; }
.actions li { margin: 1.5mm 0; page-break-inside: avoid; }
.actions .t { font-weight: 700; }
.muted { color: #4a5565; }
.method { font-size: 9.5pt; }
.method dt { font-weight: 700; margin-top: 2mm; }
.method dd { margin: 0.5mm 0 0 0; }
.two { display: grid; grid-template-columns: 1fr 1fr; gap: 5mm; }
footer { margin-top: 8mm; font-size: 8.5pt; color: #4a5565; border-top: 1px solid #d8dee6; padding-top: 2mm; }
@media print { .noprint { display: none; } h2 { page-break-after: avoid; } .pb { page-break-before: always; } }
@media screen { body { background: #eef2f6; } main { background: #fff; padding: 12mm 14mm; margin: 6mm auto; box-shadow: 0 1px 4px rgba(0,0,0,.12); } }
"""


def render_report(m: Metrics, period: str = "D28") -> str:
    r = m.compute(period)
    s = r["summary"]
    days = schema.API_PERIODS[period]
    synthetic = s["dataMode"] == "synthetic"
    title = "Microsoft 365 Copilot 도입 현황 보고 " + ("(합성 데이터)" if synthetic else "(가명처리·k-익명 집계)")
    schools = r["schools"]
    counts = {st: sum(1 for x in schools if x["status"] == st) for st in ("leading", "growing", "stalled", "not_started")}
    hidden = sum(1 for x in schools if x["suppressed"])
    k = s["kAnonymity"]
    th = m.cfg["status"]

    delta = s["weekOverWeekDelta"]
    if delta is None:
        trend_text = "전주와 비교할 주간 데이터는 아직 없습니다."
    elif delta == 0:
        trend_text = "활성률은 전주와 같습니다."
    else:
        trend_text = f"활성률은 전주보다 {abs(delta):.1f}%p {'올랐' if delta > 0 else '내렸'}습니다."
    narrative = (
        f"최근 {days}일 동안 Copilot 라이선스 사용자 {_n(s['licensedUsers'])}명 중 {_n(s['activeUsers'])}명({_p(s['activeRate'])})이 "
        f"Copilot을 한 번 이상 썼고, 최근 28일 중 8일 이상 쓴 습관 사용자는 {_p(s['habitualRate'])}입니다. {trend_text}"
    )
    if not m.concealed:
        narrative += (f" 학교 {s['schoolCount']}곳 가운데 선도 {counts['leading']}곳, 성장 {counts['growing']}곳, "
                      f"정체 {counts['stalled']}곳, 미시작 {counts['not_started']}곳이며, {hidden}곳은 인원이 적어(k={k}) 지표를 숨겼습니다.")

    cards = "".join(
        f"<div class='card'><div class='k'>{escape(kk)}</div><div class='v'>{escape(v)}</div><div class='s'>{escape(sub)}</div></div>"
        for kk, v, sub in [
            ("라이선스 사용자", _n(s["licensedUsers"]), f"학교 {s['schoolCount']}곳"),
            ("활성률", _p(s["activeRate"]), f"활성 {_n(s['activeUsers'])}명"),
            ("습관화율", _p(s["habitualRate"]), "28일 중 8일 이상"),
            ("1인당 프롬프트", _num(s["promptsPerActiveUser"]), f"활성 사용자, 최근 {days}일"),
            ("전주 대비", _pp(s["weekOverWeekDelta"]), "활성률 변화"),
        ]
    )

    level_rows = "".join(
        f"<tr><td>{schema.LEVEL_KO[lv]}</td><td class='r'>{_n(v['licensedUsers'])}</td><td class='r'>{_p(v['activeRate'])}</td>"
        f"<td class='r'>{_p(v['habitualRate'])}</td><td class='r'>{_num(v['promptsPerActiveUser'])}</td>"
        f"<td class='r'>{sum(1 for x in schools if x['level'] == lv)}</td></tr>"
        for lv, v in r["levels"].items()
    )
    level_table = ("<table><caption>학교급별 현황</caption><thead><tr><th scope='col'>학교급</th><th scope='col' class='r'>라이선스</th>"
                   "<th scope='col' class='r'>활성률</th><th scope='col' class='r'>습관화율</th><th scope='col' class='r'>활성 1인당 프롬프트</th>"
                   f"<th scope='col' class='r'>학교 수</th></tr></thead><tbody>{level_rows}</tbody></table>") if level_rows else ""

    stalled = sorted([x for x in schools if x["status"] == "stalled"], key=lambda x: (-x["licensedUsers"], x["name"]))[:10]
    not_started = sorted([x for x in schools if x["status"] == "not_started"], key=lambda x: (-x["licensedUsers"], x["name"]))[:10]
    leading = sorted([x for x in schools if x["status"] == "leading"], key=lambda x: (-(x["activeRate"] or 0), x["name"]))[:10]

    actions = []
    seen = set()
    for ins in r["insights"]:
        if ins["type"] in seen:
            continue
        seen.add(ins["type"])
        same = [i for i in r["insights"] if i["type"] == ins["type"]]
        scope = ", ".join(i["title_ko"] for i in same)
        actions.append(f"<li><span class='t'>[{TYPE_KO[ins['type']]}] </span>{escape(ins['action_ko'])}"
                       f"<br><span class='muted'>대상: {escape(scope)}</span></li>")
    actions_html = "<ol class='actions'>" + "".join(actions) + "</ol>" if actions else "<p class='muted'>권장 조치가 없습니다.</p>"

    notices = "".join(f"<li>{escape(n)}</li>" for n in m.meta.get("notices", []))
    school_sections = ""
    if m.concealed:
        school_sections = ("<h2>학교별 현황</h2><p>보고서의 사용자 이름이 숨김 처리되어 있어(관리 센터 기본값) 학교 명단과 결합할 수 없습니다. "
                           "이 보고서는 교육청 전체 지표만 담았습니다. 학교별 지표가 필요하면 '방법과 개인정보'의 설정 안내를 보세요.</p>")
    else:
        school_sections = (
            "<h2>3. 주의가 필요한 학교</h2>"
            + _school_table(stalled, f"정체 학교(라이선스 사용자 많은 순, 최대 10곳) — 전체 {counts['stalled']}곳")
            + _school_table(not_started, f"미시작 학교(최대 10곳) — 전체 {counts['not_started']}곳")
            + "<h2>4. 선도 학교(챔피언 후보)</h2>"
            + _school_table(leading, f"선도 학교(활성률 높은 순, 최대 10곳) — 전체 {counts['leading']}곳")
        )

    banner = ("<div class='banner'>합성 데이터 데모 — 실제 학교·교사 데이터 아님. 학교 이름과 수치는 모두 가상입니다.</div>"
              if synthetic else "")
    src_note = "합성 데이터 생성기(Graph 보고서와 같은 열 구조)" if synthetic else "Microsoft Graph 사용량 보고서"

    return f"""<!doctype html>
<html lang="ko">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{escape(title)}</title>
<style>{CSS}</style>
</head>
<body>
<main>
<header>
<h1>{escape(title)}</h1>
<p class="meta">{escape(s['district'])} · 보고서 기준일 {_date_ko(m.refresh_date)} · 집계 기간 최근 {days}일({period}) · 작성 {_date_ko(s['generatedAt'])}</p>
{banner}
</header>

<h2>1. 요약</h2>
<div class="cards">{cards}</div>
<p>{escape(narrative)}</p>

<h2>2. 도입 퍼널과 추세</h2>
<div class="two">
<div>
<h3>라이선스 → 활성 → 습관</h3>
{funnel_html(s['licensedUsers'], s['activeUsers'], s['habitualRate'], s['activeRate'])}
<p class="muted">습관 사용자 수는 습관화율에서 계산한 근삿값입니다.</p>
</div>
<div>
<h3>주간 활성률(매주 최근 {days}일 기준)</h3>
{trend_svg(r['districtWeekly'], label=f'교육청 주간 활성률(최근 {days}일 창)')}
</div>
</div>
{level_table}

{school_sections}

<h2>5. 권장 다음 조치</h2>
{actions_html}

<h2 class="pb">6. 방법과 개인정보</h2>
<div class="method">
<dl>
<dt>데이터 출처</dt>
<dd>{escape(src_note)}: getMicrosoft365CopilotUsageUserDetail(v2, D7·D28·D90·D180), getM365AppUserDetail, getTeamsUserActivityUserDetail(D7·D30·D90·D180).
M365 앱·Teams 보고서에는 28일 창이 없어 D28 대신 D30을 씁니다. Graph Copilot 보고서는 유료 Copilot 라이선스 사용자만 담고, 무료 Copilot Chat 사용량은 담지 않습니다.</dd>
<dt>지표 정의</dt>
<dd>활성률: 기간 창 안에 Copilot 앱 중 하나라도 마지막 활동일이 있는 라이선스 사용자 비율.
습관화율: 최근 28일 중 활성 일수(Active Usage Days)가 8일 이상(주 2회)이고 기간 창 안에서도 활성인 사용자 비율.
활성 1인당 프롬프트: 기간 중 모든 앱 프롬프트 수 ÷ 활성 사용자 수. 전주 대비: 매주 스냅숏에서 같은 창으로 다시 계산한 활성률의 차이.</dd>
<dt>상태 분류(순서대로 적용)</dt>
<dd>미시작: 활성률 {th['not_started_active_below']:.0f}% 미만 → 정체: 활성률이 {int(th['stalled_consecutive_declines'])}주 연속 {th['decline_min_pp']:.1f}%p 이상 하락 또는 습관화율 {th['stalled_habitual_below']:.0f}% 미만
→ 선도: 활성률 {th['leading_active_min']:.0f}% 이상이고 습관화율 {th['leading_habitual_min']:.0f}% 이상 → 성장: 나머지.</dd>
<dt>가명처리</dt>
<dd>사용자 식별자(UPN)는 읽는 즉시 비밀 키 기반 HMAC-SHA256 값으로 바꾸고, 표시 이름·사용자 ID 등 식별 열은 버립니다. 같은 키로 가명화한 학교 명단과 결합한 뒤 바로 학교 단위로 집계합니다.
원본 보고서와 사용자 단위 값은 저장하지 않습니다. 키는 저장소 밖(환경 변수·키 파일)에 둡니다.</dd>
<dt>k-익명 숨김</dt>
<dd>라이선스 사용자가 {k}명 미만인 학교는 비율과 상태를 숨깁니다. 같은 학교급에서 숨긴 인원 합이 {k}명 미만이면 가장 작은 학교를 하나 더 숨겨, 합계에서 빼는 방식으로 숨긴 값을 알아낼 수 없게 합니다.
활성 사용자가 {k}명 미만이면 활성자 기준 값(프롬프트 수, 앱별 사용 비율)도 숨깁니다.</dd>
<dt>사용자 이름 숨김 설정</dt>
<dd>Microsoft 365 관리 센터는 2021-09-01부터 보고서의 사용자 이름을 기본으로 숨깁니다. 숨김 상태에서는 학교 명단과 결합할 수 없어 교육청 전체 지표만 냅니다.
학교별 지표를 내려면 전역 관리자가 설정을 바꿔야 하며, 이 경우에도 키트는 위 가명처리를 그대로 적용합니다.</dd>
<dt>검증 범위</dt>
<dd>{'이 보고서는 합성 데이터로 만들었습니다. 지표 계산, 가명처리, k-익명 숨김, Graph 호출(모의 서버)은 자동 테스트로 확인했고, 실제 테넌트 데이터로는 아직 확인하지 않았습니다.' if synthetic else 'Graph 실데이터로 만든 보고서입니다.'}</dd>
</dl>
{('<h3>이번 집계 참고 사항</h3><ul>' + notices + '</ul>') if notices else ''}
</div>
<footer>Copilot 도입 지표 키트 · 개인 단위 결과는 이 보고서에 없습니다. · 시나리오 연수 자료: Microsoft Scenario Library(Education) https://adoption.microsoft.com/en-us/scenario-library/education/</footer>
</main>
</body>
</html>
"""


def write_report(m: Metrics, period: str, out: str | Path) -> Path:
    p = Path(out)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(render_report(m, period), encoding="utf-8")
    return p
