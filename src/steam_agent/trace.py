"""TraceRecord 수집·기록 (docs/notes/stage2-contracts.md 2절).

`TraceCollector`는 ADK 플러그인이다. 질문 하나마다 새로 만들어 `App(plugins=[...])`에 넣으면
모델 호출 수·토큰 합계와 도구 호출(이름·인자·오류 여부·결과 크기·지연)을 모은다.
API 키 등 비밀 값은 기록하지 않는다 (도구 인자와 결과 크기만 남김).
"""

from __future__ import annotations

import json
import secrets
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from google.adk.agents.callback_context import CallbackContext
from google.adk.models.llm_request import LlmRequest
from google.adk.models.llm_response import LlmResponse
from google.adk.plugins.base_plugin import BasePlugin
from google.adk.tools.base_tool import BaseTool
from google.adk.tools.tool_context import ToolContext


def make_run_id(now: datetime | None = None) -> str:
    """`20261208T231500Z-ab12` 형식의 실행 ID."""
    now = now or datetime.now(UTC)
    return f"{now.strftime('%Y%m%dT%H%M%SZ')}-{secrets.token_hex(2)}"


def utc_now_iso() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def result_is_error(result: Any) -> bool:
    """도구 결과가 오류인지.

    - MCP 도구 오류(steam-mcp `SteamToolError` 등): ADK가 MCP 결과를 dict로 바꾼 `isError: true`
    - ADK가 만든 실행 실패: 최상위 `error` 키 (`MCP tool execution failed: ...`)
    """
    if not isinstance(result, dict):
        return False
    return result.get("isError") is True or result.get("is_error") is True or "error" in result


# 결과 본문 미리보기를 남길 도구. 채점기가 검색 출처(search_docs)와 근거 있는 수치(데이터 도구)를
# 확인하는 데 쓴다 (4단계, 채점기 v2). 에이전트 동작에는 영향 없음.
PREVIEW_TOOLS = {
    "search_docs",
    "search_games",
    "get_price_history",
    "get_review_summary",
    "get_player_counts",
    "get_data_coverage",
}
PREVIEW_MAX_CHARS = 4000


def result_preview(result: Any) -> str:
    """결과를 JSON 문자열로 바꿔 앞부분만 자른다."""
    try:
        text = json.dumps(result, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        text = str(result)
    return text[:PREVIEW_MAX_CHARS]


def result_chars(result: Any) -> int:
    """결과를 JSON 문자열로 바꾼 길이 (모델에 들어가는 크기의 근사)."""
    try:
        return len(json.dumps(result, ensure_ascii=False, default=str))
    except (TypeError, ValueError):
        return len(str(result))


class TraceCollector(BasePlugin):
    """질문 하나의 모델·도구 호출을 모으는 플러그인."""

    def __init__(self, name: str = "steam_trace_collector") -> None:
        super().__init__(name=name)
        self.llm_calls = 0
        self.input_tokens = 0
        self.output_tokens = 0
        self.total_tokens = 0
        self.has_usage = False
        self.tool_calls: list[dict[str, Any]] = []
        self._tool_started: dict[str, float] = {}

    # --- 모델 ---
    async def before_model_callback(
        self, *, callback_context: CallbackContext, llm_request: LlmRequest
    ) -> LlmResponse | None:
        self.llm_calls += 1
        return None

    async def after_model_callback(
        self, *, callback_context: CallbackContext, llm_response: LlmResponse
    ) -> LlmResponse | None:
        self.add_usage(llm_response)
        return None

    def add_usage(self, llm_response: LlmResponse) -> None:
        """usage 메타데이터를 더한다. 스트리밍 조각(partial)은 최종 응답에서 세므로 건너뛴다."""
        if llm_response.partial:
            return
        usage = llm_response.usage_metadata
        if usage is None:
            return
        self.has_usage = True
        prompt = usage.prompt_token_count or 0
        # 출력은 답변 토큰 + 생각(thinking) 토큰 (둘 다 출력 과금 대상)
        output = (usage.candidates_token_count or 0) + (usage.thoughts_token_count or 0)
        self.input_tokens += prompt
        self.output_tokens += output
        self.total_tokens += usage.total_token_count or (prompt + output)

    # --- 도구 ---
    @staticmethod
    def _call_key(tool: BaseTool, tool_context: ToolContext) -> str:
        return tool_context.function_call_id or tool.name

    async def before_tool_callback(
        self, *, tool: BaseTool, tool_args: dict[str, Any], tool_context: ToolContext
    ) -> dict[str, Any] | None:
        self._tool_started[self._call_key(tool, tool_context)] = time.perf_counter()
        return None

    def _finish_tool(
        self,
        tool: BaseTool,
        tool_args: dict[str, Any],
        tool_context: ToolContext,
        *,
        is_error: bool,
        chars: int,
        preview: str | None = None,
    ) -> None:
        started = self._tool_started.pop(self._call_key(tool, tool_context), None)
        latency_ms = round((time.perf_counter() - started) * 1000) if started is not None else None
        call: dict[str, Any] = {
            "name": tool.name,
            "args": dict(tool_args),
            "is_error": is_error,
            "result_chars": chars,
            "latency_ms": latency_ms,
        }
        if preview is not None:
            call["result_preview"] = preview
        self.tool_calls.append(call)

    async def after_tool_callback(
        self,
        *,
        tool: BaseTool,
        tool_args: dict[str, Any],
        tool_context: ToolContext,
        result: dict[str, Any],
    ) -> dict[str, Any] | None:
        self._finish_tool(
            tool,
            tool_args,
            tool_context,
            is_error=result_is_error(result),
            chars=result_chars(result),
            preview=result_preview(result) if tool.name in PREVIEW_TOOLS else None,
        )
        return None

    async def on_tool_error_callback(
        self,
        *,
        tool: BaseTool,
        tool_args: dict[str, Any],
        tool_context: ToolContext,
        error: Exception,
    ) -> dict[str, Any] | None:
        self._finish_tool(tool, tool_args, tool_context, is_error=True, chars=0)
        return None

    def tokens(self) -> dict[str, int] | None:
        """계약 형식의 토큰 합계. usage를 한 번도 못 받았으면 None."""
        if not self.has_usage:
            return None
        return {
            "input": self.input_tokens,
            "output": self.output_tokens,
            "total": self.total_tokens,
        }


def append_jsonl(path: Path, record: dict[str, Any]) -> None:
    """레코드 한 줄을 JSONL 파일에 덧붙인다. 폴더가 없으면 만든다."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")


def summarize(record: dict[str, Any]) -> str:
    """CLI용 한 덩어리 요약."""
    lines = [
        f"run_id={record['run_id']} model={record['model']} prompt={record['prompt_version']}",
        f"latency={record['latency_ms']}ms llm_calls={record['llm_calls']} "
        f"tokens={record['tokens']}",
    ]
    for call in record["tool_calls"]:
        flag = " ERROR" if call["is_error"] else ""
        args = json.dumps(call["args"], ensure_ascii=False)
        lines.append(
            f"  - {call['name']}({args}) {call['result_chars']}자 {call['latency_ms']}ms{flag}"
        )
    if not record["tool_calls"]:
        lines.append("  (도구 호출 없음)")
    if record["error"]:
        lines.append(f"error: {record['error']}")
    return "\n".join(lines)
