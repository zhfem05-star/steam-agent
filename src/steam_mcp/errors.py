"""구조화된 도구 오류.

도구는 예상한 실패를 `SteamToolError`로 올린다. MCPServer는 `ToolError`를
`is_error=True` 결과로 바꾸고 메시지를 그대로 모델에 보여 준다. 메시지는 JSON이라
모델·평가 하네스가 `error` 코드로 분기할 수 있다::

    {"error": "invalid_argument", "message": "...", "details": {...}}

예상하지 못한 예외(DB 장애 등)는 SDK가 `Error executing tool <name>`만 보여 주고
상세는 서버 로그에만 남는다. 그래서 DB 오류 문구·접속 정보가 모델에 새지 않는다.
"""

from __future__ import annotations

import json
from enum import StrEnum
from typing import Any

from mcp.server.mcpserver.exceptions import ToolError


class ErrorCode(StrEnum):
    NO_DATA = "no_data"
    """인자는 맞지만 해당 게임·조건의 데이터가 없음."""

    INVALID_ARGUMENT = "invalid_argument"
    """인자 형식·범위가 잘못됨 (빈 검색어, limit 초과 등). 모델이 인자를 고쳐 다시 호출해야 함."""

    OUT_OF_COVERAGE = "out_of_coverage"
    """요청한 기간·대상이 수집 범위 밖. `get_data_coverage`로 범위를 확인하라는 뜻."""


class SteamToolError(ToolError):
    """코드·메시지·세부 정보를 가진 도구 오류."""

    def __init__(self, code: ErrorCode, message: str, details: dict[str, Any] | None = None):
        self.code = code
        self.message = message
        self.details = details or {}
        super().__init__(self.to_json())

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {"error": self.code.value, "message": self.message}
        if self.details:
            payload["details"] = self.details
        return payload

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False, default=str)


def no_data(message: str, **details: Any) -> SteamToolError:
    return SteamToolError(ErrorCode.NO_DATA, message, details)


def invalid_argument(message: str, **details: Any) -> SteamToolError:
    return SteamToolError(ErrorCode.INVALID_ARGUMENT, message, details)


def out_of_coverage(message: str, **details: Any) -> SteamToolError:
    return SteamToolError(ErrorCode.OUT_OF_COVERAGE, message, details)
