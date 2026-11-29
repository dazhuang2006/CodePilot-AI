"""git_checkpoint / git_diff：用真实的临时 git 仓库验证（不联网）。"""

import subprocess

import pytest

from backend.app.agent import workspace as workspace_mod
from backend.tools.vcs import git_checkpoint, git_diff


def _git(root, *args) -> str:
    completed = subprocess.run(
        ["git", *args], cwd=str(root), capture_output=True,
        text=True, encoding="utf-8", errors="replace", check=True,
    )
    return completed.stdout.strip()


@pytest.fixture
def repo(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-q")
    _git(root, "config", "user.email", "test@example.com")
    _git(root, "config", "user.name", "test")
    (root / "a.py").write_text("x = 1\n", encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "init")

    class FakeSettings:
        agent_workspace_root = root

    monkeypatch.setattr(workspace_mod, "get_settings", lambda: FakeSettings())
    return root


def test_checkpoint_commits_and_cleans_tree(repo) -> None:
    (repo / "a.py").write_text("x = 2\n", encoding="utf-8")

    result = git_checkpoint.invoke({"message": "fix: 把 1 改成 2"})

    assert result.startswith("已提交检查点")
    assert _git(repo, "status", "--porcelain") == ""
    assert "把 1 改成 2" in _git(repo, "log", "-1", "--pretty=%s")


def test_checkpoint_on_clean_tree_reports_nothing(repo) -> None:
    assert git_checkpoint.invoke({}).startswith("没有需要提交的改动")


def test_checkpoint_rejects_non_git_workspace(tmp_path, monkeypatch) -> None:
    class FakeSettings:
        agent_workspace_root = tmp_path

    monkeypatch.setattr(workspace_mod, "get_settings", lambda: FakeSettings())

    assert git_checkpoint.invoke({}).startswith("ERROR: 当前工作区不是 git 仓库")


def test_diff_shows_uncommitted_change(repo) -> None:
    (repo / "a.py").write_text("x = 2\n", encoding="utf-8")

    diff = git_diff.invoke({})

    assert "-x = 1" in diff
    assert "+x = 2" in diff


def test_diff_is_empty_after_checkpoint(repo) -> None:
    (repo / "a.py").write_text("x = 3\n", encoding="utf-8")
    git_checkpoint.invoke({"message": "checkpoint"})

    assert git_diff.invoke({}).startswith("没有未提交的改动")


def test_diff_has_no_side_effect_on_index(repo) -> None:
    """查看 diff 不能把改动变成暂存态。

    注意不能用 _git()：它会 strip 掉首尾空白，而 porcelain 输出里
    " M"（未暂存）和 "M "（已暂存）的区别正好靠这个前导空格表达。
    """
    (repo / "a.py").write_text("x = 4\n", encoding="utf-8")

    git_diff.invoke({})

    raw = subprocess.run(
        ["git", "status", "--porcelain"],
        cwd=str(repo), capture_output=True, text=True, encoding="utf-8",
    ).stdout
    assert raw.startswith(" M")


def test_diff_covers_staged_and_untracked(repo) -> None:
    (repo / "a.py").write_text("x = 5\n", encoding="utf-8")
    _git(repo, "add", "a.py")
    (repo / "new.py").write_text("print('hi')\n", encoding="utf-8")

    diff = git_diff.invoke({})

    assert "+x = 5" in diff
    assert "new.py" in diff                    # 未跟踪文件至少要出现在清单里
    assert "未跟踪的新文件" in diff
