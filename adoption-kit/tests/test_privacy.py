"""가명처리(HMAC), 원본 식별자 누출 없음, k-익명 숨김, 숨김(concealed) 보고서 처리."""

from __future__ import annotations

import csv
import hashlib
import hmac
import json
import logging
import re
from datetime import date
from pathlib import Path

import pytest

from kit import privacy, schema, synth
from kit.config import KIT_ROOT
from kit.metrics import Metrics
from kit.privacy import (Pseudonymizer, PrivacyError, ReportBatch, Roster, UserActivity, build_snapshot,
                         load_key, secondary_suppress)
from kit.report import render_report

KEY = b"k" * 32
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")


# ---------------------------------------------------------------- HMAC
def test_pseudonym_is_keyed_hmac_sha256():
    p = Pseudonymizer(KEY)
    upn = "Teacher00001@ulsan-demo.example"
    expected = hmac.new(KEY, upn.casefold().encode(), hashlib.sha256).hexdigest()
    assert p(upn) == expected
    assert p("  teacher00001@ULSAN-DEMO.example ") == expected  # 대소문자·공백 정규화
    assert len(expected) == 64 and "@" not in expected
    assert Pseudonymizer(b"x" * 32)(upn) != expected  # 키가 다르면 값이 다르다
    assert "k" * 32 not in repr(p)


def test_short_key_rejected():
    with pytest.raises(PrivacyError):
        Pseudonymizer(b"short")


def test_load_key_sources(monkeypatch, tmp_path):
    key, eph = load_key(required=False)
    assert eph and len(key) >= 32
    with pytest.raises(PrivacyError):
        load_key(required=True)
    monkeypatch.setenv(privacy.KEY_ENV, "a" * 40)
    assert load_key(required=True) == (b"a" * 40, False)
    f = tmp_path / "hmac.key"
    f.write_text("b" * 64 + "\n")
    monkeypatch.setenv(privacy.KEY_FILE_ENV, str(f))
    assert load_key(required=True) == (b"b" * 64, False)
    f.write_text("short")
    with pytest.raises(PrivacyError):
        load_key(required=True)


def test_key_file_inside_repo_rejected(monkeypatch):
    inside = KIT_ROOT / "kit" / "oops.key"
    monkeypatch.setenv(privacy.KEY_FILE_ENV, str(inside))
    with pytest.raises(PrivacyError, match="저장소 안"):
        load_key(required=True)


def test_keygen_writes_private_file(tmp_path):
    p = privacy.write_new_key(tmp_path / "sub" / "hmac.key")
    assert (p.stat().st_mode & 0o777) == 0o600
    assert len(p.read_text().strip()) == 64
    with pytest.raises(PrivacyError):
        privacy.write_new_key(p)


# ---------------------------------------------------------------- 누출 없음(출력 폴더 전체 검색)
def test_no_raw_identifiers_in_store_report_api_or_logs(tmp_path, cfg, monkeypatch, caplog):
    data = tmp_path / "data"
    synth.generate(data, seed=3, n_schools=12, weeks=4)
    monkeypatch.setenv(privacy.KEY_ENV, "test-key-" + "z" * 40)
    caplog.set_level(logging.DEBUG)
    store = tmp_path / "out" / "store"
    privacy.ingest_directory(data, data / "roster.csv", store, cfg, replace=True)
    m = Metrics(store, cfg)
    (tmp_path / "out" / "report.html").write_text(render_report(m, "D28"), encoding="utf-8")

    from fastapi.testclient import TestClient

    from kit.api import create_app

    api_text = []
    with TestClient(create_app(store, cfg)) as c:
        for p in ("D7", "D28", "D90", "D180"):
            api_text.append(c.get(f"/api/v1/summary?period={p}").text)
            listing = c.get(f"/api/v1/schools?period={p}&limit=50").json()
            api_text.append(json.dumps(listing, ensure_ascii=False))
            for s in listing["items"]:
                api_text.append(c.get(f"/api/v1/schools/{s['schoolId']}?period={p}").text)
            api_text.append(c.get(f"/api/v1/insights?period={p}&limit=20").text)
    (tmp_path / "out" / "api.txt").write_text("\n".join(api_text), encoding="utf-8")
    (tmp_path / "out" / "log.txt").write_text("\n".join(r.getMessage() for r in caplog.records), encoding="utf-8")

    with (data / "roster.csv").open(encoding="utf-8-sig", newline="") as fh:
        upns = [r["userPrincipalName"] for r in csv.DictReader(fh)]
    pseudo = Pseudonymizer(("test-key-" + "z" * 40).encode())
    pseudonyms = [pseudo(u) for u in upns]
    out_files = [p for p in (tmp_path / "out").rglob("*") if p.is_file()]
    assert len(out_files) >= 6
    blob = "\n".join(p.read_text(encoding="utf-8") for p in out_files)
    assert not EMAIL_RE.search(blob), "출력에 이메일 형태 문자열이 있음"
    assert "ulsan-demo.example" not in blob
    assert "가상 교사" not in blob and "가상 직원" not in blob  # 표시 이름
    for u in upns:
        assert u.split("@")[0] not in blob
    # 가명 ID도 디스크에 남기지 않는다(집계만 저장)
    for pid in pseudonyms[:200]:
        assert pid not in blob


