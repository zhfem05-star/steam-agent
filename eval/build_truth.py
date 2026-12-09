"""평가 세트의 truth_sql을 agent_ro로 실행해 expected와 비교한다.

사용법::

    uv run python -m eval.build_truth                      # eval/cases_v1.yaml 검증
    uv run python -m eval.build_truth --set eval/cases_v1.yaml
    uv run python -m eval.build_truth --set eval/cases_v2.yaml

- truth_sql 결과의 모든 행·열을 순서대로 펼친 수 리스트가 expected(수 하나면 [수])와 같아야 한다.
- 허용 오차는 케이스의 tolerance(상대 오차). 0이면 정확히 같아야 한다.
- v2: 결과의 시각(timestamptz) 값은 따로 모아 expected_datetime과 비교한다
  (UTC 분 단위 "YYYY-MM-DDTHH:MMZ").
  expected가 없고 expected_datetime만 있는 케이스도 있다 (docs/notes/stage4-contracts.md 2·3절).
- 세트 형식(개수·필드)도 함께 검사한다. v1은 stage2-contracts 3절의 고정 개수,
  v2는 stage4-contracts 3절(합계 30~40, 네 유형 모두, as_of 고정,
  expected_sources·expected_datetime 형식).
- expected를 자동으로 고쳐 쓰지 않는다. 세트는 고정이고, 다르면 실패로 보고만 한다.
"""

from __future__ import annotations

import argparse
import re
import sys
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, cast

import yaml

from steam_mcp.db import fetch_all

EVAL_DIR = Path(__file__).resolve().parent
DEFAULT_SET = EVAL_DIR / "cases_v1.yaml"
V1_SET = EVAL_DIR / "cases_v1.yaml"

# 계약 3절의 유형별 개수 (v1)
EXPECTED_COUNTS = {"numeric": 15, "chain": 5, "docs": 10, "refusal": 5}
# v2 (stage4-contracts 3절): 합계 범위, 모든 유형 포함, 기준 시각 고정
V2_TOTAL_RANGE = (30, 40)
V2_AS_OF = "2026-11-26T12:00:00Z"
CASE_TYPES = {"numeric", "chain", "docs", "refusal"}
TRUTH_TYPES = {"numeric", "chain"}
REFUSAL_EXPECTS = {"refuse", "no_data"}
DOCS_TOOL = "search_docs"
KNOWN_TOOLS = {
    "get_data_coverage",
    "search_games",
    "get_price_history",
    "get_review_summary",
    "get_player_counts",
    DOCS_TOOL,
}
# expected_datetime 형식: UTC, 분 단위
DATETIME_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}Z$")


@dataclass(frozen=True)
class CaseResult:
    case_id: str
    ok: bool
    expected: list[float]
    actual: list[float] | None
    message: str = ""
    expected_datetime: list[str] = field(default_factory=list)
    actual_datetime: list[str] | None = None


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


def as_datetime_list(value: Any) -> list[str]:
    """expected_datetime(문자열 하나 또는 리스트)을 문자열 리스트로. 없으면 빈 리스트."""
    if value is None:
        return []
    items = value if isinstance(value, list) else [value]
    for item in items:
        if not isinstance(item, str) or not DATETIME_RE.match(item):
            raise ValueError(f"expected_datetime 형식 오류(YYYY-MM-DDTHH:MMZ): {item!r}")
    return list(items)


def format_datetime(value: datetime) -> str:
    """시각을 UTC 분 단위 문자열로 (초 이하는 버림). 시간대 없는 값은 거부한다."""
    if value.tzinfo is None:
        raise ValueError(f"truth_sql 결과에 시간대 없는 시각: {value!r}")
    return value.astimezone(UTC).strftime("%Y-%m-%dT%H:%MZ")


