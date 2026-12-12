"""Tum toplayicilari calistirip tek bir goruntu (snapshot) uretir."""
from __future__ import annotations

import logging

from . import plugins
from .collectors import antigravity, claude_code, claude_desktop, codex, cron, hermes
from .common import DONE, ERROR, UNKNOWN, WAITING, WORKING, now_ts

log = logging.getLogger("agent_radar")
ERROR_RECENT = 1800


def summarize_state(tasks, now):
    t = [x for x in tasks if x.get("kind", "task") == "task"]
    working = sum(1 for x in t if x["state"] == WORKING)
    waiting = sum(1 for x in t if x["state"] == WAITING)
    errors = sum(1 for x in t if x["state"] == ERROR and now - (x.get("last_activity_at") or 0) < ERROR_RECENT)
    if errors:
        status = "red"
    elif waiting:
        status = "amber"
    elif working:
        status = "green"
    else:
        status = "grey"
    return {"status": status, "working": working, "waiting": waiting, "error": errors,
            "count": working + waiting + errors}


def build_snapshot(cfg=None, quotas=None, now=None):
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
    # cok eski bosta kayitlari ele (gurultu)
    tasks = [t for t in tasks if not (t["state"] == "idle" and t.get("kind") == "task"
                                      and now - (t.get("last_activity_at") or 0) > 6 * 3600)]
    try:
        scheduled = cron.collect(now=now)
    except Exception as e:
        scheduled = []
        errors.append(f"cron: {e}")
    try:
        queues = plugins.collect_queues(plug)
    except Exception as e:
        queues = []
        errors.append(f"plugins: {e}")
    return {"generated_at": now, "tasks": tasks, "scheduled": scheduled, "queues": queues,
            "quotas": quotas.get() if quotas else [], "summary": summarize_state(tasks, now),
            "errors": errors}


def apply_privacy(snap):
    """Gizlilik modu: gorev basliklarini gizler (kopya dondurur)."""
    s = dict(snap)
    s["tasks"] = [dict(t, title=t["app"] if t.get("kind") == "app" else "•••", detail="")
                  for t in snap["tasks"]]
    s["queues"] = [dict(q, running=[]) for q in snap.get("queues", [])]
    return s
