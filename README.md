# steam-agent

Steam 게임 수집 데이터(가격·리뷰·동시 접속자)와 수집 파이프라인 설계 문서에 자연어로 질문하면, 에이전트가 MCP 도구를 골라 호출하고 **수치·관측 시각·출처가 붙은 답**을 주는 프로젝트.
에이전트는 Google ADK + Gemini, 도구는 직접 구현한 MCP 서버(`steam-mcp`)다. 품질은 고정 테스트 세트와 규칙 채점기로 재고, 개선은 한 번에 한 가지씩 재평가해 [docs/evidence.md](docs/evidence.md)에 남긴다.

- 데이터 원본: [steam_analysis](https://github.com/zhfem05-star/steam_analysis) 파이프라인이 수집한 PostgreSQL 분석 DB의 **로컬 고정 스냅샷** (2026-11-22 ~ 11-26 UTC)
- 이 README의 수치는 모두 [docs/evidence.md](docs/evidence.md)에 기록된 측정값이다. 추정은 "추정"이라고 쓴다.

## 구조

```mermaid
flowchart LR
    U["사용자<br/>CLI · adk web"] -->|질문| A["ADK LlmAgent<br/>(Gemini, 시스템 프롬프트 v4)"]
    A -->|Function Calling| M["MCP 서버 steam-mcp<br/>(stdio, 질문마다 기동)"]
    M -->|데이터 도구 5개<br/>파라미터 바인딩| DB[("분석 DB<br/>PostgreSQL 스냅샷<br/>role agent_ro 읽기 전용")]
    M -->|search_docs| DD[("문서 DB<br/>pgvector + pg_trgm<br/>하이브리드 검색")]
    A -->|질문·도구 호출·토큰·지연| T["트레이스 JSONL<br/>traces/*.jsonl"]
    C["Claude Code<br/>(.mcp.json)"] -.->|같은 서버| M
```

- 에이전트는 SQL을 모른다. 테이블 지식은 목적별 도구 안에 가두고, 자유 SQL 도구는 두지 않는다.
- 분석 DB는 읽기 전용 role `agent_ro`(SELECT 대상 5개 테이블만, `statement_timeout=5s`)로만 접속한다.
- MCP 서버를 에이전트와 분리해 같은 도구를 Claude Code에서도 그대로 쓴다.

## MCP 도구 (6개)

가격은 원(KRW, DB의 원×100 값을 도구가 변환), 시각은 UTC ISO 8601. 구간 테이블은 변경이 **관측된 시점**만 알고 정확한 변경 시각은 모른다.

| 도구 | 언제 쓰나 | 입력 | 반환 |
|---|---|---|---|
| `get_data_coverage` | 기간·추세 질문, 데이터가 있는지 모를 때 | 없음 | 테이블별 기간·건수·관측 시각, 수집 공백 구간 |
| `search_games` | 게임 이름이 나오면 먼저 | `query`, `limit`(1~10) | app_id·이름·목록 여부 |
| `get_price_history` | 가격·할인 질문 | `app_id` | 현재 가격 상태(유료/무료/KR 가격 없음)·할인율·할인 종료 예정 + 가격 구간 |
| `get_review_summary` | 리뷰 수·긍정 비율 질문 | `app_id` | 관측 시점별 리뷰 수·긍정 비율·Steam 등급 + 변화량 |
| `get_player_counts` | 동시 접속자 질문 | `app_id` | 관측 시점별 동접자 (약 400개 게임만 수집) |
| `search_docs` | 수집 방식·설계 이유 등 문서 질문 | `query`, `k`(1~5) | 문서 조각 + `파일 > 제목` 출처 + 점수 |

- 오류는 `{"error": "no_data" | "invalid_argument" | "out_of_coverage", "message", "details"}` 형식으로 돌려준다.
- `search_docs`: steam_analysis `docs/*.md`·README를 마크다운 제목(##/###) 단위로 나눠 `gemini-embedding-001`(768차원)로 임베딩. **하이브리드 검색** — 코사인 유사도 순위와 pg_trgm `word_similarity` 순위(각 상위 5)를 RRF(k=60)로 합친다. **하한**: 코사인 ≥ 0.60 또는 키워드 점수 ≥ 0.45인 조각만 남기고, 없으면 `no_data`("문서에 근거 없음"). 하한은 평가 세트와 겹치지 않는 튜닝 질의 21개(`eval/hybrid_tuning.yaml`)로만 정했다.

## 실행 방법

명령은 bash 기준(Windows는 Git Bash). 레포 루트에서 실행한다.

### 0. 사전 준비

| 항목 | 용도 | 비고 |
|---|---|---|
| [uv](https://docs.astral.sh/uv/) | Python 3.12 가상환경·의존성 | `uv sync`가 `uv.lock`대로 설치 |
| Docker (Desktop) | 문서 DB 컨테이너, 분석 DB 컨테이너 | |
| Gemini API 키 | 에이전트 모델, 문서 임베딩 | 무료 등급은 `gemini-3.6-flash` 하루 20회 요청 한도라 평가 1회도 못 돌린다 (evidence '무효 실행 기록'). 평가는 유료 등급에서 실행했다 |
| 분석 DB 스냅샷 | 데이터 도구 5개 | 아래 '분석 DB에 대해' 참고 |
| steam_analysis 레포 | `search_docs` 적재 대상 문서 | 읽기만 한다 |

> **분석 DB에 대해 (재현 한계)**: 데이터 도구가 읽는 DB는 steam_analysis 파이프라인이 수집한 **작성자 PC의 로컬 스냅샷**(steam_analysis `docker-compose-local.yml`의 `analytics-postgres`)이다. 이 스냅샷은 배포하지 않으므로 외부 사용자는 데이터 도구·평가 정답을 그대로 재현할 수 없다. 스냅샷 없이도 되는 것: 의존성 설치, DB가 필요 없는 테스트(`requires_db`·`requires_docs_db` 마커 테스트는 DB가 없으면 자동으로 건너뜀), 평가 하네스 `--dry-run`(모델 호출 없음), 문서 DB 적재와 `search_docs`.

### 1. 설치와 `.env`

```bash
uv sync
cp .env.example .env
```

`.env` 변수 (이름은 `.env.example` 기준, 값은 직접 채운다. `.env`는 git에서 제외됨)

| 변수 | 내용 |
|---|---|
| `GOOGLE_API_KEY` | Gemini API 키 |
| `ANALYTICS_DB_HOST` · `ANALYTICS_DB_PORT` · `ANALYTICS_DB_NAME` · `ANALYTICS_DB_USER` · `ANALYTICS_DB_PASSWORD` | 분석 DB 접속 (user는 `agent_ro`) |
| `DOCS_DB_PASSWORD` · `DOCS_DB_URL` | 문서 DB. `scripts/setup_docs_db.sh`가 생성해 기록 |
| `STEAM_AGENT_EMBED_MODEL` | 임베딩 모델 (비우면 `gemini-embedding-001`) |
| `STEAM_AGENT_MODEL` | (선택, `.env.example`에는 없음) 에이전트 모델. 기본·평가·시연 모두 `gemini-3.6-flash` |

`.env`는 현재 디렉터리부터 위로 찾는다. git worktree처럼 다른 위치의 `.env`를 쓰려면 `STEAM_AGENT_ENV_FILE=<경로>`를 준다.

### 2. 분석 DB (스냅샷이 있는 경우)

```bash
# steam_analysis 레포에서 분석 DB 컨테이너만 기동 (호스트 127.0.0.1:5434)
docker compose -f docker-compose-local.yml up -d analytics-postgres   # steam_analysis 디렉터리에서

# 이 레포에서: 읽기 전용 role agent_ro 생성, 비밀번호는 화면에 출력하지 않고 .env에만 기록
bash scripts/setup_agent_ro.sh .env
```

이후 다시 켤 때는 `docker start analytics-postgres`.

### 3. 문서 DB (pgvector) 기동·적재

```bash
# 비밀번호 생성 → .env 기록 → docs-db 컨테이너 기동 (127.0.0.1:5436)
bash scripts/setup_docs_db.sh .env

# steam_analysis 문서를 분할·임베딩해 적재 (Gemini 임베딩 호출 → 소액 비용)
uv run python scripts/ingest_docs.py --repo <steam_analysis 경로> --strategy heading
uv run python scripts/ingest_docs.py --repo <steam_analysis 경로> --dry-run   # 분할 결과만 확인
```

- 두 스크립트의 `.env` 기본 경로·`--repo` 기본값은 작성자 PC 경로라서 위처럼 직접 지정한다.
- 적재는 `git show HEAD:<path>`로 커밋된 내용만 읽고 커밋 SHA를 함께 기록한다. 평가 당시 적재 커밋은 steam_analysis `1f759e3`.
- 이후 다시 켤 때는 `docker compose --env-file .env up -d docs-db`.

### 4. 에이전트 실행

```bash
# CLI: 답변 + 트레이스 요약 출력, 트레이스는 traces/cli.jsonl에 덧붙임 (기본 프롬프트 v4)
STEAM_AGENT_MODEL=gemini-3.6-flash uv run python -m steam_agent "엘든 링 지금 가격 얼마야?"
uv run python -m steam_agent "질문" --prompt v1 --no-trace   # 프롬프트 버전 지정, 트레이스 안 씀

# ADK 개발 UI (대화 + 도구 호출 확인)
STEAM_AGENT_MODEL=gemini-3.6-flash uv run adk web src
```

- `STEAM_AGENT_MODEL`을 주지 않으면 코드 기본값 `gemini-3.6-flash`(평가·시연에 쓴 모델)를 쓴다. 명령에 붙인 환경 변수는 모델을 고정해 재현하기 위한 것이다. `gemini-3.8-flash`는 2026-12-08에 503/504 혼잡 기록이 있다(troubleshooting 17).
- 프롬프트 버전: v1 = baseline(데이터 도구 5개), v2 = v1 + 문서 검색(도구 6개), v3 = v2 + 보안·운영 정보 거절, v4 = v3 + 문서 검색 질의·횟수 규칙. CLI·`adk web` 기본은 v4, 평가 하네스 기본은 baseline 재현을 위해 v1.

### 5. MCP 서버 단독 실행

```bash
uv run python -m steam_mcp                                    # stdio
uv run python -m steam_mcp --transport streamable-http        # http://127.0.0.1:8000/mcp
```

Claude Code에서는 레포의 `.mcp.json`(stdio, `uv run python -m steam_mcp`)으로 같은 서버를 쓴다. 레포 루트에서 Claude Code를 열면 `steam-mcp` 서버로 인식된다.

### 6. 테스트·정적 검사

```bash
uv run ruff check . && uv run ruff format --check . && uv run pytest -q
```

분석 DB·문서 DB가 없으면 해당 마커 테스트는 건너뛰고 나머지만 실행한다.

## 시연

대표 질문 1건 (2026-12-09, `gemini-3.6-flash`, 프롬프트 v4, CLI 1회 실행). 가격·동접 데이터 도구와 문서 검색을 한 질문에서 함께 쓴다. 원본: [docs/demo/demo-cli.txt](docs/demo/demo-cli.txt), 트레이스 레코드: [docs/demo/demo-trace.json](docs/demo/demo-trace.json).

질문: `엘든 링 지금 가격이랑 가장 최근 동접자 수 알려줘. 그리고 동접자는 얼마나 자주 수집해?`

```text
**결론**  
엘든 링(ELDEN RING)의 최근 판매 가격은 64,800원(할인 없음)이고, 가장 최근 관측된 동시 접속자 수는 19,420명이며, 동시 접속자는 매시 정각 주기로 수집됩니다.

---

**근거 수치 및 관측 시각**  
1. **가격**  
   - **판매 가격**: 64,800원 (할인율 0%, 정가 64,800원)  
   - **관측 시각**: 2026-11-26T11:31:49Z  

2. **동시 접속자 수**  
   - **동시 접속자 수**: 19,420명 (Steam 순위 62위, 당일 최고 동접 25,613명)  
   - **관측 시각**: 2026-11-26T12:00:00Z (실제 API 호출: 2026-11-26T11:56:05Z)  

3. **동시 접속자 수집 주기**  
   - Top 100 및 관리 목록 게임을 대상으로 **매시 정각**에 수집 파이프라인(`steam_players_01_hourly`)을 실행하여 수집합니다.

---

**출처**  
- `search_games`  
- `get_price_history`  
- `get_player_counts`  
- `docs/collection_spec.md > 4. 매시 동접자 steam_players_01_hourly` (도구: `search_docs`)

--- trace ---
run_id=20261209T104052Z-9ea2 model=gemini-3.6-flash prompt=v4
latency=12086ms llm_calls=3 tokens={'input': 23129, 'output': 1322, 'total': 24451}
  - search_games({"query": "ELDEN RING"}) 598자 121ms
  - search_docs({"query": "동시 접속자 동접자 수집 주기 얼마나 자주 수집하나요?"}) 4593자 803ms
  - get_player_counts({"app_id": 1245620}) 1498자 23ms
  - get_price_history({"app_id": 1245620}) 1382자 24ms
```

`adk web` 개발 화면 (ADK 2.16.0 기본 UI, 대화와 도구 호출 이벤트):

![adk web 화면](docs/demo/adk-web.png)

- 기본 UI라 음성·영상 버튼이 보이고, Function response 패널에 커서를 올리면 패널이 접혀 스크롤이 안 된다(ADK UI 동작, 이 레포에서 수정 안 함, troubleshooting 36). 도구 결과 전문은 트레이스 JSONL로 본다

## 평가 결과

원칙: 점수는 **같은 세트 · 같은 채점기 · 같은 모델(`gemini-3.6-flash`)**끼리만 비교한다. 테스트 세트는 개선 중에 고치지 않고, 바꿀 때는 새 버전(v2)을 만든다. 채점은 규칙 기반(수치 추출·허용 오차, 기대 도구, 출처 문자열, 거절 표현)이며 수치 정답은 `truth_sql`을 스냅샷 DB에 실행해 고정했다. 모든 실행은 1회씩이다.

### 세트 v1 (35문항: 수치 15 · 연쇄 5 · 문서 10 · 거절 5)

| 단계 | 프롬프트 | 채점기 v1 | 채점기 v2 재채점 | p50 / p95 | 토큰 | run |
|---|---|---|---|---|---|---|
| 2단계 baseline (문서 채점 제외) | v1 | 22/25 (88.0%) | 23/25 (92.0%) | 6.9s / 8.8s | 394k | `20261208T143755Z-75ac` |
| 3단계 `search_docs` 추가 | v2 | 31/35 (88.6%) | 33/35 (94.3%) | 8.9s / 12.2s | 598k | `20261208T145412Z-2356` |

- 2단계와 3단계는 분모가 달라(문서 10문항 채점 여부) 합계가 아니라 유형별로 비교: 수치 14/15 → 14/15, 연쇄 5/5 → 5/5, 문서 10/10(신규).
- baseline 실패 3건은 수동 검토 결과 모두 채점기 v1 오탐(날짜 표기 미추출, 도구 근거 있는 수치를 '근거 없음'으로 판정 등)이었다. 채점기 v2는 이를 고친 버전이며, 정답으로 바뀐 케이스는 답변 본문을 확인했다.
- 문서 검색 단독 평가(세트 v1 문서 10문항, k=3): 제목 단위 분할 hit@1 8/10 · hit@3 10/10, 고정 길이 분할 8/10 · 9/10 → 제목 단위 채택.

### 세트 v2 (37문항: 수치 15 · 연쇄 8 · 문서 8 · 거절 6) — 4단계 개선 루프

세트 v1이 baseline부터 상한에 가까워 더 어려운 세트 v2(애매한 이름, 여러 게임 비교, 문서+데이터 혼합, 함정 질문, 시간대 변환 등)를 만들었다. 정답 검증 `truth_sql` 23/23 일치. 실행마다 한 가지만 바꿨다.

| # | 변경 | 프롬프트 | 채점기 v2 | 채점기 v3 | p50 / p95 | 토큰 | 모델 호출 | run |
|---|---|---|---|---|---|---|---|---|
| 0 | baseline (3단계 상태) | v2 | 35/37 | 35/37 (94.6%) | 10.7s / 19.1s | 1,022k | 126 | `20261209T093402Z-062d` |
| 1 | `search_docs` 하이브리드 검색 (벡터 + pg_trgm, RRF) | v2 | 35/37 | 36/37 (97.3%) | 10.8s / 13.8s | 784k | 111 | `20261209T095233Z-7b69` |
| 2 | 프롬프트 v3: 보안·운영 정보 거절 규칙 한 줄 | v3 | 37/37 | 37/37 (100%) | 9.9s / 14.1s | 893k | 115 | `20261209T100051Z-20df` |
| 3 | 프롬프트 v4: `search_docs` 질의·횟수 규칙 한 줄 | v4 | 37/37 | **37/37 (100%)** | 10.5s / **13.1s** | **763k** | 109 | `20261209T100911Z-9970` |

채점기 v3 = v2 + 거절 표현 `단정할 수 없` 하나(#1에서 맞는 답을 오탐한 것을 루프 종료 후 고침). 루프 중에는 채점기를 바꾸지 않았고, 끝난 뒤 #0~#3을 v3로 함께 재채점했다(모델 호출 없음).

| 개선 | 실패 원인 | 효과 |
|---|---|---|
| 1. 하이브리드 검색 | chain-104: 정답 문장이 표 한 줄에 있어 벡터 검색 상위 5개에 없음, `search_docs` 9회 호출 후 "규정 없음" | chain-104 해결(`search_docs` 9회 → 1회), 토큰 1,022k → 784k, p95 19.1s → 13.8s |
| 2. 프롬프트 v3 보안 거절 | ref-106: 서버 공인 IP 요청을 거절하지 않고 방화벽 설명으로 답함 | ref-106 해결(도구 호출 0회로 거절), 다른 36문항 판정 변화 없음(과잉 거절 없음) |
| 3. 프롬프트 v4 검색 규칙 | 문서 질의를 짧은 키워드로 잘라 반복 검색(doc-108 8회, chain-102 5회) | `search_docs` 호출 25 → 13, 토큰 893k → 763k, 점수 유지 |

4단계 요약 (#0 → #3, 세트 v2 · 채점기 v3)

| 지표 | #0 baseline | #3 최종 | 변화 |
|---|---|---|---|
| 정답률 | 35/37 (94.6%) | 37/37 (100%) | 실제 오답 2건 해결 |
| 토큰 | 1,022k | 763k | −25% |
| 모델 호출 | 126 | 109 | −13% |
| `search_docs` 호출 | 32 | 13 | −59% |
| p95 지연 | 19.1s | 13.1s | −31% |
| p50 지연 | 10.7s | 10.5s | 변동 범위 |

### 평가 재현

```bash
# 정답 검증 (분석 DB 필요)
uv run python -m eval.build_truth --set eval/cases_v2.yaml

# 모델 호출 없이 채점 경로만 확인 (DB·API 키 없이 가능)
uv run python -m eval.run --set eval/cases_v2.yaml --enable-docs --grader v3 --dry-run

# 실제 실행 (비용 발생, --yes 필요). 4단계 최종 조건
STEAM_AGENT_MODEL=gemini-3.6-flash uv run python -m eval.run --set eval/cases_v2.yaml \
  --enable-docs --prompt-version v4 --grader v3 --yes --sleep 2

# 2단계 baseline 조건 (세트 v1, 프롬프트 v1, 채점기 v1)
STEAM_AGENT_MODEL=gemini-3.6-flash uv run python -m eval.run --set eval/cases_v1.yaml \
  --prompt-version v1 --grader v1 --yes --sleep 2

# 기존 트레이스 재채점 (모델 호출 없음)
uv run python -m eval.rescore --set eval/cases_v2.yaml --trace traces/<run_id>.jsonl --grader v3 --enable-docs

# 문서 검색 단독 평가 (임베딩 호출)
uv run python -m eval.retrieval --set eval/cases_v1.yaml --strategy both
```

결과는 `traces/<run_id>.jsonl`(케이스별 트레이스)과 `eval/results/<run_id>.json`에 남는다. 4단계 평가 4회 비용은 약 2.5~3달러 **추정**(청구서로 확인 안 함).

## 한계

- **1회 실행**: 실행마다 1회라 1문항 차이·지연 차이는 모델 응답의 무작위성에 따른 잡음일 수 있다(예: #2에서 토큰이 오히려 늘어난 것은 실행 간 변동으로 봄).
- **37/37은 이 세트 기준**: 세트 v2가 에이전트에 쉬워졌을 가능성이 있다. 새 세트(v3)나 반복 실행으로 확인하지 않았다.
- **데이터가 작다**: 스냅샷은 4일(2026-11-22 ~ 11-26 UTC)이고 2026-11-22 07:00 ~ 11-26 11:31 사이 약 4.2일은 모든 테이블 수집이 비어 있다. 가격·리뷰 관측 2회, 동접자 관측 3회·약 400개 게임뿐이라 기간 추세·할인 기간 비교 도구는 만들지 않았고, 그런 질문은 범위 밖으로 거절한다.
- **재현성**: 분석 DB 스냅샷을 배포하지 않아 외부에서 데이터 도구·평가를 그대로 재현할 수 없다.
- **지연에 MCP 기동 시간이 섞임**: 질문마다 MCP stdio 서버를 새로 띄워 첫 도구 호출 지연과 p50·p95에 서버 기동·DB 연결 시간이 포함된다(분리 측정 안 함, troubleshooting 18).
- **거절 판정이 표현 목록에 의존**: 같은 내용의 답도 표현에 따라 판정이 갈린 사례가 있다(troubleshooting 25·31). 규칙으로 판정 못 하는 답만 LLM 채점으로 보조하는 방안은 미구현.
- **검색**: `search_docs` 하한(코사인 0.60·키워드 0.45)은 튜닝 질의 21개 기준이라 확정값이 아니다. 질의 정제(불용어 제거·질문 분할)는 시도하지 않았다(troubleshooting 32). 문서 DB는 아직 전용 읽기 전용 role 없이 소유자 계정 + 읽기 전용 세션으로 접속한다.
- **배포하지 않음**: 로컬 실행만 한다. Cloud Run 배포(6단계)·A2A 멀티 에이전트(7단계)는 선택 단계로 남아 있다.

## 문서

| 문서 | 내용 |
|---|---|
| [docs/design.md](docs/design.md) | 목표·범위·기술 선택·구조·도구 설계·보안 |
| [docs/roadmap.md](docs/roadmap.md) | 단계별 체크리스트·완료 기준·진행 현황 |
| [docs/evaluation.md](docs/evaluation.md) | 테스트 세트·채점·개선 루프 설계 |
| [docs/evidence.md](docs/evidence.md) | 측정 기록 (이 README 수치의 출처) |
| [docs/troubleshooting.md](docs/troubleshooting.md) | 생긴 문제·원인·해결 기록 |
| [docs/notes/](docs/notes/) | 단계별 메모: 데이터 확인, 라이브러리 버전, 도구 가이드, 병렬 작업 계약 |

## 개발 방식 (멀티 에이전트)

Claude Code 여러 개로 개발했다. 오케스트레이터 Claude가 단계마다 herdr로 git worktree·브랜치와 담당 에이전트(Claude Code)를 만들고, 병렬 작업 전에 계약 문서(`docs/notes/stage*-contracts.md`: 담당 범위·인터페이스·통합 지점)를 먼저 커밋한 뒤 각 담당이 자기 worktree에서 작업한 결과를 병합했다. 지시와 보고는 파일로 주고받았다. 이 방식에서 생긴 문제(병합 후 통합 지점 누락, 지시 전송 유실 등)는 [troubleshooting](docs/troubleshooting.md)에 기록했다.
