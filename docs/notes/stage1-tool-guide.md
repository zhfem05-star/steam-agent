# 1단계 도구 추가 가이드

2026-12-08 작성 (core 담당). `get_price_history`·`get_review_summary`·`get_player_counts` 담당자용.
참고 구현: `src/steam_mcp/tools/search_games.py`, `get_data_coverage.py`.

## 1. 구조

```text
src/steam_mcp/
  __main__.py     python -m steam_mcp [--transport stdio|streamable-http] [--host] [--port]
  server.py       create_server(): tools 패키지의 모듈을 이름순으로 찾아 register(server) 호출
  config.py       .env 로드 (STEAM_AGENT_ENV_FILE → cwd 위쪽 .env → E:/side_project/steam-agent/.env)
  db.py           connect() / read_only_cursor() / fetch_all()  — agent_ro, 읽기 전용, timeout 5s
  errors.py       SteamToolError, no_data() / invalid_argument() / out_of_coverage()
  units.py        cents_to_won(), iso_utc(), CURRENCY="KRW"
  tools/
    get_data_coverage.py
    search_games.py
    <새 도구>.py   ← 파일 이름 = 도구 이름
```

## 2. 도구 모듈 추가 방법

1. `src/steam_mcp/tools/<도구 이름>.py`를 만든다. **server.py·`tools/__init__.py`는 고치지 않는다** (자동 등록).
   공용 코드는 `_`로 시작하는 모듈(`tools/_intervals.py` 등)에 두면 도구로 등록되지 않는다.
2. 도구 함수(동기 함수, 반환 `dict[str, Any]`)와 `register`를 둔다.

```python
from typing import Annotated, Any

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations
from pydantic import Field

from steam_mcp.db import fetch_all
from steam_mcp.errors import invalid_argument, no_data


def get_price_history(
    app_id: Annotated[
        int, Field(description="Steam app_id 정수. 모르면 search_games로 먼저 찾는다")
    ],
) -> dict[str, Any]:
    """(언제 쓰나 / 인자 / 반환 단위 / 오류 — 아래 3절)"""
    if app_id <= 0:
        raise invalid_argument("app_id는 양의 정수여야 합니다.", app_id=app_id)
    rows = fetch_all("SELECT ... FROM fact_price_intervals WHERE app_id = %s ...", (app_id,))
    if not rows:
        raise no_data("이 게임의 가격 기록이 없습니다.", app_id=app_id)
    return {...}


def register(server: MCPServer) -> None:
    server.add_tool(
        get_price_history,
        annotations=ToolAnnotations(
            title="가격 이력", read_only_hint=True, idempotent_hint=True, open_world_hint=False
        ),
    )
```

- 함수는 **동기**로 쓴다. MCPServer가 워커 스레드에서 실행한다 (psycopg 동기 API 사용).
- SQL은 `fetch_all(sql, params)`로만. 값은 `%s` / `%(name)s` 바인딩, 식별자(테이블·컬럼)는 코드에 하드코딩.
  SQL 안의 리터럴 `%`는 `%%`로 쓴다 (`count(*) FILTER (WHERE x %% 100 <> 0)`).
- 인자 범위 검사(상한 등)는 `Field(le=...)`가 아니라 함수 안에서 `invalid_argument`로 한다.
  Field 제약은 SDK가 먼저 거부해서 우리 JSON 오류 형식이 나오지 않는다. 범위는 `description`에 쓴다.
- 결과 행 수는 반드시 상한을 둔다 (상한 + 1행을 가져와 `truncated` 표시).
- 확인 실행: `uv run python -m steam_mcp` (stdio) / `--transport streamable-http --port 8000` → `http://127.0.0.1:8000/mcp`

## 3. docstring = 모델이 읽는 설명

docstring 전체가 MCP 도구 설명이 된다. 다음 네 덩어리를 쓴다 (`test_server.py`가 "언제 쓰나" 포함을 검사).

