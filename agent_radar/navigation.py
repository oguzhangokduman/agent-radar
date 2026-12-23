"""Task-specific destinations. The webview only supplies a task ID and action key."""
from __future__ import annotations

import json
import os
import re
import sqlite3
import subprocess
from contextlib import closing
from pathlib import Path

from .collectors import hermes

UUID = re.compile(r"[\da-f]{8}(?:-[\da-f]{4}){3}-[\da-f]{12}", re.I | re.ASCII)


def session_uri(task_id):
    source, _, sid = task_id.partition(":")
    if source == "hermes" and re.fullmatch(r"[a-zA-Z0-9_-]{1,160}", sid):
        return f"hermes://open/{sid}"
    if source == "codex" and UUID.fullmatch(sid):
        return f"codex://threads/{sid}"
    return ""


def registered(scheme):
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, scheme) as key:
            winreg.QueryValueEx(key, "URL Protocol")
        return True
    except (OSError, ImportError):
        return False


def actions(task, private=False):
    result = []
    uri = session_uri(task["id"])
    if uri and registered(uri.partition(":")[0]):
        result.append(uri.partition(":")[0])
    if task.get("output_file"):
        result.append("output")
    if not private and task["id"].startswith("hermes:") and task.get("state") == "waiting" and uri:
        result.append("permission")
    if not private and (task.get("transcript") or task["id"].startswith("hermes:")):
        result.append("reply")
    if not private and task["id"].startswith("claude-code:") and UUID.fullmatch(task["id"].split(":", 1)[1]):
        result.append("resume")
    return result


def hermes_permission(task, private, choice=None, token=None):
    if not task or "permission" not in actions(task, private):
        return False
    try:
        runtimes = hermes.DB_PATH.parent.glob("installs/*/environments/*/venv/Scripts/python.exe")
        python = max(runtimes, key=lambda p: p.stat().st_mtime)
        args = [str(python), "-I", str(Path(__file__).with_name("hermes_review.py")), task["id"].split(":", 1)[1]]
        if choice is not None:
            if choice not in ("once", "deny", "always") or not isinstance(token, str) or not re.fullmatch("[a-f0-9]{64}", token):
                return False
            args.extend((choice, token))
        out = subprocess.run(args, capture_output=True, timeout=16, check=True,
                             creationflags=subprocess.CREATE_NO_WINDOW)
        return json.loads(out.stdout)
    except (ValueError, OSError, subprocess.SubprocessError):
        return False


def _unquote_arg(value):
    if not isinstance(value, str):
        return ""
    s = value.strip()
    if len(s) >= 2 and s[0] == '"' and s[-1] == '"':
        try:
            decoded = json.loads(s)
            if isinstance(decoded, str):
                return decoded.strip()
        except ValueError:
            pass
    return s


def _send_message_text(event):
    calls = event.get("tool_calls")
    if not isinstance(calls, list):
        return ""
    for call in reversed(calls):
        if not isinstance(call, dict) or call.get("name") != "send_message":
            continue
        args = call.get("args")
        if isinstance(args, dict):
            msg = _unquote_arg(args.get("Message") or args.get("message") or "")
            if msg:
                return msg
    return ""


def last_reply(task):
    if task["id"].startswith("hermes:"):
        with closing(hermes._connect(hermes.DB_PATH)) as conn:
            row = conn.execute("SELECT substr(content,1,2001) FROM messages WHERE session_id=? "
                               "AND role='assistant' AND length(trim(content))>0 ORDER BY id DESC LIMIT 1",
                               (task["id"].partition(":")[2],)).fetchone()
            return row[0] if row and isinstance(row[0], str) else ""
    with Path(task["transcript"]).open("rb") as stream:
        size = stream.seek(0, 2)
        stream.seek(max(0, size - 1024 * 1024))
        lines = stream.read().splitlines()
    is_subagent = bool(task.get("parent_id"))
    fallback_text = ""
    for line in reversed(lines):
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if not isinstance(event, dict):
            continue
        if event.get("type") == "PLANNER_RESPONSE":
            if is_subagent:
                sent = _send_message_text(event)
                if sent:
                    return sent
            text = event.get("content")
            if isinstance(text, str) and text.strip():
                if not is_subagent:
                    return text.strip()
                if not fallback_text:
                    fallback_text = text.strip()
            continue
        msg = event.get("payload") if event.get("type") == "response_item" else event.get("message")
        if not isinstance(msg, dict) or msg.get("role") != "assistant":
            continue
        content = msg.get("content")
        if isinstance(content, list):
            content = "\n".join(p["text"] for p in content if isinstance(p, dict)
                                and p.get("type") in ("text", "output_text") and isinstance(p.get("text"), str))
        if isinstance(content, str) and content.strip():
            return content.strip()
    return fallback_text


def perform(task, action, private=False):
    if not task or action not in actions(task, private):
        return False
    try:
        if action == "permission":
            return hermes_permission(task, private)
        if action == "resume":
            return "claude --resume " + task["id"].split(":", 1)[1]
        if action == "reply":
            text = last_reply(task)
            return text[:2000] + ("…" if len(text) > 2000 else "")
        if action == "output":
            path = Path(task["output_file"])
            if not path.is_file() or path.resolve() != path:
                return False
            os.startfile(str(path))
        else:
            os.startfile(session_uri(task["id"]))
        return True
    except (OSError, sqlite3.Error, ValueError, RuntimeError):
        return False
