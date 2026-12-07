"""A shared history is visible on both App Servers; only its live owner may write."""
import asyncio
import json
from contextlib import AsyncExitStack

from websockets.asyncio.server import serve

from core.codex_adapter import CodexAdapter


class TestAppServer:
    __test__ = False

    def __init__(self, loaded):
        self.loaded = set(loaded)
        self.calls = []
        self.accepted = []
        self.turn = {"id": "previous", "status": "completed", "items": []}
        self.disconnect_on_start = False
        self.flags = []

    def thread(self, thread_id):
        state = "active" if self.turn["status"] == "inProgress" else "idle"
        return {"id": thread_id, "cwd": "/project", "name": "same project", "path": "/history/" + thread_id,
                "status": {"type": state, "activeFlags": self.flags}, "historyMode": "paginated",
                "turns": [self.turn]}

    def respond(self, method, params):
        if method == "initialize":
            return {"userAgent": "codex-test/1.0", "codexHome": "/shared"}
        if method == "thread/loaded/list":
            return {"data": list(self.loaded), "nextCursor": None}
        if method == "thread/list":
            return {"data": [self.thread(t) for t in ["live", "saved"]], "nextCursor": None}
        if method == "thread/read":
            return {"thread": self.thread(params["threadId"])}
        if method == "thread/turns/list":
            return {"data": [self.turn], "nextCursor": None}
        if method == "thread/items/list":
            return {"data": [], "nextCursor": None}
        if method == "thread/resume":
            self.loaded.add(params["threadId"])
            return {"thread": self.thread(params["threadId"])}
        if method == "turn/start":
            self.turn = {"id": "active-turn", "status": "inProgress", "items": []}
            return {"turn": self.turn}
        if method == "turn/steer":
            assert params["expectedTurnId"] == self.turn["id"]
            return {"turnId": self.turn["id"]}
        if method == "turn/interrupt":
            assert params["turnId"] == self.turn["id"]
            self.turn["status"] = "interrupted"
            return {}
        raise AssertionError(method)

    async def handler(self, ws):
        async for raw in ws:
            message = json.loads(raw)
            if "id" in message:
                method, params = message["method"], message.get("params", {})
                self.calls.append((method, params))
                expected_turn = params.get("turnId") or params.get("expectedTurnId")
                if expected_turn and expected_turn != self.turn["id"]:
                    await ws.send(json.dumps({"id": message["id"], "error": {"code": -32602, "message": "Turn changed"}}))
                    continue
                self.accepted.append(method)
                result = self.respond(method, params)
                if method == "turn/start" and self.disconnect_on_start:
                    await ws.close()
                    return
                await ws.send(json.dumps({"id": message["id"], "result": result}))

    @property
    def mutations(self):
        return [m for m in self.accepted if m in {"thread/resume", "turn/start", "turn/steer", "turn/interrupt"}]


async def two_instances(monkeypatch, exercise):
    owner = TestAppServer(["live"])
    other = TestAppServer([])
    async with AsyncExitStack() as stack:
        endpoints = {}
        for name, server in [("terminal", owner), ("editor", other)]:
            ws = await stack.enter_async_context(serve(server.handler, "127.0.0.1", 0))
            server.listener = ws
            endpoints[name] = "ws://127.0.0.1:" + str(ws.sockets[0].getsockname()[1])
        monkeypatch.setenv("MESH_CODEX_ENDPOINTS", json.dumps(endpoints))
        adapter = CodexAdapter("laptop")
        stack.push_async_callback(adapter.close)
        result = await adapter.call("codex_sessions", {})
        instances = {v["name"]: v for v in result["instances"]}
        def address(server, thread):
            return {"node_id": "laptop", "app_server_instance_id": instances[server]["app_server_instance_id"],
                    "thread_id": thread}
        await exercise(adapter, owner, other, address)


def test_only_selected_live_owner_receives_work(monkeypatch):
    async def scenario(adapter, owner, other, address):
        target = address("terminal", "live")
        for wrong in [address("editor", "live"), dict(target, node_id="other")]:
            assert "error" in await adapter.call("codex_send", dict(wrong, text="act", resume=True))
        assert other.mutations == owner.mutations == []
        accepted = await adapter.call("codex_send", dict(target, text="act"))
        assert accepted["accepted"] and accepted["turn_id"] == "active-turn"
        assert accepted["cwd"] == "/project"
        assert (await adapter.call("codex_history", target))["cwd"] == "/project"
        assert owner.mutations == ["turn/start"]
        assert "error" in await adapter.call("codex_send", dict(target, text="again"))
        assert "error" in await adapter.call("codex_interrupt", dict(target, turn_id="stale"))
        assert "error" in await adapter.call("codex_send", dict(target, text="edit", mode="steer", turn_id="stale"))
        assert (await adapter.call("codex_send", dict(target, text="edit", mode="steer", turn_id="active-turn")))["accepted"]
        assert (await adapter.call("codex_interrupt", dict(target, turn_id="active-turn")))["accepted"]
        assert owner.mutations == ["turn/start", "turn/steer", "turn/interrupt"]
        assert other.mutations == []
    asyncio.run(two_instances(monkeypatch, scenario))


def test_saved_session_requires_confirmation_and_exclusive_owner(monkeypatch):
    async def scenario(adapter, owner, other, address):
        saved = address("terminal", "saved")
        assert "error" in await adapter.call("codex_send", dict(saved, text="continue"))
        assert owner.mutations == other.mutations == []
        other.loaded.add("saved")
        assert "error" in await adapter.call("codex_send", dict(saved, text="continue", resume=True))
        assert owner.mutations == other.mutations == []
        other.loaded.clear()
        result = await adapter.call("codex_send", dict(saved, text="continue", resume=True))
        assert result["accepted"] and result["restored"]
        assert owner.mutations == ["thread/resume", "turn/start"]
        assert other.mutations == []
    asyncio.run(two_instances(monkeypatch, scenario))


