"""도구 get_price_history: 한 게임의 KR 가격·할인 구간 목록."""

from __future__ import annotations

from typing import Annotated, Any

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations
from pydantic import Field

from steam_mcp.db import fetch_all
from steam_mcp.errors import invalid_argument, no_data
from steam_mcp.units import CURRENCY, cents_to_won, iso_utc

# 현재 스냅샷은 게임당 최대 2구간 (2026-12-08 확인). 데이터가 늘어도 응답을 작게 유지하는 상한.
MAX_INTERVALS = 20
INT4_MAX = 2_147_483_647

# 최신 구간부터 MAX_INTERVALS + 1개를 가져와 잘림 여부를 판단한다.
# dim_apps에 없는 app_id도 구간이 있을 수 있어(스냅샷에 1개) LEFT JOIN으로 이름만 붙인다.
_INTERVALS_SQL = """
    SELECT p.valid_from, p.valid_to, p.last_seen_at, p.is_free, p.has_price,
           p.original_price_cents, p.final_price_cents, p.discount_pct, p.discount_end_at,
           a.name, a.is_listed
    FROM fact_price_intervals p
    LEFT JOIN dim_apps a ON a.app_id = p.app_id
    WHERE p.app_id = %(app_id)s AND p.country_code = 'KR'
    ORDER BY p.valid_from DESC
    LIMIT %(fetch)s
"""

_APP_SQL = "SELECT name, is_listed FROM dim_apps WHERE app_id = %(app_id)s"


def _price_status(is_free: bool, has_price: bool) -> str:
    if is_free:
        return "free"
    if has_price:
        return "paid"
    return "no_kr_price"


def _interval(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "valid_from": iso_utc(row["valid_from"]),
        "last_seen_at": iso_utc(row["last_seen_at"]),
        "valid_to": iso_utc(row["valid_to"]),
        "price_status": _price_status(row["is_free"], row["has_price"]),
        "original_price_won": cents_to_won(row["original_price_cents"]),
        "final_price_won": cents_to_won(row["final_price_cents"]),
        "discount_pct": row["discount_pct"],
        "discount_end_at": iso_utc(row["discount_end_at"]),
    }


