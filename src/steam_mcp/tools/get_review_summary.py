"""도구 get_review_summary: 관측 시점별 Steam 리뷰 요약과 첫·마지막 관측 사이 변화량."""

from __future__ import annotations

from typing import Annotated, Any

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations
from pydantic import Field

from steam_mcp.db import fetch_all
from steam_mcp.errors import invalid_argument, no_data
from steam_mcp.units import iso_utc

# 게임당 구간 수 상한. 스냅샷에서 실제 최대는 3 (2026-12-08 확인).
MAX_INTERVALS = 20
# app_id 컬럼은 integer(int4)
MAX_APP_ID = 2_147_483_647

# Steam 리뷰 등급 코드 → Steam 영어 평가 문구. DB에는 코드(review_score)만 있다.
# 스냅샷 전체에서 코드별 (긍정 비율, 리뷰 수) 범위가 아래 기준과 맞는 것을 확인했다 (2026-12-08).
# 0은 리뷰 10개 미만이라 등급이 없다.
REVIEW_SCORE_DESC: dict[int, str] = {
    9: "Overwhelmingly Positive",  # 95% 이상, 500개 이상
    8: "Very Positive",  # 80% 이상, 50개 이상
    7: "Positive",  # 80% 이상, 10~49개
    6: "Mostly Positive",  # 70~79%
    5: "Mixed",  # 40~69%
    4: "Mostly Negative",  # 20~39%
    3: "Negative",  # 19% 이하, 10~49개
    2: "Very Negative",  # 19% 이하, 50~499개
    1: "Overwhelmingly Negative",  # 19% 이하, 500개 이상
}

NO_REVIEWS_REASON = "리뷰가 0개라 긍정 비율이 없다."
TOO_FEW_REVIEWS_REASON = "리뷰가 10개 미만이라 Steam 평가 등급이 없다."

# 최근 구간부터 상한 + 1개. 이름은 dim_apps에 없을 수 있어 LEFT JOIN.
_INTERVALS_SQL = """
    SELECT r.valid_from, r.valid_to, r.last_seen_at,
           r.review_count, r.percent_positive, r.review_score, d.name
    FROM fact_review_summary_intervals r
    LEFT JOIN dim_apps d ON d.app_id = r.app_id
    WHERE r.app_id = %(app_id)s
    ORDER BY r.valid_from DESC
    LIMIT %(fetch)s
"""
_APP_SQL = "SELECT name FROM dim_apps WHERE app_id = %(app_id)s"


def _observation(row: dict[str, Any]) -> dict[str, Any]:
    count = row["review_count"]
    score = row["review_score"]
    obs: dict[str, Any] = {
        "first_observed_at": iso_utc(row["valid_from"]),
        "last_observed_at": iso_utc(row["last_seen_at"]),
        "review_count": count,
        "percent_positive_pct": row["percent_positive"],
        "review_score": score,
        "review_score_desc": REVIEW_SCORE_DESC.get(score) if score is not None else None,
    }
    # DB는 리뷰 0개도 percent_positive=0으로 저장한다. 0%와 구분되도록 null로 바꾼다.
    if count == 0:
        obs["percent_positive_pct"] = None
        obs["note"] = NO_REVIEWS_REASON
    elif score == 0:
        obs["note"] = TOO_FEW_REVIEWS_REASON
    return obs


def _change(first: dict[str, Any], last: dict[str, Any]) -> dict[str, Any]:
    change: dict[str, Any] = {
        "from_observed_at": first["first_observed_at"],
        "to_observed_at": last["last_observed_at"],
        "review_count_change": None,
        "percent_positive_change_pp": None,
        "review_score_changed": first["review_score"] != last["review_score"],
    }
    if first["review_count"] is not None and last["review_count"] is not None:
        change["review_count_change"] = last["review_count"] - first["review_count"]
    first_pct, last_pct = first["percent_positive_pct"], last["percent_positive_pct"]
    if first_pct is not None and last_pct is not None:
        change["percent_positive_change_pp"] = last_pct - first_pct
    elif first["review_count"] == 0 or last["review_count"] == 0:
        change["note"] = "첫 관측 또는 마지막 관측의 리뷰가 0개라 긍정 비율 변화를 계산할 수 없다."
    return change


