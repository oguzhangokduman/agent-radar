"""Kisisel eklenti: Pixel araştırma kuyruğu (queue.json, salt okunur)."""
from __future__ import annotations

import json


def collect(pc: dict):
    path = pc.get("path")
    if not path:
        return []
    try:
        q = json.loads(open(path, encoding="utf-8").read())
    except (OSError, ValueError):
        return []
    items = [i for i in q.get("items", []) if isinstance(i, dict)]
    if not items:
        return []
    done = sum(1 for i in items if i.get("status") == "done")
    running = [i for i in items if i.get("status") == "running"]
    queued = sum(1 for i in items if i.get("status") == "queued")
    if running:
        phase = f"{len(running)} görev çalışıyor · {queued} sırada"
    elif queued:
        phase = f"{queued} görev sırada"
    else:
        phase = "kuyruk boş"
    return [{"id": "queue:pixel", "title": "Pixel araştırma kuyruğu", "done": done,
             "total": len(items), "phase": phase,
             "running": [str(i.get("title", i.get("id", ""))) for i in running][:4]}]
