"""하이브리드 검색 매개변수 비교 (eval/hybrid_tuning.yaml, 평가 세트와 겹치지 않는 질의).

1) 질의마다 임베딩 1회 + 문서 DB에서 최신 heading 조각 전체의 코사인·키워드 점수·순위를 받아
   --cache JSON에 저장한다 (조각 본문은 저장하지 않음). 캐시가 있으면 임베딩을 다시 부르지 않는다.
2) 캐시만으로 vector vs hybrid(RRF 상수 × 후보 수) 순위와 하한 규칙을 계산해 표로 출력한다.
   융합은 steam_mcp.rag.rrf_fuse·passes_floor를 그대로 쓴다 (실제 검색과 같은 계산).

사용::

    uv run python scripts/tune_hybrid.py --cache <scratch>/hybrid-cache.json [--refresh]
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

import yaml

from steam_mcp.rag import HYBRID_CANDIDATES, RRF_K, passes_floor, rrf_fuse

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SET = ROOT / "eval" / "hybrid_tuning.yaml"
RRF_KS = (10, 30, 60)
CANDIDATES = (5, 10, 20, 40)
KS = (1, 3, 5)


def collect(queries: list[dict[str, Any]]) -> dict[str, Any]:
    from pgvector import Vector

    from steam_mcp.embedding import CallCounter, embed_query
    from steam_mcp.rag import connect_docs, fetch_candidates

    out: dict[str, Any] = {}
    with connect_docs() as conn:
        for q in queries:
            qvec = Vector(embed_query(q["question"]))
            rows = fetch_candidates(conn, q["question"], qvec, strategy="heading", candidates=10**6)
            conn.rollback()
            out[q["id"]] = [
                {
                    "id": r["id"],
                    "source_path": r["source_path"],
                    "heading_path": r["heading_path"],
                    "similarity": float(r["similarity"]),
                    "keyword_score": float(r["keyword_score"]),
                    "vector_rank": r["vector_rank"],
                    "keyword_rank": r["keyword_rank"],
                }
                for r in rows
            ]
    print(f"임베딩 API 요청 {CallCounter.requests}회", file=sys.stderr)
    return out


def vector_order(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(rows, key=lambda r: r["vector_rank"])


def chunk_rank(order: list[dict[str, Any]], heading: str) -> int | None:
    for i, r in enumerate(order, 1):
        if heading in r["heading_path"]:
            return i
    return None


def file_rank(order: list[dict[str, Any]], sources: list[str]) -> int | None:
    for i, r in enumerate(order, 1):
        if r["source_path"] in sources:
            return i
    return None


def hits(ranks: list[int | None]) -> str:
    return " / ".join(f"{sum(1 for r in ranks if r is not None and r <= k)}" for k in KS)


def main(argv: list[str] | None = None) -> int:
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
    p = argparse.ArgumentParser()
    p.add_argument("--set", type=Path, default=DEFAULT_SET)
    p.add_argument("--cache", type=Path, required=True)
    p.add_argument("--refresh", action="store_true")
    p.add_argument("--min-sim", type=float, default=0.60)
    p.add_argument("--min-kw", type=float, nargs="*", default=[0.3, 0.35, 0.4, 0.45, 0.5])
    args = p.parse_args(argv)

    spec = yaml.safe_load(args.set.read_text(encoding="utf-8"))
    inside, outside = spec["inside"], spec["outside"]
    if args.refresh or not args.cache.exists():
        args.cache.write_text(
            json.dumps(collect(inside + outside), ensure_ascii=False), encoding="utf-8"
        )
    data = json.loads(args.cache.read_text(encoding="utf-8"))
    n_inside = len(inside)

    for q in inside:
        if chunk_rank(vector_order(data[q["id"]]), q["expected_heading"]) is None:
            print(f"경고: {q['id']} 정답 조각 없음 ({q['expected_heading']})")

    print(f"## 문서 안 질의 {n_inside}개: 정답 조각 / 정답 파일 hit@1·3·5")
    print("| 방식 | 후보 N | RRF k | 조각 hit@1/3/5 | 파일 hit@1/3/5 |")
    print("|---|---|---|---|---|")
    vec_c = [chunk_rank(vector_order(data[q["id"]]), q["expected_heading"]) for q in inside]
    vec_f = [file_rank(vector_order(data[q["id"]]), q["expected_sources"]) for q in inside]
    print(f"| vector | - | - | {hits(vec_c)} | {hits(vec_f)} |")
    for n in CANDIDATES:
        for rk in RRF_KS:
            orders = {q["id"]: rrf_fuse(data[q["id"]], candidates=n, rrf_k=rk) for q in inside}
            c = [chunk_rank(orders[q["id"]], q["expected_heading"]) for q in inside]
            f = [file_rank(orders[q["id"]], q["expected_sources"]) for q in inside]
            print(f"| hybrid | {n} | {rk} | {hits(c)} | {hits(f)} |")

    print(
        f"\n## 질의별 정답 조각 순위 (vector · 키워드 단독 · hybrid "
        f"N={HYBRID_CANDIDATES},k={RRF_K})"
    )
    print("| id | vector 순위 | 키워드 순위 | hybrid 순위 | 정답 조각 코사인 | 정답 조각 키워드 |")
    print("|---|---|---|---|---|---|")
    for q in inside:
        rows = data[q["id"]]
        tgt = [r for r in rows if q["expected_heading"] in r["heading_path"]]
        best = min(tgt, key=lambda r: r["vector_rank"]) if tgt else None
        kbest = min(tgt, key=lambda r: r["keyword_rank"]) if tgt else None
        fused = rrf_fuse(rows, candidates=HYBRID_CANDIDATES, rrf_k=RRF_K)
        h = chunk_rank(fused, q["expected_heading"])
        print(
            f"| {q['id']} | {best['vector_rank'] if best else '-'} | "
            f"{kbest['keyword_rank'] if kbest else '-'} | {h} | "
            f"{best['similarity']:.3f} | {kbest['keyword_score']:.3f} |"
        )

    print("\n## 점수 분포 (top-1 코사인, 최대 키워드 점수)")
    print("| id | 구분 | top-1 코사인 | 최대 키워드 |")
    print("|---|---|---|---|")
    for q in inside + outside:
        rows = data[q["id"]]
        kind = "안" if q in inside else "밖"
        top_sim = max(r["similarity"] for r in rows)
        top_kw = max(r["keyword_score"] for r in rows)
        print(f"| {q['id']} | {kind} | {top_sim:.3f} | {top_kw:.3f} |")

    print(
        f"\n## 하한 규칙 (hybrid N={HYBRID_CANDIDATES},k={RRF_K}, 상위 3개 중 통과 행이 있나),"
        f" 코사인 하한 {args.min_sim}"
    )
    print("| 키워드 하한 | 문서 안 통과(정답 조각 통과) | 문서 밖 걸러짐 |")
    print("|---|---|---|")
    for mk in [None, *args.min_kw]:
        ok_in = ok_tgt = blocked = 0
        for q in inside + outside:
            fused = rrf_fuse(data[q["id"]], candidates=HYBRID_CANDIDATES, rrf_k=RRF_K)
            kept = [
                r
                for r in fused
                if passes_floor(r, min_similarity=args.min_sim, min_keyword_score=mk)
            ][:3]
            if q in inside:
                ok_in += bool(kept)
                ok_tgt += any(q["expected_heading"] in r["heading_path"] for r in kept)
            else:
                blocked += not kept
        print(
            f"| {mk if mk is not None else '없음'} | {ok_in}/{n_inside} ({ok_tgt}) | "
            f"{blocked}/{len(outside)} |"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
