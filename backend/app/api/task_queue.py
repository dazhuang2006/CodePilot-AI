"""任务队列：限制并发，避免一次提交把服务打崩。

"""

import asyncio
import logging
import time
from dataclasses import dataclass, field
from typing import Awaitable, Callable

from backend.app.core.settings import get_settings

logger = logging.getLogger(__name__)

# 一次任务执行：返回任务图的最终 state
JobRunner = Callable[[], Awaitable[dict]]


class QueueFull(RuntimeError):
    """排队已满。"""


@dataclass
class Job:
    thread_id: str
    task: str
    status: str = "queued"          # queued / running / passed / failed / waiting_approval
    created_at: float = field(default_factory=time.time)
    started_at: float | None = None
    finished_at: float | None = None
    state: dict | None = None
    error: str | None = None

    def to_dict(self) -> dict:
        approval = None
        if self.state and self.state.get("__interrupt__"):
            first = self.state["__interrupt__"][0]
            approval = getattr(first, "value", None)

        return {
            "thread_id": self.thread_id,
            "task": self.task[:80],
            "status": self.status,
            "need_approval": approval is not None,
            "approval": approval,
            "error": self.error,
            "queued_ms": int(((self.started_at or time.time()) - self.created_at) * 1000),
            "elapsed_ms": int(
                ((self.finished_at or time.time()) - (self.started_at or self.created_at)) * 1000
            ),
        }


class TaskQueue:
    """固定 N 个 worker 消费任务。提交立即返回，执行在后台。"""

    def __init__(self, concurrency: int = 2, capacity: int = 20) -> None:
        self.concurrency = concurrency
        self.capacity = capacity
        self._jobs: dict[str, Job] = {}
        self._queue: asyncio.Queue[str] = asyncio.Queue()
        self._workers: list[asyncio.Task] = []

    # ---------- 生命周期 ----------

    async def start(self) -> None:
        for index in range(self.concurrency):
            self._workers.append(
                asyncio.create_task(self._worker(index), name=f"task-worker-{index}")
            )
        logger.info("任务队列启动：并发 %d，容量 %d", self.concurrency, self.capacity)

    async def stop(self) -> None:
        for worker in self._workers:
            worker.cancel()
        await asyncio.gather(*self._workers, return_exceptions=True)
        self._workers.clear()

    # ---------- 对外接口 ----------

    def submit(self, thread_id: str, task: str, runner: JobRunner) -> Job:
        if self.active_count() >= self.capacity:
            raise QueueFull(f"队列已满（{self.capacity}），请稍后再试")

        job = Job(thread_id=thread_id, task=task)
        job._runner = runner        # type: ignore[attr-defined]  # worker 取用
        self._jobs[thread_id] = job
        self._queue.put_nowait(thread_id)
        return job

    def get(self, thread_id: str) -> Job | None:
        return self._jobs.get(thread_id)

    def list(self) -> list[dict]:
        ordered = sorted(self._jobs.values(), key=lambda job: job.created_at, reverse=True)
        return [job.to_dict() for job in ordered]

    def active_count(self) -> int:
        """排队 + 运行中的数量，用来判断容量。"""
        return sum(1 for job in self._jobs.values() if job.status in ("queued", "running"))

    # ---------- worker ----------

    async def _worker(self, index: int) -> None:
        while True:
            thread_id = await self._queue.get()
            job = self._jobs.get(thread_id)
            if job is None:
                self._queue.task_done()
                continue

            job.status = "running"
            job.started_at = time.time()
            runner: JobRunner = getattr(job, "_runner")

            try:
                job.state = await runner()
                if job.state.get("__interrupt__"):
                    job.status = "waiting_approval"
                else:
                    job.status = str(job.state.get("status", "passed"))
            except Exception as exc:                    # 一个任务失败不能拖垮 worker
                logger.exception("任务失败：%s", thread_id)
                job.error = str(exc)[:300]
                job.status = "failed"
            finally:
                job.finished_at = time.time()
                self._queue.task_done()


_queue: TaskQueue | None = None


def get_queue() -> TaskQueue:
    """进程内单例。测试里可以 monkeypatch 掉它。"""
    global _queue
    if _queue is None:
        settings = get_settings()
        _queue = TaskQueue(
            concurrency=settings.agent_max_concurrent_tasks,
            capacity=settings.agent_task_queue_capacity,
        )
    return _queue


def reset_queue() -> None:
    """测试用：丢掉单例。"""
    global _queue
    _queue = None
