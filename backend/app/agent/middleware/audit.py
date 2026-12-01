"""执行审计：每次工具调用都落一条记录。

为什么必须做：宪章里写了"每次工具调用 MUST 产生审计记录"，这也是出了问题之后
唯一能复盘的依据——模型说了什么、调了什么工具、参数是什么、有没有成功。

同步与异步是两套独立实现：异步路径必须 `await handler(...)`，
否则拿到的是协程对象，工具根本没执行，审计记的也是协程的 repr。
"""

import json
import logging
import threading
import time
from datetime import datetime
from pathlib import Path

from langchain.agents.middleware import AgentMiddleware, ToolCallRequest

from backend.app.agent.middleware import trace
from backend.app.core.settings import get_settings

logger = logging.getLogger(__name__)

_MAX_ARGS_CHARS = 500
_write_lock = threading.Lock()


def audit_path() -> Path:
    """审计文件位置：<audit_dir>/audit.jsonl。"""
    settings = get_settings()
    directory = Path(settings.agent_audit_dir)
    directory.mkdir(parents=True, exist_ok=True)
    return directory / "audit.jsonl"


def record(entry: dict) -> None:
    """追加一条 JSON 记录。多线程写同一文件要加锁。"""
    line = json.dumps(entry, ensure_ascii=False)
    with _write_lock:
        with audit_path().open("a", encoding="utf-8") as handle:
            handle.write(line + "\n")


def _describe(request: ToolCallRequest) -> tuple[str, str]:
    """取出工具名与截断后的参数文本。"""
    tool_call = request.tool_call
    name = tool_call.get("name", "?")
    args_text = json.dumps(tool_call.get("args", {}), ensure_ascii=False)
    if len(args_text) > _MAX_ARGS_CHARS:
        args_text = args_text[:_MAX_ARGS_CHARS] + "…"
    return name, args_text


def _write(name: str, args_text: str, started: float, ok: bool, error: str, result_chars: int) -> None:
    duration_ms = int((time.perf_counter() - started) * 1000)
    record({
        "ts": datetime.now().astimezone().isoformat(timespec="seconds"),
        "tool": name,
        "args": args_text,
        "ok": ok,
        "error": error,
        "result_chars": result_chars,
        "duration_ms": int((time.perf_counter() - started) * 1000),
    })
    trace.record("tool_call", tool=name, ok=ok,
                 duration_ms=duration_ms, result_chars=result_chars, error=error)


class AuditMiddleware(AgentMiddleware):
    """包住每一次工具调用，记录开始与结果。"""

    def wrap_tool_call(self, request: ToolCallRequest, handler):
        if not get_settings().agent_audit_enabled:
            return handler(request)

        name, args_text = _describe(request)
        started = time.perf_counter()
        ok, error, result_chars = True, "", 0
        try:
            result = handler(request)
            result_chars = len(str(result))
            return result
        except BaseException as exc:          # 记录后原样抛出，不吞异常
            ok = False
            error = f"{type(exc).__name__}: {exc}"[:300]
            raise
        finally:
            _write(name, args_text, started, ok, error, result_chars)

    async def awrap_tool_call(self, request: ToolCallRequest, handler):
        if not get_settings().agent_audit_enabled:
            return await handler(request)

        name, args_text = _describe(request)
        started = time.perf_counter()
        ok, error, result_chars = True, "", 0
        try:
            result = await handler(request)     # 必须 await，否则拿到的是协程
            result_chars = len(str(result))
            return result
        except BaseException as exc:
            ok = False
            error = f"{type(exc).__name__}: {exc}"[:300]
            raise
        finally:
            _write(name, args_text, started, ok, error, result_chars)
