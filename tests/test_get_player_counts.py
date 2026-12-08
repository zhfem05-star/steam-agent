"""get_player_counts: 정상·경계·오류 케이스 (실제 로컬 DB).

기댓값은 고정 스냅샷(2026-11-22 ~ 11-26)의 실제 값. 2026-12-08 확인 쿼리:
  SELECT p.*, a.name FROM fact_player_counts p LEFT JOIN dim_apps a USING (app_id)
  WHERE app_id IN (730, 10, 1325860, 3472040) ORDER BY app_id, collected_at;
  SELECT collected_at, count(*) FROM fact_player_counts GROUP BY 1 ORDER BY 1;  -- 100/399/401
  SELECT count(DISTINCT app_id) FROM fact_player_counts;                       -- 401
"""

from __future__ import annotations

import json

import pytest
from mcp import Client

from steam_mcp.errors import ErrorCode, SteamToolError
from steam_mcp.server import create_server
from steam_mcp.tools.get_player_counts import INT4_MAX, MAX_OBSERVATIONS, get_player_counts

SLOTS = ["2026-11-22T06:00:00Z", "2026-11-22T07:00:00Z", "2026-11-26T12:00:00Z"]


def _error(app_id: int) -> SteamToolError:
    with pytest.raises(SteamToolError) as exc_info:
        get_player_counts(app_id=app_id)
    return exc_info.value


# --- 인자 오류 (DB 조회 전에 걸러짐) ---


@pytest.mark.parametrize("app_id", [0, -1, -730, INT4_MAX + 1, 10**20])
def test_out_of_range_app_id_invalid(app_id: int) -> None:
    assert _error(app_id).code is ErrorCode.INVALID_ARGUMENT


# --- 정상 ---


@pytest.mark.requires_db
def test_top100_game_three_observations_as_is() -> None:
    """Counter-Strike 2: 세 슬롯 모두 top 100 1위. 값은 집계 없이 그대로."""
    res = get_player_counts(app_id=730)
    assert res["name"] == "Counter-Strike 2"
    assert res["unit"] == "명"
    assert res["observation_count"] == 3 and res["truncated"] is False
    assert [o["collected_at"] for o in res["observations"]] == SLOTS
    assert [o["player_count"] for o in res["observations"]] == [631789, 656040, 853140]
    first = res["observations"][0]
    assert first == {
        "collected_at": "2026-11-22T06:00:00Z",
        "fetched_at": "2026-11-22T06:38:21Z",
        "player_count": 631789,
        "status": "ok",
        "rank": 1,
        "peak_in_game": 1259590,
    }
    # 추세·평균 같은 집계 필드는 없다
    assert set(res) == {"app_id", "name", "unit", "observation_count", "truncated", "observations"}


@pytest.mark.requires_db
def test_individual_game_has_no_rank() -> None:
    """Counter-Strike(10): 개별 호출 대상. 06:00 슬롯(top 100만 수집)에는 없고 rank·peak는 null."""
    res = get_player_counts(app_id=10)
    assert res["observation_count"] == 2
    assert [o["collected_at"] for o in res["observations"]] == SLOTS[1:]
    assert [o["player_count"] for o in res["observations"]] == [6181, 7894]
    assert all(o["rank"] is None and o["peak_in_game"] is None for o in res["observations"])


# --- 경계 ---


@pytest.mark.requires_db
def test_single_observation_game_missing_from_dim_apps() -> None:
    """1325860: 11-26 top 100에만 한 번 나온 게임. dim_apps에 없어 name은 null."""
    res = get_player_counts(app_id=1325860)
    assert res["name"] is None
    assert res["observation_count"] == 1
    assert res["observations"][0]["collected_at"] == SLOTS[-1]
    assert res["observations"][0]["player_count"] == 15315


@pytest.mark.requires_db
def test_observation_cap() -> None:
    assert MAX_OBSERVATIONS == 3
    res = get_player_counts(app_id=730)
    assert len(res["observations"]) <= MAX_OBSERVATIONS


# --- 오류 ---


@pytest.mark.requires_db
def test_uncollected_game_no_data_with_slots() -> None:
    """NBA 2K26: player_watchlist에는 활성·최근 값(스캔)이 있지만 동접 시계열 행은 없다."""
    err = _error(3472040)
    assert err.code is ErrorCode.NO_DATA
    assert "동접자는 일부 게임만 수집됨" in err.message
    assert "NBA 2K26" in err.message
    for slot in SLOTS:
        assert slot in err.message
    assert err.details["collected_slots"] == SLOTS
    assert err.details["collected_app_count"] == 401


@pytest.mark.requires_db
def test_unknown_app_id_no_data() -> None:
    err = _error(999_999_999)
    assert err.code is ErrorCode.NO_DATA
    assert "search_games" in err.message


@pytest.mark.requires_db
def test_int4_max_boundary_accepted() -> None:
    """상한 값 자체는 인자 검사를 통과하고 DB에서 no_data가 된다."""
    assert _error(INT4_MAX).code is ErrorCode.NO_DATA


# --- 프로토콜 경유 ---


@pytest.mark.anyio
async def test_invalid_argument_over_protocol() -> None:
    async with Client(create_server()) as client:
        result = await client.call_tool("get_player_counts", {"app_id": 0})
    assert result.is_error
    text = result.content[0].text
    assert json.loads(text[text.index("{") :])["error"] == "invalid_argument"


@pytest.mark.requires_db
@pytest.mark.anyio
async def test_player_counts_over_protocol() -> None:
    async with Client(create_server()) as client:
        tools = {t.name: t for t in (await client.list_tools()).tools}
        result = await client.call_tool("get_player_counts", {"app_id": 730})
    desc = tools["get_player_counts"].description or ""
    assert "추세·평균" in desc and "정확한 변경 시각은 모른다" in desc
    assert not result.is_error
    assert result.structured_content["observation_count"] == 3
