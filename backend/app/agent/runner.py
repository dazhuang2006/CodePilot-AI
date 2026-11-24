import time
from dataclasses import dataclass

from langchain_core.messages import AIMessage, BaseMessage

from backend.app.agent.agent import get_agent

@dataclass(frozen=True)
#初始化后不允许更改，防止运行中有人修改
class AgentRunResult:
    question: str #用户原始提问
    answer: str #最终回答
    messages: list[BaseMessage] #完整消息轨道
    input_tokens: int
    output_tokens: int
    total_tokens: int #总消费
    model_calls: int
    tool_calls: int
    duration_ms: int #总耗时

def summarize_usage(messages:list[BaseMessage])->tuple[int,int,int,int,int]:
    """
    统计一次运行里的 token 与调用次数。
    返回 (input_tokens, output_tokens, total_tokens, model_calls, tool_calls)。
    """
    input_tokens = output_tokens = total_tokens = 0
    model_calls = tool_calls = 0


    for message in messages:
        if not isinstance(message, AIMessage):
            continue
        model_calls +=1
        tool_calls +=len(message.tool_calls)
        usage=message.usage_metadata
        if usage is not None:
            input_tokens += usage.get("input_tokens", 0)
            output_tokens += usage.get("output_tokens", 0)
            total_tokens += usage.get("total_tokens", 0)
            continue

        #部分供应商只把用量放在 response_metadata 里
        legacy = (message.response_metadata or {}).get("token_usage") or {}
        input_tokens += int(legacy.get("prompt_tokens", 0) or 0)
        output_tokens += int(legacy.get("completion_tokens", 0) or 0)
        total_tokens += int(legacy.get("total_tokens", 0) or 0)

    return input_tokens, output_tokens, total_tokens, model_calls, tool_calls

def run_agent(question: str) -> AgentRunResult:
    """同步跑一轮 Agent 任务，返回结构化结果。"""
    started = time.perf_counter()
    state = get_agent().invoke({"messages": [{"role": "user", "content": question}]})
    duration_ms = int((time.perf_counter() - started) * 1000)

    messages = list(state["messages"])
    input_tokens, output_tokens, total_tokens, model_calls, tool_calls = summarize_usage(messages)

    final = messages[-1]
    answer = final.content if isinstance(final.content, str) else str(final.content)

    return AgentRunResult(
        question=question,
        answer=answer,
        messages=messages,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        total_tokens=total_tokens,
        model_calls=model_calls,
        tool_calls=tool_calls,
        duration_ms=duration_ms,
    )


