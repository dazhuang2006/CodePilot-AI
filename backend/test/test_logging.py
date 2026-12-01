"""日志配置：格式、落文件、级别过滤、重复调用（不联网）。"""

import logging
import logging.handlers

import pytest

from backend.app.core import logging as logging_mod


class _Settings:
    log_level = "DEBUG"
    log_to_file = True
    log_dir = None          # 每个测试用 tmp_path 覆盖


@pytest.fixture
def log_env(tmp_path, monkeypatch):
    """配置一套指向 tmp 的日志，测试结束后把全局 logging 状态复原。"""
    stub = _Settings()
    stub.log_dir = tmp_path / "logs"
    monkeypatch.setattr(logging_mod, "get_settings", lambda: stub)

    saved_root_handlers = list(logging.root.handlers)
    saved_root_level = logging.root.level
    backend_logger = logging.getLogger("backend")
    saved_backend_handlers = list(backend_logger.handlers)
    saved_backend_level = backend_logger.level

    try:
        yield stub
    finally:
        logging.root.handlers[:] = saved_root_handlers
        logging.root.setLevel(saved_root_level)
        backend_logger.handlers[:] = saved_backend_handlers
        backend_logger.setLevel(saved_backend_level)


def _read_log(stub) -> str:
    path = stub.log_dir / "app.log"
    return path.read_text(encoding="utf-8") if path.is_file() else ""


def test_writes_to_file_with_expected_format(log_env) -> None:
    logging_mod.configure_logging()

    logging.getLogger("backend.app.agent.audit").info("审批通过: replace_in_file")

    content = _read_log(log_env)
    assert "审批通过: replace_in_file" in content
    assert "| INFO    |" in content
    assert "backend.app.agent.audit" in content
    assert content.splitlines()[0][:4].isdigit()      # 以年份开头，说明有时间戳


def test_respects_level_filter(log_env) -> None:
    log_env.log_level = "WARNING"
    logging_mod.configure_logging()

    logger = logging.getLogger("backend.test")
    logger.info("这条应该被过滤")
    logger.warning("这条应该留下")

    content = _read_log(log_env)
    assert "这条应该被过滤" not in content
    assert "这条应该留下" in content


def test_repeated_configuration_does_not_duplicate_handlers(log_env) -> None:
    logging_mod.configure_logging()
    logging_mod.configure_logging()

    backend_logger = logging.getLogger("backend")
    file_handlers = [h for h in backend_logger.handlers
                     if isinstance(h, logging.handlers.RotatingFileHandler)]

    assert len(backend_logger.handlers) == 2          # console + file
    assert len(file_handlers) == 1

    logging.getLogger("backend.dup").info("只应该出现一次")
    content = _read_log(log_env)
    assert content.count("只应该出现一次") == 1


def test_file_handler_rotates(log_env) -> None:
    logging_mod.configure_logging()

    handler = next(h for h in logging.getLogger("backend").handlers
                   if isinstance(h, logging.handlers.RotatingFileHandler))

    assert handler.maxBytes == 5_000_000
    assert handler.backupCount == 3


def test_without_file_logging_nothing_is_written(tmp_path, monkeypatch) -> None:
    class NoFile(_Settings):
        log_to_file = False

    stub = NoFile()
    stub.log_dir = tmp_path / "logs"
    monkeypatch.setattr(logging_mod, "get_settings", lambda: stub)

    saved = list(logging.root.handlers)
    try:
        logging_mod.configure_logging()
        logging.getLogger("backend.nofile").info("不该落盘")
        assert not stub.log_dir.exists()
    finally:
        logging.root.handlers[:] = saved
        logging.getLogger("backend").handlers[:] = []
