"""MCP tool schemas shared by the Gateway, tunnel node and standalone server."""

from typing import Any, Dict, List, Optional, Tuple

TUNNEL_CALL_TIMEOUT = 28
CODEX_MUTATIONS = frozenset({"codex_send", "codex_interrupt"})

DEVICE_CONTROL_ACTIONS: Tuple[str, ...] = (
    "torch", "vibrate", "volume", "volume_get", "brightness", "tts_speak", "toast",
    "notify", "notify_list", "notify_remove", "clipboard_get", "clipboard_set",
    "media", "media_scan", "wakelock", "download", "open", "share", "dialog", "wallpaper",
)
DEVICE_CAPTURE_ACTIONS: Tuple[str, ...] = (
    "camera_list", "camera_photo", "mic_record_start", "mic_record_stop",
    "mic_record_status", "location", "fingerprint", "usb_list", "usb_access",
    "infrared_frequencies", "infrared_transmit",
)
DEVICE_MESSAGES_ACTIONS: Tuple[str, ...] = (
    "sms_list", "sms_send", "call_log", "contacts", "call",
)

#: Audio streams termux-volume understands.
DEVICE_STREAMS = ("music", "call", "alarm", "notification", "ring", "system")


def _schema(properties: Dict[str, Any], required: Optional[List[str]] = None) -> Dict[str, Any]:
    schema: Dict[str, Any] = {"type": "object", "properties": properties}
    if required:
        schema["required"] = required
    schema["additionalProperties"] = False
    return schema


_ANNOT_READ_ONLY = {
    "readOnlyHint": True, "destructiveHint": False,
    "idempotentHint": True, "openWorldHint": False,
}
_ANNOT_WRITE = {
    "readOnlyHint": False, "destructiveHint": False,
    "idempotentHint": False, "openWorldHint": False,
}
_ANNOT_PUBLISH = dict(_ANNOT_WRITE, openWorldHint=True)
_ANNOT_DESTRUCTIVE = dict(_ANNOT_WRITE, destructiveHint=True)

TOOL_ANNOTATIONS = {
    "mesh_status": _ANNOT_READ_ONLY,
    "system_info": _ANNOT_READ_ONLY,
    "system_vitals": _ANNOT_READ_ONLY,
    "get_orchestration_skill": _ANNOT_READ_ONLY,
    "list_dir": _ANNOT_READ_ONLY,
    "read_file": _ANNOT_READ_ONLY,
    "grep_search": _ANNOT_READ_ONLY,
    "glob_find": _ANNOT_READ_ONLY,
    "job_output": _ANNOT_READ_ONLY,
    "job_list": _ANNOT_READ_ONLY,
    "share_list": _ANNOT_READ_ONLY,
    "device_info": _ANNOT_READ_ONLY,
    "bash_exec": dict(_ANNOT_DESTRUCTIVE, openWorldHint=True),
    "run_job": dict(_ANNOT_DESTRUCTIVE, openWorldHint=True),
    "write_file": _ANNOT_WRITE,
    "edit_file": _ANNOT_WRITE,
    "job_kill": _ANNOT_WRITE,
    "device_control": _ANNOT_WRITE,
    "device_capture": _ANNOT_WRITE,
    "device_messages": dict(_ANNOT_WRITE, openWorldHint=True),
    "share_file": _ANNOT_PUBLISH,
    "serve_dir": _ANNOT_PUBLISH,
    "unshare": _ANNOT_WRITE,
    "mesh_update": _ANNOT_DESTRUCTIVE,
    "codex_sessions": _ANNOT_READ_ONLY,
    "codex_status": _ANNOT_READ_ONLY,
    "codex_history": _ANNOT_READ_ONLY,
    "codex_send": dict(_ANNOT_DESTRUCTIVE, openWorldHint=True),
    "codex_interrupt": _ANNOT_WRITE,
}

