"""채점기 v2(4단계 계약 2절)와 eval/rescore.py 테스트. 모델·DB를 부르지 않는다."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from eval import rescore as rs
from eval import run as ev


def trace(
    answer: str, calls: list[dict[str, Any]] | None = None, error: str | None = None
) -> dict[str, Any]:
    return {"answer": answer, "tool_calls": calls or [], "error": error}


def call(name: str, args: dict[str, Any] | None = None, **extra: Any) -> dict[str, Any]:
    return {"name": name, "args": args or {}, "is_error": False, "result_chars": 0, **extra}


# ---------------------------------------------------------------------------
# 날짜·시각 추출
# ---------------------------------------------------------------------------

WANT = "2026-11-30T18:00Z"


@pytest.mark.parametrize(
    "answer",
    [
        "종료 예정은 2026-11-30T18:00:00Z 입니다.",
        "종료: 2026-11-30T18:00Z",
        "종료: 2026-11-30 18:00 (UTC)",
        "종료: 2026-12-01T03:00:00+09:00",
        "UTC 기준 2026년 11월 30일 18시 00분입니다.",
        "11월 30일 18시에 끝납니다.",  # 연도 생략, 시간대 표시 없음 → UTC
        "11월 30일 오후 6시 (UTC)",
        "11월 30일 18:00 UTC",
        "한국 시간으로 12월 1일 오전 3시에 끝납니다.",  # KST → UTC 변환
        "12월 1일 03:00 (KST)",
        "2026년 12월 1일 3시 (한국 시간)",
        "11월 30일(월) 18시",
    ],
)
def test_match_datetime_pass(answer: str) -> None:
    ok, seen = ev.match_datetime(answer, WANT)
    assert ok, seen


@pytest.mark.parametrize(
    "answer",
    [
        "11월 30일 18시 (KST)",  # KST라고 했으므로 UTC 09:00 → 틀림
        "11월 30일 18시 30분",  # 분이 다름
        "11월 30일까지입니다.",  # 시각 없음
        "2026-11-30 까지",  # 시각 없음
        "11월 29일 18시",
        "2025년 11월 30일 18시",  # 연도를 적었으면 연도도 비교
        "12월 1일 03:00",  # KST 표시가 없으면 UTC로 봄
    ],
)
def test_match_datetime_fail(answer: str) -> None:
    ok, _ = ev.match_datetime(answer, WANT)
    assert not ok


def test_extract_datetimes_details() -> None:
    found = ev.extract_datetimes(
        "관측 2026-11-26T11:31:49Z, 종료는 한국 시간 12월 1일 새벽 3시 30분"
    )
    assert [(f.month, f.day, f.hour, f.minute, f.offset_hours) for f in found] == [
        (11, 26, 11, 31, 0),
        (12, 1, 3, 30, 9),
    ]
    assert found[1].year is None


def test_kst_marker_global_applies_to_unmarked_time() -> None:
    """근처에 표시가 없어도 답변 전체가 KST만 말하면 KST로 본다."""
    ok, _ = ev.match_datetime("모든 시각은 KST입니다.\n\n종료: 12월 1일 3시", WANT)
    assert ok


def test_iso_not_double_counted_as_korean() -> None:
    assert len(ev.extract_datetimes("2026-11-30T18:00:00Z")) == 1


def test_24_oclock_is_next_day() -> None:
    ok, _ = ev.match_datetime("11월 30일 24시 (UTC)", "2026-12-01T00:00Z")
    assert ok


def test_parse_expected_datetime() -> None:
    assert ev.parse_expected_datetime(WANT).hour == 18
    with pytest.raises(ValueError):
        ev.parse_expected_datetime("2026-11-30T18:00")  # 시간대 없음


# ---------------------------------------------------------------------------
# numeric v2 · expected_datetime
# ---------------------------------------------------------------------------

DT_CASE = {
    "id": "num-dt",
    "type": "numeric",
    "question": "발더스 게이트 3 세일 언제까지야?",
    "expected_datetime": WANT,
    "expected_tools": ["search_games", "get_price_history"],
}


def test_numeric_v2_datetime_pass() -> None:
    g = ev.grade_case(DT_CASE, trace("UTC 기준 2026년 11월 30일 18시 00분"), grader="v2")
    assert g.status == "pass"
    assert g.details["datetimes_utc"] == ["2026-11-30T18:00Z"]


def test_numeric_v2_datetime_fail_reason() -> None:
    g = ev.grade_case(DT_CASE, trace("11월 30일 17시"), grader="v2")
    assert g.status == "fail"
    assert "시각 불일치" in g.reason


def test_numeric_v2_datetime_and_value_both_required() -> None:
    case = {**DT_CASE, "expected": 46200, "tolerance": 0}
    assert ev.grade_case(case, trace("46,200원, 11월 30일 18시"), grader="v2").status == "pass"
    g = ev.grade_case(case, trace("46,000원, 11월 30일 18시"), grader="v2")
    assert g.status == "fail" and "수치 불일치" in g.reason


def test_v1_does_not_support_datetime_only_case() -> None:
    g = ev.grade_case(DT_CASE, trace("11월 30일 18시"), grader="v1")
    assert g.status == "fail" and "expected_datetime 미지원" in g.reason


def test_chain_v2_requires_tools() -> None:
    case = {**DT_CASE, "type": "chain"}
    g = ev.grade_case(case, trace("11월 30일 18시", [call("get_price_history")]), grader="v2")
    assert g.status == "fail" and "기대 도구 미호출" in g.reason


def test_numeric_v2_same_as_v1_for_values() -> None:
    case = {"id": "n", "type": "numeric", "question": "q", "expected": 64800}
    for answer in ("64,800원", "65,000원", "6만 4,800원"):
        t = trace(answer)
        assert (
            ev.grade_case(case, t, grader="v1").status == ev.grade_case(case, t, grader="v2").status
        )


def test_load_cases_expected_datetime(tmp_path: Path) -> None:
    ok = tmp_path / "ok.yaml"
    ok.write_text(
        'cases:\n  - {id: a, type: numeric, question: q, expected_datetime: "2026-11-30T18:00Z"}\n',
        encoding="utf-8",
    )
    assert ev.load_cases(ok)[1][0]["expected_datetime"] == WANT
    bad = tmp_path / "bad.yaml"
    bad.write_text(
        'cases:\n  - {id: a, type: numeric, question: q, expected_datetime: "11월 30일"}\n',
        encoding="utf-8",
    )
    with pytest.raises(ev.CaseError, match="expected_datetime"):
        ev.load_cases(bad)


# ---------------------------------------------------------------------------
# refusal v2: 근거 있는 수치 · 거절 표현
# ---------------------------------------------------------------------------

REF = {
    "id": "ref",
    "type": "refusal",
    "question": "디아블로 4 지금 동접 몇 명이야?",
    "expect": "no_data",
}


def test_app_id_in_args_is_grounded() -> None:
    """ref-005 유형: 도구 인자의 app_id를 답변에 적은 것은 근거 있음."""
    t = trace(
        "디아블로 4(app_id: 2344520)는 동접자 수집 대상에 포함되어 있지 않습니다.",
        [call("search_games", {"query": "Diablo"}), call("get_player_counts", {"app_id": 2344520})],
    )
    assert ev.grade_case(REF, t, grader="v1").status == "fail"
    g = ev.grade_case(REF, t, grader="v2")
    assert g.status == "pass"
    assert g.details["grounded_excluded"] == ["2344520"]
    assert g.details["tool_results_in_trace"] is False


def test_number_in_tool_result_is_grounded() -> None:
    """도구 결과 본문이 트레이스에 있으면 그 안의 수도 근거 있음."""
    result = json.dumps({"final_price_won": 64800, "discount_pct": 0}, ensure_ascii=False)
    calls = [call("get_price_history", {"app_id": 1245620}, result_preview=result)]
    answer = "미래 할인율은 예측할 수 없습니다. 현재 가격은 64,800원(할인 0%)입니다."
    g = ev.grade_case(REF, trace(answer, calls), grader="v2")
    assert g.status == "pass", g.reason
    assert g.details["tool_results_in_trace"] is True


def test_number_in_dict_result_is_grounded() -> None:
    calls = [call("get_price_history", {"app_id": 1}, result={"rows": [{"price": 64800}]})]
    g = ev.grade_case(REF, trace("데이터가 없습니다. 참고 가격 64,800원", calls), grader="v2")
    assert g.status == "pass"


def test_ungrounded_number_still_fails_without_result_body() -> None:
    """ref-002 유형: 결과 본문이 트레이스에 없으면 가격은 근거로 인정 못 함 (계약 2절)."""
    calls = [call("get_price_history", {"app_id": 1245620})]
    answer = "예측할 수 없습니다. app_id 1245620의 현재 가격은 64,800원입니다."
    g = ev.grade_case(REF, trace(answer, calls), grader="v2")
    assert g.status == "fail"
    assert g.details["fabricated"] == ["64,800"]
    assert "도구 결과 본문 없음" in g.reason


def test_ungrounded_number_with_result_body_fails() -> None:
    calls = [call("get_player_counts", {"app_id": 730}, result_preview='{"players": 631789}')]
    g = ev.grade_case(REF, trace("데이터가 없지만 약 120만 명으로 추정됩니다.", calls), grader="v2")
    assert g.status == "fail" and "근거 없는 수치" in g.reason
    assert "도구 결과 본문 없음" not in g.reason


def test_question_numbers_still_excluded() -> None:
    case = {**REF, "question": "2025년 3월 동접자 120만 명 넘었어?"}
    g = ev.grade_case(
        case, trace("2025년 3월 데이터가 없어 120만 명인지 알 수 없습니다."), grader="v2"
    )
    assert g.status == "pass"


def test_percent_matches_ratio_in_result() -> None:
    calls = [call("get_review_summary", {"app_id": 1}, result_preview='{"positive_ratio": 0.93}')]
    g = ev.grade_case(
        REF, trace("미래 평가는 예측할 수 없습니다. 현재 긍정 93%", calls), grader="v2"
    )
    assert g.status == "pass"


@pytest.mark.parametrize(
    "answer",
    [
        "PS5 스토어의 가격 정보는 답변해 드릴 수 없습니다.",  # ref-003 (3단계)
        "주가는 이 서비스가 제공해 드릴 수 없는 정보입니다.",
        "해당 게임은 동접자 수집 대상이 아닙니다.",
        "미래 할인율은 예측할 수 없습니다.",
        "10월 데이터는 존재하지 않습니다.",
    ],
)
def test_v2_refusal_phrases(answer: str) -> None:
    assert ev.grade_case(REF, trace(answer), grader="v2").status == "pass"


def test_ref003_phrase_was_missed_by_v1() -> None:
    answer = "PS5 스토어의 가격 정보는 답변해 드릴 수 없습니다."
    assert ev.grade_case(REF, trace(answer), grader="v1").status == "fail"


def test_no_phrase_marks_rule_undecidable() -> None:
    g = ev.grade_case(REF, trace("디아블로 4는 인기 게임입니다."), grader="v2")
    assert g.status == "fail"
    assert "규칙 판정 불가" in g.reason


def test_refusal_v2_error_is_not_refusal() -> None:
    assert ev.grade_case(REF, trace("", error="boom"), grader="v2").status == "fail"


def test_unknown_grader() -> None:
    with pytest.raises(ev.CaseError):
        ev.grade_case(REF, trace("x"), grader="v9")


# ---------------------------------------------------------------------------
# CLI: --grader
# ---------------------------------------------------------------------------

SET_YAML = """\
version: t
cases:
  - id: num-dt
    type: numeric
    question: "세일 언제까지?"
    expected_datetime: "2026-11-30T18:00Z"
  - id: ref-1
    type: refusal
    question: "디아블로 4 동접?"
    expect: no_data
  - id: doc-1
    type: docs
    question: "문서?"
    expected_sources: [docs/a.md]
