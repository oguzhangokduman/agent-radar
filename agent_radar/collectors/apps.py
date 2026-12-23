"""Uygulama toplayicilari: Antigravity (konusma adimlarindan), Claude masaustu (yalniz uygulama duzeyi)."""
from __future__ import annotations

import glob
import json
import re
import sqlite3
from collections import deque
from contextlib import closing
from pathlib import Path

import psutil

from ..activity import tools_recent
from ..common import (APPDATA, DONE, DONE_KEEP_SECONDS, ERROR, HOME, IDLE, LOCALAPPDATA,
                      STALE_SECONDS, UNKNOWN, WAITING, WORKING, active_seconds_from_ts,
                      clean_title, make_task, newest_mtime, now_ts, parse_iso)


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
MAX_FULL_SCAN = 80 * 1024 * 1024
COSMETIC_TOOLS = {"update_focus", "update_steps"}
USER_REQUEST_RE = re.compile(r"<USER_REQUEST>\s*(.*?)\s*</USER_REQUEST>", re.S)
SUBAGENT_CID_RE = re.compile(
    r'Created the following subagent:\s*\{[^{}]*?"conversationId"\s*:\s*"([0-9a-fA-F-]+)"',
    re.S,
)
_antigravity_cache: dict = {}


def _unquote(val) -> str:
    if val is None:
        return ""
    if isinstance(val, str):
        s = val.strip()
        if len(s) >= 2 and s[0] == '"' and s[-1] == '"':
            try:
                parsed = json.loads(s)
                if isinstance(parsed, str):
                    return parsed.strip()
            except ValueError:
                pass
            return s[1:-1].strip()
        return s
    return str(val).strip()


def _antigravity_transcript_meta(path: Path):
    """Parse transcript.jsonl for metadata, recent tool activity, and subagent links."""
    try:
        stt = path.stat()
    except OSError:
        return None
    if stt.st_size > MAX_FULL_SCAN:
        return None
    key = str(path)
    sig = (stt.st_mtime, stt.st_size)
    hit = _antigravity_cache.get(key)
    if hit and hit[0] == sig:
        return hit[1]

    stamps = []
    model = ""
    tool_calls = 0
    focus = ""
    prompt_title = ""
    real_recent: deque = deque(maxlen=8)
    all_recent: deque = deque(maxlen=8)
    pending_subagents: deque = deque()
    subagents: dict[str, str] = {}

    try:
        with path.open("r", encoding="utf-8", errors="replace") as f:
            for line in f:
                line = line.strip()
                if not line.startswith("{"):
                    continue
                try:
                    event = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(event, dict):
                    continue
                ts = parse_iso(event.get("created_at"))
                if ts is not None:
                    stamps.append(ts)
                etype = event.get("type")
                if etype == "USER_INPUT" and not prompt_title:
                    content = event.get("content")
                    if isinstance(content, str):
                        m = USER_REQUEST_RE.search(content)
                        raw = m.group(1) if m else content
                        if raw.strip():
                            prompt_title = clean_title(raw)
                elif etype == "PLANNER_RESPONSE":
                    ev_model = event.get("model")
                    if isinstance(ev_model, str) and ev_model.strip():
                        model = ev_model.strip()
                    calls = event.get("tool_calls")
                    if isinstance(calls, list):
                        for tc in calls:
                            if not isinstance(tc, dict):
                                continue
                            name = tc.get("name")
                            if not isinstance(name, str) or not name:
                                continue
                            args = tc.get("args") if isinstance(tc.get("args"), dict) else {}
                            tool_calls += 1
                            all_recent.append((name, args))
                            if name == "update_focus":
                                val = _unquote(args.get("focus"))
                                if val:
                                    focus = val
                            elif name == "invoke_subagent":
                                pending_subagents.append(_unquote(args.get("Role")))
                            if name not in COSMETIC_TOOLS:
                                real_recent.append((name, args))
                elif etype == "GENERIC":
                    content = event.get("content")
                    if isinstance(content, str) and "conversationId" in content:
                        m = SUBAGENT_CID_RE.search(content)
                        if m:
                            role = pending_subagents.popleft() if pending_subagents else ""
                            subagents[m.group(1)] = role
    except OSError:
        return None

    chosen = real_recent or all_recent
    meta = {
        "started_at": min(stamps) if stamps else None,
        "active_seconds": active_seconds_from_ts(stamps) if stamps else None,
        "last_ts": max(stamps) if stamps else None,
        "model": model,
        "tool_calls": tool_calls,
        "activity": tools_recent(list(reversed(chosen))),
        "focus": focus,
        "prompt_title": prompt_title,
        "subagents": subagents,
    }
    _antigravity_cache[key] = (sig, meta)
    return meta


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


