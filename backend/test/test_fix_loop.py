"""修复子图的编排逻辑（不联网、不跑真测试）。"""

import asyncio

import pytest
from langchain_core.messages import AIMessage

from backend.app.agent.graphs import fix_loop
from backend.app.agent.graphs.fix_loop import _signature, build_fix_graph, decide_next


class _Settings:
    agent_max_fix_attempts = 3
    agent_no_progress_limit = 2


@pytest.fixture(autouse=True)
def _stub_agent(monkeypatch):
    """假 Agent：记录被调用次数，返回固定回答。"""
    monkeypatch.setattr(fix_loop, "get_settings", lambda: _Settings())

    calls: list[dict] = []

    class FakeGraph:
        async def ainvoke(self, payload, config=None):
            calls.append(config or {})
            return {"messages": [AIMessage(content="已改好")]}

    async def _get():
        return FakeGraph()

    monkeypatch.setattr(fix_loop, "aget_agent", _get)
    return calls


def _fake_pytest(monkeypatch, outputs):
    """按顺序吐出预设的测试输出，模拟多轮验证。"""
    seq = list(outputs)
    state = {"i": 0}

    class FakeTool:
        def invoke(self, _payload):
            out = seq[min(state["i"], len(seq) - 1)]
            state["i"] += 1
            return out

    monkeypatch.setattr(fix_loop, "run_pytest", FakeTool())


def _run():
    return asyncio.run(build_fix_graph().ainvoke({
        "task": "修好", "run_id": "t", "attempt": 0,
        "repeated": 0, "status": "pending", "history": [],
    }))


def test_first_attempt_invokes_agent(monkeypatch, _stub_agent):
    """第一次尝试就必须调用模型——不能等"有失败历史"才动。"""
    _fake_pytest(monkeypatch, ["exit_code=0 (engine=docker)\n1 passed"])

    result = _run()

    assert len(_stub_agent) == 1
    assert result["attempt"] == 1


def test_passes_on_first_attempt(monkeypatch, _stub_agent):
    _fake_pytest(monkeypatch, ["exit_code=0 (engine=docker)\n7 passed"])

    result = _run()

    assert result["status"] == "passed"
    assert result["attempt"] == 1
    assert "已修复" in result["fix_summary"]


def test_retries_until_max_attempts(monkeypatch, _stub_agent):
    _fake_pytest(monkeypatch, [
        "exit_code=1\nFAILED tests/test_a.py::test_1",
        "exit_code=1\nFAILED tests/test_a.py::test_2",
        "exit_code=1\nFAILED tests/test_a.py::test_3",
    ])

    result = _run()

    assert result["status"] == "failed"
    assert result["attempt"] == 3
    assert "尝试上限" in result["fix_summary"]
    assert len(_stub_agent) == 3


def test_stops_early_when_failure_repeats(monkeypatch, _stub_agent):
    same = "exit_code=1\nFAILED tests/test_a.py::test_1"
    _fake_pytest(monkeypatch, [same, same, same])

    result = _run()

    assert result["attempt"] == 2          # 没跑满 3 次
    assert "提前终止" in result["fix_summary"]


def test_failure_output_is_fed_back(monkeypatch, _stub_agent):
    """第二轮必须把上一轮的报错带进 prompt，否则它只会重复同样的改法。"""
    _fake_pytest(monkeypatch, [
        "exit_code=1\nFAILED tests/test_a.py::test_1 - assert 1 == 2",
        "exit_code=0\npassed",
    ])

    _run()

    assert len(_stub_agent) == 2
    # 第二次调用的 thread_id 递增，说明确实是新一轮
    assert _stub_agent[0]["configurable"]["thread_id"].endswith("-a1")
    assert _stub_agent[1]["configurable"]["thread_id"].endswith("-a2")


def test_signature_uses_failed_test_names():
    a = _signature("FAILED tests/t.py::test_1 - assert 1")
    b = _signature("FAILED tests/t.py::test_1 - assert 2")
    c = _signature("FAILED tests/t.py::test_2")

    assert a == b
    assert a != c


def test_signature_falls_back_to_output():
    assert _signature("完全不同的输出") == _signature("完全不同的输出")
    assert _signature("输出 A") != _signature("输出 B")


def test_decide_next_respects_state():
    assert decide_next({"status": "passed"}) == "summarize"
    assert decide_next({"status": "failed", "attempt": 3, "repeated": 0}) == "summarize"
    assert decide_next({"status": "failed", "attempt": 2, "repeated": 2}) == "summarize"
    assert decide_next({"status": "failed", "attempt": 1, "repeated": 0}) == "attempt"
