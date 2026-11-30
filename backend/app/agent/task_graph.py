import subprocess
from pathlib import Path
from typing import TypedDict

from langgraph.graph import END, START, StateGraph

from backend.app.agent import github
from backend.app.agent.fix_loop import build_fix_graph
from backend.app.agent.workspace import use_workspace
from backend.app.core.settings import get_settings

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

    return {"workspace": str(dest), "base_commit": _git(dest, "rev-parse", "--short", "HEAD"),
            "status": "pending", "history": [*history, f"已准备仓库 {repo.full}"]}
def make_fix_node():
    """把修复子图包成一个节点，并在目标工作区里执行。"""
    fix_graph = build_fix_graph()

    def fix_node(state: TaskState) -> dict:
        workspace = state.get("workspace")
        if not workspace:
            return {"status": "failed", "fix_summary": "没有工作区，无法修复"}
        with use_workspace(workspace):
            return fix_graph.invoke(state)

    return fix_node


def summary_note(state:TaskState)->str:
    status = state.get("status", "pending")
    workspace = state.get("workspace", "")
    attempts = state.get("attempt", 0)
    fix_summary = state.get("fix_summary", "")
    name = Path(workspace).name if workspace else "工作区"

    if status == "passed":
        head = f"已在 {name} 修复（尝试 {attempts} 次）"
    elif attempts:
        head = f"未能修复 {name}（尝试 {attempts} 次）"
    else:
        head = f"{name} 任务未完成"
    diff = _git(Path(workspace), "diff", "--stat") if workspace else ""
    #把头部说明、本次修复摘要放进列表，后面追加内容，最后统一拼接
    parts = [head, fix_summary]
    if diff:
        #如果有改动，添加摘要
        parts.append("改动统计：\n" + diff)
    if state.get("base_commit"):
        parts.append(f"回滚点：git checkout -- .（基线 {state['base_commit']}）")

    return {"summary": "\n\n".join(p for p in parts if p)}

#条件边
def after_prepare(state: TaskState) -> str:
    return "summarize" if state.get("status") == "failed" else "fix"

def build_task_graph(fix_node=None):
    builder = StateGraph(TaskState)
    builder.add_node("prepare", prepare_node)
    builder.add_node("fix", fix_node or make_fix_node())
    builder.add_node("summarize", summary_note)

    builder.add_edge(START, "prepare")
    builder.add_conditional_edges("prepare", after_prepare, {"fix": "fix", "summarize": "summarize"})
    builder.add_edge("fix", "summarize")
    builder.add_edge("summarize", END)
    return builder.compile()

def run_task(task: str, repo: str | None = None, workspace: str | None = None,
             run_id: str = "run") -> TaskState:
    """对外入口：跑完整生命周期。"""
    graph = build_task_graph()
    return graph.invoke({
        "task": task, "repo": repo, "workspace": workspace, "run_id": run_id,
        "attempt": 0, "repeated": 0, "status": "pending", "history": [],
    })

