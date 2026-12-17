"""Ardisik goruntuleri karsilastirip bildirim olaylari uretir."""
from __future__ import annotations

from .common import DONE, ERROR, IDLE, WAITING, WORKING, clean_title

PRIORITY = {"waiting": 0, "error": 1, "warning": 2, "finished": 3, "started": 4}


def diff(prev, cur):
    """prev/cur: gorev listeleri (kind=='task'). prev None ise (ilk tur) olay yok."""
    if prev is None:
        return []
    pm = {t["id"]: t for t in prev if t.get("kind", "task") == "task"}
    events = []
    for t in cur:
        if t.get("kind", "task") != "task":
            continue
        p = pm.get(t["id"])
        ps = p["state"] if p else None
        s = t["state"]
        warning = t.get("warning")
        if warning and warning != (p or {}).get("warning"):
            events.append({"kind": "warning", "id": t["id"], "title": t["title"], "app": t["app"]})
            continue
        if s == ps:
            continue
        ev = None
        if s == ERROR and ps != ERROR:
            ev = "error"
        elif s == WAITING and ps != WAITING:
            ev = "waiting"
        elif s == WORKING and ps != WORKING and (p is None or ps in (IDLE, DONE, None, "unknown")):
            ev = "started"
        elif t.get("quiet"):
            ev = None  # the app announces its own finished turns
        elif s in (DONE, IDLE) and ps == WORKING:
            ev = "finished"
        elif s == DONE and ps != DONE:
            ev = "finished"
        if ev:
            events.append({"kind": ev, "id": t["id"], "title": t["title"], "app": t["app"],
                           "model": t.get("model", "")})
    return events


def summarize(events, max_items=2):
    """Olay yiginini tek bildirime indirger (ayni anda cok is basladiysa 'N is basladi')."""
    if not events:
        return None
    events = sorted(events, key=lambda e: PRIORITY.get(e["kind"], 9))
    top = events[0]
    same = [e for e in events if e["kind"] == top["kind"]]
    note = {"kind": top["kind"], "count": len(same), "title": top["title"], "app": top["app"],
            "model": top.get("model", ""), "id": top["id"]}
    if len(same) > 1:
        note["title"] = " / ".join(clean_title(e["title"], 15) for e in same[:max_items])
        if len(same) > max_items:
            note["title"] += f" +{len(same) - max_items}"
    return note


class Notifications:
    """Starts stay in the counter. Coalesce deliveries, but surface attention immediately."""
    def __init__(self):
        self.pending = {}
        self.due = None

    def next(self, changes, tasks, now):
        states = {t["id"]: t["state"] for t in tasks}
        urgent = []
        for event in changes:
            if event["kind"] in ("error", "waiting", "warning"):
                urgent.append(event)
            elif event["kind"] == "finished" and states.get(event["id"]) == DONE:
                self.pending[event["id"]] = event
                if self.due is None:
                    self.due = now + 15
        if urgent:
            return summarize(urgent)
        if self.due is not None and now >= self.due:
            ready = [e for key, e in self.pending.items() if states.get(key) == DONE]
            self.pending.clear()
            self.due = None
            if WAITING not in states.values():
                return summarize(ready)
        return None
