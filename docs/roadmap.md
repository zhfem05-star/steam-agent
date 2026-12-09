# 개발 로드맵

각 단계는 **완료 기준**을 모두 만족해야 다음 단계로 넘어간다. 단계가 끝나면 아래 진행 현황과 [evidence.md](evidence.md)를 갱신한다.
일정은 하루 작업량 기준 추정. MVP(0~5단계) 약 5일, 선택 단계 별도.

## 진행 현황

| 단계 | 내용 | 예상 | 상태 |
|---|---|---|---|
| 0 | 환경·데이터 확인 | 0.5일 | 완료 (2026-12-08) |
| 1 | MCP 서버 (데이터 도구) | 1일 | 완료 (2026-12-08) |
| 2 | 에이전트 + 평가 하네스 + 기준 점수 | 1일 | 완료 (2026-12-08, baseline 22/25) |
| 3 | 문서 RAG (`search_docs`) | 1일 | 완료 (2026-12-08, hit@3 10/10, 재평가 31/35) |
| 4 | 개선 루프 | 1일 | 진행 중 (2026-12-09 시작, 사용자 계획 승인) |
| 5 | 시연·문서 정리 → **포트폴리오 반영** | 0.5일 | 대기 |
| 6 | (선택) Cloud Run 배포 | 1~2일 | 대기 |
| 7 | (선택) 멀티 에이전트 A2A | 1~2일 | 대기 |

## 다음에 할 것 (2026-12-09 작업 중단 시점)

### 바로 다음: 4단계 시작 전 사용자 확인
4단계 계획을 제안했고 **사용자 승인 대기 중**이다. 특히 테스트 세트 v2를 새로 만드는 것은 평가 기준을 하나 더 두는 결정이라 확인 후 진행.

배경: 수동 검토 기준 에이전트 오답이 0건이다(baseline 22/25, 3단계 31/35의 실패는 모두 채점기 오탐, [evidence.md](evidence.md)·[troubleshooting.md](troubleshooting.md) 25). v1 세트로는 개선 효과를 보여 주기 어렵다.

제안한 순서
1. **채점기 v2**: 오탐 4건 수정 — 날짜형 정답은 ISO 문자열 비교(num-004), 도구 결과에 있는 수치·app_id는 근거 있음으로 인정(ref-002·005), 거절 판정 보강(ref-003, 애매한 것만 LLM 채점 표시 검토). 기존 트레이스(`traces/20261208T143755Z-75ac.jsonl`, `traces/20261208T145412Z-2356.jsonl`)를 **모델 호출 없이 재채점**해 v1 채점기 점수와 나란히 기록
2. **테스트 세트 v2** (`eval/cases_v2.yaml`, 30~40문항): 애매한 게임 이름, 여러 게임 비교, 가격·리뷰·동접자 혼합, 문서+데이터 동시 사용, 함정(관측 사이 값). 복수 정답 경로 허용(doc-010 교훈). v1은 수정 금지
3. v2 baseline → 실패 유형 분류(도구 선택 / 인자 / 해석 / 환각 / 검색) → **한 번에 한 가지 수정 → 재평가 → 기록, 최소 3회**
4. 거절 확인, 지연·토큰 점검 (질문마다 MCP 서버를 새로 띄우는 비용, troubleshooting 18)
- 예상 비용: 평가 1회 약 0.5달러, 4단계 합계 약 2~3달러 (**추정**)

### 다시 시작할 때 확인할 것
- 컨테이너: `docker start analytics-postgres` (분석 DB 스냅샷, 5434), `docker compose --env-file .env up -d docs-db` (문서 DB, 5436). Docker Desktop이 켜져 있어야 함
- 평가 모델은 `STEAM_AGENT_MODEL=gemini-3.6-flash` 고정 (baseline과 같은 모델끼리만 비교). `gemini-3.8-flash`는 2026-12-08에 503 혼잡 (troubleshooting 17)
- 프롬프트: v1 = baseline(도구 5개), v2 = v1 + 문서 검색(도구 6개). 4단계 수정은 v3부터
- 결제 연결됨(유료 등급). 대량 실행 전 사용자 확인 규칙은 그대로
- 전체 점검: `uv run ruff check . && uv run ruff format --check . && uv run pytest -q` (2026-12-08 기준 271 passed)

### 남은 미해결 항목
- [troubleshooting.md](troubleshooting.md): 13 (`claude -p` JSON 파싱), 14 (콘솔 한국어 로그 깨짐), 18 (MCP 기동 시간이 지연에 섞임), 25 (채점기 오탐)
- 문서 DB 검색용 읽기 전용 role 미생성 (지금은 소유자 계정 + 읽기 전용 세션)
- `search_docs` 유사도 하한 0.60은 표본 10개 기준 — v2 세트 결과로 재검토
- **GitHub push 안 함**: `origin` 연결만 됨, 로컬 `main` 커밋만 있음. push 전 비밀 값·개인정보 점검 필요 (5단계 또는 사용자 요청 시)

