"""Graph 클라이언트: 모의 HTTP 전송(httpx.MockTransport)으로 302 CSV, JSON 페이지, 429 재시도, 토큰 비노출."""

from __future__ import annotations

import email.utils
import json
import logging
import time

import httpx
import pytest

from kit import graph, privacy, schema
from kit.graph import GraphError, GraphReportsClient, GraphSettings, json_row_to_csv, redact

TOKEN = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiJ0ZXN0LXRva2VuLXZhbHVlIn0.c2lnbmF0dXJlLXZhbHVlLXh5eg"
DOWNLOAD = "https://reports.office.com/data/download/JDFKdf2_eJXKS034dbc7e0t__XDe"


def make_client(handler, sleeps=None, **kw):
    sleeps = sleeps if sleeps is not None else []
    return GraphReportsClient(lambda: TOKEN, transport=httpx.MockTransport(handler), sleep=sleeps.append, **kw), sleeps


def csv_text(headers, rows):
    lines = [",".join(headers)] + [",".join(r) for r in rows]
    return "\ufeff" + "\r\n".join(lines) + "\r\n"


M365_ROW = ["2026-10-26", "teacher00001@ulsan-demo.example", "2025-03-01", "2026-10-25", "7"] + ["Yes"] * 34


def test_csv_302_redirect_downloads_without_authorization(caplog):
    caplog.set_level(logging.DEBUG)
    seen = []

    def handler(req: httpx.Request):
        seen.append((str(req.url), req.headers.get("authorization")))
        if req.url.host == "graph.microsoft.com":
            assert req.headers["authorization"] == f"Bearer {TOKEN}"
            assert req.url.path == "/v1.0/reports/getM365AppUserDetail(period='D7')"
            return httpx.Response(302, headers={"Location": DOWNLOAD}, text="")
        assert req.url.host == "reports.office.com"
        return httpx.Response(200, content=csv_text(schema.M365_APP_HEADERS, [M365_ROW]).encode("utf-8"),
                              headers={"Content-Type": "application/octet-stream"})

    c, _ = make_client(handler)
    headers, rows = c.fetch_csv(schema.M365_APP_REPORT, "D7")
    assert headers == schema.M365_APP_HEADERS  # BOM 제거
    assert rows[0]["User Principal Name"] == "teacher00001@ulsan-demo.example"
    assert seen[1] == (DOWNLOAD, None), "사전 인증 URL에는 Authorization을 보내지 않는다"
    logs = "\n".join(r.getMessage() for r in caplog.records)
    assert TOKEN not in logs and "JDFKdf2" not in logs and "@ulsan-demo" not in logs


def test_copilot_csv_direct_200():
    def handler(req):
        assert req.url.path == "/v1.0/copilot/reports/getMicrosoft365CopilotUsageUserDetail(period='D28')"
        row = ["2026-10-26", "a@b.example", "가상", "2026-10-20"] + [""] * 8 + ["28", "12", "10", "2", "5"] + [""] * 5
        return httpx.Response(200, text=csv_text(schema.COPILOT_V2_HEADERS, [row]))

    c, _ = make_client(handler)
    headers, rows = c.fetch_csv(schema.COPILOT_REPORT, "D28")
    assert headers == schema.COPILOT_V2_HEADERS
    assert rows[0]["Prompts submitted for all apps"] == "12"
    assert rows[0]["Active Usage Days for all apps"] == "5"


def test_redirect_must_be_https():
    def handler(req):
        if req.url.host == "graph.microsoft.com":
            return httpx.Response(302, headers={"Location": "http://reports.office.com/x"})
        raise AssertionError("http 주소로 요청하면 안 됨")

    c, _ = make_client(handler)
    with pytest.raises(GraphError, match="https"):
        c.fetch_csv(schema.TEAMS_REPORT, "D30")


