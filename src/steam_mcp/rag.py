"""문서 검색 (pgvector). 분석 DB(agent_ro, steam_mcp.db)와 별개의 문서 DB를 쓴다.

- 접속: `.env`의 `DOCS_DB_URL` (docker-compose.yml의 docs-db, 127.0.0.1:5436).
  값은 로그에 남기지 않는다.
- 검색 세션은 읽기 전용 트랜잭션. 쓰기는 scripts/ingest_docs.py만 한다.
- 유사도 = 코사인 유사도 = `1 - (embedding <=> query)`. 임베딩은 L2 정규화돼 있다.
- 전략마다 가장 최근에 적재한 steam_analysis 커밋의 조각만 검색한다.
- 조각 수가 수백 개라 ANN 색인 없이 정확 검색(순차 스캔)한다.
"""

from __future__ import annotations

import os
from typing import Any

import psycopg
from pgvector import Vector
from pgvector.psycopg import register_vector
from psycopg.rows import dict_row

from steam_mcp.chunking import STRATEGIES
from steam_mcp.config import ConfigError, load_env
from steam_mcp.embedding import EMBED_DIM, embed_query

DOCS_DB_URL_VAR = "DOCS_DB_URL"
STATEMENT_TIMEOUT_MS = 5000
MAX_K = 20
MODES = ("vector", "hybrid")
# 하이브리드 매개변수. 평가 세트(cases_v1·v2)에 없는 질의(eval/hybrid_tuning.yaml,
# 문서 안 14·밖 7)로 정함 (scripts/tune_hybrid.py). 후보 5·10·20·40 중 5가 정답 조각 hit@5가
# 가장 높았다: 후보가 많으면 두 목록 모두 중간 순위인 조각이 한쪽 1위 조각을 밀어낸다.
# RRF 상수는 10·30·60에서 차이가 없어 원 논문(Cormack et al. 2009) 값 60.
HYBRID_CANDIDATES = 5
RRF_K = 60

# 하이브리드 검색의 키워드 쪽 (pg_trgm). 재실행 안전, 기존 행은 다시 임베딩하지 않고 색인만 만든다.
# GIN 색인은 `<%`(word_similarity 임계값) 필터에 쓰인다. 지금 조각 수(수백 개)에서는 검색이
# 최신 커밋 조각 전체의 점수를 계산하므로 순차 스캔이지만, 조각이 늘면 `<%` 후보 필터로 쓸 수 있다.
TRGM_SCHEMA_SQL = """
CREATE EXTENSION IF NOT EXISTS pg_trgm;
CREATE INDEX IF NOT EXISTS doc_chunks_content_trgm_idx
    ON doc_chunks USING gin (content gin_trgm_ops);
"""

SCHEMA_SQL = f"""
CREATE TABLE IF NOT EXISTS doc_chunks (
    id           bigserial PRIMARY KEY,
    strategy     text        NOT NULL CHECK (strategy IN ('heading', 'fixed')),
    source_path  text        NOT NULL,
    heading_path text        NOT NULL,
    content      text        NOT NULL,
    embedding    vector({EMBED_DIM}) NOT NULL,
    commit_sha   text        NOT NULL,
    created_at   timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS doc_chunks_strategy_commit_idx
    ON doc_chunks (strategy, commit_sha, created_at);
{TRGM_SCHEMA_SQL}"""

_SEARCH_SQL = """
    WITH latest AS (
        SELECT commit_sha FROM doc_chunks
        WHERE strategy = %(strategy)s
        ORDER BY created_at DESC
        LIMIT 1
    )
    SELECT source_path, heading_path, content,
           1 - (embedding <=> %(qvec)s) AS similarity
    FROM doc_chunks
    WHERE strategy = %(strategy)s
      AND commit_sha = (SELECT commit_sha FROM latest)
      AND (%(min_sim)s::float8 IS NULL OR 1 - (embedding <=> %(qvec)s) >= %(min_sim)s::float8)
    ORDER BY embedding <=> %(qvec)s, id
    LIMIT %(k)s
"""


