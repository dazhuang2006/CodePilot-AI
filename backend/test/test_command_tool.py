"""run_command 的白名单与反注入（不联网、不起容器）。"""

import pytest

from backend.tools import command as command_mod
from backend.tools.command import CommandNotAllowed, run_command, validate_command


class _Settings:
    sandbox_enabled = True
    agent_tool_exec_timeout_seconds = 5
    agent_tool_exec_max_output_chars = 200


def test_allows_whitelisted_commands() -> None:
    assert validate_command("git status") == ["git", "status"]
    assert validate_command("git log --oneline -5") == ["git", "log", "--oneline", "-5"]
    assert validate_command("pytest -q") == ["pytest", "-q"]
    assert validate_command("ruff check .") == ["ruff", "check", "."]


@pytest.mark.parametrize(
    "command",
    [
        "rm -rf /",                       # 不在白名单
        "curl http://evil",               # 不在白名单
        "git status; rm -rf /",           # 分号拼接
        "cat app.py | sh",                # 管道
        "pytest && rm x",                 # 与运算
        "$(whoami)",                      # 命令替换
        "cat `id`",                       # 反引号
        "git -c core.pager=cat log",      # 危险参数
        "git branch -D main",             # 子命令不在白名单
        "cat ../../etc/passwd",           # 路径穿越
        "",                               # 空命令
    ],
)
def test_rejects_dangerous_commands(command: str) -> None:
    with pytest.raises(CommandNotAllowed):
        validate_command(command)


def test_tool_returns_error_instead_of_raising(monkeypatch) -> None:
    monkeypatch.setattr(command_mod, "get_settings", lambda: _Settings())

    result = run_command.invoke({"command": "rm -rf /"})

    assert result.startswith("ERROR:")
    assert "白名单" in result


def test_tool_runs_in_sandbox(monkeypatch, tmp_path) -> None:
    class Completed:
        returncode = 0
        stdout = "On branch main\n"
        stderr = ""

    calls: dict[str, list[str]] = {}

    def fake_sandbox(argv, root):
        calls["argv"] = argv
        return Completed()

    monkeypatch.setattr(command_mod, "get_settings", lambda: _Settings())
    monkeypatch.setattr(command_mod, "current_workspace", lambda: tmp_path)
    monkeypatch.setattr(command_mod, "run_in_sandbox", fake_sandbox)

    result = run_command.invoke({"command": "git status"})

    assert result.startswith("exit_code=0 (engine=docker")
    assert calls["argv"] == ["git", "status"]
    assert "On branch main" in result


def test_output_is_truncated(monkeypatch, tmp_path) -> None:
    class Completed:
        returncode = 0
        stdout = "x" * 500
        stderr = ""

    monkeypatch.setattr(command_mod, "get_settings", lambda: _Settings())
    monkeypatch.setattr(command_mod, "current_workspace", lambda: tmp_path)
    monkeypatch.setattr(command_mod, "run_in_sandbox", lambda argv, root: Completed())

    result = run_command.invoke({"command": "ls"})

    assert "前面省略" in result
    assert len(result) < 500