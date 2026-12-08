"""get_data_coverage: 정상(스냅샷 값과 일치)·경계(간격 기준)·캐시."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from steam_mcp.tools import get_data_coverage as mod


@pytest.fixture(autouse=True)
def _fresh_cache():
    mod.clear_cache()
    yield
    mod.clear_cache()


def _t(day: int, hour: int, minute: int = 0) -> datetime:
    return datetime(2026, 11, day, hour, minute, tzinfo=UTC)


@pytest.mark.requires_db
def test_coverage_matches_snapshot() -> None:
    """0단계 evidence.md '데이터 범위'의 값과 같아야 한다 (고정 스냅샷)."""
    cov = mod.get_data_coverage()
    ds = cov["datasets"]
    assert ds["games"]["row_count"] == 202_540
    assert ds["games"]["listed_count"] == 202_517
    assert ds["prices"]["row_count"] == 213_996
    assert ds["reviews"]["row_count"] == 223_895
    assert ds["player_counts"]["row_count"] == 900
    assert ds["player_counts"]["app_count"] == 401
    assert ds["player_counts"]["observed_at"] == [
        "2026-11-22T06:00:00Z",
        "2026-11-22T07:00:00Z",
        "2026-11-26T12:00:00Z",
    ]
    assert cov["overall"] == {"start": "2026-11-22T04:37:03Z", "end": "2026-11-26T12:00:00Z"}


@pytest.mark.requires_db
def test_coverage_reports_empty_gap() -> None:
    gaps = mod.get_data_coverage()["gaps"]
    assert gaps == [
        {"start": "2026-11-22T07:00:00Z", "end": "2026-11-26T11:31:49Z", "hours": 100.5}
    ]


@pytest.mark.requires_db
def test_coverage_is_cached(monkeypatch: pytest.MonkeyPatch) -> None:
    first = mod.get_data_coverage()
    calls = 0

    def fail_collect():
        nonlocal calls
        calls += 1
        raise AssertionError("캐시가 있으면 DB를 다시 조회하지 않아야 함")

    monkeypatch.setattr(mod, "_collect", fail_collect)
    first["datasets"].clear()  # 반환값을 바꿔도 캐시는 그대로여야 함
    second = mod.get_data_coverage()
    assert calls == 0
    assert second["datasets"]["prices"]["row_count"] == 213_996


def test_cache_expires(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = 0

    def fake_collect():
        nonlocal calls
        calls += 1
        return {"n": calls}

    clock = iter([0.0, 10.0, mod.CACHE_TTL_SECONDS + 1])
    monkeypatch.setattr(mod, "_collect", fake_collect)
    monkeypatch.setattr(mod.time, "monotonic", lambda: next(clock))
    assert mod.get_data_coverage() == {"n": 1}
    assert mod.get_data_coverage() == {"n": 1}
    assert mod.get_data_coverage() == {"n": 2}


def test_find_gaps_threshold_boundary() -> None:
    th = mod.GAP_THRESHOLD
    obs = [_t(22, 0), _t(22, 0) + th, _t(22, 0) + th + th + timedelta(seconds=1)]
    gaps = mod.find_gaps(obs)
    # 정확히 threshold인 간격은 빈 구간이 아니고, 1초라도 넘으면 빈 구간
    assert gaps == [
        {"start": "2026-11-22T06:00:00Z", "end": "2026-11-22T12:00:01Z", "hours": 6.0},
    ]


def test_find_gaps_empty_and_unsorted() -> None:
    assert mod.find_gaps([]) == []
    assert mod.find_gaps([_t(22, 1)]) == []
    gaps = mod.find_gaps([_t(26, 11, 31), _t(22, 7), _t(22, 6), _t(22, 7)])
    assert [g["start"] for g in gaps] == ["2026-11-22T07:00:00Z"]
