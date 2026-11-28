"""Agent 的结构测试与统计测试,不调用真实模型。"""

import pytest

from backend.app.core.settings import get_settings
import asyncio

from langchain_core.messages import AIMessage, HumanMessage

from backend.app.agent import runner as runner_mod
from backend.app.agent.runner import AgentRunResult, build_result, summarize_usage
from backend.app.agent.workspace import current_workspace



def test_summarize_usage_sums_multiple_model_calls() -> None:
    """一次任务里模型被调用两次，token 必须累加而不是取最后一次。"""
    messages = [
        AIMessage(
            content="",
            tool_calls=[{"name": "echo", "args": {"text": "hi"}, "id": "call_1"}],
            usage_metadata={"input_tokens": 10, "output_tokens": 5, "total_tokens": 15},
        ),
        AIMessage(
            content="好了",
            usage_metadata={"input_tokens": 20, "output_tokens": 8, "total_tokens": 28},
        ),
    ]

    input_tokens, output_tokens, total_tokens, model_calls, tool_calls = summarize_usage(messages)

    assert (input_tokens, output_tokens, total_tokens) == (30, 13, 43)
    assert model_calls == 2
    assert tool_calls == 1


@pytest.mark.skipif(
    not get_settings().llm_configured,
    reason="未配置 CODEPILOT_LLM_API_KEY，跳过需要真实模型的测试",
)
def test_agent_graph_has_model_and_tools_nodes() -> None:
    """Agent 装配完成后应是一张含 model / tools 节点的图。"""
    from backend.app.agent.agent import get_agent

    nodes = set(get_agent().nodes)

    assert "model" in nodes
    assert "tools" in nodes

def test_build_result_returns_dataclass() -> None:

    messages = [
        HumanMessage(content="现在几点？"),
        AIMessage(
            content="现在 10 点。",
            usage_metadata={"input_tokens": 7, "output_tokens": 5, "total_tokens": 12},
        ),
    ]

    result = build_result("现在几点？", messages, 42)

    assert isinstance(result, AgentRunResult)
    assert result.answer == "现在 10 点。"
    assert result.total_tokens == 12
    assert result.duration_ms == 42


def test_async_run_agent_uses_ainvoke(monkeypatch) -> None:

    class FakeGraph:
        async def ainvoke(self, payload):
            return {"messages": [HumanMessage(content="hi"), AIMessage(content="ok")]}

    monkeypatch.setattr(runner_mod, "get_agent", lambda: FakeGraph())

    result = asyncio.run(runner_mod.async_run_agent("hi"))

    assert result.answer == "ok"


def test_run_agent_switches_workspace_for_one_call_only(monkeypatch, tmp_path) -> None:
    """传入 workspace 时，执行期间工具看到的根目录必须是它；执行完要恢复。"""

    seen: dict[str, object] = {}

    class FakeGraph:
        def invoke(self, payload):
            seen["workspace"] = current_workspace()
            return {"messages": [HumanMessage(content="hi"), AIMessage(content="ok")]}

    monkeypatch.setattr(runner_mod, "get_agent", lambda: FakeGraph())
    before = current_workspace()

    result = runner_mod.run_agent("hi", tmp_path)

    assert result.answer == "ok"
    assert seen["workspace"] == tmp_path.resolve()
    assert current_workspace() == before          # 出了 with 必须恢复


def test_async_run_agent_switches_workspace(monkeypatch, tmp_path) -> None:
    seen: dict[str, object] = {}

    class FakeGraph:
        async def ainvoke(self, payload):
            seen["workspace"] = current_workspace()
            return {"messages": [HumanMessage(content="hi"), AIMessage(content="ok")]}

    monkeypatch.setattr(runner_mod, "get_agent", lambda: FakeGraph())

    asyncio.run(runner_mod.async_run_agent("hi", tmp_path))

    assert seen["workspace"] == tmp_path.resolve()