SYSTEM_TOOLS: List[Dict[str, Any]] = [
    {
        "name": "mesh_status",
        "title": "Mesh Status",
        "description": ("Confirm this node is reachable. Call this first if you think the host is "
                        "offline; it reports live evidence from the host itself, plus what kind "
                        "of machine answered (device_class, scenario) and its battery level."),
        "inputSchema": _schema({}),
    },
    {
        "name": "system_info",
        "title": "System Info",
        "description": ("One-call host summary: OS, desktop, user, home, disks, memory, load, "
                        "top processes, the current wallpaper, and the device blocks - "
                        "battery and charging, network and signal, language, time, timezone, "
                        "CPU, RAM, storage, cameras, microphones and sensors. On a phone it "
                        "reads Android through the termux-api commands; on a laptop it reads "
                        "the local system. Every device block carries available/source, and a "
                        "block the platform cannot answer says why instead of showing a zero."),
        "inputSchema": _schema({}),
    },
    {
        "name": "system_vitals",
        "title": "System Vitals",
        "description": ("Retrieve CPU, RAM and disk metrics of the local host, plus the "
                        "battery block (and thermal sensors where the platform exposes them)."),
        "inputSchema": _schema({}),
    },
    {
        "name": "get_orchestration_skill",
        "title": "Get Orchestration Skill",
        "description": "Load the current Remote Harness orchestration skill and rules.",
        "inputSchema": _schema({}),
    },
    {
        "name": "list_dir",
        "title": "List Directory",
        "description": "List files and directories at the given path (workspace by default).",
        "inputSchema": _schema({"path": {"type": "string", "description": "Directory or file path."}}),
    },
    {
        "name": "bash_exec",
        "title": "Execute Bash Command",
        "description": (
            "Run a system command on the node. The shell matches the host, not this "
            "tool's name: run system_info and read command_shell first (bash on Linux/macOS, "
            "PowerShell or cmd.exe on Windows) and write the command for that shell. "
            "For long or mutating commands use run_job, then page its saved output with job_output. "
            "Each bash_exec call executes the command again, including calls with a cursor."
        ),
        "inputSchema": _schema(
            {
                "command": {"type": "string", "description": "Shell command to execute."},
                "cwd": {"type": "string", "description": "Launch directory (default workspace); relative paths resolve against the workspace."},
                "timeout_sec": {"type": "integer", "description": "Timeout in seconds (1-120, default 25)."},
                "max_chars": {"type": "integer", "description": "Maximum characters per response."},
                "cursor": {"type": "integer", "description": "Character offset to continue from."},
            },
            ["command"],
        ),
    },
    {
        "name": "read_file",
        "title": "Read File",
        "description": (
            "Read a text file with %4d | line numbers, optionally restricted to a line range. "
            "Supports max_chars/cursor pagination."
        ),
        "inputSchema": _schema(
            {
                "path": {"type": "string", "description": "File path to read."},
                "start_line": {"type": "integer", "description": "First line (1-based)."},
                "end_line": {"type": "integer", "description": "Last line (inclusive)."},
                "max_chars": {"type": "integer", "description": "Maximum characters per response."},
                "cursor": {"type": "integer", "description": "Character offset to continue from."},
            },
            ["path"],
        ),
    },
    {
        "name": "write_file",
        "title": "Write File",
        "description": (
            "Atomically create or overwrite a file (tmp file + os.replace). On Windows the "
            "optional mode is not honoured (no POSIX permission bits) and the result says so."
        ),
        "inputSchema": _schema(
            {
                "path": {"type": "string", "description": "File path to write."},
                "content": {"type": "string", "description": "Full file content."},
                "create_dirs": {"type": "boolean", "description": "Create parent directories (default true)."},
                "mode": {"type": "string",
                         "description": "Octal file mode, e.g. \"0644\". POSIX only; ignored on Windows."},
            },
            ["path", "content"],
        ),
    },
    {
        "name": "edit_file",
        "title": "Edit File",
        "description": (
            "Replace an exact substring in a file. old_string must match exactly once unless "
            "replace_all is set. Optional expected_sha256 guards against overwriting a file "
            "that changed since it was read."
        ),
        "inputSchema": _schema(
            {
                "path": {"type": "string", "description": "File path to edit."},
                "old_string": {"type": "string", "description": "Exact text to replace."},
                "new_string": {"type": "string", "description": "Replacement text."},
                "expected_sha256": {"type": "string", "description": "Expected current sha256 of the file."},
                "replace_all": {"type": "boolean", "description": "Replace every occurrence."},
            },
            ["path", "old_string", "new_string"],
        ),
    },
    {
        "name": "grep_search",
        "title": "Grep Search",
        "description": "Recursively search file contents; skips binary files and heavy directories.",
        "inputSchema": _schema(
            {
                "pattern": {"type": "string", "description": "Regular expression (or literal text with fixed)."},
                "path": {"type": "string", "description": "Root directory or file (default workspace)."},
                "glob": {"type": "string", "description": "File name filter, e.g. *.py."},
                "limit": {"type": "integer", "description": "Maximum matches (1-1000, default 200)."},
                "ignore_case": {"type": "boolean", "description": "Case-insensitive search."},
                "fixed": {"type": "boolean", "description": "Treat pattern as literal text."},
                "context": {"type": "integer", "description": "Context lines around each match."},
            },
            ["pattern"],
        ),
    },
    {
        "name": "glob_find",
        "title": "Glob Find",
        "description": "Find files by glob pattern (* and **).",
        "inputSchema": _schema(
            {
                "pattern": {"type": "string", "description": "Glob pattern, e.g. **/*.py."},
                "path": {"type": "string", "description": "Root directory (default workspace)."},
            },
            ["pattern"],
        ),
    },
    {
        "name": "run_job",
        "title": "Run Background Job",
        "description": "Start a system command in the background; returns a job_id for job_output/job_kill. "
                       "On an Android/Termux node the job's wake lock is taken automatically so "
                       "Android does not freeze it while the screen is off.",
        "inputSchema": _schema(
            {
                "command": {"type": "string", "description": "Shell command to run in the background."},
                "cwd": {"type": "string", "description": "Working directory (default workspace)."},
            },
            ["command"],
        ),
    },
    {
        "name": "job_output",
        "title": "Job Output",
        "description": "Read a background job's output, optionally waiting up to 20 s for completion.",
        "inputSchema": _schema(
            {
                "job_id": {"type": "string", "description": "Job id returned by run_job."},
                "wait_ms": {"type": "integer", "description": "Milliseconds to wait (0-20000)."},
                "max_chars": {"type": "integer", "description": "Maximum stdout characters per response."},
                "cursor": {"type": "integer", "description": "stdout character offset to continue from."},
            },
            ["job_id"],
        ),
    },
    {
        "name": "job_kill",
        "title": "Job Kill",
        "description": "Terminate a running background job.",
        "inputSchema": _schema(
            {
                "job_id": {"type": "string", "description": "Job id returned by run_job."},
                "signal": {"type": "string", "description": "TERM (default), KILL, INT, HUP or QUIT."},
            },
            ["job_id"],
        ),
    },
    {
        "name": "job_list",
        "title": "Job List",
        "description": "List recent background jobs, newest first (20 by default, max 50).",
        "inputSchema": _schema({
            "limit": {"type": "integer", "description": "How many jobs to return (1-50, default 20)."},
        }),
    },
    {
        "name": "mesh_update",
        "title": "Mesh Update (self-update)",
        "description": (
            "Report, check for, or install a newer release of this node's own code from "
            "GitHub. action=status reads local state without network; action=check asks "
            "GitHub Releases; action=apply downloads the release payload, verifies its "
            "published SHA-256, installs it with a rollback backup and restarts the agent "
            "(the tunnel drops for a few seconds; the tool result is still sent first). "
            "Use status or check first, and apply only when the operator wants this node "
            "updated now."
        ),
        "inputSchema": _schema({
            "action": {"type": "string", "enum": ["status", "check", "apply"],
                       "description": "What to do (default: status)."},
            "force": {"type": "boolean",
                      "description": "Ignore the check interval and the failed-apply backoff."},
            "offline": {"type": "boolean",
                        "description": "check: report the cached answer without touching the network."},
            "restart": {"type": "boolean",
                        "description": "apply: restart the node afterwards (default true)."},
        }),
    },
    {
        "name": "device_info",
        "title": "Device Info",
        "description": (
            "One-call report for the device this node runs on: battery and charging, "
            "network interfaces with Wi-Fi and cellular signal strength, language, time and "
            "timezone, CPU, RAM, storage, cameras, microphones, sensors and what the platform "
            "can actually reach. On an Android/Termux node it reads the phone through the "
            "termux-api commands; on a laptop or desktop it reads the local system. Every "
            "section carries available/source, so 'not exposed here' is never reported as a "
            "zero - and on a non-phone the phone-only sections explain themselves instead of "
            "failing. Use device_control, device_capture or device_messages to act."
        ),
        "inputSchema": _schema({
            "section": {"type": "string",
                        "enum": ["summary", "all", "device", "battery", "network", "locale",
                                 "time", "hardware", "storage", "cameras", "microphones",
                                 "sensors", "capabilities"],
                        "description": "Which blocks to return (default: all)."},
            "sensor": {"type": "string",
                       "description": "Name one sensor to take a single live sample from "
                                      "(Android only; needs a name from the sensors block)."},
            "fresh": {"type": "boolean",
                      "description": "Bypass the short-lived cache (default false)."},
            "quick": {"type": "boolean",
                      "description": "Skip the slow sections: network, cameras, microphones, "
                                     "sensors (default false)."},
        }),
    },
    {
        "name": "device_control",
        "title": "Device Control",
        "description": (
            "Reversible actions on the node's own device: torch, vibrate, volume, screen "
            "brightness, text-to-speech, toast, notifications, clipboard, media playback, "
            "media scan, wake lock, download, opening or sharing a file, a text dialog and "
            "the wallpaper. Each action is a fixed termux-api command on Android and an "
            "explained no-op elsewhere; the result names the command and its argv so nothing "
            "is guessed. Nothing here is destructive, and all of it is refused when the node "
            "runs with MESH_READ_ONLY=1."
        ),
        "inputSchema": _schema({
            "action": {"type": "string",
                       "enum": list(DEVICE_CONTROL_ACTIONS),
                       "description": "Action to perform."},
            "on": {"type": "boolean", "description": "torch: true lights it, false puts it out."},
            "value": {"type": "integer",
                      "description": "vibrate: milliseconds; volume: level 0-15; brightness: 0-255."},
            "stream": {"type": "string", "enum": list(DEVICE_STREAMS),
                       "description": "volume: which audio stream (default music)."},
            "text": {"type": "string",
                     "description": "tts_speak/toast/notify/clipboard_set/dialog body; media: "
                                    "play|pause|stop|info."},
            "title": {"type": "string", "description": "notify/dialog: heading text."},
            "id": {"type": "string",
                   "description": "notify_remove: the id the notification was posted with."},
            "url": {"type": "string", "description": "download/open/wallpaper: URL to use."},
            "path": {"type": "string",
                     "description": "open/share/media/download/media_scan/wallpaper: file on the node."},
            "state": {"type": "string", "enum": ["acquire", "release", "status"],
                      "description": "wakelock: what to do (default status)."},
            "timeout_sec": {"type": "integer",
                            "description": "dialog: seconds to wait for the person (5-120, default 30)."},
        }, ["action"]),
    },
    {
        "name": "device_capture",
        "title": "Device Capture",
        "description": (
            "Camera, microphone, location, fingerprint, USB and infrared actions. These "
            "observe the physical world or authenticate the person holding the phone, but "
            "client approval settings apply in addition to device permissions; the "
            "guard is the node's own switch (MESH_DEVICE, MESH_DEVICE_ACTIONS, "
            "MESH_READ_ONLY), which refuses a call before any command runs. A photo or a "
            "recording is written to the node's capture directory and is never uploaded "
            "anywhere by itself; "
            "fingerprint returns only the verdict, never biometric data; USB access requests "
            "permission and returns the descriptor but deliberately refuses to run a program "
            "for you; and on Android 11+ the Termux:API app has to be in the foreground for a "
            "recording."
        ),
        "inputSchema": _schema({
            "action": {"type": "string",
                       "enum": list(DEVICE_CAPTURE_ACTIONS),
                       "description": "Capture action to perform."},
            "camera_id": {"type": "integer",
                          "description": "camera_photo: id from camera_list (default 0)."},
            "path": {"type": "string",
                     "description": "camera_photo/mic_record_start: output file (default: the "
                                    "node's capture directory); usb_access: device path from "
                                    "usb_list."},
            "seconds": {"type": "integer",
                        "description": "mic_record_start: recording length limit in seconds."},
            "provider": {"type": "string", "enum": ["gps", "network", "passive"],
                         "description": "location: which Android provider to use (default gps)."},
            "frequency": {"type": "integer",
                          "description": "infrared_transmit: carrier frequency in Hz."},
            "pattern": {"type": "string",
                        "description": "infrared_transmit: durations in microseconds, e.g. "
                                       "1000,2000,1000."},
        }, ["action"]),
    },
    {
        "name": "device_messages",
        "title": "Device Messages",
        "description": (
            "SMS, call log, contacts and placing a call. This is private data about the person "
            "who owns the phone, so the node refuses "
            "until its operator enables it with MESH_DEVICE_PIM=1. The refusal names the flag "
            "and the Android permissions to grant, so the answer is an instruction rather than "
            "a dead end. Sending an SMS and placing a call are also refused under "
            "MESH_READ_ONLY=1."
        ),
        "inputSchema": _schema({
            "action": {"type": "string", "enum": list(DEVICE_MESSAGES_ACTIONS),
                       "description": "Message or PIM action to perform."},
            "number": {"type": "string", "description": "sms_send/call: recipient number."},
            "text": {"type": "string", "description": "sms_send: message body."},
            "limit": {"type": "integer", "description": "How many records (1-50, default 10)."},
            "offset": {"type": "integer", "description": "Record offset, for paging."},
            "type": {"type": "string",
                     "description": "sms_list/call_log: filter, e.g. inbox/sent or "
                                    "incoming/outgoing/missed."},
            "query": {"type": "string", "description": "contacts: filter by name or number."},
        }, ["action"]),
    },
    {
        "name": "share_file",
        "title": "Share File (public URL)",
        "description": (
            "Publish ONE local file on the internet through the Mesh gateway. The file is copied "
            "into the node's share root and a public HTTPS link is returned on the shared domain: "
            "https://<shared-domain>/<node>/<name>-<random>/<filename>. Anyone who has the link can "
            "read the file (the random part of the path is the credential), so treat the link like a "
            "password. The node must be connected to the Mesh gateway for the link to work. Use "
            "share_list to see active shares and unshare to revoke one."
        ),
        "inputSchema": _schema(
            {
                "path": {"type": "string", "description": "Path of the local file to publish."},
                "name": {"type": "string",
                         "description": "Human name in the URL (default: the file name without extension)."},
                "overwrite": {"type": "boolean",
                              "description": "Replace an existing share with the same name (default false)."},
            },
            ["path"],
        ),
    },
    {
        "name": "serve_dir",
        "title": "Serve Directory (public URL)",
        "description": (
            "Start a static web server for a local directory and return its public HTTPS link: "
            "https://<shared-domain>/<node>/<name>-<random>/. The directory is served in place "
            "(no copy): index.html is used when present, otherwise a directory listing is shown. "
            "Serving is read-only (GET/HEAD only) and the random path segment is the credential. "
            "Use unshare to stop the server; the directory itself is never deleted."
        ),
        "inputSchema": _schema(
            {
                "path": {"type": "string", "description": "Local directory to serve."},
                "name": {"type": "string",
                         "description": "Human name in the URL (default: the directory name)."},
            },
            ["path"],
        ),
    },
    {
        "name": "share_list",
        "title": "Share List",
        "description": "List active public shares with their URLs, roots and whether the local server is running.",
        "inputSchema": _schema({}),
    },
    {
        "name": "unshare",
        "title": "Unshare (revoke URL)",
        "description": (
            "Stop a public share and revoke its link. Accepts the share name, its slug or the full "
            "URL. A file share also deletes the copy that was made in the share root; a served "
            "directory is left untouched on disk."
        ),
        "inputSchema": _schema(
            {"name": {"type": "string", "description": "Share name, slug or public URL from share_list."}},
            ["name"],
        ),
    },
]


