"""질문 하나 실행 → TraceRecord (docs/notes/stage2-contracts.md 1·2절).

질문마다 새 에이전트·새 세션·새 MCP 연결을 쓴다 (대화 이력 없음, 실행 간 상태 공유 없음).
예외가 나도 TraceRecord를 돌려주고 `error`에 이유를 적는다.

확인한 API (google-adk 2.16.0 설치 소스)
- `google.adk.apps.App(name, root_agent, plugins)` — Runner의 `plugins=` 인자는 deprecated
- `google.adk.runners.Runner(app=..., session_service=...)`, `run_async(user_id, session_id,
  new_message)`, `close()` (에이전트의 도구 세트 → MCP 서버 프로세스까지 정리)
- `InMemorySessionService.create_session(app_name, user_id)`
- `Event.is_final_response()`, `Part.thought`
"""

from __future__ import annotations

import asyncio
import os
import time
from pathlib import Path
from typing import Any

from google.adk.apps import App
from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.genai import types

from steam_agent.agent import AGENT_NAME, build_agent
from steam_agent.config import get_model
from steam_agent.trace import TraceCollector, append_jsonl, make_run_id, utc_now_iso

USER_ID = "eval"
DEFAULT_TIMEOUT_S = 180.0
SECRET_ENV_VARS = ("GOOGLE_API_KEY", "GEMINI_API_KEY", "ANALYTICS_DB_PASSWORD")


def scrub_secrets(text: str) -> str:
    """오류 메시지에 비밀 값이 섞여 있으면 가린다."""
    for name in SECRET_ENV_VARS:
        value = os.environ.get(name)
        if value and len(value) >= 4:
            text = text.replace(value, f"<{name}>")
    return text


def final_text(content: types.Content | None) -> str:
    """최종 응답 내용에서 생각(thought) 부분을 뺀 텍스트."""
    if content is None or not content.parts:
        return ""
    return "".join(p.text for p in content.parts if p.text and not p.thought)


async def _run(question: str, prompt_version: str, collector: TraceCollector) -> str:
    agent = build_agent(prompt_version)
    app = App(name=AGENT_NAME, root_agent=agent, plugins=[collector])
    session_service = InMemorySessionService()
    runner = Runner(app=app, session_service=session_service)
    answer_parts: list[str] = []
    try:
        session = await session_service.create_session(app_name=AGENT_NAME, user_id=USER_ID)
        message = types.Content(role="user", parts=[types.Part(text=question)])
        async for event in runner.run_async(
            user_id=USER_ID, session_id=session.id, new_message=message
        ):
            if event.is_final_response():
                text = final_text(event.content)
                if text:
                    answer_parts.append(text)
                if event.error_code:
                    raise RuntimeError(f"model error {event.error_code}: {event.error_message}")
    finally:
        await runner.close()
    return "\n".join(answer_parts)


async def run_question(
    question: str,
    *,
    case_id: str | None = None,
    trace_path: Path | None = None,
    prompt_version: str = "v1",
    run_id: str | None = None,
    timeout_s: float | None = DEFAULT_TIMEOUT_S,
) -> dict[str, Any]:
    """질문 하나를 새 세션으로 실행하고 TraceRecord(dict)를 돌려준다.

    - `trace_path`가 주어지면 레코드 한 줄을 JSONL로 덧붙인다.
    - `run_id`: 평가 한 번의 여러 질문을 묶을 때 하네스가 넘긴다. 없으면 새로 만든다.
    - `timeout_s`: 질문 하나의 제한 시간. 넘으면 `error`에 timeout을 적는다. None이면 무제한.
    """
    record: dict[str, Any] = {
        "run_id": run_id or make_run_id(),
        "case_id": case_id,
        "ts": utc_now_iso(),
        "model": None,
        "prompt_version": prompt_version,
        "question": question,
        "tool_calls": [],
        "answer": "",
        "latency_ms": None,
        "tokens": None,
        "llm_calls": 0,
        "error": None,
    }
    collector = TraceCollector()
    started = time.perf_counter()
    try:
        record["model"] = get_model()
        record["answer"] = await asyncio.wait_for(
            _run(question, prompt_version, collector), timeout=timeout_s
        )
    except TimeoutError:
        record["error"] = f"timeout: {timeout_s}s 초과"
    except Exception as exc:  # 평가가 멈추지 않도록 모든 예외를 기록으로 바꾼다
        record["error"] = scrub_secrets(f"{type(exc).__name__}: {exc}")[:2000]
    record["latency_ms"] = round((time.perf_counter() - started) * 1000)
    record["tool_calls"] = collector.tool_calls
    record["tokens"] = collector.tokens()
    record["llm_calls"] = collector.llm_calls
    if trace_path is not None:
        append_jsonl(trace_path, record)
    return record
