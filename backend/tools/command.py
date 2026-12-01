"""通用命令工具：白名单 + 禁用 shell 语法 + 沙箱执行。"""
import re
import shlex
import subprocess
from pathlib import Path

from langchain_core.tools import tool

from backend.app.agent.integrations.sandbox import SandboxError, run_in_sandbox
from backend.app.agent.workspace import current_workspace
from backend.app.core.settings import get_settings
from backend.tools.exec import _test_env

# 命令 -> 允许的子命令（None 表示不限）
ALLOWED: dict[str, set[str] | None] = {
    "git": {"status", "diff", "log", "show", "rev-parse", "ls-files"},
    "pytest": None,
    "ruff": None,
    "mypy": None,
    "ls": None,
    "cat": None,
    "find": None,
}

# 出现任何一个就说明这不是"单条命令"，而是 shell 脚本
FORBIDDEN_TOKENS = ("|", "&", ";", "<", ">", "`", "$(", "${", "\n", "\r")

# 绝对路径（含 Windows 盘符）
ABSOLUTE_RE = re.compile(r"^(?:[A-Za-z]:|[\\/])")


class CommandNotAllowed(ValueError):
    """命令不在白名单，或包含被禁止的语法。"""


def validate_command(command:str)->list[str]:
    """检验命令"""
    text=command.strip()

    if not text:
        raise CommandNotAllowed(f"命令为空")
    for token in FORBIDDEN_TOKENS:
        if token in text:
            raise CommandNotAllowed(f"不支持shell语法{token}")
    try:
        argv=shlex.split(text)
    except ValueError as exc:
        raise CommandNotAllowed(f"命令解析错误{exc}")from exc
    if not argv:
        raise CommandNotAllowed(f"命令行为空")

    program = Path(argv[0]).name.lower()
    if program not in ALLOWED:
        raise CommandNotAllowed(
            f"命令不在白名单：{program}（允许：{', '.join(sorted(ALLOWED))}）"
        )

    subcommands = ALLOWED[program]
    if subcommands is not None:
        if len(argv) < 2:
            raise CommandNotAllowed(
                f"{program} 需要子命令（允许：{', '.join(sorted(subcommands))}）"
            )
        if argv[1].lower() not in subcommands:
            raise CommandNotAllowed(
                f"{program} {argv[1]} 不在白名单（允许：{', '.join(sorted(subcommands))}）"
            )
        for arg in argv[1:]:
            if arg.startswith(("-c", "-C", "--exec", "--upload-pack", "--receive-pack")):
                raise CommandNotAllowed(f"{program} 的 {arg} 参数被禁止")

    for arg in argv[1:]:
        if ABSOLUTE_RE.match(arg) or ".." in Path(arg).parts:
            raise CommandNotAllowed(f"参数不能是绝对路径或包含 ..：{arg}")

    return argv

@tool(parse_docstring=True)
def run_command(command:str)->str:
    """在工作区内执行一条受限命令（Docker 沙箱、断网）。

    Args:
        command: 单条命令，例如 "git status"、"pytest -q"、"ruff check ."。不支持管道、重定向与命令替换。
    """
    settings=get_settings()
    try:
        argv=validate_command(command)
    except CommandNotAllowed as exc:
        return f"ERROR:{exc}"
    root=current_workspace()
    if settings.sandbox_enabled:
        try:
            completed=run_in_sandbox(argv,root)
        except SandboxError as exc:
            return f"ERROR:{exc}"
        engine = "docker"
    else:
        try:
            completed = subprocess.run(
                argv, cwd=root, capture_output=True, text=True, encoding="utf-8",
                errors="replace", timeout=settings.agent_tool_exec_timeout_seconds,
                env=_test_env(root), check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            return f"ERROR: 执行失败: {exc}"
        engine = "host"
    output = (completed.stdout + completed.stderr).strip() or "(无输出)"
    limit = settings.agent_tool_exec_max_output_chars
    if len(output) > limit:
        output = "…(前面省略)…\n" + output[-limit:]

    return f"exit_code={completed.returncode} (engine={engine}, command={' '.join(argv)})\n{output}"


