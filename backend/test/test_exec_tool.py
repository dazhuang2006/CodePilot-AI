"""run_pytest 的截断、超时与子进程环境隔离（不真的跑 pytest）。"""

import subprocess

from backend.tools import exec as exec_mod
from backend.tools.exec import run_pytest


class _Settings:
    sandbox_enabled = False                     # 这批测试验证宿主机路径
    agent_tool_exec_timeout_seconds = 5
    agent_tool_exec_max_output_chars = 40


def test_returns_exit_code_and_truncates_output(monkeypatch, tmp_path) -> None:
    class Completed:
        returncode = 1
        stdout = "x" * 200 + "\nFAILED tests/test_page.py::test_count"
        stderr = ""

    monkeypatch.setattr(exec_mod, "get_settings", lambda: _Settings())
    monkeypatch.setattr(exec_mod, "current_workspace", lambda: tmp_path)
    monkeypatch.setattr(exec_mod.subprocess, "run", lambda *a, **k: Completed())

    result = run_pytest.invoke({})

    assert result.startswith("exit_code=1")
    assert "前面省略" in result
    assert "FAILED tests/test_page.py" in result


def test_passes_pytest_args_through(monkeypatch, tmp_path) -> None:
    captured: dict[str, list[str]] = {}

    class Completed:
        returncode = 0
        stdout = "1 passed"
        stderr = ""

    def fake_run(command, **kwargs):
        captured["command"] = command
        return Completed()

    monkeypatch.setattr(exec_mod, "get_settings", lambda: _Settings())
    monkeypatch.setattr(exec_mod, "current_workspace", lambda: tmp_path)
    monkeypatch.setattr(exec_mod.subprocess, "run", fake_run)

    run_pytest.invoke({"pytest_args": "tests/test_page.py -k count"})

    assert "tests/test_page.py" in captured["command"]
    assert "-k" in captured["command"]
    assert captured["command"][0].endswith(("python.exe", "python"))


def test_timeout_is_reported(monkeypatch, tmp_path) -> None:
    def fake_run(*args, **kwargs):
        raise subprocess.TimeoutExpired(cmd="pytest", timeout=5)

    monkeypatch.setattr(exec_mod, "get_settings", lambda: _Settings())
    monkeypatch.setattr(exec_mod, "current_workspace", lambda: tmp_path)
    monkeypatch.setattr(exec_mod.subprocess, "run", fake_run)

    assert run_pytest.invoke({}).startswith("ERROR: 测试超过")


def test_child_env_does_not_leak_secrets(monkeypatch, tmp_path) -> None:
    """被分析的仓库代码可能读环境变量，密钥绝不能传进去。"""
    monkeypatch.setattr(exec_mod, "get_settings", lambda: _Settings())
    monkeypatch.setattr(exec_mod, "current_workspace", lambda: tmp_path)
    monkeypatch.setenv("CODEPILOT_LLM_API_KEY", "sk-should-not-leak")

    captured: dict[str, dict] = {}

    class Completed:
        returncode = 0
        stdout = "ok"
        stderr = ""

    def fake_run(command, **kwargs):
        captured["env"] = kwargs.get("env", {})
        return Completed()

    monkeypatch.setattr(exec_mod.subprocess, "run", fake_run)
    run_pytest.invoke({})

    assert "CODEPILOT_LLM_API_KEY" not in captured["env"]


def test_child_env_survives_missing_variables(monkeypatch) -> None:
    """PATH 之外的变量（如 HOME）在 Windows 上可能根本不存在，不能 KeyError。"""
    for key in exec_mod._PASS_ENV_KEYS:
        monkeypatch.delenv(key, raising=False)

    env = exec_mod._child_env()

    assert env["PYTHONIOENCODING"] == "utf-8"
    assert "PATH" not in env


def test_src_layout_gets_pythonpath(tmp_path) -> None:
    """src/ 布局的仓库没装成包时，要能把 src 加进导入路径。"""
    (tmp_path / "src" / "demo").mkdir(parents=True)

    env = exec_mod._test_env(tmp_path)

    assert str(tmp_path / "src") in env["PYTHONPATH"]


def test_flat_layout_has_no_pythonpath(tmp_path) -> None:
    env = exec_mod._test_env(tmp_path)

    assert "PYTHONPATH" not in env


def test_uses_sandbox_when_enabled(monkeypatch, tmp_path) -> None:
    """沙箱开启时走 Docker，且结果里标注 engine=docker。"""
    class Enabled(_Settings):
        sandbox_enabled = True

    class Completed:
        returncode = 0
        stdout = "7 passed"
        stderr = ""

    calls: dict[str, list[str]] = {}

    def fake_sandbox(command, root):
        calls["command"] = command
        return Completed()

    monkeypatch.setattr(exec_mod, "get_settings", lambda: Enabled())
    monkeypatch.setattr(exec_mod, "current_workspace", lambda: tmp_path)
    monkeypatch.setattr(exec_mod, "run_in_sandbox", fake_sandbox)

    result = run_pytest.invoke({"pytest_args": "tests/test_page.py"})

    assert result.startswith("exit_code=0 (engine=docker)")
    assert calls["command"][:2] == ["python", "-m"]
    assert "tests/test_page.py" in calls["command"]


def test_reports_sandbox_error(monkeypatch, tmp_path) -> None:
    class Enabled(_Settings):
        sandbox_enabled = True

    def boom(command, root):
        raise exec_mod.SandboxError("Docker 不可用")

    monkeypatch.setattr(exec_mod, "get_settings", lambda: Enabled())
    monkeypatch.setattr(exec_mod, "current_workspace", lambda: tmp_path)
    monkeypatch.setattr(exec_mod, "run_in_sandbox", boom)

    assert run_pytest.invoke({}).startswith("ERROR: Docker 不可用")
