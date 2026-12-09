"""에이전트 설정: 모델 이름, 프롬프트 로드, `.env` 로드.

`.env` 로드는 `steam_mcp.config.load_env`를 그대로 쓴다 (같은 우선순위, 값은 로그에 남기지 않음).
에이전트에 필요한 변수는 `GOOGLE_API_KEY`(google-genai가 직접 읽음)와 선택 변수
`STEAM_AGENT_MODEL`뿐이다.
"""

from __future__ import annotations

import os
from pathlib import Path

from steam_mcp.config import load_env

MODEL_ENV = "STEAM_AGENT_MODEL"
DEFAULT_MODEL = "gemini-3.6-flash"  # 평가·시연 모델 (3.8은 2026-12-08 503, troubleshooting 17)

PACKAGE_DIR = Path(__file__).resolve().parent
PROMPTS_DIR = PACKAGE_DIR / "prompts"
# src/steam_agent → 레포 루트 (pyproject.toml 위치). MCP 서버를 `uv run`으로 띄울 때 cwd로 쓴다.
PROJECT_ROOT = PACKAGE_DIR.parent.parent


def get_model() -> str:
    """사용할 Gemini 모델 이름. 환경 변수 `STEAM_AGENT_MODEL`, 없으면 기본값."""
    load_env()
    return os.environ.get(MODEL_ENV) or DEFAULT_MODEL


def load_prompt(version: str = "v1") -> str:
    """`prompts/system_<version>.md`를 읽는다. 없으면 FileNotFoundError."""
    if not version.isidentifier():
        raise ValueError(f"프롬프트 버전 형식이 잘못됐습니다: {version!r}")
    path = PROMPTS_DIR / f"system_{version}.md"
    return path.read_text(encoding="utf-8")
