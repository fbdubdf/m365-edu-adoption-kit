"""Tests for notify.digest: fake API (fixtures) -> Adaptive Card 1.5 -> mock Workflows webhook."""

from __future__ import annotations

import json
import logging

import pytest

from notify import digest
from notify.digest import (
    CARD_CONTENT_TYPE,
    MAX_PAYLOAD_BYTES,
    DigestData,
    DigestError,
    HttpPolicy,
    build_card,
    build_payload,
    collect,
    main,
    pick_actions,
    post_to_workflow,
)

from .conftest import load

# Field lists from docs/PLAN.md (A<->B contract).
SUMMARY_FIELDS = {"district", "period", "generatedAt", "dataMode", "schoolCount", "licensedUsers", "activeUsers",
                  "activeRate", "habitualRate", "promptsPerActiveUser", "weekOverWeekDelta", "kAnonymity"}
SCHOOL_FIELDS = {"schoolId", "name", "level", "licensedUsers", "activeRate", "habitualRate", "promptsPerActiveUser",
                 "trendDelta", "status", "suppressed"}
INSIGHT_FIELDS = {"type", "schoolIds", "title_ko", "detail_ko", "action_ko"}


def card_validator(schema):
    jsonschema = pytest.importorskip("jsonschema")
    return jsonschema.Draft6Validator(schema)


def all_text(card) -> str:
    out = []

    def walk(n):
        if isinstance(n, dict):
            if n.get("type") == "TextBlock":
                out.append(n["text"])
            for v in n.values():
                walk(v)
        elif isinstance(n, list):
            for v in n:
                walk(v)

    walk(card)
    return "\n".join(out)


def sample_data(**kw) -> DigestData:
    base = dict(
        period="D28",
        summary=load("summary.json"),
        stalled=load("schools.stalled.json")["items"],
        stalled_total=17,
        champions=load("schools.leading.json")["items"],
        champions_total=9,
        insights=load("insights.json")["items"],
    )
    base.update(kw)
    return DigestData(**base)


# --- fixtures follow the contract ---------------------------------------------------
def test_fixtures_follow_plan_contract():
    assert set(load("summary.json")) == SUMMARY_FIELDS
    for f in ("schools.stalled.json", "schools.leading.json"):
        doc = load(f)
        assert set(doc) == {"items", "total"}
        for item in doc["items"]:
            assert set(item) == SCHOOL_FIELDS
    for item in load("insights.json")["items"]:
        assert set(item) == INSIGHT_FIELDS
        assert item["type"] in {"stalled", "champion", "training_gap", "not_started"}


# --- card ---------------------------------------------------------------------------
def test_card_validates_against_official_adaptive_card_1_5_schema(card_schema):
    v = card_validator(card_schema)
    card = build_card(sample_data(), "https://adoption.example.com/")
    errors = sorted(v.iter_errors(card), key=lambda e: list(e.path))
    assert not errors, [f"{list(e.path)}: {e.message}" for e in errors[:5]]
    assert card["version"] == "1.5"
    assert card["type"] == "AdaptiveCard"


def test_schema_validator_rejects_a_broken_card(card_schema):
    """Guards against a validator that accepts everything."""
    v = card_validator(card_schema)
    bad = build_card(sample_data(), "https://x.example/")
    bad["body"][0]["type"] = "NotAnElement"
    bad["body"].append({"type": "TextBlock"})  # missing required text
    assert list(v.iter_errors(bad))


def test_card_content_in_korean(card_schema):
    card = build_card(sample_data(), "https://adoption.example.com/")
    text = all_text(card)
    assert "주간 Copilot 도입 요약" in text
    assert "합성(가상) 데이터" in text  # dataMode synthetic must be disclosed
    assert "47.3%" in text and "21.4%" in text and "+1.8%p" in text
    assert "2,634명" in text and "5,570명" in text
    assert "정체 학교 TOP 3 (전체 17곳" in text
    assert "챔피언 학교 TOP 3 (전체 9곳" in text
    for name in ("누리솔중학교", "솔바람고등학교", "다솜언덕초등학교", "가람누리초등학교", "하늘빛중학교", "새벽별고등학교"):
        assert name in text
    assert "−5.1%p" in text and "±0.0%p" in text
    assert "이번 주 할 일 3가지" in text
    assert "k=10명 미만 학교는 비율을 숨깁니다" in text
    assert card["actions"] == [{"type": "Action.OpenUrl", "title": "대시보드 열기", "url": "https://adoption.example.com/"}]
    assert card["lang"] == "ko" and card["fallbackText"]


