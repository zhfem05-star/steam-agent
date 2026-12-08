# 0단계 라이브러리·모델 확인 기록

확인일: 2026-12-08. 출처는 PyPI JSON API, 설치된 패키지 소스(`.venv/Lib/site-packages`), 공식 문서.

## 1. 환경

| 항목 | 값 | 비고 |
|---|---|---|
| uv | 0.13.13 | 공식 설치 스크립트 `irm https://astral.sh/uv/install.ps1 \| iex`, 경로 `%USERPROFILE%\.local\bin` |
| Python | 3.12.10 (python.org 서명 빌드) | `py install 3.12` (Python install manager 26.4)로 설치 |
| 레이아웃 | src (`src/steam_mcp`, `src/steam_agent`), 빌드 백엔드 hatchling | 패키지는 빈 `__init__.py`만 있음 (구현은 1·2단계) |

**주의: uv 관리 Python 사용 불가.** `uv python install 3.12`로 받은 python-build-standalone 3.12.16은
`import socket`에서 `DLL load failed while importing _socket: 애플리케이션 제어 정책에서 이 파일을 차단했습니다`로 실패했다.
서명 없는 DLL을 막는 정책으로 추정 (Smart App Control 상태는 Off로 나옴, 정확한 정책 원인은 미확인).
그래서 python.org 서명 빌드를 쓰고 `pyproject.toml`에 `[tool.uv] python-preference = "system"`을 두었다.
python.org는 3.12 바이너리를 3.12.10까지만 배포하므로 3.12.11+ 보안 수정은 이 방식으로 받을 수 없다.

## 2. 패키지 버전

PyPI `https://pypi.org/pypi/<name>/json` 의 `info.version` 기준 최신 안정판, `uv sync`로 설치·`uv.lock`에 고정.

| 패키지 | 설치 버전 | requires-python | 비고 |
|---|---|---|---|
| google-adk | 2.16.0 (2026-12-03 릴리스) | >=3.11 (분류자 3.11~3.15) | ADK 문서 MCP 페이지는 "Python 3.10+"라고 써 있어 PyPI 메타데이터와 다름. pip가 강제하는 PyPI 값(>=3.11)을 따름 |
| google-genai | 3.8.0 | | google-adk 의존성 (`>=2.34,<4`) |
| mcp | 2.3.0 | >=3.10 | google-adk는 `mcp>=1.24,<3`를 `mcp` extra로만 요구 → 직접 의존성으로 명시 |
| psycopg[binary] | 3.3.10 (psycopg-binary 3.3.10) | >=3.10 | |
| pgvector | 0.5.1 | >=3.10 | |
| pytest | 9.2.0 | >=3.10 | dev 그룹 |
| ruff | 0.17.6 | >=3.7 | dev 그룹 |
| pydantic | 2.14.4 | | 간접 의존성 |

검증: `uv run pytest` 6 passed (`tests/test_scaffold.py`, 의존성 import 확인), `uv run ruff check .` / `ruff format --check .` 통과.

## 3. ADK에서 MCP 도구 연결 (google-adk 2.16.0 소스 확인)

소스: `google/adk/tools/mcp_tool/__init__.py`, `mcp_toolset.py`, `mcp_session_manager.py`.
공식 문서: https://adk.dev/tools-custom/mcp-tools/ (google.github.io/adk-docs 에서 301 이동)

```python
from google.adk.agents import LlmAgent
from google.adk.tools.mcp_tool import McpToolset
from google.adk.tools.mcp_tool.mcp_session_manager import (
    StdioConnectionParams,
    StreamableHTTPConnectionParams,
)
from mcp import StdioServerParameters
```

- **클래스 이름은 `McpToolset`**. `MCPToolset`은 `DeprecationWarning`을 내는 하위 호환 별칭. (`McpTool`/`MCPTool`도 같음)
- `McpToolset(*, connection_params, tool_filter=None, tool_name_prefix=None, tool_list_cache_ttl_seconds=None, errlog=sys.stderr, auth_scheme=None, auth_credential=None, require_confirmation=False, header_provider=None, progress_callback=None, use_mcp_resources=False, sampling_callback=None, ..., message_handler=None)` — 키워드 전용
  - `connection_params`: `StdioServerParameters | StdioConnectionParams | SseConnectionParams | StreamableHTTPConnectionParams`
  - `tool_filter`: 도구 이름 리스트 또는 predicate. 문서는 항상 지정 권장
- `StdioConnectionParams(server_params: StdioServerParameters, timeout: float = 5.0)` — 맨 `StdioServerParameters`는 timeout 미지원이라 비권장(경고 로그)
- `StdioServerParameters(command: str, args: list[str] = [], env: dict | None = None, cwd: str | Path | None = None, encoding="utf-8", ...)` (`mcp/client/stdio.py`)
- `StreamableHTTPConnectionParams(url: str, headers: dict | None = None, timeout: float = 5.0, sse_read_timeout: float = 300.0, terminate_on_close: bool = True, httpx_client_factory=...)`
- 생성 시점에는 연결하지 않고 첫 사용 때 세션을 연다. `adk web` 밖에서 직접 돌릴 때는 `await toolset.close()`로 정리 (문서)
- 배포용 에이전트는 `agent.py`에서 `McpToolset`을 동기적으로 정의해야 한다 (문서). `agent.py` 옆에 `__init__.py` 필요