### 멀티 에이전트 운영 메모 (herdr)
- 오케스트레이터가 단계마다 `herdr worktree create`로 브랜치·워크스페이스를 만들고 `herdr agent start`로 Claude를 띄움. 병합 후 worktree·브랜치 정리
- 병렬 작업 전에 계약 문서(`docs/notes/stage*-contracts.md`)부터 커밋. **통합 지점(누가 연결하나)**도 계약에 넣기 (troubleshooting 30)
- 지시는 파일로 전달하고, `agent start` 직후 바로 보내지 말 것. 보낸 뒤 `working` 전환 확인 (troubleshooting 16)
- 보고 전문은 파일로 저장하게 함 (troubleshooting 23)

---

## 0단계. 환경·데이터 확인

사전 정보 (2026-12-08 확인)
- 로컬 분석 DB: steam_analysis `docker-compose-local.yml`의 `analytics-postgres` 서비스, 호스트 포트 `127.0.0.1:5434`. **이 서비스만** 기동 (Airflow는 띄우지 않음, 정기 수집은 AWS 서버가 담당)
- 복제본(5435)은 원본 기동이 필요해 쓰지 않음. 원본에 `agent_ro`로 접속
- steam_analysis `.env`는 읽지 않음. `agent_ro` 생성은 컨테이너 안 관리자 계정(`docker exec`, 컨테이너 환경 변수 사용)으로, 비밀번호는 생성 후 출력하지 않고 이 프로젝트 `.env`에 기록 (사용자가 다른 방식을 지정하면 그에 따름)
- 사용자 준비: Gemini API 키를 `.env`에 직접 입력, Docker Desktop 기동

- [x] `git init`, `.gitignore`(`.env`, `.venv`, `traces/`, `data/`) 확인
- [x] uv 설치, Python 3.12 가상환경, `pyproject.toml` 생성
- [x] 공식 문서로 최신 버전 확인 후 설치: `google-adk`, `mcp`, `psycopg[binary]`, `pgvector`, `pytest`, `ruff`
  - 확인할 것: ADK에서 MCP 도구 연결 방식(MCPToolset 등), 지원 Python 버전, Gemini 모델 이름·무료 한도
- [x] Gemini API 키 발급 → `.env` (사용자가 직접 입력)
- [x] steam_analysis 로컬 DB 기동 (분석 DB 컨테이너만), 읽기 전용 role `agent_ro` 생성
  - `GRANT SELECT` 대상 테이블만, `ALTER ROLE agent_ro SET statement_timeout = '5s'`
- [x] **데이터 범위 확인**: 테이블별 건수·최소/최대 시각 → [evidence.md](evidence.md) 기록
  - `dim_apps`, `fact_price_intervals`, `fact_review_summary_intervals`, `fact_player_counts`, `player_watchlist`, 마트 테이블
- [x] 확인 결과로 [design.md](design.md) 4절 도구 목록 확정 (데이터 없는 도구는 제외)
  - 결과: 스냅샷 4일(2026-11-22 ~ 11-26)로 진행. `get_player_trend`·`compare_discount_periods` 제외, `get_player_counts`로 대체

**완료 기준**: `agent_ro`로 접속해 SELECT 성공·INSERT 거부 확인, 데이터 범위 표 기록, 도구 목록 확정

> 남은 확인: SELECT·INSERT 검증은 컨테이너 안 소켓(trust)으로 했다. 호스트 5434 포트 비밀번호(scram) 접속은 1단계 첫 DB 테스트에서 확인한다.

## 1단계. MCP 서버

- [x] `src/steam_mcp/` MCPServer(mcp 2.x, 1.x의 FastMCP) 서버, stdio와 streamable HTTP 둘 다 실행 가능
- [x] 도구 구현: `get_data_coverage`, `search_games`, `get_price_history`, `get_review_summary`, `get_player_counts` (0단계에서 확정, [design.md](design.md) 4절)
- [x] 공통: 파라미터 바인딩, 인자 검증(기간 상한·limit), 구조화된 오류(`no_data`, `invalid_argument`, `out_of_coverage`), 가격 원 단위 변환
- [x] 도구 설명(docstring) 작성: 언제 쓰는지 · 인자 형식 · 반환 단위
- [x] pytest: 도구별 정상·경계·오류 케이스 (테스트용 소형 DB 또는 트랜잭션 롤백)
- [x] MCP Inspector로 도구 목록·호출 확인
- [x] Claude Code `.mcp.json`에 등록해 실제 호출 확인 (같은 서버를 다른 클라이언트에서도 쓰는 근거)

