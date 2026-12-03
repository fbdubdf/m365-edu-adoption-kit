"""API 계약 테스트: PLAN.md의 엔드포인트·필드, 파라미터 검증, 404, 정렬·필터, OpenAPI 3.0.3 일치, 보안 헤더."""

from __future__ import annotations

import json

import pytest
from conftest import response_schema, validate_schema
from fastapi.testclient import TestClient

from kit import openapi_spec, schema
from kit.api import RateLimiter, create_app
from kit.config import KIT_ROOT

# PLAN.md 계약의 필드(그대로 옮김)
SUMMARY_FIELDS = {"district", "period", "generatedAt", "dataMode", "schoolCount", "licensedUsers", "activeUsers",
                  "activeRate", "habitualRate", "promptsPerActiveUser", "weekOverWeekDelta", "kAnonymity"}
SCHOOL_FIELDS = {"schoolId", "name", "level", "licensedUsers", "activeRate", "habitualRate", "promptsPerActiveUser",
                 "trendDelta", "status", "suppressed"}
DETAIL_EXTRA = {"appBreadth", "weekly", "recommendations_ko"}
APP_BREADTH_KEYS = {"word", "excel", "powerpoint", "outlook", "teams", "onenote"}
INSIGHT_FIELDS = {"type", "schoolIds", "title_ko", "detail_ko", "action_ko"}


def all_schools(client, **params):
    out, offset = [], 0
    while True:
        q = {**params, "limit": 50, "offset": offset}
        page = client.get("/api/v1/schools", params=q).json()
        out += page["items"]
        offset += 50
        if offset >= page["total"]:
            return out, page["total"]


# ---------------------------------------------------------------- 엔드포인트별 계약
def test_healthz(client, spec):
    r = client.get("/healthz")
    assert r.status_code == 200 and r.json() == {"ok": True}
    validate_schema(r.json(), response_schema(spec, "/healthz"), spec)


@pytest.mark.parametrize("period", ["D7", "D28", "D90", "D180"])
def test_summary_contract(client, spec, period):
    r = client.get("/api/v1/summary", params={"period": period})
    assert r.status_code == 200
    body = r.json()
    assert set(body) == SUMMARY_FIELDS
    assert body["period"] == period and body["dataMode"] in ("synthetic", "graph")
    validate_schema(body, response_schema(spec, "/api/v1/summary"), spec)
    assert r.headers["content-type"].startswith("application/json")


def test_summary_default_period_is_d28(client):
    assert client.get("/api/v1/summary").json()["period"] == "D28"


def test_schools_contract_and_defaults(client, spec):
    r = client.get("/api/v1/schools")
    body = r.json()
    assert r.status_code == 200 and set(body) == {"items", "total"}
    assert len(body["items"]) == min(20, body["total"])  # 기본 limit 20
    for it in body["items"]:
        assert set(it) == SCHOOL_FIELDS
    validate_schema(body, response_schema(spec, "/api/v1/schools"), spec)


def test_school_detail_contract(client, spec):
    items, _ = all_schools(client)
    for it in items[:12]:
        r = client.get(f"/api/v1/schools/{it['schoolId']}", params={"period": "D7"})
        assert r.status_code == 200
        d = r.json()
        assert set(d) == SCHOOL_FIELDS | DETAIL_EXTRA
        assert set(d["appBreadth"]) == APP_BREADTH_KEYS
        assert all(set(w) == {"week", "activeRate"} for w in d["weekly"])
        assert all(isinstance(t, str) for t in d["recommendations_ko"])
        validate_schema(d, response_schema(spec, "/api/v1/schools/{schoolId}"), spec)
        assert {k: d[k] for k in SCHOOL_FIELDS} == next(
            s for s in all_schools(client, period="D7")[0] if s["schoolId"] == it["schoolId"])


