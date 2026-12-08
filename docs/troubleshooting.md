# 트러블슈팅 기록

개발 중 생긴 문제와 해결을 남긴다. 항목마다 **증상 → 원인 → 해결 → 상태**. 수치는 [evidence.md](evidence.md)를 근거로 한다.

| # | 날짜 | 단계 | 분류 | 제목 | 상태 |
|---|---|---|---|---|---|
| 1 | 2026-12-08 | 0 | 환경 | uv가 받은 Python이 DLL 차단으로 실행 안 됨 | 우회 |
| 2 | 2026-12-08 | 0 | 라이브러리 | MCP SDK 2.x에서 `FastMCP`가 `MCPServer`로 바뀜 | 해결 |
| 3 | 2026-12-08 | 0 | 라이브러리 | ADK 기본 모델·클래스 이름이 문서와 다름 | 해결 |
| 4 | 2026-12-08 | 0 | 라이브러리 | Gemini 무료 한도 수치가 공식 문서에 없음 | 미해결 |
| 5 | 2026-12-08 | 0 | 데이터 | 로컬 스냅샷이 4일치뿐, 추세 도구 성립 안 함 | 해결 (범위 축소) |
| 6 | 2026-12-08 | 0 | 데이터 | 마트 테이블(`mart_*`) 없음 | 해결 (사용 안 함) |
| 7 | 2026-12-08 | 0 | 보안 | `agent_ro` 검증이 비밀번호 없이(trust) 통과한 경로였음 | 해결 |
| 8 | 2026-12-08 | 1 | 도구 | ruff format이 마크다운 안 코드 블록도 검사 | 해결 |
| 9 | 2026-12-08 | 1 | 멀티 에이전트 | 도구 등록 목록 한 곳에 여러 에이전트가 쓰면 병합 충돌 | 해결 |
| 10 | 2026-12-08 | 0 | 멀티 에이전트 | 오케스트레이터의 `.env` 읽기가 권한 분류기에 막힘 | 해결 (방식 변경) |
| 11 | 2026-12-08 | 1 | 데이터 | 게임 이름이 영어 기본 이름으로만 저장됨 | 완화 |

---

## 1. uv가 받은 Python이 DLL 차단으로 실행 안 됨

- **증상**: `uv python install 3.12`로 받은 3.12.16에서 `import socket` 시 `DLL load failed while importing _socket: 애플리케이션 제어 정책에서 이 파일을 차단했습니다`
- **원인**: 서명 없는 DLL을 막는 Windows 애플리케이션 제어 정책으로 추정. Smart App Control은 Off로 표시돼 정확한 정책은 미확인
- **해결**: python.org 서명 빌드(`py install 3.12`, 3.12.10) 사용, `pyproject.toml`에 `[tool.uv] python-preference = "system"`
- **남은 문제**: python.org는 3.12 바이너리를 3.12.10까지만 배포 → 이후 보안 수정은 이 방식으로 못 받음
- 상세: [notes/stage0-libs.md](notes/stage0-libs.md) 1절

## 2. MCP SDK 2.x에서 `FastMCP`가 `MCPServer`로 바뀜

- **증상**: `from mcp.server.fastmcp import FastMCP` → `ModuleNotFoundError` (mcp 2.3.0)
- **원인**: SDK 2.x 이름 변경. 설계 문서는 1.x 기준으로 작성됨
- **해결**: `from mcp.server.mcpserver import MCPServer` 사용, design.md·roadmap 표기 수정
- 출처: https://py.sdk.modelcontextprotocol.io/v2/migration/#fastmcp-renamed-to-mcpserver

## 3. ADK 기본 모델·클래스 이름이 문서와 다름

- **증상**: ADK `LlmAgent.DEFAULT_MODEL = 'gemini-3.5-flash'`인데 공식 모델 목록에서 확인 안 됨. `MCPToolset`은 `DeprecationWarning`
- **해결**: 모델은 에이전트에 명시 지정(후보 `gemini-3.8-flash`, 2단계 확정). 클래스는 `McpToolset` 사용
- 교훈: 기억이나 예제 대신 설치된 패키지 소스로 확인 (CLAUDE.md 규칙)

## 4. Gemini 무료 한도 수치가 공식 문서에 없음

