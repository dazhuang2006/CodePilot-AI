"""Docker 沙箱：在工作区上跑命令，与宿主机隔离。

隔离手段（全部由代码强制）：
- --network none      断网，恶意代码无法外联
- -v <workspace>:/workspace  只挂工作区，宿主其它目录不可见
- --read-only + tmpfs 容器文件系统只读，/tmp 除外
- --memory/--cpus/--pids-limit  资源上限，防 fork 炸弹与内存打满
- --rm + 超时         用完即弃，不留残留进程
"""

import shutil
import subprocess
from pathlib import Path

from backend.app.core.settings import get_settings

WORKDIR = "/workspace"


class SandboxError(RuntimeError):
    """沙箱不可用或执行失败。"""


def docker_available() -> bool:
    """Docker CLI 存在且守护进程可用。"""
    if shutil.which("docker") is None:
        return False
    try:
        completed = subprocess.run(
            ["docker", "info", "--format", "{{.ServerVersion}}"],
            capture_output=True, text=True, timeout=10, check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return completed.returncode == 0


def build_docker_command(command: list[str], workspace: Path, settings) -> list[str]:
    """拼出 docker run 的完整参数（纯函数，方便测试）。"""
    ws = Path(workspace).resolve()

    args = [
        "docker", "run", "--rm",
        "--network", "none",
        "--memory", settings.sandbox_memory,
        "--cpus", settings.sandbox_cpus,
        "--pids-limit", str(settings.sandbox_pids_limit),
        "--read-only",
        "--tmpfs", "/tmp:size=64m",
        "-v", f"{ws}:{WORKDIR}",
        "-w", WORKDIR,
        "-e", "PYTHONIOENCODING=utf-8",
        "-e", "PYTHONDONTWRITEBYTECODE=1",
        "-e", "PYTHONUNBUFFERED=1",
    ]

    # src 布局的仓库：把 src 加进导入路径，否则容器里也 ModuleNotFoundError
    if (ws / "src").is_dir():
        args += ["-e", f"PYTHONPATH={WORKDIR}/src"]

    args.append(settings.sandbox_image)
    args.extend(command)
    return args


def run_in_sandbox(
    command: list[str],
    workspace: Path,
    timeout: float | None = None,
) -> subprocess.CompletedProcess:
    """在沙箱容器里执行命令，返回与 subprocess.run 相同结构的结果。"""
    settings = get_settings()

    if not docker_available():
        raise SandboxError(
            "Docker 不可用（守护进程没启动？）。请启动 Docker Desktop，"
            "或设置 CODEPILOT_SANDBOX_ENABLED=false 回退到宿主机执行"
        )

    docker_command = build_docker_command(command, workspace, settings)
    limit = timeout if timeout is not None else settings.sandbox_timeout_seconds

    try:
        return subprocess.run(
            docker_command,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=limit,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise SandboxError(f"沙箱执行超过 {limit:.0f} 秒，已终止") from exc
