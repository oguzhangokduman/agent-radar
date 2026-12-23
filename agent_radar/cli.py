"""Komut satiri girisi."""
from __future__ import annotations

import argparse
import json
import sys


def main(argv=None):
    ap = argparse.ArgumentParser(prog="agent_radar", description="Agent Radar - yerel ajan radari")
    ap.add_argument("--snapshot", action="store_true", help="UI olmadan JSON goruntuyu yazdir")
    ap.add_argument("--demo", action="store_true", help="uydurma anonim veri (ekran goruntusu icin)")
    ap.add_argument("--worker", help=argparse.SUPPRESS)
    ap.add_argument("--restarted", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--with-quotas", action="store_true", help="--snapshot ile kotalari da canli cek (yavas)")
    ap.add_argument("--with-calendar", action="store_true", help="--snapshot ile takvimleri de canli cek (yavas)")
    ap.add_argument("--permissions", choices=("install", "remove"), help="Codex ve Claude Code izin penceresi")
    a = ap.parse_args(argv)
    if a.permissions:
        from .permission_setup import install
        install(a.permissions == "install")
        return
    if a.snapshot:
        if hasattr(sys.stdout, "reconfigure"):
            sys.stdout.reconfigure(encoding="utf-8")
        from .config import Config
        from .collectors.calendar import CalendarStore
        from .collectors.quotas import QuotaStore
        from .demo import demo_snapshot
        from .snapshot import build_snapshot
        if a.demo:
            snap = demo_snapshot()
        else:
            cfg = Config()
            q = QuotaStore()
            if a.with_quotas:
                q.refresh()
            cal = CalendarStore(cfg)
            if a.with_calendar:
                cal.refresh(force=True)
            snap = build_snapshot(cfg, q, cal)
        print(json.dumps(snap, ensure_ascii=False, indent=2))
        return
    from . import watchdog
    if not a.demo and not a.worker:
        return watchdog.run()
    from .app import run
    run(demo=a.demo, quit_signal=watchdog.QuitSignal(a.worker) if a.worker else None, restarted=a.restarted)
