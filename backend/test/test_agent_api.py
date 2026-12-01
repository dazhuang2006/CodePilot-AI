"""Agent 接口测试：打桩掉真实模型调用，只验证 HTTP 契约。"""

from pathlib import Path

from fastapi.testclient import TestClient

from backend.app.agent.runner import AgentRunResult
from backend.app.api.routes import agent as agent_route
from backend.app.main import app

client = TestClient(app, client=("127.0.0.1", 50000))


def _fake_result(question: str, thread_id: str = "") -> AgentRunResult:
    return AgentRunResult(
        question=question,
        answer="好的",
        messages=[],
        input_tokens=1,
        output_tokens=2,
        total_tokens=3,
        model_calls=1,
        tool_calls=0,
        duration_ms=5,
        thread_id=thread_id,
    )


def test_agent_endpoint_returns_answer(monkeypatch) -> None:
    # 签名必须和路由调用处一致：route 现在会传 (question, workspace, thread_id)
    async def fake_arun(
        question: str, workspace: str | None = None, thread_id: str | None = None
    ) -> AgentRunResult:
        return _fake_result(question, thread_id or "")

    monkeypatch.setattr(agent_route, "async_run_agent", fake_arun)
    response = client.post("/api/agent", json={"question": "你好"})

    assert response.status_code == 200
    body = response.json()
    assert body["answer"] == "好的"
    assert body["usage"]["total_tokens"] == 3
    assert body["thread_id"] == ""


def test_agent_endpoint_forwards_workspace(monkeypatch) -> None:
    """workspace 字段必须透传到 runner，否则会静默分析错仓库。"""
    captured: dict[str, str | None] = {}

    async def fake_arun(
        question: str, workspace: str | None = None, thread_id: str | None = None
    ) -> AgentRunResult:
        captured["workspace"] = workspace
        return _fake_result(question)

    monkeypatch.setattr(agent_route, "async_run_agent", fake_arun)
    # 安全层单独测（test_security_api.py），这里只验证透传
    monkeypatch.setattr(agent_route, "ensure_workspace_allowed", lambda raw: Path(raw) if raw else None)
    response = client.post("/api/agent", json={"question": "看一下", "workspace": "workspaces/demo"})

    assert response.status_code == 200
    assert captured["workspace"] == str(Path("workspaces/demo"))


def test_agent_endpoint_forwards_thread_id(monkeypatch) -> None:
    """多轮对话靠 thread_id 串起来，必须原样透传并回给调用方。"""
    captured: dict[str, str | None] = {}

    async def fake_arun(
        question: str, workspace: str | None = None, thread_id: str | None = None
    ) -> AgentRunResult:
        captured["thread_id"] = thread_id
        return _fake_result(question, thread_id or "")

    monkeypatch.setattr(agent_route, "async_run_agent", fake_arun)
    response = client.post("/api/agent", json={"question": "继续说", "thread_id": "t-42"})

    assert response.status_code == 200
    assert captured["thread_id"] == "t-42"
    assert response.json()["thread_id"] == "t-42"


def test_agent_endpoint_rejects_empty_question() -> None:
    response = client.post("/api/agent", json={"question": ""})

    assert response.status_code == 422