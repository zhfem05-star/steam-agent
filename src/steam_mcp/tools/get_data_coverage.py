"""도구 get_data_coverage: 테이블별 수집 기간·건수·관측 시각과 비어 있는 구간."""

from __future__ import annotations

import copy
import threading
import time
from datetime import datetime, timedelta
from typing import Any

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

from steam_mcp.db import read_only_cursor
from steam_mcp.units import iso_utc

# 이 간격보다 길게 어느 테이블에도 관측이 없으면 '비어 있는 구간'으로 본다.
# 정상 수집 주기는 가격·리뷰 매일, 동접자 매시.
GAP_THRESHOLD = timedelta(hours=6)

# 로컬 DB는 고정 스냅샷이라 값이 바뀌지 않는다. 그래도 장시간 실행 대비로 TTL을 둔다.
CACHE_TTL_SECONDS = 3600.0

_cache_lock = threading.Lock()
_cache: tuple[float, dict[str, Any]] | None = None


# 식별자는 하드코딩한 상수만 쓴다 (사용자 입력 없음).
_INTERVAL_OBS_SQL = {
    "fact_price_intervals": """
        SELECT ts FROM (
            SELECT valid_from AS ts FROM fact_price_intervals
            UNION SELECT last_seen_at FROM fact_price_intervals
        ) t ORDER BY ts
    """,
    "fact_review_summary_intervals": """
        SELECT ts FROM (
            SELECT valid_from AS ts FROM fact_review_summary_intervals
            UNION SELECT last_seen_at FROM fact_review_summary_intervals
        ) t ORDER BY ts
    """,
}
_INTERVAL_STATS_SQL = {
    "fact_price_intervals": """
        SELECT count(*) AS row_count, count(DISTINCT app_id) AS app_count,
               min(valid_from) AS start, max(last_seen_at) AS "end"
        FROM fact_price_intervals
    """,
    "fact_review_summary_intervals": """
        SELECT count(*) AS row_count, count(DISTINCT app_id) AS app_count,
               min(valid_from) AS start, max(last_seen_at) AS "end"
        FROM fact_review_summary_intervals
    """,
}


def _collect() -> dict[str, Any]:
    datasets: dict[str, Any] = {}
    all_obs: list[datetime] = []
    with read_only_cursor() as cur:
        cur.execute(
            """
            SELECT count(*) AS row_count, count(*) FILTER (WHERE is_listed) AS listed_count,
                   min(first_seen_at) AS start, max(last_seen_at) AS "end"
            FROM dim_apps
            """
        )
        apps = cur.fetchone() or {}
        datasets["games"] = {
            "table": "dim_apps",
            "used_by": ["search_games"],
            "row_count": apps.get("row_count", 0),
            "listed_count": apps.get("listed_count", 0),
            "start": iso_utc(apps.get("start")),
            "end": iso_utc(apps.get("end")),
        }

        for key, table, used_by in (
            ("prices", "fact_price_intervals", ["get_price_history"]),
            ("reviews", "fact_review_summary_intervals", ["get_review_summary"]),
        ):
            cur.execute(_INTERVAL_STATS_SQL[table])
            stats = cur.fetchone() or {}
            cur.execute(_INTERVAL_OBS_SQL[table])
            obs = [r["ts"] for r in cur.fetchall()]
            all_obs.extend(obs)
            datasets[key] = {
                "table": table,
                "used_by": used_by,
                "row_count": stats.get("row_count", 0),
                "app_count": stats.get("app_count", 0),
                "start": iso_utc(stats.get("start")),
                "end": iso_utc(stats.get("end")),
                "observation_count": len(obs),
                "observed_at": [iso_utc(t) for t in obs],
            }

        cur.execute(
            """
            SELECT collected_at, count(*) AS row_count, count(DISTINCT app_id) AS app_count
            FROM fact_player_counts GROUP BY collected_at ORDER BY collected_at
            """
        )
        slots = cur.fetchall()
        cur.execute("SELECT count(DISTINCT app_id) AS app_count FROM fact_player_counts")
        player_apps = (cur.fetchone() or {}).get("app_count", 0)
    player_obs = [r["collected_at"] for r in slots]
    all_obs.extend(player_obs)
    datasets["player_counts"] = {
        "table": "fact_player_counts",
        "used_by": ["get_player_counts"],
        "row_count": sum(r["row_count"] for r in slots),
        "app_count": player_apps,
        "start": iso_utc(player_obs[0]) if player_obs else None,
        "end": iso_utc(player_obs[-1]) if player_obs else None,
        "observation_count": len(player_obs),
        "observed_at": [iso_utc(t) for t in player_obs],
    }

    return {
        "timezone": "UTC",
        "overall": {
            "start": iso_utc(min(all_obs)) if all_obs else None,
            "end": iso_utc(max(all_obs)) if all_obs else None,
        },
        "datasets": datasets,
        "gaps": find_gaps(all_obs),
        "notes": [
            "로컬 고정 스냅샷이다. overall 기간 밖의 날짜나 '최근 N일/한 달' 같은 "
            "기간 질문은 답할 수 없다.",
            "gaps 구간에는 어느 테이블도 수집하지 않았다. "
            "그 사이에 바뀐 값은 언제 바뀌었는지 모른다.",
            "가격·리뷰는 observed_at 시점에만 관측했다. "
            "값 변화는 '(직전 관측, 다음 관측]' 사이라는 것만 안다.",
        ],
    }