def test_insights_contract(client, spec):
    r = client.get("/api/v1/insights", params={"period": "D28", "limit": 20})
    body = r.json()
    assert r.status_code == 200 and set(body) == {"items"}
    assert 1 <= len(body["items"]) <= 20
    for it in body["items"]:
        assert set(it) == INSIGHT_FIELDS and it["type"] in ("stalled", "champion", "training_gap", "not_started")
    validate_schema(body, response_schema(spec, "/api/v1/insights"), spec)
    assert len(client.get("/api/v1/insights", params={"limit": 1}).json()["items"]) == 1
    assert len(client.get("/api/v1/insights").json()["items"]) <= 10  # 기본 10


# ---------------------------------------------------------------- 검증
@pytest.mark.parametrize("path,params,word", [
    ("/api/v1/summary", {"period": "D30"}, "period"),
    ("/api/v1/summary", {"period": "d28"}, "period"),
    ("/api/v1/schools", {"level": "college"}, "level"),
    ("/api/v1/schools", {"status": "suppressed"}, "status"),
    ("/api/v1/schools", {"sort": "licensedUsers"}, "sort"),
    ("/api/v1/schools", {"order": "up"}, "order"),
    ("/api/v1/schools", {"limit": "0"}, "limit"),
    ("/api/v1/schools", {"limit": "51"}, "limit"),
    ("/api/v1/schools", {"limit": "abc"}, "limit"),
    ("/api/v1/schools", {"limit": "-1"}, "limit"),
    ("/api/v1/schools", {"limit": "1.5"}, "limit"),
    ("/api/v1/schools", {"offset": "-3"}, "offset"),
    ("/api/v1/insights", {"limit": "0"}, "limit"),
    ("/api/v1/insights", {"limit": "21"}, "limit"),
    ("/api/v1/insights", {"period": "ALL"}, "period"),
    ("/api/v1/schools/ES-001", {"period": "D1"}, "period"),
])
def test_invalid_parameters_return_korean_400(client, path, params, word):
    r = client.get(path, params=params)
    assert r.status_code == 400
    body = r.json()
    assert body["code"] == "invalid_parameter" and word in body["error"]
    assert any("\uac00" <= ch <= "\ud7a3" for ch in body["error"])  # 한글 메시지


def test_limit_bounds_accepted(client):
    assert len(client.get("/api/v1/schools", params={"limit": 1}).json()["items"]) == 1
    assert client.get("/api/v1/schools", params={"limit": 50}).status_code == 200
    assert client.get("/api/v1/insights", params={"limit": 20}).status_code == 200


def test_unknown_school_404_and_bad_id_400(client):
    r = client.get("/api/v1/schools/XX-999")
    assert r.status_code == 404 and r.json()["code"] == "not_found" and "학교" in r.json()["error"]
    r = client.get("/api/v1/schools/가나다")
    assert r.status_code == 400 and r.json()["code"] == "invalid_parameter"
    r = client.get("/api/v1/schools/" + "A" * 33)
    assert r.status_code == 400


def test_unknown_route_and_method(client):
    r = client.get("/api/v1/teachers")
    assert r.status_code == 404 and r.json()["code"] == "not_found"
    r = client.post("/api/v1/summary")
    assert r.status_code == 405 and r.json()["code"] == "method_not_allowed"


# ---------------------------------------------------------------- 필터·정렬·페이지
@pytest.mark.parametrize("level", schema.LEVELS)
def test_level_filter(client, level):
    items, total = all_schools(client, level=level)
    assert total == len(items) and items and all(s["level"] == level for s in items)


@pytest.mark.parametrize("status", schema.STATUSES)
def test_status_filter_excludes_suppressed(client, status):
    items, total = all_schools(client, status=status)
    assert total == len(items)
    assert all(s["status"] == status and not s["suppressed"] for s in items)


def test_filters_partition_all_schools(client):
    everything, total = all_schools(client)
    assert total == client.get("/api/v1/summary").json()["schoolCount"]
    by_status = sum(all_schools(client, status=s)[1] for s in schema.STATUSES)
    hidden = sum(1 for s in everything if s["suppressed"])
    assert by_status + hidden == total
    assert sum(all_schools(client, level=lv)[1] for lv in schema.LEVELS) == total


