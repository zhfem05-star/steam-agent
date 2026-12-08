# 측정·검증 기록

포트폴리오와 README에 쓰는 수치는 **여기 기록된 것만** 쓴다. 항목마다 날짜·명령(또는 방법)·결과·조건을 남긴다.

## 데이터 범위 (0단계)

| 테이블 | 건수 | 최소 시각 | 최대 시각 | 확인일 |
|---|---|---|---|---|
| | | | | |

## 평가 결과

| 날짜 | 세트 | 모델 | 프롬프트 | 수치 | 연쇄 | 문서 | 거절 | 합계 | p50 / p95 | 토큰 | 변경 내용 |
|---|---|---|---|---|---|---|---|---|---|---|---|
| | | | | | | | | | | | baseline |

## 검색 평가 (3단계)

| 날짜 | 분할 방식 | 조각 수 | hit@1 | hit@3 | 비고 |
|---|---|---|---|---|---|

## 기타 기록

- 개발 시작일:
- MVP 완료일:
- 사용 버전 (ADK · MCP SDK · 모델): 2026-12-08 확인, 상세 [notes/stage0-libs.md](notes/stage0-libs.md)
  - Python 3.12.10 (python.org 서명 빌드, `py install 3.12`) · uv 0.13.13
  - google-adk 2.16.0 (google-genai 3.8.0) · mcp 2.3.0 · psycopg[binary] 3.3.10 · pgvector 0.5.1 · pytest 9.2.0 · ruff 0.17.6
    - 출처: PyPI JSON API `info.version`, 설치는 `uv sync` → `uv.lock`
  - ADK MCP 연결: `google.adk.tools.mcp_tool.McpToolset` + `mcp_session_manager.StdioConnectionParams` / `StreamableHTTPConnectionParams` (설치 소스 + https://adk.dev/tools-custom/mcp-tools/)
  - MCP SDK 2.x: `FastMCP` → `mcp.server.mcpserver.MCPServer` 로 이름 변경 (설치 소스)
  - 모델: 미확정. 후보 `gemini-3.8-flash` (Stable), ADK 기본값은 `gemini-3.5-flash`. 무료 등급 있음, 한도 수치는 문서에 없고 AI Studio에서만 확인 가능 (https://aistudio.google.com/docs/models, /docs/pricing, /docs/rate-limits)
