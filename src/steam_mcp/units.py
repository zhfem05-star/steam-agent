"""단위 변환·시각 표기 유틸.

가격: `fact_price_intervals.*_price_cents`는 KR 스토어 값을 ×100 해서 저장한다
(원화에는 보조 단위가 없지만 Steam API가 최소 단위×100으로 준다).
2026-12-08 확인: ELDEN RING 6,480,000 → 64,800원, Stardew Valley 1,600,000 → 16,000원,
KR 가격 있는 구간 131,340건 모두 100의 배수 (docs/evidence.md '가격 단위').
"""

from __future__ import annotations

from datetime import UTC, datetime

CURRENCY = "KRW"
CENTS_PER_WON = 100


def cents_to_won(cents: int | None) -> int | float | None:
    """DB 센트 값을 원 단위로. 100의 배수면 int, 아니면 소수 둘째 자리 float. None은 그대로."""
    if cents is None:
        return None
    won, rest = divmod(cents, CENTS_PER_WON)
    if rest == 0:
        return won
    return round(cents / CENTS_PER_WON, 2)


def iso_utc(ts: datetime | None) -> str | None:
    """시각을 UTC ISO 8601 문자열(`2026-11-22T04:37:03Z`)로. None은 그대로."""
    if ts is None:
        return None
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=UTC)
    return ts.astimezone(UTC).isoformat().replace("+00:00", "Z")
