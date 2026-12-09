"""DB 연결·설정 테스트. 첫 테스트는 호스트 포트 비밀번호(scram) 접속 확인 (0단계 남은 확인 사항)."""

from __future__ import annotations

import dataclasses

import psycopg
import pytest

from steam_mcp.config import ConfigError, DbSettings, get_db_settings
from steam_mcp.db import connect, fetch_all


@pytest.mark.requires_db
def test_host_password_login_scram() -> None:
    """호스트 TCP(127.0.0.1:5434)로 비밀번호 접속이 되고 세션이 읽기 전용인지."""
    settings = get_db_settings()
    assert settings.host == "127.0.0.1"
    assert settings.user == "agent_ro"
    with connect(settings) as conn:
        row = conn.execute(
            """
            SELECT current_user AS usr,
                   inet_client_addr() IS NOT NULL AS via_tcp,
                   current_setting('password_encryption') AS pw_enc,
                   current_setting('transaction_read_only') AS ro,
                   current_setting('statement_timeout') AS timeout
            """
        ).fetchone()
    assert row == {
        "usr": "agent_ro",
        "via_tcp": True,  # 유닉스 소켓(trust)이 아니라 TCP 접속
        "pw_enc": "scram-sha-256",
        "ro": "on",
        "timeout": "5s",
    }


@pytest.mark.requires_db
def test_wrong_password_rejected() -> None:
    """틀린 비밀번호는 거부된다 → 호스트 접속은 trust가 아니라 비밀번호 인증."""
    settings = dataclasses.replace(get_db_settings(), password="definitely-wrong-password")
    with pytest.raises(psycopg.OperationalError, match="password authentication failed"):
        connect(settings)


@pytest.mark.requires_db
def test_write_rejected_in_read_only_session() -> None:
    with connect() as conn, pytest.raises(psycopg.errors.ReadOnlySqlTransaction):
        conn.execute("CREATE TEMP TABLE should_fail (x int)")


@pytest.mark.requires_db
def test_fetch_all_binds_parameters() -> None:
    rows = fetch_all("SELECT %s::text AS v", ("'; DROP TABLE dim_apps; --",))
    assert rows == [{"v": "'; DROP TABLE dim_apps; --"}]


def test_only_agent_ro_allowed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ANALYTICS_DB_USER", "postgres")
    monkeypatch.setenv("ANALYTICS_DB_PORT", "5434")
    monkeypatch.setenv("ANALYTICS_DB_PASSWORD", "x")
    with pytest.raises(ConfigError, match="agent_ro"):
        get_db_settings()


def test_password_hidden_in_repr() -> None:
    s = DbSettings(host="h", port=1, dbname="d", user="agent_ro", password="secret-value")
    assert "secret-value" not in repr(s)


def test_main_checkout_dir_handles_worktree(tmp_path) -> None:
    """worktree(.git 파일)에서는 메인 체크아웃을, 일반 저장소에서는 그 저장소를 찾는다."""
    from steam_mcp.config import main_checkout_dir

    main = tmp_path / "main"
    (main / ".git" / "worktrees" / "wt1").mkdir(parents=True)
    (main / "src").mkdir()
    assert main_checkout_dir(main / "src") == main

    wt = tmp_path / "wt" / "s1"
    (wt / "pkg").mkdir(parents=True)
    (wt / ".git").write_text(f"gitdir: {main / '.git' / 'worktrees' / 'wt1'}\n", encoding="utf-8")
    assert main_checkout_dir(wt / "pkg") == main
