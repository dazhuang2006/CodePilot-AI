"""任务队列：并发上限、排队、容量拒绝（不跑真实任务）。"""

import asyncio

import pytest

from backend.app.api.task_queue import QueueFull, TaskQueue, get_queue, reset_queue


async def _wait_status(queue: TaskQueue, thread_id: str, wanted: str, timeout: float = 3.0) -> None:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while loop.time() < deadline:
        job = queue.get(thread_id)
        if job is not None and job.status == wanted:
            return
        await asyncio.sleep(0.01)
    job = queue.get(thread_id)
    raise AssertionError(f"任务没到 {wanted}，当前 {job.status if job else 'None'}")


def test_runs_submitted_job() -> None:
    async def scenario() -> None:
        gate = asyncio.Event()

        async def runner() -> dict:
            await gate.wait()
            return {"status": "passed"}

        queue = TaskQueue(concurrency=1, capacity=5)
        await queue.start()
        try:
            job = queue.submit("t1", "修好", runner)
            assert job.status == "queued"
            gate.set()
            await _wait_status(queue, "t1", "passed")
            assert queue.get("t1").state == {"status": "passed"}
        finally:
            await queue.stop()

    asyncio.run(scenario())


def test_respects_concurrency_limit() -> None:
    async def scenario() -> None:
        gate = asyncio.Event()
        started: list[str] = []

        def make_runner(name: str):
            async def runner() -> dict:
                started.append(name)
                await gate.wait()
                return {"status": "passed"}
            return runner

        queue = TaskQueue(concurrency=1, capacity=5)
        await queue.start()
        try:
            queue.submit("a", "任务A", make_runner("a"))
            queue.submit("b", "任务B", make_runner("b"))
            await asyncio.sleep(0.05)

            assert started == ["a"]                  # 第二个还在排队，没开始
            assert queue.get("b").status == "queued"
            assert queue.active_count() == 2

            gate.set()
            await _wait_status(queue, "b", "passed")
            assert queue.active_count() == 0
        finally:
            await queue.stop()

    asyncio.run(scenario())


def test_rejects_when_full() -> None:
    async def scenario() -> None:
        gate = asyncio.Event()

        async def runner() -> dict:
            await gate.wait()
            return {"status": "passed"}

        queue = TaskQueue(concurrency=1, capacity=1)
        await queue.start()
        try:
            queue.submit("a", "任务A", runner)
            await asyncio.sleep(0.02)                # 让它变成 running
            with pytest.raises(QueueFull):
                queue.submit("b", "任务B", runner)

            gate.set()
            await _wait_status(queue, "a", "passed")
        finally:
            await queue.stop()

    asyncio.run(scenario())


def test_interrupt_marks_waiting_approval() -> None:
    async def scenario() -> None:
        class FakeInterrupt:
            value = {"action": "modify_workspace", "workspace": "D:/ws"}

        async def runner() -> dict:
            return {"__interrupt__": [FakeInterrupt()], "status": "pending"}

        queue = TaskQueue(concurrency=1, capacity=5)
        await queue.start()
        try:
            queue.submit("t1", "修好", runner)
            await _wait_status(queue, "t1", "waiting_approval")

            payload = queue.get("t1").to_dict()
            assert payload["need_approval"] is True
            assert payload["approval"]["action"] == "modify_workspace"
        finally:
            await queue.stop()

    asyncio.run(scenario())


def test_failure_is_recorded_not_raised() -> None:
    async def scenario() -> None:
        async def boom() -> dict:
            raise RuntimeError("模型宕了")

        queue = TaskQueue(concurrency=1, capacity=5)
        await queue.start()
        try:
            queue.submit("t1", "修好", boom)
            await _wait_status(queue, "t1", "failed")
            assert "模型宕了" in queue.get("t1").error

            # worker 还活着，能接下一个任务
            queue.submit("t2", "再来", lambda: asyncio.sleep(0, {"status": "passed"}))
            await _wait_status(queue, "t2", "passed")
        finally:
            await queue.stop()

    asyncio.run(scenario())


def test_get_queue_is_singleton(monkeypatch) -> None:
    reset_queue()
    try:
        assert get_queue() is get_queue()
    finally:
        reset_queue()