- **언제 쓰나**: 어떤 질문에 이 도구를 쓰는지, 먼저 불러야 할 도구(`search_games`, `get_data_coverage`)
- **인자**: 형식(정수 app_id, ISO 날짜 등)과 허용 범위
- **반환**: 필드별 의미와 **단위** (원, %, 명, UTC ISO 8601)
- **오류**: 어떤 상황에 어떤 `error` 코드가 나오는지

## 4. 오류 규칙

예상한 실패는 `steam_mcp.errors`의 함수로 만든 예외를 `raise`한다. 모델은 `is_error=True`와 함께
`{"error": "<코드>", "message": "...", "details": {...}}` JSON을 받는다.

| 코드 | 쓰는 경우 | message에 쓸 것 |
|---|---|---|
| `invalid_argument` | 인자 형식·범위가 틀림 (빈 값, 상한 초과, 음수 app_id) | 올바른 형식·범위 |
| `no_data` | 인자는 맞지만 데이터 없음 (없는 app_id, 수집 대상이 아닌 게임) | 왜 없는지, 다음에 할 일 |
| `out_of_coverage` | 수집 기간·대상 범위 밖 요청 | `get_data_coverage`로 범위 확인하라는 안내 |

- 예상하지 못한 예외(DB 장애 등)는 잡지 말고 그대로 둔다. SDK가 모델에는 `Error executing tool <name>`만 보내고
  상세는 서버 로그(stderr)에만 남긴다. DB 오류 문구·접속 정보를 message에 넣지 않는다.
- 로그는 `logging`만 (stdio에서는 stdout이 프로토콜 채널이라 `print` 금지). 비밀번호·키는 로그에 남기지 않는다.

## 5. 단위·표기 규칙

| 항목 | 규칙 |
|---|---|
| 가격 | DB `*_price_cents`는 KR 원 × 100 (확인: [evidence.md](../evidence.md) 'DB 접속·가격 단위'). `cents_to_won()`으로 원 단위 정수. 필드 이름은 `*_won`, 응답에 `"currency": "KRW"` |
| 무료·가격 없음 | `is_free`, `has_price`를 그대로 두고 가격은 `None` (0원으로 바꾸지 않음) |
| 비율 | `discount_pct`, `percent_positive`는 0~100 정수 % 그대로. 필드 이름에 `_pct` |
| 시각 | `iso_utc()` → `"2026-11-22T04:37:03Z"` (UTC). KST 변환은 에이전트가 함 |
| 구간 | 구간 테이블은 변경을 관측한 시점만 안다. 바뀐 시각은 `(직전 관측, 다음 관측]` 사이라고 docstring에 명시 |

## 6. 테스트 작성 규칙

- 파일: `tests/test_<도구 이름>.py`. 정상·경계·오류 케이스를 모두 둔다.
- 실제 로컬 DB(`agent_ro`, 127.0.0.1:5434)를 쓰는 테스트에는 `@pytest.mark.requires_db`를 붙인다.
  접속할 수 없으면 자동 skip된다 (`tests/conftest.py`). DB 없이 되는 검사(인자 오류 등)에는 붙이지 않는다.
- 기댓값은 고정 스냅샷의 실제 값으로 쓴다. 값을 어떻게 얻었는지(쿼리)를 주석이나 evidence.md에 남긴다.
- 오류 검사:

```python
with pytest.raises(SteamToolError) as exc_info:
    get_price_history(app_id=-1)
assert exc_info.value.code is ErrorCode.INVALID_ARGUMENT
```

- 프로토콜 경유 확인이 필요하면 in-process 클라이언트: `async with Client(create_server()) as client:`
  (`@pytest.mark.anyio`, `tests/test_server.py` 참고)
- 끝나기 전에: `uv run ruff check .` · `uv run ruff format --check .` · `uv run pytest`
  (`ruff format`은 마크다운 안 python 코드 블록도 검사한다)
- worktree에서 실행할 때 `.env`는 config가 메인 체크아웃 경로를 자동으로 찾는다. 다른 위치면 `STEAM_AGENT_ENV_FILE`로 지정.
