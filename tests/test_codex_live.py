"""Real Gateway, WSS Node and local Codex. Only the model response is synthetic."""
from contextlib import ExitStack
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import shutil
import subprocess
import sys
import threading
import tempfile
import time

import pytest
from websockets.sync.client import unix_connect

from core import onboarding
from tests.test_onboarding_live import REPO, live_gateway


class LocalModel(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        request = self.rfile.read(int(self.headers["Content-Length"]))
        # The second task can only pass if the request contains the first local turn.
        if b"hold-for-interrupt" in request:
            self.server.long_turn_started.set()
            self.server.release_model.wait(timeout=10)
        text = "context-preserved" if b"laptop-marker-314" in request and b"continue-from-phone" in request else "local-first-turn"
        message = {"type": "message", "id": "msg_test", "role": "assistant",
                   "content": [{"type": "output_text", "text": text}]}
        response = {"id": "resp_test", "status": "completed", "output": [message]}
        events = [
            {"type": "response.created", "response": {"id": "resp_test", "status": "in_progress", "output": []}},
            {"type": "response.output_item.done", "output_index": 0, "item": message},
            {"type": "response.completed", "response": response},
        ]
        body = "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events).encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass  # turn/interrupt cancels the in-flight model request.


def rpc(ws, method, params):
    ws.send(json.dumps({"id": 1, "method": method, "params": params}))
    while True:
        reply = json.loads(ws.recv(timeout=10))
        if reply.get("id") == 1 and "method" not in reply:
            assert "error" not in reply, reply
            return reply["result"]


def stop(process):
    if process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(5)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()


@pytest.mark.skipif(os.name != "posix" or not shutil.which("codex"), reason="requires a local Unix Codex App Server")
def test_continue_an_open_laptop_session_through_mcp(live_gateway):
    base, env, tmp = live_gateway
    home = tmp / "codex-home"
    home.mkdir()
    node = tmp / "node"
    node.mkdir()
    with ExitStack() as stack:
        model = stack.enter_context(ThreadingHTTPServer(("127.0.0.1", 0), LocalModel))
        threading.Thread(target=model.serve_forever, daemon=True).start()
        stack.callback(model.shutdown)
        model.long_turn_started = threading.Event()
        model.release_model = threading.Event()
        stack.callback(model.release_model.set)
        (home / "config.toml").write_text(
            'model="local"\nmodel_provider="fixture"\napproval_policy="never"\nsandbox_mode="read-only"\n'
            '[model_providers.fixture]\nname="fixture"\nwire_api="responses"\nrequires_openai_auth=false\n'
            f'base_url="http://127.0.0.1:{model.server_port}/v1"\nsupports_websockets=false\n')
        # A short socket path also works when pytest temp paths approach AF_UNIX's limit.
        sockdir = stack.enter_context(tempfile.TemporaryDirectory(prefix="rhm-sock-"))
        endpoint = os.path.join(sockdir, "codex.sock")
        log = stack.enter_context((tmp / "codex-test.log").open("w"))
        def start_server():
            proc = subprocess.Popen([shutil.which("codex"), "app-server", "--listen", "unix://" + endpoint],
                                    cwd=tmp, stdout=log, stderr=log,
                                    env={"PATH": os.environ["PATH"], "HOME": str(tmp), "CODEX_HOME": str(home)})
            stack.callback(stop, proc)
            for _ in range(100):
                if os.path.exists(endpoint):
                    return proc
                assert proc.poll() is None, "isolated Codex exited during startup"
                time.sleep(.05)
            pytest.fail("isolated Codex did not open its socket")

        proc = start_server()
        laptop = stack.enter_context(unix_connect(endpoint, uri="ws://localhost/"))
        rpc(laptop, "initialize", {"clientInfo": {"name": "test_laptop", "version": "1"}, "capabilities": {}})
        laptop.send(json.dumps({"method": "initialized"}))
        thread = rpc(laptop, "thread/start", {"cwd": str(tmp)})["thread"]["id"]
        rpc(laptop, "turn/start", {"threadId": thread, "input": [{"type": "text", "text": "laptop-marker-314"}]})
        while json.loads(laptop.recv(timeout=10)).get("method") != "turn/completed":
            pass

        def approve(pending):
            onboarding.request_json(base, f"/v1/devices/pair/{pending['pair_code']}/approve",
                                    data={"username": "laptop"}, headers={"X-Admin-Token": "test-local-admin"})

        config = onboarding.pair(base, node, "laptop", open_browser=False, progress=approve)
        startup = "from core import paths; paths.config_dir=lambda: " + repr(str(node)) + "; from core import agent; agent.main()"
        agent = subprocess.Popen([sys.executable, "-c", startup], cwd=REPO, stdout=log, stderr=log,
                                 env=dict(env, MESH_CONFIG_FILE=str(node / "agent.env"), MESH_WORKSPACE=str(node),
                                          MESH_CODEX_ENDPOINTS=json.dumps({"laptop": "unix://" + endpoint})))
        stack.callback(stop, agent)
        onboarding.verify_device(base, config, timeout=12)

        def tool(name, args, *, expect_error=False):
            result = onboarding.request_json(base, "/mcp?user=laptop", headers={"Authorization": "Bearer " + config["MESH_LINK_KEY"]},
                data={"jsonrpc": "2.0", "method": "tools/call", "id": 1, "params": {"name": name, "arguments": args}})["result"]
            assert result["isError"] is expect_error, result
            if expect_error:
                return result
            return json.loads(result["content"][0]["text"])

        instance, = tool("codex_sessions", {})["instances"]
        assert any(session["thread_id"] == thread and session["loaded"] for session in instance["sessions"]), instance
        target = {"node_id": "laptop", "app_server_instance_id": instance["app_server_instance_id"], "thread_id": thread}
        sent = tool("codex_send", dict(target, text="continue-from-phone"))
        assert sent["accepted"] and not sent["restored"]
        for _ in range(30):
            status = tool("codex_status", dict(target, turn_id=sent["turn_id"]))
            if "context-preserved" in json.dumps(status):
                break
            time.sleep(.1)
        assert "context-preserved" in json.dumps(status), status
        history = tool("codex_history", target)
        assert "laptop-marker-314" in json.dumps(history) and "context-preserved" in json.dumps(history)

        # The closed laptop client and its server leave one saved thread in the same profile.
        laptop.close()
        stop(proc)
        start_server()
        instance, = tool("codex_sessions", {})["instances"]
        assert instance["app_server_instance_id"] != target["app_server_instance_id"]
        assert any(s["thread_id"] == thread and not s["loaded"] for s in instance["sessions"]), instance
        tool("codex_send", dict(target, text="stale"), expect_error=True)
        target["app_server_instance_id"] = instance["app_server_instance_id"]
        tool("codex_send", dict(target, text="without confirmation"), expect_error=True)
        resumed = tool("codex_send", dict(target, text="hold-for-interrupt", resume=True))
        assert resumed["accepted"] and resumed["restored"], resumed
        assert model.long_turn_started.wait(5), "restored turn did not reach the model"
        active = dict(target, turn_id=resumed["turn_id"])
        corrected = tool("codex_send", dict(active, mode="steer", text="adjust test"))
        assert corrected["turn_id"] == resumed["turn_id"]
        assert tool("codex_interrupt", active)["accepted"]
        model.release_model.set()
        for _ in range(30):
            status = tool("codex_status", active)
            if status["turn"]["status"] == "interrupted":
                break
            time.sleep(.1)
        assert status["turn"]["status"] == "interrupted", status
