from functools import lru_cache

from langchain.agents import create_agent
from langchain.agents.middleware import ModelCallLimitMiddleware, ToolCallLimitMiddleware
from langgraph.graph.state import CompiledStateGraph

from backend.app.core.llm import get_chat_model
from backend.app.core.settings import get_settings
from backend.tools import TOOLS_AGENT

SYSTEM_PROMPT = """你是 CodePilot AI，一个软件工程智能体。

工作原则：
1. 需要事实时先调用工具，不要凭记忆猜。
2. 调用工具前，先用一句话说明你要做什么。
3. 回答简洁，直接给结论，不重复用户的问题。
"""
@lru_cache
def get_agent()->CompiledStateGraph:
    settings=get_settings()
    return create_agent(
        model=get_chat_model(),
        tools=TOOLS_AGENT,
        system_prompt=SYSTEM_PROMPT,
        middleware=[
            # 熔断：单轮任务内模型/工具调用次数上限，防止死循环烧钱,配置信息在settings
            ModelCallLimitMiddleware(run_limit=settings.agent_max_model_calls),
            ToolCallLimitMiddleware(run_limit=settings.agent_max_tool_calls),
        ],
    )
