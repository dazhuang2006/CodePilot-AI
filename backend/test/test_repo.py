"""GitHub 仓库地址解析与克隆（不联网）。"""

import pytest
from pydantic import SecretStr

from backend.app.agent.integrations import github as github_mod
from backend.app.agent.integrations.github import GitHubError, Repo, clone, parse_url


@pytest.mark.parametrize(
    ("url", "owner", "name"),
    [
        ("https://github.com/pallets/itsdangerous", "pallets", "itsdangerous"),
        ("https://github.com/pallets/itsdangerous.git", "pallets", "itsdangerous"),
        ("https://github.com/pallets/itsdangerous/", "pallets", "itsdangerous"),
        ("git@github.com:pallets/itsdangerous.git", "pallets", "itsdangerous"),
    ],
)
def test_parse_url_accepts_common_forms(url, owner, name) -> None:
    repo = parse_url(url)

    assert repo.owner == owner
    assert repo.name == name


def test_parse_url_always_canonicalizes_to_https() -> None:
    """输入可以是 ssh，但真正克隆用的地址必须是 https。"""
    repo = parse_url("git@github.com:pallets/itsdangerous.git")

    assert repo.full == "pallets/itsdangerous"
    assert repo.https == "https://github.com/pallets/itsdangerous.git"


def test_parse_url_strips_query_and_fragment() -> None:
    repo = parse_url("https://github.com/pallets/itsdangerous?tab=readme#install")

    assert repo.full == "pallets/itsdangerous"


@pytest.mark.parametrize(
    "url",
    [
        "https://gitlab.com/pallets/itsdangerous",   # 非 github
        "https://github.com/pallets",                # 缺 repo
        "https://github.com/a/b/c",                  # 多余层级
        "https://github.com/../../etc/passwd",       # 路径穿越
        "file:///C:/Windows",                        # 本地文件
        "",                                          # 空
    ],
)
def test_parse_url_rejects_bad_input(url) -> None:
    with pytest.raises(GitHubError):
        parse_url(url)


def test_clone_uses_shallow_checkout(tmp_path, monkeypatch) -> None:
    calls: dict[str, list[str]] = {}

    class Completed:
        returncode = 0
        stdout = "Cloning into 'demo'..."
        stderr = ""

    def fake_run(command, **kwargs):
        calls["command"] = command
        return Completed()

    monkeypatch.setattr(github_mod.subprocess, "run", fake_run)

    dest = tmp_path / "demo"
    result = clone(Repo("owner", "demo"), dest)

    assert result == dest
    assert "--depth" in calls["command"]
    assert calls["command"][-1] == str(dest)      # 目标目录是最后一个参数


def test_clone_failure_reports_git_stderr(tmp_path, monkeypatch) -> None:
    class Completed:
        returncode = 128
        stdout = ""
        stderr = "fatal: repository 'https://github.com/owner/nope.git/' not found"

    monkeypatch.setattr(github_mod.subprocess, "run", lambda *a, **k: Completed())

    with pytest.raises(GitHubError) as exc:
        clone(Repo("owner", "nope"), tmp_path / "nope")

    assert "not found" in str(exc.value)


def test_auth_url_requires_token(monkeypatch) -> None:
    class FakeSettings:
        github_token = None

    monkeypatch.setattr(github_mod, "get_settings", lambda: FakeSettings())

    with pytest.raises(GitHubError):
        github_mod._auth_url(Repo("owner", "repo"))


def test_auth_url_unwraps_secret_str(monkeypatch) -> None:
    """SecretStr 直接拼进 URL 会变成 **********，必须 get_secret_value()。"""

    class FakeSettings:
        github_token = SecretStr("ghp_testtoken")

    monkeypatch.setattr(github_mod, "get_settings", lambda: FakeSettings())

    url = github_mod._auth_url(Repo("owner", "repo"))

    assert "ghp_testtoken" in url
    assert "**********" not in url
