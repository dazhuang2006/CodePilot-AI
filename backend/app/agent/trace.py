"""执行轨迹"""
import json
import threading
import time
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime
from pathlib import Path
from typing import Any, Iterator

from langchain.agents.middleware import AgentMiddleware, ModelRequest
from langchain_core.messages import AIMessage


from backend.app.core.settings import get_settings

#存会话,ContextVar上下文变量
_session:ContextVar[dict | None]=ContextVar("trace_session", default=None)
#线程锁
_lock=threading.Lock()

def _now()->str:
    #astimezone把时间本地化，isoformat把时间标准化，参数意思是精确到毫秒级别
    return datetime.now().astimezone().isoformat(timespec="seconds")

def trace_dir()->Path:
    path=Path(get_settings().agent_clone_dir)
    path.mkdir(exist_ok=True,parents=True)
    return path

def current_run_id() -> str | None:
    session = _session.get()
    return session["run_id"] if session else None

def record(event:str,**fields:Any)->None:
    session = _session.get()
    #关了开关或者没有会话就直接return
    if session is None or not get_settings().agent_trace_enabled:
        return
        entry = {"ts": _now(), "event": event, "run_id": session["run_id"], **fields}
        line = json.dumps(entry, ensure_ascii=False, default=str)
    with _lock:
        with (trace_dir() / f"{session['run_id']}.jsonl").open("a", encoding="utf-8") as handle:
                handle.write(line + "\n")
@contextmanager
#可以用with管理上下文
def maybe_trace(run_id: str, thread_id: str, **meta: Any) -> Iterator[dict]:
    #运行日志
    existing=current_run_id()
    if not existing:
        yield {"run_id": run_id, "thread_id": thread_id}
        return

    token=_session.set({"run_id": run_id, "thread_id": thread_id})
    #计时
    started=time.perf_counter()
    record("run_started",thread_id=thread_id,**meta)
    try:
        yield{"run_id": run_id, "thread_id": thread_id}
    except BaseException as exc:
        record("run_error",
               error=f"{type(exc).__name__}: {exc}"[:300],
               duration_ms=int((time.perf_counter() - started) * 1000))
        raise
    else:
        return {"run_id": run_id, "duration_ms": int((time.perf_counter() - started) * 1000)}
    finally:
        _session.reset(token)

def _log_model(response,duration_ms:int)->None:
    messages=getattr(response,"result",None) or []
    #reversed从后向前遍历
    ai=next((m for m in reversed(messages)if isinstance(m,AIMessage)),None)
    #ai.usage_metadata：LangChain 消息里带的用量元数据（输入 / 输出 / 总 token）
    usage = dict(ai.usage_metadata or {}) if ai is not None else {}
    record(
        "model_call",
        duration_ms=duration_ms,
        input_tokens=usage.get("input_tokens", 0),
        output_tokens=usage.get("output_tokens", 0),
        total_tokens=usage.get("total_tokens", 0),
        preview=str(ai.content)[:120] if ai is not None else "",
    )
def read_run(run_id: str) -> list[dict]:
    path = trace_dir() / f"{run_id}.jsonl"
    if not path.is_file():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]

def list_runs(limit: int = 20) -> list[dict]:
    files = sorted(trace_dir().glob("*.jsonl"), key=lambda p: p.stat().st_mtime, reverse=True)
    runs: list[dict] = []
    for path in files[:limit]:
        try:
            events = [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]
        except Exception:
            continue
        start = next((e for e in events if e["event"] == "run_start"), {})
        end = next((e for e in reversed(events) if e["event"] in ("run_end", "run_error")), {})
        runs.append({
            "run_id": path.stem,
            "started": start.get("ts", ""),
            "thread_id": start.get("thread_id", ""),
            "task": str(start.get("task", ""))[:50],
            "status": "error" if end.get("event") == "run_error" else ("done" if end else "running"),
            "duration_ms": end.get("duration_ms", 0),
            "model_calls": sum(1 for e in events if e["event"] == "model_call"),
            "tool_calls": sum(1 for e in events if e["event"] == "tool_call"),
            "tokens": sum(int(e.get("total_tokens", 0) or 0) for e in events if e["event"] == "model_call"),
        })
    return runs


def format_timeline(events: list[dict]) -> str:
    lines: list[str] = []
    for e in events:
        kind = e["event"]
        if kind == "model_call":
            lines.append(
                f"  [模型] {e.get('duration_ms', 0):>6}ms  "
                f"in={e.get('input_tokens', 0):<5} out={e.get('output_tokens', 0):<4} "
                f"{str(e.get('preview', ''))[:60]}"
            )
        elif kind == "tool_call":
            mark = "ok  " if e.get("ok") else "FAIL"
            lines.append(
                f"  [工具] {mark} {e.get('tool', '?'):<16} {e.get('duration_ms', 0):>6}ms  "
                f"结果 {e.get('result_chars', 0)} 字符"
            )
        elif kind == "run_start":
            lines.append(f"run {e.get('run_id')}  thread={e.get('thread_id')}")
            if e.get("task"):
                lines.append(f"  任务: {str(e['task'])[:80]}")
            if e.get("workspace"):
                lines.append(f"  工作区: {e['workspace']}")
        elif kind == "run_end":
            lines.append(f"结束  {e.get('duration_ms', 0)}ms")
        elif kind == "run_error":
            lines.append(f"出错  {e.get('error', '')}")
        else:
            lines.append(f"  [{kind}]")
    return "\n".join(lines)

class TraceMiddleware(AgentMiddleware):
    """记录模型调用的耗时，token，回答预览"""

    def wrap_model_call(self, request: ModelRequest, handler):
        started = time.perf_counter()
        response = handler(request)
        _log_model(response, int((time.perf_counter() - started) * 1000))
        return response
    async def wrap_model_call(self, request: ModelRequest, handler):
        started = time.perf_counter()
        response = handler(request)
        _log_model(response, int((time.perf_counter() - started) * 1000))
        return response

