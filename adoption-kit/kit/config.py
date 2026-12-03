"""config.toml 읽기. 파일에 없는 값은 기본값을 쓴다."""

from __future__ import annotations

import copy
import os
import tomllib
from pathlib import Path
from typing import Any

KIT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG_PATH = KIT_ROOT / "config.toml"

DEFAULTS: dict[str, Any] = {
    "district": {"name": "울산(가상) 교육청 데모"},
    "privacy": {"k_anonymity": 10},
    "habitual": {"window_days": 28, "days_per_week": 2},
    "status": {
        "not_started_active_below": 5.0,
        "stalled_habitual_below": 15.0,
        "stalled_consecutive_declines": 2,
        "decline_min_pp": 0.5,
        "leading_active_min": 60.0,
        "leading_habitual_min": 35.0,
    },
    "training_gap": {"m365_doc_active_min": 60.0, "gap_min_pp": 35.0},
    "insights": {"max_school_ids": 10},
    "api": {
        "rate_limit_per_minute": 120,
        "cors_origins": [],
        "trusted_client_ip_header": "",
        # 공개 주소(https://…)를 적으면 Cloudflare가 http로 받은 요청을 그 주소의 https로 넘긴다. 비우면 넘기지 않는다.
        "public_origin": "",
    },
}


def _merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    out = copy.deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _merge(out[key], value)
        else:
            out[key] = value
    return out


def load_config(path: str | os.PathLike[str] | None = None) -> dict[str, Any]:
    """설정을 읽는다. 우선순위: 인자 > ADOPTION_KIT_CONFIG 환경 변수 > 기본 config.toml."""
    chosen = path or os.environ.get("ADOPTION_KIT_CONFIG") or DEFAULT_CONFIG_PATH
    p = Path(chosen)
    data: dict[str, Any] = {}
    if p.exists():
        with p.open("rb") as fh:
            data = tomllib.load(fh)
    cfg = _merge(DEFAULTS, data)
    k = int(cfg["privacy"]["k_anonymity"])
    if k < 2:
        raise ValueError("privacy.k_anonymity는 2 이상이어야 합니다.")
    cfg["privacy"]["k_anonymity"] = k
    return cfg
