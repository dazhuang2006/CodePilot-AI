"""测试工具"""
import os
import shlex
import subprocess
import sys
from pathlib import Path

from langchain_core.tools import tool

from backend.app.agent.workspace import current_workspace
from backend.app.core.settings import get_settings

_PASS_ENV_KEYS = ("PATH", "SYSTEMROOT", "TEMP", "TMP", "USERPROFILE", "HOME")

def _child_env()->dict[str,str]:
    #只给子进程必要的信息
    env = {key: os.environ[key] for key in _PASS_ENV_KEYS if key in os.environ}
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONUNBUFFERED"] = "1"
    return env


def _test_env(root: Path) -> dict[str, str]:
    """在最小环境的基础上，为 src 布局的仓库补上 PYTHONPATH。

    很多仓库用 src/ 布局且没有装成包，直接跑 pytest 会 ModuleNotFoundError。
    这里不装包（那需要联网和构建），只把 src 加进导入路径，足够跑纯 Python 项目。
    """
    env = _child_env()
    src = root / "src"
    if src.is_dir():
        existing = env.get("PYTHONPATH")
        env["PYTHONPATH"] = str(src) if not existing else f"{src}{os.pathsep}{existing}"
    return env

@tool(parse_docstring=True)
def run_pytest(pytest_args: str = "")->str:
    """在工作区目录里运行 pytest，返回退出码与测试输出。

    Args:
        pytest_args: 追加给 pytest 的参数，例如 "tests/test_page.py"；留空则运行全部测试。
    """
    settings=get_settings()
    root=current_workspace()
    #`sys.executable`：拿到当前进程正在跑的 Python 解释器路径
    command = [sys.executable, "-m", "pytest", "-q", "--tb=short", "-p", "no:cacheprovider"]
    #如果传入的参数有东西加到cmd后面
    if pytest_args.strip():
        command += shlex.split(pytest_args)
    try:
        completed = subprocess.run(
            #text=true结果以字符串输出
            #check=False`：命令退出码非 0（pytest 测试失败）不会自动抛 CalledProcessError，
            #我们自己后续读取 `completed.returncode` 判断结果


            command, cwd=root, capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=settings.agent_tool_exec_timeout_seconds,
            env=_test_env(root), check=False,
        )
    except subprocess.TimeoutExpired:
        return f"ERROR: 测试超过 {settings.agent_tool_exec_timeout_seconds} 秒未结束，已终止"
    output=(completed.stdout+completed.stderr).strip() or "无输出"
    limit=settings.agent_tool_exec_max_output_chars
    if len(output) > limit:
        output = "…(前面省略)…\n" + output[-limit:]
    return f"exit_code={completed.returncode}\n{output}"