def test_disconnected_after_accepting_does_not_replay_or_retarget(monkeypatch):
    async def scenario(adapter, owner, other, address):
        target = address("terminal", "live")
        owner.disconnect_on_start = True
        assert "error" in await adapter.call("codex_send", dict(target, text="once"))
        assert "error" in await adapter.call("codex_send", dict(target, text="stale instance"))
        assert owner.mutations == ["turn/start"]
        assert other.mutations == []
    asyncio.run(two_instances(monkeypatch, scenario))


def test_visible_conflict_or_approval_does_not_start_work(monkeypatch):
    async def scenario(adapter, owner, other, address):
        target = address("terminal", "live")
        other.loaded.add("live")
        assert "error" in await adapter.call("codex_send", dict(target, text="conflict"))
        other.loaded.clear()
        owner.turn["status"] = "inProgress"
        owner.flags = ["waitingOnApproval"]
        status = await adapter.call("codex_status", target)
        assert "waitingOnApproval" in status["status"]["activeFlags"]
        assert status["cwd"] == "/project"
        assert "error" in await adapter.call("codex_send", dict(target, text="do not start"))
        assert owner.mutations == other.mutations == []
    asyncio.run(two_instances(monkeypatch, scenario))


def test_an_offline_secondary_endpoint_only_blocks_restoration(monkeypatch):
    async def scenario(adapter, owner, other, address):
        other.listener.close()
        await other.listener.wait_closed()
        assert "error" in await adapter.call("codex_send", dict(address("editor", "live"), text="stop"))
        assert "error" in await adapter.call("codex_send", dict(address("terminal", "saved"), text="stop", resume=True))
        result = await adapter.call("codex_send", dict(address("terminal", "live"), text="continue"))
        assert result.get("accepted"), result
        assert owner.mutations == ["turn/start"] and other.mutations == []
    asyncio.run(two_instances(monkeypatch, scenario))


def test_codex_write_does_not_run_after_deadline(monkeypatch):
    import time

    async def scenario(adapter, owner, other, address):
        args = dict(address("terminal", "live"), text="one task")
        async with adapter.lock:
            task = asyncio.create_task(adapter.call("codex_send", args, deadline=time.monotonic() + 0.01))
            await asyncio.sleep(0.03)
        assert "expired" in (await task)["error"]
        assert owner.mutations == []

        # The request entered on time; ownership verification consumed its budget.
        lookup = adapter._owners
        async def delayed_lookup(*args):
            result = await lookup(*args)
            await asyncio.sleep(0.03)
            return result

        monkeypatch.setattr(adapter, "_owners", delayed_lookup)
        for thread, resume in [("live", False), ("saved", True)]:
            result = await adapter.call("codex_send", dict(address("terminal", thread), text="late", resume=resume),
                                        deadline=time.monotonic() + 0.01)
            assert "expired" in result["error"]
        assert owner.mutations == other.mutations == []

    asyncio.run(two_instances(monkeypatch, scenario))


def test_closed_ephemeral_thread_does_not_hide_other_sessions():
    from core.codex_adapter import _session_page
    from core.codex_transport import RpcError

    class Endpoint:
        disappeared = False

        async def rpc(self, method, params):
            if method == "thread/loaded/list":
                return {"data": ["live"] if self.disappeared else ["closed", "live"]}
            if method == "thread/read":
                if params["threadId"] == "closed":
                    self.disappeared = True
                    raise RpcError(method, {"code": -32602, "message": "thread not found"})
                return {"thread": {"id": "live"}}
            assert method == "thread/list"
            return {"data": [{"id": "saved"}]}

    rows, cursor = asyncio.run(_session_page(Endpoint(), {}, 10))
    assert cursor is None and [r["thread_id"] for r in rows] == ["live", "saved"]


def test_long_history_keeps_all_characters_and_the_following_page():
    from core.codex_adapter import _history
    from core.codex_transport import CodexError
    from gateway import format_codex_result
    import pytest

    items = [{"text": '"漢字\\\n' * 12000 + "last-character"}]
    class Endpoint:
        async def rpc(self, method, params):
            assert method == "thread/items/list" and params["limit"] == 1
            if params["cursor"] == "next":
                return {"data": [{"text": "older"}], "nextCursor": None}
            return {"data": items, "nextCursor": "next"}

    async def exercise():
        thread = {"id": "thread-1", "preview": "preview", "historyMode": "paginated"}
        async def page(args):
            value = await _history(Endpoint(), thread, args)
            rendered = format_codex_result(value, {})
            assert len(rendered) < 45000
            return json.loads(rendered)
        result = await page({"limit": 1})
        first_cursor = result["next_cursor"]
        parts = []
        while "items_json_fragment" in result:
            parts.append(result["items_json_fragment"])
            cursor = result["next_cursor"]
            # The fragment cursor pins the original page size across calls.
            result = await page({"cursor": cursor, "limit": 1})
        assert json.loads("".join(parts)) == items
        assert result["items"] == [{"text": "older"}] and result["next_cursor"] is None
        items[0]["text"] = "changed"
        with pytest.raises(CodexError, match="changed"):
            await page({"cursor": first_cursor})

    asyncio.run(exercise())
