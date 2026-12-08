"""get_price_history: 정상·경계·오류 케이스 (실제 로컬 DB).

기댓값은 고정 스냅샷(2026-11-22 ~ 11-26)의 실제 값이다. 2026-12-08 agent_ro로 조회:
    SELECT p.*, a.name FROM fact_price_intervals p JOIN dim_apps a USING (app_id)
    WHERE app_id IN (1700, 7340, 380670, 3400, 570) ORDER BY app_id, valid_from;
- 게임당 구간 수 최대 2 (SELECT max(n) FROM (SELECT count(*) n ... GROUP BY app_id))
- 가격 기록 없는 dim_apps 게임 880개, 예: 3960 Shattered Union
- dim_apps에 없지만 구간이 있는 app_id 1개: 34330
- 마지막 수집(11-26 11:31:49)에 구간이 이어지지 않은 게임 24개, 예: 380670 Final Approach
"""

from __future__ import annotations

import json

import pytest
from mcp import Client

from steam_mcp.errors import ErrorCode, SteamToolError
from steam_mcp.server import create_server
from steam_mcp.tools.get_price_history import INT4_MAX, MAX_INTERVALS, get_price_history

FIRST = "2026-11-22T04:37:03Z"
SECOND = "2026-11-22T04:42:24Z"
LAST = "2026-11-26T11:31:49Z"


def _error_code(app_id: object) -> ErrorCode:
    with pytest.raises(SteamToolError) as exc_info:
        get_price_history(app_id=app_id)  # type: ignore[arg-type]
    return exc_info.value.code


# --- 인자 오류 (DB 조회 전에 걸러짐) ---


@pytest.mark.parametrize("app_id", [0, -1, INT4_MAX + 1, 10**20])
def test_out_of_range_invalid(app_id: int) -> None:
    assert _error_code(app_id) is ErrorCode.INVALID_ARGUMENT


@pytest.mark.parametrize("app_id", ["1245620", 1.5, None, True])
def test_non_int_invalid(app_id: object) -> None:
    assert _error_code(app_id) is ErrorCode.INVALID_ARGUMENT


# --- 정상 ---


@pytest.mark.requires_db
def test_paid_game_single_interval() -> None:
    res = get_price_history(app_id=1245620)
    assert res["name"] == "ELDEN RING" and res["currency"] == "KRW"
    assert res["current"] == {
        "as_of": LAST,
        "price_status": "paid",
        "original_price_won": 64800,
        "final_price_won": 64800,
        "discount_pct": 0,
        "is_discounted": False,
        "discount_end_at": None,
    }
    assert res["interval_count"] == 1 and res["truncated"] is False
    assert res["intervals"][0]["valid_from"] == FIRST
    assert res["intervals"][0]["valid_to"] is None
    assert "current_note" not in res


@pytest.mark.requires_db
def test_discount_started_between_observations() -> None:
    """Arx Fatalis: 11-22 정가 5,500원 → 11-26 67% 할인 1,810원."""
    res = get_price_history(app_id=1700)
    assert res["interval_count"] == 2
    old, new = res["intervals"]  # 오래된 순
    assert old == {
        "valid_from": FIRST,
        "last_seen_at": SECOND,
        "valid_to": LAST,
        "price_status": "paid",
        "original_price_won": 5500,
        "final_price_won": 5500,
        "discount_pct": 0,
        "discount_end_at": None,
    }
    assert new["valid_from"] == LAST and new["valid_to"] is None
    assert new["final_price_won"] == 1810 and new["discount_pct"] == 67
    cur = res["current"]
    assert cur["is_discounted"] is True
    assert cur["original_price_won"] == 5500 and cur["final_price_won"] == 1810
    assert cur["discount_end_at"] == "2026-11-30T18:00:00Z"


