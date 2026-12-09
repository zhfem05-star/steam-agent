"""문서 검색 평가 (3단계 계약 3절).

사용:
    uv run python -m eval.retrieval --set eval/cases_v1.yaml --strategy heading|fixed|both
        [--mode vector|hybrid]

- docs 케이스마다 `steam_mcp.rag.search(question, k=3, strategy=..., mode=...)`를 한 번 부른다
  (질의 임베딩 호출만, 전략당 docs 케이스 수만큼. LLM 생성 호출 없음).
- `--mode`: `vector`(기본, 3단계와 같음) | `hybrid`(벡터 + pg_trgm 키워드 RRF, 4단계 개선 1).
  하한은 적용하지 않는다 (순위만 비교).
- 정답: `expected_sources`의 파일(여럿이면 하나라도)이 상위 k 결과의 `source_path`에 있으면 hit.
  hit@1은 1위 결과만, hit@3은 상위 3개를 본다. 경로는 정규화해서 비교한다 (`normalize_path`).
- 결과: `eval/results/retrieval-<run_id>.json` + 콘솔 표 (evidence.md 검색 평가 표 형식).
- 전략별 조각 수는 문서 DB(`doc_chunks`)에서 센다. DB에 못 붙으면 `?`로 표시하고 평가는 계속한다.
- 모델 요청 한도 초과(429)가 나오면 중단하고 결과 파일을 남기지 않는다 (troubleshooting 24).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from collections.abc import Callable, Iterable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml

from eval.run import ROOT, CaseError, is_quota_error, load_cases, new_run_id, select_cases

STRATEGIES = ("heading", "fixed")
MODES = ("vector", "hybrid")
K = 3
SearchFn = Callable[..., list[dict[str, Any]]]
ChunkCounter = Callable[[Iterable[str]], dict[str, dict[str, Any]]]


# ---------------------------------------------------------------------------
# 판정
# ---------------------------------------------------------------------------


def normalize_path(path: str | None) -> str:
    """비교용 경로: 역슬래시 → 슬래시, 앞의 `./`·`/` 제거, 대소문자 무시.

    예: `.\\docs\\Collection_Spec.md` → `docs/collection_spec.md`
    """
    p = (path or "").strip().replace("\\", "/")
    while p.startswith("./"):
        p = p[2:]
    return p.lstrip("/").casefold()


def source_matches(source_path: str | None, expected: str) -> bool:
    """검색 결과의 source_path가 기대 파일인지.

    같은 상대 경로이거나, 절대 경로처럼 앞에 더 붙은 경우 `/기대경로`로 끝나면 같은 파일로 본다
    (`E:/side_project/steam_analysis/docs/x.md` ↔ `docs/x.md`). 파일 이름만 같은 다른 폴더의
    파일(`other/x.md`)은 다른 파일이다.
    """
    got, want = normalize_path(source_path), normalize_path(expected)
    if not got or not want:
        return False
    return got == want or got.endswith("/" + want)


def first_hit_rank(results: list[dict[str, Any]], expected: Iterable[str]) -> int | None:
    """기대 파일이 처음 나온 순위(1부터). 없으면 None."""
    wanted = list(expected)
    for rank, r in enumerate(results, 1):
        if any(source_matches(r.get("source_path"), e) for e in wanted):
            return rank
    return None


def evaluate_case(
    case: dict[str, Any], search: SearchFn, strategy: str, mode: str = "vector"
) -> dict[str, Any]:
    """케이스 하나를 검색하고 hit@1·hit@3과 상위 K개 요약을 돌려준다.

    search 예외는 error로 기록하고 miss로 센다 (429는 호출한 쪽이 중단 판단).
    """
    expected = list(case.get("expected_sources") or [])
    row: dict[str, Any] = {
        "id": case["id"],
        "question": case["question"],
        "expected_sources": expected,
        "top": [],
        "rank": None,
        "hit@1": False,
        "hit@3": False,
        "latency_ms": None,
        "error": None,
    }
    t0 = time.perf_counter()
    try:
        results = list(search(case["question"], k=K, strategy=strategy, mode=mode))
    except Exception as exc:  # 평가는 케이스 단위로 계속
        row["error"] = f"{type(exc).__name__}: {exc}"
        return row
    finally:
        row["latency_ms"] = round((time.perf_counter() - t0) * 1000)
    top = results[:K]
    row["top"] = [
        {
            "source_path": r.get("source_path"),
            "heading_path": r.get("heading_path"),
            "similarity": r.get("similarity"),
            # hybrid 결과에만 있는 키워드 점수·출처 순위 목록
            **{key: r[key] for key in ("keyword_score", "rank_source") if key in r},
        }
        for r in top
    ]
    rank = first_hit_rank(top, expected)
    row["rank"] = rank
    row["hit@1"] = rank == 1
    row["hit@3"] = rank is not None and rank <= 3
    return row


def summarize_strategy(rows: list[dict[str, Any]]) -> dict[str, Any]:
    n = len(rows)
    h1 = sum(r["hit@1"] for r in rows)
    h3 = sum(r["hit@3"] for r in rows)
    return {
        "cases": n,
        "hit@1": {"correct": h1, "total": n, "rate": h1 / n if n else None},
        "hit@3": {"correct": h3, "total": n, "rate": h3 / n if n else None},
        "errors": sum(1 for r in rows if r["error"]),
        "misses": [r["id"] for r in rows if not r["hit@3"]],
    }


class QuotaExhaustedError(RuntimeError):
    """임베딩 요청 한도 초과로 중단. 이 실행의 수치는 쓰지 않는다."""

    def __init__(self, strategy: str, case_id: str) -> None:
        super().__init__(f"임베딩 요청 한도 초과로 {strategy}/{case_id}에서 중단")
        self.strategy = strategy
        self.case_id = case_id


def run_retrieval(
    cases: list[dict[str, Any]],
    search: SearchFn,
    strategies: Iterable[str],
    *,
    mode: str = "vector",
    log: Callable[[str], None] = print,
) -> dict[str, dict[str, Any]]:
    """전략마다 docs 케이스를 평가한다. 반환: {strategy: {"summary", "cases"}}."""
    docs = [c for c in cases if c["type"] == "docs"]
    out: dict[str, dict[str, Any]] = {}
    for strategy in strategies:
        rows = []
        for idx, case in enumerate(docs, 1):
            row = evaluate_case(case, search, strategy, mode)
            if is_quota_error(row["error"]):
                log(f"[{strategy} {idx}/{len(docs)}] {case['id']:<8} 중단: 요청 한도 초과 (429)")
                raise QuotaExhaustedError(strategy, case["id"])
            rows.append(row)
            mark = "error" if row["error"] else (f"rank {row['rank']}" if row["rank"] else "miss")
            log(f"[{strategy} {idx}/{len(docs)}] {case['id']:<8} {mark}")
        out[strategy] = {"summary": summarize_strategy(rows), "cases": rows}
    return out


# ---------------------------------------------------------------------------
# 표
# ---------------------------------------------------------------------------


def _rate(x: dict[str, Any]) -> str:
    if x["rate"] is None:
        return "-"
    return f"{x['rate'] * 100:.1f}% ({x['correct']}/{x['total']})"


def _sim(x: Any) -> str:
    return f"{x:.3f}" if isinstance(x, int | float) else "-"


def format_table(
    report: dict[str, dict[str, Any]],
    chunk_counts: dict[str, dict[str, Any]],
    date: str,
    note: str,
    mode: str = "vector",
) -> str:
    """evidence.md '검색 평가 (3단계)' 표 형식 + 케이스별 상위 결과."""
    lines = [
        "| 날짜 | 분할 방식 | 조각 수 | hit@1 | hit@3 | 비고 |",
        "|---|---|---|---|---|---|",
    ]
    for strategy, data in report.items():
        s = data["summary"]
        count = chunk_counts.get(strategy, {}).get("chunks")
        label = strategy if mode == "vector" else f"{strategy} ({mode})"
        extra = [note] if note else []
        if s["errors"]:
            extra.append(f"오류 {s['errors']}건")
        lines.append(
            f"| {date} | {label} | {count if count is not None else '?'} | "
            f"{_rate(s['hit@1'])} | {_rate(s['hit@3'])} | {' · '.join(extra)} |"
        )
    for strategy, data in report.items():
        lines.append("")
        lines.append(f"[{strategy}] 케이스별 상위 {K}개 (source_path · heading_path · similarity)")
        for r in data["cases"]:
            mark = f"rank {r['rank']}" if r["rank"] else "miss"
            if r["error"]:
                mark = f"error {r['error']}"
            lines.append(f"  {r['id']:<8} {mark:<7} 기대 {', '.join(r['expected_sources'])}")
            for i, t in enumerate(r["top"], 1):
                sim = _sim(t["similarity"])
                if "keyword_score" in t:
                    sim += f" · kw {_sim(t['keyword_score'])}"
                lines.append(f"    {i}. {t['source_path']} · {t['heading_path']} · {sim}")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# 외부 의존 (rag 담당 모듈 · 문서 DB)
# ---------------------------------------------------------------------------


def load_search() -> SearchFn:
    """rag 담당이 구현하는 steam_mcp.rag.search (계약 2절)."""
    from steam_mcp.rag import search

    return search


def count_chunks(strategies: Iterable[str]) -> dict[str, dict[str, Any]]:
    """문서 DB에서 전략별 조각 수·적재 커밋을 센다. 접속 문자열은 `.env`의 DOCS_DB_URL.

    접속 문자열은 출력하지 않는다. 실패하면 빈 dict (표에는 `?`).
    """
    import psycopg
    from dotenv import load_dotenv

    load_dotenv(ROOT / ".env")
    url = os.environ.get("DOCS_DB_URL")
    if not url:
        print("조각 수: DOCS_DB_URL 없음 → '?'로 표시", file=sys.stderr)
        return {}
    try:
        with psycopg.connect(url, connect_timeout=5) as conn:
            rows = conn.execute(
                "SELECT strategy, count(*), array_agg(DISTINCT commit_sha) FROM doc_chunks"
                " WHERE strategy = ANY(%s) GROUP BY strategy",
                (list(strategies),),
            ).fetchall()
    except psycopg.Error as exc:
        first = str(exc).splitlines()[0] if str(exc) else ""
        print(f"조각 수 조회 실패: {type(exc).__name__} {first} → '?'로 표시", file=sys.stderr)
        return {}
    return {s: {"chunks": n, "commit_shas": sorted(x for x in shas if x)} for s, n, shas in rows}


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="python -m eval.retrieval", description="문서 검색 평가")
    p.add_argument("--set", dest="set_path", type=Path, required=True, help="케이스 YAML")
    p.add_argument("--strategy", choices=[*STRATEGIES, "both"], default="heading")
    p.add_argument("--mode", choices=MODES, default="vector", help="검색 방식")
    p.add_argument("--only", default=None, help="평가할 docs id, 쉼표 구분")
    p.add_argument("--note", default="", help="표 비고 칸에 넣을 말")
    p.add_argument("--results-dir", type=Path, default=ROOT / "eval" / "results")
    return p


def main(
    argv: list[str] | None = None,
    *,
    search: SearchFn | None = None,
    chunk_counter: ChunkCounter | None = None,
) -> int:
    """CLI 진입점. search·chunk_counter를 주면(테스트) 그것을 쓴다.

    종료 코드: 0 정상, 1 로드 실패, 2 한도 초과 중단.
    """
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")  # Windows 콘솔 한국어
    args = build_parser().parse_args(argv)
    try:
        meta, all_cases = load_cases(args.set_path)
        cases = select_cases(all_cases, only=args.only.split(",") if args.only else None)
    except (CaseError, OSError, yaml.YAMLError) as exc:
        print(f"케이스 로드 실패: {exc}", file=sys.stderr)
        return 1
    docs = [c for c in cases if c["type"] == "docs"]
    if not docs:
        print("docs 케이스가 없다", file=sys.stderr)
        return 1
    strategies = list(STRATEGIES) if args.strategy == "both" else [args.strategy]

    if search is None:
        from dotenv import load_dotenv

        load_dotenv(ROOT / ".env")
        try:
            search = load_search()
        except ImportError as exc:
            print(f"steam_mcp.rag.search를 불러오지 못함 (rag 병합 전?): {exc}", file=sys.stderr)
            return 1
    embed_model = os.environ.get("STEAM_AGENT_EMBED_MODEL") or "(rag 기본값)"
    print(
        f"set={meta.get('version', '?')} docs 케이스 {len(docs)}개  전략 {','.join(strategies)}"
        f"  mode {args.mode}  질의 임베딩 호출 {len(docs) * len(strategies)}회"
        f"  embed_model={embed_model}"
    )

    started = datetime.now(UTC)
    run_id = new_run_id(started)
    try:
        report = run_retrieval(docs, search, strategies, mode=args.mode)
    except QuotaExhaustedError as exc:
        print(f"\n중단: {exc}. 이 실행은 무효 (수치 기록 금지).")
        return 2
    counts = (chunk_counter or count_chunks)(strategies)

    result = {
        "run_id": run_id,
        "started_at": started.isoformat().replace("+00:00", "Z"),
        "set_path": str(args.set_path),
        "set_version": meta.get("version"),
        "k": K,
        "mode": args.mode,
        "embed_model": embed_model,
        "filters": {"only": args.only},
        "chunk_counts": counts,
        "strategies": report,
    }
    args.results_dir.mkdir(parents=True, exist_ok=True)
    path = args.results_dir / f"retrieval-{run_id}.json"
    path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")

    print()
    print(f"retrieval run {started:%Y-%m-%d}  set={meta.get('version', '?')}  run_id={run_id}")
    print(format_table(report, counts, f"{started:%Y-%m-%d}", args.note, args.mode))
    print()
    print(f"결과: {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
