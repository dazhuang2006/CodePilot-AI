"""任务生命周期图：准备分支、收尾文案、工作区切换（不联网）。"""

import asyncio
import subprocess

import pytest

from backend.app.agent.integrations import github as github_mod
from backend.app.agent.graphs import task_graph as task_mod
from backend.app.agent.workspace import current_workspace
from backend.app.agent.graphs.task_graph import build_task_graph, make_fix_node, prepare_node


class _Settings:
    agent_clone_dir = None          # 每个测试用 tmp_path 覆盖
    agent_approval_mode = "auto"    # 图里新增了审批节点，它会读这个字段
    agent_publish_enabled = False   # 发布节点默认关闭
    agent_review_enabled = False   # 这些测试验证路由，不关心规则审
    agent_review_allow_test_edits = False
    agent_review_max_files = 5


@pytest.fixture(autouse=True)
def _stub_settings(monkeypatch, tmp_path):
    settings = _Settings()
    settings.agent_clone_dir = tmp_path / "workspaces"
    monkeypatch.setattr(task_mod, "get_settings", lambda: settings)
    return settings


def _fix_stub(status: str, attempts: int = 1, summary: str = "子图结论"):
    """假修复节点：直接给出结论，不跑子图。"""
    calls: list[dict] = []

    def node(state):
        calls.append(state)
        return {
            "status": status,
            "attempt": attempts,
            "fix_summary": summary,
            "history": [*state.get("history", []), "fix"],
        }

    node.calls = calls          # 方便断言"有没有被调用"
    return node


def _invoke(graph, **overrides):
    state = {
        "task": "修好", "repo": None, "workspace": None, "run_id": "r",
        "attempt": 0, "repeated": 0, "status": "pending", "history": [],
    }
    state.update(overrides)
    return asyncio.run(graph.ainvoke(state))


# ---------- prepare 的四种输入 ----------

def test_prepare_uses_existing_workspace(tmp_path) -> None:
    ws = tmp_path / "repo"
    ws.mkdir()

    result = prepare_node({"workspace": str(ws)})

    assert result["status"] == "pending"
    assert result["workspace"] == str(ws.resolve())
    assert result["history"] == [f"使用已有工作区 {ws.name}"]


def test_prepare_rejects_missing_workspace(tmp_path) -> None:
    result = prepare_node({"workspace": str(tmp_path / "nope")})

    assert result["status"] == "failed"
    assert "工作区不存在" in result["summary"]


def test_prepare_rejects_bad_repo_url() -> None:
    result = prepare_node({"repo": "https://gitlab.com/a/b"})

    assert result["status"] == "failed"
    assert "不合法" in result["summary"]


def test_prepare_requires_repo_or_workspace() -> None:
    result = prepare_node({})

    assert result["status"] == "failed"
    assert "repo" in result["summary"]


def test_prepare_clones_repo(monkeypatch, _stub_settings) -> None:
    dest = _stub_settings.agent_clone_dir / "demo"

    def fake_clone(repo, target):
        target.mkdir(parents=True, exist_ok=True)
        return target

    monkeypatch.setattr(github_mod, "clone", fake_clone)

    result = prepare_node({"repo": "https://github.com/owner/demo"})

    assert result["status"] == "pending"
    assert result["workspace"] == str(dest)


def test_prepare_cleans_existing_clone(monkeypatch, _stub_settings) -> None:
    """复用旧克隆时必须先清理，否则上次的分支和改动会带进这次任务。"""
    dest = _stub_settings.agent_clone_dir / "demo"
    dest.mkdir(parents=True)

    calls: list[object] = []
    monkeypatch.setattr(task_mod, "_clean_clone", lambda path: calls.append(path) or "已重置克隆到 origin/master")
    monkeypatch.setattr(github_mod, "clone", lambda repo, target: (_ for _ in ()).throw(AssertionError("不该重新克隆")))

    result = prepare_node({"repo": "https://github.com/owner/demo"})

    assert result["status"] == "pending"
    assert calls == [dest]
    assert any("复用克隆" in line for line in result["history"])


def test_clean_clone_reports_failure_on_non_git_dir(tmp_path) -> None:
    result = task_mod._clean_clone(tmp_path)

    assert "清理失败" in result


def test_default_branch_falls_back_to_master(tmp_path) -> None:
    assert task_mod._default_branch(tmp_path) == "master"


def test_prepare_reports_clone_failure(monkeypatch) -> None:
    def boom(repo, target):
        raise github_mod.GitHubError("repository not found")

    monkeypatch.setattr(github_mod, "clone", boom)

    result = prepare_node({"repo": "https://github.com/owner/demo"})

    assert result["status"] == "failed"
    assert "克隆失败" in result["summary"]


