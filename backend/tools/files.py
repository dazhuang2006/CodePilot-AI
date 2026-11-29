import fnmatch
import logging
import re
from pathlib import Path

from langchain_core.tools import tool

from backend.app.agent.workspace import current_workspace
from backend.app.core.settings import get_settings

logger=logging.getLogger(__name__)

#大文件索引
_STRUCTURE_RE = re.compile(r"^\s*(?:async\s+def|def|class)\s+\w+|^(?:from\s+\S+\s+import|import\s+\S+)")

# 超过这个大小就不整篇读入（行数统计会退化为"按截断内容估算"）
_MAX_FULL_READ_BYTES = 2 * 1024 * 1024

# 匹配文件名，大小写不敏感
_SENSITIVE_PATTERNS = (".env", ".env.*", "*.pem", "*.key", "*.pfx", "id_rsa*", "credentials*")
# 匹配路径中的目录名
_DENY_DIRS = (".git",)

MAX_LINE_WIDTH = 6  # 行号列宽


class ToolPermissionError(RuntimeError):
    """工具因安全策略拒绝执行。"""

def is_sensitive(relative: Path) -> bool:
    #有问题返回true
    if any(part in _DENY_DIRS for part in relative.parts):
        return True
    #文件是否敏感
    name = relative.name.lower()
    return any(fnmatch.fnmatchcase(name, pattern) for pattern in _SENSITIVE_PATTERNS)

def resolve_workspace_path(raw:str)->Path:
    settings=get_settings()
    #拿到工作路径
    root=current_workspace()
    candidate=Path(raw)
    #拿到绝对路径
    resolved=(candidate if candidate.is_absolute() else root / candidate).resolve()

    try:
        #如果candidate的确在root里面
        relative=resolved.relative_to(root)
    except ValueError:
        raise ToolPermissionError(f"拒绝访问：{raw} 超出工作区范围 {root}")from None
    if is_sensitive(relative):
        raise ToolPermissionError(f"拒绝访问，{relative}是敏感文件或目录")
    return resolved
@tool(parse_docstring=True)
def read_file(path:str,start_line:int =1,end_line: int | None = None):
    """读取工作区内的文本文件，返回带行号的内容。

    Args:
        path: 相对工作区根的路径，例如 "backend/app/main.py"。
        start_line: 起始行号，从 1 开始。
        end_line: 结束行号（含）。省略时读到上限为止。
    """
    settings=get_settings()
    try:
        resolved = resolve_workspace_path(path)
    except ToolPermissionError as exc:
        logger.warning("read_file 拒绝: %s", exc)
        return f"ERROR: {exc}"

    if not resolved.exists():
        return f"ERROR: 文件不存在: {path}"
    if not resolved.is_file():
        return f"ERROR: 不是文件: {path}"
    if start_line < 1:
        return "ERROR: start_line 必须 >= 1"
    if end_line is not None and end_line < start_line:
        return f"ERROR: end_line({end_line}) 不能小于 start_line({start_line})"

    limit_bytes=settings.agent_tool_max_read_bytes
    max_lines=settings.agent_tool_max_read_lines
    #读取这个文件有多大
    total_bytes=resolved.stat().st_size
    truncated_bytes=total_bytes > limit_bytes

    try:
        #以二进制打开文件
        with resolved.open("rb") as handle:
            raw = handle.read(limit_bytes)
    except OSError as exc:
        return f"ERROR: 读取失败: {exc}"
    #二进制文件不支持，\x00一般只出现在二进制文件
    if b"\x00" in raw[:2048]:
        return f"ERROR: 二进制文件，无法按文本读取: {path}"

    # 行数必须基于完整内容：只读前 limit_bytes 会让 total_lines 偏小，
    # 概览阈值判断就失效了（大文件永远触发不了概览）。
    # 2MB 以内整体读入；更大的文件退回截断内容，只保证能读，不保证行数准确。
    if total_bytes <= _MAX_FULL_READ_BYTES:
        try:
            lines = resolved.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError as exc:
            return f"ERROR: 读取失败: {exc}"
    else:
        lines = raw.decode("utf-8", errors="replace").splitlines()
    total_lines = len(lines)
    #起读位置大于总行数
    if start_line > total_lines:
        return f"ERROR: start_line({start_line}) 超出文件行数({total_lines})"

    stop = total_lines if end_line is None else min(end_line, total_lines)
    selected = lines[start_line - 1: stop]

    # 大文件且没指定范围：先给结构索引，避免整篇进上下文
    threshold = settings.agent_tool_outline_threshold_lines
    #用户没有设定截至，开始行在第一行，行数超过阈值
    if end_line is None and start_line == 1 and total_lines > threshold:
        outline = _structure_outline(lines)
        header = (
            f"文件 {path} 共 {total_lines} 行，超过 {threshold} 行的概览阈值。\n"
            f"下面只列出 import 与 def/class 定义（共 {len(outline.splitlines())} 条）：\n"
        )
        footer = (
            f"\n\n[提示] 需要具体实现时，用 start_line/end_line 读取，"
            f"或先用 search_code 定位再读。"
        )
        body = outline[:get_settings()._MAX_OUTLINE_CHARS]
        return header + body + footer

    truncated_lines = len(selected) > max_lines
    selected = selected[:max_lines]
    #计算行号对齐宽度
    width = max(MAX_LINE_WIDTH, len(str(start_line + len(selected) - 1)))
    #给输出加上行号
    numbered = "\n".join(
        f"{start_line + offset:>{width}} | {text}" for offset, text in enumerate(selected)
    )

    notes: list[str] = []
    if truncated_lines:
        notes.append(
            f"已截断：本次最多返回 {max_lines} 行，本段还剩 {len(lines[start_line - 1: stop]) - max_lines} 行未显示，"
            f"请用 start_line={start_line + max_lines} 继续读取"
        )
    if truncated_bytes:
        notes.append(
            f"文件共 {total_bytes} 字节，超过单次上限 {limit_bytes} 字节，后面内容未读取"
        )
    if notes:
        numbered += "\n\n[提示] " + "；".join(notes)

    return numbered


def _structure_outline(lines: list[str]) -> str:
    """抽出 import 与 def/class 定义行，作为大文件的结构索引。"""
    entries = []
    for number, line in enumerate(lines, start=1):
        if _STRUCTURE_RE.match(line):
            entries.append(f"{number:>5} | {line.rstrip()}")
    return "\n".join(entries)