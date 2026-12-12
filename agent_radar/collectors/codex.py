"""Codex: ~/.codex/sessions/YYYY/MM/DD/rollout-*.jsonl (salt okunur)."""
from __future__ import annotations

import json
import re
from datetime import datetime, timedelta
from pathlib import Path
from ..activity import tools_recent

from ..common import (DONE, FRESH_SECONDS, HOME, IDLE, STALE_SECONDS, UNKNOWN, WAITING,
                      WORKING, active_seconds_from_ts, clean_title, existing_path,
                      make_task, now_ts, parse_iso)

SESSIONS = HOME / ".codex" / "sessions"
TS_RE = re.compile(rb'"timestamp":"([^"]+)"')
TAIL_BYTES = 256 * 1024
_cache: dict = {}


def _request(text):
    text = (text or "").split("## My request:")[-1].strip()
    if text.startswith(("<", "# Files mentioned by the user:")):
        return ""
    return clean_title(text.strip("* "))


def _head(path):
    cwd, title, sid, parent = "", "", "", ""
    with open(path, "rb") as f:
        for i, raw in enumerate(f):
            if i > 120:
                break
            try:
                d = json.loads(raw)
            except ValueError:
                continue
            p = d.get("payload") or {}
            if d.get("type") == "session_meta":
                cwd, sid = p.get("cwd", "") or "", p.get("id", "") or ""
                source = p.get("source")
                if isinstance(source, dict) and isinstance(source.get("subagent"), dict):
                    spawn = source["subagent"].get("thread_spawn")
                    if isinstance(spawn, dict):
                        parent = spawn.get("parent_thread_id")
            elif not title and d.get("type") == "event_msg" and p.get("type") == "user_message":
                title = _request(p.get("message"))
            elif not title and d.get("type") == "response_item" and p.get("type") == "message" \
                    and p.get("role") == "user":
                for c in p.get("content") or []:
                    t = (c.get("text") or "").strip() if isinstance(c, dict) else ""
                    if t and not t.startswith("<"):
                        title = _request(t)
                        break
            if cwd and title:
                break
    return cwd, title, sid, parent


def _tail(path, size):
    with open(path, "rb") as f:
        f.seek(max(0, size - TAIL_BYTES))
        lines = f.read().split(b"\n")
    turn, model, request = None, "", ""
    tools = []
    for raw in reversed(lines):
        if not raw.startswith(b"{"):
            continue
        try:
            d = json.loads(raw)
        except ValueError:
            continue
        p = d.get("payload") or {}
        t = p.get("type") if d.get("type") == "event_msg" else d.get("type")
        if d.get("type") == "response_item" and p.get("type") in ("function_call", "custom_tool_call") and len(tools) < 8:
            tools.append((p.get("name"), p.get("arguments") or p.get("input")))
        if t == "user_message" and not request:
            request = _request(p.get("message"))
        if d.get("type") == "turn_context" and not model:
            model = p.get("model", "") or ""
        if turn is None:
            if t and "approval_request" in str(t):
                turn = "ask"
            elif t == "task_started":
                turn = "running"
            elif t in ("task_complete", "turn_aborted", "shutdown_complete"):
                turn = "ended"
        if turn and model and request:
            break
    return turn, model, request, tools


def _meta(path, mtime, size):
    hit = _cache.get(str(path))
    if hit and hit[0] == (mtime, size):
        return hit[1]
    cwd, title, sid, parent = _head(path)
    stamps = []
    if size < 80 * 1024 * 1024:
        with open(path, "rb") as f:
            for raw in f:
                m = TS_RE.search(raw)
                if m:
                    t = parse_iso(m.group(1).decode("ascii", "ignore"))
                    if t:
                        stamps.append(t)
    turn, model, request, tools = _tail(path, size)
    title = request or title
    meta = {"cwd": cwd, "title": title, "sid": sid, "turn": turn, "model": model,
            "started": min(stamps) if stamps else None,
            "active": active_seconds_from_ts(stamps) if stamps else None}
    meta["activity"] = tools_recent(tools)
    if parent:
        meta["activity"]["parent_id"] = f"codex:{parent}"
    _cache[str(path)] = ((mtime, size), meta)
    return meta


def classify(turn, age):
    if turn == "ask" and age <= 2 * 3600:
        return WAITING, "onay bekliyor"
    if turn == "ended":
        return (DONE, "tur bitti") if age <= 1800 else (IDLE, "")
    if turn == "running":
        if age <= FRESH_SECONDS:
            return WORKING, ""
        return (UNKNOWN, "sessiz kaldı") if age <= STALE_SECONDS else (IDLE, "")
    return (UNKNOWN, "durum okunamadı") if age <= STALE_SECONDS else (IDLE, "")


def collect(sessions_dir=None, now=None, days=2, max_files=20):
    base = Path(sessions_dir) if sessions_dir else SESSIONS
    now = now or now_ts()
    files = []
    for i in range(days + 1):
        d = datetime.fromtimestamp(now) - timedelta(days=i)
        day = base / f"{d:%Y}" / f"{d:%m}" / f"{d:%d}"
        try:
            for f in day.glob("*.jsonl"):
                st = f.stat()
                if now - st.st_mtime <= 24 * 3600:
                    files.append((st.st_mtime, st.st_size, f))
        except OSError:
            continue
    files.sort(reverse=True)
    out = []
    for mtime, size, f in files[:max_files]:
        try:
            m = _meta(f, mtime, size)
        except OSError:
            continue
        age = now - mtime
        state, detail = classify(m["turn"], age)
        proj = Path(m["cwd"]).name if m["cwd"] else "Codex"
        out.append(make_task(
            id=f"codex:{m['sid'] or f.stem}", app=f"Codex · {proj}",
            title=m["title"] or f"{proj} oturumu", state=state, model=m["model"],
            started_at=m["started"], last_activity_at=mtime, active_seconds=m["active"],
            session_seconds=max(0.0, mtime - m["started"]) if m["started"] else None,
            detail=detail, open_path=existing_path(m["cwd"])))
        out[-1]["transcript"] = str(f)
        out[-1].update(m["activity"])
    return out
