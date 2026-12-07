"""Device-local access to Codex threads using the App Server's v2 protocol."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import shutil
import time
from itertools import islice
from pathlib import Path

from core.codex_transport import CodexError, Endpoint, RpcError


def _cursor(value):
    if value is None:
        return {}
    state = json.loads(value)
    if not isinstance(state, dict):
        raise CodexError("Invalid continuation cursor")
    return state


def _limit(args):
    limit = args.get("limit", 10)
    if type(limit) is not int or not 1 <= limit <= 100:
        raise CodexError("limit must be an integer from 1 to 100")
    return limit


async def _loaded(endpoint):
    result = set()
    params = {}
    while True:
        page = await endpoint.rpc("thread/loaded/list", params)
        result.update(page["data"])
        if not page.get("nextCursor"):
            return result
        params["cursor"] = page["nextCursor"]


async def _read(endpoint, thread_id, turns=False):
    result = await endpoint.rpc("thread/read", {"threadId": thread_id, "includeTurns": turns})
    thread = result["thread"]
    if thread["id"] != thread_id:
        raise CodexError("App Server returned a different thread")
    return thread


def _summary(thread, loaded):
    return {
        "thread_id": thread["id"], "loaded": loaded, "cwd": thread.get("cwd"),
        "title": thread.get("name") or (thread.get("preview") or "")[:160],
        "status": thread.get("status"),
    }


async def _session_page(endpoint, state, limit):
    live = await _loaded(endpoint)
    sessions = []
    # In-memory, ephemeral threads may be absent from the saved-history index.
    if "saved" not in state:
        ids = [key for key in sorted(live) if key > state.get("after_live", "")]
        for key in ids[:limit]:
            try:
                thread = await _read(endpoint, key)
            except RpcError:
                # A client may close an ephemeral thread between list and read.
                if key in await _loaded(endpoint):
                    raise
                live.discard(key)
                continue
            sessions.append(_summary(thread, True))
        if len(ids) >= limit:
            return sessions, {"after_live": ids[limit - 1]}
    cursor = state.get("saved")
    while len(sessions) < limit:
        page = await endpoint.rpc("thread/list", {
            "cursor": cursor, "limit": limit - len(sessions), "currentAccountOnly": True,
        })
        sessions.extend(_summary(t, False) for t in page["data"] if t["id"] not in live)
        cursor = page.get("nextCursor")
        if not cursor:
            return sessions, None
    return sessions, {"saved": cursor}


async def _turn(endpoint, thread, turn_id=None):
    """Newest or explicitly addressed turn; small pages on the paginated store."""
    thread_id = thread["id"]
    if thread.get("historyMode") != "legacy":
        cursor = None
        try:
            while True:
                page = await endpoint.rpc("thread/turns/list", {
                    "threadId": thread_id, "sortDirection": "desc", "cursor": cursor,
                    "limit": 20 if turn_id else 1, "itemsView": "summary",
                })
                for turn in page["data"]:
                    if turn_id is None or turn["id"] == turn_id:
                        return turn
                cursor = page.get("nextCursor")
                if not cursor:
                    break
        except RpcError as exc:
            # App Server 0.172 returns InvalidRequest for a new thread whose
            # first user message has not been persisted. Other failures matter.
            if exc.code == -32600 and "before first user message" in str(exc):
                if turn_id:
                    raise CodexError("Thread has no turns yet") from exc
                return None
            if exc.code != -32601:
                raise
        else:
            if turn_id:
                raise CodexError("Requested turn does not belong to this thread")
            return None
    history = await _read(endpoint, thread_id, turns=True)
    for turn in reversed(history["turns"]):
        if turn_id is None or turn["id"] == turn_id:
            return turn
    if turn_id:
        raise CodexError("Requested turn does not belong to this thread")
    return None


async def _history_page(endpoint, thread, state, limit):
    if state and state.get("thread") != thread["id"]:
        raise CodexError("Cursor belongs to another thread")
    if not state.get("cursor") and not state.get("before_item") and not thread.get("preview") and thread["status"]["type"] == "idle":
        if await _turn(endpoint, thread) is None:
            return {"items": [], "next_cursor": None}
    if thread.get("historyMode") != "legacy" and "before_item" not in state:
        try:
            page = await endpoint.rpc("thread/items/list", {
                "threadId": thread["id"], "sortDirection": "desc",
                "cursor": state.get("cursor"), "limit": limit,
            })
            next_page = {"thread": thread["id"], "cursor": page["nextCursor"]} if page.get("nextCursor") else None
            return {"items": page["data"], "next_cursor": json.dumps(next_page) if next_page else None}
        except RpcError as exc:
            if exc.code != -32601 or state.get("cursor"):
                raise
    history = await _read(endpoint, thread["id"], turns=True)
    items = ({"turnId": turn["id"], "item": item}
             for turn in reversed(history["turns"]) for item in reversed(turn["items"]))
    anchor = state.get("before_item")
    if anchor and not any(entry["item"]["id"] == anchor for entry in items):
        raise CodexError("History cursor expired")
    page = list(islice(items, limit + 1))
    cursor = None
    if len(page) > limit:
        page.pop()
        cursor = json.dumps({"thread": thread["id"], "before_item": page[-1]["item"]["id"]})
    return {"items": page, "next_cursor": cursor}


# Leave room for escaping the fragment in the MCP response and for the cursor.
_HISTORY_CHARS = 12000


async def _history(endpoint, thread, args):
    state = _cursor(args.get("cursor"))
    fragment = state.pop("fragment", None)
    if fragment is not None and not isinstance(fragment, dict):
        raise CodexError("Invalid history fragment cursor")
    limit = _limit(fragment if fragment is not None else args)
    page = await _history_page(endpoint, thread, state, limit)
    items_json = json.dumps(page["items"], ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    if fragment is None and len(items_json) <= _HISTORY_CHARS:
        return page

    # Re-read the same page on continuation. If it changed in the meantime,
    # report expiry instead of joining fragments from different messages.
    digest = hashlib.sha256(items_json.encode("utf-8")).hexdigest()
    offset = 0
    if fragment is not None:
        offset = fragment["offset"]
        if fragment["digest"] != digest or type(offset) is not int or not 0 < offset < len(items_json):
            raise CodexError("History page changed or cursor expired; read the page again")
    end = min(len(items_json), offset + _HISTORY_CHARS)
    cursor = page["next_cursor"]
    if end < len(items_json):
        cursor = json.dumps({**state, "thread": thread["id"],
                             "fragment": {"limit": limit, "offset": end, "digest": digest}})
    return {"items_json_fragment": items_json[offset:end], "offset": offset,
            "total_chars": len(items_json), "next_cursor": cursor}


class CodexAdapter:
    def __init__(self, node_id):
        self.node_id = node_id
        self.lock = asyncio.Lock()
        self.endpoints = []
        self.config_error = None
        raw = os.environ.get("MESH_CODEX_ENDPOINTS")
        try:
            if raw is None:
                home = Path(os.environ.get("CODEX_HOME", Path.home() / ".codex"))
                installed = shutil.which("codex") or (home / "app-server-control/app-server-control.sock").exists()
                config = {"daemon": "daemon"} if installed else {}
            else:
                config = json.loads(raw)
            if not isinstance(config, dict) or not all(
                isinstance(name, str) and name and isinstance(address, str) and address
                for name, address in config.items()
            ):
                raise ValueError
            self.endpoints = [Endpoint(name, address) for name, address in config.items()]
        except (ValueError, TypeError):
            self.config_error = "MESH_CODEX_ENDPOINTS must be a JSON object of local endpoint names and addresses"

    @property
    def enabled(self):
        return bool(self.endpoints or self.config_error)

    async def close(self):
        for endpoint in self.endpoints:
            await endpoint.close()

    async def _sessions(self, args):
        state = _cursor(args.get("cursor"))
        limit = _limit(args)
        instances = []
        next_page = {}
        for endpoint in self.endpoints:
            if state and endpoint.name not in state:
                continue
            item = {"name": endpoint.name, "sessions": []}
            instances.append(item)
            try:
                await endpoint.connect()
                previous = state.get(endpoint.name, {})
                if previous and previous["id"] != endpoint.instance_id:
                    raise CodexError("Instance changed; start a fresh discovery")
                item.update(app_server_instance_id=endpoint.instance_id, endpoint=endpoint.address,
                            codex_home=endpoint.info.get("codexHome"),
                            version=endpoint.info.get("userAgent"))
                sessions, continuation = await _session_page(endpoint, previous, limit)
                item["sessions"] = sessions
                if continuation:
                    next_page[endpoint.name] = {"id": endpoint.instance_id, **continuation}
            except CodexError as exc:
                item["error"] = str(exc)
        return {"node_id": self.node_id, "instances": instances,
                "next_cursor": json.dumps(next_page) if next_page else None}

    async def _owners(self, thread_id, selected):
        owners = []
        unreachable = []
        for endpoint in self.endpoints:
            try:
                await endpoint.connect()
                loaded = await _loaded(endpoint)
            except CodexError as exc:
                if endpoint is selected:
                    raise
                unreachable.append(endpoint.name)
                continue
            if thread_id in loaded:
                owners.append(endpoint)
        return owners, unreachable

    async def _write(self, tool, args, endpoint, thread_id, deadline):
        async def submit(method, params):
            if deadline is not None and time.monotonic() >= deadline:
                raise CodexError("Gateway deadline expired before " + method + "; check session status.")
            return await endpoint.rpc(method, params)

        mode = args.get("mode", "start") if tool == "codex_send" else "interrupt"
        if mode not in {"start", "steer", "interrupt"} or (tool == "codex_send" and mode == "interrupt"):
            raise CodexError("Invalid Codex send mode")
        if tool == "codex_send" and (not isinstance(args.get("text"), str) or not args["text"].strip()):
            raise CodexError("A nonempty task is required")
        expected = args.get("turn_id")
        if mode != "start" and not expected:
            raise CodexError("An explicit active turn_id is required")
        if mode == "start" and expected:
            raise CodexError("turn_id is only used for an explicit correction or interrupt")
        resume = args.get("resume", False)
        if type(resume) is not bool or (resume and mode != "start"):
            raise CodexError("Explicit resume is available only for starting a turn in a saved thread")
        owners, unreachable = await self._owners(thread_id, endpoint)
        if endpoint.instance_id != args["app_server_instance_id"]:
            raise CodexError("Instance changed; refresh codex_sessions")
        if owners and owners != [endpoint]:
            raise CodexError("Thread has a different or conflicting live owner; refresh codex_sessions")
        restored = False
        if not owners:
            if unreachable:
                raise CodexError(f"Cannot verify saved thread ownership on {', '.join(unreachable)}")
            if not resume:
                raise CodexError("No reachable live owner. If the original client is closed, confirm before resuming saved history")
            visible = await endpoint.rpc("thread/list", {
                "includedThreadIds": [thread_id], "currentAccountOnly": True, "limit": 1,
            })
            if not any(t["id"] == thread_id for t in visible["data"]):
                raise CodexError("Thread is not saved in the selected App Server account and profile")
            result = await submit("thread/resume", {"threadId": thread_id, "excludeTurns": True})
            confirmed, unreachable = await self._owners(thread_id, endpoint)
            if result["thread"]["id"] != thread_id or confirmed != [endpoint] or unreachable:
                raise CodexError("Restored thread has a conflicting owner; no turn submitted")
            if endpoint.instance_id != args["app_server_instance_id"]:
                raise CodexError("Instance changed during resume; no turn submitted")
            restored = True
        thread = await _read(endpoint, thread_id)
        state = thread["status"]["type"]
        params = {"threadId": thread_id}
        if mode == "start":
            if state != "idle":
                raise CodexError(f"Thread is {state}; start requires an idle thread")
            latest = await _turn(endpoint, thread)
            if latest and latest["status"] == "inProgress":
                raise CodexError("A turn is already in progress; check codex_status")
            params["input"] = [{"type": "text", "text": args["text"]}]
            reply = await submit("turn/start", params)
            turn_id = reply["turn"]["id"]
        else:
            if state != "active":
                raise CodexError(f"Thread is {state}; no matching active turn")
            current = await _turn(endpoint, thread)
            if not current or current["id"] != expected or current["status"] != "inProgress":
                raise CodexError("Active turn changed; check codex_status before sending another action")
            # App Server checks the expected turn ID again when applying the request.
            if mode == "steer":
                params.update(expectedTurnId=expected, input=[{"type": "text", "text": args["text"]}])
                reply = await submit("turn/steer", params)
                turn_id = reply["turnId"]
            else:
                await submit("turn/interrupt", {**params, "turnId": expected})
                turn_id = expected
        return {"accepted": True, "turn_id": turn_id, "restored": restored, "cwd": thread.get("cwd")}

    async def call(self, tool, arguments, *, deadline=None):
        try:
            async with self.lock:
                if deadline is not None and time.monotonic() >= deadline:
                    raise CodexError("Gateway deadline expired in queue; no Codex action submitted.")
                if self.config_error:
                    raise CodexError(self.config_error)
                if tool == "codex_sessions":
                    return await self._sessions(arguments)
                if arguments.get("node_id") != self.node_id:
                    raise CodexError("Session address belongs to another node")
                instance_id = arguments.get("app_server_instance_id")
                thread_id = arguments.get("thread_id")
                if not instance_id or not isinstance(thread_id, str) or not thread_id:
                    raise CodexError("Full session address required")
                endpoint = next((e for e in self.endpoints if e.instance_id == instance_id), None)
                if endpoint is None:
                    raise CodexError("Unknown or disconnected App Server instance; refresh codex_sessions")
                await endpoint.connect()
                if endpoint.instance_id != instance_id:
                    raise CodexError("Instance changed; refresh codex_sessions")
                if tool in {"codex_send", "codex_interrupt"}:
                    return await self._write(tool, arguments, endpoint, thread_id, deadline)
                thread = await _read(endpoint, thread_id)
                if tool == "codex_history":
                    page = await _history(endpoint, thread, arguments)
                    return {**page, "cwd": thread.get("cwd")}
                if tool == "codex_status":
                    turn = await _turn(endpoint, thread, arguments.get("turn_id"))
                    return {"status": thread["status"], "turn": turn, "cwd": thread.get("cwd")}
                raise CodexError("Unknown Codex tool")
        except (CodexError, ValueError, KeyError, TypeError) as exc:
            return {"error": str(exc)}
