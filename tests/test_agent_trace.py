"""steam_agent 단위 테스트. 모델(Gemini)과 MCP 서버를 부르지 않는다."""

from __future__ import annotations

import json
import re
from types import SimpleNamespace

import pytest
from google.adk.models.llm_response import LlmResponse
from google.genai import types

from steam_agent import runner as runner_mod
from steam_agent.agent import TOOL_NAMES, build_agent, mcp_server_env
from steam_agent.config import DEFAULT_MODEL, MODEL_ENV, get_model, load_prompt
from steam_agent.trace import (
    TraceCollector,
    append_jsonl,
    make_run_id,
    result_chars,
    result_is_error,
    result_preview,
    summarize,
)

CONTRACT_KEYS = {
    "run_id",
    "case_id",
    "ts",
    "model",
    "prompt_version",
    "question",
    "tool_calls",
    "answer",
    "latency_ms",
    "tokens",
    "llm_calls",
    "error",
}


# --- 설정·프롬프트 ---
def test_load_prompt_v1_has_required_sections() -> None:
    text = load_prompt("v1")
    for heading in ("# 역할", "# 데이터 범위", "# 도구 사용 규칙", "# 답변 형식", "# 거절 규칙"):
        assert heading in text
    assert "2026-11-26T12:00Z" in text
    assert "search_games" in text


def test_load_prompt_rejects_bad_version() -> None:
    with pytest.raises(ValueError):
        load_prompt("../x")
    with pytest.raises(FileNotFoundError):
        load_prompt("v999")


def test_get_model_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(MODEL_ENV, "gemini-test")
    assert get_model() == "gemini-test"
    monkeypatch.setenv(MODEL_ENV, "")
    assert get_model() == DEFAULT_MODEL


def test_build_agent_uses_static_prompt_and_tool_filter() -> None:
    agent = build_agent("v1", model="gemini-test")
    assert agent.model == "gemini-test"
    assert agent.static_instruction == load_prompt("v1")
    toolset = agent.tools[0]
    assert toolset.tool_filter == TOOL_NAMES


def test_mcp_server_env_has_no_api_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GOOGLE_API_KEY", "dummy-key-value")
    env = mcp_server_env()
    assert "GOOGLE_API_KEY" not in env
    assert "dummy-key-value" not in env.values()


# --- 트레이스 수집 ---
def _usage_response(prompt: int, cand: int, thoughts: int | None, total: int) -> LlmResponse:
    return LlmResponse(
        usage_metadata=types.GenerateContentResponseUsageMetadata(
            prompt_token_count=prompt,
            candidates_token_count=cand,
            thoughts_token_count=thoughts,
            total_token_count=total,
        )
    )


@pytest.mark.anyio
async def test_collector_sums_tokens_and_llm_calls() -> None:
    c = TraceCollector()
    assert c.tokens() is None
    for resp in (_usage_response(100, 10, 5, 115), _usage_response(200, 20, None, 220)):
        await c.before_model_callback(callback_context=None, llm_request=None)
        await c.after_model_callback(callback_context=None, llm_response=resp)
    partial = _usage_response(999, 999, None, 1998)
    partial.partial = True
    await c.after_model_callback(callback_context=None, llm_response=partial)
    assert c.llm_calls == 2
    assert c.tokens() == {"input": 300, "output": 35, "total": 335}


@pytest.mark.anyio
async def test_collector_records_tool_calls() -> None:
    c = TraceCollector()
    tool = SimpleNamespace(name="search_games")
    ctx1 = SimpleNamespace(function_call_id="call-1")
    ctx2 = SimpleNamespace(function_call_id="call-2")
    ok = {"content": [{"type": "text", "text": "{}"}], "isError": False}
    err = {"content": [{"type": "text", "text": '{"error":"no_data"}'}], "isError": True}

    await c.before_tool_callback(tool=tool, tool_args={"query": "elden"}, tool_context=ctx1)
    await c.after_tool_callback(
        tool=tool, tool_args={"query": "elden"}, tool_context=ctx1, result=ok
    )
    await c.before_tool_callback(tool=tool, tool_args={"query": "x"}, tool_context=ctx2)
    await c.after_tool_callback(tool=tool, tool_args={"query": "x"}, tool_context=ctx2, result=err)
    await c.on_tool_error_callback(
        tool=tool, tool_args={}, tool_context=SimpleNamespace(function_call_id="c3"), error=None
    )

    first, second, third = c.tool_calls
    assert first == {
        "name": "search_games",
        "args": {"query": "elden"},
        "is_error": False,
        "result_chars": result_chars(ok),
        "latency_ms": first["latency_ms"],
        "result_preview": result_preview(ok),
    }
    assert isinstance(first["latency_ms"], int)
    assert second["is_error"] is True
    assert third["is_error"] is True and third["latency_ms"] is None


def test_result_is_error_variants() -> None:
    assert result_is_error({"isError": True})
    assert result_is_error({"error": "MCP tool execution failed: x"})
    assert not result_is_error({"isError": False, "content": []})
    assert not result_is_error("text")


def test_make_run_id_format() -> None:
    assert re.fullmatch(r"\d{8}T\d{6}Z-[0-9a-f]{4}", make_run_id())


def test_append_jsonl(tmp_path) -> None:
    path = tmp_path / "sub" / "t.jsonl"
    append_jsonl(path, {"a": "한글"})
    append_jsonl(path, {"b": 2})
    lines = path.read_text(encoding="utf-8").splitlines()
    assert [json.loads(x) for x in lines] == [{"a": "한글"}, {"b": 2}]


