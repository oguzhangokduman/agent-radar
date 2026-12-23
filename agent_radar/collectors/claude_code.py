"""Claude Code: ~/.claude/projects/<proje>/<oturum>.jsonl (salt okunur)."""
from __future__ import annotations

import json
import os
import re
from itertools import chain
from pathlib import Path
from ..activity import tools_recent

from ..common import (DONE, FRESH_SECONDS, HOME, IDLE, STALE_SECONDS, UNKNOWN, WAITING,
                      WORKING, active_seconds_from_ts, clean_title, existing_path,
                      make_task, now_ts, parse_iso)

PROJECTS = HOME / ".claude" / "projects"
TS_RE = re.compile(rb'"timestamp":"([^"]+)"')
ASK_TOOLS = {"AskUserQuestion", "ExitPlanMode"}
TAIL_BYTES = 256 * 1024
MAX_FULL_SCAN = 80 * 1024 * 1024
_cache: dict = {}


def _text_of(content):
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        for c in content:
            if isinstance(c, dict) and c.get("type") == "text":
                return c.get("text", "")
    return ""


def _real_prompt(text):
    t = (text or "").strip()
    return bool(t) and not t.startswith(("<", "Caveat:", "[Request interrupted"))


def _tail_state(path, size):
    """Son anlamli satira bakarak turn durumunu bulur: ask|turn_end|pending|prompt|tool_done."""
    with open(path, "rb") as f:
        f.seek(max(0, size - TAIL_BYTES))
        chunk = f.read()
    lines = chunk.split(b"\n")
    model, request = "", ""
    result = None
    calls = []
    for raw in reversed(lines):
        raw = raw.strip()
        if not raw.startswith(b"{"):
            continue
        try:
            d = json.loads(raw)
        except ValueError:
            continue
        t = d.get("type")
        if t == "assistant" and len(calls) < 8:
            blocks = (d.get("message") or {}).get("content")
            if isinstance(blocks, list):
                calls.extend((b.get("name"), b.get("input")) for b in reversed(blocks)
                             if isinstance(b, dict) and b.get("type") == "tool_use")
        if t == "user" and not request and not d.get("isMeta"):
            parts = (d.get("message") or {}).get("content")
            if not (isinstance(parts, list) and any(isinstance(c, dict) and c.get("type") == "tool_result" for c in parts)):
                txt = _text_of(parts)
                if _real_prompt(txt):
                    request = clean_title(txt)
        if t == "assistant" and not model:
            model = (d.get("message") or {}).get("model", "") or ""
        if result is not None:
            if model and request:
                break
            continue
        if t == "system" and d.get("subtype") == "stop_hook_summary":
            result = "turn_end"
        elif t == "assistant":
            content = (d.get("message") or {}).get("content")
            tools = [c.get("name") for c in content if isinstance(c, dict) and c.get("type") == "tool_use"] \
                if isinstance(content, list) else []
            if any(n in ASK_TOOLS for n in tools):
                result = "ask"
            elif tools:
                result = "pending"
            else:
                result = "turn_end"
        elif t == "user":
            content = (d.get("message") or {}).get("content")
            if isinstance(content, list) and any(isinstance(c, dict) and c.get("type") == "tool_result" for c in content):
                result = "tool_done"
            else:
                result = "prompt"
    return result, model, request, tools_recent(calls[:8])


def _head_meta(path):
    cwd, title = "", ""
    with open(path, "rb") as f:
        for i, raw in enumerate(f):
            if i > 400:
                break
            if b'"type":"user"' not in raw and not (b'"cwd"' in raw and not cwd):
                continue
            try:
                d = json.loads(raw)
            except ValueError:
                continue
            cwd = cwd or d.get("cwd", "") or ""
            if d.get("type") == "user" and not d.get("isMeta") and not title:
                txt = _text_of((d.get("message") or {}).get("content"))
                if _real_prompt(txt):
                    title = clean_title(txt)
            if cwd and title:
                break
    return cwd, title


def _timestamps(path, size):
    if size > MAX_FULL_SCAN:
        return []
    out = []
    with open(path, "rb") as f:
        for raw in f:
            m = TS_RE.search(raw)
            if m:
                t = parse_iso(m.group(1).decode("ascii", "ignore"))
                if t:
                    out.append(t)
    return out


def _meta(path, mtime, size):
    key = str(path)
    hit = _cache.get(key)
    if hit and hit[0] == (mtime, size):
        return hit[1]
    cwd, title = _head_meta(path)
    stamps = _timestamps(path, size)
    state, model, request, activity = _tail_state(path, size)
    title = request or title
    meta = {"cwd": cwd, "title": title, "started": min(stamps) if stamps else None,
            "active": active_seconds_from_ts(stamps) if stamps else None,
            "turn": state, "model": model, "activity": activity}
    _cache[key] = ((mtime, size), meta)
    return meta


def classify(turn, age):
    if turn == "ask" and age <= 2 * 3600:
        return WAITING, "senden yanıt/onay istiyor"
    if turn == "turn_end":
        return (DONE, "tur bitti") if age <= 1800 else (IDLE, "")
    if age <= FRESH_SECONDS:
        return WORKING, ""
    if age <= STALE_SECONDS:
        return UNKNOWN, "sessiz kaldı; onay/yanıt bekliyor olabilir"
    return IDLE, ""


def collect(projects_dir=None, now=None, max_age=24 * 3600, max_files=30):
    base = Path(projects_dir) if projects_dir else PROJECTS
    now = now or now_ts()
    files = []
    try:
        for pd in base.iterdir():
            if not pd.is_dir():
                continue
            for f in chain(pd.glob("*.jsonl"), pd.glob("*/subagents/agent-*.jsonl")):
                try:
                    stt = f.stat()
                except OSError:
                    continue
                if now - stt.st_mtime <= max_age:
                    files.append((stt.st_mtime, stt.st_size, f))
    except OSError:
        return []
    files.sort(reverse=True)
    out = []
    for mtime, size, f in files[:max_files]:
        try:
            m = _meta(f, mtime, size)
        except OSError:
            continue
        age = now - mtime
        if m["turn"]:
            state, detail = classify(m["turn"], age)
        elif age > STALE_SECONDS:
            state, detail = IDLE, ""
        else:
            state, detail = UNKNOWN, "durum okunamadı"
        proj = Path(m["cwd"]).name if m["cwd"] else f.parent.name
        out.append(make_task(
            id=f"claude-code:{f.stem}", app=f"Claude Code · {proj}",
            title=m["title"] or f"{proj} oturumu", state=state, model=m["model"],
            started_at=m["started"], last_activity_at=mtime, active_seconds=m["active"],
            session_seconds=max(0.0, mtime - m["started"]) if m["started"] else None,
            detail=detail, open_path=existing_path(m["cwd"])))
        out[-1]["transcript"] = str(f)
        out[-1].update(m["activity"])
        if f.parent.name == "subagents":
            out[-1]["parent_id"] = f"claude-code:{f.parent.parent.name}"
    return out
