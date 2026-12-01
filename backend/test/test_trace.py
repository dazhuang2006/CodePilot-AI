"""轨迹记录：会话嵌套、事件落盘、列表与格式化（不联网）。"""

import json

import pytest
from langchain.agents.middleware import ModelRequest, ModelResponse
from langchain_core.language_models.fake_chat_models import FakeListChatModel
from langchain_core.messages import AIMessage

from backend.app.agent.middleware import trace as trace_mod


class _Settings:
    agent_trace_enabled = True
    agent_trace_dir = None          # 每个测试用 tmp_path 覆盖


@pytest.fixture
def traced(tmp_path, monkeypatch):
    stub = _Settings()
    stub.agent_trace_dir = tmp_path / "traces"
    monkeypatch.setattr(trace_mod, "get_settings", lambda: stub)
    return stub


def _events(run_id: str) -> list[dict]:
    path = trace_mod.trace_dir() / f"{run_id}.jsonl"
    if not path.is_file():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def test_record_without_session_is_silent(traced) -> None:
    trace_mod.record("model_call", input_tokens=1)

    assert list(trace_mod.trace_dir().glob("*.jsonl")) == []


def test_maybe_trace_writes_start_and_end(traced) -> None:
    with trace_mod.maybe_trace("run-1", "thread-1", task="修好它", workspace="/tmp/x"):
        pass

    lines = _events("run-1")
    assert lines[0]["event"] == "run_start"
    assert lines[0]["thread_id"] == "thread-1"
    assert lines[0]["task"] == "修好它"
    assert lines[-1]["event"] == "run_end"
    assert lines[-1]["duration_ms"] >= 0


def test_nested_maybe_trace_reuses_run(traced) -> None:
    with trace_mod.maybe_trace("outer", "t1") as outer:
        with trace_mod.maybe_trace("inner", "t1") as inner:
            assert inner["run_id"] == outer["run_id"]

    assert trace_mod.current_run_id() is None
    files = list(trace_mod.trace_dir().glob("*.jsonl"))
    assert [p.stem for p in files] == ["outer"]


def test_error_is_recorded(traced) -> None:
    with pytest.raises(RuntimeError):
        with trace_mod.maybe_trace("run-err", "t1"):
            raise RuntimeError("boom")

    events = _events("run-err")
    assert events[-1]["event"] == "run_error"
    assert "boom" in events[-1]["error"]


def test_disabled_writes_nothing(traced, monkeypatch) -> None:
    class Off(_Settings):
        agent_trace_enabled = False

    stub = Off()
    stub.agent_trace_dir = traced.agent_trace_dir
    monkeypatch.setattr(trace_mod, "get_settings", lambda: stub)

    with trace_mod.maybe_trace("run-off", "t1"):
        trace_mod.record("tool_call", tool="read_file")

    assert list(trace_mod.trace_dir().glob("*.jsonl")) == []


def test_middleware_records_model_call(traced) -> None:
    request = ModelRequest(model=FakeListChatModel(responses=["ok"]), messages=[])

    def handler(_request):
        return ModelResponse(result=[AIMessage(
            content="已经改好了",
            usage_metadata={"input_tokens": 11, "output_tokens": 7, "total_tokens": 18},
        )])

    with trace_mod.maybe_trace("run-model", "t1"):
        trace_mod.TraceMiddleware().wrap_model_call(request, handler)

    model_calls = [e for e in _events("run-model") if e["event"] == "model_call"]
    assert len(model_calls) == 1
    assert model_calls[0]["total_tokens"] == 18
    assert "已经改好了" in model_calls[0]["preview"]


def test_list_runs_aggregates(traced) -> None:
    with trace_mod.maybe_trace("run-a", "t1", task="任务A"):
        trace_mod.record("tool_call", tool="read_file", ok=True, duration_ms=3, result_chars=10)
        trace_mod.record("model_call", input_tokens=5, output_tokens=5, total_tokens=10)

    with trace_mod.maybe_trace("run-b", "t2", task="任务B"):
        trace_mod.record("tool_call", tool="run_pytest", ok=False, duration_ms=9, result_chars=20)

    runs = {r["run_id"]: r for r in trace_mod.list_runs()}

    assert runs["run-a"]["model_calls"] == 1
    assert runs["run-a"]["tool_calls"] == 1
    assert runs["run-a"]["tokens"] == 10
    assert runs["run-a"]["status"] == "done"
    assert runs["run-b"]["tool_calls"] == 1


def test_format_timeline_reads_like_a_story(traced) -> None:
    with trace_mod.maybe_trace("run-fmt", "t1", task="修好它", workspace="/tmp/ws"):
        trace_mod.record("model_call", duration_ms=120, input_tokens=10, output_tokens=4,
                         total_tokens=14, preview="我先看看文件")
        trace_mod.record("tool_call", tool="read_file", ok=True, duration_ms=8, result_chars=64)

    text = trace_mod.format_timeline(trace_mod.read_run("run-fmt"))

    assert "run run-fmt" in text
    assert "修好它" in text
    assert "[模型]" in text
    assert "[工具]" in text
    assert "read_file" in text