연결 예시 (1·2단계 참고용, 문서 예시를 이 프로젝트 형태로 바꾼 것):

```python
# stdio
McpToolset(
    connection_params=StdioConnectionParams(
        server_params=StdioServerParameters(
            command="uv", args=["run", "python", "-m", "steam_mcp"]
        ),
        timeout=10,
    ),
    tool_filter=["search_games", "get_price_history"],
)
# streamable HTTP
McpToolset(connection_params=StreamableHTTPConnectionParams(url="http://127.0.0.1:8000/mcp"))
```

## 4. MCP Python SDK 2.x 변경점 (설계 문서와 차이)

설치된 `mcp` 2.3.0에서는 **`FastMCP`가 `MCPServer`로 이름이 바뀌었다.**

- `from mcp.server.fastmcp import FastMCP` → `ModuleNotFoundError` (안내 메시지만 남은 모듈)
- 새 경로: `from mcp.server.mcpserver import MCPServer` (또는 `from mcp.server import MCPServer`)
- 마이그레이션 가이드: https://py.sdk.modelcontextprotocol.io/v2/migration/#fastmcp-renamed-to-mcpserver
- `MCPServer.run(transport="stdio" | "sse" | "streamable-http", ...)`. streamable-http는 `host`, `port`, `streamable_http_path="/mcp"`, `json_response`, `stateless_http` 등 키워드 인자 (`mcp/server/mcpserver/server.py`)
- ADK는 `google/adk/dependencies/_mcp.py`에서 1.x/2.x 차이(`McpError`→`MCPError`, `FastMCP`→`MCPServer`)를 흡수한다

→ design.md 2절·roadmap 1단계의 "FastMCP" 표기는 1단계 착수 시 `MCPServer`로 맞춰야 한다 (이번 작업 범위 밖이라 수정하지 않음).

## 5. Gemini 모델·무료 한도

출처 (2026-12-08 열람, `ai.google.dev/gemini-api/docs/*`는 `aistudio.google.com/docs/*`로 301 이동. 페이지에 갱신일 표기 없음):
- 모델: https://aistudio.google.com/docs/models
- 한도: https://aistudio.google.com/docs/rate-limits
- 가격: https://aistudio.google.com/docs/pricing

| 모델 ID | 상태 (models 페이지) | 무료 등급 (pricing) |
|---|---|---|
| `gemini-3.8-flash` | Stable, "most intelligent Flash" | 무료 (입력·출력) |
| `gemini-3.6-flash` | Stable, 이전 세대 Flash | 무료 |
| `gemini-3.5-flash-lite` | Stable | 무료 |
| `gemini-3.1-flash-lite` | Stable | 무료 (요약 기반, 원문 미확인) |
| `gemini-3-flash-preview` | Preview | 무료 (요약 기반) |
| `gemini-2.5-flash` | Deprecated, 요청이 `gemini-3.5-flash-lite`로 자동 라우팅 | — |
| `gemini-2.5-flash-lite` | 계속 제공 | 무료 (요약 기반) |
| 임베딩 `gemini-embedding-2`, `gemini-embedding-001` | 상태 표기 없음 | 미확인 |

- **ADK 기본 모델**: `LlmAgent.DEFAULT_MODEL = 'gemini-3.5-flash'` (소스). 그런데 models 페이지 목록에서 `gemini-3.5-flash`(lite 아닌 것)는 확인되지 않았다 → 에이전트는 모델을 명시적으로 지정한다. ADK 문서 예시는 별칭 `gemini-flash-latest`를 쓴다
- **무료 한도(RPM/TPM/RPD) 수치는 공식 문서에 없다.** rate-limits 페이지: "Rate limits ... can be viewed in Google AI Studio." → API 키 발급 후 AI Studio(https://aistudio.google.com/rate-limit)에서 직접 확인해야 함
- 무료 등급 데이터는 "Content used to improve our products" (유료는 미사용). 개인 정보가 없는 공개 Steam 데이터라 개발에는 문제 없다고 판단
- 유료 가격 참고: 3.8/3.6 Flash 입력 $0.75 / 출력 $3.75 per 1M tokens (2026-12-31까지, 2027-01-01부터 $1.50 / $7.50)

## 6. 남은 확인 사항

1. 무료 한도 수치: AI Studio 계정 화면에서 확인 후 기록 (사용자 API 키 필요)
2. 사용할 모델 결정: 기본 후보 `gemini-3.8-flash` (Stable Flash 최신). 평가 비용·한도를 보고 2단계에서 확정
3. 임베딩 모델 무료 여부·차원: 3단계에서 확인
4. 애플리케이션 제어 정책 원인 확인 (uv 관리 Python을 쓰려면 필요)
