"""eval/retrieval.py 검색 평가 테스트. 가짜 search만 쓴다 (임베딩·DB 호출 없음)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from eval import retrieval as rv


def hit(path: str, heading: str = "h", sim: float = 0.9) -> dict[str, Any]:
    return {"source_path": path, "heading_path": heading, "content": "c", "similarity": sim}


# ---------------------------------------------------------------------------
# 경로 정규화 · hit 계산
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "norm"),
    [
        ("docs/collection_spec.md", "docs/collection_spec.md"),
        ("./docs/collection_spec.md", "docs/collection_spec.md"),
        (".\\docs\\collection_spec.md", "docs/collection_spec.md"),
        ("docs\\Collection_Spec.md", "docs/collection_spec.md"),
        ("/README.md", "readme.md"),
        ("  README.md ", "readme.md"),
        (None, ""),
    ],
)
def test_normalize_path(raw: str | None, norm: str) -> None:
    assert rv.normalize_path(raw) == norm


@pytest.mark.parametrize(
    ("got", "want", "ok"),
    [
        ("./docs/x.md", "docs/x.md", True),
        ("docs\\x.md", "./docs/x.md", True),
        ("E:\\side_project\\steam_analysis\\docs\\x.md", "docs/x.md", True),
        ("other/x.md", "docs/x.md", False),  # 파일 이름만 같은 다른 파일
        ("docs/x.md.bak", "docs/x.md", False),
        ("mydocs/x.md", "docs/x.md", False),
        ("", "docs/x.md", False),
        ("README.md", "README.md", True),
    ],
)
def test_source_matches(got: str, want: str, ok: bool) -> None:
    assert rv.source_matches(got, want) is ok


def test_first_hit_rank() -> None:
    results = [hit("README.md"), hit("./docs/b.md"), hit("docs/a.md")]
    assert rv.first_hit_rank(results, ["docs/a.md"]) == 3
    assert rv.first_hit_rank(results, ["docs/b.md", "docs/a.md"]) == 2
    assert rv.first_hit_rank(results, ["docs/z.md"]) is None
    assert rv.first_hit_rank([], ["docs/a.md"]) is None


def case(id_: str, sources: list[str], question: str | None = None) -> dict[str, Any]:
    return {"id": id_, "type": "docs", "question": question or id_, "expected_sources": sources}


def fake_search(table: dict[tuple[str, str], list[dict[str, Any]]], calls: list | None = None):
    """(question, strategy) → 결과. 계약 시그니처를 흉내낸다."""

    def search(
        query: str, k: int = 3, *, strategy: str = "heading", min_similarity=None, mode="vector"
    ):
        if calls is not None:
            calls.append((query, k, strategy))
        return table[(query, strategy)]

    return search


def test_evaluate_case_hits_and_top3() -> None:
    results = [
        hit("docs/b.md", "b > 1", 0.8),
        hit("docs/a.md", "a > 2", 0.7),
        hit("x.md"),
        hit("y"),
    ]
    search = fake_search({("q", "heading"): results})
    row = rv.evaluate_case(case("d1", ["docs/a.md"], "q"), search, "heading")
    assert row["rank"] == 2
    assert row["hit@1"] is False and row["hit@3"] is True
    assert len(row["top"]) == 3  # 4개가 와도 상위 3개만 기록
    assert row["top"][0] == {"source_path": "docs/b.md", "heading_path": "b > 1", "similarity": 0.8}
    assert "content" not in row["top"][0]


def test_evaluate_case_rank_4_is_miss() -> None:
    """search가 k보다 많이 돌려줘도 4위 이하는 hit@3에 넣지 않는다."""
    results = [hit("a"), hit("b"), hit("c"), hit("docs/a.md")]
    row = rv.evaluate_case(case("d1", ["docs/a.md"], "q"), fake_search({("q", "f"): results}), "f")
    assert row["rank"] is None and row["hit@3"] is False


def test_evaluate_case_error_is_miss() -> None:
    def broken(query: str, k: int = 3, *, strategy: str = "heading", mode: str = "vector"):
        raise RuntimeError("db down")

    row = rv.evaluate_case(case("d1", ["docs/a.md"]), broken, "heading")
    assert row["error"] == "RuntimeError: db down"
    assert row["hit@1"] is False and row["hit@3"] is False
    assert row["latency_ms"] is not None


def test_run_retrieval_both_strategies() -> None:
    cases = [
        case("d1", ["docs/a.md"], "q1"),
        case("d2", ["README.md"], "q2"),
        {"id": "n1", "type": "numeric", "question": "q3", "expected": 1},
    ]
    table = {
        ("q1", "heading"): [hit("./docs/a.md")],
        ("q2", "heading"): [hit("docs/a.md"), hit("README.md")],
        ("q1", "fixed"): [hit("docs/b.md")],
        ("q2", "fixed"): [hit("readme.md")],
    }
    calls: list = []
    out = rv.run_retrieval(
        cases, fake_search(table, calls), ["heading", "fixed"], log=lambda _: None
    )
    assert [c[1] for c in calls] == [3, 3, 3, 3]  # k=3, numeric 케이스는 부르지 않음
    h = out["heading"]["summary"]
    assert h["hit@1"] == {"correct": 1, "total": 2, "rate": 0.5}
    assert h["hit@3"] == {"correct": 2, "total": 2, "rate": 1.0}
    f = out["fixed"]["summary"]
    assert f["hit@1"]["correct"] == 1 and f["hit@3"]["correct"] == 1
    assert f["misses"] == ["d1"]


def test_run_retrieval_quota_aborts() -> None:
    calls: list = []

    def quota(query: str, k: int = 3, *, strategy: str = "heading", mode: str = "vector"):
        calls.append(query)
        raise RuntimeError("429 RESOURCE_EXHAUSTED")

    with pytest.raises(rv.QuotaExhaustedError):
        rv.run_retrieval(
            [case("d1", ["a"], "q1"), case("d2", ["a"], "q2")],
            quota,
            ["heading"],
            log=lambda _: None,
        )
    assert calls == ["q1"]


# ---------------------------------------------------------------------------
# 표
# ---------------------------------------------------------------------------


def test_format_table() -> None:
    table = {
        ("q1", "heading"): [hit("docs/a.md", "a.md > 개요", 0.8123)],
        ("q2", "heading"): [hit("docs/z.md", "z", 0.5)],
    }
    report = rv.run_retrieval(
        [case("d1", ["docs/a.md"], "q1"), case("d2", ["README.md"], "q2")],
        fake_search(table),
        ["heading"],
        log=lambda _: None,
    )
    text = rv.format_table(report, {"heading": {"chunks": 42}}, "2026-12-08", "k=3")
    lines = text.splitlines()
    assert lines[0] == "| 날짜 | 분할 방식 | 조각 수 | hit@1 | hit@3 | 비고 |"
    assert lines[2] == "| 2026-12-08 | heading | 42 | 50.0% (1/2) | 50.0% (1/2) | k=3 |"
    assert "d1       rank 1" in text
    assert "d2       miss" in text
    assert "1. docs/a.md · a.md > 개요 · 0.812" in text


def test_format_table_unknown_chunk_count() -> None:
    report = {"fixed": {"summary": rv.summarize_strategy([]), "cases": []}}
    assert "| 2026-12-08 | fixed | ? | - | - |  |" in rv.format_table(report, {}, "2026-12-08", "")


# ---------------------------------------------------------------------------
# CLI (가짜 search · 가짜 조각 수)
# ---------------------------------------------------------------------------

CASES_YAML = """
version: test
cases:
  - id: doc-001
    type: docs
    question: "q1"
    expected_sources: ["docs/a.md"]
  - id: doc-002
    type: docs
    question: "q2"
    expected_sources: ["README.md"]
  - id: ref-001
    type: refusal
    question: "q3"
    expect: refuse
