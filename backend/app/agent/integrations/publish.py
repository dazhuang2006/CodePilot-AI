import logging
from pathlib import Path

from backend.app.agent.integrations import github

logger=logging.getLogger(__name__)

def remote_repo(repo_dir:Path)-> github.Repo:
    """从 origin 远端解析仓库"""
    url = github._git(["remote", "get-url", "origin"], repo_dir).strip()
    if not url:
        raise ValueError("这个仓库没有 origin 远端，无法发布")
    return github.parse_url(url)

def publish(repo_dir:Path,branch: str, title: str, body: str)->None:
    """建分支 → 提交 → 推送 → 开 PR。

        返回 {"branch": ..., "pr_url": ..., "base": ...}；
        没有改动时 pr_url 为空，并带 note 说明。
        """

    repo = remote_repo(repo_dir)
    base= github.default_branch(repo)
    github.create_branch(repo_dir, branch)
    if not github.commit_all(repo_dir, title):
        return {"branch": branch, "base": base, "pr_url": "", "note": "没有需要提交的改动"}
    github.push(repo_dir, repo, branch)
    pr_url= github.create_pr(repo, head=branch, base=base, title=title, body=body)
    return {"branch": branch, "base": base, "pr_url": pr_url}