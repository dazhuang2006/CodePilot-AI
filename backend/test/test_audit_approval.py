"""审计与审批中间件（不联网、不碰真实工具）。"""

import asyncio
import json

from langchain.agents.middleware import ToolCallRequest
from langchain_core.messages import ToolMessage

from backend.app.agent.middleware import approval as approval_mod, audit as audit_mod
from backend.app.agent.middleware.approval import ApprovalMiddleware
from backend.app.agent.middleware.audit import AuditMiddleware


class _AuditSettings:
    agent_audit_enabled = True
    agent_audit_dir = None          # 测试里替换成 tmp_path


class _ApprovalSettings:
    agent_approval_mode = "auto"


def _request(name: str, args: dict | None = None) -> ToolCallRequest:
    return ToolCallRequest(
        tool_call={"name": name, "args": args or {}, "id": "call_1"},
        tool=None,
        state=None,
        runtime=None,
    )


def test_audit_writes_one_line_per_call(tmp_path, monkeypatch) -> None:
    settings = _AuditSettings()
    settings.agent_audit_dir = tmp_path
    monkeypatch.setattr(audit_mod, "get_settings", lambda: settings)

    def handler(request):
        return ToolMessage(content="ok", tool_call_id="call_1", name=request.tool_call["name"])

    AuditMiddleware().wrap_tool_call(_request("read_file", {"path": "a.py"}), handler)

    lines = (tmp_path / "audit.jsonl").read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) == 1
    entry = json.loads(lines[0])
    assert entry["tool"] == "read_file"
    assert entry["ok"] is True
    assert "a.py" in entry["args"]


def test_audit_records_failure_and_rethrows(tmp_path, monkeypatch) -> None:
    settings = _AuditSettings()
    settings.agent_audit_dir = tmp_path
    monkeypatch.setattr(audit_mod, "get_settings", lambda: settings)

    def handler(request):
        raise RuntimeError("boom")

    try:
        AuditMiddleware().wrap_tool_call(_request("run_pytest"), handler)
    except RuntimeError:
        pass

    entry = json.loads((tmp_path / "audit.jsonl").read_text(encoding="utf-8").strip())
    assert entry["ok"] is False
    assert "boom" in entry["error"]


def test_approval_auto_allows(monkeypatch) -> None:
    monkeypatch.setattr(approval_mod, "get_settings", lambda: _ApprovalSettings())
    called = {"n": 0}

    def handler(request):
        called["n"] += 1
        return ToolMessage(content="done", tool_call_id="call_1", name="replace_in_file")

    ApprovalMiddleware().wrap_tool_call(_request("replace_in_file"), handler)
    assert called["n"] == 1


def test_approval_deny_blocks_without_calling_handler(monkeypatch) -> None:
    class Deny:
        agent_approval_mode = "deny"

    monkeypatch.setattr(approval_mod, "get_settings", lambda: Deny())
    called = {"n": 0}

    def handler(request):
        called["n"] += 1
        return ToolMessage(content="done", tool_call_id="call_1", name="replace_in_file")

    result = ApprovalMiddleware().wrap_tool_call(_request("replace_in_file"), handler)

    assert called["n"] == 0
    assert "拒绝执行" in result.content


def test_approval_cli_respects_user_answer(monkeypatch) -> None:
    class Cli:
        agent_approval_mode = "cli"

    monkeypatch.setattr(approval_mod, "get_settings", lambda: Cli())
    monkeypatch.setattr(approval_mod, "_ask_cli", lambda name, args: False)
    called = {"n": 0}

    def handler(request):
        called["n"] += 1
        return ToolMessage(content="done", tool_call_id="call_1", name="replace_in_file")

    result = ApprovalMiddleware().wrap_tool_call(_request("replace_in_file"), handler)

    assert called["n"] == 0
    assert result.content.startswith("拒绝执行")


def test_readonly_tools_skip_approval(monkeypatch) -> None:
    class Deny:
        agent_approval_mode = "deny"

    monkeypatch.setattr(approval_mod, "get_settings", lambda: Deny())

    def handler(request):
        return ToolMessage(content="内容", tool_call_id="call_1", name="read_file")

    result = ApprovalMiddleware().wrap_tool_call(_request("read_file"), handler)

    assert result.content == "内容"


# ---------- 异步路径：必须真的 await，否则拿到的是协程 ----------

def test_async_audit_awaits_handler(tmp_path, monkeypatch) -> None:
    settings = _AuditSettings()
    settings.agent_audit_dir = tmp_path
    monkeypatch.setattr(audit_mod, "get_settings", lambda: settings)

    async def handler(request):
        await asyncio.sleep(0.02)
        return ToolMessage(content="ok", tool_call_id="call_1", name="read_file")

    result = asyncio.run(
        AuditMiddleware().awrap_tool_call(_request("read_file"), handler)
    )

    assert isinstance(result, ToolMessage)          # 不是协程
    assert result.content == "ok"

    entry = json.loads((tmp_path / "audit.jsonl").read_text(encoding="utf-8").strip())
    assert entry["ok"] is True
    assert entry["result_chars"] == len(str(result))  # 记录的是结果，不是协程 repr
    assert entry["duration_ms"] >= 10                 # 确实等过


def test_async_approval_denies_without_running(monkeypatch) -> None:
    class Deny:
        agent_approval_mode = "deny"

    monkeypatch.setattr(approval_mod, "get_settings", lambda: Deny())
    called = {"n": 0}

    async def handler(request):
        called["n"] += 1
        return ToolMessage(content="done", tool_call_id="call_1", name="replace_in_file")

    result = asyncio.run(
        ApprovalMiddleware().awrap_tool_call(_request("replace_in_file"), handler)
    )

    assert called["n"] == 0
    assert result.content.startswith("拒绝执行")


def test_async_approval_allows_and_awaits(monkeypatch) -> None:
    monkeypatch.setattr(approval_mod, "get_settings", lambda: _ApprovalSettings())

    async def handler(request):
        return ToolMessage(content="done", tool_call_id="call_1", name="replace_in_file")

    result = asyncio.run(
        ApprovalMiddleware().awrap_tool_call(_request("replace_in_file"), handler)
    )

    assert isinstance(result, ToolMessage)
    assert result.content == "done"