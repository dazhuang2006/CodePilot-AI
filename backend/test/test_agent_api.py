"""Agent 接口测试：打桩掉真实模型调用，只验证 HTTP 契约。"""

from fastapi.testclient import TestClient

from backend.app.agent.runner import AgentRunResult
from backend.app.api.routes import agent as agent_route
from backend.app.main import app

client = TestClient(app)


def _fake_result(question: str) -> AgentRunResult:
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
    )


def test_agent_endpoint_returns_answer(monkeypatch) -> None:
    async def fake_arun(question: str) -> AgentRunResult:
        return _fake_result(question)

    monkeypatch.setattr(agent_route, "async_run_agent", fake_arun)
    response = client.post("/api/agent", json={"question": "你好"})

    assert response.status_code == 200
    body = response.json()
    assert body["answer"] == "好的"
    assert body["usage"]["total_tokens"] == 3


def test_agent_endpoint_rejects_empty_question() -> None:
    response = client.post("/api/agent", json={"question": ""})

    assert response.status_code == 422