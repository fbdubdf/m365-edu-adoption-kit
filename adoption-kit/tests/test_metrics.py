"""기간 처리, 상태 분류 경계값, 반올림, 정렬, 인사이트."""

from __future__ import annotations

from datetime import date

import pytest

from kit import schema
from kit.metrics import Metrics, classify_status, r1, sort_schools
from kit.privacy import ReportBatch, UserActivity, _in_window, count_group

TH = {
    "not_started_active_below": 5.0,
    "stalled_habitual_below": 15.0,
    "stalled_consecutive_declines": 2,
    "decline_min_pp": 0.5,
    "leading_active_min": 60.0,
    "leading_habitual_min": 35.0,
}


# ---------------------------------------------------------------- 기간
def test_period_values_and_mapping():
    assert schema.API_PERIODS == {"D7": 7, "D28": 28, "D90": 90, "D180": 180}
    assert schema.M365_PERIOD_FOR["D28"] == "D30"  # M365 앱·Teams는 D28이 없어 D30으로 근사
    assert schema.M365_PERIOD_FOR["D7"] == "D7"
    with pytest.raises(ValueError):
        schema.period_days("D30")
    assert schema.habitual_threshold_days(28, 2) == 8
    assert schema.habitual_threshold_days(7, 2) == 2


def test_window_inclusive_boundaries():
    r = date(2026, 10, 26).toordinal()
    assert _in_window(r, r, 28)
    assert _in_window(r - 27, r, 28)  # 28일 창의 첫날 포함
    assert not _in_window(r - 28, r, 28)
    assert not _in_window(r + 1, r, 28)  # 미래 날짜 제외
    assert _in_window(r - 6, r, 7) and not _in_window(r - 7, r, 7)
    assert not _in_window(None, r, 7)


def test_active_and_habitual_per_period(cfg):
    r = date(2026, 10, 26).toordinal()
    b = ReportBatch(refresh=r)
    b.copilot_periods = {7, 28}
    b.copilot_has_active_days = {28}
    b.copilot_has_prompts = {7, 28}
    b.users = {
        "a": UserActivity(last_any=r, active_days={28: 8}, prompts={7: 3, 28: 20}),        # 이번 주 활동, 습관
        "b": UserActivity(last_any=r - 10, active_days={28: 9}, prompts={7: 0, 28: 15}),   # 28일 활성, 습관, 이번 주 없음
        "c": UserActivity(last_any=r - 40, active_days={28: 0}, prompts={7: 0, 28: 0}),    # 90일 창에서만 활성
        "d": UserActivity(last_any=r - 3, active_days={28: 7}, prompts={7: 2, 28: 7}),     # 7일 활성, 습관 미달(7일)
    }
    g = count_group(sorted(b.users), b, cfg)
    assert g["licensed"] == 4
    assert g["byPeriod"]["D7"]["active"] == 2
    assert g["byPeriod"]["D28"]["active"] == 3
    assert g["byPeriod"]["D90"]["active"] == 4
    # 습관(28일 중 8일 이상)은 기간 창 안의 활성 사용자만 센다 → 항상 습관 <= 활성
    assert g["byPeriod"]["D28"]["habitual"] == 2
    assert g["byPeriod"]["D7"]["habitual"] == 1
    assert g["byPeriod"]["D90"]["habitual"] == 2
    # 프롬프트는 기간별 보고서 값. D90 파일이 없으면 None
    assert g["byPeriod"]["D28"]["prompts"] is None  # 활성 3명 < k=10 → 숨김
    assert g["byPeriod"]["D90"]["prompts"] is None


# ---------------------------------------------------------------- 상태 경계값
@pytest.mark.parametrize("active,habitual,weekly,expected", [
    (4.9, 0.0, [], "not_started"),
    (5.0, 20.0, [], "growing"),           # 5%는 미시작 아님
    (5.0, 14.9, [], "stalled"),           # 습관화 15% 미만
    (30.0, 15.0, [], "growing"),          # 15%는 정체 아님
    (60.0, 35.0, [], "leading"),          # 경계값 포함
    (59.9, 35.0, [], "growing"),
    (60.0, 34.9, [], "growing"),
    (40.0, 20.0, [41.0, 40.5, 40.0], "stalled"),   # -0.5, -0.5 → 2주 연속 하락
    (40.0, 20.0, [40.8, 40.4, 40.0], "growing"),   # -0.4씩은 잡음으로 본다
    (40.0, 20.0, [42.0, 41.0, 41.5], "growing"),   # 한 주만 하락
    (40.0, 20.0, [None, 41.0, 40.0], "growing"),   # 값 없는 주가 있으면 판단 안 함
    (70.0, 40.0, [75.0, 72.0, 70.0], "stalled"),   # 선도 수준이어도 2주 연속 하락이면 정체(평가 순서)
    (3.0, None, [10.0, 6.0, 3.0], "not_started"),  # 미시작이 먼저
    (70.0, None, [], "growing"),           # 습관화를 모르면 선도로 분류하지 않음
])
def test_status_boundaries(active, habitual, weekly, expected):
    assert classify_status(active, habitual, weekly, TH) == expected


