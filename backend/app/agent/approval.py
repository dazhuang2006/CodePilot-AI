"""人工审批：危险工具在真正执行前需要人点头。

三种模式（CODEPILOT_AGENT_APPROVAL_MODE）：
- auto：全部放行（默认，适合本地实验）
- cli ：在终端里问 y/N，终端不可交互时默认拒绝（fail closed）
- deny：全部拒绝（适合只读场景）

为什么要自己写而不是用 HumanInTheLoopMiddleware：
官方实现依赖 interrupt + checkpointer（图暂停/恢复），属于编排层的活。
现在用策略式轻量版，等做持久化时再迁移。

审批决策是同步的，抽成 `_decision()`；同步/异步两个入口只在"调用 handler"上不同，
异步版必须 `await`。
"""

import logging

from langchain.agents.middleware import AgentMiddleware, ToolCallRequest
from langchain_core.messages import ToolMessage

from backend.app.core.settings import get_settings

logger = logging.getLogger(__name__)

# 会改变磁盘状态的工具；只读工具不需要审批
DESTRUCTIVE_TOOLS = {"replace_in_file"}


def _refuse(request: ToolCallRequest, reason: str) -> ToolMessage:
    tool_call = request.tool_call
    return ToolMessage(
        content=f"拒绝执行 {tool_call.get('name')}：{reason}",
        tool_call_id=tool_call.get("id", ""),
        name=tool_call.get("name"),
    )


def _ask_cli(name: str, args_text: str) -> bool:
    try:
        answer = input(f"\n[审批] 允许执行 {name}({args_text})？[y/N] ")
    except (EOFError, KeyboardInterrupt):
        return False
    return answer.strip().lower() in {"y", "yes"}


def _decision(request: ToolCallRequest) -> ToolMessage | None:
    """返回拒绝消息；None 表示放行。"""
    tool_call = request.tool_call
    name = tool_call.get("name", "")

    if name not in DESTRUCTIVE_TOOLS:
        return None

    mode = get_settings().agent_approval_mode
    if mode == "deny":
        logger.warning("审批拒绝（deny 模式）: %s", name)
        return _refuse(request, "当前为 deny 模式")

    if mode == "cli":
        args_text = str(tool_call.get("args", {}))[:200]
        if not _ask_cli(name, args_text):
            logger.warning("审批拒绝（用户输入）: %s", name)
            return _refuse(request, "用户未批准")
        logger.info("审批通过（用户输入）: %s", name)

    return None


class ApprovalMiddleware(AgentMiddleware):
    """在危险工具执行前拦一道。"""

    def wrap_tool_call(self, request: ToolCallRequest, handler):
        blocked = _decision(request)
        if blocked is not None:
            return blocked
        return handler(request)

    async def awrap_tool_call(self, request: ToolCallRequest, handler):
        blocked = _decision(request)
        if blocked is not None:
            return blocked
        return await handler(request)
