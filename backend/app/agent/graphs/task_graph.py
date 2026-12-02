import asyncio
import subprocess
from pathlib import Path
from typing import TypedDict

from langgraph.graph import END, START, StateGraph

from backend.app.agent.integrations import github, publish as publish_mod
from backend.app.agent.graphs.fix_loop import build_fix_graph
from backend.app.agent.review.rules import review_workspace
from backend.app.agent.workspace import use_workspace
from backend.app.core.settings import get_settings
from langgraph.types import Command, interrupt

from backend.app.agent.store.persistence import get_async_checkpointer, get_checkpointer

class TaskState(TypedDict, total=False):
    # 输入
    task: str
    repo: str | None
    workspace: str | None
    run_id: str
    # prepare 产出
    base_commit: str
    # fix 子图产出（attempt/repeated/status 等共用）
    attempt: int
    repeated: int
    signature: str
    failure_output: str
    status: str
    history: list[str]
    fix_summary: str
    # publish 产出
    branch: str
    pr_url: str
    publish_note: str

    # review 产出（规则审）
    review_verdict: str
    review_note: str
    review_files: list[str]

    approved: bool | None  # 审批结果；None 表示还没问

    # 最终结论
    summary: str


def _git(path: Path, *args: str) -> str:
    try:
        completed = subprocess.run(
            ["git", *args], cwd=str(path), capture_output=True, text=True,
            encoding="utf-8", errors="replace", check=False,
        )
    except OSError:
        return ""
    return completed.stdout.strip()


def _default_branch(path: Path) -> str:
    """从 origin/HEAD 推断默认分支，推断不出来就按 master。"""
    ref = _git(path, "symbolic-ref", "--short", "refs/remotes/origin/HEAD")
    if "/" in ref:
        return ref.split("/", 1)[1]
    return "master"


def _clean_clone(path: Path) -> str:
    """把复用来的克隆恢复到"刚克隆完"的干净状态。

    只在 workspace 位于 agent_clone_dir 下时才调用——用户自己的目录不能动。
    fetch 失败不致命（离线也能用本地已有的 origin 引用重建）。
    """
    branch = _default_branch(path)
    _git(path, "fetch", "origin", "--prune")

    for args in (
        ("checkout", "-f", branch),
        ("reset", "--hard", f"origin/{branch}"),
        ("clean", "-fd"),
    ):
        completed = subprocess.run(
            ["git", *args], cwd=str(path), capture_output=True, text=True,
            encoding="utf-8", errors="replace", check=False,
        )
        if completed.returncode != 0:
            detail = (completed.stderr or completed.stdout).strip()[:200]
            return f"清理失败（git {' '.join(args)}）：{detail}"
    return f"已重置克隆到 origin/{branch}"

def prepare_node(state:TaskState)->dict:
    settings=get_settings()
    history=list(state.get("history",[]))

    workspace=state.get("workspace")
    if workspace:
        path=Path(workspace).expanduser().resolve()
        if not path.is_dir():
            return {"status": "failed", "summary": f"工作区不存在：{path}",
                    "history": [*history, "准备失败"]}
        return {"workspace": str(path), "base_commit": _git(path, "rev-parse", "--short", "HEAD"),
                "status": "pending", "history": [*history, f"使用已有工作区 {path.name}"]}

    repo_url=state.get("repo")
    if not repo_url:
        return {"status": "failed", "summary": "既没有 repo 也没有 workspace",
                "history": [*history, "准备失败"]}
    try:
        repo = github.parse_url(repo_url)
    except github.GitHubError as exc:
        return {"status": "failed", "summary": f"仓库地址不合法：{exc}",
                "history": [*history, "准备失败"]}
    dest=Path(settings.agent_clone_dir) / repo.name
    if not dest.exists():
        try:
            #确保父目录存在
            dest.parent.mkdir(parents=True, exist_ok=True)
            github.clone(repo, dest)
        except github.GitHubError as exc:
            return {"status": "failed", "summary": f"克隆失败：{exc}",
                    "history": [*history, "准备失败"]}
        note = f"已准备仓库 {repo.full}"
    else:
        # 复用旧克隆前必须清理：否则上次的分支、未提交改动、临时文件都会带进来
        note = f"复用克隆 {repo.full}：{_clean_clone(dest)}"

    return {"workspace": str(dest), "base_commit": _git(dest, "rev-parse", "--short", "HEAD"),
            "status": "pending", "history": [*history, note]}
def make_fix_node():
    """把修复子图包成一个节点，并在目标工作区里执行。"""
    fix_graph = build_fix_graph()

    async def fix_node(state: TaskState) -> dict:
        workspace = state.get("workspace")
        if not workspace:
            return {"status": "failed", "fix_summary": "没有工作区，无法修复"}
        # use_workspace 是 ContextVar，必须在节点内部设：异步节点跑在别的任务里，
        # 在外面设的话工具会拿到默认工作区（本项目）
        with use_workspace(workspace):
            return await fix_graph.ainvoke(state)

    return fix_node


