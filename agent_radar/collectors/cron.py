"""Hermes zamanlanmis isleri: yaklasan calismalar."""
from __future__ import annotations

import json

from ..common import LOCALAPPDATA, now_ts, parse_iso

JOBS_PATH = LOCALAPPDATA / "hermes" / "cron" / "jobs.json"


def collect(path=None, now=None, horizon=36 * 3600, limit=6):
    p = path or JOBS_PATH
    try:
        data = json.loads(open(p, encoding="utf-8").read())
    except (OSError, ValueError):
        return []
    jobs = data.get("jobs", []) if isinstance(data, dict) else data
    now = now or now_ts()
    out = []
    for j in jobs if isinstance(jobs, list) else []:
        if not isinstance(j, dict) or not j.get("enabled", True):
            continue
        if j.get("state") in ("paused", "disabled"):
            continue
        nxt = parse_iso(j.get("next_run_at"))
        if nxt is None or nxt < now - 60 or nxt > now + horizon:
            continue
        out.append({"id": f"cron:{j.get('id', j.get('name'))}", "title": j.get("name") or "(adsız)",
                    "next_run_at": nxt, "last_status": j.get("last_status") or "",
                    "last_run_at": parse_iso(j.get("last_run_at"))})
    out.sort(key=lambda x: x["next_run_at"])
    return out[:limit]
