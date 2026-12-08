"""MCPServer 인스턴스 생성과 도구 등록.

도구는 `steam_mcp/tools/<도구 이름>.py` 한 파일에 하나씩 두고, 모듈마다
`register(server: MCPServer) -> None` 함수를 둔다. 이 파일은 `tools` 패키지의 모듈 목록을
이름순으로 찾아 `register`를 부를 뿐이라, 도구를 추가할 때 이 파일을 고치지 않는다
(여러 담당자가 동시에 도구를 추가해도 병합 충돌이 없다).
`_`로 시작하는 모듈(`_common.py` 등)은 도구가 아닌 공용 코드로 보고 건너뛴다.
자세한 규칙은 docs/notes/stage1-tool-guide.md.
"""

from __future__ import annotations

import importlib
import pkgutil

from mcp.server.mcpserver import MCPServer

from steam_mcp import tools as tools_pkg

SERVER_NAME = "steam-mcp"

INSTRUCTIONS = (
    "Steam 수집 데이터(로컬 스냅샷, 2026-11-22 ~ 11-26 UTC) 조회 도구. "
    "게임 이름이 주어지면 먼저 search_games로 app_id를 찾는다. "
    "기간·추세 질문이나 데이터가 있는지 모를 때는 get_data_coverage로 범위를 확인한다. "
    "가격은 원(KRW), 시각은 UTC ISO 8601."
)


def tool_module_names() -> list[str]:
    """등록할 도구 모듈 이름 목록 (이름순, `_` 접두 제외)."""
    return sorted(
        f"{tools_pkg.__name__}.{info.name}"
        for info in pkgutil.iter_modules(tools_pkg.__path__)
        if not info.name.startswith("_") and not info.ispkg
    )


def create_server() -> MCPServer:
    """도구를 모두 등록한 새 서버를 만든다."""
    server = MCPServer(name=SERVER_NAME, instructions=INSTRUCTIONS)
    for module_name in tool_module_names():
        module = importlib.import_module(module_name)
        register = getattr(module, "register", None)
        if not callable(register):
            raise RuntimeError(f"{module_name} 에 register(server) 함수가 없습니다")
        register(server)
    return server
