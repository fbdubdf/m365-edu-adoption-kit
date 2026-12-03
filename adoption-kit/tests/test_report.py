"""보고서(인쇄용 단일 HTML)와 CLI."""

from __future__ import annotations

import re

from kit.cli import main
from kit.metrics import Metrics
from kit.report import render_report, trend_svg


def test_report_renders_all_sections(store, cfg):
    html = render_report(Metrics(store, cfg), "D28")
    assert html.startswith("<!doctype html>") and '<html lang="ko">' in html
    assert "Microsoft 365 Copilot 도입 현황 보고 (합성 데이터)" in html
    assert "합성 데이터 데모 — 실제 학교·교사 데이터 아님" in html
    for section in ("1. 요약", "2. 도입 퍼널과 추세", "3. 주의가 필요한 학교", "4. 선도 학교(챔피언 후보)",
                    "5. 권장 다음 조치", "6. 방법과 개인정보"):
        assert section in html
    assert "size: A4" in html and "@media print" in html
    assert "<svg" in html and "<table>" in html
    assert "HMAC-SHA256" in html and "k-익명" in html and "검증 범위" in html


def test_report_is_self_contained(store, cfg):
    html = render_report(Metrics(store, cfg), "D7")
    assert "<script" not in html and "<link" not in html and "<img" not in html
    assert not re.search(r"""(src|href)=["']https?://""", html)
    assert "@import" not in html and "url(" not in html
    assert "최근 7일" in html
    assert "@" not in html.replace("@page", "").replace("@media", "")


def test_trend_svg_handles_gaps():
    pts = [{"week": "2026-10-05", "activeRate": 10.0}, {"week": "2026-10-12", "activeRate": None},
           {"week": "2026-10-19", "activeRate": 30.0}]
    svg = trend_svg(pts)
    assert svg.count("<polyline") == 2 and "role=\"img\"" in svg and "<desc>" in svg


def test_cli_report_command(store, tmp_path, capsys):
    out = tmp_path / "out" / "report.html"
    code = main(["report", "--store", str(store), "--period", "D28", "--out", str(out)])
    assert code == 0 and out.exists()
    assert "도입 현황 보고" in out.read_text(encoding="utf-8")


def test_cli_synth_ingest_round_trip(tmp_path, capsys):
    data, store = tmp_path / "data", tmp_path / "store"
    assert main(["synth", "--out", str(data), "--schools", "8", "--weeks", "3", "--seed", "2"]) == 0
    assert main(["ingest", "--from", str(data), "--store", str(store), "--replace"]) == 0
    out = capsys.readouterr().out
    assert "합성 데이터 생성" in out and "집계 저장소" in out and "임시 HMAC 키" in out
    assert (store / "meta.json").exists() and len(list((store / "snapshots").glob("*.json"))) == 3


def test_cli_graph_requires_roster(capsys):
    assert main(["ingest", "--graph"]) == 2
    assert "--roster" in capsys.readouterr().err


def test_cli_openapi_writes_files(tmp_path):
    assert main(["openapi", "--out", str(tmp_path)]) == 0
    assert (tmp_path / "openapi.yaml").read_text(encoding="utf-8").splitlines()[1] == 'openapi: "3.0.3"'
