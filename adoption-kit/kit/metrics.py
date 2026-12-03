"""KPI 계산·상태 분류·인사이트(한국어).

입력은 privacy가 만든 k-안전 집계 저장소뿐이다. 사용자 단위 값은 여기 오지 않는다.

정의(PLAN.md):
- 라이선스 사용자: Copilot 사용 보고서에 나온 사용자 수.
- 활성률: 기간 창 안에 Copilot 앱 중 하나라도 마지막 활동일이 있는 사용자 비율.
- 습관화율: 최근 28일 중 활성 일수 >= 8(주 2회)이고 기간 창 안에서 활성인 사용자 비율.
  (PLAN 정의는 28일 기준이다. 기간이 D28 이상이면 같은 값이고, D7이면 이번 주에도 쓴 습관 사용자만 센다.)
- 상태: not_started(활성 < 5%) → stalled(최근 2주 연속 하락 또는 습관화 < 15%)
        → leading(활성 >= 60% & 습관화 >= 35%) → growing(나머지). 임계값은 config.toml.
- 추세: 매주 스냅숏에서 같은 기간 창으로 계산한 활성률의 주간 변화(퍼센트포인트).
비율은 모두 퍼센트(0~100), 소수 첫째 자리 반올림. 분류도 반올림한 값으로 한다(화면과 상태가 어긋나지 않게).
"""

from __future__ import annotations

import json
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Any

from . import schema
from .privacy import read_meta


def r1(x: float | None) -> float | None:
    """소수 첫째 자리 사사오입(은행가 반올림 대신)."""
    if x is None:
        return None
    return float(Decimal(repr(x)).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP))


def pct(num: int | None, den: int | None) -> float | None:
    if num is None or not den:
        return None
    return r1(100 * num / den)


def ratio(num: int | None, den: int | None) -> float | None:
    if num is None or not den:
        return None
    return r1(num / den)


def classify_status(active: float, habitual: float | None, weekly: list[float | None],
                    th: dict[str, Any]) -> str:
    """상태 분류. weekly는 오래된 순 주간 활성률(같은 기간 창)."""
    if active < th["not_started_active_below"]:
        return "not_started"
    n = int(th["stalled_consecutive_declines"])
    tail = weekly[-(n + 1):]
    declining = False
    if len(tail) == n + 1 and all(v is not None for v in tail):
        deltas = [r1(tail[i + 1] - tail[i]) for i in range(n)]
        declining = all(d <= -th["decline_min_pp"] for d in deltas)
    if declining or (habitual is not None and habitual < th["stalled_habitual_below"]):
        return "stalled"
    if habitual is not None and active >= th["leading_active_min"] and habitual >= th["leading_habitual_min"]:
        return "leading"
    return "growing"


class NoData(RuntimeError):
    pass


