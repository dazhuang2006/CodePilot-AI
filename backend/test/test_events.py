"""SSE：帧格式、轨迹增量读、流在终态结束（不联网）。"""

import asyncio
import json

import pytest

from backend.app.agent.middleware import trace as trace_mod
from backend.app.api import events
from backend.app.api.routes import task as task_route
from backend.app.api.task_queue import TaskQueue


# ---------- 帧格式 ----------

def test_pack_format() -> None:
    frame = events.pack("status", {"status": "running", "elapsed_ms": 12})

    assert frame.startswith("event: status\n")
    assert frame.endswith("\n\n")                       # 空行是帧结束
    assert json.loads(frame.split("data: ", 1)[1].strip())["status"] == "running"


def test_pack_keeps_chinese() -> None:
    frame = events.pack("status", {"task": "修好件数"})

    assert "修好件数" in frame                            # 不能变成 \\uXXXX


def test_heartbeat_is_comment() -> None:
    assert events.heartbeat().startswith(":")


# ---------- 轨迹增量读 ----------

@pytest.fixture
def trace_dir(tmp_path, monkeypatch):
    class Settings:
        agent_trace_dir = tmp_path / "traces"

    monkeypatch.setattr(trace_mod, "get_settings", lambda: Settings())
    return Settings.agent_trace_dir


def test_tailer_reads_only_new_lines(trace_dir) -> None:
    path = trace_dir / "task-x.jsonl"
    trace_dir.mkdir(parents=True, exist_ok=True)
    path.write_text('{"event":"run_start"}\n{"event":"model_call"}\n', encoding="utf-8")

    tailer = events.TraceTailer("task-x")

    assert [e["event"] for e in tailer.read_new()] == ["run_start", "model_call"]
    assert tailer.read_new() == []                      # 没有新行

    with path.open("a", encoding="utf-8") as handle:
        handle.write('{"event":"tool_call"}\n')

    assert [e["event"] for e in tailer.read_new()] == ["tool_call"]


def test_tailer_ignores_broken_lines(trace_dir) -> None:
    trace_dir.mkdir(parents=True, exist_ok=True)
    (trace_dir / "task-y.jsonl").write_text('{"event":"ok"}\n不是 json\n', encoding="utf-8")

    result = events.TraceTailer("task-y").read_new()

    assert [e["event"] for e in result] == ["ok"]


def test_tailer_without_file_returns_empty(trace_dir) -> None:
    assert events.TraceTailer("missing").read_new() == []


# ---------- 流本身 ----------

class FakeRequest:
    async def is_disconnected(self) -> bool:
        return False


def _collect(thread_id: str) -> list[str]:
    """把 SSE 流跑到结束，返回所有帧。"""
    async def scenario() -> list[str]:
        queue = TaskQueue(concurrency=1, capacity=5)
        await queue.start()

        async def runner() -> dict:
            return {"status": "passed", "attempt": 1}

        try:
            queue.submit(thread_id, "修好", runner)
            task_route.get_queue = lambda: queue       # 路由里换成这个队列
            frames: list[str] = []
            async for frame in task_route._event_stream(thread_id, FakeRequest()):
                frames.append(frame)
                if frame.startswith("event: done"):
                    break
            return frames
        finally:
            await queue.stop()

    return asyncio.run(scenario())


def test_stream_emits_status_and_done(monkeypatch) -> None:
    original = task_route.get_queue
    try:
        frames = _collect("task-sse-1")
    finally:
        task_route.get_queue = original

    text = "".join(frames)
    assert "event: status" in text
    assert '"status": "passed"' in text or '"status": "running"' in text
    assert "event: done" in text
    assert text.rstrip().endswith('"status": "passed"}')


def test_stream_unknown_job_closes_immediately() -> None:
    async def scenario() -> list[str]:
        return [frame async for frame in task_route._event_stream("task-nope", FakeRequest())]

    frames = asyncio.run(scenario())

    assert len(frames) == 1
    assert "unknown" in frames[0]
