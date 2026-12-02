"""The connector URL binds discovery and execution to one authenticated tunnel."""

import json
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

import gateway


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(gateway, "REGISTRY_PATH", str(tmp_path / "registry.json"))
    monkeypatch.setenv("MESH_GATEWAY_LOCK", str(tmp_path / "gateway.lock"))
    gateway.save_registry({
        node: {"token_sha256": gateway.hash_secret(node + "-device"), "link_key": node + "-link"}
        for node in ("laptop", "phone")
    })
    with TestClient(gateway.app) as client:
        yield client


def socket(client, node):
    return client.websocket_connect("/ws/tunnel?user=" + node,
                                    headers={"Authorization": "Bearer " + node + "-device"})


def hello(ws, node, names):
    ws.send_json({"type": "hello", "version": "test-version", "tools": names})
    # A frame received by the server precedes handling the next frame on this
    # socket, but TestClient HTTP runs independently. Wait for the handshake.
    deadline = time.monotonic() + 2
    while gateway.active_tunnels.get(node, {}).get("tools") != set(names):
        assert time.monotonic() < deadline, "Gateway failed to accept the node hello"
        time.sleep(0.01)


def rpc(client, node, method, params=None):
    return client.post("/mcp?user=" + node, headers={"Authorization": "Bearer " + node + "-link"},
                       json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}}).json()


def names(client, node):
    return {spec["name"] for spec in rpc(client, node, "tools/list")["result"]["tools"]}


def test_per_node_discovery_and_execution(client):
    address = {"node_id": "laptop", "app_server_instance_id": "daemon", "thread_id": "thread-a"}
    send = {"name": "codex_send", "arguments": dict(address, text="continue")}
    with socket(client, "phone") as phone:
        hello(phone, "phone", ["mesh_status"])
        with socket(client, "laptop") as laptop:
            hello(laptop, "laptop", ["mesh_status", "codex_sessions", "codex_send"])
            assert names(client, "phone") == {"mesh_status"}
            assert names(client, "laptop") == {"mesh_status", "codex_sessions", "codex_send"}
            assert rpc(client, "phone", "tools/call", send)["result"]["isError"]
            wrong = dict(send, arguments=dict(send["arguments"], node_id="phone"))
            assert rpc(client, "laptop", "tools/call", wrong)["result"]["isError"]
            with ThreadPoolExecutor() as pool:
                response = pool.submit(rpc, client, "laptop", "tools/call", send)
                received = laptop.receive_json()
                assert received["params"] == send
                laptop.send_json({"id": received["id"], "result": {"turn_id": "accepted"}})
                result = response.result(timeout=3)["result"]
            assert not result["isError"]
            assert json.loads(result["content"][0]["text"]) == {"turn_id": "accepted"}
        assert "offline" in rpc(client, "laptop", "tools/list")["error"]["message"]
        assert rpc(client, "laptop", "tools/call", send)["result"]["isError"]
        with socket(client, "laptop") as laptop:
            hello(laptop, "laptop", ["mesh_status", "system_info"])
            assert names(client, "laptop") == {"mesh_status", "system_info"}
            assert rpc(client, "laptop", "tools/call", send)["result"]["isError"]


def test_incomplete_or_invalid_hello_cannot_replace_a_tunnel(client):
    with socket(client, "laptop") as original:
        hello(original, "laptop", ["mesh_status"])
        with socket(client, "laptop") as invalid:
            invalid.send_json({"type": "hello", "version": "x", "tools": ["_http_share"]})
            with pytest.raises(WebSocketDisconnect) as closed:
                invalid.receive_json()
            assert closed.value.code == 1008
        assert names(client, "laptop") == {"mesh_status"}
        assert gateway.active_tunnels["laptop"]["version"] == "test-version"


def test_lost_codex_send_acknowledgement_is_an_unknown_outcome(client):
    with ThreadPoolExecutor() as pool:
        with socket(client, "laptop") as laptop:
            hello(laptop, "laptop", ["codex_send"])
            response = pool.submit(rpc, client, "laptop", "tools/call", {"name": "codex_send"})
            assert laptop.receive_json()["params"]["name"] == "codex_send"
        result = response.result(timeout=3)["result"]
    assert result["isError"]
    assert "outcome unknown" in result["content"][0]["text"]


def test_large_codex_page_keeps_its_real_cursor_and_session_address():
    result = {"items": [{"text": '"' * 47000}], "next_cursor": "real-next-page"}
    address = {"node_id": "laptop", "thread_id": "same", "app_server_instance_id": "one"}
    rendered = gateway.format_codex_result(result, address)
    assert len(rendered) < 45000
    page = json.loads(rendered)
    assert page["truncated"]
    assert page["next_cursor"] == result["next_cursor"]
    assert all(page[k] == v for k, v in address.items())