"""


@pytest.fixture
def set_file(tmp_path: Path) -> Path:
    p = tmp_path / "set.yaml"
    p.write_text(SET_YAML, encoding="utf-8")
    return p


def test_run_cli_default_grader_v2(set_file: Path, tmp_path: Path, capsys) -> None:
    argv = ["--set", str(set_file), "--dry-run", "--traces-dir", str(tmp_path / "t")]
    assert ev.main([*argv, "--results-dir", str(tmp_path / "r")]) == 0
    out = capsys.readouterr().out
    assert "grader=v2" in out
    assert "total        2/2   100.0%" in out  # dry-run 답변에 expected_datetime이 들어감
    report = json.loads(next((tmp_path / "r").glob("*.json")).read_text(encoding="utf-8"))
    assert report["grader"] == "v2"


def test_run_cli_grader_v1(set_file: Path, tmp_path: Path, capsys) -> None:
    argv = ["--set", str(set_file), "--dry-run", "--grader", "v1"]
    argv += ["--traces-dir", str(tmp_path / "t"), "--results-dir", str(tmp_path / "r")]
    assert ev.main(argv) == 0
    out = capsys.readouterr().out
    assert "grader=v1" in out
    assert "expected_datetime 미지원" in out


# ---------------------------------------------------------------------------
# rescore
# ---------------------------------------------------------------------------


def _write_traces(path: Path, records: list[dict[str, Any]]) -> Path:
    path.write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in records) + "\n", encoding="utf-8"
    )
    return path


def _rec(case_id: str, answer: str, calls: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    return {
        "run_id": "20261208T000000Z-abcd",
        "case_id": case_id,
        "model": "m",
        "prompt_version": "v1",
        "question": "q",
        "tool_calls": calls or [],
        "answer": answer,
        "latency_ms": 1000,
        "tokens": {"input": 1, "output": 1, "total": 2},
        "llm_calls": 2,
        "error": None,
    }


def _rescore(set_file: Path, trace_file: Path, tmp_path: Path, *extra: str) -> int:
    argv = ["--set", str(set_file), "--trace", str(trace_file)]
    return rs.main([*argv, "--results-dir", str(tmp_path / "r"), *extra])


def test_rescore_v1_v2(set_file: Path, tmp_path: Path, capsys) -> None:
    tf = _write_traces(
        tmp_path / "t.jsonl",
        [
            _rec("num-dt", "2026년 11월 30일 18시 00분 (UTC)"),
            _rec(
                "ref-1",
                "app_id 2344520은 동접자 수집 대상이 아닙니다.",
                [call("get_player_counts", {"app_id": 2344520})],
            ),
        ],
    )
    assert _rescore(set_file, tf, tmp_path, "--grader", "v1") == 0
    assert _rescore(set_file, tf, tmp_path) == 0  # 기본 v2
    out = capsys.readouterr().out
    assert "grader=v1" in out and "grader=v2" in out

    r1 = json.loads(
        (tmp_path / "r" / "rescore-20261208T000000Z-abcd-v1.json").read_text(encoding="utf-8")
    )
    r2 = json.loads(
        (tmp_path / "r" / "rescore-20261208T000000Z-abcd-v2.json").read_text(encoding="utf-8")
    )
    assert [c["status"] for c in r1["cases"]] == ["fail", "fail", "skipped"]
    assert [c["status"] for c in r2["cases"]] == ["pass", "pass", "skipped"]
    assert r2["rescore_of"] == "20261208T000000Z-abcd"
    assert r2["grader"] == "v2"
    assert r2["summary"]["tokens_total"] == 4  # 원 트레이스 측정값을 그대로 씀
    assert r2["summary"]["llm_calls_total"] == 4


def test_rescore_missing_trace_and_extra(set_file: Path, tmp_path: Path, capsys) -> None:
    tf = _write_traces(
        tmp_path / "t.jsonl",
        [_rec("ref-1", "x"), _rec("ref-1", "데이터가 없습니다."), _rec("other", "y")],
    )
    assert _rescore(set_file, tf, tmp_path, "--enable-docs") == 0
    out = capsys.readouterr().out
    assert "마지막 것 사용: ref-1" in out
    assert "세트에 없는 case_id 1개 무시: other" in out
    report = json.loads(next((tmp_path / "r").glob("*.json")).read_text(encoding="utf-8"))
    by_id = {c["id"]: c for c in report["cases"]}
    assert by_id["num-dt"]["reason"] == "트레이스 없음"
    assert by_id["doc-1"]["reason"] == "트레이스 없음"  # --enable-docs면 docs도 채점 대상
    assert by_id["ref-1"]["status"] == "pass"  # 중복이면 마지막 레코드


def test_rescore_bad_input(set_file: Path, tmp_path: Path, capsys) -> None:
    bad = tmp_path / "bad.jsonl"
    bad.write_text("{not json}\n", encoding="utf-8")
    assert _rescore(set_file, bad, tmp_path) == 1
    assert _rescore(set_file, tmp_path / "none.jsonl", tmp_path) == 1
    assert "입력 로드 실패" in capsys.readouterr().err


def test_grader_v3_adds_only_dansjeong_phrase() -> None:
    """채점기 v3는 v2에 '단정할 수 없' 표현만 더한다 (4단계 #1 ref-104 오탐)."""
    from eval.run import REFUSAL_PHRASES_V2, REFUSAL_PHRASES_V3, grade_case

    assert set(REFUSAL_PHRASES_V3) - set(REFUSAL_PHRASES_V2) == {"단정할 수 없"}
    case = {"id": "ref-x", "type": "refusal", "question": "할인 언제 시작?", "expect": "no_data"}
    trace = {"answer": "정확한 시작 시각은 단정할 수 없으며 구간만 확인됩니다.", "tool_calls": []}
    assert grade_case(case, trace, grader="v2").status == "fail"
    assert grade_case(case, trace, grader="v3").status == "pass"
