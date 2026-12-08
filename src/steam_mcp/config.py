"""설정 로드. `.env`에서 읽되 값은 로그·repr에 남기지 않는다.

`.env` 위치 우선순위
1. 환경 변수 `STEAM_AGENT_ENV_FILE` (worktree 등에서 메인 체크아웃 `.env`를 가리킬 때)
2. 현재 작업 디렉터리부터 위로 찾은 `.env`
3. 메인 체크아웃 기본 경로 `E:/side_project/steam-agent/.env`

이미 설정된 프로세스 환경 변수는 덮어쓰지 않는다 (`override=False`).
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from dotenv import find_dotenv, load_dotenv

logger = logging.getLogger(__name__)

ENV_FILE_VAR = "STEAM_AGENT_ENV_FILE"
DEFAULT_MAIN_ENV = Path("E:/side_project/steam-agent/.env")


def resolve_env_file() -> Path | None:
    """로드할 `.env` 경로를 정한다. 없으면 None."""
    override = os.environ.get(ENV_FILE_VAR)
    if override:
        return Path(override)
    found = find_dotenv(usecwd=True)
    if found:
        return Path(found)
    if DEFAULT_MAIN_ENV.is_file():
        return DEFAULT_MAIN_ENV
    return None


@dataclass(frozen=True)
class DbSettings:
    """분석 DB 접속 정보. 비밀번호는 repr에서 숨긴다."""

    host: str
    port: int
    dbname: str
    user: str
    password: str = field(repr=False)
    connect_timeout: int = 5

    def conninfo_kwargs(self) -> dict[str, object]:
        return {
            "host": self.host,
            "port": self.port,
            "dbname": self.dbname,
            "user": self.user,
            "password": self.password,
            "connect_timeout": self.connect_timeout,
            "application_name": "steam-mcp",
        }


class ConfigError(RuntimeError):
    """필수 설정이 없을 때. 메시지에는 변수 이름만 넣고 값은 넣지 않는다."""


def _require(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        raise ConfigError(f"환경 변수 {name} 가 비어 있습니다 (.env.example 참고)")
    return value


@lru_cache(maxsize=1)
def load_env() -> Path | None:
    """`.env`를 한 번만 로드한다. 로드한 경로만 로그에 남긴다."""
    path = resolve_env_file()
    if path is None:
        logger.info(".env 파일을 찾지 못함, 프로세스 환경 변수만 사용")
        return None
    if not path.is_file():
        raise ConfigError(f"{ENV_FILE_VAR} 가 가리키는 파일이 없습니다: {path}")
    load_dotenv(path, override=False)
    logger.info(".env 로드: %s", path)
    return path


def get_db_settings() -> DbSettings:
    """분석 DB 설정. 사용자는 항상 `agent_ro` 여야 한다 (쓰기 계정 금지)."""
    load_env()
    user = os.environ.get("ANALYTICS_DB_USER") or "agent_ro"
    if user != "agent_ro":
        raise ConfigError("ANALYTICS_DB_USER 는 읽기 전용 role agent_ro 만 허용합니다")
    return DbSettings(
        host=os.environ.get("ANALYTICS_DB_HOST", "127.0.0.1"),
        port=int(_require("ANALYTICS_DB_PORT")),
        dbname=os.environ.get("ANALYTICS_DB_NAME", "steam_analytics"),
        user=user,
        password=_require("ANALYTICS_DB_PASSWORD"),
    )
