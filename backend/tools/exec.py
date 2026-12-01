"""测试工具：在工作区里跑 pytest。

两种执行方式：
- 默认走 Docker 沙箱（断网、只挂工作区、资源受限、用完即弃）
- CODEPILOT_SANDBOX_ENABLED=false 时回退宿主机，但仍只给子进程最小环境变量

安全边界全部由代码强制，不靠提示词：
- 可执行文件写死为 pytest，参数不可替换成任意命令
- 子进程只拿最小的环境变量，模型密钥不会泄露给被分析的代码
- 超时强杀、输出截断
"""

import os
import shlex
import subprocess
import sys
from pathlib import Path

from langchain_core.tools import tool

from backend.app.agent.integrations.sandbox import SandboxError, run_in_sandbox
from backend.app.agent.workspace import current_workspace
from backend.app.core.settings import get_settings

_PASS_ENV_KEYS = ("PATH", "SYSTEMROOT", "TEMP", "TMP", "USERPROFILE", "HOME")

_PYTEST_BASE = ["-m", "pytest", "-q", "--tb=short", "-p", "no:cacheprovider"]


def _child_env() -> dict[str, str]:
    # 只给子进程必要的信息；Windows 上 HOME 等变量可能根本不存在
    env = {key: os.environ[key] for key in _PASS_ENV_KEYS if key in os.environ}
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONUNBUFFERED"] = "1"
    return env


def _test_env(root: Path) -> dict[str, str]:
    """在最小环境的基础上，为 src 布局的仓库补上 PYTHONPATH。"""
    env = _child_env()
    src = root / "src"
    if src.is_dir():
        existing = env.get("PYTHONPATH")
        env["PYTHONPATH"] = str(src) if not existing else f"{src}{os.pathsep}{existing}"
    return env


@tool(parse_docstring=True)
def run_pytest(pytest_args: str = "") -> str:
    """在工作区目录里运行 pytest，返回退出码与测试输出。

    Args:
        pytest_args: 追加给 pytest 的参数，例如 "tests/test_page.py"；留空则运行全部测试。
    """
    settings = get_settings()
    root = current_workspace()
    extra = shlex.split(pytest_args)

    if settings.sandbox_enabled:
        try:
            completed = run_in_sandbox(["python", *_PYTEST_BASE, *extra], root)
        except SandboxError as exc:
            return f"ERROR: {exc}"
        engine = "docker"
    else:
        command = [sys.executable, *_PYTEST_BASE, *extra]
        try:
            completed = subprocess.run(
                command, cwd=root, capture_output=True, text=True, encoding="utf-8",
                errors="replace", timeout=settings.agent_tool_exec_timeout_seconds,
                env=_test_env(root), check=False,
            )
        except subprocess.TimeoutExpired:
            return f"ERROR: 测试超过 {settings.agent_tool_exec_timeout_seconds:.0f} 秒未结束，已终止"
        engine = "host"

    output = (completed.stdout + completed.stderr).strip() or "(无输出)"
    limit = settings.agent_tool_exec_max_output_chars
    if len(output) > limit:
        output = "…(前面省略)…\n" + output[-limit:]

    return f"exit_code={completed.returncode} (engine={engine})\n{output}"
