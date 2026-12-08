"""서버 조립·프로토콜 경유 호출 테스트 (in-process MCP Client)."""

from __future__ import annotations

import json

import pytest
from mcp import Client

from steam_mcp.server import create_server, tool_module_names


def test_tool_modules_discovered() -> None:
    names = tool_module_names()
    assert "steam_mcp.tools.get_data_coverage" in names
    assert "steam_mcp.tools.search_games" in names
    assert names == sorted(names)


@pytest.mark.anyio
async def test_tools_listed_with_descriptions() -> None:
    async with Client(create_server()) as client:
        tools = {t.name: t for t in (await client.list_tools()).tools}
    # 1단계 확정 도구 5개 (design.md 4절) + 3단계 search_docs
    assert set(tools) == {
        "search_docs",
        "get_data_coverage",
        "search_games",
        "get_price_history",
        "get_review_summary",
        "get_player_counts",
    }
    for tool in tools.values():
        # 모델이 읽는 설명: 언제 쓰는지·반환 형식을 담아야 한다
        assert tool.description and "언제 쓰나" in tool.description, tool.name
        assert tool.annotations is not None and tool.annotations.read_only_hint, tool.name


@pytest.mark.anyio
async def test_structured_error_over_protocol() -> None:
    """ToolError가 is_error=True + JSON 메시지로 모델에 전달되는지 (DB 불필요)."""
    async with Client(create_server()) as client:
        result = await client.call_tool("search_games", {"query": "elden", "limit": 0})
    assert result.is_error
    text = result.content[0].text
    payload = json.loads(text[text.index("{") :])
    assert payload["error"] == "invalid_argument"


@pytest.mark.requires_db
@pytest.mark.anyio
async def test_search_games_over_protocol() -> None:
    async with Client(create_server()) as client:
        result = await client.call_tool("search_games", {"query": "ELDEN RING", "limit": 1})
    assert not result.is_error
    assert result.structured_content["games"][0]["app_id"] == 1245620