# ---------------------------------------------------------------- k-익명
def _batch(groups: dict[str, int], refresh: date = date(2026, 10, 26), active: dict[str, int] | None = None):
    r = refresh.toordinal()
    batch = ReportBatch(refresh=r)
    batch.copilot_periods = {7, 28, 90, 180}
    batch.copilot_has_active_days = {7, 28, 90, 180}
    batch.copilot_has_prompts = {7, 28, 90, 180}
    batch.concealed_votes = [False]
    user_school, schools = {}, {}
    for sid, n in groups.items():
        level = {"E": "elementary", "M": "middle", "H": "high"}[sid[0]]
        schools[sid] = {"name": f"{sid}학교", "level": level}
        n_active = n if active is None else active.get(sid, n)
        for i in range(n):
            pid = f"{sid}-{i}"
            is_active = i < n_active
            batch.users[pid] = UserActivity(
                last_any=r if is_active else None,
                last_app={"word": r} if is_active else {},
                prompts={p: (5 if is_active else 0) for p in (7, 28, 90, 180)},
                active_days={p: (9 if is_active else 0) for p in (7, 28, 90, 180)},
            )
            user_school[pid] = sid
    return batch, Roster(user_school=user_school, schools=schools)


def test_primary_suppression_below_k(cfg):
    batch, roster = _batch({"E1": 12, "E2": 15, "E3": 11, "E4": 9, "M1": 10, "M2": 20})
    snap = build_snapshot(batch, roster, cfg)
    assert snap["schools"]["E4"] == {"licensed": 9, "suppressed": True}  # 비율·사용자 값 없음
    assert snap["schools"]["M1"]["suppressed"] is False  # 정확히 k명이면 공개
    assert "byPeriod" in snap["schools"]["M1"]


def test_secondary_suppression_blocks_differencing(cfg):
    # 초등에서 9명 학교 하나만 숨기면 학교급 합계에서 빼서 알아낼 수 있다 → 가장 작은 학교를 하나 더 숨긴다.
    batch, roster = _batch({"E1": 30, "E2": 11, "E3": 9, "M1": 25, "M2": 14})
    snap = build_snapshot(batch, roster, cfg)
    hidden = {sid for sid, c in snap["schools"].items() if c["suppressed"]}
    assert hidden == {"E3", "E2"}
    # 숨긴 인원 합이 k 이상이면 더 숨기지 않는다
    batch, roster = _batch({"E1": 30, "E2": 4, "E3": 7, "M1": 25})
    snap = build_snapshot(batch, roster, cfg)
    assert {s for s, c in snap["schools"].items() if c["suppressed"]} == {"E2", "E3"}


def test_secondary_suppress_function():
    sizes = {"a": 3, "b": 12, "c": 40}
    assert secondary_suppress(sizes, {"g": ["a", "b", "c"]}, 10, {"a"}) == {"a", "b"}
    assert secondary_suppress(sizes, {"g": ["a", "b", "c"]}, 10, set()) == set()


def test_active_below_k_hides_active_based_values(cfg):
    batch, roster = _batch({"E1": 20, "E2": 20}, active={"E1": 4, "E2": 15})
    snap = build_snapshot(batch, roster, cfg)
    e1 = snap["schools"]["E1"]["byPeriod"]["D28"]
    assert e1["active"] == 4 and e1["prompts"] is None and e1["apps"] is None
    e2 = snap["schools"]["E2"]["byPeriod"]["D28"]
    assert e2["prompts"] == 75 and e2["apps"]["word"] == 15


def test_district_suppressed_when_tiny(cfg):
    batch, roster = _batch({"E1": 6})
    snap = build_snapshot(batch, roster, cfg)
    assert snap["district"] == {"licensed": 6, "suppressed": True}


def test_unmapped_users_counted_without_identity(cfg):
    batch, roster = _batch({"E1": 20, "E2": 20})
    for i in range(3):
        batch.users[f"x-{i}"] = UserActivity(last_any=batch.refresh)
    snap = build_snapshot(batch, roster, cfg)
    assert snap["unmappedUsers"] == "<10"
    assert snap["district"]["licensed"] == 43


def test_k_from_config_applies(cfg_copy):
    cfg_copy["privacy"]["k_anonymity"] = 25
    batch, roster = _batch({"E1": 30, "E2": 20, "E3": 12})
    snap = build_snapshot(batch, roster, cfg_copy)
    assert {s for s, c in snap["schools"].items() if c["suppressed"]} == {"E2", "E3"}


def test_api_shows_null_rates_for_suppressed(client):
    items = client.get("/api/v1/schools?limit=50&sort=name&order=asc").json()["items"]
    hidden = [s for s in items if s["suppressed"]]
    assert hidden, "합성 데이터에 숨김 학교가 있어야 한다"
    for s in hidden:
        assert s["activeRate"] is None and s["habitualRate"] is None and s["promptsPerActiveUser"] is None
        assert s["trendDelta"] is None and s["status"] is None
        d = client.get(f"/api/v1/schools/{s['schoolId']}").json()
        assert all(v is None for v in d["appBreadth"].values())
        assert all(w["activeRate"] is None for w in d["weekly"])
    for s in items:
        if s["licensedUsers"] < 10:
            assert s["suppressed"]


