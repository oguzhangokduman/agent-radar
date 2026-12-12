"""Kisisel/opsiyonel eklentiler. Cekirdek bunlara bagimli degildir."""
from __future__ import annotations

import importlib

KNOWN = ["pixel_queue"]


def collect_queues(cfg_plugins: dict, tasks=()):
    """Etkin eklentilerden kuyruk kayitlari toplar. Bir eklenti cokerse digerleri etkilenmez."""
    out = []
    for name in KNOWN:
        pc = (cfg_plugins or {}).get(name) or {}
        if not pc.get("enabled"):
            continue
        try:
            mod = importlib.import_module(f"{__name__}.{name}")
            out += mod.collect(pc, tasks)
        except Exception:
            continue
    return out
