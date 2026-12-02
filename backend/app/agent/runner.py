import time
import uuid
from dataclasses import dataclass
from pathlib import Path

import uuid as _uuid
from langchain_core.messages import AIMessage, BaseMessage

from backend.app.agent.build import aget_agent, get_agent
from backend.app.agent.middleware.trace import maybe_trace
from backend.app.agent.workspace import use_workspace, current_workspace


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
    thread_id: str = ""  # 会话标识；同一 id 的多次调用是同一段对话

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
def build_result(question:str,messages:list[BaseMessage],duration_ms:int,thread_id: str = "") -> AgentRunResult:
    """结构化返回"""
    input_tokens, output_tokens, total_tokens, model_calls, tool_calls=summarize_usage(messages)
    final=messages[-1]
    #确保回答是str
    answer=final.content if isinstance(final.content,str) else str(final.content)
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
        thread_id=thread_id,
    )
    #转化会话id
def _config(thread_id: str) -> dict:
    return {"configurable": {"thread_id": thread_id}}


def _history_len(graph, thread_id: str) -> int:
    """上一次运行时已有的消息条数；新会话返回 0。


    """
    try:
        snapshot = graph.get_state(_config(thread_id))
    except ValueError as exc:
        if "checkpointer" not in str(exc).lower():
            raise
        logger.warning("图没有 checkpointer，按新会话处理：%s", exc)
        return 0

    return len((snapshot.values or {}).get("messages", []))


def _run_sync(question: str, thread_id: str) -> AgentRunResult:
    """真正执行一轮任务，不含工作区切换。"""
    graph = get_agent()
    start = _history_len(graph, thread_id)

    with maybe_trace(run_id=_uuid.uuid4().hex[:12], thread_id=thread_id,
                     task=question, workspace=str(current_workspace())):

        started = time.perf_counter()
        state = graph.invoke(
            {"messages": [{"role": "user", "content": question}]},
            config=_config(thread_id),
        )
        duration_ms = int((time.perf_counter() - started) * 1000)

        new_messages = list(state["messages"])[start:]
        return build_result(question, new_messages, duration_ms, thread_id)


def run_agent(
    question: str,
    workspace: str | Path | None = None,
    thread_id: str | None = None,
) -> AgentRunResult:
    """同步跑一轮。thread_id 为空则开一个新会话。"""
    tid = thread_id or uuid.uuid4().hex
    if workspace is None:
        return _run_sync(question, tid)
    with use_workspace(workspace):
        return _run_sync(question, tid)

async def _run_async(question: str, thread_id: str) -> AgentRunResult:
    """真正执行一轮任务（异步），不含工作区切换。

    异步路径用 aget_agent：它带 MCP 工具、配 AsyncSqliteSaver。
    """
    graph = await aget_agent()
    start = _history_len(graph, thread_id)

    with maybe_trace(run_id=_uuid.uuid4().hex[:12], thread_id=thread_id,
                     task=question, workspace=str(current_workspace())):

        started = time.perf_counter()
        state = await graph.ainvoke(
            {"messages": [{"role": "user", "content": question}]},
            config=_config(thread_id),
        )
        duration_ms = int((time.perf_counter() - started) * 1000)

        new_messages = list(state["messages"])[start:]
        return build_result(question, new_messages, duration_ms, thread_id)


async def async_run_agent(
    question: str,
    workspace: str | Path | None = None,
    thread_id: str | None = None,
) -> AgentRunResult:
    """异步跑一轮。"""
    tid = thread_id or uuid.uuid4().hex
    if workspace is None:
        return await _run_async(question, tid)
    with use_workspace(workspace):
        return await _run_async(question, tid)




