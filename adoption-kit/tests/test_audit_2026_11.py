"""2026-11-10 점검에서 고친 것: HEAD 허용, robots.txt, http→https 넘기기, 공개 API 문서의 서버 목록."""
import copy

import pytest


def test_head_is_allowed_on_pages(client):
    for path in ("/", "/privacy.html", "/healthz", "/assets/app.js", "/robots.txt"):
        r = client.head(path)
        assert r.status_code == 200, path
        assert r.content == b""
        assert r.headers["x-content-type-options"] == "nosniff"
    # API는 그대로 GET만
    assert client.post("/api/v1/summary").status_code == 405


def test_robots_blocks_api_only(client):
    r = client.get("/robots.txt")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/plain")
    lines = r.text.splitlines()
    assert "User-agent: *" in lines and "Disallow: /api/" in lines and "Disallow: /" not in lines


def test_pages_are_hidden_from_search(client):
    # 2026-11-11: 화면·파일·API 모두 검색에 나오지 않게(noindex) 한다. robots.txt로 화면을 막지는 않는다(막으면 로봇이 noindex를 못 읽는다)
    for path in ("/", "/privacy.html", "/assets/app.js", "/api/v1/summary", "/robots.txt"):
        assert client.get(path).headers["x-robots-tag"] == "noindex, nofollow", path


def test_openapi_servers_have_no_local_address(spec):
    urls = [s["url"] for s in spec["servers"]]
    assert urls == ["https://adoption.example.com"]
    assert "127.0.0.1" not in str(spec["servers"]) and "아직 배포 안 함" not in str(spec["servers"])


def test_no_redirect_without_public_origin(client):
    r = client.get("/", headers={"x-forwarded-proto": "http"}, follow_redirects=False)
    assert r.status_code == 200


@pytest.fixture(scope="module")
def https_client(store, cfg):
    from fastapi.testclient import TestClient

    from kit.api import create_app

    c2 = copy.deepcopy(cfg)
    c2["api"]["public_origin"] = "https://adoption.example.test/"
    with TestClient(create_app(store, c2)) as c:
        yield c


def test_http_is_sent_to_https_public_origin(https_client):
    r = https_client.get("/api/v1/summary?period=D7", headers={"x-forwarded-proto": "http", "host": "evil.example"}, follow_redirects=False)
    assert r.status_code == 308
    assert r.headers["location"] == "https://adoption.example.test/api/v1/summary?period=D7"   # 호스트 헤더는 믿지 않는다
    assert r.headers["strict-transport-security"].startswith("max-age=")
    r = https_client.get("/", headers={"cf-visitor": '{"scheme":"http"}'}, follow_redirects=False)
    assert r.status_code == 308 and r.headers["location"] == "https://adoption.example.test/"
    # https로 온 요청과 서버 안 직접 요청은 그대로
    assert https_client.get("/", headers={"x-forwarded-proto": "https", "cf-visitor": '{"scheme":"https"}'}, follow_redirects=False).status_code == 200
    assert https_client.get("/healthz", follow_redirects=False).status_code == 200


def test_public_origin_must_be_https(store, cfg):
    from fastapi.testclient import TestClient

    from kit.api import create_app

    c2 = copy.deepcopy(cfg)
    c2["api"]["public_origin"] = "http://adoption.example.test"
    with TestClient(create_app(store, c2)) as c:
        assert c.get("/", headers={"x-forwarded-proto": "http"}, follow_redirects=False).status_code == 200
