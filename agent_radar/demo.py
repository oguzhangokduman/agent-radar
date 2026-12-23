"""--demo: GitHub ekran goruntuleri icin tamamen uydurma, anonim veri."""
from __future__ import annotations

from .common import make_task, now_ts
from .snapshot import summarize_state


def demo_snapshot(now=None):
    now = now or now_ts()
    m = 60
    tasks = [
        make_task(id="d1", app="Claude Code · web-store", title="Ödeme sayfasındaki sepet hatasını düzelt ve testleri çalıştır",
                  state="waiting", model="claude-sonnet", started_at=now - 42 * m, last_activity_at=now - 25,
                  active_seconds=31 * m, session_seconds=42 * m, detail="senden yanıt/onay istiyor"),
        make_task(id="hermes:d2", app="Hermes (arka plan)", title="Araştırma · Rakip fiyat karşılaştırması",
                  state="working", model="gpt-6-sol", started_at=now - 9 * m, last_activity_at=now - 6,
                  active_seconds=8 * m, session_seconds=9 * m, detail="tool running: web_search"),
        make_task(id="d3", app="Codex · mobile-app", title="Bildirim ayarları ekranını yeniden yaz",
                  state="working", model="gpt-6-codex", started_at=now - 25 * m, last_activity_at=now - 14,
                  active_seconds=19 * m, session_seconds=25 * m),
        make_task(id="d4", app="Hermes Desktop", title="Haftalık plan sohbeti", state="working",
                  model="claude-opus", started_at=now - 3 * 3600, last_activity_at=now - 3,
                  active_seconds=55 * m, session_seconds=180 * m),
        make_task(id="d5", app="Hermes (cron)", title="Günlük özet raporu", state="done", model="claude-sonnet",
                  started_at=now - 20 * m, last_activity_at=now - 12 * m, active_seconds=6 * m, session_seconds=8 * m),
        make_task(id="d6", app="Claude Code · docs", title="README çevirilerini güncelle", state="done",
                  model="claude-sonnet", started_at=now - 50 * m, last_activity_at=now - 31 * m,
                  active_seconds=12 * m, session_seconds=19 * m),
        make_task(id="d7", app="Codex · api-server", title="Eski bağımlılıkları yükselt", state="error",
                  model="gpt-6-codex", started_at=now - 70 * m, last_activity_at=now - 40 * m,
                  active_seconds=10 * m, session_seconds=12 * m, detail="testler başarısız"),
        make_task(id="a1", app="Antigravity", title="Antigravity", state="unknown", last_activity_at=now - 4 * m,
                  detail="son etkinlik var, ne yaptığı bilinmiyor", kind="app"),
        make_task(id="a2", app="Claude masaüstü", title="Claude masaüstü", state="idle", last_activity_at=now - 50 * m,
                  detail="Açık; yakın zamanda etkinlik yok", kind="app"),
    ]
    tasks[6]["last_activity_at"] = now - 5 * m   # hata hâlâ yakın
    return {
        "generated_at": now, "tasks": tasks, "errors": [],
        "scheduled": [{"id": "c1", "title": "Günlük özet raporu", "next_run_at": now + 35 * m, "last_status": "ok", "last_run_at": now - 12 * m},
                      {"id": "c2", "title": "Yedekleme senkronu", "next_run_at": now + 2 * 3600, "last_status": "ok", "last_run_at": now - 3600}],
        "queues": [{"id": "q1", "title": "Örnek araştırma kuyruğu", "done": 41, "total": 60,
                    "phase": "2 görev çalışıyor · 17 sırada", "running": ["Görev A", "Görev B"]}],
        "quotas": [
            {"provider": "Claude", "label": "Session", "window": "session", "used_pct": 23, "reset_at": now + 3 * 3600},
            {"provider": "Claude", "label": "Weekly", "window": "week", "used_pct": 74, "reset_at": now + 3 * 86400},
            {"provider": "Codex", "label": "Session", "window": "session", "used_pct": 89, "reset_at": now + 2 * 3600},
            {"provider": "Gemini", "label": "7d", "window": "week", "used_pct": 100, "reset_at": now + 20 * 3600}],
        "calendar": [
            {"id": "demo-cal-1", "uid": "demo-cal-1", "source_id": "google-demo", "source_name": "Google",
             "provider": "google", "title": "Claude haftalık hak sıfırlaması",
             "start_at": now + 18 * m, "end_at": now + 33 * m, "all_day": False,
             "location": "", "description": "", "category": "ai_reset", "alarm_minutes": []},
            {"id": "demo-cal-2", "uid": "demo-cal-2", "source_id": "icloud-demo", "source_name": "iCloud",
             "provider": "icloud", "title": "Codex 5 saatlik limit yenileme",
             "start_at": now + 95 * m, "end_at": now + 110 * m, "all_day": False,
             "location": "", "description": "", "category": "ai_reset", "alarm_minutes": []},
            {"id": "demo-cal-3", "uid": "demo-cal-3", "source_id": "outlook-demo", "source_name": "Outlook",
             "provider": "outlook", "title": "Ürün senkron toplantısı",
             "start_at": now + 3 * 3600, "end_at": now + 3 * 3600 + 30 * m, "all_day": False,
             "location": "Teams", "description": "", "category": "event", "alarm_minutes": []},
            {"id": "demo-cal-4", "uid": "demo-cal-4", "source_id": "google-demo", "source_name": "Google",
             "provider": "google", "title": "Gemini Pro kota yenileme",
             "start_at": now + 26 * 3600, "end_at": now + 26 * 3600 + 15 * m, "all_day": False,
             "location": "", "description": "", "category": "ai_reset", "alarm_minutes": []},
        ],
        "calendar_sources": [
            {"id": "google-demo", "name": "Google", "provider": "google", "enabled": True,
             "status": "ok", "last_sync": now - 120, "error": "", "event_count": 2,
             "url_masked": "https://calendar.google.com/calendar/ical/•••"},
            {"id": "outlook-demo", "name": "Outlook", "provider": "outlook", "enabled": True,
             "status": "ok", "last_sync": now - 180, "error": "", "event_count": 1,
             "url_masked": "https://outlook.office365.com/owa/calendar/•••"},
            {"id": "icloud-demo", "name": "iCloud", "provider": "icloud", "enabled": True,
             "status": "ok", "last_sync": now - 90, "error": "", "event_count": 1,
             "url_masked": "https://p12-caldav.icloud.com/published/2/•••"},
        ],
        "summary": summarize_state(tasks, now),
    }
