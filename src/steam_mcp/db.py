"""분석 DB 연결. `agent_ro` 전용, 모든 트랜잭션은 읽기 전용.

사용법 (도구 모듈에서)::

    from steam_mcp.db import fetch_all

    rows = fetch_all("SELECT app_id, name FROM dim_apps WHERE app_id = %s", (app_id,))

- SQL 문자열에 사용자 입력을 이어 붙이지 않는다. 값은 항상 `params`로 바인딩한다.
- 결과는 dict 행(`psycopg.rows.dict_row`) 리스트.
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from typing import Any, LiteralString

import psycopg
from psycopg.rows import dict_row

from steam_mcp.config import DbSettings, get_db_settings

# role 기본값(5s)과 별개로 세션에서도 한 번 더 건다
STATEMENT_TIMEOUT_MS = 5000


def connect(settings: DbSettings | None = None) -> psycopg.Connection[dict[str, Any]]:
    """읽기 전용 세션으로 새 연결을 연다."""
    settings = settings or get_db_settings()
    conn = psycopg.connect(**settings.conninfo_kwargs(), row_factory=dict_row)  # type: ignore[arg-type]
    conn.read_only = True
    # SET은 서버 측 바인딩을 받지 않으므로 set_config 사용
    conn.execute("SELECT set_config('statement_timeout', %s, false)", (str(STATEMENT_TIMEOUT_MS),))
    conn.commit()
    return conn


@contextmanager
def read_only_cursor() -> Iterator[psycopg.Cursor[dict[str, Any]]]:
    """읽기 전용 트랜잭션 안의 커서. 끝나면 롤백하고 연결을 닫는다."""
    with connect() as conn:
        try:
            with conn.cursor() as cur:
                yield cur
        finally:
            conn.rollback()


def fetch_all(
    sql: LiteralString, params: Sequence[Any] | dict[str, Any] = ()
) -> list[dict[str, Any]]:
    """파라미터 바인딩으로 조회해 dict 행 리스트를 반환한다."""
    with read_only_cursor() as cur:
        cur.execute(sql, params)
        return cur.fetchall()