class Metrics:
    """집계 저장소를 읽어 기간별 KPI를 계산한다(기간별 결과는 메모리에 캐시)."""

    def __init__(self, store: str | Path, cfg: dict[str, Any]):
        self.store = Path(store)
        self.cfg = cfg
        meta = read_meta(self.store)
        if not meta or not meta.get("snapshots"):
            raise NoData("집계 저장소가 비어 있습니다.")
        self.meta = meta
        self.snapshots: list[dict[str, Any]] = [
            json.loads((self.store / "snapshots" / f"{d}.json").read_text(encoding="utf-8"))
            for d in meta["snapshots"]
        ]
        self.latest = self.snapshots[-1]
        self.directory = {s["schoolId"]: s for s in meta.get("schools", [])}
        self._cache: dict[str, dict[str, Any]] = {}

    # ------------------------------------------------------------------
    @property
    def concealed(self) -> bool:
        return bool(self.latest.get("concealed"))

    @property
    def refresh_date(self) -> str:
        return self.latest["refreshDate"]

    @property
    def weeks(self) -> list[str]:
        return [s["refreshDate"] for s in self.snapshots]

    def _rates(self, cell: dict[str, Any] | None, period: str) -> dict[str, Any]:
        """셀(학교·학교급·교육청) 하나의 비율. 숨긴 셀이면 모두 None."""
        if not cell or cell.get("suppressed") or "byPeriod" not in cell:
            return {"activeUsers": None, "activeRate": None, "habitualRate": None, "promptsPerActiveUser": None,
                    "apps": None, "m365DocRate": None, "teamsMeetingRate": None, "teamsCopilotRate": None,
                    "habitualApprox": False}
        e = cell["byPeriod"][period]
        lic = cell["licensed"]
        apps = None
        if e.get("apps") is not None:
            apps = {a: pct(e["apps"].get(a, 0), e["active"]) for a in schema.COPILOT_APP_COLUMNS}
        return {
            "activeUsers": e["active"],
            "activeRate": pct(e["active"], lic),
            "habitualRate": pct(e["habitual"], lic),
            "promptsPerActiveUser": ratio(e["prompts"], e["active"]) if e.get("prompts") is not None else None,
            "apps": apps,
            "m365DocRate": pct(e.get("m365DocActive"), lic),
            "teamsMeetingRate": pct(e.get("teamsMeetingUsers"), lic),
            "teamsCopilotRate": pct(e.get("teamsCopilotUsers"), e["active"]) if e.get("teamsCopilotUsers") is not None else None,
            "habitualApprox": bool(e.get("habitualApprox")),
        }

    def _weekly(self, getter, period: str) -> list[dict[str, Any]]:
        out = []
        for snap in self.snapshots:
            cell = getter(snap)
            out.append({"week": snap["refreshDate"], "activeRate": self._rates(cell, period)["activeRate"]})
        return out

    @staticmethod
    def _delta(weekly: list[dict[str, Any]]) -> float | None:
        if len(weekly) < 2 or weekly[-1]["activeRate"] is None or weekly[-2]["activeRate"] is None:
            return None
        return r1(weekly[-1]["activeRate"] - weekly[-2]["activeRate"])

    # ------------------------------------------------------------------
    def compute(self, period: str) -> dict[str, Any]:
        if period in self._cache:
            return self._cache[period]
        schema.period_days(period)
        th = self.cfg["status"]
        k = self.cfg["privacy"]["k_anonymity"]
        latest = self.latest

        district_cell = latest["district"]
        d_rates = self._rates(district_cell, period)
        d_weekly = self._weekly(lambda s: s["district"], period)
        summary = {
            "district": self.cfg["district"]["name"],
            "period": period,
            "generatedAt": self.meta["generatedAt"],
            "dataMode": self.meta["dataMode"],
            "schoolCount": len(latest["schools"]) if not self.concealed else len(self.directory),
            "licensedUsers": district_cell["licensed"],
            "activeUsers": d_rates["activeUsers"],
            "activeRate": d_rates["activeRate"],
            "habitualRate": d_rates["habitualRate"],
            "promptsPerActiveUser": d_rates["promptsPerActiveUser"],
            "weekOverWeekDelta": self._delta(d_weekly),
            "kAnonymity": k,
        }

        schools: list[dict[str, Any]] = []
        details: dict[str, dict[str, Any]] = {}
        for sid, cell in latest["schools"].items():
            info = self.directory.get(sid, {"name": sid, "level": "elementary"})
            rates = self._rates(cell, period)
            weekly = self._weekly(lambda s, sid=sid: s["schools"].get(sid), period)
            suppressed = bool(cell.get("suppressed"))
            status = None
            if not suppressed and rates["activeRate"] is not None:
                status = classify_status(rates["activeRate"], rates["habitualRate"],
                                         [w["activeRate"] for w in weekly], th)
            item = {
                "schoolId": sid,
                "name": info["name"],
                "level": info["level"],
                "licensedUsers": cell["licensed"],
                "activeRate": rates["activeRate"],
                "habitualRate": rates["habitualRate"],
                "promptsPerActiveUser": rates["promptsPerActiveUser"],
                "trendDelta": None if suppressed else self._delta(weekly),
                "status": status,
                "suppressed": suppressed,
            }
            schools.append(item)
            apps = rates["apps"] or {}
            details[sid] = {
                **item,
                "appBreadth": {a: (apps.get(a) if rates["apps"] else None) for a in schema.COPILOT_APP_COLUMNS},
                "weekly": weekly if not suppressed else [{"week": w["week"], "activeRate": None} for w in weekly],
                "recommendations_ko": recommendations(item, rates, weekly, self.cfg, period),
                "_extra": rates,
            }

        levels = {}
        for lv in schema.LEVELS:
            cell = latest["levels"].get(lv)
            if cell is None:
                continue
            rates = self._rates(cell, period)
            levels[lv] = {
                "licensedUsers": cell["licensed"],
                "suppressed": bool(cell.get("suppressed")),
                **{k2: rates[k2] for k2 in ("activeUsers", "activeRate", "habitualRate", "promptsPerActiveUser")},
                "weekly": self._weekly(lambda s, lv=lv: s["levels"].get(lv), period),
            }

        result = {
            "summary": summary,
            "schools": schools,
            "details": details,
            "insights": build_insights(schools, details, self.cfg, period),
            "levels": levels,
            "districtWeekly": d_weekly,
            "districtExtra": d_rates,
        }
        self._cache[period] = result
        return result

    # API용 편의 함수 ----------------------------------------------------
    def summary(self, period: str) -> dict[str, Any]:
        return dict(self.compute(period)["summary"])

    def schools(self, period: str, level: str = "all", status: str = "all", sort: str = "activeRate",
                order: str = "desc", limit: int = 20, offset: int = 0) -> dict[str, Any]:
        items = self.compute(period)["schools"]
        if level != "all":
            items = [s for s in items if s["level"] == level]
        if status != "all":
            items = [s for s in items if s["status"] == status]
        items = sort_schools(items, sort, order)
        return {"items": [dict(s) for s in items[offset:offset + limit]], "total": len(items)}

    def school(self, period: str, school_id: str) -> dict[str, Any] | None:
        d = self.compute(period)["details"].get(school_id)
        if d is None:
            return None
        return {k: v for k, v in d.items() if not k.startswith("_")}

    def insights(self, period: str, limit: int = 10) -> dict[str, Any]:
        return {"items": [dict(i) for i in self.compute(period)["insights"][:limit]]}


