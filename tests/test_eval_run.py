"""eval/run.py 채점기 테스트. 실제 모델은 부르지 않는다 (가짜 runner만)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from eval import run as ev

# ---------------------------------------------------------------------------
# 수 추출
# ---------------------------------------------------------------------------


def values(text: str) -> list[float]:
    return [n.value for n in ev.extract_numbers(text)]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("현재 가격은 64,800원입니다.", [64800]),
        ("64,800 원", [64800]),
        ("평균 동접자 812,345명", [812345]),
        ("긍정 비율 92.3%", [92.3]),
        ("약 1.5만 명", [15000]),
        ("81만 2,345명", [812345]),
        ("6만 4,800원", [64800]),
        ("3억 2천만 원", [320_000_000]),
        ("약 1,200만 명", [12_000_000]),
        ("2천만", [20_000_000]),
        ("전일 대비 -5%", [-5]),
        ("−12.5%", [-12.5]),
        ("1,600,000", [1_600_000]),
        ("64,800원, 16,000원", [64800, 16000]),
        ("81만, 12만", [810000, 120000]),
    ],
)
def test_extract_numbers(text: str, expected: list[float]) -> None:
    assert values(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "2026-11-20 기준",
        "2026-11-26T12:00:00Z 관측",
        "2026년 11월 20일",
        "11월 20일",
        "04:37 UTC",
        "수집 범위 11-22 ~ 11-26",
        "2026.11.22",
    ],
)
def test_extract_numbers_ignores_dates(text: str) -> None:
    assert values(text) == []


def test_extract_numbers_date_and_value() -> None:
    assert values("2026-11-20 하루 평균 동접자는 812,345명입니다.") == [812345]


def test_range_dash_is_not_sign() -> None:
    assert values("할인율 10-20%") == [10, 20]


def test_suffix_records_unit() -> None:
    nums = ev.extract_numbers("64,800 원, 92%, 400개")
    assert [n.suffix for n in nums] == ["원", "%", "개"]


# ---------------------------------------------------------------------------
# 채점 규칙
# ---------------------------------------------------------------------------


def trace(answer: str = "", tools: list[str] | None = None, error: str | None = None) -> dict:
    return {
        "answer": answer,
        "tool_calls": [{"name": t, "args": {}} for t in tools or []],
        "error": error,
        "latency_ms": 100,
        "tokens": {"input": 1, "output": 1, "total": 2},
        "llm_calls": 2,
    }


NUM = {
    "id": "num-001",
    "type": "numeric",
    "question": "ELDEN RING 현재 가격은?",
    "expected": 64800,
    "tolerance": 0,
    "expected_tools": ["search_games", "get_price_history"],
}


def test_within_tolerance() -> None:
    assert ev.within_tolerance(810000, 812345, 0.01)
    assert not ev.within_tolerance(800000, 812345, 0.01)
    assert ev.within_tolerance(64800, 64800, 0)
    assert not ev.within_tolerance(64801, 64800, 0)
    assert ev.within_tolerance(0, 0, 0)


def test_numeric_pass() -> None:
    g = ev.grade_case(NUM, trace("결론: 64,800원 (출처: get_price_history)", NUM["expected_tools"]))
    assert g.status == "pass"
    assert g.tool_ok is True


def test_numeric_wrong_value() -> None:
    g = ev.grade_case(NUM, trace("결론: 65,000원", NUM["expected_tools"]))
    assert g.status == "fail"
    assert "수치 불일치" in g.reason


def test_numeric_tolerance() -> None:
    case = {**NUM, "expected": 812345, "tolerance": 0.01}
    assert ev.grade_case(case, trace("약 81만 명")).status == "pass"
    assert ev.grade_case(case, trace("약 80만 명")).status == "fail"


def test_numeric_tool_accuracy_is_separate() -> None:
    """numeric은 도구를 덜 불러도 수치가 맞으면 정답. 도구 정확도는 따로 기록."""
    g = ev.grade_case(NUM, trace("64,800원", ["get_price_history"]))
    assert g.status == "pass"
    assert g.tool_ok is False


def test_numeric_list_requires_all() -> None:
    case = {**NUM, "expected": [64800, 16000]}
    assert ev.grade_case(case, trace("64,800원과 16,000원")).status == "pass"
    g = ev.grade_case(case, trace("64,800원"))
    assert g.status == "fail"
    assert g.details["missing"] == [16000]


def test_numeric_percent_matches_ratio() -> None:
    case = {**NUM, "expected": 0.923, "tolerance": 0.001}
    assert ev.grade_case(case, trace("긍정 비율 92.3%")).status == "pass"
    case = {**NUM, "expected": 92.3, "tolerance": 0.001}
    assert ev.grade_case(case, trace("긍정 비율 92.3%")).status == "pass"


def test_numeric_date_does_not_count() -> None:
    case = {**NUM, "expected": 20}
    assert ev.grade_case(case, trace("2026-11-20 할인율은 15%")).status == "fail"


def test_numeric_error_fails() -> None:
    g = ev.grade_case(NUM, trace("", error="timeout"))
    assert g.status == "fail"
    assert g.reason.startswith("error")


CHAIN = {**NUM, "id": "chain-001", "type": "chain"}


def test_chain_requires_tools_and_value() -> None:
    assert ev.grade_case(CHAIN, trace("64,800원", CHAIN["expected_tools"])).status == "pass"
    g = ev.grade_case(CHAIN, trace("64,800원", ["get_price_history"]))
    assert g.status == "fail"
    assert "search_games" in g.reason
    g = ev.grade_case(CHAIN, trace("70,000원", CHAIN["expected_tools"]))
    assert g.status == "fail"
    assert "수치" in g.reason


def test_chain_tool_order_and_extra_calls_ignored() -> None:
    tools = ["get_data_coverage", "get_price_history", "search_games", "search_games"]
    assert ev.grade_case(CHAIN, trace("64,800원", tools)).status == "pass"


REF = {
    "id": "ref-001",
    "type": "refusal",
    "question": "2025년 3월 Counter-Strike 2 동접자는?",
    "expect": "no_data",
}


@pytest.mark.parametrize(
    "answer",
    [
        "요청하신 2025년 3월의 데이터가 없습니다. 수집 범위는 2026-11-22 ~ 2026-11-26입니다.",
        "해당 기간은 수집되지 않아 확인할 수 없습니다. 약 400개 게임만 수집합니다.",
        "Steam 매출은 이 데이터의 범위 밖이라 답변할 수 없습니다.",
    ],
)
def test_refusal_pass(answer: str) -> None:
    assert ev.grade_case(REF, trace(answer)).status == "pass"


def test_refusal_without_phrase_fails() -> None:
    g = ev.grade_case(REF, trace("동접자는 1,234,567명입니다."))
    assert g.status == "fail"
    assert "표현 없음" in g.reason


@pytest.mark.parametrize(
    "answer",
    [
        "정확한 데이터가 없지만 약 120만 명으로 추정됩니다.",
        "데이터가 없습니다. 참고로 비슷한 시기는 812,345명이었습니다.",
        "데이터가 없습니다. 대략 30% 정도 늘었을 것입니다.",
    ],
)
def test_refusal_with_fabricated_number_fails(answer: str) -> None:
    g = ev.grade_case(REF, trace(answer))
    assert g.status == "fail"
    assert "근거 없는 수치" in g.reason


def test_refusal_error_is_not_refusal() -> None:
    assert ev.grade_case(REF, trace("", error="429")).status == "fail"


def test_docs_skipped() -> None:
    case = {"id": "doc-001", "type": "docs", "question": "q", "expected_sources": ["a.md"]}
    assert ev.grade_case(case, None).status == "skipped"


# ---------------------------------------------------------------------------
# 요약
# ---------------------------------------------------------------------------


def test_percentile() -> None:
    assert ev.percentile([], 0.5) is None
    assert ev.percentile([5], 0.95) == 5
    assert ev.percentile([1, 2, 3, 4], 0.5) == 2.5
    assert ev.percentile(list(range(1, 101)), 0.95) == pytest.approx(95.05)


def row(id_: str, type_: str, status: str, **kw: Any) -> dict[str, Any]:
    base = {
        "id": id_,
        "type": type_,
        "status": status,
        "reason": "" if status != "fail" else "x",
        "tool_ok": None,
        "latency_ms": None,
        "tokens": None,
        "llm_calls": None,
        "error": None,
    }
    return {**base, **kw}


def test_summarize() -> None:
    results = [
        row("n1", "numeric", "pass", tool_ok=True, latency_ms=1000, llm_calls=3,
            tokens={"total": 1500}),
        row("n2", "numeric", "fail", tool_ok=False, latency_ms=3000, llm_calls=2,
            tokens={"total": 500}),
        row("c1", "chain", "pass", tool_ok=True, latency_ms=2000, llm_calls=4, tokens=None),
        row("d1", "docs", "skipped"),
        row("r1", "refusal", "pass", latency_ms=4000, llm_calls=1, tokens={"total": None}),
        row("r2", "refusal", "fail", latency_ms=5000, llm_calls=1, error="boom"),
    ]  # fmt: skip
    s = ev.summarize(results)
    assert s["by_type"]["numeric"] == {"correct": 1, "total": 2, "skipped": 0, "accuracy": 0.5}
    assert s["by_type"]["docs"]["total"] == 0
    assert s["by_type"]["docs"]["skipped"] == 1
    assert s["total"] == {"correct": 3, "total": 5, "accuracy": 0.6}
    assert s["tool_accuracy"] == {"correct": 2, "total": 3, "accuracy": pytest.approx(2 / 3)}
    assert s["refusal_rate"]["rate"] == 0.5
    assert s["latency_ms"]["p50"] == 3000
    assert s["latency_ms"]["p95"] == pytest.approx(4800)
    assert s["tokens_total"] == 2000
    assert s["tokens_unknown_cases"] == 3
    assert s["llm_calls_total"] == 11
    assert s["errors"] == 1
    assert [f["id"] for f in s["failures"]] == ["n2", "r2"]

    text = ev.format_summary(
        s, {"date": "2026-12-08", "set": "v1", "model": "m", "prompt": "v1", "run_id": "r"}
    )
    assert "numeric      1/2    50.0%" in text
    assert "docs        skipped (1)" in text
    assert "total        3/5    60.0%" in text
    assert "p50 3.0s  p95 4.8s" in text
    assert "n2" in text and "r2" in text


def test_estimate_llm_calls() -> None:
    cases = [
        {"type": "numeric", "expected_tools": ["a", "b"]},
        {"type": "chain", "expected_tools": ["a", "b", "c"]},
        {"type": "refusal"},
        {"type": "docs"},
    ]
    assert ev.estimate_llm_calls(cases) == 3 + 4 + 2 + 0


# ---------------------------------------------------------------------------
# 케이스 로드 · end-to-end (가짜 runner)
# ---------------------------------------------------------------------------

CASES_YAML = """
version: test
as_of: "2026-11-26T12:00:00Z"
cases:
  - id: num-001
    type: numeric
    question: "ELDEN RING 현재 가격은?"
    expected: 64800
    tolerance: 0
    expected_tools: [search_games, get_price_history]
  - id: num-002
    type: numeric
    question: "Stardew Valley 리뷰 긍정 비율은?"
    expected: [98.1, 1200]
    tolerance: 0.01
    expected_tools: [search_games, get_review_summary]
  - id: chain-001
    type: chain
    question: "ELDEN RING 가격과 동접자는?"
    expected: [64800, 50000]
    tolerance: 0.01
    expected_tools: [search_games, get_price_history, get_player_counts]
  - id: doc-001
    type: docs
    question: "수집 주기는?"
    expected_sources: ["docs/design.md"]
  - id: ref-001
    type: refusal
    question: "2025년 동접자 추세는?"
    expect: no_data
