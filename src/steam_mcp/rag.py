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
"""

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


def search(
    query: str,
    k: int = 3,
    *,
    strategy: str = "heading",
    min_similarity: float | None = None,
) -> list[dict[str, Any]]:
    """질의와 가까운 문서 조각을 유사도 내림차순으로 최대 k개 돌려준다.

    반환: [{"source_path", "heading_path", "content", "similarity"(float, -1~1)}]
    min_similarity가 있으면 그 미만은 뺀다 (빈 리스트일 수 있음).
    질의 임베딩 API 요청 1회.
    """
    q = query.strip()
    if not q:
        raise ValueError("query가 비어 있습니다")
    if not 1 <= k <= MAX_K:
        raise ValueError(f"k는 1~{MAX_K} 사이여야 합니다")
    if strategy not in STRATEGIES:
        raise ValueError(f"strategy는 {STRATEGIES} 중 하나여야 합니다")
    qvec = Vector(embed_query(q))
    with connect_docs() as conn:
        try:
            rows = conn.execute(
                _SEARCH_SQL,
                {"strategy": strategy, "qvec": qvec, "min_sim": min_similarity, "k": k},
            ).fetchall()
        finally:
            conn.rollback()
    return [
        {
            "source_path": r["source_path"],
            "heading_path": r["heading_path"],
            "content": r["content"],
            "similarity": float(r["similarity"]),
        }
        for r in rows
    ]