def sort_schools(items: list[dict[str, Any]], sort: str, order: str) -> list[dict[str, Any]]:
    """정렬. 값이 없는(숨김) 학교는 방향과 상관없이 맨 뒤. 같은 값은 이름순."""
    reverse = order == "desc"
    if sort == "name":
        return sorted(items, key=lambda s: (s["name"], s["schoolId"]), reverse=reverse)
    present = [s for s in items if s.get(sort) is not None]
    missing = [s for s in items if s.get(sort) is None]
    present.sort(key=lambda s: (s["name"], s["schoolId"]))
    present.sort(key=lambda s: s[sort], reverse=reverse)
    missing.sort(key=lambda s: (s["name"], s["schoolId"]))
    return present + missing


# ---------------------------------------------------------------------------
# 학교별 권고
# ---------------------------------------------------------------------------
def _fmt(x: float | None) -> str:
    return "-" if x is None else f"{x:.1f}"


def recommendations(item: dict[str, Any], rates: dict[str, Any], weekly: list[dict[str, Any]],
                    cfg: dict[str, Any], period: str) -> list[str]:
    k = cfg["privacy"]["k_anonymity"]
    th = cfg["status"]
    gap = cfg["training_gap"]
    days = schema.API_PERIODS[period]
    if item["suppressed"]:
        return [f"라이선스 사용자가 적어(k={k} 기준) 이 학교 지표는 공개하지 않습니다. 학교급 전체 추세를 참고하고, "
                "지원이 필요하면 학교와 직접 상의하세요."]
    out: list[str] = []
    status = item["status"]
    a, h = item["activeRate"], item["habitualRate"]
    if status == "not_started":
        out.append(f"최근 {days}일 활성률이 {_fmt(a)}%입니다. 학교장 명의로 왜 Copilot을 쓰는지와 첫 연수 일정을 담은 안내를 보내세요.")
        out.append("첫 30분 실습을 잡으세요: 로그인 확인 → Copilot Chat 첫 프롬프트 → Scenario Library 교육 섹션 '자료 만들기' 사례 1개를 각자 업무에 적용.")
        out.append("4주 뒤에도 사용이 없으면 라이선스를 원하는 교직원에게 재배정하는 방안을 검토하세요.")
        return out
    vals = [w["activeRate"] for w in weekly]
    if len(vals) >= 3 and None not in vals[-3:]:
        d1, d2 = r1(vals[-2] - vals[-3]), r1(vals[-1] - vals[-2])
        if d1 <= -th["decline_min_pp"] and d2 <= -th["decline_min_pp"]:
            out.append(f"활성률이 2주 연속 떨어졌습니다({d1:+.1f}%p, {d2:+.1f}%p). 처음 써 본 뒤 멈춘 교직원이 많다는 신호입니다. "
                       "교내 챔피언 교사 1~2명을 정하고 2주에 한 번 30분 오피스아워를 여세요.")
    if h is not None and h < th["stalled_habitual_below"]:
        out.append(f"써 본 교직원은 {_fmt(a)}%지만 주 2회 이상 쓰는 교직원은 {_fmt(h)}%입니다. 매주 반복하는 업무 1가지"
                   "(주간 학습 안내, 가정통신문 초안, 협의회 회의록)를 정해 2주 동안 Copilot으로 처리해 보는 과제를 제안하세요.")
    m = rates.get("m365DocRate")
    if m is not None and a is not None and m >= gap["m365_doc_active_min"] and m - a >= gap["gap_min_pp"]:
        out.append(f"라이선스 사용자의 {_fmt(m)}%가 Word·Excel·PowerPoint를 쓰지만 Copilot 활성률은 {_fmt(a)}%입니다. "
                   "이미 쓰는 앱 안에서 시작하는 시나리오 연수(PowerPoint 수업 자료 초안, Excel 설문 요약)를 권합니다.")
    apps = rates.get("apps")
    if apps:
        used = [x for x in apps.values() if x is not None and x >= 10]
        if len(used) <= 1:
            out.append("Copilot을 한두 앱에서만 쓰고 있습니다. Scenario Library 교육 섹션의 '계획과 협업'(Teams 회의 요약), "
                       "'자료 만들기'(PowerPoint·Word) 사례로 쓰는 앱을 넓혀 보세요.")
    tm, tc = rates.get("teamsMeetingRate"), rates.get("teamsCopilotRate")
    if tm is not None and tc is not None and tm >= 50 and tc < 15:
        out.append(f"라이선스 사용자의 {_fmt(tm)}%가 Teams 회의에 2회 이상 참석했지만, 활성 사용자 중 Teams에서 Copilot을 쓴 비율은 "
                   f"{_fmt(tc)}%입니다. 학년·교과 협의회에서 회의 요약을 함께 써 보는 실습을 권합니다.")
    if status == "leading":
        out.append("선도 학교입니다. 챔피언 교사 1명을 교육청 챔피언 네트워크에 추천하고, 교내 사례 2~3개를 정리해 공유해 주세요.")
    elif status == "growing" and not out:
        delta = item["trendDelta"]
        if delta is None:
            trend = "추세를 판단할 주간 데이터가 아직 부족합니다"
        elif delta > 0:
            trend = f"활성률이 전주보다 {delta:.1f}%p 올랐습니다"
        elif delta == 0:
            trend = "활성률이 전주와 같습니다"
        else:
            trend = f"활성률이 전주보다 {abs(delta):.1f}%p 내렸지만 정체 기준(2주 연속 하락)에는 해당하지 않습니다"
        out.append(f"{trend}. 지금 연수 리듬을 유지하고, 습관화율 {th['leading_habitual_min']:.0f}%(선도 학교 기준)를 다음 목표로 잡으세요.")
    if not out:
        out.append("특이 신호가 없습니다. 다음 주 추세를 확인하세요.")
    return out


