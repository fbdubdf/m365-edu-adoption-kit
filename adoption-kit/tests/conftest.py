"""공용 픽스처: 작은 합성 데이터 세트(학교 30곳) → 집계 저장소 → API 클라이언트."""

from __future__ import annotations

import copy
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from kit import privacy, synth  # noqa: E402
from kit.config import load_config  # noqa: E402


@pytest.fixture(autouse=True)
def _no_key_env(monkeypatch):
    """개발자 환경의 키 변수가 테스트에 섞이지 않게 한다."""
    monkeypatch.delenv(privacy.KEY_ENV, raising=False)
    monkeypatch.delenv(privacy.KEY_FILE_ENV, raising=False)


@pytest.fixture(scope="session")
def cfg():
    c = load_config()
    c["api"]["rate_limit_per_minute"] = 0  # 계약 테스트에서는 끈다(따로 테스트)
    return c


@pytest.fixture(scope="session")
def dataset(tmp_path_factory) -> Path:
    out = tmp_path_factory.mktemp("data") / "synthetic"
    synth.generate(out, seed=7, n_schools=30)
    return out


@pytest.fixture(scope="session")
def store(dataset, cfg, tmp_path_factory) -> Path:
    s = tmp_path_factory.mktemp("store") / "store"
    privacy.ingest_directory(dataset, dataset / "roster.csv", s, cfg, replace=True)
    return s


@pytest.fixture(scope="session")
def client(store, cfg):
    from fastapi.testclient import TestClient

    from kit.api import create_app

    with TestClient(create_app(store, cfg)) as c:
        yield c


@pytest.fixture(scope="session")
def spec():
    from kit.openapi_spec import build_spec

    return build_spec()


@pytest.fixture
def cfg_copy(cfg):
    return copy.deepcopy(cfg)


# ---------------------------------------------------------------------------
# OpenAPI 3.0 스키마의 작은 검증기(테스트 전용). 응답에 문서에 없는 필드가 있으면 실패한다.
# ---------------------------------------------------------------------------
def _resolve(spec: dict, ref: str) -> dict:
    node = spec
    for part in ref.lstrip("#/").split("/"):
        node = node[part]
    return node


def validate_schema(instance, schema: dict, spec: dict, path: str = "$") -> None:
    if "$ref" in schema:
        schema = _resolve(spec, schema["$ref"])
    if instance is None:
        assert schema.get("nullable"), f"{path}: null을 허용하지 않음"
        return
    if "enum" in schema:
        assert instance in schema["enum"], f"{path}: {instance!r} not in enum"
    t = schema.get("type")
    if t == "object":
        assert isinstance(instance, dict), f"{path}: object 아님"
        props = schema.get("properties", {})
        for req in schema.get("required", []):
            assert req in instance, f"{path}: 필수 필드 {req} 없음"
        extra = set(instance) - set(props)
        assert not extra, f"{path}: 문서에 없는 필드 {extra}"
        for k, v in instance.items():
            validate_schema(v, props[k], spec, f"{path}.{k}")
    elif t == "array":
        assert isinstance(instance, list), f"{path}: array 아님"
        for i, v in enumerate(instance):
            validate_schema(v, schema.get("items", {}), spec, f"{path}[{i}]")
    elif t == "string":
        assert isinstance(instance, str), f"{path}: string 아님"
        if "pattern" in schema:
            assert re.search(schema["pattern"], instance), f"{path}: pattern 불일치"
    elif t == "integer":
        assert isinstance(instance, int) and not isinstance(instance, bool), f"{path}: integer 아님"
    elif t == "number":
        assert isinstance(instance, (int, float)) and not isinstance(instance, bool), f"{path}: number 아님"
    elif t == "boolean":
        assert isinstance(instance, bool), f"{path}: boolean 아님"
    if isinstance(instance, (int, float)) and not isinstance(instance, bool):
        if "minimum" in schema:
            assert instance >= schema["minimum"], f"{path}: minimum"
        if "maximum" in schema:
            assert instance <= schema["maximum"], f"{path}: maximum"


def response_schema(spec: dict, path: str, status: str = "200") -> dict:
    resp = spec["paths"][path]["get"]["responses"][status]
    if "$ref" in resp:
        resp = _resolve(spec, resp["$ref"])
    return resp["content"]["application/json"]["schema"]
