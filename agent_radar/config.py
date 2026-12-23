"""Kullanici ayarlari: %APPDATA%/agent-radar/config.json"""
from __future__ import annotations

import json
import threading
from pathlib import Path

from .common import APPDATA

APP_DIR = APPDATA / "agent-radar"
CONFIG_PATH = APP_DIR / "config.json"
LOG_PATH = APP_DIR / "agent-radar.log"
QUOTA_CACHE = APP_DIR / "quotas.json"
CALENDAR_CACHE = APP_DIR / "calendar_cache.json"

DEFAULTS = {
    "island_visible": True,
    "muted": False,
    "privacy": False,
    "lang": "tr",
    "anchor": None,                # v0.1 absolute physical-pixel position (migration only)
    "position_mode": "manual",
    "position_locked": False,
    "monitor": None,
    "positions": {},               # monitor id -> bottom-right point in monitor-local DIPs
    "quota_refresh_minutes": 10,
    "plugins": {"pixel_queue": {"enabled": False, "path": ""}},
    "calendar": {
        "refresh_minutes": 5,
        "horizon_hours": 168,
        "reminder_minutes": [15, 0],
        "sources": [],
    },
}


class Config:
    def __init__(self, path: Path | None = None):
        self.path = Path(path) if path else CONFIG_PATH
        self._lock = threading.RLock()
        self.data = json.loads(json.dumps(DEFAULTS))
        self.load()

    def load(self):
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                for k, v in raw.items():
                    if k == "plugins" and isinstance(v, dict):
                        self.data["plugins"].update(v)
                    elif k == "calendar" and isinstance(v, dict):
                        self.data["calendar"].update(v)
                    else:
                        self.data[k] = v
        except (OSError, ValueError):
            pass

    def save(self):
        with self._lock:
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                self.path.write_text(json.dumps(self.data, ensure_ascii=False, indent=2),
                                     encoding="utf-8")
            except OSError:
                pass

    def get(self, k, default=None):
        return self.data.get(k, default)

    def set(self, k, v):
        with self._lock:
            self.data[k] = v
            self.save()

    def save_position(self, monitor, point):
        with self._lock:
            self.data['monitor'] = monitor
            positions = self.get('positions')
            self.data['positions'] = {**(positions if isinstance(positions, dict) else {}), monitor: list(point)}
            self.data['anchor'] = None
            self.save()

    def toggle(self, k):
        with self._lock:
            self.data[k] = not self.data.get(k)
            self.save()
            return self.data[k]
