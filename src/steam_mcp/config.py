"""설정 로드. `.env`에서 읽되 값은 로그·repr에 남기지 않는다.

`.env` 위치 우선순위
1. 환경 변수 `STEAM_AGENT_ENV_FILE` (worktree 등에서 메인 체크아웃 `.env`를 가리킬 때)
2. 현재 작업 디렉터리부터 위로 찾은 `.env`
3. 이 패키지가 든 git 저장소 메인 체크아웃의 `.env` (worktree에서 실행해도 메인 쪽을 찾음)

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


def main_checkout_dir(start: Path | None = None) -> Path | None:
    """`start`(기본: 이 파일)에서 위로 올라가 git 메인 체크아웃 디렉터리를 찾는다.

    `.git`이 디렉터리면 그 저장소, 파일(worktree)이면 `gitdir: <main>/.git/worktrees/<name>`의
    `<main>`을 돌려준다. 저장소 밖(설치된 패키지)이면 None.
    """
    for d in [(start or Path(__file__)).resolve(), *(start or Path(__file__)).resolve().parents]:
        git = d / ".git"
        if git.is_dir():
            return d
        if git.is_file():
            text = git.read_text(encoding="utf-8").strip()
            if text.startswith("gitdir:"):
                gitdir = Path(text.split(":", 1)[1].strip())
                if not gitdir.is_absolute():
                    gitdir = (d / gitdir).resolve()
                # <main>/.git/worktrees/<name>
                return gitdir.parents[2] if gitdir.parent.name == "worktrees" else d
            return d
    return None


def resolve_env_file() -> Path | None:
    """로드할 `.env` 경로를 정한다. 없으면 None."""
    override = os.environ.get(ENV_FILE_VAR)
    if override:
        return Path(override)
    found = find_dotenv(usecwd=True)
    if found:
        return Path(found)
    main = main_checkout_dir()
    if main is not None and (main / ".env").is_file():
        return main / ".env"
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
