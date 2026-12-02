"""任务接口：把任务图暴露成 HTTP。

五个端点：
- POST /task                 建任务；审批模式为 interrupt 时返回待批内容
- POST /task/{thread_id}/resume  批准/拒绝后继续
- GET  /task/{thread_id}     查状态（读 checkpointer，不重跑）
- GET  /task/{thread_id}/diff 查工作区当前未提交改动
- GET  /tasks                队列与最近任务

两种提交方式：
- 默认同步：等到暂停或跑完才返回，前端逻辑简单
- prefer_async=true：立即返回 thread_id，任务进队列后台跑（并发受队列限制）

为什么用 async：任务图可能有几十秒，同步端点会占住线程；这里用 ainvoke，
LangGraph 自己把同步节点丢进线程池，事件循环不被堵。
"""

import asyncio
import uuid

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from backend.app.agent.integrations import github
from backend.app.agent.middleware.trace import maybe_trace
from backend.app.agent.store.persistence import get_checkpointer
from backend.app.agent.graphs.task_graph import (
    aresume_task,
    arun_issue,
    arun_task,
    build_task_graph,
)
from backend.app.api.events import TraceTailer, heartbeat, pack
from backend.app.api.security import ensure_workspace_allowed, require_token
from backend.app.api.task_queue import QueueFull, get_queue

router = APIRouter(tags=["task"], dependencies=[Depends(require_token)])


class TaskRequest(BaseModel):
    task: str | None = Field(default=None, max_length=4000, description="直接给任务描述")
    issue: str | None = Field(default=None, max_length=300, description="或给一个 issue 链接")
    repo: str | None = Field(default=None, max_length=300, description="GitHub 仓库地址")
    workspace: str | None = Field(default=None, max_length=500, description="本地工作区")
    run_id: str | None = Field(default=None, max_length=40, description="给分支起名用")
    prefer_async: bool = Field(
        default=False,
        description="true 时立即返回，任务进队列后台执行",
    )


class TaskResponse(BaseModel):
    thread_id: str
    status: str
    need_approval: bool = False
    approval: dict | None = None
    summary: str = ""
    pr_url: str | None = None
    branch: str | None = None


class ResumeRequest(BaseModel):
    approved: bool
    reason: str | None = Field(default=None, max_length=500)


class TaskDiffResponse(BaseModel):
    workspace: str
    diff: str


def _to_response(state: dict, thread_id: str) -> TaskResponse:
    interrupt = state.get("__interrupt__")
    approval = None
    if interrupt:
        first = interrupt[0]
        approval = getattr(first, "value", None) or {}

    return TaskResponse(
        thread_id=thread_id,
        status=str(state.get("status", "pending")),
        need_approval=bool(interrupt),
        approval=approval,
        summary=str(state.get("summary", "")),
        pr_url=state.get("pr_url") or None,
        branch=state.get("branch") or None,
    )


async def _run_job(payload: TaskRequest, thread_id: str, workspace: str | None) -> dict:
    """真正跑任务图。异步模式下由队列 worker 调用。

    外层开一个 run_id = thread_id 的 trace 会话，让所有模型/工具事件
    都落进 logs/traces/<thread_id>.jsonl —— SSE 端点 tail 的就是这个文件。
    """
    with maybe_trace(
        run_id=thread_id,
        thread_id=thread_id,
        task=(payload.task or payload.issue or "")[:120],
        workspace=workspace,
    ):
        if payload.issue:
            return await arun_issue(
                payload.issue, run_id=payload.run_id or "issue", thread_id=thread_id
            )
        if payload.task:
            return await arun_task(
                payload.task,
                repo=payload.repo,
                workspace=workspace,
                run_id=payload.run_id or "task",
                thread_id=thread_id,
            )
        raise HTTPException(status_code=422, detail="task 和 issue 至少给一个")


@router.post("/task", response_model=TaskResponse, summary="建一个修复任务")
async def create_task(payload: TaskRequest) -> TaskResponse:
    if not payload.task and not payload.issue:
        raise HTTPException(status_code=422, detail="task 和 issue 至少给一个")

    thread_id = f"task-{payload.run_id or uuid.uuid4().hex[:8]}"

    # 工作区校验放在入队之前：非法路径要立刻 403，而不是在后台失败
    allowed = ensure_workspace_allowed(payload.workspace)
    workspace = str(allowed) if allowed else None
    task_text = payload.task or payload.issue or ""

    if payload.prefer_async:
        try:
            get_queue().submit(
                thread_id,
                task_text,
                lambda: _run_job(payload, thread_id, workspace),
            )
        except QueueFull as exc:
            raise HTTPException(status_code=429, detail=str(exc))
        return TaskResponse(thread_id=thread_id, status="queued")

    try:
        state = await _run_job(payload, thread_id, workspace)
    except HTTPException:
        raise
    except github.GitHubError as exc:
        raise HTTPException(status_code=400, detail=f"GitHub 操作失败：{github.scrub(str(exc))}")
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"任务执行失败：{github.scrub(str(exc))}")

    return _to_response(state, thread_id)