def get_price_history(
    app_id: Annotated[
        int,
        Field(description="Steam app_id 양의 정수 (예: 1245620). 모르면 search_games로 먼저"),
    ],
) -> dict[str, Any]:
    """한 게임의 한국(KR) 스토어 가격·할인 구간 목록과 마지막 관측 시점의 가격을 돌려준다.

    언제 쓰나
    - "지금 얼마야?", "할인 중이야?", "할인 언제 끝나?", "정가가 얼마야?",
      "수집 기간 동안 가격이 바뀌었어?" 같은 한 게임의 가격 질문.
    - 게임 이름만 알면 search_games로 app_id를 먼저 얻는다. 기간을 묻는 질문이면
      get_data_coverage로 수집 범위를 먼저 확인한다 (수집 범위 밖 날짜의 가격은 알 수 없다).
    - "현재"는 오늘이 아니라 마지막 관측 시각(current.as_of) 기준이다.
      답할 때 그 시각을 함께 말한다.

    인자
    - app_id: 1 ~ 2147483647 정수.

    반환 (가격은 원 단위 정수, 할인율은 0~100 정수 %, 시각은 UTC ISO 8601 "2026-11-22T04:37:03Z")
    - app_id, name(게임 이름, 목록에 없으면 null), is_listed, currency("KRW")
    - current: 가장 최근 구간 기준 상태. 마지막 수집 때 이 게임 가격이 수집되지 않았으면 null
      (current_note에 이유)
      - as_of: 마지막 관측 시각
      - price_status: "paid"(유료, 가격 있음) / "free"(무료 게임) /
        "no_kr_price"(무료가 아니지만 KR 스토어 가격이 수집되지 않음. 이유는 데이터로 알 수 없다).
        free·no_kr_price이면 가격 필드는 null (0원이 아님)
      - original_price_won(정가), final_price_won(판매가 = 할인 적용가), discount_pct
      - is_discounted: 마지막 관측 시점에 할인 중이면 true (discount_pct > 0)
      - discount_end_at: Steam이 알려 준 할인 종료 예정 시각. 할인이 아니면 null
    - intervals: 가격이 같았던 구간 목록, 오래된 순. 각 항목:
      valid_from(이 값을 처음 관측한 시각), last_seen_at(이 값을 마지막으로 관측한 시각),
      valid_to(다음 값을 처음 관측한 시각, 아직 이어지는 구간이면 null),
      price_status, original_price_won, final_price_won, discount_pct, discount_end_at
    - interval_count, truncated(최근 20구간보다 오래된 구간이 더 있으면 true)

    해석 한계
    - 구간 테이블은 수집 때 변경을 관측한 시점만 안다. 정확한 가격 변경 시각은 모른다.
      값이 바뀐 시각은 "(이전 구간 last_seen_at, 다음 구간 valid_from]" 사이라는 것만 말할 수 있다.
      valid_from을 "할인 시작 시각"으로, last_seen_at을 "할인 종료 시각"으로 말하지 않는다.
    - 할인 종료는 discount_end_at(예정 시각)만 있다. 실제로 그때 끝났는지는 다음 관측이 있어야 안다.

    오류 (JSON의 error 값)
    - invalid_argument: app_id가 정수가 아니거나 1 ~ 2147483647 밖
    - no_data: 그런 app_id의 게임이 없음, 또는 게임은 있지만 가격 기록이 없음
      (search_games로 app_id를 다시 확인한다)
    """
    if isinstance(app_id, bool) or not isinstance(app_id, int):
        raise invalid_argument("app_id는 정수여야 합니다.", app_id=app_id)
    if not 1 <= app_id <= INT4_MAX:
        raise invalid_argument(f"app_id는 1 ~ {INT4_MAX} 사이 정수여야 합니다.", app_id=app_id)

    rows = fetch_all(_INTERVALS_SQL, {"app_id": app_id, "fetch": MAX_INTERVALS + 1})
    if not rows:
        apps = fetch_all(_APP_SQL, {"app_id": app_id})
        if not apps:
            raise no_data(
                "그런 app_id의 게임이 없습니다. search_games로 app_id를 확인하세요.",
                app_id=app_id,
            )
        raise no_data(
            "이 게임은 수집 기간에 가격 기록이 없습니다.",
            app_id=app_id,
            name=apps[0]["name"],
        )

    truncated = len(rows) > MAX_INTERVALS
    rows = rows[:MAX_INTERVALS]
    latest = rows[0]
    intervals = [_interval(r) for r in reversed(rows)]

    current: dict[str, Any] | None = None
    current_note: str | None = None
    if latest["valid_to"] is None:
        current = {
            "as_of": iso_utc(latest["last_seen_at"]),
            "price_status": _price_status(latest["is_free"], latest["has_price"]),
            "original_price_won": cents_to_won(latest["original_price_cents"]),
            "final_price_won": cents_to_won(latest["final_price_cents"]),
            "discount_pct": latest["discount_pct"],
            "is_discounted": latest["discount_pct"] > 0,
            "discount_end_at": iso_utc(latest["discount_end_at"]),
        }
    else:
        current_note = (
            f"마지막 가격 기록은 {iso_utc(latest['last_seen_at'])}까지이고, "
            f"{iso_utc(latest['valid_to'])} 수집 때는 가격이 수집되지 않았습니다 "
            "(목록에서 빠졌거나 판매 중단일 수 있음). 현재 가격은 모릅니다."
        )

    result: dict[str, Any] = {
        "app_id": app_id,
        "name": latest["name"],
        "is_listed": latest["is_listed"],
        "currency": CURRENCY,
        "current": current,
    }
    if current_note:
        result["current_note"] = current_note
    result.update(
        {"interval_count": len(intervals), "truncated": truncated, "intervals": intervals}
    )
    return result


def register(server: MCPServer) -> None:
    server.add_tool(
        get_price_history,
        annotations=ToolAnnotations(
            title="가격 이력", read_only_hint=True, idempotent_hint=True, open_world_hint=False
        ),
    )
