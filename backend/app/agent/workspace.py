from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from typing import Iterator

from backend.app.core.settings import get_settings
#创建上下文变量
_workspace: ContextVar[Path | None] = ContextVar("codepilot_workspace", default=None)
def current_workspace():
    """当前任务的项目根目录"""
    scoped=_workspace.get()
    if scoped is not None:
        return scoped
    return Path(get_settings().agent_workspace_root).resolve()


@contextmanager
def use_workspace(path:str | Path)->Iterator[Path]:
    """
    在 with 块内把工作区切到指定目录。
    退出时自动恢复上一个值（异常退出也会恢复）。
    """
    resolved=Path(path).resolve()
    if not resolved.is_dir():
        raise NotADirectoryError(f"工作区不存在或者不是目录{resolved}")
    token=_workspace.set(resolved)
    try:
        yield resolved
    finally:
        _workspace.reset(token)



