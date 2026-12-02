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
    from backend.app.agent.build import get_agent

    nodes = set(get_agent().nodes)

    assert "model" in nodes
    assert "tools" in nodes


@pytest.mark.skipif(
    not get_settings().llm_configured,
    reason="未配置 CODEPILOT_LLM_API_KEY，跳过需要构造模型的测试",
)
def test_agent_graph_has_checkpointer() -> None:
    """没有 checkpointer，thread_id 就是摆设，多轮对话根本不会生效。"""
    from backend.app.agent.build import get_agent

    get_agent.cache_clear()          # 避免拿到别的测试缓存的旧图
    graph = get_agent()

    assert graph.checkpointer is not None


@pytest.mark.skipif(
    not get_settings().llm_configured,
    reason="未配置 CODEPILOT_LLM_API_KEY，跳过需要构造模型的测试",
)
def test_agent_graph_can_read_state_for_a_thread() -> None:
    """挂着 checkpointer 时，对任意 thread_id 调 get_state 不应抛错。"""
    from backend.app.agent.build import get_agent

    get_agent.cache_clear()
    graph = get_agent()

    snapshot = graph.get_state({"configurable": {"thread_id": "test-thread-empty"}})

    assert snapshot.values == {} or "messages" in snapshot.values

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


def _empty_state():
    """假图用的空快照：没有历史，等同于新会话。"""
    import types
    return types.SimpleNamespace(values={"messages": []})


def _fake_aget(graph):
    """异步 runner 现在走 aget_agent()，桩要包成协程函数。"""
    async def _get():
        return graph
    return _get


def test_async_run_agent_uses_ainvoke(monkeypatch) -> None:

    class FakeGraph:
        def get_state(self, config):
            return _empty_state()

        async def ainvoke(self, payload, config=None):
            return {"messages": [HumanMessage(content="hi"), AIMessage(content="ok")]}

    monkeypatch.setattr(runner_mod, "aget_agent", _fake_aget(FakeGraph()))

    result = asyncio.run(runner_mod.async_run_agent("hi"))

    assert result.answer == "ok"


def test_run_agent_switches_workspace_for_one_call_only(monkeypatch, tmp_path) -> None:
    """传入 workspace 时，执行期间工具看到的根目录必须是它；执行完要恢复。"""

    seen: dict[str, object] = {}

    class FakeGraph:
        def get_state(self, config):
            return _empty_state()

        def invoke(self, payload, config=None):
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
        def get_state(self, config):
            return _empty_state()

        async def ainvoke(self, payload, config=None):
            seen["workspace"] = current_workspace()
            return {"messages": [HumanMessage(content="hi"), AIMessage(content="ok")]}

    monkeypatch.setattr(runner_mod, "aget_agent", _fake_aget(FakeGraph()))

    asyncio.run(runner_mod.async_run_agent("hi", tmp_path))

    assert seen["workspace"] == tmp_path.resolve()


def test_run_agent_passes_thread_id(monkeypatch) -> None:
    """thread_id 必须进到 config 里，否则每轮都是新会话。"""
    captured: dict[str, dict] = {}

    class Snapshot:
        values: dict = {"messages": []}

    class FakeGraph:
        def get_state(self, config):
            return Snapshot()

        def invoke(self, payload, config=None):
            captured["config"] = config
            return {"messages": [HumanMessage(content="q"), AIMessage(content="a")]}

    monkeypatch.setattr(runner_mod, "get_agent", lambda: FakeGraph())

    result = runner_mod.run_agent("hi", thread_id="abc123")

    assert captured["config"]["configurable"]["thread_id"] == "abc123"
    assert result.thread_id == "abc123"


def test_run_agent_generates_thread_id_when_absent(monkeypatch) -> None:
    class FakeGraph:
        def get_state(self, config):
            return _empty_state()

        def invoke(self, payload, config=None):
            return {"messages": [HumanMessage(content="q"), AIMessage(content="a")]}

    monkeypatch.setattr(runner_mod, "get_agent", lambda: FakeGraph())

    result = runner_mod.run_agent("hi")

    assert len(result.thread_id) == 32          # uuid4().hex


def test_resumed_thread_counts_only_new_messages(monkeypatch) -> None:
    """续跑时，历史消息不该被算进本次的 token 与调用统计。"""
    history = [HumanMessage(content="旧问题"), AIMessage(content="旧回答")]

    class Snapshot:
        values: dict = {"messages": history}

    class FakeGraph:
        def get_state(self, config):
            return Snapshot()

        def invoke(self, payload, config=None):
            new = [HumanMessage(content="新问题"), AIMessage(content="新回答")]
            return {"messages": history + new}

    monkeypatch.setattr(runner_mod, "get_agent", lambda: FakeGraph())

    result = runner_mod.run_agent("新问题", thread_id="same")

    assert len(result.messages) == 2
    assert result.model_calls == 1
    assert result.answer == "新回答"