# ---------------------------------------------------------------------------
# 인사이트
# ---------------------------------------------------------------------------
INSIGHT_ACTIONS = {
    "not_started": ("학교장 명의로 왜 쓰는지를 담은 시작 안내를 보내고, 학교별 첫 30분 실습(로그인 확인 → Copilot Chat 첫 프롬프트 → "
                    "Scenario Library 교육 섹션 '자료 만들기' 사례 1개)을 잡으세요. 4주 뒤에도 사용이 없으면 라이선스 재배정을 검토합니다."),
    "stalled": ("학교마다 챔피언 교사 1~2명을 정하고 2주에 한 번 30분 오피스아워를 여세요. 연수는 기능 소개 대신 Scenario Library 교육 섹션의 "
                "'계획과 협업', '자료 만들기' 시나리오를 실제 업무(가정통신문, 수업 지도안, 협의회 회의록)에 적용하는 실습으로 진행합니다."),
    "training_gap": ("이미 쓰는 앱 안에서 시작하세요. PowerPoint 수업 자료 초안, Excel 성적·설문 요약, Word 문서 다듬기를 15분씩 묶은 "
                     "시나리오 연수(Scenario Library 교육 섹션 '자료 만들기', '인사이트 얻기')를 운영합니다."),
    "champion": ("학교마다 챔피언 교사 1명을 교육청 챔피언 네트워크에 위촉하고, 정체·미시작 학교와 짝을 지어 월 1회 사례 공유회를 여세요. "
                 "사례는 당사자 동의를 받아 교육장 메시지와 연수 자료에 씁니다."),
}


