import asyncio
import hashlib
import re
from typing import TypedDict

from langchain_core.messages import HumanMessage
from langgraph.graph import END, START, StateGraph

from backend.app.agent.build import aget_agent
from backend.app.core.settings import get_settings
from backend.tools.exec import run_pytest
#这个正则扫出所有 `FAILED` 测试名
_FAILED_RE = re.compile(r"^FAILED\s+(\S+)", re.MULTILINE)
_MAX_FAILURE_CHARS = 2000

class FixState(TypedDict, total=False):
    task: str  #任务描述
    workspace: str
    run_id: str
    attempt: int    #第几轮尝试修复
    repeated: int   #重复次数
    signature: str  #失败特征签名
    failure_output: str #上次失败的原始输出
    status: str  # pending | passed | failed状态
    history: list[str] #历史
    fix_summary: str  # 子图自己的结论，避免和任务图的 summary 撞名

def _signature(output: str) -> str:
    """失败签名。"""
    #sorted排序
    failed = sorted(_FAILED_RE.findall(output))
    #有失败用例返回失败用例，没有就返回后500字符
    key = "\n".join(failed) if failed else output.strip()[:500]
    #拿哈希返回去
    return hashlib.sha1(key.encode("utf-8")).hexdigest()[:12]

def _note(state:FixState,text:str)->list[str]:
    #把新历史拼进去
    return [*state.get("history", []), text]

async def attempt_node(state:FixState)->dict:
    """让 Agent 改代码。

    异步是必须的：异步 Agent 才带 MCP 工具，而且它配的是 AsyncSqliteSaver。
    """
    settings = get_settings()
    attempt = state.get("attempt", 0)+1
    hint=""
    if state.get("failure_output"):
        hint=(
            "\n\n上一次修改后测试仍未通过，输出如下（已截断）：\n"
            f"{state['failure_output']}\n"
            "请根据真实报错修正，不要重复上一次的改法。"
        )
    prompt = (
        f"任务：{state['task']}\n\n"
        "请修改工作区里的代码让测试通过。要求：\n"
        "1. 只改必要的源码，不要修改测试文件本身\n"
        "2. 改完用 run_pytest 验证，确认全绿再回答\n"
        f"3. 这是第 {attempt}/{settings.agent_max_fix_attempts} 次尝试"
        f"{hint}"
    )
    agent = await aget_agent()
    result = await agent.ainvoke(
        {"messages": [HumanMessage(content=prompt)]},
        config={"configurable": {"thread_id": f"{state.get('run_id', 'run')}-a{attempt}"}},
    )
    answer = result["messages"][-1].content
    return {"attempt": attempt, "history": _note(state, f"第 {attempt} 次修改：{str(answer)[:200]}")}

async def verify_node(state:FixState)->dict:
    """跑测试验证。run_pytest 是同步 subprocess，丢线程池避免堵事件循环。"""
    output=str(await asyncio.to_thread(run_pytest.invoke, {}))
    if "exit_code=0" in output:
        return {
            "status": "passed",
            "failure_output": "",
            "signature": "",
            "repeated": 0,
            "history": _note(state, "验证通过"),
        }
    signature = _signature(output)
    #签名相同就累加，不同就清零
    repeated = state.get("repeated", 0) + 1 if signature == state.get("signature") else 0
    return {
        "status": "failed",
        "failure_output": output[-_MAX_FAILURE_CHARS:],
        "signature": signature,
        "repeated": repeated,
        "history": _note(state, f"验证失败（指纹 {signature}）"),
    }
def fix_summary_node(state: FixState) -> dict:
    settings = get_settings()
    attempts = state.get("attempt", 0)

    if state.get("status") == "passed":
        return {"fix_summary": f"已修复：尝试 {attempts} 次，测试全部通过。",
                "history": _note(state, "结束：通过")}

    if state.get("repeated", 0) + 1 >= settings.agent_no_progress_limit:
        reason = f"连续 {state.get('repeated', 0) + 1} 次失败原因相同，提前终止。"
    else:
        reason = f"达到尝试上限 {settings.agent_max_fix_attempts} 次，仍未通过。"

    tail = state.get("failure_output", "")[-600:]
    return {"fix_summary": f"未能修复：{reason}\n\n最后一次输出尾部：\n{tail}",
            "history": _note(state, "结束：失败")}

def decide_next(state: FixState) -> str:
    settings = get_settings()
    if state.get("status") == "passed":
        return "summarize"
    if state.get("attempt", 0) >= settings.agent_max_fix_attempts:
        return "summarize"
    if state.get("repeated", 0) + 1 >= settings.agent_no_progress_limit:
        return "summarize"
    return "attempt"

def build_fix_graph():
    builder = StateGraph(FixState)
    builder.add_node("attempt", attempt_node)
    builder.add_node("verify", verify_node)
    builder.add_node("summarize", fix_summary_node)

    builder.add_edge(START, "attempt")
    builder.add_edge("attempt", "verify")
    #判断节点
    builder.add_conditional_edges(
        "verify", decide_next, {"attempt": "attempt", "summarize": "summarize"}
    )
    builder.add_edge("summarize", END)
    return builder.compile()


