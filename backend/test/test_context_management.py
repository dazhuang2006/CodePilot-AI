"""上下文管理：旧工具结果被清理、最近结果被保留（不联网、不花 token）。"""

from langchain.agents.middleware import ModelRequest, ModelResponse
from langchain_core.language_models.fake_chat_models import FakeListChatModel
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage

from backend.app.agent.build import build_context_middleware


class _Settings:
    agent_context_trigger_tokens = 1        # 永远触发
    agent_context_keep_tool_results = 1     # 只保留最近 1 条
    agent_context_placeholder = "[已清理]"


def _request(messages) -> ModelRequest:
    return ModelRequest(
        model=FakeListChatModel(responses=["ok"]),
        messages=messages,
        system_message=SystemMessage(content="sys"),
    )


def _run(middleware, messages) -> list:
    captured: dict[str, list] = {}

    def handler(request: ModelRequest) -> ModelResponse:
        captured["messages"] = request.messages
        return ModelResponse(result=[AIMessage(content="done")])

    middleware.wrap_model_call(_request(messages), handler)
    return captured["messages"]


def _tool_call(call_id: str, path: str) -> AIMessage:
    return AIMessage(
        content="",
        tool_calls=[{"name": "read_file", "args": {"path": path}, "id": call_id}],
    )


def _conversation() -> list:
    return [
        HumanMessage(content="修一下这个 bug"),
        _tool_call("1", "a.py"),
        ToolMessage(content="A" * 400, tool_call_id="1", name="read_file"),
        _tool_call("2", "b.py"),
        ToolMessage(content="B" * 400, tool_call_id="2", name="read_file"),
        _tool_call("3", "c.py"),
        ToolMessage(content="C" * 400, tool_call_id="3", name="read_file"),
    ]


def test_old_tool_results_are_cleared() -> None:
    messages = _run(build_context_middleware(_Settings()), _conversation())

    tool_contents = [m.content for m in messages if isinstance(m, ToolMessage)]

    assert tool_contents[0] == "[已清理]"
    assert tool_contents[1] == "[已清理]"
    assert tool_contents[2].startswith("C")       # 最近一条保留


def test_conversation_messages_are_untouched() -> None:
    """清理只针对工具结果：人的要求和模型的判断必须保留。"""
    messages = _run(build_context_middleware(_Settings()), _conversation())

    kinds = [type(m).__name__ for m in messages]

    assert kinds.count("HumanMessage") == 1
    assert kinds.count("AIMessage") == 3          # 三次工具调用的意图都还在
    assert messages[0].content == "修一下这个 bug"


def test_no_prune_below_threshold() -> None:
    class High(_Settings):
        agent_context_trigger_tokens = 10_000_000

    messages = _run(build_context_middleware(High()), _conversation())

    tool_contents = [m.content for m in messages if isinstance(m, ToolMessage)]

    assert all(len(c) == 400 for c in tool_contents)
