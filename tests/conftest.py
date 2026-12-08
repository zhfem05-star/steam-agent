"""공용 fixture·마커.

- `@pytest.mark.requires_db`: 실제 로컬 분석 DB(agent_ro, 127.0.0.1:5434)가 필요한 테스트.
  접속할 수 없으면(설정 없음·컨테이너 꺼짐) 실패 대신 skip한다. 이유는 `-ra` 요약에 나온다.
- 비동기 테스트는 `@pytest.mark.anyio` (anyio pytest 플러그인, asyncio 백엔드).
"""

from __future__ import annotations

from functools import cache

import psycopg
import pytest

from steam_mcp.config import ConfigError
from steam_mcp.db import connect


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line(
        "markers", "requires_db: 로컬 분석 DB(agent_ro)가 필요. 접속 불가 시 skip"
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


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    if not any(item.get_closest_marker("requires_db") for item in items):
        return
    reason = db_unavailable_reason()
    if reason is None:
        return
    skip = pytest.mark.skip(reason=reason)
    for item in items:
        if item.get_closest_marker("requires_db"):
            item.add_marker(skip)


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"