def test_json_paging_follows_next_link():
    calls = []

    def handler(req):
        calls.append(str(req.url))
        assert req.headers["authorization"] == f"Bearer {TOKEN}"
        assert req.url.params.get("$format") == "application/json"
        if "skiptoken" not in str(req.url):
            return httpx.Response(200, json={
                "@odata.nextLink": "https://graph.microsoft.com/v1.0/reports/getM365AppUserDetail(period='D30')?$format=application/json&$skiptoken=AAAAA",
                "value": [{"reportRefreshDate": "2026-10-26", "userPrincipalName": "u1@x.example", "lastActivationDate": "2025-01-01",
                           "lastActivityDate": "2026-10-20", "details": [{"reportPeriod": 30, "word": True, "powerPointWindows": True, "teamsWeb": False}]}],
            })
        return httpx.Response(200, json={"value": [{"reportRefreshDate": "2026-10-26", "userPrincipalName": "u2@x.example",
                                                    "details": [{"reportPeriod": 30, "word": False}]}]})

    c, _ = make_client(handler)
    headers, rows = c.fetch_json(schema.M365_APP_REPORT, "D30")
    assert len(calls) == 2 and len(rows) == 2
    assert rows[0]["Word"] == "Yes" and rows[0]["PowerPoint (Windows)"] == "Yes" and rows[0]["Teams (Web)"] == "No"
    assert rows[0]["Report Period"] == "30" and rows[1]["Word"] == "No"
    assert "Excel" not in headers  # JSON에 없던 열은 '없는 열'로 둔다(0으로 채우지 않음)
    assert privacy.classify_headers(headers) == "m365app"


def test_json_nested_period_selection_for_copilot():
    item = {"reportRefreshDate": "2026-10-26", "userPrincipalName": "X", "lastActivityDate": "2026-10-01",
            "copilotActivityUserDetailsByPeriod": [{"reportPeriod": 7, "promptsSubmittedForAllApps": 1},
                                                   {"reportPeriod": 28, "promptsSubmittedForAllApps": 9}]}
    row = json_row_to_csv(item, schema.COPILOT_V2_HEADERS, 28)
    assert row["Report Period"] == "28" and row["Prompts submitted for all apps"] == "9"


def test_next_link_to_other_host_is_refused():
    def handler(req):
        if req.url.host != "graph.microsoft.com":
            raise AssertionError("토큰이 다른 호스트로 가면 안 됨")
        return httpx.Response(200, json={"value": [], "@odata.nextLink": "https://evil.example/steal"})

    c, _ = make_client(handler)
    with pytest.raises(GraphError, match="nextLink"):
        list(c.iter_json(schema.TEAMS_REPORT, "D7"))


def test_429_retry_after_seconds_then_success():
    state = {"n": 0}

    def handler(req):
        state["n"] += 1
        if state["n"] == 1:
            return httpx.Response(429, headers={"Retry-After": "2"}, json={"error": {"code": "TooManyRequests"}})
        return httpx.Response(200, json={"value": [{"reportRefreshDate": "2026-10-26", "userPrincipalName": "a",
                                                    "teamChatMessageCount": 3, "reportPeriod": 7}]})

    c, sleeps = make_client(handler)
    headers, rows = c.fetch_json(schema.TEAMS_REPORT, "D7")
    assert sleeps == [2.0] and state["n"] == 2 and rows[0]["Team Chat Message Count"] == "3"


def test_retry_after_http_date_and_backoff_cap():
    future = email.utils.formatdate(time.time() + 30, usegmt=True)
    assert 25 <= graph._retry_after_seconds(future) <= 31
    assert graph._retry_after_seconds("abc") is None
    state = {"n": 0}

    def handler(req):
        state["n"] += 1
        if state["n"] < 3:
            return httpx.Response(503) if state["n"] == 1 else httpx.Response(429, headers={"Retry-After": "999"})
        return httpx.Response(200, json={"value": []})

    c, sleeps = make_client(handler, max_backoff=10)
    list(c.iter_json(schema.TEAMS_REPORT, "D7"))
    assert 1 <= sleeps[0] <= 2  # Retry-After 없음 → 1초 + 지터
    assert sleeps[1] == 10  # Retry-After가 커도 상한


def test_retries_exhausted_raises():
    c, sleeps = make_client(lambda req: httpx.Response(429, headers={"Retry-After": "1"}), max_attempts=3)
    with pytest.raises(GraphError, match="429"):
        c.fetch_csv(schema.M365_APP_REPORT, "D7")
    assert len(sleeps) == 2


def test_transport_error_retried():
    state = {"n": 0}

    def handler(req):
        state["n"] += 1
        if state["n"] == 1:
            raise httpx.ConnectError("boom")
        return httpx.Response(200, json={"value": []})

    c, sleeps = make_client(handler)
    list(c.iter_json(schema.M365_APP_REPORT, "D7"))
    assert state["n"] == 2 and len(sleeps) == 1


def test_invalid_period_for_report():
    c, _ = make_client(lambda req: httpx.Response(200))
    with pytest.raises(GraphError):
        c.report_url(schema.M365_APP_REPORT, "D28", "csv")  # M365 앱 보고서에는 D28이 없다
    with pytest.raises(GraphError):
        c.report_url(schema.COPILOT_REPORT, "D30", "csv")  # Copilot v2에는 D30이 없다
    assert c.report_url(schema.COPILOT_REPORT, "D28", "json").endswith("(period='D28')?$format=application/json")


