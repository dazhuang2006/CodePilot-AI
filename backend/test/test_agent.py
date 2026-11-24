"""Agent 的结构测试与统计测试,不调用真实模型。"""

import pytest
from langchain_core.messages import AIMessage

from backend.app.agent.runner import summarize_usage
from backend.app.core.settings import get_settings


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