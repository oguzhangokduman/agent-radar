"""Evidence from recent activity only. Never persist tool arguments or responses."""
import hashlib
import re
from collections import Counter

from .common import DONE, UNKNOWN, WORKING

TOOL_GROUPS = {
    "reads": {"read_file", "read"},
    "writes": {"write_file", "write", "edit", "edit_file", "patch", "apply_patch"},
    "searches": {"search_files", "grep", "glob", "web_search", "web_run", "websearch", "search_web"},
    "commands": {"bash", "terminal", "exec_command", "execute_code", "run_command"},
}


def tools_recent(calls):
    """Newest first. Keep only counts and names, never the raw calls."""
    calls = [(name, value) for name, value in calls
             if isinstance(name, str) and re.fullmatch(r"[\w.-]{1,80}", name)]
    if not calls:
        return {}
    counts = Counter(name.lower() for name, _ in calls)
    task = {"last_tool": calls[0][0], "recent_count": len(calls),
            "steps": {key: sum(counts[name] for name in names) for key, names in TOOL_GROUPS.items()}}
    if len(calls) >= 4 and all(call == calls[0] for call in calls[:4]) and calls[0][1]:
        task["repeated"] = True
    return task


def annotate(tasks, now):
    for task in tasks:
        if task.get("kind") == "app" or task["state"] not in (WORKING, UNKNOWN):
            continue
        age = now - (task.get("last_activity_at") or now)
        if re.search(r"retry backoff|retrying|rate limit", task.get("detail", ""), re.I):
            task["warning"] = "retry"
        elif task.get("repeated"):
            task["warning"] = "repeat"
        elif 300 <= age <= 600 and (task["state"] == WORKING or task.get("last_tool")
                                    or "sessiz" in task.get("detail", "")):
            task.setdefault("warning", "silent")


def receipt(task):
    if task["state"] != DONE or task.get("quiet"):
        return ""
    key = f'{task["id"]}|{task.get("last_activity_at")}'
    return hashlib.sha256(key.encode()).hexdigest()[:24]