def test_status_thresholds_come_from_config():
    th = dict(TH, leading_active_min=50.0)
    assert classify_status(55.0, 40.0, [], th) == "leading"
    assert classify_status(55.0, 40.0, [], TH) == "growing"


def test_round_half_up():
    assert r1(4.95) == 5.0
    assert r1(0.05) == 0.1
    assert r1(14.94) == 14.9
    assert r1(None) is None


def test_sort_puts_nulls_last_both_directions():
    items = [
        {"schoolId": "A", "name": "가", "activeRate": 10.0},
        {"schoolId": "B", "name": "나", "activeRate": None},
        {"schoolId": "C", "name": "다", "activeRate": 30.0},
        {"schoolId": "D", "name": "라", "activeRate": 10.0},
    ]
    assert [s["schoolId"] for s in sort_schools(items, "activeRate", "desc")] == ["C", "A", "D", "B"]
    assert [s["schoolId"] for s in sort_schools(items, "activeRate", "asc")] == ["A", "D", "C", "B"]
    assert [s["schoolId"] for s in sort_schools(items, "name", "desc")] == ["D", "C", "B", "A"]


# ---------------------------------------------------------------- 저장소 기반 KPI
def test_summary_values_are_consistent(store, cfg):
    m = Metrics(store, cfg)
    for p in schema.API_PERIODS:
        s = m.summary(p)
        assert s["period"] == p and s["dataMode"] == "synthetic" and s["kAnonymity"] == 10
        assert 0 <= s["habitualRate"] <= s["activeRate"] <= 100
        assert s["activeUsers"] <= s["licensedUsers"]
        assert s["activeRate"] == r1(100 * s["activeUsers"] / s["licensedUsers"])
    # 기간이 길수록 활성률은 줄지 않는다(마지막 활동일 기준)
    rates = [m.summary(p)["activeRate"] for p in ("D7", "D28", "D90", "D180")]
    assert rates == sorted(rates)


def test_trend_delta_matches_weekly(store, cfg):
    m = Metrics(store, cfg)
    for item in m.schools("D28", limit=50)["items"]:
        d = m.school("D28", item["schoolId"])
        if item["suppressed"]:
            continue
        w = [x["activeRate"] for x in d["weekly"]]
        assert len(w) == 12
        assert item["trendDelta"] == r1(w[-1] - w[-2])
        assert item["activeRate"] == w[-1]


def test_every_visible_school_has_status_and_recommendations(store, cfg):
    m = Metrics(store, cfg)
    for item in m.compute("D28")["schools"]:
        d = m.school("D28", item["schoolId"])
        assert d["recommendations_ko"] and all(isinstance(t, str) and t for t in d["recommendations_ko"])
        if item["suppressed"]:
            assert item["status"] is None and "공개하지 않습니다" in d["recommendations_ko"][0]
        else:
            assert item["status"] in schema.STATUSES


def test_insights_shape_and_ordering(store, cfg):
    m = Metrics(store, cfg)
    r = m.compute("D28")
    by_id = {s["schoolId"]: s for s in r["schools"]}
    items = r["insights"]
    assert items
    for it in items:
        assert it["type"] in schema.INSIGHT_TYPES
        assert 1 <= len(it["schoolIds"]) <= cfg["insights"]["max_school_ids"]
        assert it["title_ko"] and it["detail_ko"] and it["action_ko"]
        for sid in it["schoolIds"]:
            s = by_id[sid]
            assert not s["suppressed"]
            if it["type"] in ("stalled", "not_started"):
                assert s["status"] == it["type"]
            if it["type"] == "champion":
                assert s["status"] == "leading"
    # 종류를 번갈아 담는다: 앞쪽 항목은 서로 다른 종류
    present = list(dict.fromkeys(i["type"] for i in items))
    assert [i["type"] for i in items[: len(present)]] == [t for t in schema.INSIGHT_TYPES if t in present]
    assert m.insights("D28", limit=2)["items"] == items[:2]


def test_insight_actions_reference_adoption_practice(store, cfg):
    from kit.metrics import INSIGHT_ACTIONS

    for it in Metrics(store, cfg).compute("D28")["insights"]:
        assert it["action_ko"] == INSIGHT_ACTIONS[it["type"]]
    text = " ".join(INSIGHT_ACTIONS.values())
    for word in ("챔피언", "Scenario Library", "오피스아워", "학교장", "교육장 메시지"):
        assert word in text
