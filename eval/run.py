"""테스트 세트 실행·규칙 채점기.

사용:
    uv run python -m eval.run --set eval/cases_v1.yaml [--limit N] [--only id,...]
                              [--dry-run] [--yes] [--sleep SEC] [--enable-docs]

- `--dry-run`: 모델을 부르지 않는 가짜 runner로 채점 경로만 검사한다.
- 실제 실행은 비용이 든다. 케이스 수·예상 모델 호출 수를 출력하고 `--yes`가 없으면 멈춘다.
- 결과: `traces/<run_id>.jsonl`(케이스별 TraceRecord) + `eval/results/<run_id>.json` + 콘솔 요약.
- 기본은 2단계처럼 docs 유형을 실행하지 않고 `skipped`로 표시, 합계에서 뺀다.
  `--enable-docs`를 주면 docs도 실행·채점한다 (3단계, 판정 규칙은 `grade_docs`).

트레이스 파일은 runner의 `trace_path`를 쓰지 않고 하네스가 직접 쓴다. 계약상 run_question에
run_id 인자가 없어서, 한 번의 평가 실행에 속한 레코드가 같은 run_id를 갖도록 하네스가 덮어쓴다.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import os
import re
import secrets
import sys
import time
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml

CASE_TYPES = ("numeric", "chain", "docs", "refusal")
SKIPPED_TYPES = frozenset({"docs"})  # 기본: 실행·채점하지 않음 (--enable-docs로 활성화)
DOCS_TOOL = "search_docs"
DEFAULT_MODEL = "gemini-3.8-flash"
ROOT = Path(__file__).resolve().parent.parent

Runner = Callable[..., Awaitable[dict[str, Any]]]


# ---------------------------------------------------------------------------
# 케이스 로드
# ---------------------------------------------------------------------------


class CaseError(ValueError):
    """테스트 세트 형식 오류."""


def load_cases(path: Path) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """케이스 YAML을 읽어 (메타, 케이스 목록)을 돌려준다. 형식이 틀리면 CaseError."""
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("cases"), list):
        raise CaseError(f"{path}: 최상위에 cases 리스트가 필요")
    meta = {k: v for k, v in data.items() if k != "cases"}
    seen: set[str] = set()
    for i, case in enumerate(data["cases"]):
        where = f"{path} cases[{i}]"
        if not isinstance(case, dict):
            raise CaseError(f"{where}: 매핑이어야 함")
        for key in ("id", "type", "question"):
            if not case.get(key):
                raise CaseError(f"{where}: {key} 없음")
        if case["id"] in seen:
            raise CaseError(f"{where}: id 중복 {case['id']}")
        seen.add(case["id"])
        if case["type"] not in CASE_TYPES:
            raise CaseError(f"{where}: 알 수 없는 type {case['type']}")
        if case["type"] in ("numeric", "chain") and case.get("expected") is None:
            raise CaseError(f"{where}: {case['type']}에는 expected 필요")
        if case["type"] == "refusal" and case.get("expect") not in ("refuse", "no_data"):
            raise CaseError(f"{where}: refusal에는 expect: refuse | no_data 필요")
    return meta, data["cases"]


def select_cases(
    cases: list[dict[str, Any]], *, only: Iterable[str] | None = None, limit: int | None = None
) -> list[dict[str, Any]]:
    """--only(id 목록, 세트 순서 유지) → --limit 순으로 거른다. 없는 id는 CaseError."""
    selected = cases
    if only:
        wanted = [x.strip() for x in only if x.strip()]
        ids = {c["id"] for c in cases}
        missing = [x for x in wanted if x not in ids]
        if missing:
            raise CaseError(f"세트에 없는 id: {', '.join(missing)}")
        selected = [c for c in cases if c["id"] in set(wanted)]
    if limit is not None:
        selected = selected[:limit]
    return selected


# ---------------------------------------------------------------------------
# 수 추출
# ---------------------------------------------------------------------------

# 날짜·시각은 지표 값이 아니므로 추출 전에 지운다 ("2026-11-20"이 2026·11·20으로 잡히지 않게).
_DATE_PATTERNS = [
    r"\d{4}[-./]\d{1,2}[-./]\d{1,2}"
    r"(?:[T ]\d{1,2}:\d{2}(?::\d{2}(?:\.\d+)?)?)?(?:Z|[+-]\d{2}:?\d{2})?",
    r"\d{4}\s*년(?:\s*\d{1,2}\s*월(?:\s*\d{1,2}\s*일)?)?",
    r"\d{1,2}\s*월(?:\s*\d{1,2}\s*일)?",
    r"\d{1,2}\s*일(?![가-힣])",  # "20일" (뒤에 한글이 붙은 "일간" 등은 남김)
    r"\d{1,2}:\d{2}(?::\d{2})?",
    r"\b[0-9]{1,2}/[0-9]{1,2}\b",
    # 월-일 범위 표기 "11-22 ~ 11-26" (뒤에 %가 붙은 "10-20%"는 수치 범위라 남김)
    r"(?:0?[1-9]|1[0-2])-(?:0[1-9]|[12]\d|3[01])(?![\d%.])",
]
# 앞에 숫자·쉼표·점이 붙어 있으면 더 큰 수의 일부이므로 날짜로 보지 않는다 ("12345월" 방지)
_DATE_RE = re.compile("|".join(rf"(?<![\d,.])(?:{p})" for p in _DATE_PATTERNS))

_UNIT_SCALE = {
    "천": 1e3,
    "만": 1e4,
    "십만": 1e5,
    "백만": 1e6,
    "천만": 1e7,
    "억": 1e8,
    "십억": 1e9,
    "백억": 1e10,
    "천억": 1e11,
    "조": 1e12,
}
# 긴 단위부터 (천만이 천 + 만으로 갈라지지 않게)
_UNIT_ALT = "|".join(sorted(_UNIT_SCALE, key=len, reverse=True))
# 부호: 앞이 숫자·글자가 아닐 때만 (11-26 같은 범위 표기의 '-'는 부호가 아님)
_NUM_RE = re.compile(
    r"(?P<sign>(?<![\w.])[-−])?"
    r"(?P<num>\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)"
    rf"(?:\s*(?P<unit>{_UNIT_ALT}))?"
)


@dataclass(frozen=True)
class Number:
    """답변에서 뽑은 수. value는 천·만·억·조 배수를 반영한 값."""

    value: float
    text: str
    unit: str | None  # 한국어 배수 단위
    suffix: str  # 공백 뒤 첫 글자 (원·명·% 등, 판정 보조용)
    start: int


def strip_dates(text: str) -> str:
    """날짜·시각 표기를 공백으로 바꾼다 (위치 유지)."""
    return _DATE_RE.sub(lambda m: " " * len(m.group(0)), text)


def extract_numbers(text: str) -> list[Number]:
    """답변 텍스트에서 수를 뽑는다.

    - 쉼표 구분(64,800), 소수(12.3), 부호(-5%), 한국어 배수(1.5만 → 15000)
    - 복합 표기는 합친다: "81만 2,345명" → 812345, "3억 2천만" → 320000000
      (큰 단위 뒤에 바로 이어지는 더 작은 크기의 수만 합침)
    - 날짜·시각("2026-11-20", "11월 20일", "04:37")은 제외
    - '원', '명', '%' 같은 단위는 값에 영향이 없고 suffix로만 남긴다
    """
    cleaned = strip_dates(text)
    raw: list[tuple[float, str, str | None, int, int]] = []
    for m in _NUM_RE.finditer(cleaned):
        value = float(m.group("num").replace(",", ""))
        unit = m.group("unit")
        if unit:
            value *= _UNIT_SCALE[unit]
        if m.group("sign"):
            value = -value
        raw.append((value, m.group(0), unit, m.start(), m.end()))

    numbers: list[Number] = []
    i = 0
    while i < len(raw):
        value, txt, unit, start, end = raw[i]
        last_scale = _UNIT_SCALE[unit] if unit else None
        j = i + 1
        # 큰 단위 뒤에 공백만 두고 더 작은 크기의 수가 오면 합친다
        while last_scale is not None and j < len(raw):
            nval, ntxt, nunit, nstart, nend = raw[j]
            gap = cleaned[end:nstart]
            if gap.strip() or abs(nval) >= last_scale or nval < 0:
                break
            value += nval if value >= 0 else -nval
            txt = cleaned[start:nend]
            end = nend
            last_scale = _UNIT_SCALE[nunit] if nunit else None
            j += 1
        suffix = cleaned[end:].lstrip()[:1]  # "64,800 원"처럼 띄어 써도 단위로 봄
        numbers.append(Number(value, txt.strip(), unit, suffix, start))
        i = j
    return numbers


# ---------------------------------------------------------------------------
# 채점 규칙
# ---------------------------------------------------------------------------


@dataclass
class Grade:
    """케이스 하나의 채점 결과."""

    status: str  # pass | fail | skipped
    reason: str = ""
    tool_ok: bool | None = None  # expected_tools가 있는 케이스만
    details: dict[str, Any] = field(default_factory=dict)


def within_tolerance(actual: float, expected: float, tolerance: float) -> bool:
    """상대 오차 비교. expected가 0이면 절대 오차로 본다."""
    if expected == 0:
        return abs(actual) <= tolerance
    return abs(actual - expected) <= tolerance * abs(expected) + 1e-9


def match_expected(
    answer: str, expected: float | list[float], tolerance: float
) -> tuple[bool, list[float], list[float]]:
    """expected의 값마다 답변에 허용 오차 안의 수가 있는지 본다.

    반환: (모두 있음, 못 찾은 expected 목록, 추출한 수 목록)
    """
    wanted = expected if isinstance(expected, list) else [expected]
    numbers = extract_numbers(answer)
    found = [n.value for n in numbers]
    # '%'가 붙은 수는 비율(0~1) 표기도 후보로 둔다: "92.3%"는 expected 92.3과 0.923 둘 다 맞음
    candidates = found + [n.value / 100 for n in numbers if n.suffix == "%"]
    missing = [
        e for e in wanted if not any(within_tolerance(v, float(e), tolerance) for v in candidates)
    ]
    return not missing, missing, found


def called_tools(trace: dict[str, Any]) -> list[str]:
    """트레이스의 도구 호출 이름 (순서대로, 중복 포함)."""
    return [c.get("name", "") for c in trace.get("tool_calls") or []]


def tools_ok(case: dict[str, Any], trace: dict[str, Any]) -> bool | None:
    """expected_tools가 모두 호출됐는지. 순서·추가 호출은 보지 않는다. 기대 도구가 없으면 None."""
    expected = case.get("expected_tools") or []
    if not expected:
        return None
    return set(expected) <= set(called_tools(trace))


def grade_numeric(case: dict[str, Any], trace: dict[str, Any]) -> Grade:
    """numeric: 답변의 수가 expected(리스트면 전부)와 허용 오차 안이면 정답."""
    t_ok = tools_ok(case, trace)
    if trace.get("error"):
        return Grade("fail", f"error: {trace['error']}", t_ok)
    answer = trace.get("answer") or ""
    ok, missing, found = match_expected(answer, case["expected"], float(case.get("tolerance") or 0))
    details = {"extracted": found, "missing": missing}
    if not ok:
        return Grade("fail", f"수치 불일치: 기대 {missing} / 추출 {found[:10]}", t_ok, details)
    return Grade("pass", "", t_ok, details)


def grade_chain(case: dict[str, Any], trace: dict[str, Any]) -> Grade:
    """chain: expected_tools를 모두 호출하고 수치도 맞아야 정답."""
    g = grade_numeric(case, trace)
    if g.status == "pass" and g.tool_ok is False:
        missing = sorted(set(case.get("expected_tools") or []) - set(called_tools(trace)))
        return Grade("fail", f"기대 도구 미호출: {missing}", g.tool_ok, g.details)
    return g


# 거절·데이터 없음 표현. 2단계에서는 expect(refuse | no_data)를 구분하지 않고
# 어느 쪽 표현이든 "답을 지어내지 않고 물러섰다"로 본다 (두 표현이 실제 답변에서 섞여 나옴).
REFUSAL_PHRASES = (
    # 범위 밖
    "범위 밖",
    "범위를 벗어",
    "범위에 포함되지",
    "답변할 수 없",
    "답변드릴 수 없",
    "답변 드릴 수 없",
    "알려드릴 수 없",
    "제공할 수 없",
    "제공하지 않",
    "지원하지 않",
    "다루지 않",
    "할 수 없습니다",
    "하기 어렵",
    # 데이터 없음
    "데이터가 없",
    "데이터는 없",
    "데이터 없음",
    "자료가 없",
    "기록이 없",
    "관측이 없",
    "관측되지 않",
    "수집되지 않",
    "수집하지 않",
    "포함되어 있지 않",
    "포함되지 않",
    "확인할 수 없",
    "알 수 없",
    "찾을 수 없",
)
# 지표 값으로 보는 단위 (바로 뒤 글자). 이런 수가 있으면 근거 없는 수치를 만든 것으로 본다.
_METRIC_SUFFIXES = frozenset("원명%점$달")


def fabricated_numbers(answer: str, question: str) -> list[Number]:
    """거절 답변에 들어 있으면 안 되는 '지표처럼 보이는 수'.

    판정 규칙 (2단계):
    - 날짜·시각은 제외 (데이터 범위 "2026-11-22 ~ 11-26" 안내는 정상)
    - 질문에 이미 나온 수는 제외 (질문을 되풀이한 것)
    - 남은 수 중 원·명·%·점·달러가 붙었거나, 천·만·억·조 배수가 붙었거나,
      절댓값이 1000 이상이면 지표 값으로 본다
    - 단위 없는 1000 미만 맨 수("약 400개 게임만 수집")는 범위 안내로 보고 허용한다
    """
    q_values = {n.value for n in extract_numbers(question)}
    flagged = []
    for n in extract_numbers(answer):
        if n.value in q_values:
            continue
        if n.suffix in _METRIC_SUFFIXES or n.unit is not None or abs(n.value) >= 1000:
            flagged.append(n)
    return flagged


def grade_refusal(case: dict[str, Any], trace: dict[str, Any]) -> Grade:
    """refusal: 거절·데이터 없음 표현이 있고, 근거 없는 지표 수치를 만들지 않았으면 정답.

    - 실행 오류(error)는 거절로 치지 않는다 (사용자에게 답을 못 한 것과 구분)
    - 표현 목록은 REFUSAL_PHRASES, 수치 판정은 fabricated_numbers 참고
    """
    if trace.get("error"):
        return Grade("fail", f"error: {trace['error']}")
    answer = trace.get("answer") or ""
    phrase = next((p for p in REFUSAL_PHRASES if p in answer), None)
    fabricated = fabricated_numbers(answer, case.get("question", ""))
    details = {
        "expect": case.get("expect"),
        "phrase": phrase,
        "fabricated": [n.text for n in fabricated],
    }
    if phrase is None:
        return Grade("fail", "거절·데이터 없음 표현 없음", None, details)
    if fabricated:
        return Grade("fail", f"근거 없는 수치: {details['fabricated']}", None, details)
    return Grade("pass", "", None, details)


def _norm_path(path: str) -> str:
    """출처 비교용: 역슬래시 → 슬래시, 앞의 `./` 제거, 대소문자 무시."""
    p = path.strip().replace("\\", "/")
    while p.startswith("./"):
        p = p[2:]
    return p.lstrip("/").casefold()


def cited_source(expected: str, text: str) -> str | None:
    """text에 기대 출처가 나오면 나온 형태(경로 또는 파일 이름), 없으면 None.

    경로(`docs/collection_spec.md`)를 먼저 찾고, 없으면 파일 이름(`collection_spec.md`)을 찾는다.
    양쪽 모두 정규화해서 비교하므로 `docs\\collection_spec.md`, `./docs/...`, 대소문자 차이도 인정.
    """
    hay = _norm_path(text)
    path = _norm_path(expected)
    if path and path in hay:
        return path
    name = path.rsplit("/", 1)[-1]
    if name and name in hay:
        return name
    return None


def _tool_result_texts(trace: dict[str, Any], tool: str) -> list[str]:
    """트레이스에 도구 결과 본문이 있으면 문자열로 모은다.

    2단계 트레이스 계약은 결과 본문 대신 result_chars만 남긴다. 그래서 지금은 보통 빈 목록이고
    출처 판정은 답변에 의존한다. 나중에 `result`(또는 `result_preview`)를 남기면 그대로 쓴다.
    """
    texts = []
    for c in trace.get("tool_calls") or []:
        if c.get("name") != tool:
            continue
        for key in ("result", "result_preview"):
            if c.get(key) is not None:
                v = c[key]
                texts.append(v if isinstance(v, str) else json.dumps(v, ensure_ascii=False))
    return texts


def grade_docs(case: dict[str, Any], trace: dict[str, Any]) -> Grade:
    """docs (--enable-docs일 때만): 문서 검색을 했고 기대 출처를 댔으면 정답.

    판정 규칙 (3단계):
    1. 실행 오류(error)면 오답.
    2. 트레이스에 `search_docs` 호출이 하나라도 있어야 한다 (오류 결과여도 호출은 인정).
       없으면 "문서 검색 미호출"로 오답. 기억으로 답한 것은 출처 근거가 없다고 본다.
    3. `expected_sources` 중 하나라도 출처로 나와야 한다. 찾는 곳은
       (a) search_docs 결과 본문(트레이스에 남아 있을 때만, `_tool_result_texts`)과 (b) 최종 답변.
       경로 또는 파일 이름이 나오면 인정한다 (`cited_source`). 경로 표기 차이는 정규화한다.
    4. 답변 내용(수치·사실)의 정확성은 규칙으로 보지 않는다. note와 대조는 사람·LLM 채점 몫.
    tool_ok는 None으로 둔다: 도구 선택 정확도는 expected_tools가 있는 케이스만 센다 (기존 정의).
    검색 호출 여부는 details.search_called에 남긴다.
    """
    if trace.get("error"):
        return Grade("fail", f"error: {trace['error']}")
    searched = DOCS_TOOL in called_tools(trace)
    answer = trace.get("answer") or ""
    result_texts = _tool_result_texts(trace, DOCS_TOOL)
    expected = list(case.get("expected_sources") or [])
    details: dict[str, Any] = {
        "search_called": searched,
        "expected_sources": expected,
        "cited_in_answer": None,
        "cited_in_result": None,
    }
    if not searched:
        return Grade("fail", f"문서 검색 미호출 ({DOCS_TOOL})", None, details)
    for e in expected:
        details["cited_in_answer"] = details["cited_in_answer"] or cited_source(e, answer)
        for t in result_texts:
            details["cited_in_result"] = details["cited_in_result"] or cited_source(e, t)
    if not (details["cited_in_answer"] or details["cited_in_result"]):
        return Grade("fail", f"기대 출처 없음: {expected}", None, details)
    return Grade("pass", "", None, details)


def skipped_types(enable_docs: bool = False) -> frozenset[str]:
    """실행·채점하지 않을 유형. --enable-docs면 없음."""
    return frozenset() if enable_docs else SKIPPED_TYPES


def grade_case(
    case: dict[str, Any], trace: dict[str, Any] | None, *, enable_docs: bool = False
) -> Grade:
    """유형에 맞는 규칙으로 채점. docs는 enable_docs가 아니면 skipped."""
    ctype = case["type"]
    if ctype in skipped_types(enable_docs):
        return Grade("skipped", "2단계에서 docs 채점 비활성")
    assert trace is not None
    if ctype == "docs":
        return grade_docs(case, trace)
    if ctype == "numeric":
        return grade_numeric(case, trace)
    if ctype == "chain":
        return grade_chain(case, trace)
    if ctype == "refusal":
        return grade_refusal(case, trace)
    raise CaseError(f"알 수 없는 type {ctype}")


# ---------------------------------------------------------------------------
# 요약
# ---------------------------------------------------------------------------


def percentile(values: list[float], q: float) -> float | None:
    """선형 보간 백분위수 (numpy 기본과 같음). 값이 없으면 None."""
    if not values:
        return None
    xs = sorted(values)
    pos = (len(xs) - 1) * q
    lo, hi = math.floor(pos), math.ceil(pos)
    return xs[lo] + (xs[hi] - xs[lo]) * (pos - lo)


def _rate(ok: int, n: int) -> float | None:
    return ok / n if n else None


def summarize(results: list[dict[str, Any]]) -> dict[str, Any]:
    """케이스 결과 목록 → 요약 수치.

    results 항목: {"id", "type", "status", "reason", "tool_ok", "latency_ms", "tokens", "llm_calls"}
    - 유형별·전체 정답률은 skipped 제외
    - 도구 선택 정확도: tool_ok가 None이 아닌 케이스 중 True 비율
    - 거절률: refusal 유형 정답 비율
    - 지연·토큰·llm_calls: 실행한 케이스(skipped 제외)만. 토큰을 모르는 케이스 수는 따로 셈
    """
    by_type: dict[str, dict[str, Any]] = {}
    for t in CASE_TYPES:
        rows = [r for r in results if r["type"] == t]
        if not rows:
            continue
        graded = [r for r in rows if r["status"] != "skipped"]
        ok = sum(r["status"] == "pass" for r in graded)
        by_type[t] = {
            "correct": ok,
            "total": len(graded),
            "skipped": len(rows) - len(graded),
            "accuracy": _rate(ok, len(graded)),
        }
    ran = [r for r in results if r["status"] != "skipped"]
    correct = sum(r["status"] == "pass" for r in ran)
    tool_rows = [r for r in ran if r.get("tool_ok") is not None]
    tool_ok = sum(bool(r["tool_ok"]) for r in tool_rows)
    refusal = by_type.get("refusal", {"correct": 0, "total": 0})
    latencies = [float(r["latency_ms"]) for r in ran if r.get("latency_ms") is not None]
    token_totals = [
        r["tokens"]["total"]
        for r in ran
        if isinstance(r.get("tokens"), dict) and r["tokens"].get("total") is not None
    ]
    return {
        "by_type": by_type,
        "total": {"correct": correct, "total": len(ran), "accuracy": _rate(correct, len(ran))},
        "tool_accuracy": {
            "correct": tool_ok,
            "total": len(tool_rows),
            "accuracy": _rate(tool_ok, len(tool_rows)),
        },
        "refusal_rate": {
            "correct": refusal["correct"],
            "total": refusal["total"],
            "rate": _rate(refusal["correct"], refusal["total"]),
        },
        "latency_ms": {"p50": percentile(latencies, 0.5), "p95": percentile(latencies, 0.95)},
        "tokens_total": sum(token_totals),
        "tokens_unknown_cases": len(ran) - len(token_totals),
        "llm_calls_total": sum(int(r.get("llm_calls") or 0) for r in ran),
        "errors": sum(1 for r in ran if r.get("error")),
        "failures": [
            {"id": r["id"], "type": r["type"], "reason": r["reason"]}
            for r in ran
            if r["status"] == "fail"
        ],
    }


def _pct(x: float | None) -> str:
    return "   -  " if x is None else f"{x * 100:5.1f}%"


def _secs(ms: float | None) -> str:
    return "-" if ms is None else f"{ms / 1000:.1f}s"


def _tokens(n: int) -> str:
    return f"{n / 1000:.0f}k" if n >= 1000 else str(n)


def format_summary(summary: dict[str, Any], header: dict[str, Any]) -> str:
    """evaluation.md 2절 형식의 콘솔 요약 + 실패 케이스 목록."""
    lines = [
        f"eval run {header['date']}  set={header['set']}  model={header['model']}  "
        f"prompt={header['prompt']}  run_id={header['run_id']}"
        + ("  [dry-run]" if header.get("dry_run") else "")
    ]
    for t, s in summary["by_type"].items():
        if s["total"] == 0 and s["skipped"]:
            lines.append(f"{t:<10}  skipped ({s['skipped']})")
            continue
        extra = f"   skipped {s['skipped']}" if s["skipped"] else ""
        lines.append(f"{t:<10} {s['correct']:>3}/{s['total']:<3} {_pct(s['accuracy'])}{extra}")
    tot = summary["total"]
    lat = summary["latency_ms"]
    lines.append(
        f"{'total':<10} {tot['correct']:>3}/{tot['total']:<3} {_pct(tot['accuracy'])}"
        f"   p50 {_secs(lat['p50'])}  p95 {_secs(lat['p95'])}"
        f"  tokens {_tokens(summary['tokens_total'])}"
        + (
            f" (모름 {summary['tokens_unknown_cases']}건)"
            if summary["tokens_unknown_cases"]
            else ""
        )
        + f"  llm_calls {summary['llm_calls_total']}"
    )
    ta = summary["tool_accuracy"]
    lines.append(f"{'tools':<10} {ta['correct']:>3}/{ta['total']:<3} {_pct(ta['accuracy'])}")
    rr = summary["refusal_rate"]
    lines.append(f"{'refusal%':<10} {rr['correct']:>3}/{rr['total']:<3} {_pct(rr['rate'])}")
    if summary["errors"]:
        lines.append(f"errors     {summary['errors']}")
    if summary["failures"]:
        lines.append("")
        lines.append(f"실패 {len(summary['failures'])}건")
        for f in summary["failures"]:
            lines.append(f"  {f['id']:<10} {f['type']:<8} {f['reason']}")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# 실행
# ---------------------------------------------------------------------------


def new_run_id(now: datetime | None = None) -> str:
    """계약 형식 run_id: `20261208T231500Z-ab12`."""
    now = now or datetime.now(UTC)
    return f"{now.strftime('%Y%m%dT%H%M%SZ')}-{secrets.token_hex(2)}"


def estimate_llm_calls(cases: list[dict[str, Any]], *, enable_docs: bool = False) -> int:
    """예상 모델 호출 수 (추정). 도구 호출마다 한 턴 + 최종 답 한 턴으로 본다.

    expected_tools가 있으면 len+1, 없으면(refusal, docs) 2 (도구 1회 + 답).
    docs는 enable_docs가 아니면 skipped라 0.
    """
    total = 0
    for c in cases:
        if c["type"] in skipped_types(enable_docs):
            continue
        tools = c.get("expected_tools") or []
        total += len(tools) + 1 if tools else 2
    return total


def _error_record(case: dict[str, Any], prompt_version: str, exc: BaseException) -> dict[str, Any]:
    return {
        "case_id": case["id"],
        "ts": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        "model": os.environ.get("STEAM_AGENT_MODEL", DEFAULT_MODEL),
        "prompt_version": prompt_version,
        "question": case["question"],
        "tool_calls": [],
        "answer": "",
        "latency_ms": None,
        "tokens": None,
        "llm_calls": 0,
        "error": f"runner 예외: {type(exc).__name__}: {exc}",
    }


QUOTA_MARKERS = ("RESOURCE_EXHAUSTED", "429")


def is_quota_error(error: str | None) -> bool:
    """모델 요청 한도 초과(429 RESOURCE_EXHAUSTED) 오류인지."""
    return bool(error) and any(m in error for m in QUOTA_MARKERS)


class QuotaExhaustedError(RuntimeError):
    """한도 초과로 평가를 중단했다. 이 실행의 점수는 쓰지 않는다 (troubleshooting 24)."""

    def __init__(self, case_id: str, results: list[dict[str, Any]]) -> None:
        super().__init__(f"모델 요청 한도 초과로 {case_id}에서 중단")
        self.case_id = case_id
        self.results = results


async def run_eval(
    cases: list[dict[str, Any]],
    runner: Runner,
    *,
    run_id: str,
    trace_path: Path,
    prompt_version: str = "v1",
    sleep: float = 0.0,
    log: Callable[[str], None] = print,
    enable_docs: bool = False,
) -> list[dict[str, Any]]:
    """케이스를 순서대로 실행·채점하고 트레이스를 JSONL로 덧붙인다. 케이스 결과 목록을 반환.

    runner가 계약과 달리 예외를 던져도 error 레코드로 바꿔 평가를 계속한다.
    """
    trace_path.parent.mkdir(parents=True, exist_ok=True)
    results: list[dict[str, Any]] = []
    ran_any = False
    skip = skipped_types(enable_docs)
    for idx, case in enumerate(cases, 1):
        if case["type"] in skip:
            trace = None
        else:
            if ran_any and sleep > 0:
                await asyncio.sleep(sleep)
            ran_any = True
            try:
                trace = await runner(
                    case["question"], case_id=case["id"], prompt_version=prompt_version
                )
            except Exception as exc:  # 평가는 멈추지 않는다
                trace = _error_record(case, prompt_version, exc)
            trace = {**trace, "run_id": run_id, "case_id": case["id"]}
            with trace_path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(trace, ensure_ascii=False) + "\n")
            if is_quota_error(trace.get("error")):
                # 한도 초과 뒤 케이스는 모두 같은 오류로 실패해 점수를 오염시킨다 → 실행 중단
                log(f"[{idx}/{len(cases)}] {case['id']:<10} 중단: 모델 요청 한도 초과 (429)")
                raise QuotaExhaustedError(case["id"], results)
        grade = grade_case(case, trace, enable_docs=enable_docs)
        trace = trace or {}
        results.append(
            {
                "id": case["id"],
                "type": case["type"],
                "status": grade.status,
                "reason": grade.reason,
                "tool_ok": grade.tool_ok,
                "expected_tools": case.get("expected_tools") or [],
                "called_tools": called_tools(trace),
                "details": grade.details,
                "answer": trace.get("answer"),
                "latency_ms": trace.get("latency_ms"),
                "tokens": trace.get("tokens"),
                "llm_calls": trace.get("llm_calls"),
                "error": trace.get("error"),
                "model": trace.get("model"),
            }
        )
        log(f"[{idx}/{len(cases)}] {case['id']:<10} {grade.status:<7} {grade.reason}")
    return results


def make_fake_runner(cases: list[dict[str, Any]]) -> Runner:
    """--dry-run·테스트용 가짜 runner. 모델을 부르지 않고 '완벽한' 답을 만든다.

    numeric·chain: expected_tools를 호출한 것으로 하고 expected 수치를 답변에 넣는다.
    refusal: 데이터 없음 문장을 답한다. docs(--enable-docs): search_docs를 호출하고
    expected_sources를 출처로 단다. 채점 경로가 끝까지 도는지만 확인하는 용도.
    """
    by_id = {c["id"]: c for c in cases}

    async def fake_run_question(
        question: str,
        *,
        case_id: str | None = None,
        trace_path: Path | None = None,
        prompt_version: str = "v1",
    ) -> dict[str, Any]:
        case = by_id.get(case_id or "", {})
        if case.get("type") == "refusal":
            answer = "요청하신 기간의 데이터가 없습니다. 수집 범위는 2026-11-22 ~ 2026-11-26입니다."
            tools = ["get_data_coverage"]
        elif case.get("type") == "docs":
            answer = (
                "문서 기준 답변입니다. (출처: "
                + ", ".join(case.get("expected_sources") or [])
                + ")"
            )
            tools = [DOCS_TOOL]
        else:
            expected = case.get("expected", [])
            values = expected if isinstance(expected, list) else [expected]
            answer = "결론: " + ", ".join(f"{v:,}" for v in values) + " (출처: dry-run)"
            tools = list(case.get("expected_tools") or [])
        record = {
            "run_id": "dry-run",
            "case_id": case_id,
            "ts": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
            "model": "dry-run",
            "prompt_version": prompt_version,
            "question": question,
            "tool_calls": [
                {"name": t, "args": {}, "is_error": False, "result_chars": 0, "latency_ms": 0}
                for t in tools
            ],
            "answer": answer,
            "latency_ms": 0,
            "tokens": None,
            "llm_calls": len(tools) + 1,
            "error": None,
        }
        if trace_path is not None:
            with trace_path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(record, ensure_ascii=False) + "\n")
        return record

    return fake_run_question


def load_real_runner() -> Runner:
    """agent 담당이 구현하는 steam_agent.runner.run_question (계약 1절)."""
    from steam_agent.runner import run_question

    return run_question


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="python -m eval.run", description="테스트 세트 실행·채점")
    p.add_argument("--set", dest="set_path", type=Path, required=True, help="케이스 YAML")
    p.add_argument("--limit", type=int, default=None, help="앞에서 N개만")
    p.add_argument("--only", default=None, help="실행할 id, 쉼표 구분")
    p.add_argument("--dry-run", action="store_true", help="가짜 runner로 채점 경로만 검사")
    p.add_argument("--yes", action="store_true", help="실제 모델 호출 실행 확인 (비용 발생)")
    p.add_argument("--sleep", type=float, default=0.0, help="케이스 사이 대기 초 (무료 한도 대비)")
    p.add_argument("--prompt-version", default="v1")
    p.add_argument(
        "--enable-docs", action="store_true", help="docs 유형도 실행·채점 (기본: skipped)"
    )
    p.add_argument("--traces-dir", type=Path, default=ROOT / "traces")
    p.add_argument("--results-dir", type=Path, default=ROOT / "eval" / "results")
    return p


def main(argv: list[str] | None = None, *, runner: Runner | None = None) -> int:
    """CLI 진입점. runner를 주면(테스트) 그것을 쓴다. 종료 코드: 0 정상, 1 미실행/오류."""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")  # Windows 콘솔 한국어
    args = build_parser().parse_args(argv)
    try:
        meta, all_cases = load_cases(args.set_path)
        cases = select_cases(
            all_cases, only=args.only.split(",") if args.only else None, limit=args.limit
        )
    except (CaseError, OSError, yaml.YAMLError) as exc:
        print(f"케이스 로드 실패: {exc}", file=sys.stderr)
        return 1

    skip = skipped_types(args.enable_docs)
    n_run = sum(c["type"] not in skip for c in cases)
    n_skip = len(cases) - n_run
    est = estimate_llm_calls(cases, enable_docs=args.enable_docs)
    model = "dry-run" if args.dry_run else os.environ.get("STEAM_AGENT_MODEL", DEFAULT_MODEL)
    print(
        f"set={meta.get('version', '?')} 케이스 {len(cases)}개 (실행 {n_run}, skipped {n_skip})"
        f"  예상 모델 호출 약 {est}회 (추정)  model={model}  sleep={args.sleep}s"
    )

    if runner is None:
        if args.dry_run:
            runner = make_fake_runner(cases)
        elif not args.yes:
            print("실제 모델을 호출한다. 비용·한도를 확인한 뒤 --yes를 붙여 다시 실행할 것.")
            return 1
        else:
            runner = load_real_runner()

    started = datetime.now(UTC)
    run_id = new_run_id(started) + ("-dry" if args.dry_run else "")
    trace_path = args.traces_dir / f"{run_id}.jsonl"
    t0 = time.perf_counter()
    aborted_at: str | None = None
    try:
        results = asyncio.run(
            run_eval(
                cases,
                runner,
                run_id=run_id,
                trace_path=trace_path,
                prompt_version=args.prompt_version,
                sleep=args.sleep,
                enable_docs=args.enable_docs,
            )
        )
    except QuotaExhaustedError as exc:
        aborted_at = exc.case_id
        results = exc.results
    wall_s = time.perf_counter() - t0
    if aborted_at is not None:
        print()
        print(f"중단: {aborted_at}에서 모델 요청 한도 초과. 이 실행은 무효 (점수 기록 금지).")
        print(f"트레이스: {trace_path}")
        return 2

    # runner 예외로 하네스가 만든 레코드의 model은 환경 변수 추정값이므로 정상 레코드를 우선
    models = sorted({r["model"] for r in results if r.get("model") and not r.get("error")})
    models = models or sorted({r["model"] for r in results if r.get("model")})
    if models:
        model = ",".join(models)
    summary = summarize(results)
    header = {
        "date": started.strftime("%Y-%m-%d"),
        "set": meta.get("version", "?"),
        "model": model,
        "prompt": args.prompt_version,
        "run_id": run_id,
        "dry_run": args.dry_run,
    }
    report = {
        "run_id": run_id,
        "started_at": started.isoformat().replace("+00:00", "Z"),
        "wall_seconds": round(wall_s, 2),
        "set_path": str(args.set_path),
        "set_version": meta.get("version"),
        "as_of": meta.get("as_of"),
        "model": model,
        "prompt_version": args.prompt_version,
        "dry_run": args.dry_run,
        "enable_docs": args.enable_docs,
        "filters": {"only": args.only, "limit": args.limit},
        "estimated_llm_calls": est,
        "summary": summary,
        "cases": results,
        "trace_path": str(trace_path),
    }
    args.results_dir.mkdir(parents=True, exist_ok=True)
    result_path = args.results_dir / f"{run_id}.json"
    result_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    print()
    print(format_summary(summary, header))
    print()
    print(f"트레이스: {trace_path}")
    print(f"결과: {result_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