def _agy_tasks(now):
    """Direct print jobs only. Hermes stream sessions have their own collector."""
    for proc in psutil.process_iter(["name"]):
        if (proc.info.get("name") or "").lower() not in ("agy.exe", "agy"):
            continue
        try:
            args = proc.cmdline()[1:]
            started = proc.create_time()
        except (psutil.Error, OSError):
            continue
        model = ""
        job = False
        tokens = iter(args)
        for token in tokens:
            flag, sep, value = token.partition("=")
            if flag in ("-p", "--print", "--prompt"):
                prompt = value if sep else next(tokens, "")
                job = bool(prompt.strip()) and prompt.strip() != "/usage"
            elif flag == "--model":
                model = value if sep else next(tokens, "")
            elif flag == "--input-format":
                job = False
                break
        if not job:
            continue
        label = model.replace("-", " ").title() or "Antigravity CLI"
        yield make_task(id=f"agy:{proc.pid}:{int(started)}", app="Antigravity",
                        title=label, model=model, state=WORKING, started_at=started,
                        last_activity_at=now, active_seconds=max(0, now - started), detail="CLI")


def antigravity(now=None, running=None, base=None):
    """One row per Antigravity app conversation, from its own step log.

    File times alone are not activity: the CLI (quota checks, Hermes delegations) rewrites the
    shared summary files, so only per-conversation step databases count."""
    now = now or now_ts()
    base = Path(base) if base else HOME / ".gemini" / "antigravity"
    out, titles = [], None
    collected: list[tuple[str, dict, dict | None]] = []
    subagents_map: dict[str, tuple[str, str]] = {}
    if running is None:
        out.extend(_agy_tasks(now))
        running = _running(lambda n, e: n.lower() == "antigravity.exe")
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
        cid = db.stem
        transcript = base / "brain" / cid / ".system_generated" / "logs" / "transcript.jsonl"
        meta = _antigravity_transcript_meta(transcript) if transcript.is_file() else None
        if meta:
            if state == WORKING and meta["focus"]:
                detail = meta["focus"]
            started_at = meta["started_at"]
            task = make_task(
                id=f"antigravity:{cid}", app="Antigravity",
                title=titles.get(cid) or meta["prompt_title"] or "Antigravity görevi",
                state=state, model=meta["model"], started_at=started_at,
                last_activity_at=last, active_seconds=meta["active_seconds"],
                session_seconds=max(0.0, last - started_at) if started_at is not None else None,
                detail=detail)
            task["tool_calls"] = meta["tool_calls"]
            task.update(meta["activity"])
            task["transcript"] = str(transcript)
            for child_cid, role in meta["subagents"].items():
                subagents_map[child_cid] = (cid, role)
        else:
            task = make_task(
                id=f"antigravity:{cid}", app="Antigravity",
                title=titles.get(cid) or "Antigravity görevi", state=state,
                last_activity_at=last, detail=detail)
        out.append(task)
        collected.append((cid, task, meta))
    for cid, task, meta in collected:
        link = subagents_map.get(cid)
        if link and link[0] != cid:
            parent_cid, role = link
            task["parent_id"] = f"antigravity:{parent_cid}"
            if not titles.get(cid) and role:
                task["title"] = role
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
