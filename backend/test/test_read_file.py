"""read_file 的路径边界与截断行为测试（不联网）。

read_file 现在是 @tool 装饰过的 StructuredTool，调用方式为 .invoke({...})，
参数名与模型看到的 schema 一致——这本身也是一层验证。
"""

import os

import pytest

from backend.app.agent import workspace as workspace_mod
from backend.tools import files as files_mod
from backend.tools.files import read_file


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    """造一个临时工作区，并让工具只认它。"""
    root = tmp_path / "ws"
    (root / "sub").mkdir(parents=True)
    (root / "sub" / "a.py").write_text("l1\nl2\nl3\nl4\nl5\n", encoding="utf-8")
    (root / ".env").write_text("CODEPILOT_LLM_API_KEY=sk-secret", encoding="utf-8")
    (root / "big.txt").write_text("x" * 500, encoding="utf-8")
    (root / "bin.dat").write_bytes(b"abc\x00def")

    outside = tmp_path / "outside.txt"
    outside.write_text("outside", encoding="utf-8")

    class FakeSettings:
        agent_workspace_root = root
        agent_tool_max_read_bytes = 200
        agent_tool_max_read_lines = 2

    # 工具的工作区来自 current_workspace()，所以这里要打在它读配置的那一层；
    # files_mod 的 get_settings 仍然用于读取大小/行数上限，两个都要给。
    monkeypatch.setattr(workspace_mod, "get_settings", lambda: FakeSettings())
    monkeypatch.setattr(files_mod, "get_settings", lambda: FakeSettings())
    return root, outside


def test_tool_schema_exposes_parameter_descriptions() -> None:
    """@tool(parse_docstring=True) 应把 Args 段落变成模型可见的参数说明。"""
    fields = read_file.args_schema.model_fields

    assert fields["path"].description
    assert fields["start_line"].description
    assert fields["end_line"].description


def test_reads_file_with_line_numbers(workspace) -> None:
    text = read_file.invoke({"path": "sub/a.py", "start_line": 2, "end_line": 3})

    assert "2 | l2" in text
    assert "3 | l3" in text
    assert "l1" not in text


def test_rejects_parent_escape(workspace) -> None:
    assert read_file.invoke({"path": "../outside.txt"}).startswith("ERROR")


def test_rejects_absolute_path_outside(workspace) -> None:
    root, outside = workspace
    assert read_file.invoke({"path": str(outside)}).startswith("ERROR")


def test_rejects_env_file(workspace) -> None:
    assert read_file.invoke({"path": ".env"}).startswith("ERROR")


def test_rejects_binary_file(workspace) -> None:
    assert read_file.invoke({"path": "bin.dat"}).startswith("ERROR")


def test_truncates_by_lines_and_reports_remaining(workspace) -> None:
    text = read_file.invoke({"path": "sub/a.py"})

    assert "已截断" in text
    assert "start_line=3" in text


def test_truncates_by_bytes(workspace) -> None:
    text = read_file.invoke({"path": "big.txt"})

    assert "超过单次上限" in text


def test_rejects_out_of_range_start(workspace) -> None:
    assert read_file.invoke({"path": "sub/a.py", "start_line": 99}).startswith("ERROR")


def test_symlink_escape_is_rejected(workspace) -> None:
    root, outside = workspace
    link = root / "escape.txt"
    try:
        os.symlink(outside, link)
    except OSError:
        pytest.skip("当前环境无创建符号链接的权限")

    assert read_file.invoke({"path": "escape.txt"}).startswith("ERROR")
