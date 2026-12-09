"""하이브리드 검색(rag.search mode="hybrid") 테스트. 4단계 개선 1.

RRF 계산·하한 규칙·인자 검사는 DB·임베딩 없이 검사한다.
실제 검색은 `requires_docs_db` (문서 DB + 적재 조각 + pg_trgm + GOOGLE_API_KEY, 질의 임베딩 1회씩).
"""

from __future__ import annotations

from typing import Any

import pytest

from steam_mcp import rag


def row(cid: int, vrank: int, krank: int, sim: float = 0.7, kw: float = 0.3) -> dict[str, Any]:
    return {
        "id": cid,
        "source_path": f"docs/{cid}.md",
        "heading_path": f"docs/{cid}.md > h",
        "content": "c",
        "similarity": sim,
        "keyword_score": kw,
        "vector_rank": vrank,
        "keyword_rank": krank,
    }


# ---------------------------------------------------------------------------
# RRF
# ---------------------------------------------------------------------------


def test_rrf_scores_and_sources() -> None:
    rows = [row(1, 1, 9), row(2, 2, 1), row(3, 9, 2), row(4, 7, 8)]
    fused = rag.rrf_fuse(rows, candidates=3, rrf_k=60)
    by_id = {r["id"]: r for r in fused}
    # 4번은 두 목록 모두 3위 밖 → 빠진다
    assert set(by_id) == {1, 2, 3}
    assert by_id[1]["rrf_score"] == pytest.approx(1 / 61)
    assert by_id[2]["rrf_score"] == pytest.approx(1 / 62 + 1 / 61)
    assert by_id[3]["rrf_score"] == pytest.approx(1 / 62)
    assert [r["id"] for r in fused] == [2, 1, 3]
    assert {r["id"]: r["rank_source"] for r in fused} == {1: "vector", 2: "both", 3: "keyword"}


def test_rrf_keyword_only_hit_can_enter_top_k() -> None:
    """벡터로는 후보 밖인 조각도 키워드 1위면 결과에 들어온다 (chain-104 유형)."""
    rows = [row(1, 1, 50), row(2, 2, 50), row(3, 3, 50), row(9, 40, 1)]
    fused = rag.rrf_fuse(rows, candidates=5, rrf_k=60)
    assert [r["id"] for r in fused][:3] == [1, 9, 2]


def test_rrf_tie_breaks_by_cosine() -> None:
    rows = [row(1, 1, 99, sim=0.6), row(2, 99, 1, sim=0.65)]
    fused = rag.rrf_fuse(rows, candidates=5, rrf_k=60)
    assert [r["id"] for r in fused] == [2, 1]


def test_rrf_smaller_k_weights_top_ranks_more() -> None:
    rows = [row(1, 1, 99), row(2, 4, 4)]
    assert [r["id"] for r in rag.rrf_fuse(rows, candidates=5, rrf_k=1)] == [1, 2]
    assert [r["id"] for r in rag.rrf_fuse(rows, candidates=5, rrf_k=60)] == [2, 1]


def test_rrf_does_not_mutate_input() -> None:
    rows = [row(1, 1, 1)]
    rag.rrf_fuse(rows, candidates=5, rrf_k=60)
    assert "rrf_score" not in rows[0]


# ---------------------------------------------------------------------------
# 하한 규칙 (OR)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("sim", "kw", "min_sim", "min_kw", "ok"),
    [
        (0.65, 0.10, 0.60, 0.45, True),  # 코사인만 통과
        (0.50, 0.50, 0.60, 0.45, True),  # 키워드만 통과
        (0.50, 0.40, 0.60, 0.45, False),  # 둘 다 미달
        (0.60, 0.00, 0.60, 0.45, True),  # 경계값 포함
        (0.10, 0.45, 0.60, 0.45, True),
        (0.50, 0.90, 0.60, None, False),  # 키워드 하한 없으면 코사인만 본다
        (0.10, 0.10, None, None, True),  # 하한 없음
    ],
)
def test_passes_floor(
    sim: float, kw: float, min_sim: float | None, min_kw: float | None, ok: bool
) -> None:
    r = row(1, 1, 1, sim=sim, kw=kw)
    assert rag.passes_floor(r, min_similarity=min_sim, min_keyword_score=min_kw) is ok


# ---------------------------------------------------------------------------
# 인자 검사 (임베딩·DB 호출 전에 실패)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("kwargs", "match"),
    [
        ({"query": "a", "mode": "bm25"}, "mode"),
        ({"query": "a", "mode": "vector", "min_keyword_score": 0.4}, "min_keyword_score"),
        ({"query": "a", "min_keyword_score": 0.4}, "min_keyword_score"),  # 기본 mode=vector
    ],
)
def test_mode_validation(kwargs: dict[str, Any], match: str, monkeypatch) -> None:
    def no_embed(_: str) -> list[float]:
        raise AssertionError("인자 오류인데 임베딩을 불렀다")

    monkeypatch.setattr(rag, "embed_query", no_embed)
    with pytest.raises(ValueError, match=match):
        rag.search(**kwargs)


def test_hybrid_constants_are_sane() -> None:
    assert rag.MODES == ("vector", "hybrid")
    assert rag.HYBRID_CANDIDATES >= 1
    assert rag.RRF_K >= 1
    assert "pg_trgm" in rag.SCHEMA_SQL and "gin_trgm_ops" in rag.SCHEMA_SQL
    assert "IF NOT EXISTS" in rag.TRGM_SCHEMA_SQL


# ---------------------------------------------------------------------------
# 실제 문서 DB
# ---------------------------------------------------------------------------


@pytest.mark.requires_docs_db
def test_hybrid_search_live() -> None:
    results = rag.search(
        "로그 정리 DAG는 매일 몇 시에 돌고 기본으로 며칠치를 남겨?",
        k=3,
        strategy="heading",
        mode="hybrid",
    )
    assert 1 <= len(results) <= 3
    assert set(results[0]) == {
        "source_path",
        "heading_path",
        "content",
        "similarity",
        "keyword_score",
        "rrf_score",
        "rank_source",
    }
    scores = [r["rrf_score"] for r in results]
    assert scores == sorted(scores, reverse=True)
    assert all(0.0 <= r["keyword_score"] <= 1.0 for r in results)
    assert all(r["rank_source"] in ("both", "vector", "keyword") for r in results)
