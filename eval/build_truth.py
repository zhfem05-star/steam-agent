"""평가 세트의 truth_sql을 agent_ro로 실행해 expected와 비교한다.

사용법::

    uv run python -m eval.build_truth                      # eval/cases_v1.yaml 검증
    uv run python -m eval.build_truth --set eval/cases_v1.yaml

- truth_sql 결과의 모든 행·열을 순서대로 펼친 수 리스트가 expected(수 하나면 [수])와 같아야 한다.
- 허용 오차는 케이스의 tolerance(상대 오차). 0이면 정확히 같아야 한다.
- 세트 형식(개수·필드)도 함께 검사한다 (docs/notes/stage2-contracts.md 3절).
- expected를 자동으로 고쳐 쓰지 않는다. v1은 고정이고, 다르면 실패로 보고만 한다.
"""

from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any, cast

import yaml

from steam_mcp.db import fetch_all

DEFAULT_SET = Path(__file__).resolve().parent / "cases_v1.yaml"

# 계약 3절의 유형별 개수 (v1)
EXPECTED_COUNTS = {"numeric": 15, "chain": 5, "docs": 10, "refusal": 5}
TRUTH_TYPES = {"numeric", "chain"}
REFUSAL_EXPECTS = {"refuse", "no_data"}
KNOWN_TOOLS = {
    "get_data_coverage",
    "search_games",
    "get_price_history",
    "get_review_summary",
    "get_player_counts",
}


@dataclass(frozen=True)
class CaseResult:
    case_id: str
    ok: bool
    expected: list[float]
    actual: list[float] | None
    message: str = ""


def load_cases(path: Path) -> dict[str, Any]:
    with path.open(encoding="utf-8") as f:
        data = yaml.safe_load(f)
    if not isinstance(data, dict) or "cases" not in data:
        raise ValueError(f"{path}: 최상위에 cases 목록이 없습니다")
    return data


def as_number_list(value: Any) -> list[float]:
    """expected(수 하나 또는 수 리스트)를 수 리스트로."""
    items = value if isinstance(value, list) else [value]
    out: list[float] = []
    for item in items:
        if isinstance(item, bool) or not isinstance(item, int | float):
            raise ValueError(f"expected에 수가 아닌 값: {item!r}")
        out.append(item)
    return out


def flatten_rows(rows: list[dict[str, Any]]) -> list[float]:
    """조회 결과의 모든 행·열을 순서대로 펼친다. Decimal은 int/float로 바꾼다."""
    out: list[float] = []
    for row in rows:
        for value in row.values():
            if value is None:
                raise ValueError("truth_sql 결과에 NULL이 있습니다")
            if isinstance(value, Decimal):
                value = int(value) if value == value.to_integral_value() else float(value)
            if isinstance(value, bool) or not isinstance(value, int | float):
                raise ValueError(f"truth_sql 결과에 수가 아닌 값: {value!r}")
            out.append(value)
    return out


def numbers_match(expected: list[float], actual: list[float], tolerance: float) -> bool:
    if len(expected) != len(actual):
        return False
    for e, a in zip(expected, actual, strict=True):
        if tolerance == 0:
            if e != a:
                return False
        elif abs(a - e) > abs(e) * tolerance:
            return False
    return True


def validate_schema(data: dict[str, Any]) -> list[str]:
    """세트 형식 오류 목록. 비어 있으면 통과."""
    errors: list[str] = []
    if not data.get("version"):
        errors.append("version 없음")
    if not data.get("as_of"):
        errors.append("as_of 없음")
    cases = data["cases"]
    ids = [c.get("id") for c in cases]
    dup = {i for i in ids if ids.count(i) > 1}
    if dup:
        errors.append(f"중복 id: {sorted(dup)}")

    counts: dict[str, int] = {}
    for c in cases:
        cid, ctype = c.get("id"), c.get("type")
        counts[ctype] = counts.get(ctype, 0) + 1
        for key in ("id", "type", "question", "note"):
            if not c.get(key):
                errors.append(f"{cid}: {key} 없음")
        if ctype in TRUTH_TYPES:
            for key in ("truth_sql", "expected", "expected_tools"):
                if key not in c:
                    errors.append(f"{cid}: {key} 없음")
            if "tolerance" not in c:
                errors.append(f"{cid}: tolerance 없음")
            unknown = set(c.get("expected_tools") or []) - KNOWN_TOOLS
            if unknown:
                errors.append(f"{cid}: 알 수 없는 도구 {sorted(unknown)}")
            if ctype == "chain" and len(c.get("expected_tools") or []) < 2:
                errors.append(f"{cid}: chain은 도구 2개 이상")
        elif ctype == "docs":
            if not c.get("expected_sources"):
                errors.append(f"{cid}: expected_sources 없음")
        elif ctype == "refusal":
            if c.get("expect") not in REFUSAL_EXPECTS:
                errors.append(f"{cid}: expect는 {sorted(REFUSAL_EXPECTS)} 중 하나")
        else:
            errors.append(f"{cid}: 알 수 없는 type {ctype!r}")

    if counts != EXPECTED_COUNTS:
        errors.append(f"유형별 개수 {counts} != {EXPECTED_COUNTS}")
    return errors


def check_case(case: dict[str, Any]) -> CaseResult:
    """케이스 하나의 truth_sql을 실행해 expected와 비교한다."""
    cid = case["id"]
    expected = as_number_list(case["expected"])
    try:
        # truth_sql은 저장소에 고정된 상수 SQL이다 (사용자 입력 없음, 바인딩할 값 없음)
        rows = fetch_all(cast(Any, case["truth_sql"]))
        actual = flatten_rows(rows)
    except Exception as exc:  # 한 케이스 실패가 전체 검증을 멈추지 않게
        return CaseResult(cid, False, expected, None, f"{type(exc).__name__}: {exc}")
    ok = numbers_match(expected, actual, float(case.get("tolerance", 0)))
    return CaseResult(cid, ok, expected, actual, "" if ok else "expected와 다름")


def verify(path: Path) -> tuple[list[str], list[CaseResult]]:
    data = load_cases(path)
    schema_errors = validate_schema(data)
    results = [check_case(c) for c in data["cases"] if c.get("type") in TRUTH_TYPES]
    return schema_errors, results


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="평가 세트 truth_sql 검증")
    parser.add_argument("--set", type=Path, default=DEFAULT_SET, help="케이스 YAML 경로")
    args = parser.parse_args(argv)

    schema_errors, results = verify(args.set)
    for err in schema_errors:
        print(f"[형식] {err}")
    for r in results:
        mark = "OK  " if r.ok else "FAIL"
        detail = f" ({r.message})" if r.message else ""
        print(f"{mark} {r.case_id:<10} expected={r.expected} actual={r.actual}{detail}")
    failed = [r for r in results if not r.ok]
    passed = len(results) - len(failed)
    print(f"\n형식 오류 {len(schema_errors)}건, truth 검증 {passed}/{len(results)}")
    return 1 if schema_errors or failed else 0


if __name__ == "__main__":
    sys.exit(main())