def test_rates_are_not_rescaled():
    """API rates are already percent; 47.3 must not become 4730.0%."""
    text = all_text(build_card(sample_data(), "https://x.example/"))
    assert "4730" not in text and "0.5%" not in text


def test_actions_one_per_type_in_priority_order():
    acts = pick_actions(load("insights.json")["items"])
    assert [t for t, _ in acts] == [
        "중학교 3곳: 사용이 정체됨",
        "고등학교 2곳: 라이선스는 있지만 사용이 시작되지 않음",
        "고등학교 2곳: 앱은 쓰지만 Copilot은 덜 씀",
    ]


def test_actions_fall_back_when_insights_are_few():
    acts = pick_actions([{"type": "champion", "title_ko": "챔피언", "action_ko": "위촉"}])
    assert len(acts) == 3
    assert acts[0] == ("챔피언", "위촉")
    assert acts[1][0] == "오피스아워 열기"


def test_suppressed_school_shows_hidden_not_numbers(card_schema):
    hidden = {"schoolId": "ES-031", "name": "바다마루초등학교", "level": "elementary", "licensedUsers": 6,
              "activeRate": None, "habitualRate": None, "promptsPerActiveUser": None, "trendDelta": None,
              "status": None, "suppressed": True}
    card = build_card(sample_data(stalled=[hidden], stalled_total=1), "https://x.example/")
    text = all_text(card)
    assert "비공개(k 미만)" in text
    assert "None" not in text
    assert not list(card_validator(card_schema).iter_errors(card))


def test_empty_lists_and_graph_mode(card_schema):
    summary = {**load("summary.json"), "dataMode": "graph", "weekOverWeekDelta": None}
    card = build_card(sample_data(summary=summary, stalled=[], stalled_total=0, champions=[], champions_total=0,
                                  insights=[]), "https://x.example/")
    text = all_text(card)
    assert "정체 학교가 없습니다." in text
    assert "아직 선도 기준" in text
    assert "합성(가상)" not in text
    assert text.count("**") == 6  # three fallback actions, bold titles
    assert not list(card_validator(card_schema).iter_errors(card))


def test_payload_envelope_matches_workflows_trigger_format():
    card = build_card(sample_data(), "https://x.example/")
    p = build_payload(card)
    assert p["type"] == "message"
    assert len(p["attachments"]) == 1
    att = p["attachments"][0]
    assert att["contentType"] == "application/vnd.microsoft.card.adaptive" == CARD_CONTENT_TYPE
    assert att["contentUrl"] is None
    assert att["content"] is card


def test_payload_under_teams_28kb_limit():
    big = load("insights.json")["items"] * 4
    p = build_payload(build_card(sample_data(insights=big), "https://x.example/"))
    assert len(json.dumps(p, ensure_ascii=False).encode("utf-8")) < MAX_PAYLOAD_BYTES


# --- collect from the fake API --------------------------------------------------------
def test_collect_calls_contract_endpoints(fake_api, no_sleep):
    policy, _ = no_sleep
    d = collect(fake_api.base, "D28", policy)
    assert d.summary["district"] == "울산(가상) 교육청 데모"
    assert [s["schoolId"] for s in d.stalled] == ["MS-007", "HS-012", "ES-041"]
    assert d.stalled_total == 17 and d.champions_total == 9
    paths = [(p, {k: v[0] for k, v in q.items()}) for p, q in fake_api.requests]
    assert ("/api/v1/summary", {"period": "D28"}) in paths
    assert ("/api/v1/schools", {"period": "D28", "status": "stalled", "sort": "trendDelta", "order": "asc", "limit": "3"}) in paths
    assert ("/api/v1/schools", {"period": "D28", "status": "leading", "sort": "habitualRate", "order": "desc", "limit": "3"}) in paths
    assert ("/api/v1/insights", {"period": "D28", "limit": "20"}) in paths


