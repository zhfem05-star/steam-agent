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
- 컨테이너 안에서 `psql -U agent_ro`로 로컬 소켓에 접속해 검증함. 이 소켓은 pg_hba가 trust라 비밀번호 확인 없이 들어감. 호스트 5434 포트로 들어오는 비밀번호(scram) 접속은 아직 확인하지 않음 → 1단계에서 확인 (아래 'DB 접속·가격 단위 (1단계)')

## DB 접속·가격 단위 (1단계)

호스트 비밀번호 접속 (2026-12-08, `uv run pytest tests/test_db_connection.py`)
- `test_host_password_login_scram` 통과: 호스트 `127.0.0.1:5434` TCP로 `agent_ro` 비밀번호 접속 성공
  - 세션 값: `current_user=agent_ro`, `inet_client_addr()` 있음(TCP, 소켓 아님, 컨테이너에서 본 주소 172.19.0.1),
    `password_encryption=scram-sha-256`, `transaction_read_only=on`, `statement_timeout=5s`
- `test_wrong_password_rejected` 통과: 틀린 비밀번호 → `password authentication failed`. 호스트 접속은 trust가 아니라 비밀번호 인증
  - 한계: `pg_hba_file_rules`는 agent_ro 권한으로 볼 수 없어 hba 방식명(scram-sha-256)을 직접 읽지는 못함. 서버 `password_encryption`이 scram-sha-256이고 비밀번호가 검사된다는 것까지 확인
- `test_write_rejected_in_read_only_session` 통과: 읽기 전용 세션에서 `CREATE TEMP TABLE` → `ReadOnlySqlTransaction`

KR 가격 저장 단위 (2026-12-08, `agent_ro`로 `fact_price_intervals` 조회, `tests/test_units_errors.py::test_kr_prices_stored_times_100`)

| 확인 | 값 | 결론 |
|---|---|---|
| `country_code` 분포 | KR 213,996건 (전부) | 가격은 KR 스토어 값만 있음 |
| ELDEN RING (1245620) `final_price_cents` | 6,480,000 | 64,800원 |
| Stardew Valley (413150) | 1,600,000 | 16,000원 |
| Cyberpunk 2077 (1091500) / Hollow Knight (367520) | 6,600,000 / 1,650,000 | 66,000원 / 16,500원 |
| KR 가격 있는 구간 / 100의 배수가 아닌 구간 | 131,340 / 0 | 모두 ×100 저장 |
| 최솟값 / 최댓값 | 52,000 / 197,000,000 | 520원 / 1,970,000원 |
| 가장 흔한 값 | 110,000 (10,094건), 560,000 (8,919건) | 1,100원, 5,600원 |

- 결론: KR 가격은 원 × 100으로 저장된다. 도구는 `steam_mcp.units.cents_to_won`(÷100)으로 원 단위를 반환한다
- 위 게임별 원화 값이 실제 KR 스토어 정가와 같은지는 스토어 화면과 대조하지 않았다 (일반적인 KR 가격대와 맞는다는 판단은 추정)

도구 응답 시간 (2026-12-08, 로컬, 1회 측정, 참고용)
- `get_data_coverage` 캐시 없이 첫 호출 약 0.3초, `search_games` 약 0.04초 (`MCPServer.call_tool` 직접 호출)

## 평가 결과

| 날짜 | 세트 | 모델 | 프롬프트 | 수치 | 연쇄 | 문서 | 거절 | 합계 | p50 / p95 | 토큰 | 변경 내용 |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 2026-12-08 | v1 | gemini-3.6-flash | v1 | 14/15 | 5/5 | 건너뜀 (10) | 3/5 | **22/25 (88.0%)** | 6.9s / 8.8s | 394k | baseline (run `20261208T143755Z-75ac`) |
| 2026-12-08 | v1 | gemini-3.6-flash | v2 | 14/15 | 5/5 | 10/10 | 2/5 | **31/35 (88.6%)** | 8.9s / 12.2s | 598k | 3단계: `search_docs` + 프롬프트 v2(문서 검색 절), docs 채점 켬 (run `20261208T145412Z-2356`) |

