"""Standalone PermissionRequest hook. Only stdout of this specific invocation carries a decision."""
import json
import os
from pathlib import Path
import re
import sys
import time

EDIT_TOOLS = ("Edit", "Write", "MultiEdit", "NotebookEdit")
SCOPES = ("session", "localSettings", "projectSettings", "userSettings")


def describe(request):
    if not isinstance(request, dict) or request.get("hook_event_name") != "PermissionRequest":
        return None
    tool, args = request.get("tool_name"), request.get("tool_input")
    if not isinstance(tool, str) or not re.fullmatch(r"[\w.:-]{1,150}", tool):
        return None
    if not isinstance(args, dict) or tool in ("AskUserQuestion", "ExitPlanMode"):
        return None
    data = {key: request[key] for key in ("cwd", "session_id", "turn_id", "tool_input") if key in request}
    text = json.dumps(data, ensure_ascii=False, indent=2)
    # Let the native prompt handle oversized requests and invisible direction changes.
    if len(text) > 32000 or re.search(r"[\u200b-\u200f\u202a-\u202e\u2066-\u2069]", text):
        return None
    return tool, text


def always_updates(source, request):
    """Permission updates matching Claude Code's own "don't ask again" option, or None.

    Codex rejects updatedPermissions today, so it only gets single decisions."""
    if source != "Claude Code" or not isinstance(request, dict):
        return None
    updates = request.get("permission_suggestions")
    if not updates and request.get("tool_name") in EDIT_TOOLS:
        # The edit dialog builds "allow all edits this session" itself instead of suggesting it.
        updates = [{"type": "setMode", "mode": "acceptEdits", "destination": "session"}]
    if (not isinstance(updates, list) or not updates or len(json.dumps(updates)) > 8000
            or not all(isinstance(u, dict) and u.get("destination") in SCOPES for u in updates)):
        return None
    if any(u.get("type") not in ("addRules", "setMode", "addDirectories")
           or u.get("behavior", "allow") != "allow" or u.get("mode") == "bypassPermissions" for u in updates):
        return None
    return updates


def summarize(updates):
    """Short, display-only lines for the island: [[text, destination], ...]."""
    lines = []
    for u in updates or ():
        if u["type"] == "addRules":
            for rule in u.get("rules") or ():
                if isinstance(rule, dict) and isinstance(rule.get("toolName"), str):
                    content = rule.get("ruleContent")
                    lines.append([rule["toolName"] + (f"({content})" if isinstance(content, str) else ""),
                                  u["destination"]])
        elif u["type"] == "setMode" and isinstance(u.get("mode"), str):
            lines.append(["mode:" + u["mode"], u["destination"]])
        elif u["type"] == "addDirectories":
            lines += [["dir:" + d, u["destination"]] for d in u.get("directories") or () if isinstance(d, str)]
    return [[text[:300], where] for text, where in lines[:8]]


def decision(choice, updates=None):
    if choice == "always" and updates:
        return {"hookSpecificOutput": {"hookEventName": "PermissionRequest",
                                       "decision": {"behavior": "allow", "updatedPermissions": updates}}}
    if choice not in ("allow", "deny"):
        return {}
    return {"hookSpecificOutput": {"hookEventName": "PermissionRequest", "decision": {"behavior": choice}}}


def parent_exited():
    """Probe for the process that started this hook (Claude's shell wrapper)."""
    if os.name != "nt":
        return lambda: False
    import ctypes
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.OpenProcess.restype = ctypes.c_void_p
    k32.OpenProcess.argtypes = (ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32)
    k32.WaitForSingleObject.argtypes = (ctypes.c_void_p, ctypes.c_uint32)
    handle = k32.OpenProcess(0x00100000, False, os.getppid())  # SYNCHRONIZE
    if not handle:
        return lambda: False
    return lambda: k32.WaitForSingleObject(handle, 0) == 0


