"""Kisisel eklenti: Pixel araştırma kuyruğu (queue.json, salt okunur)."""
from __future__ import annotations

import json
from pathlib import Path


def attach_outputs(queue, items, tasks):
    """Only expose existing text deliverables inside the matching queue project."""
    outputs = {i["id"]: i["output"] for i in items
               if isinstance(i.get("output"), str) and isinstance(i.get("id"), str)}
    for task in tasks:
        code, sep, _ = task["title"].partition(" · ")
        if not sep or code not in outputs or not task.get("open_path"):
            continue
        try:
            root = Path(task["open_path"]).resolve()
            relative = Path(outputs[code])
            if queue != root / "research/loop/queue.json" or relative.anchor or ":" in str(relative):
                continue
            target = (root / relative).resolve()
            if (target.is_relative_to(root) and target.suffix.lower() in {".md", ".txt", ".json", ".csv"}
                    and target.is_file()):
                task["output_file"] = str(target)
        except (OSError, ValueError, RuntimeError):
            continue


def collect(pc: dict, tasks=()):
    path = pc.get("path")
    if not path:
        return []
    try:
        queue = Path(path).resolve()
        q = json.loads(queue.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    items = [i for i in q.get("items", []) if isinstance(i, dict)]
    if not items:
        return []
    attach_outputs(queue, items, tasks)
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
