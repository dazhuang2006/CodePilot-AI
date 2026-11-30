from dataclasses import dataclass
import re
import subprocess
from pathlib import Path
import json
import urllib.error
import urllib.request


from backend.app.core.settings import get_settings

API = "https://api.github.com"

# 报错里可能带凭据：x-access-token:xxx@ 或裸 token
_SECRET_RE = re.compile(
    r"x-access-token:[^@\s]+@|gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}"
)


def scrub(text: str) -> str:
    """把文本里的 token / 凭据替换掉，避免进日志、进摘要、进对话。"""
    return _SECRET_RE.sub("***", text)


class GitHubError(RuntimeError):
    """GitHub 相关操作的统一异常。"""


@dataclass
class Repo:
    owner: str
    name: str
    @property
    def full(self)->str:
        return f'{self.owner}/{self.name}'
    @property
    def https(self)->str:
        return f'https://github.com/{self.full}.git'

def parse_url(url: str) -> Repo:
    """把各种写法的仓库地址拆成 owner / name。
    支持:
        https://github.com/owner/repo
        https://github.com/owner/repo.git
        git@github.com:owner/repo.git
    """
    u = url.strip().rstrip("/")
    if u.startswith("git@"):
        # git@github.com:owner/repo.git
        host_part, _, path = u.partition(":")
        if host_part != "git@github.com":
            raise GitHubError(f"看不懂的仓库地址: {url}，支持：https://github.com/owner/repo,"
                              f"https://github.com/owner/repo.git,"
                              f"git@github.com:owner/repo.git")
    else:
        # http/https 链接，先切掉query、hash
        u = u.split("#", 1)[0]
        u = u.split("?", 1)[0]
        if "github.com/" not in u:
            raise GitHubError(f"看不懂的仓库地址: {url}，支持：https://github.com/owner/repo,"
                              f"https://github.com/owner/repo.git,"
                              f"git@github.com:owner/repo.git")
        path = u.split("github.com/", 1)[1]

    # 移除 .git 后缀
    if path.endswith(".git"):
        path = path[:-4]

    # 只能有一层 owner/repo，不能多个斜杠
    parts = path.split("/")
    if len(parts) != 2:
        raise GitHubError(f"看不懂的仓库地址: {url}，支持：https://github.com/owner/repo,"
                          f"https://github.com/owner/repo.git,"
                          f"git@github.com:owner/repo.git")
    owner, name = parts
    if not owner or not name:
        raise GitHubError(f"看不懂的仓库地址: {url}，支持：https://github.com/owner/repo,"
                          f"https://github.com/owner/repo.git,"
                          f"git@github.com:owner/repo.git")
    return Repo(owner, name)



