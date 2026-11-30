"""持久会话"""
import sqlite3
from functools import lru_cache

from langgraph.checkpoint.sqlite import SqliteSaver
from pathlib import Path
from backend.app.core.settings import get_settings


@lru_cache
def get_checkpointer()->SqliteSaver:
    path=Path(get_settings().checkpoint_db_path)
    #确保父目录存在
    path.parent.mkdir(exist_ok=True, parents=True)
    #连接数据库
    #check参数默认 sqlite3 连接只允许创建它的线程使用
    conn=sqlite3.connect(str(path),check_same_thread=False)
    saver=SqliteSaver(conn)
    saver.setup()
    return saver

def reset_checkpointer():
    #清除缓存，重新连接
    get_checkpointer.cache_clear()