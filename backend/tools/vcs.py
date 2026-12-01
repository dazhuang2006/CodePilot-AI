"""版本控制工具：写之前打检查点，写完看 diff。

复用 app/agent/github.py 里的 git 封装（commit_all / full_diff），
避免在工具层再写一套 git 命令。
"""

import subprocess
from pathlib import Path

from langchain_core.tools import tool

from backend.app.agent.integrations import github
from backend.app.agent.workspace import current_workspace


def _rev_parse(root: Path) -> str:
    completed = subprocess.run(
        ["git", "rev-parse", "--short", "HEAD"],
        cwd=str(root), capture_output=True, text=True,
        encoding="utf-8", errors="replace", check=False,
    )
    return completed.stdout.strip() or "?"


@tool(parse_docstring=True)
def git_checkpoint(message: str = "codepilot: checkpoint") -> str:
    """把当前工作区的改动提交成一个 commit，作为可回滚的检查点。

    Args:
        message: 提交信息，建议说明这次要做什么改动。
    """
    root = current_workspace()
    if not (root / ".git").exists():
        return "ERROR: 当前工作区不是 git 仓库，无法打检查点"

    try:
        committed = github.commit_all(root, message)
    except github.GitHubError as exc:
        return f"ERROR: {exc}"

    if not committed:
        return "没有需要提交的改动（工作区已经是干净的）"
    return f"已提交检查点 {_rev_parse(root)}：{message}"


@tool(parse_docstring=True)
def git_diff() -> str:
    """显示工作区里尚未提交的完整改动（unified diff）。"""
    root = current_workspace()
    if not (root / ".git").exists():
        return "ERROR: 当前工作区不是 git 仓库"

    try:
        diff = github.full_diff(root)
    except github.GitHubError as exc:
        return f"ERROR: {exc}"

    return diff.strip() or "没有未提交的改动"
