"""Uygulama toplayicilari: Antigravity (konusma adimlarindan), Claude masaustu (yalniz uygulama duzeyi)."""
from __future__ import annotations

import glob
import sqlite3
from contextlib import closing
from pathlib import Path

import psutil

from ..common import (APPDATA, DONE, DONE_KEEP_SECONDS, ERROR, HOME, IDLE, LOCALAPPDATA,
                      STALE_SECONDS, UNKNOWN, WAITING, WORKING, clean_title, make_task,
                      newest_mtime, now_ts)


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


# Antigravity step statuses (CortexStepStatus in language_server's descriptor).
STEP_WORKING = {1, 2, 8, 11}   # pending, running, generating, queued
STEP_WAITING = 9               # waiting for the user (approval)
STEP_ERROR = 7


def _ro(db):
    """Read-only URI. Without a live -wal, open immutable so no -wal/-shm files are created."""
    return f"file:{db}?mode=ro" + ("" if db.with_name(db.name + "-wal").exists() else "&immutable=1")


def _antigravity_titles(base):
    try:
        with closing(sqlite3.connect(_ro(base / "conversation_summaries.db"), uri=True, timeout=1)) as conn:
            rows = conn.execute("SELECT conversation_id, title, preview FROM conversation_summaries "
                                "WHERE source != 'CORTEX_TRAJECTORY_SOURCE_CLI'").fetchall()
        return {cid: clean_title(title or preview or "") for cid, title, preview in rows}
    except sqlite3.Error:
        return {}


def _antigravity_steps(db):
    """Statuses of the newest steps, newest first; None if unreadable."""
    try:
        with closing(sqlite3.connect(_ro(db), uri=True, timeout=1)) as conn:
            return [s for s, in conn.execute("SELECT status FROM steps ORDER BY idx DESC LIMIT 3")]
    except sqlite3.Error:
        return None


def antigravity(now=None, running=None, base=None):
    """One row per Antigravity app conversation, from its own step log.

    File times alone are not activity: the CLI (quota checks, Hermes delegations) rewrites the
    shared summary files, so only per-conversation step databases count."""
    now = now or now_ts()
    base = Path(base) if base else HOME / ".gemini" / "antigravity"
    if running is None:
        running = _running(lambda n, e: n.lower() == "antigravity.exe")
    out, titles = [], None
    for db in (base / "conversations").glob("*.db"):
        wal = db.with_name(db.name + "-wal")
        try:
            last = newest_mtime([db] + ([wal] if wal.exists() and wal.stat().st_size else []))
        except OSError:
            continue
        if not last or now - last > DONE_KEEP_SECONDS:
            continue
        steps = _antigravity_steps(db)
        if not steps:
            continue
        if STEP_WAITING in steps:
            state, detail = WAITING, "Onayını bekliyor"
        elif steps[0] in STEP_WORKING:
            if now - last > STALE_SECONDS:
                if not running:
                    continue
                state, detail = UNKNOWN, "Uzun süredir adım yazmadı"
            else:
                state, detail = WORKING, "Çalışıyor"
        elif steps[0] == STEP_ERROR:
            state, detail = ERROR, "Son adım hata verdi"
        else:
            state, detail = DONE, "Tamamlandı"
        if titles is None:
            titles = _antigravity_titles(base)
        out.append(make_task(id=f"antigravity:{db.stem}", app="Antigravity",
                             title=titles.get(db.stem) or "Antigravity görevi", state=state,
                             last_activity_at=last, detail=detail))
    if not out and running:
        out.append(make_task(id="app:antigravity", app="Antigravity", title="Antigravity", state=IDLE,
                             detail="Açık; yakın zamanda görev yok", kind="app"))
    return out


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
