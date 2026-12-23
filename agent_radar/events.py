"""Ardisik goruntuleri karsilastirip bildirim olaylari uretir."""
from __future__ import annotations

from .common import DONE, ERROR, IDLE, WAITING, WORKING, clean_title

PRIORITY = {"waiting": 0, "error": 1, "warning": 2, "calendar": 2, "finished": 3, "started": 4}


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


CALENDAR_GRACE_SECONDS = 120
CALENDAR_PRUNE_SECONDS = 86400


class CalendarNotifier:
    """Fires each (event_id, lead_minutes) calendar reminder at most once."""

    def __init__(self):
        self.seen: dict[tuple[str, int], float] = {}
        self.initialized = False

    @staticmethod
    def _clean_leads(values) -> list[int]:
        out = []
        for v in values or ():
            if isinstance(v, bool) or not isinstance(v, (int, float)):
                continue
            iv = int(v)
            if iv >= 0:
                out.append(iv)
        return out

    def check(self, events, now, reminder_minutes=None) -> dict | None:
        rem = [15, 0] if reminder_minutes is None else reminder_minutes
        global_leads = self._clean_leads(rem)
        due = []

        for ev in events or ():
            eid = ev.get("id")
            raw_start = ev.get("start_at")
            if not eid or raw_start is None or isinstance(raw_start, bool):
                continue
            start_at = float(raw_start)
            ev_rem = ev.get("reminder_minutes")
            base_leads = self._clean_leads(ev_rem) if isinstance(ev_rem, list) else global_leads
            alarm_leads = self._clean_leads(ev.get("alarm_minutes") or ())
            if ev.get("all_day"):
                leads = ({0} if 0 in base_leads else set()) | set(alarm_leads)
            else:
                leads = set(base_leads) | set(alarm_leads)

            for lead in leads:
                trigger_at = start_at - lead * 60
                key = (eid, lead)
                if not self.initialized and now > trigger_at + CALENDAR_GRACE_SECONDS:
                    self.seen[key] = start_at
                    continue
                if trigger_at <= now <= trigger_at + CALENDAR_GRACE_SECONDS and key not in self.seen:
                    self.seen[key] = start_at
                    due.append((lead, 0 if ev.get("category") == "ai_reset" else 1, start_at, ev))

        self.initialized = True
        cutoff = now - CALENDAR_PRUNE_SECONDS
        self.seen = {k: sa for k, sa in self.seen.items() if sa >= cutoff}

        if not due:
            return None

        due.sort(key=lambda item: (item[0], item[1], item[2], item[3].get("title", "")))
        unique = []
        seen_ids = set()
        for item in due:
            eid = item[3]["id"]
            if eid not in seen_ids:
                seen_ids.add(eid)
                unique.append(item)

        top_lead, _, _, top = unique[0]
        title = clean_title(top.get("title", ""), 80)
        if len(unique) > 1:
            title = " / ".join(clean_title(item[3].get("title", ""), 15) for item in unique[:2])
            if len(unique) > 2:
                title += f" +{len(unique) - 2}"

        return {
            "kind": "calendar",
            "count": len(unique),
            "id": top["id"],
            "title": title,
            "app": top.get("source_name") or top.get("provider") or "Calendar",
            "provider": top.get("provider", "ics"),
            "category": top.get("category", "event"),
            "lead_minutes": top_lead,
            "start_at": top["start_at"],
        }
