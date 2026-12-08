"""search_games: 정상·경계·오류 케이스 (실제 로컬 DB)."""

from __future__ import annotations

import pytest

from steam_mcp.db import fetch_all
from steam_mcp.errors import ErrorCode, SteamToolError
from steam_mcp.tools.search_games import MAX_LIMIT, MAX_QUERY_LENGTH, escape_like, search_games


def _error_code(**kwargs) -> ErrorCode:
    with pytest.raises(SteamToolError) as exc_info:
        search_games(**kwargs)
    return exc_info.value.code


# --- 순수 함수 ---


@pytest.mark.parametrize(
    ("raw", "escaped"),
    [("100%", "100\\%"), ("a_b", "a\\_b"), ("c:\\x", "c:\\\\x"), ("plain", "plain")],
)
def test_escape_like(raw: str, escaped: str) -> None:
    assert escape_like(raw) == escaped


# --- 인자 오류 (DB 조회 전에 걸러짐) ---


@pytest.mark.parametrize("query", ["", "   ", "\t\n"])
def test_empty_query_invalid(query: str) -> None:
    assert _error_code(query=query) is ErrorCode.INVALID_ARGUMENT


def test_too_long_query_invalid() -> None:
    assert _error_code(query="a" * (MAX_QUERY_LENGTH + 1)) is ErrorCode.INVALID_ARGUMENT


@pytest.mark.parametrize("limit", [0, -1, MAX_LIMIT + 1, 1000])
def test_limit_out_of_range_invalid(limit: int) -> None:
    assert _error_code(query="elden", limit=limit) is ErrorCode.INVALID_ARGUMENT


# --- 정상 ---


@pytest.mark.requires_db
def test_finds_exact_name_first_case_insensitive() -> None:
    res = search_games(query="  elden ring ")
    assert res["query"] == "elden ring"
    assert res["games"][0] == {"app_id": 1245620, "name": "ELDEN RING", "is_listed": True}
    assert res["count"] == len(res["games"])


@pytest.mark.requires_db
def test_numeric_query_matches_app_id() -> None:
    res = search_games(query="1245620", limit=1)
    assert res["games"][0]["app_id"] == 1245620


# --- 경계 ---


@pytest.mark.requires_db
def test_limit_boundaries_and_truncated() -> None:
    one = search_games(query="the", limit=1)
    assert one["count"] == 1 and one["truncated"] is True
    ten = search_games(query="the", limit=MAX_LIMIT)
    assert ten["count"] == MAX_LIMIT and ten["truncated"] is True
    few = search_games(query="ELDEN RING", limit=MAX_LIMIT)
    assert few["truncated"] is False and few["count"] < MAX_LIMIT


@pytest.mark.requires_db
def test_max_length_query_accepted() -> None:
    with pytest.raises(SteamToolError) as exc_info:
        search_games(query="q" * MAX_QUERY_LENGTH)
    assert exc_info.value.code is ErrorCode.NO_DATA  # 인자는 통과, 결과만 없음


@pytest.mark.requires_db
def test_percent_is_literal() -> None:
    """이스케이프가 없으면 '100%'가 '1000 Amps'처럼 100 뒤 아무 글자에나 맞는다."""
    res = search_games(query="100%", limit=MAX_LIMIT)
    assert res["games"]
    assert all("100%" in g["name"] for g in res["games"])


@pytest.mark.requires_db
def test_underscore_is_literal() -> None:
    res = search_games(query="_", limit=MAX_LIMIT)
    assert res["games"]
    assert all("_" in g["name"] for g in res["games"])


@pytest.mark.requires_db
def test_huge_number_does_not_overflow_app_id() -> None:
    with pytest.raises(SteamToolError) as exc_info:
        search_games(query="99999999999999999999")
    assert exc_info.value.code is ErrorCode.NO_DATA


# --- 오류 ---


@pytest.mark.requires_db
def test_no_match_returns_no_data() -> None:
    assert _error_code(query="zzqx-no-such-game-zzqx") is ErrorCode.NO_DATA


@pytest.mark.requires_db
def test_sql_injection_is_plain_text() -> None:
    assert _error_code(query="'; DROP TABLE dim_apps; --") is ErrorCode.NO_DATA
    assert fetch_all("SELECT count(*) AS n FROM dim_apps")[0]["n"] == 202_540
