"""Opt-in contract test against a running adoption metrics API (Track A).

Skipped unless NOTIFY_LIVE_API_BASE is set, e.g.
    NOTIFY_LIVE_API_BASE=http://127.0.0.1:8000 pytest notify/tests/test_live_contract.py
or run notify/docs/e2e_live.py, which starts `python -m kit serve` on a spare port.
Talks HTTP only; imports nothing from adoption-kit.
"""

from __future__ import annotations

import json
import os

import pytest

from notify.digest import MAX_PAYLOAD_BYTES, HttpPolicy, build_card, build_payload, collect, get_json, main

from .test_notify_digest import INSIGHT_FIELDS, SCHOOL_FIELDS, SUMMARY_FIELDS, card_validator

BASE = os.environ.get("NOTIFY_LIVE_API_BASE")
pytestmark = pytest.mark.skipif(not BASE, reason="NOTIFY_LIVE_API_BASE not set")
POLICY = HttpPolicy(timeout=10, retries=1, backoff=0.2)


@pytest.mark.parametrize("period", ["D7", "D28", "D90", "D180"])
def test_live_summary_shape(period):
    s = get_json(BASE, "/api/v1/summary", {"period": period}, POLICY)
    assert set(s) == SUMMARY_FIELDS
    assert s["period"] == period and s["dataMode"] in ("synthetic", "graph")
    assert isinstance(s["kAnonymity"], int)
    for k in ("activeRate", "habitualRate"):
        assert s[k] is None or 0 <= s[k] <= 100  # percent, not a 0-1 fraction


def test_live_schools_shape_and_suppression():
    doc = get_json(BASE, "/api/v1/schools", {"period": "D28", "limit": 50}, POLICY)
    assert set(doc) == {"items", "total"} and doc["total"] >= len(doc["items"])
    for s in doc["items"]:
        assert set(s) == SCHOOL_FIELDS
        if s["suppressed"]:
            assert s["activeRate"] is None and s["habitualRate"] is None
        else:
            assert s["status"] in ("leading", "growing", "stalled", "not_started")
            assert 0 <= s["activeRate"] <= 100


@pytest.mark.parametrize("status,sort,order", [("stalled", "trendDelta", "asc"), ("leading", "habitualRate", "desc")])
def test_live_filters_used_by_digest(status, sort, order):
    doc = get_json(BASE, "/api/v1/schools", {"period": "D28", "status": status, "sort": sort, "order": order, "limit": 3}, POLICY)
    assert len(doc["items"]) <= 3
    assert all(s["status"] == status for s in doc["items"])
    vals = [s[sort] for s in doc["items"] if s[sort] is not None]
    assert vals == sorted(vals, reverse=(order == "desc"))


def test_live_insights_shape():
    doc = get_json(BASE, "/api/v1/insights", {"period": "D28", "limit": 20}, POLICY)
    assert len(doc["items"]) <= 20
    for i in doc["items"]:
        assert set(i) == INSIGHT_FIELDS
        assert i["type"] in ("stalled", "champion", "training_gap", "not_started")


def test_live_error_shape():
    with pytest.raises(Exception) as ei:
        get_json(BASE, "/api/v1/summary", {"period": "D30"}, POLICY)
    assert getattr(ei.value, "code", None)  # {error, code}


def test_live_card_is_valid_and_small(card_schema):
    card = build_card(collect(BASE, "D28", POLICY), "https://adoption.example.com/")
    assert not list(card_validator(card_schema).iter_errors(card))
    assert len(json.dumps(build_payload(card), ensure_ascii=False).encode("utf-8")) < MAX_PAYLOAD_BYTES


def test_live_dry_run(capsys):
    assert main(["--dry-run", "--api-base", BASE]) == 0
    assert json.loads(capsys.readouterr().out)["type"] == "message"
