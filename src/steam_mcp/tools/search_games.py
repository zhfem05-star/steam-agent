"""도구 search_games: 게임 이름 일부로 app_id 찾기."""

from __future__ import annotations

from typing import Annotated, Any

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations
from pydantic import Field

from steam_mcp.db import fetch_all
from steam_mcp.errors import invalid_argument, no_data

MAX_LIMIT = 10
DEFAULT_LIMIT = 5
MAX_QUERY_LENGTH = 100


def escape_like(text: str) -> str:
    """LIKE/ILIKE 패턴 문자(`\\`, `%`, `_`)를 이스케이프한다. ESCAPE '\\'와 함께 쓴다."""
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


# 정렬: app_id 일치 → 이름 완전 일치 → 이름 접두 일치 → 목록에 있는 게임 → 짧은 이름 → app_id
_SQL = r"""
    SELECT app_id, name, is_listed
    FROM dim_apps
    WHERE name ILIKE '%%' || %(pattern)s || '%%' ESCAPE '\'
       OR app_id = %(app_id)s
    ORDER BY
        (app_id = %(app_id)s) DESC,
        (lower(name) = lower(%(query)s)) DESC,
        (name ILIKE %(pattern)s || '%%' ESCAPE '\') DESC,
        is_listed DESC,
        length(name),
        app_id
    LIMIT %(fetch)s
"""


def search_games(
    query: Annotated[
        str,
        Field(
            description=(
                "게임 이름의 일부 (대소문자 무시). Steam 기본 이름(대개 영어)으로. 예: 'elden ring'"
            )
        ),
    ],
    limit: Annotated[
        int, Field(description=f"최대 결과 수, 1~{MAX_LIMIT}. 기본 {DEFAULT_LIMIT}")
    ] = DEFAULT_LIMIT,
) -> dict[str, Any]:
    """게임 이름 일부로 Steam 게임을 찾아 app_id를 돌려준다.

    언제 쓰나
    - 질문에 게임 이름이 나오면 가격·리뷰·동접자 도구를 부르기 전에 먼저 호출해 app_id를 얻는다.
    - 이름은 Steam 기본 이름(대개 영어)으로 저장돼 있다. 한국어 이름("엘든 링")은 영어 공식 이름
      ("ELDEN RING")으로 바꿔 검색한다. 숫자만 넣으면 그 app_id인 게임도 함께 찾는다.
    - 결과가 여러 개면 이름이 질문과 가장 맞는 것을 고르고, 애매하면 사용자에게 확인한다.

    인자
    - query: 이름 일부 문자열, 1~100자. `%`·`_`도 글자 그대로 검색한다.
    - limit: 1~10 정수 (기본 5).

    반환
    - games: [{app_id(정수), name, is_listed(현재 Steam 목록에 있으면 true)}]
      정렬: app_id 일치 → 이름 완전 일치 → 이름이 query로 시작 → 목록에 있는 게임 → 짧은 이름
    - count: games 개수, truncated: limit보다 더 많은 결과가 있으면 true

    오류 (JSON의 error 값)
    - invalid_argument: query가 비었거나 너무 김, limit이 1~10 밖
    - no_data: 일치하는 게임 없음 (다른 표기·영어 이름으로 다시 검색)
    """
    q = query.strip()
    if not q:
        raise invalid_argument("query가 비어 있습니다. 게임 이름 일부를 넣으세요.", query=query)
    if len(q) > MAX_QUERY_LENGTH:
        raise invalid_argument(
            f"query는 {MAX_QUERY_LENGTH}자 이하여야 합니다.", length=len(q), max=MAX_QUERY_LENGTH
        )
    if not 1 <= limit <= MAX_LIMIT:
        raise invalid_argument(f"limit은 1~{MAX_LIMIT} 사이여야 합니다.", limit=limit)

    # int4 범위를 넘는 숫자는 app_id 비교에서 뺀다 (DB 오류 방지)
    app_id = int(q) if q.isascii() and q.isdigit() and int(q) <= 2_147_483_647 else None
    rows = fetch_all(
        _SQL,
        {"pattern": escape_like(q), "query": q, "app_id": app_id, "fetch": limit + 1},
    )
    if not rows:
        raise no_data(
            f"이름에 '{q}'가 들어간 게임이 없습니다. "
            "영어 공식 이름이나 더 짧은 단어로 다시 검색하세요.",
            query=q,
        )
    games = [
        {"app_id": r["app_id"], "name": r["name"], "is_listed": r["is_listed"]}
        for r in rows[:limit]
    ]
    return {"query": q, "count": len(games), "truncated": len(rows) > limit, "games": games}


def register(server: MCPServer) -> None:
    server.add_tool(
        search_games,
        annotations=ToolAnnotations(
            title="게임 검색", read_only_hint=True, idempotent_hint=True, open_world_hint=False
        ),
    )
