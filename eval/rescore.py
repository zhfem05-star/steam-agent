"""기존 트레이스 재채점 (4단계 계약 2절). 모델을 호출하지 않는다.

사용:
    uv run python -m eval.rescore --set <yaml> --trace <traces/*.jsonl>
                                  [--grader v1|v2] [--enable-docs] [--results-dir DIR]

- 트레이스 JSONL의 레코드를 `case_id`로 케이스와 짝지어 `eval.run.grade_case`로 다시 채점한다.
- 결과: `eval/results/rescore-<원 run_id>-<grader>.json` + 콘솔 요약 (eval.run과 같은 형식).
- 세트에 있지만 트레이스에 없는 케이스: skipped 유형이면 skipped, 아니면 "트레이스 없음"으로 오답.
  트레이스에만 있는 case_id는 무시하고 개수를 알린다.
- 같은 case_id 레코드가 여러 개면 마지막 것을 쓴다 (경고 출력).
- 지연·토큰·모델 호출 수는 트레이스 값을 그대로 쓴다 (원 실행의 측정값).
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml

from eval.run import (
    DEFAULT_GRADER,
    GRADERS,
    ROOT,
    CaseError,
    Grade,
    format_summary,
    grade_case,
    load_cases,
    result_row,
    skipped_types,
    summarize,
)


def load_traces(path: Path) -> tuple[dict[str, dict[str, Any]], list[str]]:
    """JSONL → (case_id별 마지막 레코드, 중복 case_id 목록). 빈 줄은 건너뛴다."""
    by_case: dict[str, dict[str, Any]] = {}
    dups: list[str] = []
    for n, line in enumerate(Path(path).read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            rec = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ValueError(f"{path}:{n}: JSON 아님 ({exc})") from exc
        cid = rec.get("case_id")
        if not cid:
            raise ValueError(f"{path}:{n}: case_id 없음")
        if cid in by_case:
            dups.append(cid)
        by_case[cid] = rec
    return by_case, dups


def rescore(
    cases: list[dict[str, Any]],
    traces: dict[str, dict[str, Any]],
    *,
    grader: str,
    enable_docs: bool = False,
) -> list[dict[str, Any]]:
    """케이스마다 트레이스를 다시 채점해 eval.run과 같은 결과 행 목록을 만든다."""
    skip = skipped_types(enable_docs)
    rows = []
    for case in cases:
        trace = traces.get(case["id"])
        if case["type"] in skip:
            grade = grade_case(case, None, enable_docs=enable_docs, grader=grader)
            trace = None
        elif trace is None:
            grade = Grade("fail", "트레이스 없음")
        else:
            grade = grade_case(case, trace, enable_docs=enable_docs, grader=grader)
        rows.append(result_row(case, trace, grade))
    return rows


def _joined(values: set[str], default: str = "?") -> str:
    return ",".join(sorted(values)) if values else default


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="python -m eval.rescore", description="기존 트레이스 재채점")
    p.add_argument("--set", dest="set_path", type=Path, required=True, help="케이스 YAML")
    p.add_argument("--trace", dest="trace_path", type=Path, required=True, help="트레이스 JSONL")
    p.add_argument("--grader", choices=GRADERS, default=DEFAULT_GRADER, help="채점기 버전")
    p.add_argument("--enable-docs", action="store_true", help="docs 유형도 채점 (기본: skipped)")
    p.add_argument("--results-dir", type=Path, default=ROOT / "eval" / "results")
    return p


def main(argv: list[str] | None = None) -> int:
    """CLI 진입점. 종료 코드: 0 정상, 1 입력 오류."""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    args = build_parser().parse_args(argv)
    try:
        meta, cases = load_cases(args.set_path)
        traces, dups = load_traces(args.trace_path)
    except (CaseError, OSError, ValueError, yaml.YAMLError) as exc:
        print(f"입력 로드 실패: {exc}", file=sys.stderr)
        return 1

    case_ids = {c["id"] for c in cases}
    extra = sorted(set(traces) - case_ids)
    if dups:
        print(f"경고: 같은 case_id 레코드 여러 개 → 마지막 것 사용: {', '.join(sorted(set(dups)))}")
    if extra:
        print(f"경고: 세트에 없는 case_id {len(extra)}개 무시: {', '.join(extra)}")

    results = rescore(cases, traces, grader=args.grader, enable_docs=args.enable_docs)
    recs = list(traces.values())
    source_run_id = _joined({r["run_id"] for r in recs if r.get("run_id")}, args.trace_path.stem)
    models = {r["model"] for r in recs if r.get("model") and not r.get("error")}
    prompts = {r["prompt_version"] for r in recs if r.get("prompt_version")}
    summary = summarize(results)
    now = datetime.now(UTC)
    header = {
        "date": now.strftime("%Y-%m-%d"),
        "set": meta.get("version", "?"),
        "model": _joined(models),
        "prompt": _joined(prompts),
        "run_id": f"{source_run_id} (rescore)",
        "grader": args.grader,
    }
    report = {
        "rescore_of": source_run_id,
        "rescored_at": now.isoformat().replace("+00:00", "Z"),
        "trace_path": str(args.trace_path),
        "set_path": str(args.set_path),
        "set_version": meta.get("version"),
        "as_of": meta.get("as_of"),
        "model": header["model"],
        "prompt_version": header["prompt"],
        "grader": args.grader,
        "enable_docs": args.enable_docs,
        "summary": summary,
        "cases": results,
    }
    args.results_dir.mkdir(parents=True, exist_ok=True)
    safe_id = source_run_id.replace(",", "+")
    result_path = args.results_dir / f"rescore-{safe_id}-{args.grader}.json"
    result_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    print(format_summary(summary, header))
    print()
    print(f"결과: {result_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