def test_redaction_and_settings_repr(monkeypatch):
    text = redact(f"user teacher1@school.example Authorization: Bearer {TOKEN} jwt {TOKEN}")
    assert "teacher1@" not in text and TOKEN not in text
    s = GraphSettings("tenant", "client", client_secret="super-secret")
    assert "super-secret" not in repr(s)
    for k in ("ADOPTION_KIT_TENANT_ID", "ADOPTION_KIT_CLIENT_ID", "ADOPTION_KIT_CLIENT_SECRET",
              "ADOPTION_KIT_CERT_KEY_PATH", "ADOPTION_KIT_CERT_THUMBPRINT"):
        monkeypatch.delenv(k, raising=False)
    with pytest.raises(GraphError):
        GraphSettings.from_env()
    monkeypatch.setenv("ADOPTION_KIT_TENANT_ID", "t")
    monkeypatch.setenv("ADOPTION_KIT_CLIENT_ID", "c")
    with pytest.raises(GraphError, match="SECRET"):
        GraphSettings.from_env()


def test_msal_token_provider(monkeypatch):
    created = {}

    class FakeApp:
        def __init__(self, client_id, authority, client_credential):
            created.update(client_id=client_id, authority=authority, cred=client_credential)
            self.ok = True

        def acquire_token_for_client(self, scopes):
            assert scopes == ["https://graph.microsoft.com/.default"]
            return {"access_token": TOKEN} if self.ok else {"error": "invalid_client", "error_description": "x"}

    import msal

    monkeypatch.setattr(msal, "ConfidentialClientApplication", FakeApp)
    get = graph.msal_token_provider(GraphSettings("tid", "cid", client_secret="s3cret"))
    assert get() == TOKEN
    assert created["authority"] == "https://login.microsoftonline.com/tid" and created["cred"] == "s3cret"


def test_live_ingest_against_mock_graph(dataset, tmp_path, cfg, monkeypatch, caplog):
    """모의 Graph 서버가 합성 CSV를 돌려주면 --graph 경로가 끝까지 동작하고 dataMode는 graph가 된다."""
    caplog.set_level(logging.DEBUG)
    latest = dataset / "reports" / "2026-10-26"
    files = {
        "getMicrosoft365CopilotUsageUserDetail": schema.COPILOT_REPORT,
        "getM365AppUserDetail": schema.M365_APP_REPORT,
        "getTeamsUserActivityUserDetail": schema.TEAMS_REPORT,
    }

    def handler(req):
        if req.url.host == "graph.microsoft.com":
            name = next(n for n in files if n in req.url.path)
            period = req.url.path.split("period='")[1].split("'")[0]
            return httpx.Response(302, headers={"Location": f"https://reports.office.com/data/download/{name}_{period}"})
        token = req.url.path.rsplit("/", 1)[1]
        return httpx.Response(200, content=(latest / f"{token}.csv").read_bytes())

    monkeypatch.setenv(privacy.KEY_ENV, "live-test-key-" + "x" * 30)
    key, eph = privacy.load_key(required=True)
    pseudo = privacy.Pseudonymizer(key)
    roster = privacy.load_roster(dataset / "roster.csv", pseudo)
    c, _ = make_client(handler)
    batch = graph.pull_batch(c, pseudo)
    assert batch.copilot_periods == {7, 28, 90, 180} and batch.m365_periods == {7, 30, 90, 180}
    store = tmp_path / "store"
    meta = privacy.ingest_batches([batch], roster, store, cfg, "graph", "graph", eph)
    assert meta["dataMode"] == "graph" and meta["snapshots"] == ["2026-10-26"]

    from fastapi.testclient import TestClient

    from kit.api import create_app

    with TestClient(create_app(store, cfg)) as cl:
        s = cl.get("/api/v1/summary").json()
        assert s["dataMode"] == "graph" and s["licensedUsers"] > 0
        assert s["weekOverWeekDelta"] is None  # 스냅숏이 하나뿐이라 추세 없음
        assert cl.get("/api/v1/schools").json()["total"] == s["schoolCount"]
    blob = (store / "meta.json").read_text() + "".join(p.read_text() for p in (store / "snapshots").glob("*.json"))
    assert "@" not in blob
    logs = "\n".join(r.getMessage() for r in caplog.records)
    assert TOKEN not in logs and "@ulsan-demo" not in logs and "reports.office.com/data" not in logs
    assert json.loads((store / "meta.json").read_text())["pseudonymKey"] == "configured"