class Transcript:
    """Notices when the same tool call was answered in the agent's own UI.

    Claude Code shows its native dialog alongside this hook; once that is answered, the
    transcript gets a tool_result for the pending tool_use."""

    TAIL = 4 * 1024 * 1024

    def __init__(self, request):
        path = request.get("transcript_path")
        self.path = Path(path) if isinstance(path, str) and path.endswith(".jsonl") else None
        self.tool, self.args = request.get("tool_name"), request.get("tool_input")
        self.offset, self.rest = None, b""
        self.uses, self.done, self.stale = {}, set(), None

    def read(self):
        with self.path.open("rb") as stream:
            size = stream.seek(0, 2)
            if self.offset is None or size < self.offset:
                self.offset, self.rest = max(0, size - self.TAIL), b""
                if self.offset:
                    stream.seek(self.offset)
                    stream.readline()  # skip the partial first line
                    self.offset = stream.tell()
            stream.seek(self.offset)
            data = self.rest + stream.read(size - self.offset)
            self.offset = size
        lines = data.split(b"\n")
        self.rest = lines.pop()
        return lines

    def scan(self):
        for line in self.read():
            try:
                event = json.loads(line)
                if event.get("type") == "call-started" and isinstance(event.get("toolUseId"), str):
                    # Written the moment the call is approved, long before a slow tool's result.
                    self.done.add(event["toolUseId"])
                    continue
                content = event["message"]["content"]
            except (ValueError, KeyError, TypeError, AttributeError):
                continue
            for part in content if isinstance(content, list) else ():
                if not isinstance(part, dict):
                    continue
                if part.get("type") == "tool_use" and part.get("name") == self.tool and part.get("id"):
                    self.uses[part["id"]] = part.get("input") == self.args
                elif part.get("type") == "tool_result" and part.get("tool_use_id"):
                    self.done.add(part["tool_use_id"])

    def settled(self):
        if not self.path:
            return False
        try:
            self.scan()
        except OSError:
            return False
        if self.stale is None:
            self.stale = set(self.done)  # calls already settled before this request
        fresh = [i for i in self.uses if i not in self.stale]
        # Prefer the exact call; a same-name call is the fallback when inputs are normalized.
        watch = [i for i in fresh if self.uses[i]] or fresh
        return any(i in self.done for i in watch)


def prompt(source, tool, text, always=None, settled=lambda: False):
    """Connect only to the local Radar instance. No separate UI or stored request."""
    from multiprocessing.connection import Client
    info = Path(os.environ["LOCALAPPDATA"]) / "agent-radar/island.json"
    endpoint = json.loads(info.read_text(encoding="utf-8"))
    if not re.fullmatch("[0-9a-f]{32}", endpoint["id"]):
        return None
    address = r"\\.\pipe\agent-radar-" + endpoint["id"]
    end = time.monotonic()+86
    with Client(address, family="AF_PIPE", authkey=bytes.fromhex(endpoint["key"])) as conn:
        conn.send_bytes(json.dumps([source, tool, text, end-1, always]).encode())
        while time.monotonic() < end:
            if conn.poll(.4):
                return conn.recv_bytes(16).decode("ascii")
            if settled():
                return None  # Closing the pipe takes the request off the island.
    return None


def run():
    if len(sys.argv) != 2 or sys.argv[1] not in ("Codex", "Claude Code"):
        return {}
    config = Path(os.environ["APPDATA"]) / "agent-radar/config.json"
    if config.exists() and json.loads(config.read_text(encoding="utf-8")).get("privacy"):
        return {}
    request = json.loads(sys.stdin.buffer.read(512000))
    spec = describe(request)
    if not spec:
        return {}
    updates = always_updates(sys.argv[1], request)
    parent, transcript = parent_exited(), Transcript(request)
    choice = prompt(sys.argv[1], *spec, summarize(updates) or None,
                    lambda: parent() or transcript.settled())
    return decision(choice, updates)


if __name__ == "__main__":
    try:
        answer = run()
    except Exception:
        answer = {}
    print(json.dumps(answer))
