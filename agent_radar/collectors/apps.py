"""Uygulama duzeyi ('acik ama ne yaptigi okunamiyor') toplayicilar: Antigravity, Claude masaustu."""
from __future__ import annotations

import glob
import os
from pathlib import Path

import psutil

from ..common import (APPDATA, HOME, IDLE, LOCALAPPDATA, STALE_SECONDS, UNKNOWN,
                      existing_path, make_task, newest_mtime, now_ts)


def _running(match) -> bool:
    try:
        for p in psutil.process_iter(["name", "exe"]):
            try:
                if match(p.info.get("name") or "", (p.info.get("exe") or "")):
                    return True
            except (psutil.Error, OSError):
                continue
    except Exception:
        return False
    return False


def _state(running, last, now, label):
    age = (now - last) if last else None
    if age is not None and age <= STALE_SECONDS:
        return UNKNOWN, f"{label}: son etkinlik var, ne yaptığı bilinmiyor"
    if running:
        return IDLE, "Açık; yakın zamanda etkinlik yok"
    return None, ""


def antigravity(now=None, running=None, base=None):
    now = now or now_ts()
    base = Path(base) if base else HOME / ".gemini" / "antigravity"
    last = newest_mtime([base / "conversation_summaries.db", base / "agyhub_summaries_proto.pb",
                         base / "conversation_summaries.db-wal"])
    if running is None:
        running = _running(lambda n, e: n.lower() in ("antigravity.exe", "agy.exe"))
    state, detail = _state(running, last, now, "Antigravity")
    if not state:
        return []
    return [make_task(id="app:antigravity", app="Antigravity", title="Antigravity", state=state,
                      last_activity_at=last, detail=detail, open_path=existing_path(base), kind="app")]


def _claude_desktop_dirs():
    dirs = [APPDATA / "Claude"]
    dirs += [Path(p) / "LocalCache" / "Roaming" / "Claude"
             for p in glob.glob(str(LOCALAPPDATA / "Packages" / "Claude_*"))]
    return [d for d in dirs if d.exists()]


def claude_desktop(now=None, running=None, dirs=None):
    now = now or now_ts()
    dirs = _claude_desktop_dirs() if dirs is None else [Path(d) for d in dirs]
    cand = []
    for d in dirs:
        cand += glob.glob(str(d / "logs" / "*.log")) + glob.glob(str(d / "*.json"))
    last = newest_mtime(cand)
    if running is None:
        running = _running(lambda n, e: n.lower() == "claude.exe" and "windowsapps" in e.lower())
    state, detail = _state(running, last, now, "Claude masaüstü")
    if not state:
        return []
    return [make_task(id="app:claude-desktop", app="Claude masaüstü", title="Claude masaüstü",
                      state=state, last_activity_at=last,
                      detail=detail + " (sohbet ayrıntısı okunamıyor)", kind="app")]
