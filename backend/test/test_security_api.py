"""HTTP 安全：token 校验与工作区白名单（不联网、不执行真实任务）。"""

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from backend.app.api import security
from backend.app.api.routes import task as task_route
from backend.app.main import app

LOCAL = ("127.0.0.1", 50000)
REMOTE = ("10.0.0.1", 50000)


class _Settings:
    api_token = None
    agent_clone_dir = None
    agent_workspace_roots = ""
    allowed_workspace_roots: list = []          # 由夹具按需替换


@pytest.fixture
def settings(monkeypatch, tmp_path):
    stub = _Settings()
    stub.agent_clone_dir = tmp_path / "workspaces"
    stub.agent_clone_dir.mkdir()
    stub.allowed_workspace_roots = []
    monkeypatch.setattr(security, "get_settings", lambda: stub)
    return stub


@pytest.fixture
def fake_task(monkeypatch):
    """把真实任务图替换掉，只验证安全层。"""
    captured: dict[str, object] = {}

    async def fake_arun(task, **kwargs):
        captured["task"] = task
        captured["workspace"] = kwargs.get("workspace")
        return {"status": "passed", "summary": "ok"}

    monkeypatch.setattr(task_route, "arun_task", fake_arun)
    return captured


def _client(host=LOCAL, headers=None):
    return TestClient(app, client=host, headers=headers or {})


# ---------- token ----------

def test_remote_request_without_token_is_rejected(settings) -> None:
    response = _client(REMOTE).post("/api/task", json={"task": "修好"})

    assert response.status_code == 401
    assert "CODEPILOT_API_TOKEN" in response.json()["detail"]


def test_local_request_without_token_is_allowed(settings, fake_task) -> None:
    response = _client(LOCAL).post("/api/task", json={"task": "修好"})

    assert response.status_code == 200


def test_configured_token_requires_matching_header(settings, fake_task) -> None:
    settings.api_token = SecretStr("s3cret")

    wrong = _client(LOCAL, headers={security.TOKEN_HEADER: "nope"}).post(
        "/api/task", json={"task": "修好"})
    assert wrong.status_code == 401

    right = _client(LOCAL, headers={security.TOKEN_HEADER: "s3cret"}).post(
        "/api/task", json={"task": "修好"})
    assert right.status_code == 200


def test_token_allows_remote_requests(settings, fake_task) -> None:
    settings.api_token = SecretStr("s3cret")

    response = _client(REMOTE, headers={security.TOKEN_HEADER: "s3cret"}).post(
        "/api/task", json={"task": "修好"})

    assert response.status_code == 200


def test_health_needs_no_token(settings) -> None:
    response = _client(REMOTE).get("/api/health")

    assert response.status_code == 200


# ---------- 工作区白名单 ----------

def test_workspace_inside_clone_dir_is_allowed(settings, fake_task, tmp_path) -> None:
    inside = settings.agent_clone_dir / "demo"
    inside.mkdir()

    response = _client(LOCAL).post("/api/task", json={"task": "修好", "workspace": str(inside)})

    assert response.status_code == 200
    assert fake_task["workspace"] == str(inside.resolve())


def test_workspace_outside_all_roots_is_rejected(settings, fake_task, tmp_path) -> None:
    outside = tmp_path / "elsewhere"
    outside.mkdir()

    response = _client(LOCAL).post("/api/task", json={"task": "修好", "workspace": str(outside)})

    assert response.status_code == 403
    assert "不在允许范围内" in response.json()["detail"]


def test_configured_root_allows_that_directory(settings, fake_task, tmp_path) -> None:
    outside = tmp_path / "demo-shop"
    outside.mkdir()
    settings.allowed_workspace_roots = [outside.resolve()]

    response = _client(LOCAL).post("/api/task", json={"task": "修好", "workspace": str(outside)})

    assert response.status_code == 200


def test_parent_traversal_is_rejected(settings, fake_task, tmp_path) -> None:
    """子目录里写 ../.. 不能绕过白名单。"""
    inside = settings.agent_clone_dir / "demo"
    inside.mkdir()
    sneaky = str(inside / ".." / ".." / "outside")

    response = _client(LOCAL).post("/api/task", json={"task": "修好", "workspace": sneaky})

    assert response.status_code == 403
