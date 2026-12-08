"""eval/run.py --enable-docs (docs 채점) 테스트. 실제 모델은 부르지 않는다."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from eval import run as ev

DOC = {
    "id": "doc-003",
    "type": "docs",
    "question": "가격 수집은 몇 시?",
    "expected_sources": ["docs/collection_spec.md"],
}


def trace(answer: str = "", calls: list[dict[str, Any]] | None = None, error=None) -> dict:
    return {"answer": answer, "tool_calls": calls or [], "error": error, "llm_calls": 2}


SEARCH = {"name": "search_docs", "args": {"query": "q"}, "is_error": False, "result_chars": 10}


def test_docs_default_still_skipped() -> None:
    assert ev.grade_case(DOC, None).status == "skipped"
    assert ev.estimate_llm_calls([DOC]) == 0


@pytest.mark.parametrize(
    "answer",
    [
        "03:30 KST입니다. (출처: docs/collection_spec.md)",
        "출처: ./docs/collection_spec.md",
        "출처: docs\\collection_spec.md",
        "collection_spec.md 문서에 따르면 03:30입니다.",
        "출처: Docs/Collection_Spec.md",
    ],
)
def test_docs_pass_when_searched_and_cited(answer: str) -> None:
    g = ev.grade_case(DOC, trace(answer, [SEARCH]), enable_docs=True)
    assert g.status == "pass", g.reason
    assert g.tool_ok is None  # 도구 선택 정확도에는 넣지 않음
    assert g.details["search_called"] is True


def test_docs_fail_without_search() -> None:
    g = ev.grade_case(DOC, trace("출처: docs/collection_spec.md"), enable_docs=True)
    assert g.status == "fail"
    assert "search_docs" in g.reason


def test_docs_fail_without_source() -> None:
    g = ev.grade_case(DOC, trace("03:30입니다.", [SEARCH]), enable_docs=True)
    assert g.status == "fail"
    assert "기대 출처 없음" in g.reason


def test_docs_wrong_file_fails() -> None:
    g = ev.grade_case(DOC, trace("출처: docs/api_rate_limits.md", [SEARCH]), enable_docs=True)
    assert g.status == "fail"


def test_docs_source_in_tool_result() -> None:
    """트레이스에 검색 결과 본문이 남아 있으면 그 안의 출처도 인정한다."""
    call = {**SEARCH, "result": {"results": [{"source_path": "docs/collection_spec.md"}]}}
    g = ev.grade_case(DOC, trace("03:30입니다.", [call]), enable_docs=True)
    assert g.status == "pass"
    assert g.details["cited_in_result"] == "docs/collection_spec.md"
    assert g.details["cited_in_answer"] is None


def test_docs_error_fails() -> None:
    g = ev.grade_case(DOC, trace("", [SEARCH], error="boom"), enable_docs=True)
    assert g.status == "fail" and "error" in g.reason


def test_docs_readme_by_name() -> None:
    case = {**DOC, "expected_sources": ["README.md"]}
    assert (
        ev.grade_case(case, trace("README 참고 (README.md)", [SEARCH]), enable_docs=True).status
        == "pass"
    )


def test_estimate_with_docs() -> None:
    assert ev.estimate_llm_calls([DOC], enable_docs=True) == 2


CASES_YAML = """
version: test
cases:
  - id: doc-001
    type: docs
    question: "q1"
    expected_sources: ["docs/a.md"]
  - id: ref-001
    type: refusal
    question: "2025년 동접자 추세는?"
    expect: no_data
"""


def _cli(tmp_path: Path, *extra: str) -> int:
    set_path = tmp_path / "cases.yaml"
    set_path.write_text(CASES_YAML, encoding="utf-8")
    argv = [
        "--set",
        str(set_path),
        "--traces-dir",
        str(tmp_path / "traces"),
        "--results-dir",
        str(tmp_path / "results"),
        "--dry-run",
        *extra,
    ]
    return ev.main(argv)


def test_dry_run_enable_docs(tmp_path: Path, capsys) -> None:
    assert _cli(tmp_path, "--enable-docs") == 0
    out = capsys.readouterr().out
    assert "케이스 2개 (실행 2, skipped 0)" in out
    assert "docs         1/1   100.0%" in out
    report = json.loads(next((tmp_path / "results").glob("*.json")).read_text(encoding="utf-8"))
    assert report["enable_docs"] is True
    assert [c["status"] for c in report["cases"]] == ["pass", "pass"]
    assert report["cases"][0]["called_tools"] == ["search_docs"]


def test_dry_run_default_skips_docs(tmp_path: Path, capsys) -> None:
    assert _cli(tmp_path) == 0
    assert "케이스 2개 (실행 1, skipped 1)" in capsys.readouterr().out
