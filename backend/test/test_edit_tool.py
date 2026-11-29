"""replace_in_file 的唯一匹配、敏感文件与原子写入（不联网）。"""

import pytest

from backend.app.agent import workspace as workspace_mod
from backend.tools import files as files_mod
from backend.tools.edit import replace_in_file


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    root = tmp_path / "ws"
    root.mkdir()
    (root / "a.py").write_text("def f():\n    return 1\n", encoding="utf-8")
    (root / "dup.py").write_text("x = 1\nx = 1\n", encoding="utf-8")
    (root / ".env").write_text("SECRET=1\n", encoding="utf-8")

    class FakeSettings:
        agent_workspace_root = root

    monkeypatch.setattr(workspace_mod, "get_settings", lambda: FakeSettings())
    monkeypatch.setattr(files_mod, "get_settings", lambda: FakeSettings())
    return root


def test_replaces_single_occurrence(workspace) -> None:
    result = replace_in_file.invoke(
        {"path": "a.py", "old_string": "return 1", "new_string": "return 2"}
    )

    assert "已修改 a.py" in result
    assert (workspace / "a.py").read_text(encoding="utf-8") == "def f():\n    return 2\n"
    assert "return 2" in result          # 返回上下文，模型能看到改成了什么


def test_rejects_when_not_found(workspace) -> None:
    result = replace_in_file.invoke(
        {"path": "a.py", "old_string": "return 99", "new_string": "return 2"}
    )

    assert result.startswith("ERROR: 在 a.py 中找不到")


def test_rejects_ambiguous_match(workspace) -> None:
    result = replace_in_file.invoke(
        {"path": "dup.py", "old_string": "x = 1", "new_string": "x = 2"}
    )

    assert "出现 2 次" in result
    assert (workspace / "dup.py").read_text(encoding="utf-8").count("x = 1") == 2


def test_rejects_sensitive_file(workspace) -> None:
    result = replace_in_file.invoke(
        {"path": ".env", "old_string": "SECRET=1", "new_string": "SECRET=2"}
    )

    assert result.startswith("ERROR: 拒绝访问")
    assert (workspace / ".env").read_text(encoding="utf-8") == "SECRET=1\n"


def test_rejects_path_escape(workspace) -> None:
    assert replace_in_file.invoke(
        {"path": "../outside.py", "old_string": "a", "new_string": "b"}
    ).startswith("ERROR")


def test_preserves_crlf(workspace) -> None:
    target = workspace / "crlf.py"
    target.write_bytes(b"line1\r\nline2\r\n")

    replace_in_file.invoke({"path": "crlf.py", "old_string": "line2", "new_string": "LINE2"})

    assert target.read_bytes() == b"line1\r\nLINE2\r\n"
