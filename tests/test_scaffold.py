"""0단계 환경 확인: 핵심 의존성이 import 되는지 검사한다."""

import importlib

import pytest


@pytest.mark.parametrize(
    "module",
    ["google.adk", "mcp", "psycopg", "pgvector", "steam_mcp", "steam_agent"],
)
def test_import(module: str) -> None:
    importlib.import_module(module)
