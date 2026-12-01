"""Docker 沙箱的命令拼装与可用性判断（不真的起容器）。"""

from pathlib import Path

import pytest

from backend.app.agent.integrations import sandbox as sandbox_mod
from backend.app.agent.integrations.sandbox import SandboxError, build_docker_command, docker_available, run_in_sandbox


class _Settings:
    sandbox_image = "codepilot-sandbox:latest"
    sandbox_memory = "512m"
    sandbox_cpus = "1"
    sandbox_pids_limit = 256
    sandbox_timeout_seconds = 30.0


def _workspace(tmp_path: Path) -> Path:
    ws = tmp_path / "ws"
    ws.mkdir()
    return ws


def test_command_has_isolation_flags(tmp_path) -> None:
    ws = _workspace(tmp_path)

    command = build_docker_command(["python", "-m", "pytest"], ws, _Settings())

    joined = " ".join(command)
    assert "--network none" in joined          # 断网
    assert "--rm" in command                   # 用完即弃
    assert "--read-only" in command            # 容器文件系统只读
    assert "--pids-limit 256" in joined
    assert "--memory 512m" in joined
    assert f"{ws}:{'/workspace'}" in joined    # 只挂工作区
    assert command[-2:] == ["-m", "pytest"]    # 用户命令在镜像之后


def test_workspace_is_mounted_at_workdir(tmp_path) -> None:
    ws = _workspace(tmp_path)

    command = build_docker_command(["python", "-V"], ws, _Settings())

    assert "-w" in command
    assert command[command.index("-w") + 1] == "/workspace"
    assert command[command.index("-v") + 1].endswith(":/workspace")


def test_src_layout_adds_pythonpath(tmp_path) -> None:
    ws = _workspace(tmp_path)
    (ws / "src").mkdir()

    command = build_docker_command(["python", "-V"], ws, _Settings())

    assert "PYTHONPATH=/workspace/src" in command


def test_flat_layout_has_no_pythonpath(tmp_path) -> None:
    ws = _workspace(tmp_path)

    command = build_docker_command(["python", "-V"], ws, _Settings())

    assert not any("PYTHONPATH" in part for part in command)


def test_docker_available_false_without_cli(monkeypatch) -> None:
    monkeypatch.setattr(sandbox_mod.shutil, "which", lambda name: None)

    assert docker_available() is False


def test_run_in_sandbox_raises_when_docker_missing(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(sandbox_mod, "docker_available", lambda: False)
    monkeypatch.setattr(sandbox_mod, "get_settings", lambda: _Settings())

    with pytest.raises(SandboxError) as exc:
        run_in_sandbox(["python", "-V"], _workspace(tmp_path))

    assert "Docker 不可用" in str(exc.value)