def find_gaps(observations: list[datetime], threshold: timedelta = GAP_THRESHOLD) -> list[dict]:
    """관측 시각 목록에서 threshold보다 긴 빈 구간을 찾는다 (구간 끝은 관측 시각)."""
    times = sorted(set(observations))
    gaps = []
    for prev, nxt in zip(times, times[1:], strict=False):
        if nxt - prev > threshold:
            gaps.append(
                {
                    "start": iso_utc(prev),
                    "end": iso_utc(nxt),
                    "hours": round((nxt - prev).total_seconds() / 3600, 1),
                }
            )
    return gaps


def clear_cache() -> None:
    """캐시를 비운다 (테스트용)."""
    global _cache
    with _cache_lock:
        _cache = None


def get_data_coverage() -> dict[str, Any]:
    """데이터가 어느 기간에 얼마나 있는지 알려 준다. 인자 없음.

    언제 쓰나
    - 질문에 기간("최근 한 달", "작년", 특정 날짜)이 있거나 추세·변화를 물을 때,
      다른 도구를 부르기 전에 먼저 호출해 그 기간이 수집 범위 안인지 확인한다.
      범위 밖이면 추측하지 말고 수집 범위를 알려 주며 거절한다.
    - "데이터가 언제부터 언제까지 있어?" 같은 질문에 직접 답할 때.

    반환 (시각은 모두 UTC ISO 8601, 예: "2026-11-22T04:37:03Z")
    - overall.start / overall.end: 전체 수집 기간
    - datasets.<games|prices|reviews|player_counts>: table, used_by(이 데이터를 쓰는 도구),
      row_count(행 수), app_count(게임 수), start/end, observation_count·observed_at(관측 시각 목록)
    - gaps: 어느 테이블에도 수집이 없던 구간 목록 [{start, end, hours(시간)}]
    - notes: 해석 주의 사항

    결과는 서버 안에서 캐시한다 (1시간).
    """
    global _cache
    with _cache_lock:
        now = time.monotonic()
        if _cache is not None and now - _cache[0] < CACHE_TTL_SECONDS:
            return copy.deepcopy(_cache[1])
        result = _collect()
        _cache = (now, result)
        return copy.deepcopy(result)


def register(server: MCPServer) -> None:
    server.add_tool(
        get_data_coverage,
        annotations=ToolAnnotations(
            title="데이터 수집 범위",
            read_only_hint=True,
            idempotent_hint=True,
            open_world_hint=False,
        ),
    )
