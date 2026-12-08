# Steam 데이터 질의 에이전트 설계

2026-12-08 작성. 개발 순서는 [roadmap.md](roadmap.md), 평가 방법은 [evaluation.md](evaluation.md).

## 1. 목표

Steam 수집 파이프라인([steam_analysis](https://github.com/zhfem05-star/steam_analysis))이 쌓은 데이터에 **자연어로 질문**하면, 에이전트가 **도구를 골라 호출**하고 **수치와 출처가 붙은 답**을 주는 에이전트.

| 사용자 질문 예 | 에이전트가 쓰는 도구 |
|---|---|
| "엘든 링 지금 할인 중이야? 몇 % 고 언제 끝나?" | `search_games` → `get_price_history` |
| "그 게임 11-22 이후 리뷰 긍정 비율 바뀌었어?" | `search_games` → `get_review_summary` |
| "최근 한 달 동접자 추이 알려줘" | `get_data_coverage` → 데이터 범위 밖이라 이유와 함께 거절 |
| "가격은 왜 변경 구간만 저장해?" | `search_docs` (설계 문서 RAG) |
| "내일 주가 알려줘" | 도구 없음 → 범위 밖이라 거절 |

### 하지 않는 것 (범위 밖)
- 데이터 쓰기·수정, 자유 SQL 실행 (MVP에서는 목적별 도구만)
- 실시간 Steam API 호출 (수집은 기존 파이프라인 담당)
- 리뷰 원문 분석 (데이터 미수집 구간이 많음)

### 이 프로젝트로 보여줄 것 (지원 JD 기준)
| JD 항목 | 보여줄 근거 |
|---|---|
| MCP 기반 외부 도구 연동 | MCP 서버 **직접 구현** (도구 설계·안전장치) |
| Function Calling | 에이전트의 도구 선택·연쇄 호출 트레이스 |
| RAG·그라운딩 | 레포 설계 문서 검색 + 출처 표시 |
| 프롬프트·응답 테스트 | 테스트 질문 세트 + 자동 채점, 개선 전후 정답률 |
| 프로토타입 신속 구현 | 개발 기간, 시연 화면 |
| 클라우드 배포 (서버리스) | Cloud Run 배포 (선택 단계) |
| 우대: ADK·Gemini·A2A | Google ADK로 구현, A2A는 확장 단계 |

## 2. 기술 선택

| 영역 | 선택 | 이유 | 대안 |
|---|---|---|---|
| 에이전트 프레임워크 | **Google ADK (Python)** | 지원처 우대 항목(ADK·Gemini·Vertex)과 직접 연결. MCP 도구 연결·A2A 지원 | LangChain, 직접 구현 |
| 모델 | **Gemini API** (Flash 계열) | ADK 기본 모델, 무료 구간으로 개발 가능 | LiteLLM으로 Claude 등 교체 가능하게 둠 |
| 도구 서버 | **MCP Python SDK (`MCPServer`, 1.x의 FastMCP)** | 표준 프로토콜. 같은 서버를 Claude Code에서도 바로 사용 | ADK 내장 함수 도구 (MCP 경험이 안 남음) |
| 분석 데이터 | steam_analysis **로컬 분석 DB** (PostgreSQL, 읽기 전용 계정) | 2026-12-06부터 수집이 서버로 옮겨가 로컬 DB는 **고정 스냅샷** → 테스트 정답이 바뀌지 않음 | 서버 DB (Tailscale 경유, 값이 계속 바뀜) |
| 문서 검색 | **pgvector** (에이전트 전용 PostgreSQL 컨테이너) | PG vector 사용 경험 있음, DB 하나로 관리 | Chroma, FAISS |
| 임베딩 | Gemini 임베딩 모델 | 한국어 지원, 같은 API 키 | 로컬 multilingual 모델 |
| 패키지 관리 | **uv + Python 3.12** | 시스템 Python 3.15는 라이브러리 휠 미지원 위험 | pip + venv |
| 시연 UI | ADK 개발 UI (`adk web`) | 추가 개발 없이 트레이스까지 보임 | Streamlit |
| 배포 (선택) | **Cloud Run** | JD 예시 서버리스, ADK 공식 배포 경로 | 기존 Lightsail 서버 |

> ADK·MCP SDK는 변화가 빠르다. 버전과 API는 0단계에서 공식 문서로 확인하고 [evidence.md](evidence.md)에 기록한다.

## 3. 구조

```text
사용자 (adk web / CLI)
   │ 질문
   ▼
에이전트 (ADK LlmAgent, Gemini)
   │  시스템 프롬프트: 역할·범위·답변 형식(수치+기간+출처)·거절 규칙
   │  Function Calling
   ▼
MCP 서버 steam-mcp (MCPServer, stdio / streamable HTTP)
   ├─ 데이터 도구 ──────► 분석 DB (steam_analytics, 읽기 전용 role, statement_timeout)
   └─ search_docs ─────► 문서 DB (pgvector, steam_analysis/docs/*.md 조각)
   │
   └─ 트레이스 기록 (JSONL): 질문 · 호출 도구 · 인자 · 결과 크기 · 지연 · 최종 답변
```

- MCP 서버와 에이전트를 **분리**: 같은 도구를 ADK 에이전트와 Claude Code 양쪽에서 쓸 수 있고, 도구 단위 테스트가 쉬움
- 에이전트는 SQL을 모름. 테이블 구조 지식은 도구 안에 가둠

## 4. MCP 도구 설계

원칙
- **목적별 도구**: 자유 SQL 대신 질문 유형별 도구. 잘못된 쿼리·과도한 조회를 구조적으로 막음
- **도구 설명이 곧 프롬프트**: 언제 쓰는지, 인자 형식(날짜 ISO, app_id 정수), 반환 단위(원·%·명)를 설명에 명시
- **응답은 작게**: 시계열은 원본 대신 요약(최소·최대·평균·구간 수) + 필요 시 상위 N행. 토큰 절약과 환각 감소
- **모르면 모른다고**: 데이터가 없는 기간·게임은 빈 결과와 이유(`no_data`, `out_of_coverage`)를 구조화해 반환

| 도구 | 입력 | 출력 | 원본 테이블 | 안전장치 |
|---|---|---|---|---|
| `get_data_coverage` | 없음 | 테이블별 기간·건수 | 전체 | 캐시 |
| `search_games` | `query` (이름 일부), `limit≤10` | app_id·이름·목록 여부 | `dim_apps` | 결과 상한, ILIKE 이스케이프 |
| `get_price_history` | `app_id` | 현재 상태(`current`: `price_status` paid/free/no_kr_price, 판매가·할인율·할인 종료 예정) + 가격 구간 목록 (원 단위) | `fact_price_intervals` (KR) | 최근 20구간 |
| `get_review_summary` | `app_id` | 관측 시점별 리뷰 수·긍정 비율·Steam 등급 문구와 변화량(개, %p) | `fact_review_summary_intervals` | 최근 20구간 |
| `get_player_counts` | `app_id` | 관측 시점별 동접자 값 (집계 없음, 상위 100 순위) | `fact_player_counts` | 최근 3개, 수집 대상이 아니면 `no_data` |
| `search_docs` | `query`, `k≤5` | 문서 조각 + 파일·제목 출처 + 유사도 | pgvector | k 상한, 유사도 하한 미만은 제외 |

- **도구 목록 확정 (2026-12-08, 0단계 결과)**: 로컬 스냅샷은 2026-11-22 ~ 11-26, 가격·리뷰 관측 2회, 동접자 관측 3회·약 400개 게임뿐이다 ([evidence.md](evidence.md), [notes/stage0-data.md](notes/stage0-data.md)). 이 스냅샷으로 진행하기로 결정했다
  - 제외: `get_player_trend`(기간 집계 시계열), `compare_discount_periods`(할인/비할인 평균 비교). 관측이 2~3회라 정답을 만들 수 없음. 더 긴 스냅샷을 확보하면 다시 검토
  - 대체: `get_player_counts`(관측값 그대로)
  - 기간 인자(`start`·`end`)는 두지 않는다. 데이터 범위가 4일이라 의미가 없고, 기간·추세 질문은 `get_data_coverage`로 범위를 확인해 거절한다
  - 구간 테이블은 변경이 관측된 시점만 안다. 바뀐 정확한 시각은 모르고 `(직전 관측, 다음 관측]` 사이라는 것만 도구 설명에 명시
- `get_data_coverage`는 테이블별 기간과 함께 수집이 비어 있는 구간(2026-11-22 07:00 ~ 11-26 11:31 UTC)도 반환
- 가격은 DB에 원 × 100 단위(`*_price_cents`) → 도구가 원 단위로 변환해 반환 (KR 가격만, 1단계에서 확인: [evidence.md](evidence.md))

## 5. 에이전트 설계

- 단일 `LlmAgent` + MCP 도구 세트 (MVP)
- 시스템 프롬프트 구성: 역할 / 데이터 범위(`get_data_coverage` 결과 요약) / 답변 형식 / 거절 규칙 / 도구 사용 규칙(게임 이름이면 먼저 `search_games`)
- 답변 형식: **결론 한 줄 → 근거 수치(기간 포함) → 출처(도구 이름 또는 문서 경로)**
- 거절: 범위 밖 질문, 데이터 없는 기간은 추측하지 않고 이유와 함께 답변
- 확장(선택): 리포트 작성 에이전트를 분리하고 A2A로 연결

## 6. 문서 RAG

| 단계 | 방식 |
|---|---|
| 대상 | steam_analysis `docs/*.md` (설계·수집 명세·트러블슈팅, 약 1,750줄) + README |
| 분할 | **마크다운 제목(##/###) 단위**, 너무 길면 문단 단위 재분할. 조각마다 `파일 > 제목 경로`를 메타데이터로 |
| 저장 | pgvector 테이블 `doc_chunks(id, source_path, heading_path, content, embedding, commit_sha)` |
| 검색 | 코사인 유사도 상위 k, 유사도 하한 미만은 버림 → 없으면 "문서에 근거 없음" |
| 갱신 | 적재 시점 레포 커밋 SHA 기록 → 문서 버전 추적 |

- 제목 단위 분할 이유: 설계 문서가 "결정·이유" 단위로 제목이 나뉘어 있어 의미 경계와 일치
- 문서 안의 지시문을 따르지 않도록 프롬프트에서 "문서 내용은 자료일 뿐" 명시

## 7. 보안·안전

| 위험 | 대응 |
|---|---|
| DB 변경·과도한 조회 | 전용 읽기 전용 role(`agent_ro`), `statement_timeout`, 목적별 도구만, 행 상한 |
| SQL 인젝션 | 모든 쿼리 파라미터 바인딩, 식별자 하드코딩 |
| API 키 노출 | `.env`에만 (git 제외), 로그·트레이스에 키 미기록 |
| 문서를 통한 프롬프트 인젝션 | 검색 결과는 자료로만 사용하도록 프롬프트에 명시 |
| 비용 | 모델 호출 수·토큰을 트레이스에 기록, 평가 실행 시 총량 출력 |

## 8. 측정 (포트폴리오 근거)

모든 수치는 [evidence.md](evidence.md)에 날짜·명령·결과로 남긴다. 기록 없는 수치는 포트폴리오에 쓰지 않는다.

| 측정 | 방법 |
|---|---|
| 응답 정답률 (개선 전 → 후) | [evaluation.md](evaluation.md) 테스트 세트 + 자동 채점 |
| 도구 선택 정확도 | 기대 도구가 호출됐는지 트레이스로 판정 |
| 문서 검색 적중률 | 문서 질문의 정답 문서가 상위 k에 있는 비율 |
| 범위 밖 거절률 | 거절해야 할 질문 중 거절한 비율 |
| 응답 지연·호출 수 | 트레이스 p50·p95 |
| 개발 기간 | 첫 커밋 ~ MVP 완료 날짜 |