# 하이브리드: 두 순위 모두 최신 커밋 조각 전체에서 매긴 뒤 어느 한쪽이 n위 안인 행만 돌려준다.
# word_similarity(질의, 본문) = 질의 trigram 중 본문의 연속 구간과 겹치는 비율 (0~1).
_HYBRID_SQL = """
    WITH latest AS (
        SELECT commit_sha FROM doc_chunks
        WHERE strategy = %(strategy)s
        ORDER BY created_at DESC
        LIMIT 1
    ),
    scored AS (
        SELECT id, source_path, heading_path, content,
               1 - (embedding <=> %(qvec)s) AS similarity,
               word_similarity(%(q)s, content) AS keyword_score
        FROM doc_chunks
        WHERE strategy = %(strategy)s
          AND commit_sha = (SELECT commit_sha FROM latest)
    ),
    ranked AS (
        SELECT *,
               row_number() OVER (ORDER BY similarity DESC, id) AS vector_rank,
               row_number() OVER (ORDER BY keyword_score DESC, id) AS keyword_rank
        FROM scored
    )
    SELECT id, source_path, heading_path, content, similarity, keyword_score,
           vector_rank, keyword_rank
    FROM ranked
    WHERE vector_rank <= %(n)s OR keyword_rank <= %(n)s
    ORDER BY id
"""


def docs_db_url() -> str:
    load_env()
    url = os.environ.get(DOCS_DB_URL_VAR)
    if not url:
        raise ConfigError(f"환경 변수 {DOCS_DB_URL_VAR} 가 비어 있습니다 (.env.example 참고)")
    return url


def connect_docs(*, read_only: bool = True) -> psycopg.Connection[dict[str, Any]]:
    """문서 DB 연결. 기본은 읽기 전용 세션."""
    conn = psycopg.connect(
        docs_db_url(), connect_timeout=5, application_name="steam-mcp-docs", row_factory=dict_row
    )
    if not read_only:
        # 적재용 연결: vector 타입을 등록하기 전에 확장이 있어야 한다
        conn.execute("CREATE EXTENSION IF NOT EXISTS vector")
        conn.commit()
    register_vector(conn)
    conn.read_only = read_only
    conn.execute("SELECT set_config('statement_timeout', %s, false)", (str(STATEMENT_TIMEOUT_MS),))
    conn.commit()
    return conn


def fetch_candidates(
    conn: psycopg.Connection[dict[str, Any]],
    query: str,
    qvec: Vector,
    *,
    strategy: str,
    candidates: int,
) -> list[dict[str, Any]]:
    """하이브리드 후보: 벡터 순위 또는 키워드 순위가 candidates 안인 조각.

    각 행에 similarity(코사인), keyword_score(word_similarity 0~1), vector_rank, keyword_rank(1부터,
    같은 점수는 id 순)가 붙는다. 순위는 최신 커밋 조각 전체 기준이다.
    """
    return conn.execute(
        _HYBRID_SQL,
        {"strategy": strategy, "qvec": qvec, "q": query, "n": candidates},
    ).fetchall()


def rrf_fuse(rows: list[dict[str, Any]], *, candidates: int, rrf_k: int) -> list[dict[str, Any]]:
    """RRF(Reciprocal Rank Fusion)로 두 순위를 합쳐 점수 내림차순으로 돌려준다 (DB 없이 동작).

    점수 = Σ 1 / (rrf_k + rank), 순위가 candidates 밖인 쪽은 더하지 않는다.
    같은 점수는 코사인 유사도가 큰 순. 각 행에 rrf_score와
    rank_source('both' | 'vector' | 'keyword': 어느 후보 목록에 들었나)를 붙인 새 dict를 만든다.
    """
    fused: list[dict[str, Any]] = []
    for r in rows:
        in_vec = r["vector_rank"] <= candidates
        in_kw = r["keyword_rank"] <= candidates
        if not (in_vec or in_kw):
            continue
        score = (1 / (rrf_k + r["vector_rank"]) if in_vec else 0.0) + (
            1 / (rrf_k + r["keyword_rank"]) if in_kw else 0.0
        )
        source = "both" if in_vec and in_kw else ("vector" if in_vec else "keyword")
        fused.append({**r, "rrf_score": score, "rank_source": source})
    fused.sort(key=lambda r: (-r["rrf_score"], -r["similarity"]))
    return fused


