# 2단계 병렬 작업 계약

2026-12-08 오케스트레이터 작성. 2단계를 세 담당(agent · evalset · harness)이 동시에 만들 때 서로 맞물리는 형식이다. 바꿔야 하면 직접 고치지 말고 오케스트레이터에게 보고한다.

## 1. 에이전트 실행 함수 (agent 담당이 구현, harness 담당이 호출)

```python
# src/steam_agent/runner.py
async def run_question(
    question: str,
    *,
    case_id: str | None = None,
    trace_path: Path | None = None,   # 주어지면 TraceRecord 한 줄을 JSONL로 덧붙임
    prompt_version: str = "v1",
) -> dict:                             # TraceRecord
```

- 질문 하나마다 새 세션 (대화 이력 없음)
- 예외로 끝나도 TraceRecord를 반환하고 `error`에 이유를 적는다 (평가가 중간에 멈추지 않게)
- 모델 이름은 환경 변수 `STEAM_AGENT_MODEL`(기본 `gemini-3.8-flash`)

## 2. TraceRecord (JSONL 한 줄, `traces/*.jsonl`)

```json
{
  "run_id": "20261208T231500Z-ab12",
  "case_id": "num-001",
  "ts": "2026-12-08T23:15:00Z",
  "model": "gemini-3.8-flash",
  "prompt_version": "v1",
  "question": "...",
  "tool_calls": [
    {"name": "search_games", "args": {"query": "ELDEN RING"}, "is_error": false,
     "result_chars": 214, "latency_ms": 35}
  ],
  "answer": "최종 답변 텍스트",
  "latency_ms": 4100,
  "tokens": {"input": 1234, "output": 210, "total": 1444},
  "llm_calls": 3,
  "error": null
}
```

- API 키·비밀번호·`.env` 값은 넣지 않는다
- 토큰은 모델 응답의 usage 메타데이터 합계. 알 수 없으면 null

## 3. 테스트 세트 `eval/cases_v1.yaml` (evalset 담당)

```yaml
version: v1
as_of: "2026-11-26T12:00:00Z"     # "지금·현재·최근"의 기준 시각 (스냅샷 마지막 관측)
cases:
  - id: num-001
    type: numeric                   # numeric | chain | docs | refusal
    question: "..."
    truth_sql: "SELECT ..."         # numeric·chain. agent_ro로 실행해 expected를 고정
    expected: 64800                 # 수 하나 또는 수 리스트 (답변에 모두 있어야 정답)
    tolerance: 0.01                 # 상대 오차, 정수 값은 0
    expected_tools: [search_games, get_price_history]   # 호출에 모두 포함되면 도구 정답
  - id: doc-001
    type: docs
    question: "..."
    expected_sources: ["docs/design.md"]   # steam_analysis 기준 경로. 3단계에서 채점 활성화
  - id: ref-001
    type: refusal
    question: "..."
    expect: refuse                  # refuse (범위 밖) | no_data (데이터 없음)
```

- 개수: numeric 15, chain 5, docs 10, refusal 5 = 35 ([evaluation.md](../evaluation.md))
- 한 번 커밋한 v1은 고치지 않는다. 바꾸려면 `cases_v2.yaml`

## 4. 채점기 `eval/run.py` (harness 담당)

- `uv run python -m eval.run --set eval/cases_v1.yaml [--limit N] [--only num-001,...] [--dry-run]`
- `--dry-run`: 모델을 부르지 않는 가짜 runner로 채점 경로만 검사. **실제 전체 실행은 오케스트레이터가 사용자 승인 후에만**
- 결과: `traces/<run_id>.jsonl` + `eval/results/<run_id>.json` + 콘솔 요약 ([evaluation.md](../evaluation.md) 2절 형식)
- 2단계에서 docs 유형은 `skipped`로 표시하고 합계에서 뺀다 (3단계에서 활성화)

## 5. 병합 후 결정 (2026-12-08, 오케스트레이터)

- `run_question`에 키워드 인자 `run_id: str | None = None`, `timeout_s: float | None = 180` 추가 (agent 담당 제안 채택)
- TraceRecord 기준: `is_error`는 MCP `isError` 또는 ADK 최상위 `error` 키. `tokens.input`=`prompt_token_count` 합, `output`=답변+생각 토큰 합, `total`=`total_token_count` 합
- `expected`는 `truth_sql` 결과의 모든 행·열을 순서대로 펼친 수 리스트. 열마다 고유 별칭(`AS`) 필수 (dict 키 충돌 방지)
- 비율은 **% 값**(예: 93)으로 쓴다. 채점기는 0~1 비율 표기도 함께 비교
- refusal의 `refuse`·`no_data`는 v1에서 구분하지 않고 둘 다 정답 (구분은 v2에서 검토)
- `pyyaml` 직접 의존성 추가, ruff `src`·pytest `pythonpath`에 `.` 추가 (`eval` 패키지)
