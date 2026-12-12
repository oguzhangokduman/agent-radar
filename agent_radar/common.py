"""Ortak sabitler ve yardimcilar."""
from __future__ import annotations

import os
import re
import time
from datetime import datetime
from pathlib import Path

STALE_SECONDS = 600       # bu kadar suredir etkinlik yoksa "bosta"
FRESH_SECONDS = 120       # bu kadar yakin etkinlik: "calisiyor"
DONE_KEEP_SECONDS = 6 * 3600

# durumlar (ic anahtarlar; UI Turkce/Ingilizce etiketleri kendi cevirir)
WORKING, WAITING, IDLE, DONE, ERROR, UNKNOWN = (
    "working", "waiting", "idle", "done", "error", "unknown")

HOME = Path(os.path.expanduser("~"))
LOCALAPPDATA = Path(os.environ.get("LOCALAPPDATA", HOME / "AppData" / "Local"))
APPDATA = Path(os.environ.get("APPDATA", HOME / "AppData" / "Roaming"))


def now_ts() -> float:
    return time.time()


def make_task(*, id, app, title, state, model="", started_at=None,
              last_activity_at=None, active_seconds=None, session_seconds=None,
              detail="", open_path="", kind="task"):
    """Tum toplayicilarin dondurdugu ortak kayit bicimi."""
    return {
        "id": str(id), "app": app, "title": title, "state": state,
        "model": model or "", "started_at": started_at,
        "last_activity_at": last_activity_at,
        "active_seconds": active_seconds, "session_seconds": session_seconds,
        "detail": detail or "", "open_path": open_path or "", "kind": kind,
    }


def parse_iso(s) -> float | None:
    """ISO-8601 (Z veya ofsetli) -> unix saniye. Hata olursa None."""
    if not s or not isinstance(s, str):
        return None
    try:
        return datetime.fromisoformat(s.strip().replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def active_seconds_from_ts(stamps, gap: float = 300.0):
    """Ardisik zaman damgalari arasindaki bosluklari (<= gap) toplar.
    Etkinlik suresi tahminidir; veri yoksa None."""
    stamps = sorted(s for s in stamps if s is not None)
    if len(stamps) < 2:
        return 0.0 if stamps else None
    total = 0.0
    for a, b in zip(stamps, stamps[1:]):
        d = b - a
        if 0 < d <= gap:
            total += d
    return total


def clean_title(text: str, limit: int = 140) -> str:
    text = re.sub(r"\s+", " ", text or "").strip()
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def existing_path(p) -> str:
    try:
        return str(p) if p and Path(p).exists() else ""
    except OSError:
        return ""


def newest_mtime(paths) -> float | None:
    best = None
    for p in paths:
        try:
            m = os.stat(p).st_mtime
        except OSError:
            continue
        best = m if best is None or m > best else best
    return best