def summary_note(state:TaskState)->str:
    status = state.get("status", "pending")
    workspace = state.get("workspace", "")
    attempts = state.get("attempt", 0)
    fix_summary = state.get("fix_summary", "")
    existing = state.get("summary", "")
    name = Path(workspace).name if workspace else "工作区"
    if state.get("approved") is False:
        return {"summary": f"已拒绝：{name} 未做任何修改"}
    if status == "passed":
        head = f"已在 {name} 修复（尝试 {attempts} 次）"
    elif attempts:
        head = f"未能修复 {name}（尝试 {attempts} 次）"
    else:
        head = f"{name} 任务未完成"
    diff = _git(Path(workspace), "diff", "--stat") if workspace else ""
    #把头部说明、本次修复摘要放进列表，后面追加内容，最后统一拼接
    parts = [head, fix_summary, str(state.get("review_note", ""))]
    if existing:
        parts.append(existing)
    if diff:
        #如果有改动，添加摘要
        parts.append("改动统计：\n" + diff)
    if state.get("base_commit"):
        if state.get("publish_note"):
            parts.append(f"发布：{state['publish_note']}")
        parts.append(f"回滚点：git checkout -- .（基线 {state['base_commit']}）")

    return {"summary": "\n\n".join(p for p in parts if p)}

#条件边
def after_prepare(state: TaskState) -> str:
    return "summarize" if state.get("status") == "failed" else "approve"

#审批
async def approval_node(state:TaskState)->dict:
    settings=get_settings()
    history=list(state.get("history",[]))
    if settings.agent_approval_mode !="interrupt":
        return{"approved": True, "history": [*history, "跳过审批"]}
    decision = interrupt({
        "action": "modify_workspace",
        "task": state.get("task"),
        "workspace": state.get("workspace"),
        "base_commit": state.get("base_commit"),
    })
    #isinstance如果这个decision是字典则返回approved后面的值，如果不是直接返回decision
    approved = bool(decision.get("approved")) if isinstance(decision, dict) else bool(decision)
    return{
        "approved": approved,
        "history":[*history,"审核通过" if approved else "审核拒绝"]
    }

def after_approval(state:TaskState)->str:
    return "fix" if state.get("approved") else "summarize"


async def publish_node(state:TaskState)->dict:
    """把修复推送到GitHub"""
    settings=get_settings()
    history=list(state.get("history",[]))
    if not settings.agent_publish_enabled:
        return  {"publish_note": "未开启发布（CODEPILOT_AGENT_PUBLISH_ENABLED=false）",
                "history": [*history, "跳过发布"]}
    workspace=state.get("workspace")
    if not workspace or state.get("status") != "passed":
        return {"publish_note": "修复未通过，跳过发布",
                "history": [*history, "跳过发布"]}
    #提交分支命名用run_id，如果没有用fix
    branch = f"codepilot/{state.get('run_id', 'fix')}"
    #提交标题
    title = f"fix: {str(state.get('task', '修复'))[:60]}"
    try:
        # git 命令与 GitHub API 都是阻塞调用，丢线程池
        result = await asyncio.to_thread(
            publish_mod.publish,
            Path(workspace), branch, title=title, body=state.get("summary", ""),
        )
    except Exception as exc:
        return {"publish_note": f"发布失败：{exc}", "history": [*history, "发布失败"]}
    if not result.get("pr_url"):
        note = f"分支 {result['branch']}，{result.get('note', '没有改动')}"
    else:
        note = f"分支 {result['branch']} → PR {result['pr_url']}"
    return {"branch": result.get("branch", branch),
            "pr_url": result.get("pr_url", ""),
            "publish_note": note,
            "history": [*history, note]}

async def review_node(state: TaskState) -> dict:
    """规则审：只看 git diff，不花 token。

    拦截两类"假绿"：什么都没改、改了测试文件。
    """
    settings = get_settings()
    history = list(state.get("history", []))

    if not settings.agent_review_enabled:
        return {"review_verdict": "skipped",
                "review_note": "规则审已关闭",
                "history": [*history, "跳过规则审"]}

    workspace = state.get("workspace")
    if not workspace or state.get("status") != "passed":
        return {"review_verdict": "skipped",
                "review_note": "修复未通过，无需审核",
                "history": [*history, "跳过规则审"]}

    # git 是阻塞调用，丢线程池
    review = await asyncio.to_thread(review_workspace, Path(workspace))

    note = review.summary()
    if review.blocked:
        note += "\n本次改动被拒绝：不会推送，需要人工确认。"
        return {"review_verdict": "reject",
                "review_note": note,
                "review_files": review.changed_files,
                "status": "failed",
                "history": [*history, "规则审：拒绝"]}

    return {"review_verdict": "pass",
            "review_note": note,
            "review_files": review.changed_files,
            "history": [*history, "规则审：通过"]}