"""


def test_main_both(tmp_path: Path, capsys) -> None:
    set_path = tmp_path / "cases.yaml"
    set_path.write_text(CASES_YAML, encoding="utf-8")
    table = {
        ("q1", "heading"): [hit("docs/a.md")],
        ("q2", "heading"): [hit("x"), hit("README.md")],
        ("q1", "fixed"): [hit("docs\\a.md")],
        ("q2", "fixed"): [hit("x")],
    }
    counted: list = []

    def counter(strategies):
        counted.append(list(strategies))
        return {"heading": {"chunks": 10, "commit_shas": ["abc"]}, "fixed": {"chunks": 20}}

    argv = ["--set", str(set_path), "--strategy", "both", "--results-dir", str(tmp_path / "r")]
    assert rv.main(argv, search=fake_search(table), chunk_counter=counter) == 0
    assert counted == [["heading", "fixed"]]
    out = capsys.readouterr().out
    assert "docs 케이스 2개" in out and "질의 임베딩 호출 4회" in out
    assert "| heading | 10 | 50.0% (1/2) | 100.0% (2/2) |" in out
    assert "| fixed | 20 | 50.0% (1/2) | 50.0% (1/2) |" in out

    files = list((tmp_path / "r").glob("retrieval-*.json"))
    assert len(files) == 1
    data = json.loads(files[0].read_text(encoding="utf-8"))
    assert data["k"] == 3
    assert data["chunk_counts"]["heading"]["chunks"] == 10
    assert set(data["strategies"]) == {"heading", "fixed"}
    assert data["strategies"]["heading"]["cases"][1]["rank"] == 2


def test_main_no_docs(tmp_path: Path, capsys) -> None:
    set_path = tmp_path / "cases.yaml"
    set_path.write_text(CASES_YAML, encoding="utf-8")
    argv = ["--set", str(set_path), "--only", "ref-001"]
    assert rv.main(argv, search=fake_search({}), chunk_counter=lambda s: {}) == 1
    assert "docs 케이스가 없다" in capsys.readouterr().err


def test_main_quota_writes_nothing(tmp_path: Path, capsys) -> None:
    set_path = tmp_path / "cases.yaml"
    set_path.write_text(CASES_YAML, encoding="utf-8")

    def quota(query: str, k: int = 3, *, strategy: str = "heading", mode: str = "vector"):
        raise RuntimeError("RESOURCE_EXHAUSTED")

    argv = ["--set", str(set_path), "--results-dir", str(tmp_path / "r")]
    assert rv.main(argv, search=quota, chunk_counter=lambda s: {}) == 2
    assert not (tmp_path / "r").exists()


def test_real_cases_v1_docs() -> None:
    """실제 세트의 docs 케이스 10개가 모두 expected_sources를 갖는다 (평가 대상 확인)."""
    from eval.run import load_cases

    _, cases = load_cases(Path(__file__).resolve().parent.parent / "eval" / "cases_v1.yaml")
    docs = [c for c in cases if c["type"] == "docs"]
    assert len(docs) == 10
    assert all(c.get("expected_sources") for c in docs)


def test_main_hybrid_mode(tmp_path: Path, capsys) -> None:
    """--mode hybrid는 search에 mode를 넘기고, 표·결과 파일에 방식이 남는다."""
    set_path = tmp_path / "cases.yaml"
    set_path.write_text(CASES_YAML, encoding="utf-8")
    calls: list[dict[str, Any]] = []

    def search(query: str, k: int = 3, **kwargs: Any) -> list[dict[str, Any]]:
        calls.append(kwargs)
        r = hit("docs/a.md" if query == "q1" else "x")
        return [{**r, "keyword_score": 0.5, "rank_source": "both"}]

    argv = ["--set", str(set_path), "--mode", "hybrid", "--results-dir", str(tmp_path / "r")]
    assert rv.main(argv, search=search, chunk_counter=lambda s: {"heading": {"chunks": 5}}) == 0
    assert calls == [{"strategy": "heading", "mode": "hybrid"}] * 2
    out = capsys.readouterr().out
    assert "| heading (hybrid) | 5 | 50.0% (1/2) | 50.0% (1/2) |" in out
    assert "kw 0.500" in out
    data = json.loads(next((tmp_path / "r").glob("retrieval-*.json")).read_text(encoding="utf-8"))
    assert data["mode"] == "hybrid"
    top = data["strategies"]["heading"]["cases"][0]["top"][0]
    assert top["keyword_score"] == 0.5 and top["rank_source"] == "both"


def test_multiple_expected_sources_any_hit() -> None:
    """세트 v2: expected_sources가 여럿이면 하나라도 상위 3개에 있으면 hit."""
    c = case("doc-101", ["docs/t.md", "docs/a.md"])
    row = rv.evaluate_case(c, lambda q, **kw: [hit("x"), hit("docs/a.md")], "heading", "hybrid")
    assert row["rank"] == 2 and row["hit@3"] and not row["hit@1"]
