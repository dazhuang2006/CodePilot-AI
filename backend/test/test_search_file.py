"""list_dir / search_code 的边界与过滤行为测试（不联网）。"""

import pytest

from backend.app.agent import workspace as workspace_mod
from backend.tools import files as files_mod
from backend.tools import search as search_mod
from backend.tools.search import list_dir, search_code


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    root = tmp_path / "ws"
    (root / "pkg").mkdir(parents=True)
    (root / "pkg" / "a.py").write_text("def foo():\n    pass\n# TODO: 修一下\n", encoding="utf-8")
    (root / "pkg" / "b.md").write_text("TODO 文档\n", encoding="utf-8")
    (root / ".git").mkdir()
    (root / ".git" / "c.py").write_text("TODO git 里\n", encoding="utf-8")
    (root / ".env").write_text("TODO secret\n", encoding="utf-8")
    (root / "bin.dat").write_bytes(b"TODO\x00binary")

    class FakeSettings:
        agent_workspace_root = root
        agent_tool_max_list_entries = 3
        agent_tool_max_search_results = 10

    # 工作区来自 current_workspace()；files_mod / search_mod 的 get_settings
    # 仍然用于读取条目数与结果数上限。
    monkeypatch.setattr(workspace_mod, "get_settings", lambda: FakeSettings())
    monkeypatch.setattr(files_mod, "get_settings", lambda: FakeSettings())
    monkeypatch.setattr(search_mod, "get_settings", lambda: FakeSettings())
    return root


def test_list_dir_shows_children_and_hides_noise(workspace) -> None:
    text = list_dir.invoke({"path": "."})

    assert "pkg/" in text
    assert ".env" not in text
    assert ".git" not in text


def test_list_dir_respects_limit(workspace) -> None:
    (workspace / "a.txt").write_text("x", encoding="utf-8")
    (workspace / "b.txt").write_text("x", encoding="utf-8")
    (workspace / "c.txt").write_text("x", encoding="utf-8")

    text = list_dir.invoke({"path": "."})

    assert "仅显示前 3 项" in text


def test_list_dir_rejects_escape(workspace) -> None:
    assert list_dir.invoke({"path": ".."}).startswith("ERROR")


def test_list_dir_rejects_file(workspace) -> None:
    assert list_dir.invoke({"path": "pkg/a.py"}).startswith("ERROR")


def test_search_finds_matches_and_skips_noise(workspace) -> None:
    text = search_code.invoke({"pattern": "TODO"})

    assert "pkg/a.py:3" in text
    assert "pkg/b.md:1" in text
    assert ".env" not in text
    assert ".git" not in text
    assert "bin.dat" not in text


def test_search_respects_glob(workspace) -> None:
    text = search_code.invoke({"pattern": "TODO", "glob": "**/*.py"})

    assert "pkg/a.py" in text
    assert "pkg/b.md" not in text


def test_search_rejects_invalid_regex(workspace) -> None:
    assert search_code.invoke({"pattern": "("}).startswith("ERROR")


def test_search_reports_no_match(workspace) -> None:
    assert search_code.invoke({"pattern": "不存在的词"}).startswith("未找到匹配")