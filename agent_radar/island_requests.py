"""One permission at a time on the existing island, using a local Windows pipe."""
import json
import math
import os
import secrets
import threading
import time
from multiprocessing import AuthenticationError
from multiprocessing.connection import Listener

from .common import LOCALAPPDATA

ENDPOINT = LOCALAPPDATA / "agent-radar/island.json"
SCOPES = ("session", "localSettings", "projectSettings", "userSettings", "permanent")


def valid_always(lines):
    if (not isinstance(lines, list) or not 0 < len(lines) <= 8
            or not all(isinstance(x, list) and len(x) == 2 and isinstance(x[0], str) and len(x[0]) <= 300
                       and x[1] in SCOPES for x in lines)):
        return None
    return lines


class IslandRequests:
    def __init__(self, app):
        self.app = app
        self.serial = threading.Lock()
        self.guard = threading.Lock()
        self.ready = threading.Event()
        self.active = self.choice = None
        self.always = False

    def answer(self, key, choice):
        with self.guard:
            if (not key or key != self.active or self.ready.is_set()
                    or choice not in ("allow", "deny", "skip", "always")
                    or (choice == "always" and not self.always)):
                return False
            self.choice = choice
            self.ready.set()
            return True

    def unavailable(self):
        return (self.app.stop.is_set() or not self.app.ready.is_set()
                or self.app.cfg.get("privacy") or self.app.cfg.get("muted"))

    def ask(self, source, tool, text, deadline, disconnected, always=None):
        """always: display lines [[rule, scope], ...] when the agent accepts a standing rule."""
        detail = json.loads(text)
        if not isinstance(detail, dict):
            return "skip"
        if self.unavailable() or not math.isfinite(deadline):
            return "skip"
        with self.serial:
            if self.unavailable() or disconnected() or deadline <= time.monotonic()+1:
                return "skip"
            key = secrets.token_hex(16)
            with self.guard:
                self.ready.clear()
                self.active, self.choice, self.always = key, "skip", bool(always)
            data = dict(key=key, source=source, tool=tool, detail=detail,
                        seconds=deadline-time.monotonic(), always=always or None)
            try:
                self.app.js(f"AR.ask({json.dumps(data)})")
                while not self.ready.wait(.2):
                    if self.unavailable() or disconnected() or time.monotonic() >= deadline:
                        return "skip"
                if self.unavailable() or disconnected() or time.monotonic() >= deadline:
                    return "skip"
                return self.choice
            finally:
                with self.guard:
                    self.active = None
                self.app.js(f"AR.dismissAsk({json.dumps(key)})")

    def serve_client(self, conn):
        with conn:
            try:
                if not conn.poll(3):
                    return
                message = json.loads(conn.recv_bytes(512000))
                source, tool, text, deadline = message[:4]
                always = valid_always(message[4] if len(message) > 4 else None)
                if source not in ("Codex", "Claude Code") or not isinstance(tool, str) or not isinstance(text, str):
                    return

                def gone():
                    # The hook closes its end when the request was answered in the agent itself.
                    try:
                        return conn.poll()
                    except (OSError, EOFError):
                        return True

                answer = self.ask(source, tool, text, min(float(deadline), time.monotonic()+85), gone, always)
                conn.send_bytes(answer.encode("ascii"))
            except (OSError, EOFError, TypeError, ValueError):
                pass

    def serve(self):
        name, secret = secrets.token_hex(16), secrets.token_bytes(32)
        with Listener(r"\\.\pipe\agent-radar-" + name, family="AF_PIPE", authkey=secret) as listener:
            ENDPOINT.parent.mkdir(parents=True, exist_ok=True)
            temp = ENDPOINT.with_suffix(".tmp")
            temp.write_text(json.dumps({"id": name, "key": secret.hex()}), encoding="utf-8")
            os.replace(temp, ENDPOINT)
            while not self.app.stop.is_set():
                try:
                    conn = listener.accept()
                except (AuthenticationError, EOFError, OSError):
                    continue
                threading.Thread(target=self.serve_client, args=(conn,), daemon=True).start()
