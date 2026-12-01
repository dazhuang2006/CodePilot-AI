"""任务接口的 HTTP 契约（打桩掉真实任务图，不联网、不克隆）。"""

from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from backend.app.api.routes import task as task_route
from backend.app.main import app

client = TestClient(app, client=("127.0.0.1", 50000))


def test_create_task_returns_result(monkeypatch) -> None:
    async def fake_arun(task, **kwargs):
        return {"status": "passed", "summary": "已修好", "branch": "codepilot/x",
                "pr_url": "https://github.com/o/r/pull/1"}

    monkeypatch.setattr(task_route, "arun_task", fake_arun)
    # 工作区白名单由 test_security_api.py 覆盖，这里只验证路由本身
    monkeypatch.setattr(task_route, "ensure_workspace_allowed", lambda raw: Path(raw) if raw else None)

    response = client.post("/api/task", json={"task": "修好件数", "workspace": "D:/ws"})

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "passed"
    assert body["summary"] == "已修好"
    assert body["branch"] == "codepilot/x"
    assert body["need_approval"] is False
    assert body["thread_id"].startswith("task-")


def test_create_task_maps_interrupt_to_approval(monkeypatch) -> None:
    """暂停时必须把待批内容原样吐给前端，否则界面没法渲染确认框。"""

    async def fake_arun(task, **kwargs):
        return {
            "__interrupt__": [SimpleNamespace(value={"action": "modify_workspace",
                                                     "workspace": "D:/ws"})],
            "status": "pending",
        }

    monkeypatch.setattr(task_route, "arun_task", fake_arun)

    body = client.post("/api/task", json={"task": "修好"}).json()

    assert body["need_approval"] is True
    assert body["approval"]["action"] == "modify_workspace"
    assert body["status"] == "pending"


def test_create_task_uses_issue_entry(monkeypatch) -> None:
    captured: dict[str, str] = {}

    async def fake_issue(url, run_id="issue", thread_id=None):
        captured["url"] = url
        return {"status": "passed", "summary": "ok"}

    monkeypatch.setattr(task_route, "arun_issue", fake_issue)

    response = client.post("/api/task", json={"issue": "https://github.com/o/r/issues/1"})

    assert response.status_code == 200
    assert captured["url"].endswith("/issues/1")


def test_create_task_requires_something_to_do() -> None:
    response = client.post("/api/task", json={})

    assert response.status_code == 422


def test_create_task_maps_github_error_to_400(monkeypatch) -> None:
    async def boom(*args, **kwargs):
        from backend.app.agent import github
        raise github.GitHubError("repository not found")

    monkeypatch.setattr(task_route, "arun_task", boom)

    response = client.post("/api/task", json={"task": "修好"})

    assert response.status_code == 400
    assert "repository not found" in response.json()["detail"]


def test_resume_forwards_decision(monkeypatch) -> None:
    captured: dict[str, object] = {}

    async def fake_resume(decision, thread_id):
        captured["decision"] = decision
        captured["thread_id"] = thread_id
        return {"status": "passed", "summary": "已修好"}

    monkeypatch.setattr(task_route, "aresume_task", fake_resume)

    response = client.post("/api/task/task-abc/resume",
                           json={"approved": False, "reason": "先别动"})

    assert response.status_code == 200
    assert captured["thread_id"] == "task-abc"
    assert captured["decision"] == {"approved": False, "reason": "先别动"}


def test_get_task_reads_state(monkeypatch) -> None:
    class FakeSnapshot:
        values = {"status": "passed", "summary": "查到的状态"}

    class FakeGraph:
        def get_state(self, config):
            return FakeSnapshot()

    monkeypatch.setattr(task_route, "build_task_graph", lambda checkpointer=None: FakeGraph())

    response = client.get("/api/task/task-abc")

    assert response.status_code == 200
    assert response.json()["summary"] == "查到的状态"