def clone(repo: Repo, dest: Path) -> Path:
    """把仓库克隆到 dest。"""
    #创建目录
    dest.parent.mkdir(parents=True, exist_ok=True)
    #获取最新一次提交
    r = subprocess.run(
        ["git", "clone", "--depth", "1", "--no-recurse-submodules", repo.https, str(dest)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=get_settings().agent_clone_timeout_seconds,
    )
    if r.returncode != 0:
        # git 的报错都在 stderr，原文丢给上层

        #stderr stdout获取git报错信息
        raise GitHubError((r.stderr or r.stdout).strip())

    return dest
def _git(args: list[str], cwd: Path) -> str:
    """跑一条 git 命令，失败就抛 GitHubError。"""
    r = subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if r.returncode != 0:
        raise GitHubError(f"git {' '.join(args[:2])} 失败:\n{scrub((r.stderr or r.stdout).strip())}")
    return r.stdout.strip()


def create_branch(repo_dir: Path, branch: str) -> str:
    """在当前提交上开一个新分支并切过去。"""
    _git(["checkout", "-b", branch], repo_dir)
    return branch


def commit_all(repo_dir: Path, message: str) -> bool:
    """把所有改动提交。没有改动返回 False。"""
    _git(["add", "-A"], repo_dir)

    #没有改动禁止提交
    if not _git(["status", "--porcelain"], repo_dir):
        return False

    # 用 -c 临时指定提交者身份，不依赖全局 git config
    _git(
        ["-c", "user.name=CodePilot",
         "-c", "user.email=codepilot@local",
         "commit", "-m", message],
        repo_dir,
    )
    return True


def show_commit(repo_dir: Path) -> str:
    """显示最后一次提交改了哪些文件。"""
    return _git(["show", "--stat", "--oneline", "HEAD"], repo_dir)


def diff_stat(repo_dir: Path) -> str:
    """显示工作区里还没提交的改动统计。"""
    return _git(["diff", "--stat"], repo_dir)


def full_diff(repo_dir: Path, limit: int = 8000) -> str:
    """未提交的完整改动，且**不改变仓库状态**。

    以前的实现先 `git add -A` 再 `git diff --cached`，好处是新增文件能进 diff，
    代价是一次"查看"把改动变成了暂存态——下游 commit 容易连带提交不相关的东西。
    现在拆成三段只读查询：已暂存、未暂存、未跟踪（未跟踪只列文件名，不伪造 diff）。
    """
    parts: list[str] = []

    staged = _git(["diff", "--cached"], repo_dir)
    if staged:
        parts.append(staged)

    unstaged = _git(["diff"], repo_dir)
    if unstaged:
        parts.append(unstaged)

    untracked = _git(["ls-files", "--others", "--exclude-standard"], repo_dir)
    if untracked:
        parts.append("未跟踪的新文件（尚未加入版本控制）:\n" + untracked)

    out = "\n".join(parts).strip()
    if len(out) > limit:
        return out[:limit] + f"\n...（已截断，完整 {len(out)} 字符）"
    return out




def _auth_url(repo: Repo) -> str:
    """带 token 的推送地址。只在命令里用，不写进 .git/config。"""
    settings=get_settings()
    token = settings.github_token
    if not settings.github_token:
        raise GitHubError("缺少 GITHUB_TOKEN")
    return f"https://x-access-token:{token.get_secret_value()}@github.com/{repo.full}.git"


def push(repo_dir: Path, repo: Repo, branch: str) -> None:
    _git(["push", _auth_url(repo), f"{branch}:{branch}"], repo_dir)


def _api(method: str, path: str, body: dict | None = None) -> dict:
    settings=get_settings()
    token = settings.github_token
    if token is None:
        raise GitHubError("缺少 github_token")

    req = urllib.request.Request(
        API + path,
        method=method,
        data=json.dumps(body).encode() if body else None,
        headers={"Authorization": f"Bearer {token.get_secret_value()}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "Content-Type": "application/json",
            "User-Agent": "CodePilot",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read().decode() or "{}")
    except urllib.error.HTTPError as e:
        detail = e.read().decode(errors="replace")
        raise GitHubError(f"GitHub API {e.code} {path}\n{detail[:400]}")


def default_branch(repo: Repo) -> str:
    return _api("GET", f"/repos/{repo.full}")["default_branch"]


def create_pr(repo: Repo, head: str, base: str, title: str, body: str) -> str:
    pr = _api("POST", f"/repos/{repo.full}/pulls",
              {"title": title, "head": head, "base": base, "body": body})
    return pr["html_url"]

def parse_issue_url(url: str) -> tuple[Repo, int]:
     """从 issue 链接里拆出仓库和编号。

    https://github.com/owner/repo/issues/3 → (Repo, 3)
    """
     u = url.strip().rstrip("/")
     if"/issues/" not in u:
         raise GitHubError(f"不是issues链接:{url}")
     left,_,num=u.rpartition("/issues/")
     if not num.isdigit():
         raise GitHubError(f"编号错误{num}")
     return parse_url(left), int(num)

def get_issue(repo: Repo, number: int) -> dict:
    """读一个 issue 的标题和正文。"""
    data = _api("GET", f"/repos/{repo.full}/issues/{number}")

    # GitHub 的 issue 和 PR 共用编号，PR 也会从这个接口返回
    if "pull_request" in data:
        raise GitHubError(
            f"#{number} 是一个 Pull Request，不是 issue。\n"
            f"去 {repo.full}/issues 页面确认真正的 issue 编号。"
        )
    if data.get("state") == "closed":
        raise GitHubError(f"#{number} 已经关闭了，换一个")

    return data
