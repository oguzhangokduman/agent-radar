"""Hermes: %LOCALAPPDATA%/hermes/state.db (salt okunur)."""
from __future__ import annotations

import re
import sqlite3
from pathlib import Path
from ..activity import tools_recent

from ..common import (DONE, ERROR, FRESH_SECONDS, IDLE, LOCALAPPDATA, STALE_SECONDS,
                      UNKNOWN, WAITING, WORKING, active_seconds_from_ts, clean_title,
                      existing_path, make_task, now_ts)

DB_PATH = LOCALAPPDATA / "hermes" / "state.db"
WORKING_RE = re.compile(r"tool running|concurrent tools running|receiving stream|starting new turn|terminal command|"
                        r"delegate_task|executing|api call|thinking|streaming", re.I)
WAITING_RE = re.compile(r"waiting for (user|approval|input)|approval|clarif|awaiting", re.I)
TASK_RE = re.compile(r"^\s*(?:#{1,6}\s*)?(?:G[öo]rev|Task)(?:[ \t]+([^\s:]+))?[ \t]*:[ \t]*(.+)", re.I | re.M)
SOURCE_LABEL = {"local": "Hermes Desktop", "cron": "Hermes (cron)", "oneshot": "Hermes (arka plan)",
                "subagent": "Hermes (alt ajan)", "telegram": "Hermes (Telegram)"}


ACTIVITY_LABELS = tuple((re.compile(pattern, re.I), label) for pattern, label in (
    (r"retry backoff", "Yeniden denemek için bekliyor"),
    (r"receiving stream", "Yanıt alınıyor"),
    (r"concurrent tools running", "Araçlar paralel çalışıyor"),
    (r"terminal command", "Terminal komutu çalışıyor"),
    (r"starting new turn", "Yeni tur başlıyor"),
    (r"waiting for|approval|clarif|awaiting", "Yanıt veya onay bekleniyor"),
    (r"tool running|executing", "Araç çalışıyor"),
    (r"delegate_task", "Alt ajan çalışıyor"),
    (r"thinking", "Düşünüyor"),
    (r"process exited unexpectedly", "Süreç beklenmedik şekilde kapandı"),
    (r"streaming|api call", "Yanıt bekleniyor"),
))
ELAPSED = re.compile(r"\((\d+)s elapsed\)", re.I)


def activity_label(raw, lang, state=WORKING):
    if lang != "tr" or not raw:
        return raw
    for pattern, label in ACTIVITY_LABELS:
        if pattern.search(raw):
            elapsed = ELAPSED.search(raw)
            return f"{label} ({elapsed[1]} sn)" if elapsed else label
    return {WAITING: "Yanıt veya onay bekleniyor", IDLE: "Boşta", ERROR: "Hata oluştu"}.get(state, "Çalışıyor")


def _connect(path):
    uri = Path(path).resolve().as_uri() + "?mode=ro"
    return sqlite3.connect(uri, uri=True, timeout=2)


def _derive_title(conn, sid, source, fallback):
    try:
        direction = "ASC" if source in ("oneshot", "subagent", "cron") else "DESC"
        row = conn.execute("SELECT substr(content,1,16384) FROM messages WHERE session_id=? AND role='user' "
                           f"ORDER BY id {direction} LIMIT 1", (sid,)).fetchone()
    except sqlite3.Error:
        return fallback
    text = (row[0] or "") if row else ""
    if not isinstance(text, str):
        return fallback
    m = TASK_RE.search(text)
    if m:
        return clean_title(" · ".join(filter(None, m.groups())))
    first = text.strip().splitlines()[0] if text.strip() else ""
    if first.startswith(("<", "[", "{")) or (source == "cron" and fallback):
        return fallback
    prompt = clean_title(first.lstrip("# "))
    if fallback and (len(prompt) < 3 or first.startswith("#") or
                     prompt.casefold() in {"evet", "hayır", "tamam", "devam", "devam et", "continue", "yes"}):
        return fallback
    return prompt or fallback


def _stamps(conn, sid):
    try:
        rows = conn.execute("SELECT timestamp FROM messages WHERE session_id=? "
                            "ORDER BY timestamp LIMIT 20000", (sid,)).fetchall()
    except sqlite3.Error:
        return []
    out = []
    for (t,) in rows:
        try:
            out.append(float(t))
        except (TypeError, ValueError):
            pass
    return out


