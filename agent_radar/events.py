"""Ardisik goruntuleri karsilastirip bildirim olaylari uretir."""
from __future__ import annotations

from .common import DONE, ERROR, IDLE, WAITING, WORKING

PRIORITY = {"error": 0, "waiting": 1, "finished": 2, "started": 3}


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
        if s == ps:
            continue
        ev = None
        if s == ERROR and ps != ERROR:
            ev = "error"
        elif s == WAITING and ps != WAITING:
            ev = "waiting"
        elif s == WORKING and ps != WORKING and (p is None or ps in (IDLE, DONE, None, "unknown")):
            ev = "started"
        elif s in (DONE, IDLE) and ps == WORKING:
            ev = "finished"
        elif s == DONE and p is None:
            ev = "finished"
        if ev:
            events.append({"kind": ev, "id": t["id"], "title": t["title"], "app": t["app"],
                           "model": t.get("model", "")})
    return events


def summarize(events, max_items=1):
    """Olay yiginini tek bildirime indirger (ayni anda cok is basladiysa 'N is basladi')."""
    if not events:
        return None
    events = sorted(events, key=lambda e: PRIORITY.get(e["kind"], 9))
    top = events[0]
    same = [e for e in events if e["kind"] == top["kind"]]
    note = {"kind": top["kind"], "count": len(same), "title": top["title"], "app": top["app"],
            "model": top.get("model", "")}
    return note