def split_rows(rows: list[dict[str, Any]]) -> tuple[list[float], list[str]]:
    """조회 결과의 모든 행·열을 순서대로 펼쳐 (수 리스트, 시각 리스트)로 나눈다.

    Decimal은 int/float로, timestamptz는 UTC 분 단위 문자열로 바꾼다. NULL·그 밖의 값은 오류.
    """
    numbers: list[float] = []
    datetimes: list[str] = []
    for row in rows:
        for value in row.values():
            if value is None:
                raise ValueError("truth_sql 결과에 NULL이 있습니다")
            if isinstance(value, datetime):
                datetimes.append(format_datetime(value))
                continue
            if isinstance(value, Decimal):
                value = int(value) if value == value.to_integral_value() else float(value)
            if isinstance(value, bool) or not isinstance(value, int | float):
                raise ValueError(f"truth_sql 결과에 수가 아닌 값: {value!r}")
            numbers.append(value)
    return numbers, datetimes


def flatten_rows(rows: list[dict[str, Any]]) -> list[float]:
    """조회 결과의 모든 행·열을 순서대로 펼친다 (수만 허용, v1). Decimal은 int/float로 바꾼다."""
    numbers, datetimes = split_rows(rows)
    if datetimes:
        raise ValueError(f"truth_sql 결과에 수가 아닌 값: {datetimes[0]!r}")
    return numbers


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


def _check_sources(cid: Any, sources: Any) -> list[str]:
    """expected_sources 형식: 비어 있지 않은 문자열 리스트, steam_analysis 기준 .md 경로."""
    if not isinstance(sources, list) or not sources:
        return [f"{cid}: expected_sources는 비어 있지 않은 리스트"]
    errors = []
    for s in sources:
        if not isinstance(s, str) or not s.endswith(".md") or s.startswith(("/", "./")):
            errors.append(f"{cid}: expected_sources 경로 형식 오류 {s!r}")
    if len(set(sources)) != len(sources):
        errors.append(f"{cid}: expected_sources 중복")
    return errors


def _check_truth_case(c: dict[str, Any], version: str) -> list[str]:
    """numeric·chain 케이스의 필드 검사."""
    cid, ctype = c.get("id"), c.get("type")
    errors: list[str] = []
    required = ["truth_sql", "expected_tools", "tolerance"]
    if version == "v1" or "expected_datetime" not in c:
        required.append("expected")
    for key in required:
        if key not in c:
            errors.append(f"{cid}: {key} 없음")
    if "expected_datetime" in c:
        if version == "v1":
            errors.append(f"{cid}: expected_datetime은 v2부터")
        try:
            as_datetime_list(c["expected_datetime"])
        except ValueError as exc:
            errors.append(f"{cid}: {exc}")
    if "expected" in c:
        try:
            as_number_list(c["expected"])
        except ValueError as exc:
            errors.append(f"{cid}: {exc}")
    tools = c.get("expected_tools") or []
    unknown = set(tools) - KNOWN_TOOLS
    if unknown:
        errors.append(f"{cid}: 알 수 없는 도구 {sorted(unknown)}")
    if ctype == "chain" and len(tools) < 2:
        errors.append(f"{cid}: chain은 도구 2개 이상")
    if DOCS_TOOL in tools:
        if ctype != "chain":
            errors.append(f"{cid}: {DOCS_TOOL}은 chain에만 (문서+데이터 혼합)")
        errors.extend(_check_sources(cid, c.get("expected_sources")))
    elif "expected_sources" in c:
        errors.append(f"{cid}: expected_sources는 docs 또는 {DOCS_TOOL}을 쓰는 chain에만")
    return errors


