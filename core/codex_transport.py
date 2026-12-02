"""Persistent JSON-RPC connection to one explicitly local Codex App Server."""

from __future__ import annotations

import asyncio
import inspect
import ipaddress
import json
import os
import socket
import uuid
from pathlib import Path
from urllib.parse import urlsplit

import websockets


class CodexError(Exception):
    pass


class RpcError(CodexError):
    def __init__(self, method, error):
        self.code = error.get("code")
        super().__init__(f"{method}: {error.get('message', 'App Server rejected the request')}")


class Endpoint:
    def __init__(self, name, address):
        self.name = name
        self.address = address
        self.ws = None
        self.reader = None
        self.instance_id = None
        self.info = {}
        self.pending = {}
        self.sequence = 0
        self.socket_identity = None

    def _unix_path(self):
        if self.address == "daemon":
            home = Path(os.environ.get("CODEX_HOME", Path.home() / ".codex"))
            return home / "app-server-control/app-server-control.sock"
        if self.address.startswith("unix:///"):
            return Path(self.address[len("unix://"):])
        return None

    def _socket_identity(self):
        path = self._unix_path()
        if path is None:
            return None
        stat = path.stat()
        return (stat.st_dev, stat.st_ino)

    async def _open(self):
        path = self._unix_path()
        options = dict(open_timeout=4, close_timeout=1, max_size=32 * 1024 * 1024)
        if path is not None:
            return await websockets.unix_connect(str(path), uri="ws://localhost/", **options)
        uri = urlsplit(self.address)
        if uri.scheme != "ws" or uri.username or uri.password or uri.query or uri.fragment or uri.path not in ("", "/"):
            raise CodexError("Expected daemon, an absolute unix:// socket or a loopback ws:// address")
        ip = ipaddress.ip_address(uri.hostname or "")
        if not ip.is_loopback or not uri.port:
            raise CodexError("App Server must have a local loopback IP and an explicit port")
        # Use a connected socket so HTTP redirects and environment proxies cannot
        # redirect the local RPC client to another host.
        sock = socket.socket(socket.AF_INET6 if ip.version == 6 else socket.AF_INET)
        sock.setblocking(False)
        try:
            await asyncio.wait_for(asyncio.get_running_loop().sock_connect(sock, (str(ip), uri.port)), 4)
            if "proxy" in inspect.signature(websockets.connect).parameters:
                options["proxy"] = None
            return await websockets.connect(self.address, sock=sock, **options)
        except BaseException:
            sock.close()
            raise

    async def connect(self):
        try:
            identity = self._socket_identity()
            if self.reader and not self.reader.done() and self.socket_identity == identity:
                return
            await self.close()
            self.ws = await self._open()
            if self._socket_identity() != identity:
                raise CodexError("App Server socket changed during connection")
            self.socket_identity = identity
            self.reader = asyncio.create_task(self._receive())
            self.info = await self.rpc("initialize", {
                "clientInfo": {"name": "remote_devices_mcp", "version": "1"},
                "capabilities": {},
            })
            await self.ws.send(json.dumps({"method": "initialized"}))
            self.instance_id = uuid.uuid4().hex
        except Exception as exc:
            await self.close()
            if isinstance(exc, CodexError):
                raise
            raise CodexError(f"{self.name}: local App Server unavailable ({type(exc).__name__})") from exc

    async def _receive(self):
        try:
            async for raw in self.ws:
                packet = json.loads(raw)
                # Notifications (including status changes) need no reply. We
                # deliberately leave server approval requests to the local UI.
                if "method" in packet:
                    continue
                future = self.pending.get(packet.get("id"))
                if future is not None and not future.done():
                    future.set_result(packet)
        except Exception:
            pass
        finally:
            self.instance_id = None
            for future in self.pending.values():
                if not future.done():
                    future.set_exception(CodexError("App Server disconnected; check status before taking any further action"))

    async def rpc(self, method, params):
        if self.reader is None or self.reader.done():
            raise CodexError("App Server disconnected; refresh codex_sessions")
        self.sequence += 1
        seq = self.sequence
        future = asyncio.get_running_loop().create_future()
        self.pending[seq] = future
        try:
            await self.ws.send(json.dumps({"id": seq, "method": method, "params": params}))
            reply = await asyncio.wait_for(future, timeout=12)
        except (TimeoutError, OSError, websockets.exceptions.WebSocketException) as exc:
            await self.close()
            raise CodexError(f"{method}: reply lost; refresh sessions and check status before any further action") from exc
        finally:
            self.pending.pop(seq, None)
            if future.done() and not future.cancelled():
                future.exception()
        if "error" in reply:
            raise RpcError(method, reply["error"])
        if not isinstance(reply.get("result"), dict):
            raise CodexError(f"{method}: invalid App Server response")
        return reply["result"]

    async def close(self):
        self.instance_id = None
        if self.ws is not None:
            await self.ws.close()
        if self.reader is not None:
            await self.reader
        self.reader = self.ws = None
