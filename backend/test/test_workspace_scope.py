"""工作区作用域测试：验证同一进程里能切换、能恢复、能并发隔离。"""

import asyncio
from pathlib import Path

import pytest

from backend.app.agent.workspace import current_workspace, use_workspace


def test_default_is_settings_root() -> None:
    from backend.app.core.settings import get_settings

    assert current_workspace() == Path(get_settings().agent_workspace_root).resolve()


def test_use_workspace_switches_and_restores(tmp_path) -> None:
    before = current_workspace()

    with use_workspace(tmp_path) as scoped:
        assert scoped == tmp_path.resolve()
        assert current_workspace() == tmp_path.resolve()

    assert current_workspace() == before


def test_use_workspace_rejects_missing_dir(tmp_path) -> None:
    with pytest.raises(NotADirectoryError):
        with use_workspace(tmp_path / "nope"):
            pass


def test_workspaces_are_isolated_between_tasks(tmp_path) -> None:
    a = tmp_path / "a"
    b = tmp_path / "b"
    a.mkdir()
    b.mkdir()

    seen: dict[str, Path] = {}

    async def job(name: str, path: Path) -> None:
        with use_workspace(path):
            await asyncio.sleep(0.05)      # 故意让两个任务交错
            seen[name] = current_workspace()

    async def main() -> None:
        await asyncio.gather(job("a", a), job("b", b))

    asyncio.run(main())

    assert seen["a"] == a.resolve()
    assert seen["b"] == b.resolve()