# ---------- 两条收尾路径 ----------

def test_failed_prepare_skips_fix(tmp_path) -> None:
    fix = _fix_stub("passed")
    graph = build_task_graph(fix_node=fix)

    result = _invoke(graph, workspace=str(tmp_path / "nope"))

    assert fix.calls == []                      # 修复节点根本没跑
    assert result["status"] == "failed"
    assert "任务未完成" in result["summary"]


def test_passed_path_reports_success(tmp_path) -> None:
    ws = tmp_path / "repo"
    ws.mkdir()
    graph = build_task_graph(fix_node=_fix_stub("passed", attempts=2))

    result = _invoke(graph, workspace=str(ws))

    assert result["status"] == "passed"
    assert "已在 repo 修复（尝试 2 次）" in result["summary"]
    assert "子图结论" in result["summary"]


def test_failed_fix_reports_attempts(tmp_path) -> None:
    ws = tmp_path / "repo"
    ws.mkdir()
    graph = build_task_graph(fix_node=_fix_stub("failed", attempts=3, summary="尝试上限到了"))

    result = _invoke(graph, workspace=str(ws))

    assert result["status"] == "failed"
    assert "未能修复 repo（尝试 3 次）" in result["summary"]
    assert "尝试上限到了" in result["summary"]


# ---------- 规则审接入 ----------

def _git_repo(tmp_path):
    """建一个真 git 仓库，规则审要靠 git 判断改动。"""
    root = tmp_path / "repo"
    root.mkdir()
    (root / "app.py").write_text("X = 1\n", encoding="utf-8")
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    subprocess.run(["git", "add", "-A"], cwd=root, check=True)
    subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@e", "commit", "-qm", "init"],
        cwd=root, check=True,
    )
    return root


def test_review_rejects_when_nothing_changed(tmp_path, _stub_settings) -> None:
    """测试绿但一行没改——必须判失败，不能报"已修复"。"""
    _stub_settings.agent_review_enabled = True
    ws = _git_repo(tmp_path)
    graph = build_task_graph(fix_node=_fix_stub("passed"))

    result = _invoke(graph, workspace=str(ws))

    assert result["status"] == "failed"
    assert result["review_verdict"] == "reject"
    assert "规则审" in result["summary"]


def test_review_passes_when_source_changed(tmp_path, _stub_settings) -> None:
    _stub_settings.agent_review_enabled = True
    ws = _git_repo(tmp_path)

    def fix_node(state):
        (ws / "app.py").write_text("X = 2\n", encoding="utf-8")
        return {"status": "passed", "attempt": 1, "fix_summary": "改好了"}

    graph = build_task_graph(fix_node=fix_node)
    result = _invoke(graph, workspace=str(ws))

    assert result["status"] == "passed"
    assert result["review_verdict"] == "pass"
    assert result["review_files"] == ["app.py"]


# ---------- 工作区切换 ----------

def test_fix_node_runs_inside_target_workspace(monkeypatch, tmp_path) -> None:
    """少了 use_workspace，修复子图会在默认工作区（本项目）里跑测试。"""
    seen: dict[str, object] = {}

    class FakeFixGraph:
        async def ainvoke(self, state):
            seen["workspace"] = current_workspace()
            return {"status": "passed", "attempt": 1, "fix_summary": "ok"}

    monkeypatch.setattr(task_mod, "build_fix_graph", lambda: FakeFixGraph())

    node = make_fix_node()
    asyncio.run(node({"workspace": str(tmp_path)}))

    assert seen["workspace"] == tmp_path.resolve()


def test_fix_node_without_workspace_fails() -> None:
    node = make_fix_node()

    result = asyncio.run(node({}))

    assert result["status"] == "failed"
    assert "没有工作区" in result["fix_summary"]


def test_build_task_graph_wires_fix_through_workspace_switch(monkeypatch, tmp_path) -> None:
    """装配层面的回归：build_task_graph() 必须用 make_fix_node()，不是裸子图。

    这条测试存在的理由：make_fix_node 单测通过、但装配时被绕过，
    结果修复子图在默认工作区（本项目）里跑，实测踩过一次。
    """
    seen: dict[str, object] = {}

    class FakeFixGraph:
        async def ainvoke(self, state):
            seen["workspace"] = current_workspace()
            return {"status": "passed", "attempt": 1, "fix_summary": "ok"}

    monkeypatch.setattr(task_mod, "build_fix_graph", lambda: FakeFixGraph())

    graph = build_task_graph()            # 不传 fix_node，走真实装配路径
    _invoke(graph, workspace=str(tmp_path))

    assert seen["workspace"] == tmp_path.resolve()
