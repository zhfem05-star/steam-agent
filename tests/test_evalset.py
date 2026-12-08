"""평가 세트 v1 검증: 형식(오프라인)과 truth_sql 재계산(requires_db)."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

import pytest

ROOT = Path(__file__).resolve().parents[1]
CASES_V1 = ROOT / "eval" / "cases_v1.yaml"


def _load_build_truth() -> ModuleType:
    # eval/은 pythonpath(src)에 없으므로 파일 경로로 불러온다
    spec = importlib.util.spec_from_file_location(
        "eval_build_truth", ROOT / "eval" / "build_truth.py"
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


bt = _load_build_truth()


def test_schema_v1() -> None:
    data = bt.load_cases(CASES_V1)
    assert data["version"] == "v1"
    assert bt.validate_schema(data) == []


def test_flatten_and_match() -> None:
    from decimal import Decimal

    assert bt.flatten_rows([{"a": 1, "b": Decimal("2")}, {"a": 3, "b": Decimal("2.5")}]) == [
        1,
        2,
        3,
        2.5,
    ]
    assert bt.numbers_match([100], [100], 0)
    assert not bt.numbers_match([100], [101], 0)
    assert bt.numbers_match([100], [100.9], 0.01)
    assert not bt.numbers_match([100, 1], [100], 0)
    with pytest.raises(ValueError):
        bt.flatten_rows([{"a": None}])


def test_schema_detects_errors() -> None:
    data = bt.load_cases(CASES_V1)
    broken = {**data, "cases": data["cases"][:-1]}
    assert any("개수" in e for e in bt.validate_schema(broken))


def _truth_cases() -> list[dict]:
    return [c for c in bt.load_cases(CASES_V1)["cases"] if c["type"] in bt.TRUTH_TYPES]


@pytest.mark.requires_db
@pytest.mark.parametrize("case", _truth_cases(), ids=lambda c: c["id"])
def test_truth_sql_matches_expected(case: dict) -> None:
    result = bt.check_case(case)
    assert result.ok, (
        f"{result.case_id}: expected={result.expected} actual={result.actual} {result.message}"
    )