# ---------------------------------------------------------------- 숨김 처리된(concealed) 보고서
def test_concealed_reports_fall_back_to_district_only(tmp_path, cfg):
    data = tmp_path / "concealed"
    synth.generate(data, seed=5, n_schools=10, weeks=3, concealed=True)
    with (data / "reports" / "2026-10-26" / f"{schema.COPILOT_REPORT}_D28.csv").open(encoding="utf-8-sig") as fh:
        row = next(csv.DictReader(fh))
    assert schema.CONCEALED_ID_RE.match(row["User Principal Name"])
    store = tmp_path / "store"
    meta = privacy.ingest_directory(data, data / "roster.csv", store, cfg, replace=True)
    assert meta["concealed"] is True
    assert any("숨김 처리" in n for n in meta["notices"])
    snap = json.loads((store / "snapshots" / "2026-10-26.json").read_text())
    assert snap["schools"] == {} and snap["levels"] == {}

    from fastapi.testclient import TestClient

    from kit.api import create_app

    with TestClient(create_app(store, cfg)) as c:
        s = c.get("/api/v1/summary").json()
        assert s["licensedUsers"] > 0 and s["activeRate"] is not None
        r = c.get("/api/v1/schools")
        assert r.status_code == 409 and r.json()["code"] == "school_breakdown_unavailable"
        assert "숨김" in r.json()["error"]
        assert c.get("/api/v1/schools/ES-001").status_code == 409
        assert c.get("/api/v1/insights").json() == {"items": []}
    html = render_report(Metrics(store, cfg), "D28")
    assert "교육청 전체 지표만" in html


def test_is_concealed_detection():
    assert privacy.is_concealed(["E58EEF6A6BBD3D0293CB306D24A42057"] * 10)
    assert not privacy.is_concealed(["a@b.example"] * 10)
    assert not privacy.is_concealed([])


def test_store_rejects_mixing_data_modes(tmp_path, cfg, dataset, monkeypatch):
    store = tmp_path / "store"
    privacy.ingest_directory(dataset, dataset / "roster.csv", store, cfg, replace=True)
    plain = tmp_path / "plain"
    synth.generate(plain, seed=1, n_schools=4, weeks=2)
    (plain / "manifest.json").unlink()  # 합성 표시가 없으면 실데이터(graph)로 본다 → 키 필요
    monkeypatch.setenv(privacy.KEY_ENV, "q" * 40)
    with pytest.raises(PrivacyError, match="다른 종류"):
        privacy.ingest_directory(plain, plain / "roster.csv", store, cfg)


def test_real_csv_requires_configured_key(tmp_path, cfg):
    plain = tmp_path / "plain"
    synth.generate(plain, seed=1, n_schools=4, weeks=2)
    (plain / "manifest.json").unlink()
    with pytest.raises(PrivacyError, match="HMAC 키가 필요"):
        privacy.ingest_directory(plain, plain / "roster.csv", tmp_path / "s", cfg)


def test_v1_report_without_active_days_uses_documented_approximation(tmp_path, cfg):
    """v2 열(활성 일수)이 없으면 주간 스냅숏 4개로 습관화를 근사하고 그렇다고 알린다."""
    data = tmp_path / "v1"
    synth.generate(data, seed=9, n_schools=8, weeks=5)
    for f in (data / "reports").rglob(f"{schema.COPILOT_REPORT}_*.csv"):
        with f.open(encoding="utf-8-sig", newline="") as fh:
            rows = list(csv.DictReader(fh))
        with f.open("w", encoding="utf-8-sig", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=schema.COPILOT_V1_HEADERS, extrasaction="ignore")
            w.writeheader()
            w.writerows(rows)
    store = tmp_path / "store"
    meta = privacy.ingest_directory(data, data / "roster.csv", store, cfg, replace=True)
    snap = json.loads((store / "snapshots" / "2026-10-26.json").read_text())
    d28 = snap["district"]["byPeriod"]["D28"]
    assert d28["habitualApprox"] is True and d28["habitual"] is not None and d28["prompts"] is None
    assert any("근사치" in n for n in meta["notices"])
    # 첫 주들은 4주 기록이 없어 근사도 하지 않는다
    first = json.loads((store / "snapshots" / "2026-09-28.json").read_text())
    assert first["district"]["byPeriod"]["D28"]["habitual"] is None


def test_raw_rows_not_kept_on_batch(dataset):
    p = Pseudonymizer(KEY)
    batches = privacy.collect_batches(dataset / "reports" / "2026-10-26", p)
    assert len(batches) == 1
    b = batches[0]
    some = next(iter(b.users.values()))
    assert isinstance(some, UserActivity)
    assert all(len(k) == 64 for k in b.users)  # 가명 ID만 키로 남는다
    fields = set(vars(some))
    assert fields == {"last_any", "last_app", "prompts", "active_days", "m365_doc", "teams_meetings"}