def test_api_error_surfaces_korean_message(fake_api, no_sleep):
    policy, _ = no_sleep
    fake_api.overrides["/api/v1/summary"] = (400, {"error": "period 값이 잘못됐습니다.", "code": "invalid_parameter"})
    with pytest.raises(DigestError) as ei:
        collect(fake_api.base, "D28", policy)
    assert "period 값이 잘못됐습니다." in str(ei.value)
    assert ei.value.code == "invalid_parameter"


def test_api_retries_503_then_succeeds(fake_api, no_sleep):
    policy, waits = no_sleep
    fake_api.fail_first["/api/v1/summary"] = 2
    d = collect(fake_api.base, "D28", policy)
    assert d.summary["activeRate"] == 47.3
    assert len(waits) == 2


def test_concealed_reports_fall_back_to_summary(fake_api, no_sleep, card_schema):
    policy, _ = no_sleep
    fake_api.overrides["/api/v1/schools"] = (409, {"error": "학교별 집계가 없습니다.", "code": "school_breakdown_unavailable"})
    d = collect(fake_api.base, "D28", policy)
    assert d.school_note and d.stalled == [] and d.champions == []
    card = build_card(d, "https://x.example/")
    assert "학교별 집계가 없습니다" in all_text(card)
    assert not list(card_validator(card_schema).iter_errors(card))


def test_api_timeout_is_bounded(fake_api):
    fake_api.delay = 0.5
    policy = HttpPolicy(timeout=0.1, retries=1, backoff=0.0, sleep=lambda s: None)
    with pytest.raises(DigestError) as ei:
        digest.get_json(fake_api.base, "/healthz", None, policy)
    assert "연결하지 못했습니다" in str(ei.value)


# --- posting to the mock webhook --------------------------------------------------------
def test_post_delivers_exact_payload(webhook, no_sleep):
    policy, _ = no_sleep
    payload = build_payload(build_card(sample_data(), "https://x.example/"))
    status = post_to_workflow(webhook.url, payload, policy)
    assert status == 202
    assert len(webhook.received) == 1
    got = webhook.received[0]
    assert got["json"] == payload
    assert got["headers"]["content-type"].startswith("application/json")
    assert got["path"] == MockWebhook_path()
    got["raw"].decode("utf-8")  # UTF-8 Korean, not \u escapes required
    assert "주간 Copilot 도입 요약".encode("utf-8") in got["raw"]


def MockWebhook_path():
    from .conftest import MockWebhook

    return MockWebhook.SECRET_PATH


def test_post_retries_429_with_retry_after(webhook, no_sleep):
    policy, waits = no_sleep
    webhook.responses = [(429, {"Retry-After": "2"}), (502, {}), (202, {})]
    assert post_to_workflow(webhook.url, {"type": "message", "attachments": []}, policy) == 202
    assert len(webhook.received) == 3
    assert waits[0] >= 2  # honoured Retry-After


def test_post_does_not_retry_client_errors(webhook, no_sleep):
    policy, waits = no_sleep
    webhook.responses = [(400, {})]
    with pytest.raises(DigestError) as ei:
        post_to_workflow(webhook.url, {"type": "message", "attachments": []}, policy)
    assert ei.value.exit_code == 3
    assert len(webhook.received) == 1 and waits == []


def test_post_gives_up_after_retries(webhook, no_sleep):
    policy, waits = no_sleep
    webhook.responses = [(503, {})] * 4
    with pytest.raises(DigestError) as ei:
        post_to_workflow(webhook.url, {"type": "message", "attachments": []}, policy)
    assert "4회 시도" in str(ei.value)
    assert len(webhook.received) == 4 and len(waits) == 3


def test_post_rejects_oversized_payload(webhook, no_sleep):
    policy, _ = no_sleep
    with pytest.raises(DigestError):
        post_to_workflow(webhook.url, {"type": "message", "x": "가" * MAX_PAYLOAD_BYTES}, policy)
    assert webhook.received == []


@pytest.mark.parametrize("url", ["http://prod.example/hook?sig=SUPERSECRETSIGNATURE", "ftp://x/y", "not a url"])
def test_webhook_must_be_https_except_localhost(url):
    with pytest.raises(DigestError) as ei:
        digest.validate_webhook_url(url)
    assert "SUPERSECRETSIGNATURE" not in str(ei.value)


