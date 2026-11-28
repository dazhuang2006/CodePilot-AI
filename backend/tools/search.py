import fnmatch
import logging
import os
import re
from pathlib import Path

from langchain_core.tools import tool

from backend.app.core.settings import get_settings
from backend.tools.files import resolve_workspace_path, ToolPermissionError, is_sensitive

logger=logging.getLogger(__name__)


_SKIP_DIRS = {
    ".git", ".venv", "venv", "__pycache__", "node_modules", "dist", "build",
    ".idea", ".mypy_cache", ".pytest_cache", ".ruff_cache",
}
_MAX_SCAN_FILES = 2000          # 单次搜索最多扫描的文件数
_MAX_FILE_BYTES = 512 * 1024    # 超过这个大小的文件跳过
_MAX_LINE_CHARS = 200           # 单行

def _format_size(size:int) -> str:
    if size < 1024:
        return f"{size}B"
    elif size <1024*1024:
        return f"{size/1024}KB"
    else:
        return f"{size/1024/1024}MB"

@tool(parse_docstring=True)
def list_dir(path:str)->str:
    """列出工作区内某个目录的直接子项（不递归）。目录以 / 结尾并标注大小。

        Args:
            path: 相对工作区根的目录路径；"." 表示工作区根目录。
        """
    settings=get_settings()
    limit=settings.agent_tool_max_list_entries
    #拿路径
    try:
        target=resolve_workspace_path(path)
    except ToolPermissionError as exc:
        logger.warning("list_dir 拒绝: %s", exc)
        return f"ERROR: {exc}"

    if not target.exists():
        return f"ERROR: 目录不存在{path}"
    if target.is_file():
        return f"ERROR:这个是文件不是目录{path}"

    root=Path(settings.agent_workspace_root).resolve()
    try:
        #排序，先排文件夹后排文件
        children=sorted(root.iterdir(),key=lambda p:(not p.is_dir(),p.is_file()))
    except OSError as exc:
        return f"ERROR: 读取目录失败: {exc}"

    lines:list[str]=[]
    hidden=0
    for child in children:
        try:
            relative=child.relative_to(root)
        except ValueError:
            continue
        if child.name in _SKIP_DIRS or is_sensitive(relative):
            hidden+=1
            continue
        try:

            if child.is_dir():
                lines.append(f"{child.name}/")
            else:
                lines.append(f"{child.name}  {_format_size(child.stat().st_size)}")
        except OSError as exc:
            continue
        if not lines:
            return f"目录{path}为空或内容全被屏蔽"

        truncated = len(lines) > limit
        header = f"{path}（{len(lines)} 项"
        header += f"，仅显示前 {limit} 项" if truncated else ""
        header += f"；已隐藏 {hidden} 项" if hidden else ""
        header += "）"

        body = "\n".join(lines[:limit])
        return f"{header}\n{body}"

@tool(parse_docstring=True)
def search_core(pattern: str, glob: str = "**/*")->str:

    """在文件内容中按正则搜索，返回 "文件:行号: 内容" 的匹配列表。

        Args:
            pattern: Python 正则表达式，例如 "def create_app" 或 "TODO|FIXME"。
            glob: 限定文件范围的通配符，例如 "**/*.py"；默认搜索所有文本文件。
        """
    settings=get_settings()
    limit=settings.agent_tool_max_list_entries
    root=Path(settings.agent_workspace_root).resolve()

    try:
        regex=re.compile(pattern)
    except re.error as exc:
        return f"ERROR: 正则表达式无效{exc}"

    matches: list[str] = []
    scanned = 0
    stopped_early = False
    #遍历root目录
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames[:] = sorted(d for d in dirnames if d not in _SKIP_DIRS)
        for filename in sorted(filenames):
            if scanned >= _MAX_SCAN_FILES:
                stopped_early = True
                break
            full = Path(dirpath) / filename
            try:
                relative = full.relative_to(root)
            except ValueError:
                continue

            if not fnmatch.fnmatch(relative.as_posix(), glob):
                continue
            if is_sensitive(relative):
                continue

            try:
                if full.stat().st_size > _MAX_FILE_BYTES:
                    continue
                text = full.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue

            if "\x00" in text[:2048]:
                continue

            scanned += 1
            for lineno, line in enumerate(text.splitlines(), start=1):
                if not regex.search(line):
                    continue
                snippet = line.strip()
                if len(snippet) > _MAX_LINE_CHARS:
                    snippet = snippet[:_MAX_LINE_CHARS] + "…"
                matches.append(f"{relative.as_posix()}:{lineno}: {snippet}")
                if len(matches) >= limit:
                    break

            if len(matches) >= limit:
                break
        if len(matches) >= limit or stopped_early:
            break

        if not matches:
            return f"未找到匹配：pattern={pattern!r} glob={glob!r}（扫描 {scanned} 个文件）"

        notes = []
        if len(matches) >= limit:
            notes.append(f"结果达到上限 {limit} 条，可能还有更多")
        if stopped_early:
            notes.append(f"扫描文件数达到上限 {_MAX_SCAN_FILES}，剩余文件未搜索")

        output = "\n".join(matches)
        if notes:
            output += "\n\n[提示] " + "；".join(notes)
        return output