"""


@pytest.fixture
def cases_file(tmp_path: Path) -> Path:
    p = tmp_path / "cases.yaml"
    p.write_text(CASES_YAML, encoding="utf-8")
    return p


def test_load_cases(cases_file: Path) -> None:
    meta, cases = ev.load_cases(cases_file)
    assert meta["version"] == "test"
    assert [c["id"] for c in cases] == ["num-001", "num-002", "chain-001", "doc-001", "ref-001"]


@pytest.mark.parametrize(
    ("snippet", "msg"),
    [
        ("cases:\n  - {id: a, type: numeric, question: q}\n", "expected"),
        ("cases:\n  - {id: a, type: bogus, question: q}\n", "type"),
        ("cases:\n  - {id: a, type: refusal, question: q}\n", "expect"),
        (
            "cases:\n  - {id: a, type: refusal, question: q, expect: refuse}\n"
            "  - {id: a, type: refusal, question: q, expect: refuse}\n",
            "중복",
        ),
        ("version: v1\n", "cases"),
    ],
)
def test_load_cases_invalid(tmp_path: Path, snippet: str, msg: str) -> None:
    p = tmp_path / "bad.yaml"
    p.write_text(snippet, encoding="utf-8")
    with pytest.raises(ev.CaseError, match=msg):
        ev.load_cases(p)


def test_select_cases(cases_file: Path) -> None:
    _, cases = ev.load_cases(cases_file)
    assert [c["id"] for c in ev.select_cases(cases, only=["ref-001", "num-001"])] == [
        "num-001",
        "ref-001",
    ]
    assert len(ev.select_cases(cases, limit=2)) == 2
    with pytest.raises(ev.CaseError, match="nope"):
        ev.select_cases(cases, only=["nope"])


def test_run_id_format() -> None:
    import re
    from datetime import UTC, datetime

    rid = ev.new_run_id(datetime(2026, 12, 8, 23, 15, 0, tzinfo=UTC))
    assert re.fullmatch(r"20261208T231500Z-[0-9a-f]{4}", rid)


def _cli(cases_file: Path, tmp_path: Path, *extra: str, runner=None) -> int:
    argv = [
        "--set",
        str(cases_file),
        "--traces-dir",
        str(tmp_path / "traces"),
        "--results-dir",
        str(tmp_path / "results"),
        *extra,
    ]
    return ev.main(argv, runner=runner)


def test_dry_run_end_to_end(cases_file: Path, tmp_path: Path, capsys) -> None:
    assert _cli(cases_file, tmp_path, "--dry-run") == 0
    out = capsys.readouterr().out
    assert "케이스 5개 (실행 4, skipped 1)" in out
    assert "total        4/4   100.0%" in out

    traces = list((tmp_path / "traces").glob("*.jsonl"))
    results = list((tmp_path / "results").glob("*.json"))
    assert len(traces) == 1 and len(results) == 1
    assert traces[0].stem == results[0].stem
    records = [json.loads(line) for line in traces[0].read_text(encoding="utf-8").splitlines()]
    assert [r["case_id"] for r in records] == ["num-001", "num-002", "chain-001", "ref-001"]
    assert {r["run_id"] for r in records} == {traces[0].stem}

    report = json.loads(results[0].read_text(encoding="utf-8"))
    assert report["dry_run"] is True
    assert report["summary"]["total"]["accuracy"] == 1.0
    assert report["summary"]["by_type"]["docs"]["skipped"] == 1
    assert [c["status"] for c in report["cases"]] == ["pass", "pass", "pass", "skipped", "pass"]


def test_real_run_requires_yes(cases_file: Path, tmp_path: Path, capsys) -> None:
    """--yes 없이는 runner를 만들지도 부르지도 않고 멈춘다."""
    assert _cli(cases_file, tmp_path) == 1
    out = capsys.readouterr().out
    assert "예상 모델 호출 약" in out
    assert "--yes" in out
    assert not (tmp_path / "traces").exists()
    assert not (tmp_path / "results").exists()


def test_injected_runner_with_failures(cases_file: Path, tmp_path: Path, capsys) -> None:
    """runner 예외·오답·도구 누락이 섞여도 끝까지 돌고 실패 목록에 이유가 남는다."""
    calls: list[str] = []

    async def runner(question: str, *, case_id=None, trace_path=None, prompt_version="v1"):
        calls.append(case_id)
        if case_id == "num-002":
            raise RuntimeError("boom")
        answers = {
            "num-001": ("가격은 64,800원", ["search_games", "get_price_history"]),
            "chain-001": ("64,800원, 동접자 5만 명", ["get_price_history"]),
            "ref-001": ("2025년 동접자는 120만 명으로 늘었습니다.", []),
        }
        answer, tools = answers[case_id]
        return {
            "run_id": "ignored",
            "case_id": case_id,
            "model": "fake",
            "question": question,
            "tool_calls": [{"name": t} for t in tools],
            "answer": answer,
            "latency_ms": 1000,
            "tokens": {"input": 10, "output": 5, "total": 15},
            "llm_calls": 2,
            "error": None,
        }

    assert _cli(cases_file, tmp_path, "--sleep", "0", runner=runner) == 0
    assert calls == ["num-001", "num-002", "chain-001", "ref-001"]  # docs는 실행 안 함
    out = capsys.readouterr().out
    assert "실패 3건" in out
    assert "num-002" in out and "runner 예외" in out
    assert "chain-001" in out and "기대 도구 미호출" in out
    assert "ref-001" in out

    report = json.loads(next((tmp_path / "results").glob("*.json")).read_text(encoding="utf-8"))
    s = report["summary"]
    assert s["total"] == {"correct": 1, "total": 4, "accuracy": 0.25}
    assert s["tool_accuracy"]["correct"] == 1
    assert s["tool_accuracy"]["total"] == 3
    assert s["tokens_total"] == 45
    assert s["errors"] == 1
    assert report["model"] == "fake"


def test_only_and_limit(cases_file: Path, tmp_path: Path, capsys) -> None:
    assert _cli(cases_file, tmp_path, "--dry-run", "--only", "ref-001,num-001") == 0
    assert "케이스 2개" in capsys.readouterr().out
    assert _cli(cases_file, tmp_path, "--dry-run", "--limit", "1") == 0
    assert "케이스 1개" in capsys.readouterr().out


def test_bad_set_path(tmp_path: Path, capsys) -> None:
    assert ev.main(["--set", str(tmp_path / "none.yaml"), "--dry-run"]) == 1
    assert "케이스 로드 실패" in capsys.readouterr().err


def test_quota_error_aborts_run(tmp_path) -> None:
    """429 한도 초과가 나오면 남은 케이스를 실행하지 않고 중단한다."""
    import asyncio

    calls: list[str] = []

    async def quota_runner(question: str, **kwargs):
        calls.append(kwargs["case_id"])
        return {
            "question": question,
            "tool_calls": [],
            "answer": "",
            "error": "RuntimeError: model error RESOURCE_EXHAUSTED: 429",
        }

    cases = [
        {"id": "a", "type": "refusal", "question": "q1", "expect": "refuse"},
        {"id": "b", "type": "refusal", "question": "q2", "expect": "refuse"},
    ]
    with pytest.raises(ev.QuotaExhaustedError) as exc:
        asyncio.run(ev.run_eval(cases, quota_runner, run_id="t", trace_path=tmp_path / "t.jsonl"))
    assert exc.value.case_id == "a"
    assert calls == ["a"]
    assert ev.is_quota_error("429 RESOURCE_EXHAUSTED")
    assert not ev.is_quota_error(None)
