"""文件编辑工具：让 Agent 真正改代码。

三条约束，都不是靠提示词：
1. 路径同样受工作区与敏感规则约束（.env 这类文件连写都禁止）。
2. 只做「唯一匹配替换」：old_string 必须恰好出现一次。出现 0 次说明片段错了，
   出现多次说明片段不够独特，两者都拒绝——这比按行号改更抗漂移。
3. 原子写入：先写同目录临时文件再 os.replace，中途失败不会留下半截文件。
"""

import os
import tempfile
from pathlib import Path

from langchain_core.tools import tool

from backend.tools.files import ToolPermissionError, resolve_workspace_path

_MAX_CONTEXT_LINES = 4
_MAX_CONTEXT_CHARS = 800


def _write_atomic(path: Path, text: str) -> None:
    fd, tmp_name = tempfile.mkstemp(dir=str(path.parent), suffix=".tmp")
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as handle:
            handle.write(text)
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def _read_exact(path: Path) -> str:
    """newline='' 保留原始换行符，避免把 CRLF 文件悄悄改成 LF。"""
    with path.open("r", encoding="utf-8", newline="") as handle:
        return handle.read()


@tool(parse_docstring=True)
def replace_in_file(path: str, old_string: str, new_string: str) -> str:
    """把文件中唯一出现的一处 old_string 替换成 new_string。

    Args:
        path: 相对工作区根的路径。
        old_string: 要被替换的原文，必须和文件里的内容逐字符一致（含缩进）。
        new_string: 替换后的内容。
    """
    try:
        target = resolve_workspace_path(path)
    except ToolPermissionError as exc:
        return f"ERROR: {exc}"

    if not target.is_file():
        return f"ERROR: 文件不存在: {path}"

    try:
        original = _read_exact(target)
    except (OSError, UnicodeDecodeError) as exc:
        return f"ERROR: 读取失败: {exc}"

    occurrences = original.count(old_string)
    if occurrences == 0:
        return f"ERROR: 在 {path} 中找不到待替换的原文（缩进、空行必须完全一致）"
    if occurrences > 1:
        return f"ERROR: 待替换的原文在 {path} 中出现 {occurrences} 次，请提供更长的唯一片段"

    updated = original.replace(old_string, new_string, 1)
    try:
        _write_atomic(target, updated)
    except OSError as exc:
        return f"ERROR: 写入失败: {exc}"

    line_no = original.count("\n", 0, original.index(old_string)) + 1
    lines = updated.splitlines()
    start = max(0, line_no - 2)
    end = min(len(lines), line_no + _MAX_CONTEXT_LINES - 2)
    context = "\n".join(f"{i + 1:>5} | {lines[i]}" for i in range(start, end))

    return f"已修改 {path}（第 {line_no} 行附近）：\n{context[:_MAX_CONTEXT_CHARS]}"