# --- CLI ----------------------------------------------------------------------------------
def test_dry_run_prints_payload_and_does_not_post(fake_api, webhook, monkeypatch, capsys, no_sleep):
    policy, _ = no_sleep
    monkeypatch.setenv("TEAMS_WORKFLOW_URL", webhook.url)
    rc = main(["--dry-run", "--api-base", fake_api.base, "--dashboard-url", "https://adoption.example.com/"], policy=policy)
    out = capsys.readouterr().out
    assert rc == 0
    payload = json.loads(out)
    assert payload["type"] == "message"
    assert payload["attachments"][0]["content"]["version"] == "1.5"
    assert webhook.received == []


def test_main_posts_and_never_logs_webhook_url(fake_api, webhook, monkeypatch, capsys, caplog, no_sleep):
    policy, _ = no_sleep
    monkeypatch.setenv("TEAMS_WORKFLOW_URL", webhook.url)
    webhook.responses = [(429, {"Retry-After": "0"}), (202, {})]
    with caplog.at_level(logging.DEBUG, logger="notify.digest"):
        rc = main(["--api-base", fake_api.base, "--dashboard-url", "https://adoption.example.com/", "-v"], policy=policy)
    captured = capsys.readouterr()
    assert rc == 0 and len(webhook.received) == 2
    everything = captured.out + captured.err + caplog.text
    assert "SUPERSECRETSIGNATURE" not in everything
    assert "/workflows/abc123" not in everything
    assert "게시 완료" in caplog.text


def test_failure_paths_never_log_webhook_url(fake_api, webhook, monkeypatch, capsys, caplog, no_sleep):
    policy, _ = no_sleep
    monkeypatch.setenv("TEAMS_WORKFLOW_URL", webhook.url)
    webhook.responses = [(500, {})] * 4
    with caplog.at_level(logging.DEBUG, logger="notify.digest"):
        rc = main(["--api-base", fake_api.base], policy=policy)
    captured = capsys.readouterr()
    assert rc == 3
    assert "SUPERSECRETSIGNATURE" not in captured.out + captured.err + caplog.text
    # Connection refused: port closed after shutdown
    dead = webhook.url
    webhook.httpd.shutdown()
    webhook.httpd.server_close()
    monkeypatch.setenv("TEAMS_WORKFLOW_URL", dead)
    with caplog.at_level(logging.DEBUG, logger="notify.digest"):
        rc = main(["--api-base", fake_api.base], policy=policy)
    captured = capsys.readouterr()
    assert rc == 3
    assert "SUPERSECRETSIGNATURE" not in captured.out + captured.err + caplog.text


def test_missing_webhook_url_fails_fast(fake_api, monkeypatch, no_sleep):
    policy, _ = no_sleep
    monkeypatch.delenv("TEAMS_WORKFLOW_URL", raising=False)
    assert main(["--api-base", fake_api.base], policy=policy) == 2
    assert fake_api.requests == []  # no API calls before config is valid


def test_api_down_exit_code(monkeypatch, capsys):
    policy = HttpPolicy(timeout=0.2, retries=1, backoff=0.0, sleep=lambda s: None)
    rc = main(["--dry-run", "--api-base", "http://127.0.0.1:9"], policy=policy)
    assert rc == 1


def test_malformed_webhook_url_is_not_echoed(fake_api, monkeypatch, capsys, caplog, no_sleep):
    """http.client.InvalidURL messages echo the bad port; make sure nothing secret leaks."""
    policy, _ = no_sleep
    monkeypatch.setenv("TEAMS_WORKFLOW_URL", "https://prod.example:SUPERSECRETPORT/hook?sig=SUPERSECRETSIGNATURE")
    with caplog.at_level(logging.DEBUG, logger="notify.digest"):
        rc = main(["--api-base", fake_api.base], policy=policy)
    captured = capsys.readouterr()
    assert rc == 2
    everything = captured.out + captured.err + caplog.text
    assert "SUPERSECRET" not in everything


def test_redact_removes_url_parts():
    url = "https://x.logic.azure.com/workflows/abc/triggers/manual/paths/invoke?sig=SECRET"
    msg = f"boom {url} and again sig=SECRET and /workflows/abc/triggers/manual/paths/invoke"
    out = digest.redact(msg, url)
    assert "SECRET" not in out and "/workflows/abc" not in out
