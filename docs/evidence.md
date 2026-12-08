# 측정·검증 기록

포트폴리오와 README에 쓰는 수치는 **여기 기록된 것만** 쓴다. 항목마다 날짜·명령(또는 방법)·결과·조건을 남긴다.

## 데이터 범위 (0단계)

| 테이블 | 건수 | 최소 시각 | 최대 시각 | 확인일 |
|---|---|---|---|---|
| `dim_apps` | 202,540 | 2026-11-22 04:36:02+00 | 2026-11-26 11:37:50+00 | 2026-12-08 |
| `fact_price_intervals` | 213,996 | 2026-11-22 04:37:03+00 | 2026-11-26 11:31:49+00 | 2026-12-08 |
| `fact_review_summary_intervals` | 223,895 | 2026-11-22 04:37:03+00 | 2026-11-26 11:31:49+00 | 2026-12-08 |
| `fact_player_counts` | 900 | 2026-11-22 06:00:00+00 | 2026-11-26 12:00:00+00 | 2026-12-08 |
| `player_watchlist` | 202,547 | 2026-11-22 06:38:23+00 | 2026-11-26 12:00:00+00 | 2026-12-08 |
| 마트 `mart_*` (6개) | 없음 (테이블 미생성) | - | - | 2026-12-08 |

조건·방법
- 대상: steam_analysis 로컬 `analytics-postgres` (PostgreSQL 15.19), 컨테이너 `docker start`로 기동. AWS 이전 전 고정 스냅샷
- 명령: `scripts/sql/03_data_range.sql`, `scripts/sql/04_data_detail.sql`을 `agent_ro`로 실행
- 시각 기준 컬럼: `dim_apps` first_seen_at~last_seen_at, 구간 테이블 valid_from~last_seen_at, `fact_player_counts` collected_at, `player_watchlist` created_at~last_observed_at

세부 지표 (2026-12-08, `04_data_detail.sql`)

| 항목 | 값 |
|---|---|
| 목록에 있는 게임 (`dim_apps.is_listed`) | 202,517 (목록 제외 23) |
| 가격 구간이 있는 게임 / 그중 KR 가격 있음 | 201,661 / 119,572 |
| 가격·리뷰 스냅샷 시점 | 3개: 2026-11-22 04:37, 04:42(가격 1건·리뷰 71건), 2026-11-26 11:31 (UTC) |
| 11-22 → 11-26 사이 가격이 바뀐 게임 | 12,335 |
| 할인 구간(`discount_pct > 0`) / 할인 관측 게임 | 17,958 / 17,852 |
| 리뷰 요약 있는 게임 / 리뷰 1건 이상 / 요약이 바뀐 게임 | 201,661 / 124,183 / 22,184 |
| 동접자 수집 시점 | 3개: 2026-11-22 06:00(top100만), 07:00, 2026-11-26 12:00 |
| 동접자 수집 게임 | 401 (시점별 399~401, `status='ok'` 900건 전부) |
| 매시 수집 대상(`is_active`) / 관측값 있는 게임 | 2,107 / 3,401 |
| 비어 있는 구간 | 2026-11-22 07:00 ~ 2026-11-26 11:31 (약 4.2일, 모든 테이블 수집 없음) |

참고: 구 구조 테이블 (관리자 계정 읽기 전용 트랜잭션, `scripts/sql/05_legacy_range.sql`, 2026-12-08)

| 테이블 | 건수 | 기간 |
|---|---|---|
| `fact_price_history` | 400 (400개 게임) | 2026-11-11 하루 |
| `fact_concurrent_players` | 400 (400개 게임) | 2026-11-12 12:15 한 번 |
| `fact_review_daily` | 3,570 (게임 1개) | 2017-05-24 ~ 2026-11-13 |

권한 검증 (2026-12-08, `scripts/sql/02_verify_agent_ro.sql`)
- `agent_ro`: superuser·createdb·createrole·inherit 모두 false, `statement_timeout=5s`, SELECT 권한은 대상 5개 테이블만
- SELECT `dim_apps` 성공 (202,540행) / INSERT `dim_apps` → `permission denied` / 권한 밖 `fact_price_history` 조회 → `permission denied`
- 컨테이너 안에서 `psql -U agent_ro`로 로컬 소켓에 접속해 검증함. 이 소켓은 pg_hba가 trust라 비밀번호 확인 없이 들어감. 호스트 5434 포트로 들어오는 비밀번호(scram) 접속은 아직 확인하지 않음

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