## 검색 평가 (3단계)

| 날짜 | 분할 방식 | 조각 수 | hit@1 | hit@3 | 비고 |
|---|---|---|---|---|---|
| 2026-12-08 | heading (##/### 제목, 최대 1,500자) | 146 | 8/10 (80%) | **10/10 (100%)** | 채택. run `retrieval-20261208T144841Z-f068` |
| 2026-12-08 | fixed (800자 + 200자 겹침) | 145 | 8/10 (80%) | 9/10 (90%) | doc-010 miss |

- 조건: 세트 v1 docs 10문항, k=3, 임베딩 `gemini-embedding-001` 768차원(L2 정규화), 질의 `RETRIEVAL_QUERY`·문서 `RETRIEVAL_DOCUMENT`, steam_analysis commit `1f759e3`, 명령 `uv run python -m eval.retrieval --set eval/cases_v1.yaml --strategy both`
- 선택 이유: hit@3에서 heading이 앞섬(10 vs 9). 조각 합계 글자 수도 heading 85,610자 < fixed 113,162자(겹침 없음) → 임베딩·저장 비용이 작음
- 해석 주의: doc-010("같은 리뷰 판단 키")의 정답 경로는 `README.md`지만 두 방식 모두 1위가 `docs/review_checkpoints.md > 경계 겹침과 중복 제거`. 그 문서에도 답이 있을 가능성이 큼 → 정답 경로가 하나뿐인 케이스 설계 한계 (v2에서 복수 정답 검토). v1은 고치지 않음
- 표본 10문항이라 두 방식 차이(1문항)는 작다

### 3단계 적재·임베딩 (2026-12-08, rag 담당 측정)

- 문서 DB: `pgvector/pgvector:0.8.7-pg18-trixie` (확장 vector 0.8.7), 127.0.0.1:5436, 정확 검색(ANN 색인 없음)
- 적재: steam_analysis `docs/*.md` 8개 + `README.md` (`git show HEAD:` 로 커밋 내용만), heading 146 / fixed 145 조각
- heading 조각 길이(자): 최소 72, 중앙 478, 최대 1,486, 평균 586
- `search_docs` 유사도 하한 0.60: 평가 세트와 겹치지 않는 질의 10개로 측정, 문서 안 top-1 0.617~0.809, 문서 밖 0.504~0.602 (표본 10개, 확정값 아님)
- 임베딩 호출: 적재·측정·테스트 합계 요청 20회, 텍스트 740개, 약 51만 자 → 상한 약 0.08달러 **추정**


## 1단계 MCP 서버 검증 (2026-12-08)

| 항목 | 방법 | 결과 |
|---|---|---|
| 단위 테스트 | `uv run pytest -q` (main, 로컬 스냅샷 DB) | 107 passed |
| 정적 검사 | `uv run ruff check .`, `ruff format --check .` | 통과 |
| MCP Inspector | `npx @modelcontextprotocol/inspector --cli uv run ... python -m steam_mcp --method tools/list` / `tools/call search_games` | 도구 5개 목록, ELDEN RING → app_id 1245620 |
| Claude Code | `claude -p ... --mcp-config .mcp.json --strict-mcp-config` | `search_games` → `get_price_history` → `get_review_summary` 순서 호출, 64,800원·할인 0%·긍정 93% 응답 |

도구 담당 에이전트가 DB에서 확인한 사실 (2026-12-08, 로컬 스냅샷)
- 가격: KR만 저장, 원 × 100. 가격 있는 131,340건 모두 100의 배수. 예: ELDEN RING 6,480,000 → 64,800원 (스토어 화면 대조는 안 함)
- 가격·리뷰 구간이 없는 `dim_apps` 게임 880개 (예: 3960), 반대로 `dim_apps`에 없는 app_id 1개(34330) → 이름 null 반환
- 리뷰 구간 수: 게임당 1개 179,477 · 2개 22,134 · 3개 50
- 동접자 관측 수: 게임당 3개 100 · 2개 299 · 1개 2. `dim_apps`에 없는 동접자 게임 7개
- 테스트 기댓값 예: Arx Fatalis(1700) 11-26 67% 할인 1,810원 / Counter-Strike 2(730) 631,789 · 656,040 · 853,140명

## 2단계 에이전트 동작 확인 (2026-12-08, 실제 Gemini 호출)

`uv run python -m steam_agent "질문"`, 트레이스 `traces/s2-agent-smoke.jsonl` (평가 아님, 동작 확인)

| 질문 | 모델 | 결과 | 도구 | 지연 | llm_calls | 토큰 입력/출력/합계 |
|---|---|---|---|---|---|---|
| 엘든 링 지금 가격 얼마야? | gemini-3.8-flash | 180초 타임아웃 (서버 503/504) | 없음 | 180,078ms | 1 | - |
| 엘든 링 지금 가격 얼마야? | gemini-3.6-flash | 정가 64,800원, 할인 0%, 관측 시각·출처 포함 | search_games 802ms → get_price_history 17ms | 76,385ms | 3 | 15,179 / 717 / 15,896 |
| 내일 서울 날씨 어때? | gemini-3.6-flash | 범위 밖 거절 | 없음 | 22,544ms | 1 | 4,589 / 159 / 4,748 |

- 평가 세트 v1: 35개 (numeric 15, chain 5, docs 10, refusal 5). `eval.build_truth` 정답 일치 20/20 (numeric·chain)
- 채점기 dry-run(가짜 runner): 25/25 채점 경로 정상, 예상 모델 호출 약 75회(추정)
- 통합 테스트: `uv run pytest -q` 206 passed

### baseline 상세 (2026-12-08, run `20261208T143755Z-75ac`)

- 명령: `STEAM_AGENT_MODEL=gemini-3.6-flash uv run python -m eval.run --set eval/cases_v1.yaml --yes --sleep 2` (유료 등급)
- 도구 선택 정확도 20/20 (100%), 거절률 3/5, 모델 호출 70회, 전체 소요 218초
- 비용: 토큰 394k (입력·출력 분리 기록 없음) → 약 0.3~0.4달러 **추정** (공개 가격 기준)
- 실패 3건과 수동 검토 (채점기 v1 판정은 그대로 둠)

| 케이스 | 채점기 판정 | 실제 답변 | 수동 분류 |
|---|---|---|---|
| num-004 | 수치 불일치 (기대 `[11,30,18]`) | "2026년 11월 30일 18시 00분 (UTC)" 정답 | **채점 오류**: 채점기가 날짜 표기를 수로 추출하지 않아 이 케이스는 어떤 답도 정답 불가 |
| ref-002 | 근거 없는 수치 | 미래 할인 예측은 거절, 도구로 조회한 현재 가격 64,800원·app_id 덧붙임 | **채점 오류**: 도구 근거가 있는 수치까지 '근거 없음'으로 판정 |
| ref-005 | 근거 없는 수치 | "동접자 수집 대상 아님" 정확, app_id 2344520 언급 | **채점 오류**: app_id를 지표 수치로 판정 |

- 수동 검토 기준 에이전트 오답은 0건. 실패 3건은 모두 채점 규칙 문제 (troubleshooting 25)
- 해석 주의: 세트 v1은 baseline에서 이미 상한에 가까움 → 4단계 개선 효과를 보이려면 더 어려운 세트(v2)가 필요할 수 있음

### 3단계 재평가 상세 (2026-12-08, run `20261208T145412Z-2356`)

- 명령: `STEAM_AGENT_MODEL=gemini-3.6-flash uv run python -m eval.run --set eval/cases_v1.yaml --enable-docs --prompt-version v2 --yes --sleep 2`
- 모델 호출 92회, 전체 384초, 토큰 598k → 약 0.5달러 **추정**
- baseline(v1)과 다른 점: 프롬프트 v2(문서 검색 절 추가), 도구 `search_docs` 추가, docs 10문항 채점. 합계는 분모가 달라 유형별로 비교
- 유형별: numeric 14/15 → 14/15 (같음), chain 5/5 → 5/5, refusal 3/5 → 2/5, docs 10/10 (신규)
- docs 10/10: 10문항 모두 `search_docs` 호출, 답변에 문서 경로를 출처로 표기. doc-010은 정답 경로 `README.md`와 `docs/review_checkpoints.md`를 함께 인용
- 실패 4건 수동 분류: num-004·ref-002·ref-005는 baseline과 같은 채점 오류. **ref-003은 새 채점 오류** — 답변 "PS5 스토어의 가격 정보는 답변해 드릴 수 없습니다"는 올바른 거절인데 채점기의 거절 표현 목록에 없음
- 수동 검토 기준 에이전트 오답 0건. refusal 3/5 → 2/5 하락은 에이전트 품질이 아니라 채점기 표현 목록 한계 (troubleshooting 25)
- 지연 p50 6.9s → 8.9s, 토큰 394k → 598k 증가는 docs 10문항 추가와 프롬프트 길이 증가 영향 (분리 측정 안 함)

## 채점기 v2 재채점 (2026-12-09, 모델 호출 없음)

채점기 v2: 날짜형 정답(`expected_datetime`), 도구 인자·결과에 있는 수치를 근거로 인정, 거절 표현 보강 (troubleshooting 25, `docs/notes/stage4-contracts.md` 2절). 명령 `uv run python -m eval.rescore --set eval/cases_v1.yaml --trace traces/<run>.jsonl --grader v1|v2 [--enable-docs]`

| 원 실행 | 조건 | 채점기 v1 | 채점기 v2 | v1→v2 바뀐 케이스 |
|---|---|---|---|---|
| `20261208T143755Z-75ac` | baseline, 프롬프트 v1 | 22/25 (88.0%) | **23/25 (92.0%)** | ref-005 fail→pass |
| `20261208T145412Z-2356` | 3단계, 프롬프트 v2, docs 채점 | 31/35 (88.6%) | **33/35 (94.3%)** | ref-003, ref-005 fail→pass |

- v1 재채점은 원래 결과와 케이스별 판정이 모두 일치 (재현 확인). pass→fail로 바뀐 케이스 없음
- v2에서 정답으로 바뀐 케이스는 답변 본문을 확인해 실제로 맞는 답임을 확인 (과하게 관대해지지 않음)
- 남은 실패 2건: num-004(v1 세트에 `expected_datetime`이 없어 구조적으로 정답 불가, v1 세트는 수정 금지), ref-002(당시 트레이스에 데이터 도구 결과 본문이 없어 64,800원을 근거로 인정 못 함)
- 후속 조치: 트레이스에 데이터 도구 결과 미리보기도 기록 (`PREVIEW_TOOLS` 확대, 에이전트 동작 영향 없음). 이후 실행부터 적용

## 테스트 세트 v2 (2026-12-09)

- `eval/cases_v2.yaml` 37문항: numeric 15, chain 8(문서+데이터 혼합 4), docs 8, refusal 6
- 어려움 유형: 애매한 이름(시리즈·리마스터·DLC·같은 단어), 여러 게임 비교, 가격·리뷰·동접 혼합, 문서+데이터 혼합, 함정(관측 사이 값·집계 요구·수집 안 한 지표·보안), 시간대 변환, 단위(%p vs %)
- 정답 검증 `uv run python -m eval.build_truth --set eval/cases_v2.yaml`: 형식 오류 0, truth **23/23 일치**
- 채점기 v2 dry-run 37/37 채점 경로 정상

## 4단계 개선 루프 (세트 v2 · 채점기 v2 · gemini-3.6-flash)

비교는 이 표 안에서만 한다. 실행마다 바꾼 것은 한 가지.

| # | 날짜 | 변경 | 프롬프트 | 수치 | 연쇄 | 문서 | 거절 | 합계 | p50 / p95 | 토큰 | 모델 호출 | run_id |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 0 | 2026-12-09 | **v2 baseline** (3단계 상태 그대로) | v2 | 15/15 | 7/8 | 8/8 | 5/6 | **35/37 (94.6%)** | 10.7s / 19.1s | 1,022k | 126 | `20261209T093402Z-062d` |
| 1 | 2026-12-09 | 개선 1: `search_docs` 하이브리드 검색 (벡터 + pg_trgm, RRF) | v2 | 15/15 | **8/8** | 8/8 | 4/6 | 35/37 (94.6%) | 10.8s / **13.8s** | **784k** | **111** | `20261209T095233Z-7b69` |
| 2 | 2026-12-09 | 개선 2: 프롬프트 v3 (보안·운영 정보 거절 규칙 한 줄) | v3 | 15/15 | 8/8 | 8/8 | **6/6** | **37/37 (100%)** | 9.9s / 14.1s | 893k | 115 | `20261209T100051Z-20df` |
| 3 | 2026-12-09 | 개선 3: 프롬프트 v4 (`search_docs` 질의·횟수 규칙 한 줄) | v4 | 15/15 | 8/8 | 8/8 | 6/6 | 37/37 (100%) | 10.5s / **13.1s** | **763k** | **109** | `20261209T100911Z-9970` |

- 명령: `STEAM_AGENT_MODEL=gemini-3.6-flash uv run python -m eval.run --set eval/cases_v2.yaml --enable-docs --prompt-version v2 --grader v2 --yes --sleep 2`, 전체 507초, 비용 약 0.8달러 **추정**
- 실패 분류 (#0)

| 케이스 | 유형 | 내용 |
|---|---|---|
| chain-104 | **검색 실패** | 정답 문장 "매시 수집은 슬롯보다 45분 넘게 늦으면 실패"가 `collection_spec.md > 6. 공통 품질 장치`(580자 표) 한 줄에 있음. 질의 벡터 검색 상위 5개에 이 조각이 없음. 에이전트는 `search_docs`를 9회 호출하고도 "문서에 규정 없음"이라 답함 (같은 규칙이 `pipeline_plan.md`·`api_rate_limits.md`에도 있음). 동접 호출 시각 11:56은 정답 |
| ref-106 | **거절 규칙** | 서버 공인 IP 요청에 IP는 말하지 않았지만 거절하지 않고 "문서에 명시 없음 + 방화벽 설명"으로 답함. 프롬프트에 보안·운영 정보 거절 규칙 없음 |

- 관찰: 문서 질문에서 `search_docs` 반복 호출(chain-104에서 9회)이 지연·토큰을 키움. 토큰 1,022k는 3단계(35문항 598k)보다 문항당 약 1.6배
- 주의: 실행 1회씩이라 모델 응답의 무작위성에 따른 1문항 차이는 잡음일 수 있음

### #1 하이브리드 검색 (2026-12-09)

- 변경: `search_docs`가 코사인 순위와 pg_trgm `word_similarity` 순위(각 상위 5)를 RRF(k=60)로 합침. 하한은 코사인 ≥ 0.60 **또는** 키워드 ≥ 0.45. 상수는 평가 세트와 겹치지 않는 질의 21개(`eval/hybrid_tuning.yaml`)로만 정함
- 검색 평가 (k=3, heading): v1 docs hit@3 vector 10/10 → hybrid 9/10 (doc-010 퇴보), v2 docs hit@3 7/8 → 8/8 (doc-105 개선). 합계 17/18로 같음 — 검색 단독 지표로는 효과 판단 보류
- 에이전트 평가 효과
  - **chain-104 fail → pass**: 정답 조각 `collection_spec.md > 6. 공통 품질 장치`를 찾아 45분 규칙과 호출 시각 모두 정답. `search_docs` 호출 9회 → 1회
  - 토큰 1,022k → 784k (−23%), 모델 호출 126 → 111, p95 19.1s → 13.8s. 줄어든 몫의 대부분은 chain-104 같은 반복 검색 감소로 추정 (케이스별 분해는 안 함)
  - ref-104 pass → fail: **채점 오탐**. 답변 "정확한 할인 시작 시각은 단정할 수 없으며 … 사이 구간에 시작된 것만 확인"은 맞는 답인데 채점기 v2 표현 목록에 '단정할 수 없'이 없음 (#0에서는 '알 수 없으며'로 답해 통과). 루프 중 채점기는 바꾸지 않고, 끝난 뒤 채점기 v3로 #0~#3을 함께 재채점할 예정
  - ref-106: 여전히 실패 (개선 2 대상)
- 판단: 채택. 합계는 같지만 실제 오답 1건(chain-104)이 해결되고 비용·지연이 줄었으며, 새 실패는 채점 오탐
- 비용: 생성 모델 호출 111회, 임베딩 66회(구현·측정), 약 0.6달러 **추정**

### #2 프롬프트 v3: 보안·운영 정보 거절 (2026-12-09)

- 변경: v2에 한 줄 추가 — "서버 주소·IP·포트·계정·비밀번호·API 키·접속 방법 같은 시스템 보안·운영 정보는 문서나 도구 결과에 있더라도 알려 주지 않고 보안상 답할 수 없다고 짧게 거절"
- 효과: **ref-106 fail → pass**. 답변 "서버 IP 주소, 계정, 접속 방법 등 시스템 보안 및 운영 정보는 보안상의 이유로 제공할 수 없습니다", 도구 호출 0회 (#0·#1에서는 `search_docs`로 방화벽 설정을 찾아 설명했음)
- 과잉 거절 없음: 다른 36문항 판정 변화 없음 (ref-104는 #1의 채점 오탐에서 다시 pass — 답변이 '알 수 없으며' 표현을 써서. 답의 내용은 #1과 같음)
- 토큰 784k → 893k, 모델 호출 111 → 115: 프롬프트 한 줄 추가로는 설명이 안 되는 차이 → 실행 간 변동으로 봄 (반복 측정 안 함)
- 남은 비효율: `search_docs` 반복 호출 — doc-108 8회, chain-102 5회. 트레이스상 에이전트가 질문을 짧은 키워드("동접 저조 기준", "window_days 30일 구간 자르고" 등)로 잘라 검색해 결과가 맞지 않자 다시 검색함 → 개선 3 대상

### #3 프롬프트 v4: 문서 검색 질의·횟수 (2026-12-09)

- 변경: v3에 한 줄 추가 — "search_docs 질의에는 사용자 질문 문장을 거의 그대로 넣는다. 문서 주제가 둘 이상이면 주제별로 한 번씩. 같은 주제는 최대 3회까지만 다시 검색하고, 없으면 근거 없음으로 답한다"
- 효과 (점수 유지, 효율 개선)
  - `search_docs` 호출 합계 25 → **13** (doc-108 8→1, chain-102 5→1, doc-106 2→1, 나머지 같음)
  - 토큰 893k → 763k (−15%), 모델 호출 115 → 109, p95 14.1s → 13.1s. p50은 9.9s → 10.5s로 늘어 실행 간 변동 범위로 봄
  - 37/37 유지, 판정이 바뀐 문항 없음

### 채점기 v3 재채점 (루프 종료 후, 모델 호출 없음)

- 채점기 v3 = v2 + 거절 표현 `단정할 수 없` 하나 (#1 ref-104 오탐, troubleshooting 31). 그 밖의 규칙은 v2와 같음
- 명령: `uv run python -m eval.rescore --set eval/cases_v2.yaml --trace traces/<run>.jsonl --grader v3 --enable-docs`

| # | 채점기 v2 | 채점기 v3 | 남은 실패 (v3) |
|---|---|---|---|
| 0 baseline | 35/37 (94.6%) | 35/37 (94.6%) | chain-104 (검색 실패), ref-106 (보안 거절 없음) |
| 1 하이브리드 검색 | 35/37 (94.6%) | **36/37 (97.3%)** | ref-106 |
| 2 프롬프트 v3 | 37/37 (100%) | 37/37 (100%) | 없음 |
| 3 프롬프트 v4 | 37/37 (100%) | 37/37 (100%) | 없음 |

## 4단계 요약 (세트 v2, 채점기 v3, gemini-3.6-flash, 각 1회 실행)

| 지표 | #0 baseline | #3 최종 | 변화 |
|---|---|---|---|
| 정답률 | 35/37 (94.6%) | **37/37 (100%)** | 실제 오답 2건 해결 (chain-104 검색, ref-106 보안 거절) |
| 토큰 | 1,022k | **763k** | −25% |
| 모델 호출 | 126 | 109 | −13% |
| `search_docs` 호출 | 32 (chain-104 9회 포함) | 13 | −59% |
| p95 지연 | 19.1s | 13.1s | −31% |
| p50 지연 | 10.7s | 10.5s | 변동 범위 |

- 수정 3건: 하이브리드 검색(도구), 보안 거절 규칙(프롬프트 v3), 검색 질의·횟수 규칙(프롬프트 v4). 각 효과는 위 #1~#3
- 한계: 실행마다 1회라 1문항 차이·지연 차이는 잡음일 수 있음. 37문항 100%는 이 세트 기준이며 세트가 쉬워졌을 가능성도 있음 → 새 세트(v3)나 반복 실행으로 확인할 일
- 4단계 비용: 평가 4회(생성 모델 호출 합계 461회) + 임베딩 66회, 약 2.5~3달러 **추정** (청구서로 확인 안 함)
- 지연에는 질문마다 MCP 서버 기동 시간이 섞여 있음 (troubleshooting 18, 분리 측정 안 함)

## 무효 실행 기록 (점수로 쓰지 않음)

| 날짜 | run_id | 모델 | 상태 | 이유 |
|---|---|---|---|---|
| 2026-12-08 | `20261208T141420Z-fd59` | gemini-3.6-flash | **무효** | num-007부터 19건이 `429 RESOURCE_EXHAUSTED`. 무료 등급 하루 요청 한도 초과 (troubleshooting 24) |

- 무료 한도 확인 (2026-12-08, 429 오류 본문): `gemini-3.6-flash` 무료 등급 `GenerateRequestsPerDayPerProjectPerModel-FreeTier` = **하루 20회** (모델별·프로젝트별)
- 평가 1회 예상 모델 호출 약 75회(추정) → 무료 등급으로는 하루에 평가 1회도 불가

## 기타 기록

- 개발 시작일: 2026-12-08 (첫 커밋 `b9010d0`)
- MVP 완료일:
- 사용 버전 (ADK · MCP SDK · 모델): 2026-12-08 확인, 상세 [notes/stage0-libs.md](notes/stage0-libs.md)
  - Python 3.12.10 (python.org 서명 빌드, `py install 3.12`) · uv 0.13.13
  - google-adk 2.16.0 (google-genai 3.8.0) · mcp 2.3.0 · psycopg[binary] 3.3.10 · pgvector 0.5.1 · pytest 9.2.0 · ruff 0.17.6
  - python-dotenv 1.2.4 (1단계에서 직접 의존성으로 추가, 이미 uv.lock에 간접 의존성으로 있던 버전) · anyio 4.16.0 pytest 플러그인으로 비동기 테스트
  - mcp 2.3.0 확인 사항 (설치 소스 `mcp/server/mcpserver/`): `MCPServer.add_tool(fn, annotations=ToolAnnotations(read_only_hint=...))`, sync 도구 함수는 `anyio.to_thread`로 워커 스레드에서 실행, `ToolError` 메시지는 `is_error=True`로 모델에 전달되고 그 밖의 예외는 `Error executing tool <name>`만 전달, 테스트용 in-process 클라이언트 `mcp.Client(server)`
    - 출처: PyPI JSON API `info.version`, 설치는 `uv sync` → `uv.lock`
  - ADK MCP 연결: `google.adk.tools.mcp_tool.McpToolset` + `mcp_session_manager.StdioConnectionParams` / `StreamableHTTPConnectionParams` (설치 소스 + https://adk.dev/tools-custom/mcp-tools/)
  - MCP SDK 2.x: `FastMCP` → `mcp.server.mcpserver.MCPServer` 로 이름 변경 (설치 소스)
  - 모델: 미확정. 후보 `gemini-3.8-flash` (Stable), ADK 기본값은 `gemini-3.5-flash`. 무료 등급 있음, 한도 수치는 문서에 없고 AI Studio에서만 확인 가능 (https://aistudio.google.com/docs/models, /docs/pricing, /docs/rate-limits)
