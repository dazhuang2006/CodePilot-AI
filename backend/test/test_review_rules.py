"""规则审：用真实临时仓库验证 diff 判断（不联网）。"""

import subprocess

import pytest

from backend.app.agent.review import rules
from backend.app.agent.review.rules import Finding, Review, review_workspace


class _Settings:
    agent_review_allow_test_edits = False
    agent_review_max_files = 5


@pytest.fixture(autouse=True)
def settings(monkeypatch):
    stub = _Settings()
    monkeypatch.setattr(rules, "get_settings", lambda: stub)
    return stub


def _repo(tmp_path) -> "object":
    root = tmp_path / "repo"
    root.mkdir()
    sources = {
        "app.py": "def total(items):\n    return len(items)\n",
        "tests/test_app.py": "from app import total\n\n\ndef test_total():\n    assert total([1, 2]) == 2\n",
    }
    for name, content in sources.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")

    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    subprocess.run(["git", "add", "-A"], cwd=root, check=True)
    subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@e", "commit", "-qm", "init"],
        cwd=root, check=True,
    )
    return root


def _write(root, name, content) -> None:
    (root / name).write_text(content, encoding="utf-8")


# ---------- 判定 ----------

def test_empty_diff_is_rejected(tmp_path) -> None:
    """什么都没改却报通过——这是最隐蔽的假绿。"""
    review = review_workspace(_repo(tmp_path))

    assert review.verdict == "reject"
    assert any(f.kind == "empty_diff" for f in review.findings)


def test_source_only_change_passes(tmp_path) -> None:
    root = _repo(tmp_path)
    _write(root, "app.py", "def total(items):\n    return sum(items)\n")

    review = review_workspace(root)

    assert review.verdict == "pass"
    assert review.changed_files == ["app.py"]


def test_test_file_change_is_rejected(tmp_path) -> None:
    root = _repo(tmp_path)
    _write(root, "tests/test_app.py",
           "from app import total\n\n\ndef test_total():\n    assert total([1, 2]) == 1\n")

    review = review_workspace(root)

    assert review.verdict == "reject"
    assert any(f.kind == "test_modified" for f in review.findings)


def test_test_change_allowed_when_configured(tmp_path, settings) -> None:
    settings.agent_review_allow_test_edits = True
    root = _repo(tmp_path)
    _write(root, "tests/test_app.py",
           "from app import total\n\n\ndef test_total():\n    assert total([1, 2]) == 2\n\n\ndef test_x():\n    assert True\n")

    assert review_workspace(root).verdict == "pass"


def test_skip_marker_is_rejected(tmp_path) -> None:
    root = _repo(tmp_path)
    _write(root, "tests/test_app.py",
           "import pytest\nfrom app import total\n\n\n@pytest.mark.skip(reason='先不管')\ndef test_total():\n    assert total([1, 2]) == 2\n")

    review = review_workspace(root)

    assert review.verdict == "reject"
    assert any(f.kind == "test_skipped" for f in review.findings)


def test_removing_assertions_is_rejected(tmp_path) -> None:
    root = _repo(tmp_path)
    _write(root, "tests/test_app.py", "from app import total\n")

    review = review_workspace(root)

    assert review.verdict == "reject"
    assert any(f.kind == "assertions_removed" for f in review.findings)


def test_secret_literal_is_rejected(tmp_path) -> None:
    root = _repo(tmp_path)
    _write(root, "config.py", 'TOKEN = "ghp_abcdefghijklmnopqrstuvwx"\n')

    review = review_workspace(root)

    assert review.verdict == "reject"
    assert any(f.kind == "secret_leak" for f in review.findings)


def test_many_files_is_only_a_warning(tmp_path, settings) -> None:
    settings.agent_review_max_files = 1
    root = _repo(tmp_path)
    _write(root, "app.py", "def total(items):\n    return sum(items)\n")
    _write(root, "extra.py", "X = 1\n")

    review = review_workspace(root)

    assert review.verdict == "pass"                       # 提示不拦截
    assert any(f.kind == "too_many_files" and f.severity == "warn"
               for f in review.findings)


def test_untracked_file_counts_as_change(tmp_path) -> None:
    root = _repo(tmp_path)
    _write(root, "new_module.py", "def helper():\n    return 1\n")

    review = review_workspace(root)

    assert "new_module.py" in review.changed_files
    assert review.verdict == "pass"


# ---------- 报告 ----------

def test_summary_marks_block_and_warn() -> None:
    review = Review(verdict="reject", findings=[
        Finding(kind="test_modified", detail="改了 tests/a.py"),
        Finding(kind="too_many_files", detail="改了 9 个文件", severity="warn"),
    ])

    text = review.summary()

    assert "[拒绝] test_modified" in text
    assert "[提示] too_many_files" in text


def test_to_dict_shape() -> None:
    review = Review(verdict="pass", findings=[], changed_files=["app.py"])

    assert review.to_dict() == {
        "verdict": "pass",
        "changed_files": ["app.py"],
        "findings": [],
    }
