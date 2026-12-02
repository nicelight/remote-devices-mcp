"""A tunnel node executes only the capabilities it advertised for this connection."""

import asyncio
import time
from unittest.mock import ANY, AsyncMock

import pytest

from core import agent, mcp_tools, tool_catalog


def test_codex_calls_use_the_selected_adapter(monkeypatch):
    adapter = AsyncMock()
    adapter.enabled = True
    adapter.call.return_value = {"error": "selected instance is unavailable"}
    monkeypatch.setattr(agent, "write_heartbeat", lambda: None)
    monkeypatch.setattr(mcp_tools, "_READ_ONLY", False)
    monkeypatch.setattr(mcp_tools, "_WRITE_ROOTS", None)
    monkeypatch.setattr(mcp_tools, "call_tool", lambda *args: pytest.fail("unexpected shell fallback"))

    tools = agent.available_tools(adapter)
    args = {"node_id": "test-node", "app_server_instance_id": "a", "thread_id": "t", "text": "continue"}
    result = asyncio.run(agent.handle_tool_call("codex_send", args, adapter, tools, time.time() + 28))
    assert result == adapter.call.return_value
    adapter.call.assert_awaited_once_with("codex_send", args, deadline=ANY)


@pytest.mark.parametrize(("readonly", "roots"), [(True, None), (False, ["/one-project"])])
def test_write_policy_allows_only_codex_observation(monkeypatch, readonly, roots):
    adapter = AsyncMock()
    adapter.enabled = True
    monkeypatch.setattr(agent, "write_heartbeat", lambda: None)
    monkeypatch.setattr(mcp_tools, "_READ_ONLY", readonly)
    monkeypatch.setattr(mcp_tools, "_WRITE_ROOTS", roots)
    tools = agent.available_tools(adapter)
    assert {name for name in tools if name.startswith("codex_")} == {
        "codex_sessions", "codex_history", "codex_status",
    }
    denied = asyncio.run(agent.handle_tool_call("codex_send", {}, adapter, tools))
    assert "error" in denied
    adapter.call.assert_not_awaited()


def test_phone_never_initializes_the_codex_adapter(monkeypatch):
    tunnel = AsyncMock()
    monkeypatch.setattr(agent.domain, "is_termux", lambda: True)
    monkeypatch.setattr(agent, "_run_tunnel", tunnel)
    asyncio.run(agent.run_agent())
    tunnel.assert_awaited_once_with(None)
    assert not any(name.startswith("codex_") for name in agent.available_tools(None))


def test_node_identity_comes_from_the_registered_config(monkeypatch):
    monkeypatch.setattr(mcp_tools, "_NODE_ID", "registered-node")
    monkeypatch.setattr(mcp_tools, "_DEVICE_ENABLED", False)
    actual = mcp_tools.call_tool("mesh_status", {"node_id": "another-node"})
    assert actual["node_id"] == "registered-node"
    assert actual["hostname"]


def test_codex_mutations_are_never_marked_read_only():
    flags = {spec["name"]: spec["annotations"]["readOnlyHint"] for spec in tool_catalog.CODEX_TOOLS}
    assert flags == {"codex_sessions": True, "codex_status": True, "codex_history": True,
                     "codex_send": False, "codex_interrupt": False}
