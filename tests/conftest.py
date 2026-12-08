"""공용 fixture·마커.

- `@pytest.mark.requires_db`: 실제 로컬 분석 DB(agent_ro, 127.0.0.1:5434)가 필요한 테스트.
  접속할 수 없으면(설정 없음·컨테이너 꺼짐) 실패 대신 skip한다. 이유는 `-ra` 요약에 나온다.
- `@pytest.mark.requires_docs_db`: 문서 DB(docs-db, 127.0.0.1:5436)와 적재된 doc_chunks가 필요.
  질의 임베딩도 부르므로 GOOGLE_API_KEY가 필요하다. 하나라도 없으면 skip.
- 비동기 테스트는 `@pytest.mark.anyio` (anyio pytest 플러그인, asyncio 백엔드).
"""

from __future__ import annotations

import os
from functools import cache

import psycopg
import pytest

from steam_mcp.config import ConfigError, load_env
from steam_mcp.db import connect


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line(
        "markers", "requires_db: 로컬 분석 DB(agent_ro)가 필요. 접속 불가 시 skip"
    )
    config.addinivalue_line(
        "markers", "requires_docs_db: 문서 DB·적재 조각·GOOGLE_API_KEY가 필요. 없으면 skip"
    )


@cache
def db_unavailable_reason() -> str | None:
    """DB에 접속할 수 없으면 이유(값 없이 예외 종류·요약), 되면 None."""
    try:
        with connect() as conn:
            conn.execute("SELECT 1")
    except ConfigError as exc:
        return f"DB 설정 없음: {exc}"
    except psycopg.OperationalError as exc:
        # 메시지에 비밀번호는 들어가지 않지만 길어서 첫 줄만
        first_line = str(exc).splitlines()[0] if str(exc) else type(exc).__name__
        return f"DB 접속 불가: {first_line}"
    return None


@cache
def docs_db_unavailable_reason() -> str | None:
    """문서 DB 검색을 할 수 없으면 이유, 되면 None."""
    from steam_mcp.rag import connect_docs

    try:
        with connect_docs() as conn:
            row = conn.execute(
                "SELECT count(*) AS n FROM doc_chunks WHERE strategy = 'heading'"
            ).fetchone()
    except ConfigError as exc:
        return f"문서 DB 설정 없음: {exc}"
    except psycopg.Error as exc:
        first_line = str(exc).splitlines()[0] if str(exc) else type(exc).__name__
        return f"문서 DB 사용 불가: {first_line}"
    if not row or row["n"] == 0:
        return "doc_chunks가 비어 있음 (scripts/ingest_docs.py 실행 필요)"
    load_env()
    if not (os.environ.get("GOOGLE_API_KEY") or os.environ.get("GEMINI_API_KEY")):
        return "GOOGLE_API_KEY 없음 (질의 임베딩 불가)"
    return None


_MARKER_CHECKS = {
    "requires_db": db_unavailable_reason,
    "requires_docs_db": docs_db_unavailable_reason,
}


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    for marker, check in _MARKER_CHECKS.items():
        marked = [item for item in items if item.get_closest_marker(marker)]
        if not marked:
            continue
        reason = check()
        if reason is None:
            continue
        skip = pytest.mark.skip(reason=reason)
        for item in marked:
            item.add_marker(skip)


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"