def _turn_finished(conn, sid):
    """True when the newest message is a non-empty assistant reply (the turn ended)."""
    try:
        row = conn.execute("SELECT role, length(trim(content)) FROM messages WHERE session_id=? "
                           "ORDER BY id DESC LIMIT 1", (sid,)).fetchone()
    except sqlite3.Error:
        return False
    return bool(row and row[0] == "assistant" and row[1])


def classify(row, now, finished=False):
    """(state, detail) dondurur. Yetersiz veri -> UNKNOWN.

    finished: the session's newest message is a final assistant reply. Hermes clears the
    activity text at turn end, so without this an answered desktop turn read as Unknown and
    drew a "no activity" warning five minutes later."""
    ended, reason = row["ended_at"], row["end_reason"] or ""
    last = row["last_activity_at"] or row["started_at"] or 0
    age = now - last
    desc = (row["last_activity_description"] or "").strip()
    if ended:
        if re.search(r"error|fail|crash", reason, re.I):
            return ERROR, reason
        if "orphan" in reason:
            return (UNKNOWN, "process exited unexpectedly") if now - ended < 1800 else (None, "")
        return DONE, ""
    if age > STALE_SECONDS:
        return IDLE, desc
    if WAITING_RE.search(desc):
        return WAITING, desc
    if WORKING_RE.search(desc):
        return WORKING, desc
    if finished and not desc:
        return DONE, "tur bitti"
    return UNKNOWN, desc


def collect(db_path=None, now=None, with_active_time=True):
    path = Path(db_path) if db_path else DB_PATH
    if not path.exists():
        return []
    now = now or now_ts()
    conn = _connect(path)
    conn.row_factory = sqlite3.Row
    out = []
    try:
        rows = conn.execute(
            "SELECT * FROM sessions WHERE COALESCE(hidden,0)=0 AND ("
            " (ended_at IS NULL AND COALESCE(last_activity_at,started_at) > ?)"
            " OR ended_at > ?) ORDER BY COALESCE(last_activity_at,started_at) DESC LIMIT 80",
            (now - 86400, now - 6 * 3600)).fetchall()
        for r in rows:
            state, detail = classify(r, now, _turn_finished(conn, r["id"]))
            if state is None:
                continue
            title = (r["title"] or "").strip()
            model = r["model"] or ""
            if model and title.endswith(f"({model})"):
                title = title[: -len(model) - 2].rstrip()
            conversation = title
            title = _derive_title(conn, r["id"], r["source"], title) or f"{SOURCE_LABEL.get(r['source'], 'Hermes')} oturumu"
            last = r["last_activity_at"] or r["started_at"]
            started = r["started_at"]
            end = r["ended_at"] or now
            active = None
            if with_active_time and (state in (WORKING, WAITING, UNKNOWN) or r["ended_at"]):
                st = _stamps(conn, r["id"])
                active = active_seconds_from_ts(st) if st else None
            task = make_task(
                id=f"hermes:{r['id']}", app=SOURCE_LABEL.get(r["source"], f"Hermes ({r['source']})"),
                title=title, state=state, model=model, started_at=started,
                last_activity_at=r["ended_at"] if r["ended_at"] and state in (DONE, ERROR) else last,
                active_seconds=active, session_seconds=(end - started) if started else None,
                detail=detail, open_path=existing_path(r["cwd"]))
            task["tool_calls"] = r["tool_call_count"] or 0
            if r["source"] == "local" and detail == "tur bitti":
                task["quiet"] = True  # Hermes Desktop already notifies when a turn ends.
            if r["source"] == "subagent" and "parent_session_id" in r.keys() and r["parent_session_id"]:
                task["parent_id"] = f"hermes:{r['parent_session_id']}"
            if conversation and title != conversation and title not in conversation:
                task["conversation"] = clean_title(conversation)
            if task["tool_calls"]:
                try:
                    tools = conn.execute("SELECT tool_name, substr(content,1,512) FROM messages "
                                         "WHERE session_id=? AND role='tool' ORDER BY id DESC LIMIT 8",
                                         (r["id"],)).fetchall()
                except sqlite3.Error:
                    tools = []
                task.update(tools_recent([(name, value if isinstance(value, str) and
                                     re.search(r"error|failed|timeout|hata", value, re.I) else "")
                                    for name, value in tools]))
            out.append(task)
    finally:
        conn.close()
    return out