def after_fix(state:TaskState)->str:
    """修完去哪：通过了才值得审。"""
    if state.get("status") == "passed":
        return "review"
    return "summarize"


def after_review(state: TaskState) -> str:
    """审完去哪：通过且开了发布才推。"""
    settings = get_settings()
    if settings.agent_publish_enabled and state.get("review_verdict") == "pass":
        return "publish"
    return "summarize"


def build_task_graph(fix_node=None, checkpointer=None):
    builder = StateGraph(TaskState)
    builder.add_node("prepare", prepare_node)
    builder.add_node("approve", approval_node)
    builder.add_node("fix", fix_node or make_fix_node())
    builder.add_node("review", review_node)
    builder.add_node("summarize", summary_note)
    builder.add_node("publish", publish_node)

    builder.add_edge(START, "prepare")
    builder.add_conditional_edges(
        "prepare", after_prepare, {"approve": "approve", "summarize": "summarize"}
    )
    builder.add_conditional_edges(
        "approve", after_approval, {"fix": "fix", "summarize": "summarize"}
    )
    builder.add_conditional_edges(
        "fix", after_fix, {"review": "review", "summarize": "summarize"}
    )
    builder.add_conditional_edges(
        "review", after_review, {"publish": "publish", "summarize": "summarize"}
    )
    builder.add_edge("publish", "summarize")
    builder.add_edge("summarize", END)
    return builder.compile(checkpointer=checkpointer)

def run_task(
    task: str,
    repo: str | None = None,
    workspace: str | None = None,
    run_id: str = "run",
    thread_id: str | None = None,
) -> TaskState:
    """同步包装：给脚本/命令行用。

    图本身是异步的（节点要 await 异步 Agent），这里只是替调用方起一个循环。
    """
    return asyncio.run(
        arun_task(task, repo=repo, workspace=workspace, run_id=run_id, thread_id=thread_id)
    )


def resume_task(decision: dict, thread_id: str) -> TaskState:
    """同步包装：恢复一个被 interrupt 暂停的任务。"""
    return asyncio.run(aresume_task(decision, thread_id))


def run_issue(issue_url: str, run_id: str = "issue", thread_id: str | None = None) -> TaskState:
    """同步包装：从 issue 链接开始。"""
    return asyncio.run(arun_issue(issue_url, run_id=run_id, thread_id=thread_id))


# ---------- 异步入口：HTTP 层用，避免阻塞事件循环 ----------

async def arun_task(
    task: str,
    repo: str | None = None,
    workspace: str | None = None,
    run_id: str = "run",
    thread_id: str | None = None,
) -> TaskState:
    """异步跑完整生命周期。

    LangGraph 会把同步节点放进线程池执行，所以事件循环不会被阻塞；
    ContextVar（工作区）是在节点内部设置的，不受跨线程影响。

    注意：异步图必须配 AsyncSqliteSaver，用同步 saver 会直接报错。
    """
    checkpointer = await get_async_checkpointer()
    graph = build_task_graph(checkpointer=checkpointer)
    config = {"configurable": {"thread_id": thread_id or f"task-{run_id}"}}
    return await graph.ainvoke({
        "task": task, "repo": repo, "workspace": workspace, "run_id": run_id,
        "attempt": 0, "repeated": 0, "status": "pending", "history": [], "approved": None,
    }, config=config)


async def aresume_task(decision: dict, thread_id: str) -> TaskState:
    """异步恢复被 interrupt 暂停的任务。"""
    checkpointer = await get_async_checkpointer()
    graph = build_task_graph(checkpointer=checkpointer)
    config = {"configurable": {"thread_id": thread_id}}
    return await graph.ainvoke(Command(resume=decision), config=config)


async def arun_issue(issue_url: str, run_id: str = "issue", thread_id: str | None = None) -> TaskState:
    """异步版 issue 入口。

    get_issue 走的是同步 urllib，用 to_thread 包一层，别堵事件循环。
    """
    import asyncio

    repo, number = github.parse_issue_url(issue_url)
    issue = await asyncio.to_thread(github.get_issue, repo, number)

    title = str(issue.get("title", "")).strip()
    body = str(issue.get("body") or "").strip()
    task = f"{title}\n\n{body[:4000]}"

    return await arun_task(
        task,
        repo=f"https://github.com/{repo.full}",
        run_id=run_id,
        thread_id=thread_id,
    )


