"""持久会话：同步与异步两套 checkpointer。

"""

import sqlite3
from functools import lru_cache

import aiosqlite
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from pathlib import Path

from backend.app.core.settings import get_settings

_async_saver: AsyncSqliteSaver | None = None
_async_conn: "aiosqlite.Connection | None" = None


@lru_cache
def get_checkpointer() -> SqliteSaver:
    """同步 checkpointer（脚本、CLI、同步图用）。"""
    path = Path(get_settings().checkpoint_db_path)
    path.parent.mkdir(exist_ok=True, parents=True)

    # check_same_thread=False：FastAPI 的线程池里也可能访问同一个连接


    settings = get_settings()
    conn = sqlite3.connect(str(path), check_same_thread=False)
    _apply_pragmas(conn, settings.sqlite_busy_timeout_ms)
    saver = SqliteSaver(conn)
    saver.setup()                    # CREATE TABLE IF NOT EXISTS checkpoints / writes
    return saver


async def get_async_checkpointer() -> AsyncSqliteSaver:
    """异步 checkpointer（async 图、HTTP 端点用）。

    进程内复用同一个 saver：aiosqlite 的连接跑在独立线程里，
    每次新建都会多一个线程，而且进程退出时不会自己收掉——所以必须缓存。
    """
    global _async_saver, _async_conn
    if _async_saver is not None:
        return _async_saver

    path = Path(get_settings().checkpoint_db_path)
    path.parent.mkdir(exist_ok=True, parents=True)

    conn = await aiosqlite.connect(str(path))
    await _apply_pragmas_async(conn, get_settings().sqlite_busy_timeout_ms)
    saver = AsyncSqliteSaver(conn)
    await saver.setup()              # 异步版要 await

    _async_conn = conn
    _async_saver = saver
    return saver


async def close_async_checkpointer() -> None:
    """关掉异步连接。

    不关的话进程退不掉：aiosqlite 的工作线程还在等消息，
    脚本或服务 shutdown 时会挂住（实测踩过）。
    """
    global _async_saver, _async_conn
    if _async_conn is not None:
        await _async_conn.close()
    _async_conn = None
    _async_saver = None


def reset_checkpointer() -> None:
    """测试用：清掉同步缓存。"""
    get_checkpointer.cache_clear()


def _apply_pragmas(conn: sqlite3.Connection, timeout_ms: int) -> None:
    """WAL 让读不阻塞写；busy_timeout 让并发写等一会儿而不是立刻报 locked。"""
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute(f"PRAGMA busy_timeout={timeout_ms}")


async def _apply_pragmas_async(conn: aiosqlite.Connection, timeout_ms: int) -> None:
    await conn.execute("PRAGMA journal_mode=WAL")
    await conn.execute("PRAGMA synchronous=NORMAL")
    await conn.execute(f"PRAGMA busy_timeout={timeout_ms}")
    await conn.commit()