def get_review_summary(
    app_id: Annotated[
        int,
        Field(description="Steam app_id 양의 정수. 모르면 search_games로 먼저 찾는다"),
    ],
) -> dict[str, Any]:
    """한 게임의 Steam 리뷰 요약(리뷰 수·긍정 비율·평가 등급)을 관측 시점별로 주고, 첫 관측과
    마지막 관측 사이 변화량을 함께 준다.

    언제 쓰나
    - "이 게임 평가 어때?", "리뷰 몇 개야?", "긍정 비율이 올랐어?",
      "평가 등급이 바뀌었어?" 같은 질문.
    - 게임 이름만 알면 search_games로 app_id를 먼저 얻는다. 특정 날짜·기간을 물으면
      get_data_coverage로 수집 범위를 먼저 확인한다 (관측은 2026-11-22, 2026-11-26 뿐).
    - 리뷰 본문·언어별·기간별(일별) 리뷰 수는 없다. 그런 질문에는 없다고 답한다.

    인자
    - app_id: 양의 정수 (예: 1245620).

    반환 (시각은 UTC ISO 8601, 예: "2026-11-22T04:37:03Z")
    - app_id, name(게임 이름, 없으면 null)
    - observations: 값이 같은 기간마다 한 항목, 오래된 순.
      - first_observed_at / last_observed_at: 이 값을 처음·마지막으로 관측한 시각
      - review_count: 총 리뷰 수(개). Steam 스토어의 필터된 리뷰 요약 기준
      - percent_positive_pct: 긍정 리뷰 비율(%, 0~100 정수. Steam이 정수로 준 값).
        리뷰가 0개면 null이고 note에 이유가 있다
      - review_score: Steam 평가 등급 코드 0~9 (9가 가장 좋음, 0은 리뷰 10개 미만이라 등급 없음)
      - review_score_desc: 등급 코드의 Steam 영어 문구 (예: "Very Positive"). 코드 0이면 null
      - note: (있을 때만) 값 해석 주의
    - change: 첫 관측 → 마지막 관측 변화.
      review_count_change(개), percent_positive_change_pp(%p, 정수. 비율이 정수라 1%p 미만
      변화는 0으로 보인다. 어느 한쪽 리뷰가 0개면 null), review_score_changed(true/false)
    - is_current: 마지막 관측 값이 수집 끝까지 유지됐으면 true. false면 그 뒤 스토어 응답에서
      이 게임이 사라졌다 (ended_at = 사라진 것을 처음 확인한 시각)
    - truncated: 구간이 20개를 넘어 최근 20개만 보여 줬으면 true (change도 그 20개 기준)

    한계
    - 구간 테이블은 변경이 관측된 시점만 알고 정확한 변경 시각은 모른다. 값이 바뀐 시각은
      '(앞 항목 last_observed_at, 다음 항목 first_observed_at]' 사이라는 것만 말할 수 있다.
    - 긍정·부정 리뷰 개수는 저장돼 있지 않다. 리뷰 수 × 비율로 계산한 값은 추정이라고 말한다.

    오류 (JSON의 error 값)
    - invalid_argument: app_id가 양의 정수가 아니거나 범위를 넘음
    - no_data: 없는 app_id (search_games로 다시 찾기), 또는 게임은 있지만 리뷰 요약이 수집되지 않음
    """
    if not 1 <= app_id <= MAX_APP_ID:
        raise invalid_argument(f"app_id는 1~{MAX_APP_ID} 사이 양의 정수여야 합니다.", app_id=app_id)

    rows = fetch_all(_INTERVALS_SQL, {"app_id": app_id, "fetch": MAX_INTERVALS + 1})
    if not rows:
        if fetch_all(_APP_SQL, {"app_id": app_id}):
            raise no_data("이 게임은 목록에 있지만 리뷰 요약이 수집되지 않았습니다.", app_id=app_id)
        raise no_data(
            "이 app_id의 게임이 없습니다. search_games로 게임 이름을 검색해 app_id를 확인하세요.",
            app_id=app_id,
        )

    truncated = len(rows) > MAX_INTERVALS
    rows = list(reversed(rows[:MAX_INTERVALS]))  # 오래된 순
    observations = [_observation(r) for r in rows]
    last_row = rows[-1]
    result: dict[str, Any] = {
        "app_id": app_id,
        "name": last_row["name"],
        "observation_count": len(observations),
        "truncated": truncated,
        "is_current": last_row["valid_to"] is None,
        "observations": observations,
        "change": _change(observations[0], observations[-1]),
    }
    if last_row["valid_to"] is not None:
        result["ended_at"] = iso_utc(last_row["valid_to"])
    return result


def register(server: MCPServer) -> None:
    server.add_tool(
        get_review_summary,
        annotations=ToolAnnotations(
            title="리뷰 요약", read_only_hint=True, idempotent_hint=True, open_world_hint=False
        ),
    )
