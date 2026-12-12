"""Kotalar: `hermes usage --provider ...` ciktisini ayristirir (arka planda, en cok 10 dk'da bir)."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import threading
import time
from datetime import datetime

from ..config import QUOTA_CACHE

PROVIDERS = {"anthropic": "Claude", "openai-codex": "Codex", "antigravity-oauth": "Gemini"}
LINE_RE = re.compile(
    r"^\s*(?P<label>[^:%\n]+?)\s*:\s*(?P<rem>\d+(?:\.\d+)?)%\s*remaining"
    r"(?:\s*\((?P<used>\d+(?:\.\d+)?)%\s*used\))?"
    r"(?:.*?resets in\s*(?P<in>[0-9dhms ]+?))?\s*"
    r"(?:\((?P<at>\d{4}-\d{2}-\d{2} \d{2}:\d{2})[^)]*\))?\s*$", re.I)


def _window(label: str) -> str:
    l = label.lower()
    if "session" in l or re.search(r"5h", l):
        return "session"
    if "week" in l or "7d" in l or "weekly" in l:
        return "week"
    return "other"


def parse_usage(text: str, provider: str):
    out = []
    for line in (text or "").splitlines():
        line = line.replace("•", " ").replace("\u2022", " ")
        if "%" not in line:
            continue
        m = LINE_RE.match(line.strip())
        if not m:
            continue
        rem = float(m["rem"])
        used = float(m["used"]) if m["used"] else 100.0 - rem
        reset_at = None
        if m["at"]:
            try:
                reset_at = datetime.strptime(m["at"], "%Y-%m-%d %H:%M").timestamp()
            except ValueError:
                pass
        out.append({"provider": PROVIDERS.get(provider, provider), "provider_id": provider,
                    "label": m["label"].strip(), "window": _window(m["label"]),
                    "used_pct": round(used), "remaining_pct": round(rem),
                    "reset_in": (m["in"] or "").strip(), "reset_at": reset_at})
    return out


def fetch(provider: str, timeout=150):
    exe = shutil.which("hermes")
    if not exe:
        return []
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    r = subprocess.run([exe, "usage", "--provider", provider], capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=timeout, creationflags=flags)
    return parse_usage(r.stdout, provider)


class QuotaStore:
    """Onbellekli kota deposu; arka plan thread'i en cok `interval` saniyede bir yeniler."""

    def __init__(self, interval=600, cache_path=QUOTA_CACHE, fetcher=fetch):
        self.interval, self.cache_path, self.fetcher = interval, cache_path, fetcher
        self._lock = threading.Lock()
        self.items, self.updated_at = [], None
        self._stop = threading.Event()
        self._load()

    def _load(self):
        try:
            d = json.loads(open(self.cache_path, encoding="utf-8").read())
            self.items, self.updated_at = d.get("items", []), d.get("updated_at")
        except (OSError, ValueError):
            pass

    def get(self):
        with self._lock:
            return list(self.items)

    def refresh(self):
        items = []
        for prov in PROVIDERS:
            if self._stop.is_set():
                return
            try:
                items += self.fetcher(prov)
            except Exception:
                continue
        if not items:
            return
        with self._lock:
            self.items, self.updated_at = items, time.time()
        try:
            self.cache_path.parent.mkdir(parents=True, exist_ok=True)
            self.cache_path.write_text(json.dumps({"items": items, "updated_at": self.updated_at},
                                                  ensure_ascii=False), encoding="utf-8")
        except OSError:
            pass

    def start(self):
        def run():
            while not self._stop.is_set():
                stale = not self.updated_at or time.time() - self.updated_at >= self.interval
                if stale:
                    self.refresh()
                self._stop.wait(30)
        threading.Thread(target=run, name="quota-poller", daemon=True).start()

    def stop(self):
        self._stop.set()
