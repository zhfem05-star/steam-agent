"""단위 변환·오류 형식 테스트."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta, timezone

import pytest

from steam_mcp.db import fetch_all
from steam_mcp.errors import ErrorCode, SteamToolError, invalid_argument, no_data, out_of_coverage
from steam_mcp.units import cents_to_won, iso_utc


@pytest.mark.parametrize(
    ("cents", "won"),
    [(6_480_000, 64_800), (0, 0), (52_000, 520), (None, None), (12_345, 123.45)],
)
def test_cents_to_won(cents: int | None, won: int | float | None) -> None:
    assert cents_to_won(cents) == won


def test_cents_to_won_exact_is_int() -> None:
    assert isinstance(cents_to_won(1_600_000), int)


@pytest.mark.requires_db
def test_kr_prices_stored_times_100() -> None:
    """KR 가격이 ×100 저장인지 실제 값으로 확인 (evidence.md '가격 단위')."""
    rows = fetch_all(
        """
        SELECT a.name, p.final_price_cents
        FROM dim_apps a JOIN fact_price_intervals p USING (app_id)
        WHERE a.app_id = ANY(%s) AND p.country_code = 'KR' AND p.valid_to IS NULL
        ORDER BY a.app_id
        """,
        ([413150, 1245620],),
    )
    won = {r["name"]: cents_to_won(r["final_price_cents"]) for r in rows}
    # 스냅샷 시점 KR 스토어 정가 (할인 없음)
    assert won == {"Stardew Valley": 16_000, "ELDEN RING": 64_800}

    stats = fetch_all(
        """
        SELECT count(*) FILTER (WHERE has_price) AS priced,
               count(*) FILTER (WHERE original_price_cents %% 100 <> 0
                                   OR final_price_cents %% 100 <> 0) AS not_multiple_of_100
        FROM fact_price_intervals WHERE country_code = 'KR'
        """
    )[0]
    assert stats["priced"] > 0
    assert stats["not_multiple_of_100"] == 0


def test_iso_utc() -> None:
    kst = timezone(timedelta(hours=9))
    assert iso_utc(datetime(2026, 11, 22, 13, 37, 3, tzinfo=kst)) == "2026-11-22T04:37:03Z"
    assert iso_utc(datetime(2026, 11, 22, 4, 37, 3)) == "2026-11-22T04:37:03Z"  # naive는 UTC로 간주
    assert iso_utc(datetime(2026, 11, 22, tzinfo=UTC)) == "2026-11-22T00:00:00Z"
    assert iso_utc(None) is None


@pytest.mark.parametrize(
    ("factory", "code"),
    [
        (no_data, ErrorCode.NO_DATA),
        (invalid_argument, ErrorCode.INVALID_ARGUMENT),
        (out_of_coverage, ErrorCode.OUT_OF_COVERAGE),
    ],
)
def test_error_json(factory, code: ErrorCode) -> None:
    err = factory("메시지", app_id=1)
    assert isinstance(err, SteamToolError)
    assert err.code is code
    assert json.loads(str(err)) == {
        "error": code.value,
        "message": "메시지",
        "details": {"app_id": 1},
    }


def test_error_json_without_details() -> None:
    assert json.loads(str(no_data("없음"))) == {"error": "no_data", "message": "없음"}
