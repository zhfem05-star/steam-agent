"""도구 get_player_counts: 관측 시점별 동시 접속자 수를 집계 없이 그대로."""

from __future__ import annotations

from typing import Annotated, Any

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations
from pydantic import Field

from steam_mcp.db import fetch_all
from steam_mcp.errors import invalid_argument, no_data
from steam_mcp.units import iso_utc

# 반환하는 관측 시점 상한. 로컬 스냅샷은 수집 슬롯이 3개뿐이다 (docs/evidence.md '데이터 범위').
# 더 많으면 최신 MAX_OBSERVATIONS개만 돌려주고 truncated=true.
MAX_OBSERVATIONS = 3
INT4_MAX = 2_147_483_647

# 게임 이름(dim_apps)과 최신 관측 MAX_OBSERVATIONS+1행을 한 번에 가져온다.
# 키 행 k가 항상 1행을 만들므로 게임이 없어도 결과는 비지 않는다.
# 수집 대상 여부는 fact_player_counts에 행이 있는지로만 판단한다
# (player_watchlist는 기준으로 쓰지 않는다: 아래 모듈 주석 참고).
_SQL = """
    SELECT a.name, p.collected_at, p.fetched_at, p.player_count, p.status, p.rank,
           p.peak_in_game
    FROM (SELECT %(app_id)s::int AS app_id) k
    LEFT JOIN dim_apps a ON a.app_id = k.app_id
    LEFT JOIN LATERAL (
        SELECT collected_at, fetched_at, player_count, status, rank, peak_in_game
        FROM fact_player_counts
        WHERE app_id = k.app_id
        ORDER BY collected_at DESC
        LIMIT %(fetch)s
    ) p ON true
    ORDER BY p.collected_at
"""

# no_data 안내용: 전체 수집 슬롯과 수집된 게임 수. 슬롯 목록도 상한을 둔다.
_SLOTS_SQL = """
    SELECT collected_at, count(*) AS app_count
    FROM fact_player_counts
    GROUP BY collected_at
    ORDER BY collected_at DESC
    LIMIT %(limit)s
"""
_APP_COUNT_SQL = "SELECT count(DISTINCT app_id) AS app_count FROM fact_player_counts"
MAX_SLOTS_IN_MESSAGE = 10

# player_watchlist를 수집 대상 판단에 쓰지 않는 이유 (2026-12-08 로컬 DB 확인):
# - last_player_count가 있는 게임 3,401개 중 fact_player_counts에 행이 있는 게임은 401개뿐.
#   나머지 3,000개는 일일 스캔(11-26 11:56) 값이라 시계열에 저장되지 않았다 (예: NBA 2K26).
# - is_active=true 2,107개 중 1,710개는 fact 행이 없고, fact에 있는 게임 4개는 is_active=false.
# - fact 최신 값과 last_player_count는 401개 모두 같아서 새 정보도 없다.
# 그래서 watchlist로 판단하면 '수집됨'인데 시계열이 없는 게임이 생긴다.


