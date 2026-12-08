"""get_review_summary: 정상·경계·오류 케이스 (실제 로컬 DB).

기댓값은 고정 스냅샷 값 (2026-12-08, agent_ro로 조회):
    SELECT app_id, valid_from, valid_to, last_seen_at, review_count, percent_positive, review_score
    FROM fact_review_summary_intervals WHERE app_id = %s ORDER BY valid_from;
"""

from __future__ import annotations

import json

import pytest
from mcp import Client

from steam_mcp.errors import ErrorCode, SteamToolError
from steam_mcp.server import create_server
from steam_mcp.tools.get_review_summary import (
    MAX_APP_ID,
    NO_REVIEWS_REASON,
    TOO_FEW_REVIEWS_REASON,
    get_review_summary,
)

T1 = "2026-11-22T04:37:03Z"
T2 = "2026-11-22T04:42:24Z"
T3 = "2026-11-26T11:31:49Z"


def _error_code(app_id: int) -> ErrorCode:
    with pytest.raises(SteamToolError) as exc_info:
        get_review_summary(app_id=app_id)
    return exc_info.value.code


# --- 인자 오류 (DB 조회 전에 걸러짐) ---


@pytest.mark.parametrize("app_id", [0, -1, MAX_APP_ID + 1, 10**20])
def test_invalid_app_id(app_id: int) -> None:
    assert _error_code(app_id) is ErrorCode.INVALID_ARGUMENT


@pytest.mark.anyio
async def test_non_integer_app_id_rejected_over_protocol() -> None:
    """정수가 아닌 문자열은 SDK 인자 검증에서 거부된다 (DB 불필요)."""
    async with Client(create_server()) as client:
        result = await client.call_tool("get_review_summary", {"app_id": "elden ring"})
    assert result.is_error


# --- 정상 ---


@pytest.mark.requires_db
def test_two_observations_with_change() -> None:
    """ELDEN RING: 836,480 → 838,878개, 93% 유지, Very Positive."""
    res = get_review_summary(app_id=1245620)
    assert res["name"] == "ELDEN RING"
    assert res["observation_count"] == 2 and res["truncated"] is False
    assert res["is_current"] is True and "ended_at" not in res
    first, last = res["observations"]
    assert first == {
        "first_observed_at": T1,
        "last_observed_at": T2,
        "review_count": 836_480,
        "percent_positive_pct": 93,
        "review_score": 8,
        "review_score_desc": "Very Positive",
    }
    assert last["first_observed_at"] == T3 and last["last_observed_at"] == T3
    assert last["review_count"] == 838_878
    assert res["change"] == {
        "from_observed_at": T1,
        "to_observed_at": T3,
        "review_count_change": 2_398,
        "percent_positive_change_pp": 0,
        "review_score_changed": False,
    }


@pytest.mark.requires_db
def test_percent_change_pp() -> None:
    """Slay the Spire 2: 192,773 → 207,331개, 62% → 64% (+2%p), Mixed."""
    res = get_review_summary(app_id=2868840)
    assert res["change"]["review_count_change"] == 207_331 - 192_773
    assert res["change"]["percent_positive_change_pp"] == 2
    assert res["observations"][-1]["review_score_desc"] == "Mixed"


@pytest.mark.requires_db
def test_three_observations_score_changed() -> None:
    """Hitman: Codename 47: 구간 3개, 등급 6(Mostly Positive) → 5(Mixed), 70% → 69%."""
    res = get_review_summary(app_id=6900)
    obs = res["observations"]
    assert [o["review_count"] for o in obs] == [4313, 4319, 4322]
    assert [o["first_observed_at"] for o in obs] == [T1, T2, T3]
    assert [o["review_score_desc"] for o in obs] == ["Mostly Positive", "Mixed", "Mixed"]
    assert res["change"]["percent_positive_change_pp"] == -1
    assert res["change"]["review_score_changed"] is True


@pytest.mark.requires_db
@pytest.mark.anyio
async def test_over_protocol() -> None:
    async with Client(create_server()) as client:
        result = await client.call_tool("get_review_summary", {"app_id": 1245620})
    assert not result.is_error
    assert result.structured_content["change"]["review_count_change"] == 2_398


# --- 경계 ---


@pytest.mark.requires_db
def test_zero_reviews_percent_is_null() -> None:
    """Jagged Alliance 2 Gold: 리뷰 0개 (DB에는 percent_positive=0으로 저장)."""
    res = get_review_summary(app_id=1620)
    (obs,) = res["observations"]
    assert obs["review_count"] == 0
    assert obs["percent_positive_pct"] is None
    assert obs["review_score_desc"] is None
    assert obs["note"] == NO_REVIEWS_REASON
    assert obs["first_observed_at"] == T1 and obs["last_observed_at"] == T3
    assert res["change"]["review_count_change"] == 0
    assert res["change"]["percent_positive_change_pp"] is None
    assert "note" in res["change"]


@pytest.mark.requires_db
def test_zero_to_one_review() -> None:
    """Agent Higgs 2: 0개 → 1개(100%). 첫 관측 비율이 없어 %p 변화는 null."""
    res = get_review_summary(app_id=566610)
    first, last = res["observations"]
    assert first["percent_positive_pct"] is None
    assert last["review_count"] == 1 and last["percent_positive_pct"] == 100
    assert last["note"] == TOO_FEW_REVIEWS_REASON
    assert res["change"]["review_count_change"] == 1
    assert res["change"]["percent_positive_change_pp"] is None


@pytest.mark.requires_db
def test_disappeared_from_store() -> None:
    """Final Approach: 11-22 관측 뒤 11-26 스냅샷에 없음 → is_current false."""
    res = get_review_summary(app_id=380670)
    assert res["is_current"] is False
    assert res["ended_at"] == T3
    assert res["observations"][-1]["last_observed_at"] == T2


@pytest.mark.requires_db
def test_reviews_without_game_name() -> None:
    """34330: 리뷰 요약은 있지만 dim_apps에 없음 → name null, 오류 아님."""
    res = get_review_summary(app_id=34330)
    assert res["name"] is None
    assert res["observations"][0]["review_count"] == 0


# --- 오류 ---


@pytest.mark.requires_db
def test_game_without_review_data() -> None:
    """Shattered Union(3960): dim_apps에는 있지만 리뷰 요약 없음."""
    with pytest.raises(SteamToolError) as exc_info:
        get_review_summary(app_id=3960)
    assert exc_info.value.code is ErrorCode.NO_DATA
    assert "수집되지 않았습니다" in exc_info.value.message


@pytest.mark.requires_db
@pytest.mark.parametrize("app_id", [1, MAX_APP_ID])
def test_unknown_app_id(app_id: int) -> None:
    with pytest.raises(SteamToolError) as exc_info:
        get_review_summary(app_id=app_id)
    assert exc_info.value.code is ErrorCode.NO_DATA
    assert "search_games" in exc_info.value.message
    payload = json.loads(exc_info.value.to_json())
    assert payload["details"] == {"app_id": app_id}
