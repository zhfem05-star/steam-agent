"""실행: `uv run python -m steam_agent "질문" [--trace traces/cli.jsonl] [--prompt v4]`.

답변과 트레이스 요약(도구 호출·토큰·지연)을 출력하고, 트레이스를 JSONL로 덧붙인다.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys
from pathlib import Path

from steam_agent.agent import DEFAULT_PROMPT
from steam_agent.runner import run_question
from steam_agent.trace import summarize

DEFAULT_TRACE = Path("traces/cli.jsonl")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="steam_agent", description="steam-agent 질문 실행")
    parser.add_argument("question", help="자연어 질문")
    parser.add_argument(
        "--prompt",
        default=DEFAULT_PROMPT,
        help=f"프롬프트 버전 (prompts/system_<v>.md, 기본 {DEFAULT_PROMPT})",
    )
    parser.add_argument("--case-id", default=None)
    parser.add_argument(
        "--trace", type=Path, default=DEFAULT_TRACE, help=f"트레이스 JSONL (기본 {DEFAULT_TRACE})"
    )
    parser.add_argument("--no-trace", action="store_true", help="트레이스 파일을 쓰지 않음")
    parser.add_argument("--log-level", default="WARNING")
    args = parser.parse_args(argv)

    # 파이프·리다이렉트일 때 Windows 기본 cp949로 써서 한국어가 깨지는 것을 막는다
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    logging.basicConfig(stream=sys.stderr, level=args.log_level.upper())

    record = asyncio.run(
        run_question(
            args.question,
            case_id=args.case_id,
            trace_path=None if args.no_trace else args.trace,
            prompt_version=args.prompt,
        )
    )
    print(record["answer"] or "(답변 없음)")
    print("\n--- trace ---")
    print(summarize(record))
    return 1 if record["error"] else 0


if __name__ == "__main__":
    sys.exit(main())