def get_player_counts(
    app_id: Annotated[
        int, Field(description="Steam app_id 정수 (1 이상). 모르면 search_games로 먼저 찾는다")
    ],
) -> dict[str, Any]:
    """한 게임의 동시 접속자 수(명)를 수집 시점별로 그대로 돌려준다. 집계하지 않는다.

    언제 쓰나
    - "지금/그때 동접자 몇 명이야?", "11-22와 11-26 동접자 값" 같은 질문.
      게임 이름만 알면 search_games로 app_id를 먼저 얻는다.
    - 동접자는 일부 게임(인기 상위 100 + 관리 목록, 약 400개)만 수집했다. 수집 시점도 몇 개뿐이라
      시점 목록은 get_data_coverage(datasets.player_counts.observed_at)로 확인한다.
    - 관측 사이의 추세·평균·증감률은 이 도구가 계산하지 않는다. 관측값 2~3개로 "늘었다/줄었다"를
      말할 때는 두 시점 값만 비교했다고 밝히고, 기간 추세나 평균으로 일반화하지 않는다.

    인자
    - app_id: 양의 정수 (예: 730). 최대 2147483647.

    반환 (시각은 UTC ISO 8601, 예: "2026-11-26T12:00:00Z")
    - app_id, name: 게임 이름 (dim_apps에 없으면 null)
    - observations: 관측 시점 오름차순 목록, 최대 3개 (최신 3개)
      - collected_at: 수집 슬롯 (정시). 같은 슬롯끼리 게임 간 비교에 쓴다
      - fetched_at: 실제 API 호출 시각. 슬롯과 수십 분 차이가 날 수 있다
      - player_count: 그 순간의 동시 접속자 수(명). 수집 실패·데이터 없음은 0이 아니라 null
      - status: "ok" | "not_found"(Steam에 데이터 없음) | "error"(수집 실패)
      - rank: Steam 동접 상위 100 순위 (상위 100 밖이면 null)
      - peak_in_game: Steam 차트가 준 당일 최고 동접(명). 상위 100 응답에만 있고 밖이면 null.
        '당일'의 기준 시간대는 Steam이 정하며 확인되지 않았다
    - observation_count: observations 개수, truncated: 더 오래된 관측이 있어 생략했으면 true

    한계
    - 동접자는 수집 시점의 순간 값이다. 관측 사이의 값은 모르며 보간하지 않는다.
    - 가격·리뷰 같은 구간 테이블은 변경이 관측된 시점만 알고 정확한 변경 시각은 모른다
      (바뀐 시각은 '(직전 관측, 다음 관측]' 사이). 할인과 동접자를 함께 볼 때
      시점을 맞춰 단정하지 않는다.
    - 게임마다 관측 수가 다를 수 있다 (어떤 슬롯은 상위 100만 수집했다).

    오류 (JSON의 error 값)
    - invalid_argument: app_id가 1 미만이거나 2147483647 초과
    - no_data: 없는 app_id (search_games로 다시 찾기), 또는 동접자 수집 대상이 아닌 게임
      (details.collected_slots에 수집 시점 목록. 이 게임의 동접자는 답할 수 없다고 알린다)
    """
    if not 1 <= app_id <= INT4_MAX:
        raise invalid_argument(
            f"app_id는 1~{INT4_MAX} 사이의 정수여야 합니다. 모르면 search_games로 찾으세요.",
            app_id=app_id,
        )

    rows = fetch_all(_SQL, {"app_id": app_id, "fetch": MAX_OBSERVATIONS + 1})
    name = rows[0]["name"] if rows else None
    obs_rows = [r for r in rows if r["collected_at"] is not None]

    if not obs_rows:
        if name is None:
            raise no_data(
                f"app_id {app_id}인 게임이 없습니다. search_games로 app_id를 다시 찾으세요.",
                app_id=app_id,
            )
        slots = fetch_all(_SLOTS_SQL, {"limit": MAX_SLOTS_IN_MESSAGE})
        app_count = fetch_all(_APP_COUNT_SQL)[0]["app_count"]
        slot_text = [iso_utc(s["collected_at"]) for s in reversed(slots)]
        raise no_data(
            f"'{name}'(app_id {app_id})의 동접자 기록이 없습니다. "
            f"동접자는 일부 게임만 수집됨 (전체 {app_count}개 게임). "
            f"수집 시점: {', '.join(s for s in slot_text if s)} (UTC). "
            "이 게임의 동접자 수는 답할 수 없다고 알리세요.",
            app_id=app_id,
            name=name,
            collected_app_count=app_count,
            collected_slots=slot_text,
        )

    truncated = len(obs_rows) > MAX_OBSERVATIONS
    kept = obs_rows[-MAX_OBSERVATIONS:]  # 오름차순이므로 뒤쪽이 최신
    observations = [
        {
            "collected_at": iso_utc(r["collected_at"]),
            "fetched_at": iso_utc(r["fetched_at"]),
            "player_count": r["player_count"],
            "status": r["status"],
            "rank": r["rank"],
            "peak_in_game": r["peak_in_game"],
        }
        for r in kept
    ]
    return {
        "app_id": app_id,
        "name": name,
        "unit": "명",
        "observation_count": len(observations),
        "truncated": truncated,
        "observations": observations,
    }


def register(server: MCPServer) -> None:
    server.add_tool(
        get_player_counts,
        annotations=ToolAnnotations(
            title="동접자 관측값", read_only_hint=True, idempotent_hint=True, open_world_hint=False
        ),
    )
