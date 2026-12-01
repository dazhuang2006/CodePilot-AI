"""SQLite checkpointer 的建表与单例行为（不联网）。"""

import sqlite3

from backend.app.agent.store import persistence as persistence_mod


class _Settings:
    checkpoint_db_path = None          # 每个测试用 tmp_path 覆盖
    sqlite_busy_timeout_ms = 5_000     # 新增：连接时设的 busy_timeout


def _use(tmp_path, monkeypatch):
    settings = _Settings()
    settings.checkpoint_db_path = tmp_path / "data" / "cp.sqlite3"
    monkeypatch.setattr(persistence_mod, "get_settings", lambda: settings)
    persistence_mod.reset_checkpointer()
    return settings


def test_checkpointer_creates_tables(tmp_path, monkeypatch) -> None:
    settings = _use(tmp_path, monkeypatch)

    persistence_mod.get_checkpointer()

    assert settings.checkpoint_db_path.exists()
    with sqlite3.connect(str(settings.checkpoint_db_path)) as conn:
        tables = {
            row[0]
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
    assert {"checkpoints", "writes"} <= tables

    persistence_mod.reset_checkpointer()


def test_checkpointer_is_singleton(tmp_path, monkeypatch) -> None:
    _use(tmp_path, monkeypatch)

    first = persistence_mod.get_checkpointer()
    second = persistence_mod.get_checkpointer()

    assert first is second

    persistence_mod.reset_checkpointer()


def test_checkpointer_creates_parent_directory(tmp_path, monkeypatch) -> None:
    """data/ 目录不存在时也要能自动建，否则启动即崩。"""
    settings = _use(tmp_path, monkeypatch)
    assert not settings.checkpoint_db_path.parent.exists()

    persistence_mod.get_checkpointer()

    assert settings.checkpoint_db_path.parent.is_dir()
    persistence_mod.reset_checkpointer()


def test_checkpointer_enables_wal(tmp_path, monkeypatch) -> None:
    """并发读写要 WAL，否则 HTTP 与脚本同时写会 database is locked。"""
    settings = _use(tmp_path, monkeypatch)

    persistence_mod.get_checkpointer()

    with sqlite3.connect(str(settings.checkpoint_db_path)) as conn:
        mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
    assert mode.lower() == "wal"

    persistence_mod.reset_checkpointer()