@router.get("/tasks", summary="任务队列与最近任务")
def list_tasks() -> dict:
    queue = get_queue()
    return {
        "concurrency": queue.concurrency,
        "capacity": queue.capacity,
        "active": queue.active_count(),
        "jobs": queue.list(),
    }


@router.post("/task/{thread_id}/resume", response_model=TaskResponse, summary="批准或拒绝后继续")
async def resume_task_endpoint(thread_id: str, payload: ResumeRequest) -> TaskResponse:
    decision: dict = {"approved": payload.approved}
    if payload.reason:
        decision["reason"] = payload.reason

    try:
        with maybe_trace(run_id=thread_id, thread_id=thread_id):
            state = await aresume_task(decision, thread_id)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"恢复失败：{github.scrub(str(exc))}")

    return _to_response(state, thread_id)


_TERMINAL = {"passed", "failed", "waiting_approval"}


async def _event_stream(thread_id: str, request: Request):
    """推两种事件：

    - status：任务状态变了（queued → running → passed …）
    - trace ：轨迹新增一条（模型调用 / 工具调用）

    状态只发变化，轨迹只发新行，所以不会重复刷屏。
    """
    queue = get_queue()
    tailer = TraceTailer(thread_id)
    last_status: str | None = None
    # 用 loop 时间初始化，否则第一轮会立刻发一次心跳
    last_beat = asyncio.get_running_loop().time()

    for _ in range(4500):                       # 0.4s × 4500 ≈ 30 分钟上限
        if await request.is_disconnected():
            return

        job = queue.get(thread_id)

        if job is None:
            # 不是经队列提交的（同步调用，或服务重启过），没有状态可推
            yield pack("done", {"thread_id": thread_id, "status": "unknown"})
            return

        if job.status != last_status:
            last_status = job.status
            body = job.to_dict()
            body.pop("approval", None)          # 待批内容走 GET /task/{id}，不塞进流
            yield pack("status", body)

        for event in tailer.read_new():
            yield pack("trace", event)

        if last_status in _TERMINAL:
            yield pack("done", {"thread_id": thread_id, "status": last_status})
            return

        now = asyncio.get_running_loop().time()
        if now - last_beat > 15:
            last_beat = now
            yield heartbeat()

        await asyncio.sleep(0.4)


@router.get("/task/{thread_id}/events", summary="订阅任务进度（SSE）")
async def task_events(thread_id: str, request: Request) -> StreamingResponse:
    return StreamingResponse(
        _event_stream(thread_id, request),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",          # 让 nginx 别缓冲
        },
    )


@router.get("/task/{thread_id}", response_model=TaskResponse, summary="查任务当前状态")
def get_task(thread_id: str) -> TaskResponse:
    job = get_queue().get(thread_id)
    if job is not None and job.state is None:
        # 还在排队或正在跑：checkpoint 里还没有新状态，直接报队列状态
        return TaskResponse(thread_id=thread_id, status=job.status, need_approval=False)

    graph = build_task_graph(checkpointer=get_checkpointer())
    try:
        snapshot = graph.get_state({"configurable": {"thread_id": thread_id}})
    except Exception as exc:
        raise HTTPException(status_code=404, detail=f"找不到这个任务：{exc}")

    return _to_response(dict(snapshot.values or {}), thread_id)


@router.get(
    "/task/{thread_id}/diff",
    response_model=TaskDiffResponse,
    summary="查看任务工作区的未提交改动",
)
def get_task_diff(thread_id: str) -> TaskDiffResponse:
    """只读地读工作区 diff，不执行 git add，也不改变仓库状态。"""
    graph = build_task_graph(checkpointer=get_checkpointer())
    try:
        snapshot = graph.get_state({"configurable": {"thread_id": thread_id}})
    except Exception as exc:
        raise HTTPException(status_code=404, detail=f"找不到这个任务：{exc}")

    state = dict(snapshot.values or {})
    raw_workspace = state.get("workspace")
    if not raw_workspace:
        return TaskDiffResponse(workspace="", diff="")

    # 和建任务时同一套白名单；老任务/异常状态也不能绕过目录限制
    workspace = ensure_workspace_allowed(str(raw_workspace))
    if workspace is None or not workspace.is_dir():
        return TaskDiffResponse(workspace=str(workspace or raw_workspace), diff="")

    try:
        diff = github.full_diff(workspace)
    except Exception as exc:
        raise HTTPException(
            status_code=502,
            detail=f"读取 diff 失败：{github.scrub(str(exc))}",
        )

    return TaskDiffResponse(workspace=str(workspace), diff=diff)