@pytest.mark.requires_db
def test_discount_ended_between_observations() -> None:
    """Azada: 11-22 65% 할인(종료 예정 11-25 18:00) → 11-26 정가 10,500원."""
    res = get_price_history(app_id=7340)
    old, new = res["intervals"]
    assert old["discount_pct"] == 65 and old["final_price_won"] == 3670
    assert old["discount_end_at"] == "2026-11-25T18:00:00Z"
    assert new["discount_pct"] == 0 and new["discount_end_at"] is None
    assert res["current"]["is_discounted"] is False
    assert res["current"]["final_price_won"] == 10500


@pytest.mark.requires_db
def test_free_game_prices_are_null_not_zero() -> None:
    res = get_price_history(app_id=570)  # Dota 2
    cur = res["current"]
    assert cur["price_status"] == "free"
    assert cur["original_price_won"] is None and cur["final_price_won"] is None
    assert cur["is_discounted"] is False


@pytest.mark.requires_db
def test_no_kr_price_game() -> None:
    res = get_price_history(app_id=3400)  # Hammer Heads Deluxe: 무료 아님, KR 가격 없음
    cur = res["current"]
    assert cur["price_status"] == "no_kr_price"
    assert cur["original_price_won"] is None and cur["final_price_won"] is None


# --- 경계 ---


@pytest.mark.requires_db
def test_not_observed_at_last_snapshot_has_no_current() -> None:
    """Final Approach: 11-22 구간이 11-26에 닫혔지만 다음 구간이 없다 → 현재 가격 모름."""
    res = get_price_history(app_id=380670)
    assert res["current"] is None
    assert LAST in res["current_note"]
    assert res["is_listed"] is False
    assert res["intervals"][0]["final_price_won"] == 15500
    assert res["intervals"][0]["valid_to"] == LAST


@pytest.mark.requires_db
def test_interval_without_dim_apps_row() -> None:
    res = get_price_history(app_id=34330)
    assert res["name"] is None and res["is_listed"] is None
    assert res["interval_count"] >= 1


@pytest.mark.requires_db
def test_interval_count_under_cap() -> None:
    # 스냅샷 최대 2구간이라 상한(MAX_INTERVALS)에는 걸리지 않는다
    res = get_price_history(app_id=1700)
    assert res["interval_count"] <= MAX_INTERVALS and res["truncated"] is False


@pytest.mark.requires_db
def test_max_int4_is_valid_but_no_data() -> None:
    assert _error_code(INT4_MAX) is ErrorCode.NO_DATA


# --- 오류 ---


@pytest.mark.requires_db
def test_unknown_app_id_no_data() -> None:
    with pytest.raises(SteamToolError) as exc_info:
        get_price_history(app_id=999_999_999)
    assert exc_info.value.code is ErrorCode.NO_DATA
    assert "search_games" in exc_info.value.message


@pytest.mark.requires_db
def test_game_without_price_rows_no_data() -> None:
    with pytest.raises(SteamToolError) as exc_info:
        get_price_history(app_id=3960)
    assert exc_info.value.code is ErrorCode.NO_DATA
    assert exc_info.value.details["name"] == "Shattered Union"


# --- 프로토콜 경유 ---


@pytest.mark.anyio
async def test_listed_with_description() -> None:
    async with Client(create_server()) as client:
        tools = {t.name: t for t in (await client.list_tools()).tools}
    desc = tools["get_price_history"].description
    assert "언제 쓰나" in desc and "정확한 가격 변경 시각은 모른다" in desc


@pytest.mark.anyio
async def test_invalid_argument_over_protocol() -> None:
    async with Client(create_server()) as client:
        result = await client.call_tool("get_price_history", {"app_id": -5})
    assert result.is_error
    text = result.content[0].text
    assert json.loads(text[text.index("{") :])["error"] == "invalid_argument"


@pytest.mark.requires_db
@pytest.mark.anyio
async def test_price_history_over_protocol() -> None:
    async with Client(create_server()) as client:
        result = await client.call_tool("get_price_history", {"app_id": 1700})
    assert not result.is_error
    assert result.structured_content["current"]["discount_pct"] == 67
