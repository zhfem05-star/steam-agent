"""steam-agent 루트 에이전트: 단일 `LlmAgent` + steam-mcp 도구 5개 (stdio).

`adk web src`가 이 모듈의 `root_agent`를 찾는다. 평가·CLI는 `build_agent()`로 질문마다 새
에이전트(새 MCP 연결)를 만든다 (`runner.py`).

확인한 API (google-adk 2.16.0 설치 소스)
- `google.adk.agents.LlmAgent(name, model, static_instruction, tools, ...)`
- `google.adk.tools.mcp_tool.McpToolset(connection_params=..., tool_filter=[...])`
- `google.adk.tools.mcp_tool.mcp_session_manager.StdioConnectionParams(server_params, timeout)`
- `mcp.StdioServerParameters(command, args, env, cwd)`, `mcp.client.stdio.get_default_environment()`
"""

from __future__ import annotations

import os

from google.adk.agents import LlmAgent
from google.adk.tools.mcp_tool import McpToolset
from google.adk.tools.mcp_tool.mcp_session_manager import StdioConnectionParams
from mcp import StdioServerParameters
from mcp.client.stdio import get_default_environment

from steam_agent.config import PROJECT_ROOT, get_model, load_prompt
from steam_mcp.config import ENV_FILE_VAR, load_env

AGENT_NAME = "steam_agent"

TOOL_NAMES = [
    "search_games",
    "get_price_history",
    "get_review_summary",
    "get_player_counts",
    "get_data_coverage",
]

# 프롬프트 버전별 도구 집합. v1(2단계 baseline)은 데이터 도구 5개 그대로 두어 재현성을 지킨다.
# v2 = v1 + 문서 검색(3단계). 버전을 비교할 때 바뀐 것이 이 도구와 프롬프트 절뿐이게 한다.
TOOLS_BY_PROMPT: dict[str, list[str]] = {
    "v1": TOOL_NAMES,
    "v2": [*TOOL_NAMES, "search_docs"],
    "v3": [*TOOL_NAMES, "search_docs"],  # v3 = v2 + 보안·운영 정보 거절 규칙 (4단계 개선 2)
    "v4": [*TOOL_NAMES, "search_docs"],  # v4 = v3 + 문서 검색 질의·횟수 규칙 (4단계 개선 3)
}


def tools_for(prompt_version: str) -> list[str]:
    """프롬프트 버전에 맞는 도구 이름 목록. 모르는 버전은 최신 도구 집합."""
    return list(TOOLS_BY_PROMPT.get(prompt_version, TOOLS_BY_PROMPT["v2"]))


# MCP 서버 첫 연결은 `uv run` 기동 + DB 연결까지 포함하므로 기본 5초보다 넉넉히.
MCP_TIMEOUT_S = 30.0


def mcp_server_env() -> dict[str, str]:
    """MCP 서버 프로세스에 넘길 환경 변수.

    MCP SDK 기본값(PATH 등 안전한 변수만)에 `.env` 위치 지정 변수와 출력 인코딩만 더한다.
    `GOOGLE_API_KEY`는 서버에 필요 없으므로 넘기지 않는다. DB 접속 정보는 서버가 `.env`에서 읽는다.
    """
    env = get_default_environment()
    env_file = os.environ.get(ENV_FILE_VAR)
    if env_file:
        env[ENV_FILE_VAR] = env_file
    env["PYTHONIOENCODING"] = "utf-8"
    return env


def build_toolset(tool_names: list[str] | None = None) -> McpToolset:
    """steam-mcp 서버를 stdio로 띄우는 도구 세트. 연결은 첫 사용 때 열린다."""
    return McpToolset(
        connection_params=StdioConnectionParams(
            server_params=StdioServerParameters(
                command="uv",
                args=["run", "python", "-m", "steam_mcp"],
                env=mcp_server_env(),
                cwd=str(PROJECT_ROOT),
            ),
            timeout=MCP_TIMEOUT_S,
        ),
        tool_filter=list(tool_names or TOOL_NAMES),
    )


def build_agent(prompt_version: str = "v1", model: str | None = None) -> LlmAgent:
    """새 에이전트. 시스템 프롬프트는 상태 치환 없이 그대로 보내는 `static_instruction`."""
    load_env()
    return LlmAgent(
        name=AGENT_NAME,
        model=model or get_model(),
        description="Steam 수집 데이터(가격·리뷰·동시 접속자)에 답하는 분석 에이전트",
        static_instruction=load_prompt(prompt_version),
        tools=[build_toolset(tools_for(prompt_version))],
    )


# 사용자용 기본 프롬프트 (CLI·adk web). 4단계 최종 v4 (evidence.md '4단계 요약').
# 함수 기본값(build_agent·run_question)과 평가 하네스 기본값은 baseline 재현을 위해 v1 그대로 둔다.
DEFAULT_PROMPT = "v4"

root_agent = build_agent(DEFAULT_PROMPT)