def _weighted(items: list[dict[str, Any]], key: str) -> float | None:
    num = sum(s[key] * s["licensedUsers"] for s in items if s.get(key) is not None)
    den = sum(s["licensedUsers"] for s in items if s.get(key) is not None)
    return r1(num / den) if den else None


def build_insights(schools: list[dict[str, Any]], details: dict[str, dict[str, Any]],
                   cfg: dict[str, Any], period: str) -> list[dict[str, Any]]:
    th = cfg["status"]
    gap = cfg["training_gap"]
    cap = int(cfg["insights"]["max_school_ids"])
    days = schema.API_PERIODS[period]
    m_period = schema.M365_PERIOD_FOR[period]
    visible = [s for s in schools if not s["suppressed"] and s["status"] is not None]

    def gap_of(s):
        ex = details[s["schoolId"]]["_extra"]
        m = ex.get("m365DocRate")
        if m is None or s["activeRate"] is None:
            return None
        return r1(m - s["activeRate"]) if m >= gap["m365_doc_active_min"] and m - s["activeRate"] >= gap["gap_min_pp"] else None

    by_type: dict[str, list[dict[str, Any]]] = {t: [] for t in schema.INSIGHT_TYPES}
    for lv in schema.LEVELS:
        lv_ko = schema.LEVEL_KO[lv]
        group = [s for s in visible if s["level"] == lv]
        ns = sorted([s for s in group if s["status"] == "not_started"], key=lambda s: (-s["licensedUsers"], s["name"]))
        if ns:
            lic = sum(s["licensedUsers"] for s in ns)
            by_type["not_started"].append({
                "type": "not_started", "_weight": lic,
                "schoolIds": [s["schoolId"] for s in ns[:cap]],
                "title_ko": f"{lv_ko} {len(ns)}곳: 라이선스는 있지만 사용이 시작되지 않음",
                "detail_ko": f"최근 {days}일 활성률이 {th['not_started_active_below']:.0f}% 미만인 학교입니다. "
                             f"이 학교들의 라이선스 사용자는 모두 {lic}명입니다." + (f" 라이선스 사용자가 많은 순으로 {cap}곳만 담았습니다." if len(ns) > cap else ""),
                "action_ko": INSIGHT_ACTIONS["not_started"],
            })
        st = sorted([s for s in group if s["status"] == "stalled"], key=lambda s: (-s["licensedUsers"], s["name"]))
        if st:
            declining = sum(1 for s in st if s["habitualRate"] is None or s["habitualRate"] >= th["stalled_habitual_below"])
            low_h = len(st) - declining
            reasons = []
            if low_h:
                reasons.append(f"주 2회 이상 쓰는 교직원(습관화)이 {th['stalled_habitual_below']:.0f}% 미만인 학교 {low_h}곳")
            if declining:
                reasons.append(f"습관화 기준은 넘지만 활성률이 {int(th['stalled_consecutive_declines'])}주 연속 떨어진 학교 {declining}곳")
            by_type["stalled"].append({
                "type": "stalled", "_weight": sum(s["licensedUsers"] for s in st),
                "schoolIds": [s["schoolId"] for s in st[:cap]],
                "title_ko": f"{lv_ko} {len(st)}곳: 사용이 정체됨",
                "detail_ko": ", ".join(reasons) + "입니다. "
                             f"평균 활성률 {_fmt(_weighted(st, 'activeRate'))}%, 평균 습관화율 {_fmt(_weighted(st, 'habitualRate'))}%"
                             f"(라이선스 사용자 수 가중)." + (f" 라이선스 사용자가 많은 순으로 {cap}곳만 담았습니다." if len(st) > cap else ""),
                "action_ko": INSIGHT_ACTIONS["stalled"],
            })
        tg = [(s, gap_of(s)) for s in group if s["status"] != "not_started"]
        tg = sorted([(s, g) for s, g in tg if g is not None], key=lambda x: (-x[1], x[0]["name"]))
        if tg:
            sel = [s for s, _ in tg]
            m_avg = _weighted([{**s, "m": details[s["schoolId"]]["_extra"]["m365DocRate"]} for s in sel], "m")
            by_type["training_gap"].append({
                "type": "training_gap", "_weight": sum(s["licensedUsers"] for s in sel),
                "schoolIds": [s["schoolId"] for s in sel[:cap]],
                "title_ko": f"{lv_ko} {len(sel)}곳: 앱은 쓰지만 Copilot은 덜 씀",
                "detail_ko": f"같은 기간 Word·Excel·PowerPoint를 쓴 라이선스 사용자가 평균 {_fmt(m_avg)}%인데 Copilot 활성률은 평균 "
                             f"{_fmt(_weighted(sel, 'activeRate'))}%입니다. M365 앱 보고서는 {m_period} 창을 썼습니다"
                             + ("(D28과 가장 가까운 창)." if period == "D28" else ".")
                             + (f" 차이가 큰 순으로 {cap}곳만 담았습니다." if len(sel) > cap else ""),
                "action_ko": INSIGHT_ACTIONS["training_gap"],
            })
        ch = sorted([s for s in group if s["status"] == "leading"], key=lambda s: (-(s["activeRate"] or 0), s["name"]))
        if ch:
            by_type["champion"].append({
                "type": "champion", "_weight": sum(s["licensedUsers"] for s in ch),
                "schoolIds": [s["schoolId"] for s in ch[:cap]],
                "title_ko": f"{lv_ko} {len(ch)}곳: 챔피언 네트워크 후보",
                "detail_ko": f"활성률 {th['leading_active_min']:.0f}% 이상, 습관화율 {th['leading_habitual_min']:.0f}% 이상인 선도 학교입니다. "
                             f"평균 활성률 {_fmt(_weighted(ch, 'activeRate'))}%, 평균 습관화율 {_fmt(_weighted(ch, 'habitualRate'))}%."
                             + (f" 활성률이 높은 순으로 {cap}곳만 담았습니다." if len(ch) > cap else ""),
                "action_ko": INSIGHT_ACTIONS["champion"],
            })
    # 종류를 번갈아 담아 limit이 작아도 여러 관점이 나오게 한다(종류 안에서는 영향받는 인원 순).
    for t in by_type:
        by_type[t].sort(key=lambda i: -i["_weight"])
    ordered: list[dict[str, Any]] = []
    while any(by_type.values()):
        for t in schema.INSIGHT_TYPES:
            if by_type[t]:
                ordered.append(by_type[t].pop(0))
    for i in ordered:
        i.pop("_weight")
    return ordered
