"""持久会话：同步与异步两套 checkpointer。

为什么需要两套：
- 同步图（`invoke`）只能用 `SqliteSaver`
- 异步图（`ainvoke`，HTTP 层用）只能用 `AsyncSqliteSaver`
LangGraph 对混用会直接报错，所以这里按调用方式分别提供。

两者指向同一个数据库文件：SQLite 允许多连接，写操作由它自己串行化。
"""

import sqlite3
from functools import lru_cache

import aiosqlite
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from pathlib import Path

from backend.app.core.settings import get_settings

_async_saver: AsyncSqliteSaver | None = None


@lru_cache
def get_checkpointer() -> SqliteSaver:
    """同步 checkpointer（脚本、CLI、同步图用）。"""
    path = Path(get_settings().checkpoint_db_path)
    path.parent.mkdir(exist_ok=True, parents=True)

    # check_same_thread=False：FastAPI 的线程池里也可能访问同一个连接
    conn = sqlite3.connect(str(path), check_same_thread=False)
    saver = SqliteSaver(conn)
    saver.setup()
    return saver


async def get_async_checkpointer() -> AsyncSqliteSaver:
    """异步 checkpointer（async 图、HTTP 端点用）。

    进程内复用同一个 saver：连接是 aiosqlite 的，跨请求共享没问题。
    """
    global _async_saver
    if _async_saver is not None:
        return _async_saver

    path = Path(get_settings().checkpoint_db_path)
    path.parent.mkdir(exist_ok=True, parents=True)

    conn = await aiosqlite.connect(str(path))
    saver = AsyncSqliteSaver(conn)
    await saver.setup()
    _async_saver = saver
    return saver


def reset_checkpointer() -> None:
    """测试用：清掉同步缓存。"""
    get_checkpointer.cache_clear()
