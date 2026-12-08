# steam-agent

Steam 게임 수집 데이터에 자연어로 질문하면, 에이전트가 MCP 도구를 골라 호출하고 수치와 출처가 붙은 답을 주는 프로젝트.

- 에이전트: Google ADK + Gemini
- 도구: 직접 구현한 MCP 서버 (분석 DB 조회 도구 + 설계 문서 검색)
- 데이터: [steam_analysis](https://github.com/zhfem05-star/steam_analysis) 파이프라인이 수집한 PostgreSQL 분석 DB

## MCP 도구 (steam-mcp)

데이터는 로컬 고정 스냅샷(2026-11-22 ~ 11-26 UTC)이다. 가격은 원(KRW), 시각은 UTC ISO 8601.

| 도구 | 언제 쓰나 | 입력 | 반환 |
|---|---|---|---|
| `get_data_coverage` | 기간·추세 질문, 데이터가 있는지 모를 때 | 없음 | 테이블별 기간·건수·관측 시각, 수집 공백 구간 |
| `search_games` | 게임 이름이 나오면 먼저 | `query`, `limit`(1~10) | app_id·이름·목록 여부 |
| `get_price_history` | 가격·할인 질문 | `app_id` | 현재 가격 상태(유료/무료/KR 가격 없음)·할인율·할인 종료 예정 + 가격 구간 |
| `get_review_summary` | 리뷰 수·긍정 비율 질문 | `app_id` | 관측 시점별 리뷰 수·긍정 비율·Steam 등급 + 변화량 |
| `get_player_counts` | 동시 접속자 질문 | `app_id` | 관측 시점별 동접자(약 400개 게임만 수집) |

오류는 `{"error": "no_data" | "invalid_argument" | "out_of_coverage", "message", "details"}` 형식으로 돌려준다.
구간 테이블은 변경이 **관측된 시점**만 알고 정확한 변경 시각은 모른다.

### 실행

```bash
uv sync
cp .env.example .env   # ANALYTICS_DB_* 채우기 (읽기 전용 role agent_ro)
uv run python -m steam_mcp                                  # stdio
uv run python -m steam_mcp --transport streamable-http      # http://127.0.0.1:8000/mcp
uv run pytest
```

Claude Code에서는 레포의 `.mcp.json`으로 같은 서버를 쓸 수 있다.

## 에이전트 (Google ADK + Gemini)

```bash
uv run python -m steam_agent "엘든링 지금 얼마야?"   # 답변 + 트레이스 요약 (traces/cli.jsonl)
uv run adk web src                                  # ADK 개발 UI
STEAM_AGENT_MODEL=gemini-3.6-flash uv run python -m steam_agent "..."   # 모델 바꾸기
```

## 평가

```bash
uv run python -m eval.build_truth                       # 정답(truth_sql) 검증
uv run python -m eval.run --set eval/cases_v1.yaml --dry-run   # 모델 호출 없이 채점 경로 확인
uv run python -m eval.run --set eval/cases_v1.yaml --yes --sleep 5   # 실제 실행 (비용 발생)
```

> 개발 중. 설계: [docs/design.md](docs/design.md) · 로드맵: [docs/roadmap.md](docs/roadmap.md) · 평가: [docs/evaluation.md](docs/evaluation.md)