def passes_floor(
    row: dict[str, Any], *, min_similarity: float | None, min_keyword_score: float | None
) -> bool:
    """하한 규칙: 주어진 하한 중 하나라도 넘으면 통과 (OR). 하한이 둘 다 없으면 통과."""
    if min_similarity is None and min_keyword_score is None:
        return True
    if min_similarity is not None and row["similarity"] >= min_similarity:
        return True
    return min_keyword_score is not None and row.get("keyword_score", 0.0) >= min_keyword_score


def search(
    query: str,
    k: int = 3,
    *,
    strategy: str = "heading",
    min_similarity: float | None = None,
    mode: str = "vector",
    min_keyword_score: float | None = None,
) -> list[dict[str, Any]]:
    """질의와 가까운 문서 조각을 최대 k개 돌려준다. 질의 임베딩 API 요청 1회.

    - mode="vector" (기본, 3단계 계약 그대로): 코사인 유사도 내림차순.
      반환 [{"source_path", "heading_path", "content", "similarity"(float, -1~1)}].
      min_similarity가 있으면 그 미만은 뺀다. min_keyword_score는 쓸 수 없다.
    - mode="hybrid": 벡터 코사인 순위와 pg_trgm word_similarity(질의, 본문) 순위를 각각
      상위 HYBRID_CANDIDATES개까지 RRF(상수 RRF_K)로 합친 순서. 반환 dict에 similarity(코사인)는
      그대로 두고 keyword_score(0~1), rrf_score, rank_source를 더한다.
      하한은 OR 규칙: similarity ≥ min_similarity 이거나 keyword_score ≥ min_keyword_score면 남긴다.
    빈 리스트일 수 있다.
    """
    q = query.strip()
    if not q:
        raise ValueError("query가 비어 있습니다")
    if not 1 <= k <= MAX_K:
        raise ValueError(f"k는 1~{MAX_K} 사이여야 합니다")
    if strategy not in STRATEGIES:
        raise ValueError(f"strategy는 {STRATEGIES} 중 하나여야 합니다")
    if mode not in MODES:
        raise ValueError(f"mode는 {MODES} 중 하나여야 합니다")
    if mode == "vector" and min_keyword_score is not None:
        raise ValueError("min_keyword_score는 mode='hybrid'에서만 쓸 수 있습니다")
    qvec = Vector(embed_query(q))
    with connect_docs() as conn:
        try:
            if mode == "vector":
                rows = conn.execute(
                    _SEARCH_SQL,
                    {"strategy": strategy, "qvec": qvec, "min_sim": min_similarity, "k": k},
                ).fetchall()
            else:
                rows = fetch_candidates(
                    conn, q, qvec, strategy=strategy, candidates=HYBRID_CANDIDATES
                )
        finally:
            conn.rollback()
    if mode == "vector":
        return [
            {
                "source_path": r["source_path"],
                "heading_path": r["heading_path"],
                "content": r["content"],
                "similarity": float(r["similarity"]),
            }
            for r in rows
        ]
    rows = [
        {**r, "similarity": float(r["similarity"]), "keyword_score": float(r["keyword_score"])}
        for r in rows
    ]
    fused = rrf_fuse(rows, candidates=HYBRID_CANDIDATES, rrf_k=RRF_K)
    kept = [
        r
        for r in fused
        if passes_floor(r, min_similarity=min_similarity, min_keyword_score=min_keyword_score)
    ]
    return [
        {
            "source_path": r["source_path"],
            "heading_path": r["heading_path"],
            "content": r["content"],
            "similarity": r["similarity"],
            "keyword_score": r["keyword_score"],
            "rrf_score": r["rrf_score"],
            "rank_source": r["rank_source"],
        }
        for r in kept[:k]
    ]