@pytest.mark.parametrize("sort", ["activeRate", "habitualRate", "trendDelta"])
@pytest.mark.parametrize("order", ["asc", "desc"])
def test_numeric_sort_with_nulls_last(client, sort, order):
    items, _ = all_schools(client, sort=sort, order=order)
    vals = [s[sort] for s in items]
    present = [v for v in vals if v is not None]
    assert vals[: len(present)] == present  # null은 뒤
    assert present == sorted(present, reverse=order == "desc")


def test_name_sort(client):
    asc, _ = all_schools(client, sort="name", order="asc")
    names = [s["name"] for s in asc]
    assert names == sorted(names)
    desc, _ = all_schools(client, sort="name", order="desc")
    assert [s["name"] for s in desc] == sorted(names, reverse=True)


def test_offset_paging_covers_everything_once(client):
    pages = [client.get("/api/v1/schools", params={"limit": 7, "offset": o, "sort": "name", "order": "asc"}).json()
             for o in range(0, 35, 7)]
    ids = [s["schoolId"] for p in pages for s in p["items"]]
    assert len(ids) == len(set(ids)) == pages[0]["total"]
    beyond = client.get("/api/v1/schools", params={"offset": 1000}).json()
    assert beyond["items"] == [] and beyond["total"] == pages[0]["total"]


def test_no_identifiers_in_any_response(client):
    texts = [client.get("/api/v1/summary").text, client.get("/api/v1/insights?limit=20").text]
    items, _ = all_schools(client)
    texts.append(json.dumps(items, ensure_ascii=False))
    texts += [client.get(f"/api/v1/schools/{s['schoolId']}").text for s in items]
    blob = "\n".join(texts)
    assert "@" not in blob and "가상 교사" not in blob


# ---------------------------------------------------------------- 보안
def test_security_headers_and_no_cors_by_default(client):
    r = client.get("/api/v1/summary", headers={"Origin": "https://evil.example"})
    assert "access-control-allow-origin" not in r.headers
    for h in ("content-security-policy", "x-content-type-options", "x-frame-options", "referrer-policy"):
        assert h in r.headers
    assert "frame-ancestors 'none'" in r.headers["content-security-policy"]
    assert r.headers["cache-control"] == "no-store"
    pre = client.options("/api/v1/summary", headers={"Origin": "https://evil.example", "Access-Control-Request-Method": "GET"})
    assert "access-control-allow-origin" not in pre.headers


def test_cors_only_for_configured_origin(store, cfg_copy):
    cfg_copy["api"]["cors_origins"] = ["https://intro.example"]
    with TestClient(create_app(store, cfg_copy)) as c:
        ok = c.get("/api/v1/summary", headers={"Origin": "https://intro.example"})
        assert ok.headers.get("access-control-allow-origin") == "https://intro.example"
        bad = c.get("/api/v1/summary", headers={"Origin": "https://evil.example"})
        assert "access-control-allow-origin" not in bad.headers


def test_rate_limit_per_ip(store, cfg_copy):
    cfg_copy["api"]["rate_limit_per_minute"] = 3
    with TestClient(create_app(store, cfg_copy)) as c:
        codes = [c.get("/api/v1/summary").status_code for _ in range(4)]
        assert codes == [200, 200, 200, 429]
        r = c.get("/api/v1/summary")
        assert r.json()["code"] == "rate_limited" and "요청이 너무 많습니다" in r.json()["error"]
        assert int(r.headers["retry-after"]) >= 1
        assert c.get("/healthz").status_code == 200  # 상태 확인은 제한 밖


def test_rate_limiter_window_and_memory_bound():
    rl = RateLimiter(2, max_clients=3)
    assert rl.check("a", now=0) is None and rl.check("a", now=1) is None
    assert rl.check("a", now=2) is not None
    assert rl.check("a", now=61) is None  # 다음 1분 창
    for ip in ("b", "c", "d", "e"):
        rl.check(ip, now=61)
    assert len(rl._buckets) == 3


def test_no_data_returns_503(tmp_path, cfg):
    with TestClient(create_app(tmp_path / "empty", cfg)) as c:
        r = c.get("/api/v1/summary")
        assert r.status_code == 503 and r.json()["code"] == "no_data"
        assert c.get("/healthz").json() == {"ok": True}


