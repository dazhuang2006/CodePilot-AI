"""MCP 接入：配置解析、白名单过滤、加载（不联网，客户端被打桩）。"""

import json

import pytest
from langchain_core.tools import tool

from backend.app.agent.integrations import mcp as mcp_mod


class _Settings:
    mcp_enabled = False
    mcp_servers = ""
    mcp_allowed_tools = "search_code,get_file_contents"


@pytest.fixture
def settings(monkeypatch):
    stub = _Settings()
    monkeypatch.setattr(mcp_mod, "get_settings", lambda: stub)
    mcp_mod.reset_mcp_tools()
    yield stub
    mcp_mod.reset_mcp_tools()


# ---------- 配置解析 ----------

def test_parse_empty_returns_empty() -> None:
    assert mcp_mod.parse_servers("") == {}
    assert mcp_mod.parse_servers("   ") == {}


def test_parse_invalid_json_raises() -> None:
    with pytest.raises(ValueError, match="合法 JSON"):
        mcp_mod.parse_servers("{不是 json")


def test_parse_requires_object() -> None:
    with pytest.raises(ValueError, match="对象"):
        mcp_mod.parse_servers("[]")


def test_parse_infers_transport_from_fields() -> None:
    servers = mcp_mod.parse_servers(json.dumps({
        "local": {"command": "npx", "args": ["-y", "x"]},
        "remote": {"url": "https://example.com/mcp"},
    }))

    assert servers["local"]["transport"] == "stdio"
    assert servers["remote"]["transport"] == "streamable_http"


def test_parse_rejects_stdio_without_command() -> None:
    with pytest.raises(ValueError, match="缺少 command"):
        mcp_mod.parse_servers(json.dumps({"bad": {"transport": "stdio"}}))


def test_parse_rejects_http_without_url() -> None:
    with pytest.raises(ValueError, match="缺少 url"):
        mcp_mod.parse_servers(json.dumps({"bad": {"transport": "streamable_http"}}))


def test_parse_rejects_unknown_transport() -> None:
    with pytest.raises(ValueError, match="transport"):
        mcp_mod.parse_servers(json.dumps({"bad": {"transport": "carrier-pigeon", "url": "x"}}))


def test_parse_expands_env_placeholders(monkeypatch) -> None:
    monkeypatch.setenv("TEST_MCP_TOKEN", "s3cret")
    servers = mcp_mod.parse_servers(json.dumps({
        "github": {
            "url": "https://example.com/mcp",
            "headers": {"Authorization": "Bearer ${TEST_MCP_TOKEN}"},
        },
    }))

    assert servers["github"]["headers"]["Authorization"] == "Bearer s3cret"


def test_parse_missing_env_becomes_empty(monkeypatch) -> None:
    monkeypatch.delenv("TEST_MCP_MISSING", raising=False)
    servers = mcp_mod.parse_servers(json.dumps({
        "github": {"url": "https://x", "headers": {"Authorization": "Bearer ${TEST_MCP_MISSING}"}},
    }))

    assert servers["github"]["headers"]["Authorization"].endswith(" ")


def test_parse_falls_back_to_settings_for_codepilot_placeholders(settings, monkeypatch) -> None:
    """.env 里的值不进 os.environ，所以要能回落到 Settings 字段。"""
    from pydantic import SecretStr

    monkeypatch.delenv("CODEPILOT_GITHUB_TOKEN", raising=False)
    settings.github_token = SecretStr("token-from-settings")

    servers = mcp_mod.parse_servers(json.dumps({
        "github": {
            "url": "https://example.com/mcp",
            "headers": {"Authorization": "Bearer ${CODEPILOT_GITHUB_TOKEN}"},
        },
    }))

    assert servers["github"]["headers"]["Authorization"] == "Bearer token-from-settings"


# ---------- 白名单 ----------

def _tool(name: str):
    def body(query: str) -> str:
        """做点事"""
        return ""

    body.__name__ = name
    return tool(body)


def test_select_tools_filters_and_prefixes() -> None:
    tools = [_tool("search_code"), _tool("create_pull_request"), _tool("list_issues")]

    picked = mcp_mod.select_tools(tools, {"search_code", "create_pull_request"}, "github")

    assert [t.name for t in picked] == ["mcp_github__search_code"]


def test_select_tools_empty_allowlist_selects_nothing() -> None:
    assert mcp_mod.select_tools([_tool("search_code")], set(), "github") == []


def test_dangerous_prefix_is_rejected_even_if_allowlisted() -> None:
    """白名单写错了也不能放行写操作——双保险。"""
    for name in ("create_branch", "merge_pull_request", "delete_file", "push_files"):
        assert mcp_mod.is_dangerous(name) is True


def test_is_dangerous_allows_read_tools() -> None:
    for name in ("search_code", "get_file_contents", "issue_read", "pull_request_read"):
        assert mcp_mod.is_dangerous(name) is False


# ---------- 加载 ----------

def test_refresh_disabled_loads_nothing(settings) -> None:
    settings.mcp_enabled = False

    import asyncio
    tools = asyncio.run(mcp_mod.refresh_mcp_tools())

    assert tools == []


def test_refresh_invalid_config_does_not_raise(settings) -> None:
    settings.mcp_enabled = True
    settings.mcp_servers = "{坏配置"

    import asyncio
    tools = asyncio.run(mcp_mod.refresh_mcp_tools())

    assert tools == []                 # 配置错了只是没有工具，不影响启动


def test_refresh_loads_filtered_tools(settings, monkeypatch) -> None:
    settings.mcp_enabled = True
    settings.mcp_servers = json.dumps({"github": {"url": "https://example.com/mcp"}})

    class FakeClient:
        def __init__(self, connections):
            self.connections = connections

        async def get_tools(self):
            return [_tool("search_code"), _tool("create_branch")]

    monkeypatch.setattr(
        "langchain_mcp_adapters.client.MultiServerMCPClient", FakeClient
    )

    import asyncio
    tools = asyncio.run(mcp_mod.refresh_mcp_tools())

    assert [t.name for t in tools] == ["mcp_github__search_code"]
    assert [t.name for t in mcp_mod.get_mcp_tools()] == ["mcp_github__search_code"]


def test_refresh_survives_server_failure(settings, monkeypatch) -> None:
    settings.mcp_enabled = True
    settings.mcp_servers = json.dumps({"broken": {"url": "https://example.com/mcp"}})

    class BoomClient:
        def __init__(self, connections):
            pass

        async def get_tools(self):
            raise RuntimeError("connection closed")

    monkeypatch.setattr(
        "langchain_mcp_adapters.client.MultiServerMCPClient", BoomClient
    )

    import asyncio
    tools = asyncio.run(mcp_mod.refresh_mcp_tools())

    assert tools == []                 # 一个 server 挂了，其它 flow 照常
