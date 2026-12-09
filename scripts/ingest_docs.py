"""steam_analysis 문서를 분할·임베딩해 문서 DB(doc_chunks)에 적재한다.

대상: steam_analysis `docs/*.md` + `README.md`. **읽기만 한다.**
작업 트리에 커밋 안 된 수정이 있어도 기록하는 커밋 SHA와 내용이 맞도록 `git show HEAD:<path>`로
커밋된 내용을 읽는다.

같은 (strategy, commit_sha) 조각은 지우고 다시 넣는다 (한 트랜잭션). 다른 커밋의 조각은 남긴다.

사용::

    uv run python scripts/ingest_docs.py [--repo <steam_analysis 체크아웃 경로>]
        [--strategy heading|fixed|both] [--dry-run] [--schema-only]

--dry-run: 분할 결과(조각 수·길이 분포)만 출력하고 임베딩·DB 쓰기를 하지 않는다.
--schema-only: 스키마(테이블·색인·pg_trgm 확장)만 만들고 끝낸다. 임베딩 호출 없음, 기존 조각 유지.
  이미 적재한 DB에 하이브리드 검색용 trigram 색인을 추가할 때 쓴다.
"""

from __future__ import annotations

import argparse
import logging
import os
import statistics
import subprocess
import sys
from pathlib import Path

from steam_mcp.chunking import STRATEGIES, Chunk, split
from steam_mcp.config import main_checkout_dir

# 기본: 환경 변수 STEAM_ANALYSIS_REPO, 없으면 메인 체크아웃 옆 폴더 ../steam_analysis
_MAIN = main_checkout_dir() or Path.cwd()
DEFAULT_REPO = Path(os.environ.get("STEAM_ANALYSIS_REPO") or _MAIN.parent / "steam_analysis")
logger = logging.getLogger("ingest_docs")


def _git(repo: Path, *args: str) -> str:
    out = subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, encoding="utf-8"
    )
    return out.stdout


def source_files(repo: Path) -> list[str]:
    """HEAD에 있는 대상 파일 경로 (repo 기준, `/` 구분, 이름순)."""
    listed = _git(repo, "ls-tree", "-r", "--name-only", "HEAD", "--", "docs", "README.md")
    paths = [
        p
        for p in listed.splitlines()
        if p == "README.md" or (p.startswith("docs/") and p.count("/") == 1 and p.endswith(".md"))
    ]
    return sorted(paths)


def load_chunks(repo: Path, strategies: list[str]) -> tuple[str, list[Chunk]]:
    commit = _git(repo, "rev-parse", "HEAD").strip()
    dirty = _git(repo, "status", "--porcelain", "--", "docs", "README.md").strip()
    if dirty:
        logger.warning("작업 트리에 커밋 안 된 문서 수정이 있음 → HEAD 내용으로 적재:\n%s", dirty)
    chunks: list[Chunk] = []
    for path in source_files(repo):
        text = _git(repo, "show", f"HEAD:{path}")
        for strategy in strategies:
            chunks.extend(split(strategy, path, text))
    return commit, chunks


def summarize(chunks: list[Chunk], strategy: str) -> str:
    lengths = sorted(len(c.content) for c in chunks if c.strategy == strategy)
    if not lengths:
        return f"{strategy}: 0개"
    q = statistics.quantiles(lengths, n=4) if len(lengths) > 1 else [lengths[0]] * 3
    files = len({c.source_path for c in chunks if c.strategy == strategy})
    return (
        f"{strategy}: {len(lengths)}개 (파일 {files}), 길이(자) min {lengths[0]} / "
        f"p25 {q[0]:.0f} / 중앙 {statistics.median(lengths):.0f} / p75 {q[2]:.0f} / "
        f"max {lengths[-1]} / 평균 {statistics.mean(lengths):.0f} / 합계 {sum(lengths)}"
    )


def ensure_schema() -> None:
    """테이블·색인·확장을 만든다 (IF NOT EXISTS라 재실행 안전)."""
    from steam_mcp.rag import SCHEMA_SQL, connect_docs

    with connect_docs(read_only=False) as conn:
        conn.execute(SCHEMA_SQL)
        conn.commit()


def write(commit: str, chunks: list[Chunk], strategies: list[str]) -> None:
    from pgvector import Vector

    from steam_mcp.embedding import CallCounter, embed_documents, embed_model
    from steam_mcp.rag import connect_docs

    # 스키마를 먼저 만들어 DB 문제로 임베딩 호출을 버리지 않게 한다
    ensure_schema()

    logger.info("임베딩 모델 %s, 조각 %d개", embed_model(), len(chunks))
    vectors = embed_documents([c.content for c in chunks], [c.heading_path for c in chunks])
    logger.info("임베딩 API 요청 %d회, 텍스트 %d개", CallCounter.requests, CallCounter.texts)

    with connect_docs(read_only=False) as conn:
        for strategy in strategies:
            deleted = conn.execute(
                "DELETE FROM doc_chunks WHERE strategy = %s AND commit_sha = %s",
                (strategy, commit),
            ).rowcount
            logger.info("%s: 같은 커밋 기존 조각 %d개 삭제", strategy, deleted)
        with conn.cursor() as cur:
            cur.executemany(
                "INSERT INTO doc_chunks "
                "(strategy, source_path, heading_path, content, embedding, commit_sha) "
                "VALUES (%s, %s, %s, %s, %s, %s)",
                [
                    (c.strategy, c.source_path, c.heading_path, c.content, Vector(v), commit)
                    for c, v in zip(chunks, vectors, strict=True)
                ],
            )
        conn.commit()
    logger.info("적재 완료: commit %s", commit)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--repo", type=Path, default=DEFAULT_REPO)
    parser.add_argument("--strategy", choices=[*STRATEGIES, "both"], default="both")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--schema-only", action="store_true")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s", stream=sys.stderr)
    if args.schema_only:
        ensure_schema()
        logger.info("스키마 확인·생성 완료 (임베딩·적재 없음)")
        return 0

    strategies = list(STRATEGIES) if args.strategy == "both" else [args.strategy]
    commit, chunks = load_chunks(args.repo, strategies)
    print(f"steam_analysis commit {commit}")
    for s in strategies:
        print(summarize(chunks, s))
    if args.dry_run:
        return 0
    write(commit, chunks, strategies)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
