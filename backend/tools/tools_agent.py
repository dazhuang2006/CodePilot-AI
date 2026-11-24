from datetime import datetime


def get_current_time() -> str:
    """返回当前本地时间，ISO 8601 格式（含时区）。"""
    return datetime.now().astimezone().isoformat(timespec="seconds")


def echo(text: str) -> str:
    """原样返回传入的文本，用于测试工具参数传递。"""
    return text