- **증상**: rate-limits 문서가 "AI Studio에서 확인"이라고만 안내
- **해결 방법**: 사용자 계정으로 https://aistudio.google.com/rate-limit 에서 RPM·TPM·RPD 확인 → evidence.md 기록
- **상태**: 미해결. 2단계 평가 실행 횟수 계산 전에 필요

## 5. 로컬 스냅샷이 4일치뿐, 추세 도구 성립 안 함

- **증상**: 데이터 2026-11-22 ~ 11-26, 가격·리뷰 관측 2회, 동접자 관측 3회 × 약 400개 게임. 그 사이 약 4.2일 수집 공백
- **원인**: 로컬 수집이 짧게 돌다가 AWS 서버로 이전됨
- **선택지**: (A) 스냅샷 그대로, 도구 축소 (B) AWS DB 덤프로 새 스냅샷
- **결정**: A (사용자 결정, 2026-12-08). `get_player_trend`·`compare_discount_periods` 제외, `get_player_counts`로 대체, 기간 인자 제거. 기간·추세 질문은 `get_data_coverage`로 범위 확인 후 거절
- **영향**: 대표 시연 질문 "할인 기간에 동접자 늘었어?"를 못 씀. 더 긴 스냅샷을 확보하면 재검토
- 상세: [notes/stage0-data.md](notes/stage0-data.md)

## 6. 마트 테이블(`mart_*`) 없음

- **증상**: roadmap 0단계 확인 대상인 마트 테이블 6개가 로컬 DB에 없음. 구 구조 테이블도 하루치(400건)
- **해결**: 마트 기반 도구를 만들지 않음

## 7. `agent_ro` 검증이 비밀번호 없이(trust) 통과한 경로였음

- **증상**: SELECT 성공·INSERT 거부를 컨테이너 안 `psql -U agent_ro`로 확인했는데, 로컬 소켓은 pg_hba가 trust라 비밀번호 검사를 안 거침
- **위험**: 실제 앱 경로(호스트 5434, 비밀번호)가 동작하는지 미검증
- **해결**: 1단계 테스트에서 호스트 TCP 비밀번호 접속 성공, 틀린 비밀번호 거부 확인 (evidence.md). `agent_ro`로는 pg_hba를 읽을 수 없어 인증 방식 이름은 직접 확인 못 함

## 8. ruff format이 마크다운 안 코드 블록도 검사

- **증상**: `ruff format --check .`가 `docs/notes/stage0-libs.md`의 python 코드 블록 때문에 실패
- **해결**: 코드 블록 줄바꿈 수정. 문서에 python 코드 블록을 넣을 때도 포맷을 맞출 것

## 9. 도구 등록 목록 한 곳에 여러 에이전트가 쓰면 병합 충돌

- **상황**: 도구 3개를 에이전트 3개가 각자 worktree에서 동시에 구현
- **문제**: `server.py`에 도구 목록을 두면 모두 같은 줄 근처를 수정 → 병합 충돌이 거의 확실
- **해결**: `server.py`가 `steam_mcp/tools/` 모듈을 자동으로 찾아 각 모듈의 `register(server)` 호출. 도구 추가 시 공용 파일 수정 없음. 병렬 작업자는 새 파일만 추가하고 `docs/`·공용 파일은 오케스트레이터만 수정
- 공통 기반(1a)을 먼저 병합한 뒤 도구(1b)를 병렬로 나눈 것도 같은 이유

## 10. 오케스트레이터의 `.env` 읽기가 권한 분류기에 막힘

- **증상**: 호스트 접속 확인용 스크립트(`.env`를 읽음) 실행이 Claude Code auto mode 분류기에 거부됨
- **원인**: 비밀 파일 접근. CLAUDE.md의 "`.env`는 읽지 않는다" 규칙과도 일치
- **해결**: 오케스트레이터가 우회하지 않음. 접속 확인은 프로젝트 코드(config가 `.env`를 로드)의 pytest로 대체 → #7

## 11. 게임 이름이 영어 기본 이름으로만 저장됨

- **증상**: `dim_apps.name`은 Steam 기본 이름(대개 영어). "엘든 링" 검색은 결과 없음
- **완화**: `search_games` 설명에 "한국어 이름은 영어 공식 이름으로 바꿔 검색"을 명시해 모델이 변환하도록 함
- **확인 필요**: 2단계 평가에서 한국어 이름 질문의 도구 인자 정확도로 효과 측정
