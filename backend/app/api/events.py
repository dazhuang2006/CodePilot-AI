"""SSE 小工具：格式化事件、tail 轨迹文件。

为什么 SSE 而不是 WebSocket：
推送是单向的（服务端 → 浏览器），SSE 用普通 HTTP 就能做，
断线浏览器会自动重连，比 WebSocket 少一半代码。
"""

import json
from pathlib import Path

from backend.app.agent.middleware import trace


def pack(event: str, data: dict) -> str:
    """拼一个 SSE 帧。末尾空行是帧结束标记，不能省。"""
    payload = json.dumps(data, ensure_ascii=False, default=str)
    return f"event: {event}\ndata: {payload}\n\n"


def heartbeat() -> str:
    """注释行，用来保活；浏览器会忽略。"""
    return ": ping\n\n"


class TraceTailer:
    """增量读取轨迹文件：任务运行中文件在增长，只发新增的行。"""

    def __init__(self, run_id: str) -> None:
        self.run_id = run_id
        self._sent = 0

    @property
    def path(self) -> Path:
        return Path(trace.trace_dir()) / f"{self.run_id}.jsonl"

    def read_new(self) -> list[dict]:
        if not self.path.is_file():
            return []
        try:
            lines = self.path.read_text(encoding="utf-8").splitlines()
        except OSError:
            return []

        fresh: list[dict] = []
        for line in lines[self._sent:]:
            if not line.strip():
                continue
            try:
                fresh.append(json.loads(line))
            except json.JSONDecodeError:
                continue
        self._sent = len(lines)
        return fresh