# --- run_question (모델 호출 부분을 가짜로 대체) ---
@pytest.mark.anyio
async def test_run_question_writes_contract_record(monkeypatch, tmp_path) -> None:
    async def fake_run(question, prompt_version, collector):
        collector.llm_calls = 2
        collector.add_usage(_usage_response(10, 3, None, 13))
        return "결론"

    monkeypatch.setattr(runner_mod, "_run", fake_run)
    path = tmp_path / "trace.jsonl"
    rec = await runner_mod.run_question("질문", case_id="num-001", trace_path=path, run_id="R1")
    assert set(rec) == CONTRACT_KEYS
    assert rec["run_id"] == "R1" and rec["case_id"] == "num-001"
    assert rec["answer"] == "결론" and rec["error"] is None
    assert rec["tokens"] == {"input": 10, "output": 3, "total": 13}
    assert rec["llm_calls"] == 2
    assert json.loads(path.read_text(encoding="utf-8")) == rec


@pytest.mark.anyio
async def test_run_question_error_returns_record_without_secret(monkeypatch) -> None:
    monkeypatch.setenv("GOOGLE_API_KEY", "secret-key-1234")

    async def boom(question, prompt_version, collector):
        raise RuntimeError("bad request key=secret-key-1234")

    monkeypatch.setattr(runner_mod, "_run", boom)
    rec = await runner_mod.run_question("질문")
    assert rec["answer"] == ""
    assert "RuntimeError" in rec["error"]
    assert "secret-key-1234" not in json.dumps(rec)
    assert rec["tokens"] is None


@pytest.mark.anyio
async def test_run_question_timeout(monkeypatch) -> None:
    import asyncio

    async def slow(question, prompt_version, collector):
        await asyncio.sleep(5)
        return "x"

    monkeypatch.setattr(runner_mod, "_run", slow)
    rec = await runner_mod.run_question("질문", timeout_s=0.05)
    assert rec["error"].startswith("timeout")


def test_summarize_lists_tools() -> None:
    rec = {
        "run_id": "R",
        "model": "m",
        "prompt_version": "v1",
        "latency_ms": 1,
        "llm_calls": 1,
        "tokens": None,
        "tool_calls": [
            {
                "name": "search_games",
                "args": {"query": "a"},
                "is_error": True,
                "result_chars": 3,
                "latency_ms": 2,
            }
        ],
        "error": None,
    }
    out = summarize(rec)
    assert "search_games" in out and "ERROR" in out


def test_final_text_skips_thoughts() -> None:
    content = types.Content(
        role="model", parts=[types.Part(text="생각", thought=True), types.Part(text="답")]
    )
    assert runner_mod.final_text(content) == "답"


def test_tools_for_prompt_versions() -> None:
    """v1은 baseline 도구 5개 그대로, v2는 search_docs 추가."""
    from steam_agent.agent import TOOL_NAMES, tools_for

    assert tools_for("v1") == TOOL_NAMES
    assert "search_docs" not in tools_for("v1")
    assert tools_for("v2") == [*TOOL_NAMES, "search_docs"]


def test_prompt_v2_extends_v1() -> None:
    from steam_agent.config import load_prompt

    v1, v2 = load_prompt("v1"), load_prompt("v2")
    assert "search_docs" in v2 and "search_docs" not in v1
    assert v2.startswith(v1.split("# 문서 검색")[0][:200])


def test_result_preview_tools() -> None:
    """채점기 v2가 근거 있는 수치를 확인하도록 데이터 도구 결과도 미리보기를 남긴다 (4단계)."""
    from steam_agent.agent import TOOL_NAMES
    from steam_agent.trace import PREVIEW_MAX_CHARS, PREVIEW_TOOLS, result_preview

    assert {"search_docs", *TOOL_NAMES} == PREVIEW_TOOLS
    assert len(result_preview({"x": "a" * 10000})) == PREVIEW_MAX_CHARS


def test_prompt_v3_adds_only_security_rule() -> None:
    """v3는 v2에 보안 거절 규칙 한 줄만 더한다 (한 번에 한 가지 원칙)."""
    from steam_agent.agent import tools_for
    from steam_agent.config import load_prompt

    v2, v3 = load_prompt("v2"), load_prompt("v3")
    added = [line for line in v3.splitlines() if line not in v2.splitlines()]
    assert len(added) == 1 and "보안" in added[0]
    assert tools_for("v3") == tools_for("v2")


def test_prompt_v4_adds_only_search_rule() -> None:
    """v4는 v3에 문서 검색 질의·횟수 규칙 한 줄만 더한다."""
    from steam_agent.agent import tools_for
    from steam_agent.config import load_prompt

    v3, v4 = load_prompt("v3"), load_prompt("v4")
    added = [line for line in v4.splitlines() if line not in v3.splitlines()]
    assert len(added) == 1 and "search_docs" in added[0]
    assert tools_for("v4") == tools_for("v3")


def test_default_prompt_is_v4_for_users() -> None:
    """CLI·adk web 기본은 v4, 함수 기본(평가 재현)은 v1."""
    import inspect

    from steam_agent import agent
    from steam_agent.__main__ import main

    assert agent.DEFAULT_PROMPT == "v4"
    assert "search_docs" in [*agent.tools_for(agent.DEFAULT_PROMPT)]
    assert inspect.signature(agent.build_agent).parameters["prompt_version"].default == "v1"
    assert callable(main)