# ---------------------------------------------------------------- OpenAPI 3.0.3
def _walk(node):
    if isinstance(node, dict):
        yield node
        for v in node.values():
            yield from _walk(v)
    elif isinstance(node, list):
        for v in node:
            yield from _walk(v)


def test_openapi_is_303_without_composition(client, spec):
    served = client.get("/openapi.json").json()
    assert served == spec and spec["openapi"] == "3.0.3"
    for node in _walk(spec):
        assert not {"oneOf", "anyOf", "allOf", "not"} & set(node), node
    for path, ops in spec["paths"].items():
        for method, op in ops.items():
            assert method == "get" and op["operationId"] and op["description"] and op["summary"]
            for prm in op.get("parameters", []):
                assert prm["in"] in ("query", "path") and prm["description"]
                assert prm["schema"]["type"] in ("string", "integer")  # 평평한 파라미터만
            assert "200" in op["responses"]
    assert {op["get"]["operationId"] for op in spec["paths"].values()} == {
        "getSummary", "listSchools", "getSchool", "listInsights", "getHealth"}


def test_openapi_paths_match_routes(spec):
    app = create_app(KIT_ROOT / "out" / "missing-store")
    routes = {r.path for r in app.routes if getattr(r, "include_in_schema", False) and r.path.startswith(("/api", "/healthz"))}
    assert routes == set(spec["paths"]) == {"/api/v1/summary", "/api/v1/schools", "/api/v1/schools/{schoolId}",
                                            "/api/v1/insights", "/healthz"}


def test_openapi_parameters_match_validation(client, spec):
    """문서의 enum 값은 모두 받아들이고, 정수 범위 경계도 문서와 같다."""
    for path, ops in spec["paths"].items():
        url = path.replace("{schoolId}", client.get("/api/v1/schools?limit=1").json()["items"][0]["schoolId"])
        for prm in ops["get"].get("parameters", []):
            if prm["in"] != "query":
                continue
            sch = prm["schema"]
            for v in sch.get("enum", []):
                assert client.get(url, params={prm["name"]: v}).status_code == 200, (path, prm["name"], v)
            if sch["type"] == "integer":
                assert client.get(url, params={prm["name"]: sch["minimum"]}).status_code == 200
                if sch["maximum"] <= 50:
                    assert client.get(url, params={prm["name"]: sch["maximum"]}).status_code == 200
                    assert client.get(url, params={prm["name"]: sch["maximum"] + 1}).status_code == 400


def test_openapi_files_in_repo_are_in_sync(client):
    yaml_file = (KIT_ROOT / "openapi" / "openapi.yaml").read_text(encoding="utf-8")
    json_file = (KIT_ROOT / "openapi" / "openapi.json").read_text(encoding="utf-8")
    assert yaml_file == openapi_spec.spec_yaml(), "python -m kit openapi 로 다시 만드세요"
    assert json_file == openapi_spec.spec_json()
    assert client.get("/openapi.yaml").text == yaml_file
    assert yaml_file.splitlines()[1] == 'openapi: "3.0.3"'


def test_dashboard_served_same_origin(client):
    r = client.get("/")
    assert r.status_code == 200 and "합성 데이터 데모" in r.text and 'lang="ko"' in r.text
    assert "https://" not in r.text.split("<body>")[0]  # head에 외부 리소스 없음
    assert client.get("/assets/app.js").status_code == 200
    assert client.get("/assets/styles.css").headers["content-type"].startswith("text/css")
    assert client.get("/assets/../kit/api.py").status_code == 404
    assert client.get("/assets/secret.txt").status_code == 404


def test_privacy_page_served(client):
    r = client.get("/privacy.html")
    assert r.status_code == 200 and "개인정보 처리방침" in r.text and "2026년 10월 29일" in r.text
    assert "<script" not in r.text and 'style="' not in r.text  # CSP(style-src 'self') 아래에서도 그대로 보이게
    assert '/assets/privacy.css' in r.text
    assert client.get("/assets/privacy.css").headers["content-type"].startswith("text/css")
    assert 'href="/privacy.html"' in client.get("/").text
