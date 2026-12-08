"""실행: `uv run python -m steam_mcp [--transport stdio|streamable-http] [--host H] [--port P]`.

- stdio (기본): ADK `StdioConnectionParams`, Claude Code `.mcp.json`에서 사용
- streamable-http: `http://<host>:<port>/mcp`

로그는 stderr로만 보낸다 (stdio에서는 stdout이 프로토콜 채널).
"""

from __future__ import annotations

import argparse
import logging
import sys

from steam_mcp.server import create_server


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="steam_mcp", description="steam-mcp MCP 서버")
    parser.add_argument("--transport", choices=["stdio", "streamable-http"], default="stdio")
    parser.add_argument("--host", default="127.0.0.1", help="streamable-http 바인드 주소")
    parser.add_argument("--port", type=int, default=8000, help="streamable-http 포트")
    parser.add_argument("--log-level", default="INFO")
    args = parser.parse_args(argv)

    logging.basicConfig(
        stream=sys.stderr,
        level=args.log_level.upper(),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )

    server = create_server()
    if args.transport == "stdio":
        server.run("stdio")
    else:
        server.run("streamable-http", host=args.host, port=args.port)


if __name__ == "__main__":
    main()