**완료 기준**: 테스트 통과, Inspector·Claude Code 양쪽에서 도구 호출 성공, 도구 표를 README에 정리

> 결과 (2026-12-08): pytest 107개 통과, Inspector CLI·Claude Code(`.mcp.json`) 호출 성공 → [evidence.md](evidence.md). 멀티 에이전트로 진행: 공통 기반 1개 → 도구 3개 병렬

## 2단계. 에이전트 + 평가 하네스

- [x] `src/steam_agent/` ADK `LlmAgent` + MCP 도구 연결, 시스템 프롬프트 v1 (`prompts/system_v1.md`)
- [x] 트레이스 기록: 질문·도구 호출(이름·인자·결과 크기·지연)·최종 답변·토큰 → `traces/*.jsonl`
- [x] `adk web`과 CLI에서 대화 확인
- [x] [evaluation.md](evaluation.md) 테스트 세트 v1 작성 (문서 질문 10개는 3단계에서 채점 활성화)
  - 수치 정답은 `truth_sql` 실행으로 고정
- [x] `eval/run.py` 규칙 채점 + 요약 출력
- [x] **기준 점수(baseline) 기록** → evidence.md

**완료 기준**: 평가 1회 전체 실행, 기준 점수와 실패 케이스 목록 기록. 이 단계에서는 점수를 올리려고 프롬프트를 고치지 않는다

## 3단계. 문서 RAG

- [x] 문서 DB(pgvector) 컨테이너 `docker-compose.yml`
- [x] 적재 스크립트 `scripts/ingest_docs.py`: steam_analysis `docs/*.md`·README → 제목 단위 분할 → 임베딩 → `doc_chunks` (커밋 SHA 기록)
- [x] `search_docs` 도구 추가 (k 상한, 유사도 하한, 출처 반환)
- [x] 검색만 따로 평가: 문서 질문 10개 hit@1·hit@3
- [x] 분할 방식 비교 1회 (제목 단위 vs 고정 길이) → 결과와 선택 이유 기록

**완료 기준**: 문서 질문 채점 포함 전체 평가 재실행, hit@k와 분할 비교 결과 기록

> 결과 (2026-12-08): heading hit@1 8/10·hit@3 10/10, fixed 8/10·9/10 → heading 채택. 전체 재평가(프롬프트 v2) 31/35, docs 10/10 → [evidence.md](evidence.md)

## 4단계. 개선 루프

- [x] 실패 케이스 유형 분류 (도구 선택 / 인자 / 해석 / 환각 / 검색) — 세트 v2 baseline 35/37, 검색 실패 1·거절 규칙 1
- [ ] 한 번에 한 가지씩 수정 → 같은 세트로 재평가 → 기록 (최소 3회)
- [ ] 범위 밖·데이터 없음 질문 거절 확인
- [ ] 지연·토큰 확인, 필요하면 도구 반환 크기 축소

**완료 기준**: 개선 전후 점수, 수정 내역 3건 이상과 각각의 효과가 evidence.md에 있음

## 5단계. 시연·정리 → 포트폴리오

- [ ] README: 목적, 구조도, 도구 표, 실행 방법, 평가 결과, 한계
- [ ] 시연 캡처: `adk web` 대화 + 도구 호출 트레이스 화면, 대표 질문 1건
- [ ] GitHub 공개 레포로 push (비밀 값 없는지 확인 후, 사용자 승인)
- [ ] ppt-agents `slides/companies/megazone.md` PART 02 채우기 (evidence.md 수치만 사용)

**완료 기준**: 처음 보는 사람이 README만 보고 실행 가능, 포트폴리오 PART 02 점선 상자 0개

## 6단계 (선택). Cloud Run 배포

- [ ] 배포용 데모 DB 결정: 스냅샷 일부만 담은 소형 DB (비용·노출 범위 최소화)
- [ ] 컨테이너 이미지, Secret Manager로 API 키 주입, 최소 권한 서비스 계정
- [ ] 인증 없는 공개 금지 (IAP 또는 토큰), 예산 알림
- [ ] 배포 후 평가 세트 일부 재실행

**완료 기준**: 배포 URL에서 대표 질문 성공, 비용 상한 설정, 배포 절차 문서화

## 7단계 (선택). 멀티 에이전트 A2A

- [ ] 리포트 작성 에이전트 분리 (질의 결과 → 짧은 분석 리포트)
- [ ] ADK A2A로 질의 에이전트 ↔ 리포트 에이전트 연결
- [ ] 단일 에이전트 대비 장단점 기록

**완료 기준**: A2A 호출 트레이스 1건, 비교 기록