_SESSION = {
    "node_id": {"type": "string", "description": "Node ID returned by codex_sessions."},
    "app_server_instance_id": {"type": "string", "description": "Instance ID returned by codex_sessions."},
    "thread_id": {"type": "string", "description": "Thread ID on that instance."},
}
_PAGE = {
    "cursor": {"type": "string", "description": "Continuation cursor from the previous page."},
    "limit": {"type": "integer", "minimum": 1, "maximum": 100, "description": "Maximum results per page."},
}
_TURN_ID = {"type": "string", "description": "Exact turn ID from codex_send or codex_status."}

CODEX_TOOLS = [
    {
        "name": "codex_sessions",
        "description": ("List sessions on this node, paged per App Server instance. Use the returned "
                        "address for further calls. Ask the user to choose if several sessions match."),
        "inputSchema": _schema(_PAGE),
    },
    {
        "name": "codex_history",
        "description": ("Read a page of history. For a long page, append successive items_json_fragment strings "
                        "in offset order using next_cursor until total_chars is reached."),
        "inputSchema": _schema({**_SESSION, **_PAGE}, list(_SESSION)),
    },
    {
        "name": "codex_status",
        "description": "Read progress, result, errors and approval state for a Codex thread or turn.",
        "inputSchema": _schema({**_SESSION, "turn_id": _TURN_ID}, list(_SESSION)),
    },
    {
        "name": "codex_send",
        "description": ("Give work to the selected Codex thread through its App Server. Use mode=start "
                        "for a new turn or mode=steer with turn_id for an explicit correction. Poll codex_status "
                        "for the result. If delivery is uncertain, check status before any further action. "
                        "If the session is unavailable, report that to the user and stop."),
        "inputSchema": _schema({
            **_SESSION,
            "text": {"type": "string", "minLength": 1, "description": "Task or correction for Codex."},
            "mode": {"type": "string", "enum": ["start", "steer"], "default": "start"},
            "turn_id": _TURN_ID,
            "resume": {"type": "boolean", "default": False,
                       "description": ("Restore a saved thread only after the user explicitly confirms "
                                       "that its original client is closed and wants to continue it.")},
        }, [*_SESSION, "text"]),
    },
    {
        "name": "codex_interrupt",
        "description": "Interrupt the identified active turn while keeping its Codex thread and App Server.",
        "inputSchema": _schema({**_SESSION, "turn_id": _TURN_ID}, [*_SESSION, "turn_id"]),
    },
]

TOOLS = SYSTEM_TOOLS + CODEX_TOOLS
for spec in TOOLS:
    spec["annotations"] = dict(TOOL_ANNOTATIONS[spec["name"]])