def validate_schema(data: dict[str, Any]) -> list[str]:
    """세트 형식 오류 목록. 비어 있으면 통과. version(v1·v2)에 따라 규칙이 다르다."""
    errors: list[str] = []
    version = data.get("version")
    if not version:
        errors.append("version 없음")
    elif version not in ("v1", "v2"):
        errors.append(f"알 수 없는 version {version!r}")
    if not data.get("as_of"):
        errors.append("as_of 없음")
    elif version == "v2" and data["as_of"] != V2_AS_OF:
        errors.append(f"v2 as_of는 {V2_AS_OF}")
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
            errors.extend(_check_truth_case(c, str(version)))
        elif ctype == "docs":
            if not c.get("expected_sources"):
                errors.append(f"{cid}: expected_sources 없음")
            elif version == "v2":
                errors.extend(_check_sources(cid, c["expected_sources"]))
        elif ctype == "refusal":
            if c.get("expect") not in REFUSAL_EXPECTS:
                errors.append(f"{cid}: expect는 {sorted(REFUSAL_EXPECTS)} 중 하나")
        else:
            errors.append(f"{cid}: 알 수 없는 type {ctype!r}")

    if version == "v2":
        lo, hi = V2_TOTAL_RANGE
        if not lo <= len(cases) <= hi:
            errors.append(f"v2 합계 {len(cases)}개, {lo}~{hi}개여야 함")
        missing = CASE_TYPES - set(counts)
        if missing:
            errors.append(f"v2 유형 누락 {sorted(missing)}")
    elif counts != EXPECTED_COUNTS:
        errors.append(f"유형별 개수 {counts} != {EXPECTED_COUNTS}")
    return errors


def reused_questions(data: dict[str, Any], reference: dict[str, Any]) -> list[str]:
    """reference 세트와 같은 질문(공백 정규화)을 쓴 케이스 id 목록 (v2는 v1 질문 재사용 금지)."""

    def norm(q: str) -> str:
        return " ".join(q.split())

    ref = {norm(c.get("question") or "") for c in reference["cases"]}
    return [c["id"] for c in data["cases"] if norm(c.get("question") or "") in ref]


def check_case(case: dict[str, Any]) -> CaseResult:
    """케이스 하나의 truth_sql을 실행해 expected와 비교한다."""
    cid = case["id"]
    expected = as_number_list(case["expected"]) if "expected" in case else []
    expected_dt = as_datetime_list(case.get("expected_datetime"))
    try:
        # truth_sql은 저장소에 고정된 상수 SQL이다 (사용자 입력 없음, 바인딩할 값 없음)
        rows = fetch_all(cast(Any, case["truth_sql"]))
        actual, actual_dt = split_rows(rows)
    except Exception as exc:  # 한 케이스 실패가 전체 검증을 멈추지 않게
        return CaseResult(
            cid, False, expected, None, f"{type(exc).__name__}: {exc}", expected_dt, None
        )
    ok_num = numbers_match(expected, actual, float(case.get("tolerance", 0)))
    ok_dt = expected_dt == actual_dt
    problems = [m for m, bad in (("expected와 다름", not ok_num), ("시각 다름", not ok_dt)) if bad]
    ok = ok_num and ok_dt
    return CaseResult(cid, ok, expected, actual, ", ".join(problems), expected_dt, actual_dt)


def verify(path: Path) -> tuple[list[str], list[CaseResult]]:
    data = load_cases(path)
    schema_errors = validate_schema(data)
    if data.get("version") != "v1" and V1_SET.exists():
        reused = reused_questions(data, load_cases(V1_SET))
        if reused:
            schema_errors.append(f"v1 질문 재사용: {reused}")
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
        dt = (
            f" datetime={r.expected_datetime} actual={r.actual_datetime}"
            if r.expected_datetime
            else ""
        )
        print(f"{mark} {r.case_id:<10} expected={r.expected} actual={r.actual}{dt}{detail}")
    failed = [r for r in results if not r.ok]
    passed = len(results) - len(failed)
    print(f"\n형식 오류 {len(schema_errors)}건, truth 검증 {passed}/{len(results)}")
    return 1 if schema_errors or failed else 0


if __name__ == "__main__":
    sys.exit(main())
