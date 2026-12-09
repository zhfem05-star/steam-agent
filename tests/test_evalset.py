"""평가 세트 v1·v2 검증: 형식(오프라인)과 truth_sql 재계산(requires_db)."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

import pytest

ROOT = Path(__file__).resolve().parents[1]
CASES_V1 = ROOT / "eval" / "cases_v1.yaml"
CASES_V2 = ROOT / "eval" / "cases_v2.yaml"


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


def _truth_cases(path: Path = CASES_V1) -> list[dict]:
    return [c for c in bt.load_cases(path)["cases"] if c["type"] in bt.TRUTH_TYPES]


@pytest.mark.requires_db
@pytest.mark.parametrize("case", _truth_cases(), ids=lambda c: c["id"])
def test_truth_sql_matches_expected(case: dict) -> None:
    result = bt.check_case(case)
    assert result.ok, (
        f"{result.case_id}: expected={result.expected} actual={result.actual} {result.message}"
    )


# ---------------------------------------------------------------- v2


def test_schema_v2() -> None:
    data = bt.load_cases(CASES_V2)
    assert data["version"] == "v2"
    assert data["as_of"] == "2026-11-26T12:00:00Z"
    assert bt.validate_schema(data) == []


def test_v2_counts_and_types() -> None:
    cases = bt.load_cases(CASES_V2)["cases"]
    assert 30 <= len(cases) <= 40
    assert {c["type"] for c in cases} == bt.CASE_TYPES
    # 각 케이스 note에 어려운 점을 적는다
    assert all(c.get("note") for c in cases)
    # 문서+데이터 혼합 chain과 날짜형 정답 케이스가 있다
    assert any(bt.DOCS_TOOL in (c.get("expected_tools") or []) for c in cases)
    assert any("expected_datetime" in c for c in cases)
    assert any(len(c.get("expected_sources") or []) > 1 for c in cases)


def test_v2_does_not_reuse_v1_questions() -> None:
    v1, v2 = bt.load_cases(CASES_V1), bt.load_cases(CASES_V2)
    assert bt.reused_questions(v2, v1) == []
    assert not {c["id"] for c in v1["cases"]} & {c["id"] for c in v2["cases"]}


def test_v1_schema_still_rejects_v2_fields() -> None:
    data = bt.load_cases(CASES_V1)
    case = {**data["cases"][0], "expected_datetime": "2026-11-30T18:00Z"}
    errors = bt.validate_schema({**data, "cases": [case, *data["cases"][1:]]})
    assert any("expected_datetime은 v2부터" in e for e in errors)


def _v2_with(case_update: dict, index: int = 0) -> list[str]:
    data = bt.load_cases(CASES_V2)
    cases = list(data["cases"])
    cases[index] = {**cases[index], **case_update}
    return bt.validate_schema({**data, "cases": cases})


def test_v2_schema_detects_errors() -> None:
    data = bt.load_cases(CASES_V2)
    assert any("as_of" in e for e in bt.validate_schema({**data, "as_of": "2026-11-27T00:00:00Z"}))
    assert any("합계" in e for e in bt.validate_schema({**data, "cases": data["cases"][:20]}))
    no_refusal = [c for c in data["cases"] if c["type"] != "refusal"]
    assert any("유형 누락" in e for e in bt.validate_schema({**data, "cases": no_refusal}))
    # 날짜 형식: 분 단위 UTC "Z"만
    assert any(
        "expected_datetime" in e for e in _v2_with({"expected_datetime": "2026-11-30 18:00"})
    )
    assert any(
        "expected_datetime" in e for e in _v2_with({"expected_datetime": ["2026-11-30T18:00:00Z"]})
    )
    # search_docs를 쓰는 chain은 expected_sources 필요, 경로 형식 검사
    chain_docs = next(
        i for i, c in enumerate(data["cases"]) if bt.DOCS_TOOL in (c.get("expected_tools") or [])
    )
    assert any("expected_sources" in e for e in _v2_with({"expected_sources": []}, chain_docs))
    assert any("경로" in e for e in _v2_with({"expected_sources": ["/docs/x.md"]}, chain_docs))
    # 데이터만 쓰는 numeric에 expected_sources는 오류
    assert any("expected_sources" in e for e in _v2_with({"expected_sources": ["README.md"]}))
    # expected도 expected_datetime도 없으면 오류
    num = dict(data["cases"][0])
    num.pop("expected")
    errors = bt.validate_schema({**data, "cases": [num, *data["cases"][1:]]})
    assert any("expected 없음" in e for e in errors)


def test_split_rows_and_datetime() -> None:
    from datetime import UTC, datetime, timedelta, timezone

    kst = timezone(timedelta(hours=9))
    numbers, datetimes = bt.split_rows(
        [{"n": 45, "t": datetime(2026, 11, 26, 11, 56, 5, tzinfo=UTC)}],
    )
    assert numbers == [45]
    assert datetimes == ["2026-11-26T11:56Z"]  # 초는 버린다
    assert bt.format_datetime(datetime(2026, 12, 4, 3, 0, tzinfo=kst)) == "2026-12-03T18:00Z"
    with pytest.raises(ValueError):
        bt.format_datetime(datetime(2026, 12, 4, 3, 0))  # 시간대 없음
    with pytest.raises(ValueError):
        bt.flatten_rows([{"t": datetime(2026, 11, 26, tzinfo=UTC)}])  # v1 경로는 수만
    assert bt.as_datetime_list(None) == []
    assert bt.as_datetime_list("2026-11-30T18:00Z") == ["2026-11-30T18:00Z"]


@pytest.mark.requires_db
@pytest.mark.parametrize("case", _truth_cases(CASES_V2), ids=lambda c: c["id"])
def test_truth_sql_matches_expected_v2(case: dict) -> None:
    result = bt.check_case(case)
    assert result.ok, (
        f"{result.case_id}: expected={result.expected} actual={result.actual} "
        f"datetime={result.expected_datetime} actual={result.actual_datetime} {result.message}"
    )
