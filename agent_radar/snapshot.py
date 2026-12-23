"""Tum toplayicilari calistirip tek bir goruntu (snapshot) uretir."""
from __future__ import annotations

import hashlib
import logging
from collections import Counter

from . import plugins
from .activity import annotate
from .collectors import antigravity, claude_code, claude_desktop, codex, cron, hermes
from .common import DONE, ERROR, IDLE, UNKNOWN, WAITING, WORKING, now_ts

log = logging.getLogger("agent_radar")
ERROR_RECENT = 1800


def partition_tasks(tasks, now):
    groups = {state: [] for state in (WORKING, WAITING, ERROR, DONE, UNKNOWN, IDLE)}
    for task in tasks:
        state = task.get("state", UNKNOWN)
        if state == UNKNOWN:
            section = UNKNOWN
        elif task.get("kind") == "app":
            section = IDLE
        elif state == ERROR and now - (task.get("last_activity_at") or 0) >= ERROR_RECENT:
            section = DONE
        else:
            section = state if state in groups else UNKNOWN
        groups[section].append(task)
    return groups


def summarize_state(tasks, now):
    groups = partition_tasks(tasks, now)
    working, waiting, errors = (len(groups[k]) for k in (WORKING, WAITING, ERROR))
    warnings = sum(bool(t.get("warning")) for t in tasks)
    if errors:
        status = "red"
    elif waiting or warnings:
        status = "amber"
    elif working:
        status = "green"
    else:
        status = "grey"
    return {"status": status, "working": working, "waiting": waiting, "error": errors,
            "count": working + waiting + errors + sum(bool(t.get("warning")) for t in groups[UNKNOWN]),
            "warnings": warnings, "unknown": len(groups[UNKNOWN])}


def distinguish_tasks(tasks):
    jobs = [t for t in tasks if t.get("kind") == "task"]
    prefixes = Counter(t["title"][:32].casefold() for t in jobs)
    for task in jobs:
        if prefixes[task["title"][:32].casefold()] > 1:
            code = hashlib.blake2s(task["id"].encode(), digest_size=3).hexdigest().upper()
            task["title"] = f"#{code} · {task['title']}"


def build_snapshot(cfg=None, quotas=None, calendar=None, now=None):
    now = now or now_ts()
    plug = (cfg.get("plugins") if cfg else None) or {}
    tasks, errors = [], []
    for name, fn in (("hermes", hermes.collect), ("claude_code", claude_code.collect),
                     ("codex", codex.collect), ("antigravity", antigravity.collect),
                     ("claude_desktop", claude_desktop.collect)):
        try:
            tasks += fn(now=now)
        except Exception as e:  # bir toplayici cokerse digerleri calismaya devam eder
            errors.append(f"{name}: {type(e).__name__}: {e}")
            log.exception("collector %s failed", name)
    # cok eski bosta gorev kayitlarini ele (yalnizca acik uygulamalar ve cok yakin oturumlar kalsin)
    tasks = [t for t in tasks if not (t["state"] == "idle" and t.get("kind") == "task"
                                      and now - (t.get("last_activity_at") or 0) > 1800)]
    try:
        scheduled = cron.collect(now=now)
    except Exception as e:
        scheduled = []
        errors.append(f"cron: {e}")
    try:
        queues = plugins.collect_queues(plug, tasks)
    except Exception as e:
        queues = []
        errors.append(f"plugins: {e}")
    try:
        cal_events = calendar.get(now=now) if calendar else []
    except Exception as e:
        cal_events = []
        errors.append(f"calendar: {e}")
    try:
        cal_sources = calendar.get_sources_status() if calendar else []
    except Exception as e:
        cal_sources = []
        errors.append(f"calendar_sources: {e}")
    annotate(tasks, now)
    distinguish_tasks(tasks)
    return {"generated_at": now, "tasks": tasks, "scheduled": scheduled, "queues": queues,
            "quotas": quotas.get() if quotas else [], "calendar": cal_events,
            "calendar_sources": cal_sources, "summary": summarize_state(tasks, now),
            "errors": errors}


def apply_privacy(snap):
    """Gizlilik modu: gorev basliklarini gizler (kopya dondurur)."""
    s = dict(snap)
    s["tasks"] = [dict(t, title=t["app"] if t.get("kind") == "app" else "•••", detail="", tool_calls=0,
                       conversation="", last_tool="", steps={}, recent_count=0)
                  for t in snap["tasks"]]
    s["queues"] = [dict(q, running=[]) for q in snap.get("queues", [])]
    s["calendar"] = [
        dict(ev, title="•••", location="", description="",
             source_name=ev.get("provider", "calendar"))
        for ev in snap.get("calendar", [])
    ]
    s["calendar_sources"] = [
        dict(src, name="•••", url_masked="", error="")
        for src in snap.get("calendar_sources", [])
    ]
    return s
