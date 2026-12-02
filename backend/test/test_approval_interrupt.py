"""审批闸门：auto 直接过、interrupt 暂停与恢复（不联网、不克隆）。"""

import asyncio

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from backend.app.agent.graphs import task_graph as task_mod


class _Settings:
    agent_clone_dir = None
    agent_approval_mode = "auto"
    agent_publish_enabled = False
    agent_review_enabled = False        # 审批测试不关心规则审
    agent_review_allow_test_edits = False
    agent_review_max_files = 5


@pytest.fixture
def settings(monkeypatch, tmp_path):
    stub = _Settings()
    stub.agent_clone_dir = tmp_path / "workspaces"
    monkeypatch.setattr(task_mod, "get_settings", lambda: stub)
    return stub


def _fix_stub(status="passed", attempts=1):
    calls: list[dict] = []

    def node(state):
        calls.append(state)
        return {"status": status, "attempt": attempts, "fix_summary": "子图结论"}

    node.calls = calls
    return node


def _state(ws):
    return {
        "task": "修好", "repo": None, "workspace": str(ws), "run_id": "r",
        "attempt": 0, "repeated": 0, "status": "pending",
        "history": [], "approved": None,
    }


def _graph(fix_node, saver):
    return task_mod.build_task_graph(fix_node=fix_node, checkpointer=saver)


def _run(graph, payload, config):
    """图是异步的，测试里同步跑一轮。"""
    return asyncio.run(graph.ainvoke(payload, config=config))


def test_auto_mode_never_interrupts(settings, tmp_path) -> None:
    ws = tmp_path / "repo"
    ws.mkdir()
    fix = _fix_stub()
    graph = _graph(fix, InMemorySaver())

    result = asyncio.run(graph.ainvoke(_state(ws), config={"configurable": {"thread_id": "auto-1"}}))

    assert "__interrupt__" not in result
    assert result["status"] == "passed"
    assert len(fix.calls) == 1


def test_interrupt_mode_pauses_before_fix(settings, tmp_path) -> None:
    settings.agent_approval_mode = "interrupt"
    ws = tmp_path / "repo"
    ws.mkdir()
    fix = _fix_stub()
    graph = _graph(fix, InMemorySaver())

    paused = _run(graph, _state(ws), {"configurable": {"thread_id": "pause-1"}})

    assert "__interrupt__" in paused
    assert fix.calls == []                     # 暂停时还没动代码
    payload = paused["__interrupt__"][0].value
    assert payload["action"] == "modify_workspace"
    assert payload["workspace"] == str(ws.resolve())
    assert payload["task"] == "修好"


def test_interrupt_mode_resumes_approved(settings, tmp_path) -> None:
    settings.agent_approval_mode = "interrupt"
    ws = tmp_path / "repo"
    ws.mkdir()
    fix = _fix_stub()
    graph = _graph(fix, InMemorySaver())
    config = {"configurable": {"thread_id": "pause-2"}}

    _run(graph, _state(ws), config)
    resumed = _run(graph, Command(resume={"approved": True}), config)

    assert resumed["status"] == "passed"
    assert len(fix.calls) == 1
    assert "审核通过" in resumed["history"]


def test_interrupt_mode_resumes_rejected(settings, tmp_path) -> None:
    settings.agent_approval_mode = "interrupt"
    ws = tmp_path / "repo"
    ws.mkdir()
    fix = _fix_stub()
    graph = _graph(fix, InMemorySaver())
    config = {"configurable": {"thread_id": "pause-3"}}

    _run(graph, _state(ws), config)
    result = _run(graph, Command(resume={"approved": False, "reason": "先别动"}), config)

    assert fix.calls == []
    assert "已拒绝" in result["summary"]
    assert "未做任何修改" in result["summary"]


def test_rejected_does_not_call_fix_even_if_status_pending(settings, tmp_path) -> None:
    """拒绝后状态仍是 pending，但摘要不能报"任务未完成"误导人。"""
    settings.agent_approval_mode = "interrupt"
    ws = tmp_path / "repo"
    ws.mkdir()
    graph = _graph(_fix_stub(), InMemorySaver())
    config = {"configurable": {"thread_id": "pause-4"}}

    _run(graph, _state(ws), config)
    result = _run(graph, Command(resume={"approved": False}), config)

    assert "任务未完成" not in result["summary"]
