from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from agent_radar import app as app_mod
from agent_radar import demo, events, snapshot
from agent_radar.collectors import calendar as cal
from agent_radar.config import Config

# Fixed reference instant: 2026-12-23 12:00:00 UTC (Wednesday)
NOW_DT = datetime(2026, 12, 23, 12, 0, 0, tzinfo=timezone.utc)
NOW = NOW_DT.timestamp()


def _ics(*events_blocks: str, extra: str = "") -> str:
    body = "\r\n".join(events_blocks)
    return f"BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//Test//Calendar//EN\r\n{extra}{body}\r\nEND:VCALENDAR\r\n"


def _vevent(*lines: str) -> str:
    return "BEGIN:VEVENT\r\n" + "\r\n".join(lines) + "\r\nEND:VEVENT"


def _make_cfg(tmp_path: Path, calendar_cfg: dict | None = None) -> Config:
    cfg = Config(path=tmp_path / "config.json")
    if calendar_cfg is not None:
        merged = dict(cfg.get("calendar"))
        merged.update(calendar_cfg)
        cfg.set("calendar", merged)
    return cfg


# ---------- URL normalization, provider detection & masking ----------


@pytest.mark.parametrize(("raw", "expected"), [
    ("webcal://p42-caldav.icloud.com/published/2/abc", "https://p42-caldav.icloud.com/published/2/abc"),
    ("webcals://example.com/cal.ics", "https://example.com/cal.ics"),
    ("  WEBCAL://calendar.google.com/cal.ics  ", "https://calendar.google.com/cal.ics"),
    ("https://example.com/a.ics", "https://example.com/a.ics"),
    ("", ""),
])
def test_normalize_url(raw, expected):
    assert cal.normalize_url(raw) == expected


@pytest.mark.parametrize(("url", "expected"), [
    ("https://calendar.google.com/calendar/ical/user%40gmail.com/private-secret/basic.ics", "google"),
    ("https://outlook.live.com/owa/calendar/0000/1111/cid-123/calendar.ics", "outlook"),
    ("https://outlook.office365.com/owa/calendar/abc@corp.com/def/calendar.ics", "outlook"),
    ("webcal://p42-caldav.icloud.com/published/2/ABCDEF123456", "icloud"),
    ("https://example.com/team/schedule.ics", "ics"),
    ("file:///C:/Users/test/local.ics", "ics"),
    (r"C:\Users\test\local.ics", "ics"),
    ("", "ics"),
])
def test_detect_provider(url, expected):
    assert cal.detect_provider(url) == expected


def test_mask_url_hides_secrets_emails_and_query_values():
    google = "https://calendar.google.com/calendar/ical/alice%40gmail.com/private-987654321abcdef/basic.ics?token=supersecret&foo=bar"
    masked = cal.mask_url(google)
    assert "alice" not in masked
    assert "987654321abcdef" not in masked
    assert "supersecret" not in masked
    assert "bar" not in masked
    assert "private-***" in masked
    assert "token=***" in masked
    assert "foo=***" in masked
    assert masked.endswith("basic.ics?token=***&foo=***")

    local_masked = cal.mask_url("file:///C:/secret/dir/my.ics")
    assert "secret" not in local_masked
    assert local_masked.endswith("my.ics")

    plain_path = cal.mask_url(r"C:\Users\secret\work.ics")
    assert "secret" not in plain_path
    assert plain_path.endswith("work.ics")


# ---------- AI / quota reset classification ----------


@pytest.mark.parametrize("title", [
    "Claude haftalık hak sıfırlaması",
    "Codex 5h limit yenileme",
    "Gemini Pro quota reset",
    "OpenAI credit renewal",
    "AI kotası yenileniyor",
    "Antigravity reset",
])
def test_is_ai_reset_positive(title):
    assert cal.is_ai_reset(title) is True


@pytest.mark.parametrize("title", [
    "Daily standup",
    "Email check",
    "Hakan ile kahve",
    "Dentist appointment",
    "Unlimited gym pass",
])
def test_is_ai_reset_negative(title):
    assert cal.is_ai_reset(title) is False


# ---------- RFC 5545 ICS parsing ----------


def test_parse_ics_unfolding_and_unescaping():
    text = (
        "BEGIN:VCALENDAR\r\n"
        "VERSION:2.0\r\n"
        "BEGIN:VEVENT\r\n"
        "UID:fold-1\r\n"
        "DTSTART:20261223T130000Z\r\n"
        "DTEND:20261223T140000Z\r\n"
        "SUMMARY:Sprint\\, Review\\; Q4 \r\n"
        " (Part 2)\r\n"
        "DESCRIPTION:Line 1\\nLine 2\\\\path\n\tcontinued\r\n"
        "LOCATION:Room A\\, Floor 3\r\n"
        "END:VEVENT\r\n"
        "END:VCALENDAR\r\n"
    )
    items = cal.parse_ics(text, "s1", "Work", "ics", now=NOW)
    assert len(items) == 1
    ev = items[0]
    assert ev["title"] == "Sprint, Review; Q4 (Part 2)"
    assert ev["location"] == "Room A, Floor 3"
    assert ev["description"] == "Line 1 Line 2\\pathcontinued"


def test_parse_ics_utc_floating_all_day_and_duration():
    text = _ics(
        _vevent(
            "UID:utc-1",
            "SUMMARY:UTC Meeting",
            "DTSTART:20261223T130000Z",
            "DTEND:20261223T143000Z",
        ),
        _vevent(
            "UID:float-1",
            "SUMMARY:Floating Local",
            "DTSTART:20261223T150000",
            "DURATION:PT45M",
        ),
        _vevent(
            "UID:allday-1",
            "SUMMARY:Company Holiday",
            "DTSTART;VALUE=DATE:20261224",
        ),
    )
    items = cal.parse_ics(text, "s1", "Src", "ics", now=NOW, horizon_hours=48)
    by_uid = {e["uid"]: e for e in items}
    assert len(by_uid) == 3

    utc_ev = by_uid["utc-1"]
    assert utc_ev["start_at"] == datetime(2026, 12, 23, 13, 0, tzinfo=timezone.utc).timestamp()
    assert utc_ev["end_at"] - utc_ev["start_at"] == 90 * 60
    assert utc_ev["all_day"] is False

    float_ev = by_uid["float-1"]
    local_tz = datetime.now().astimezone().tzinfo or timezone.utc
    assert float_ev["start_at"] == datetime(2026, 12, 23, 15, 0, tzinfo=local_tz).timestamp()
    assert float_ev["end_at"] - float_ev["start_at"] == 45 * 60

    ad = by_uid["allday-1"]
    assert ad["all_day"] is True
    assert ad["end_at"] - ad["start_at"] == 86400


def test_parse_ics_vtimezone_windows_and_iana():
    vtz_block = (
        "BEGIN:VTIMEZONE\r\n"
        "TZID:Turkey Standard Time\r\n"
        "BEGIN:STANDARD\r\n"
        "DTSTART:19700101T000000\r\n"
        "TZOFFSETFROM:+0300\r\n"
        "TZOFFSETTO:+0300\r\n"
        "END:STANDARD\r\n"
        "END:VTIMEZONE\r\n"
        "BEGIN:VTIMEZONE\r\n"
        "TZID:Eastern Standard Time\r\n"
        "BEGIN:STANDARD\r\n"
        "DTSTART:19701101T020000\r\n"
        "TZOFFSETFROM:-0400\r\n"
        "TZOFFSETTO:-0500\r\n"
        "RRULE:FREQ=YEARLY;BYMONTH=11;BYDAY=1SU\r\n"
        "END:STANDARD\r\n"
        "BEGIN:DAYLIGHT\r\n"
        "DTSTART:19700308T020000\r\n"
        "TZOFFSETFROM:-0500\r\n"
        "TZOFFSETTO:-0400\r\n"
        "RRULE:FREQ=YEARLY;BYMONTH=3;BYDAY=2SU\r\n"
        "END:DAYLIGHT\r\n"
        "END:VTIMEZONE\r\n"
    )
    text = _ics(
        _vevent(
            "UID:tr-win",
            "SUMMARY:Istanbul Win",
            "DTSTART;TZID=Turkey Standard Time:20261223T160000",
            "DURATION:PT30M",
        ),
        _vevent(
            "UID:tr-iana",
            "SUMMARY:Istanbul IANA",
            "DTSTART;TZID=Europe/Istanbul:20261223T160000",
            "DURATION:PT30M",
        ),
        _vevent(
            "UID:ny-win",
            "SUMMARY:New York Win",
            "DTSTART;TZID=Eastern Standard Time:20261223T090000",
            "DURATION:PT30M",
        ),
        _vevent(
            "UID:ny-iana",
            "SUMMARY:New York IANA",
            "DTSTART;TZID=America/New_York:20261223T090000",
            "DURATION:PT30M",
        ),
        extra=vtz_block,
    )
    items = cal.parse_ics(text, "s1", "TZ", "outlook", now=NOW)
    by_uid = {e["uid"]: e for e in items}
    expected_tr = datetime(2026, 12, 23, 13, 0, tzinfo=timezone.utc).timestamp()
    expected_ny = datetime(2026, 12, 23, 14, 0, tzinfo=timezone.utc).timestamp()
    assert by_uid["tr-win"]["start_at"] == expected_tr
    assert by_uid["tr-iana"]["start_at"] == expected_tr
    assert by_uid["ny-win"]["start_at"] == expected_ny
    assert by_uid["ny-iana"]["start_at"] == expected_ny


def test_parse_ics_skips_cancelled_and_parses_valarms():
    text = _ics(
        _vevent(
            "UID:cancel-1",
            "SUMMARY:Cancelled Sync",
            "STATUS:CANCELLED",
            "DTSTART:20261223T130000Z",
            "DTEND:20261223T140000Z",
        ),
        _vevent(
            "UID:alarm-1",
            "SUMMARY:With Alarms",
            "DTSTART:20261223T150000Z",
            "DTEND:20261223T160000Z",
            "BEGIN:VALARM",
            "ACTION:DISPLAY",
            "TRIGGER:-PT15M",
            "END:VALARM",
            "BEGIN:VALARM",
            "ACTION:DISPLAY",
            "TRIGGER:-PT1H",
            "END:VALARM",
            "BEGIN:VALARM",
            "ACTION:DISPLAY",
            "TRIGGER:PT0S",
            "END:VALARM",
        ),
    )
    items = cal.parse_ics(text, "s1", "S", "ics", now=NOW)
    assert [e["uid"] for e in items] == ["alarm-1"]
    assert items[0]["alarm_minutes"] == [0, 15, 60]


def test_parse_ics_rrule_daily_interval_count_and_until():
    text = _ics(
        _vevent(
            "UID:daily-count",
            "SUMMARY:Daily Count",
            "DTSTART:20261223T130000Z",
            "DURATION:PT30M",
            "RRULE:FREQ=DAILY;INTERVAL=2;COUNT=3",
        ),
        _vevent(
            "UID:daily-until",
            "SUMMARY:Daily Until",
            "DTSTART:20261223T140000Z",
            "DURATION:PT30M",
            "RRULE:FREQ=DAILY;UNTIL=20261225T235959Z",
        ),
    )
    items = cal.parse_ics(text, "s1", "S", "ics", now=NOW, horizon_hours=24 * 14)
    count_dates = [
        datetime.fromtimestamp(e["start_at"], tz=timezone.utc).strftime("%Y-%m-%d")
        for e in items if e["uid"] == "daily-count"
    ]
    until_dates = [
        datetime.fromtimestamp(e["start_at"], tz=timezone.utc).strftime("%Y-%m-%d")
        for e in items if e["uid"] == "daily-until"
    ]
    assert count_dates == ["2026-12-23", "2026-12-25", "2026-12-27"]
    assert until_dates == ["2026-12-23", "2026-12-24", "2026-12-25"]


def test_parse_ics_rrule_weekly_byday_and_monthly_rules():
    text = _ics(
        _vevent(
            "UID:weekly-1",
            "SUMMARY:MWF Standup",
            "DTSTART:20261223T130000Z",
            "DURATION:PT15M",
            "RRULE:FREQ=WEEKLY;BYDAY=MO,WE,FR",
        ),
        _vevent(
            "UID:monthly-ord",
            "SUMMARY:First Monday",
            "DTSTART:20261207T100000Z",
            "DURATION:PT1H",
            "RRULE:FREQ=MONTHLY;BYDAY=1MO",
        ),
        _vevent(
            "UID:monthly-day",
            "SUMMARY:Monthly 28th",
            "DTSTART:20261128T110000Z",
            "DURATION:PT1H",
            "RRULE:FREQ=MONTHLY;BYMONTHDAY=28",
        ),
    )
    items = cal.parse_ics(text, "s1", "S", "ics", now=NOW, horizon_hours=24 * 20)
    weekly = [
        datetime.fromtimestamp(e["start_at"], tz=timezone.utc).strftime("%Y-%m-%d")
        for e in items if e["uid"] == "weekly-1"
    ]
    assert weekly[:5] == ["2026-12-23", "2026-12-25", "2026-12-28", "2026-12-30", "2027-01-01"]

    monthly_ord = [
        datetime.fromtimestamp(e["start_at"], tz=timezone.utc).strftime("%Y-%m-%d")
        for e in items if e["uid"] == "monthly-ord"
    ]
    assert monthly_ord == ["2027-01-04"]

    monthly_day = [
        datetime.fromtimestamp(e["start_at"], tz=timezone.utc).strftime("%Y-%m-%d")
        for e in items if e["uid"] == "monthly-day"
    ]
    assert monthly_day == ["2026-12-28"]


def test_parse_ics_exdate_and_recurrence_id_override():
    text = _ics(
        _vevent(
            "UID:series-1",
            "SUMMARY:Daily Series",
            "DTSTART:20261223T130000Z",
            "DURATION:PT30M",
            "RRULE:FREQ=DAILY;COUNT=5",
            "EXDATE:20261224T130000Z",
        ),
        _vevent(
            "UID:series-1",
            "RECURRENCE-ID:20261225T130000Z",
            "SUMMARY:Moved Occurrence",
            "DTSTART:20261225T160000Z",
            "DURATION:PT45M",
        ),
        _vevent(
            "UID:series-1",
            "RECURRENCE-ID:20261226T130000Z",
            "STATUS:CANCELLED",
            "SUMMARY:Cancelled Occurrence",
            "DTSTART:20261226T130000Z",
            "DURATION:PT30M",
        ),
    )
    items = cal.parse_ics(text, "s1", "S", "ics", now=NOW, horizon_hours=24 * 10)
    summary_times = [
        (e["title"], datetime.fromtimestamp(e["start_at"], tz=timezone.utc).strftime("%Y-%m-%d %H:%M"))
        for e in items
    ]
    assert summary_times == [
        ("Daily Series", "2026-12-23 13:00"),
        ("Moved Occurrence", "2026-12-25 16:00"),
        ("Daily Series", "2026-12-27 13:00"),
    ]


# ---------- CalendarStore ----------


def test_calendar_store_merges_sources_and_isolates_errors(tmp_path, monkeypatch):
    monkeypatch.setattr(cal.time, "time", lambda: NOW)
    cfg = _make_cfg(tmp_path, {
        "sources": [
            {"id": "g1", "name": "Google", "url": "https://calendar.google.com/a/basic.ics", "provider": "google", "enabled": True},
            {"id": "o1", "name": "Outlook", "url": "https://outlook.office365.com/b/calendar.ics", "provider": "outlook", "enabled": True},
            {"id": "i1", "name": "iCloud", "url": "https://p42-caldav.icloud.com/c", "provider": "icloud", "enabled": True},
            {"id": "bad", "name": "Broken", "url": "https://example.com/fail.ics", "provider": "ics", "enabled": True},
        ],
    })
    feeds = {
        "https://calendar.google.com/a/basic.ics": _ics(_vevent(
            "UID:g", "SUMMARY:Claude reset", "DTSTART:20261223T150000Z", "DURATION:PT15M"
        )),
        "https://outlook.office365.com/b/calendar.ics": _ics(_vevent(
            "UID:o", "SUMMARY:Team sync", "DTSTART:20261223T130000Z", "DURATION:PT30M"
        )),
        "https://p42-caldav.icloud.com/c": _ics(_vevent(
            "UID:i", "SUMMARY:Dentist", "DTSTART:20261223T140000Z", "DURATION:PT30M"
        )),
    }

    def fake_fetcher(url, etag=None):
        if url not in feeds:
            raise RuntimeError("timeout fetching feed")
        return feeds[url], f"etag-{hash(url)}", False

    store = cal.CalendarStore(cfg, cache_path=tmp_path / "cache.json", fetcher=fake_fetcher)
    store.refresh(force=True)

    merged = store.get(now=NOW)
    assert [e["provider"] for e in merged] == ["outlook", "icloud", "google"]
    assert [e["title"] for e in merged] == ["Team sync", "Dentist", "Claude reset"]

    status = {s["id"]: s for s in store.get_sources_status()}
    assert status["g1"]["status"] == "ok" and status["g1"]["event_count"] == 1
    assert status["o1"]["status"] == "ok" and status["o1"]["event_count"] == 1
    assert status["i1"]["status"] == "ok" and status["i1"]["event_count"] == 1
    assert status["bad"]["status"] == "error"
    assert "timeout" in status["bad"]["error"]


def test_calendar_store_local_ics_file_via_real_fetch_ics(tmp_path, monkeypatch):
    monkeypatch.setattr(cal.time, "time", lambda: NOW)
    ics_file = tmp_path / "local.ics"
    ics_file.write_text(_ics(_vevent(
        "UID:loc-1",
        "SUMMARY:Codex quota reset",
        "DTSTART:20261223T130000Z",
        "DURATION:PT15M",
    )), encoding="utf-8")

    cfg = _make_cfg(tmp_path, {
        "sources": [
            {"id": "loc", "name": "Local", "url": str(ics_file), "provider": "ics", "enabled": True},
        ],
    })
    store = cal.CalendarStore(cfg, cache_path=tmp_path / "cache.json")
    store.refresh(force=True)

    items = store.get(now=NOW)
    assert len(items) == 1
    assert items[0]["title"] == "Codex quota reset"
    assert items[0]["category"] == "ai_reset"


def test_calendar_store_etag_304_and_disk_persistence(tmp_path, monkeypatch):
    monkeypatch.setattr(cal.time, "time", lambda: NOW)
    cache_path = tmp_path / "cache.json"
    url = "https://example.com/feed.ics"
    cfg = _make_cfg(tmp_path, {
        "sources": [{"id": "s1", "name": "Feed", "url": url, "provider": "ics", "enabled": True}],
    })
    feed_text = _ics(_vevent(
        "UID:et-1",
        "SUMMARY:ETag Event",
        "DTSTART:20261223T140000Z",
        "DURATION:PT30M",
    ))
    seen_etags = []

    def fetcher_initial(u, etag=None):
        seen_etags.append(etag)
        return feed_text, '"v1"', False

    store1 = cal.CalendarStore(cfg, cache_path=cache_path, fetcher=fetcher_initial)
    store1.refresh()
    assert seen_etags == [None]
    assert len(store1.get(now=NOW)) == 1
    assert cache_path.exists()

    # Reload into a new store instance and verify 304 preserves cached events
    def fetcher_304(u, etag=None):
        seen_etags.append(etag)
        return None, etag, True

    store2 = cal.CalendarStore(cfg, cache_path=cache_path, fetcher=fetcher_304)
    assert len(store2.get(now=NOW)) == 1
    store2.refresh()
    assert seen_etags == [None, '"v1"']
    assert len(store2.get(now=NOW)) == 1
    assert store2.get_sources_status()[0]["status"] == "ok"


def test_calendar_store_add_toggle_remove_updates_config(tmp_path):
    cfg = _make_cfg(tmp_path)
    store = cal.CalendarStore(cfg, cache_path=tmp_path / "cache.json", fetcher=lambda u, etag=None: (_ics(), None, False))

    src = store.add_source("webcal://p42-caldav.icloud.com/published/2/tok", name="My iCloud")
    assert src["provider"] == "icloud"
    assert src["url"].startswith("https://")
    assert len(cfg.get("calendar")["sources"]) == 1

    assert store.set_source_enabled(src["id"], False) is True
    assert cfg.get("calendar")["sources"][0]["enabled"] is False
    assert store.set_source_enabled("missing", True) is False

    assert store.remove_source(src["id"]) is True
    assert cfg.get("calendar")["sources"] == []
    assert store.remove_source("missing") is False


# ---------- CalendarNotifier ----------


def _ev(eid: str, title: str, start_at: float, *, all_day: bool = False, alarm_minutes=None, category: str = "event"):
    return {
        "id": eid,
        "title": title,
        "start_at": start_at,
        "end_at": start_at + (86400 if all_day else 1800),
        "all_day": all_day,
        "source_name": "Google",
        "provider": "google",
        "category": category,
        "alarm_minutes": alarm_minutes or [],
    }


def test_calendar_notifier_triggers_at_15_and_0_and_dedups():
    notifier = events.CalendarNotifier()
    start = NOW + 30 * 60
    evs = [_ev("e1", "Claude reset", start, category="ai_reset")]

    # Warm up before any trigger window
    assert notifier.check(evs, NOW, [15, 0]) is None

    # 15m before start -> fires once
    n15 = notifier.check(evs, start - 15 * 60 + 5, [15, 0])
    assert n15 is not None
    assert n15["kind"] == "calendar"
    assert n15["lead_minutes"] == 15
    assert n15["category"] == "ai_reset"

    # Subsequent 5s ticks deduplicated
    assert notifier.check(evs, start - 15 * 60 + 10, [15, 0]) is None
    assert notifier.check(evs, start - 15 * 60 + 15, [15, 0]) is None

    # 0m before start -> fires once
    n0 = notifier.check(evs, start + 2, [15, 0])
    assert n0 is not None
    assert n0["lead_minutes"] == 0
    assert notifier.check(evs, start + 7, [15, 0]) is None


def test_calendar_notifier_cold_start_suppresses_stale_but_fires_due():
    notifier = events.CalendarNotifier()
    stale = _ev("stale", "Old meeting", NOW - 300)        # 0m trigger passed > 120s ago
    due_now = _ev("due", "Current meeting", NOW - 30)     # 0m trigger within 120s grace
    note = notifier.check([stale, due_now], NOW, [15, 0])
    assert note is not None
    assert note["id"] == "due"
    assert note["count"] == 1


def test_calendar_notifier_all_day_skips_15m_unless_valarm():
    notifier = events.CalendarNotifier()
    midnight = NOW + 30 * 60
    ad_plain = _ev("ad1", "Holiday", midnight, all_day=True)
    ad_alarm = _ev("ad2", "Tax Day", midnight, all_day=True, alarm_minutes=[15])

    assert notifier.check([ad_plain], NOW, [15, 0]) is None
    assert notifier.check([ad_plain], midnight - 15 * 60 + 1, [15, 0]) is None
    n0 = notifier.check([ad_plain], midnight + 1, [15, 0])
    assert n0 is not None and n0["lead_minutes"] == 0

    notifier2 = events.CalendarNotifier()
    assert notifier2.check([ad_alarm], NOW, [15, 0]) is None
    n_alarm = notifier2.check([ad_alarm], midnight - 15 * 60 + 1, [15, 0])
    assert n_alarm is not None and n_alarm["id"] == "ad2" and n_alarm["lead_minutes"] == 15


def test_calendar_notifier_summarizes_simultaneous_and_respects_valarm():
    notifier = events.CalendarNotifier()
    start = NOW + 60 * 60
    evs = [
        _ev("e1", "Alpha Sync", start),
        _ev("e2", "Beta Sync", start),
        _ev("e3", "Gamma Sync", start),
        _ev("e4", "Custom Alarm", NOW + 30 * 60, alarm_minutes=[30]),
    ]
    assert notifier.check(evs, NOW - 10, [15, 0]) is None

    # VALARM at 30m before e4 fires even though 30 is not in reminder_minutes
    n_valarm = notifier.check(evs, NOW + 1, [15, 0])
    assert n_valarm is not None and n_valarm["id"] == "e4" and n_valarm["lead_minutes"] == 30

    # Simultaneous 15m reminders summarize with count > 1
    n_multi = notifier.check(evs, start - 15 * 60 + 5, [15, 0])
    assert n_multi is not None
    assert n_multi["count"] == 3
    assert "+1" in n_multi["title"]


# ---------- Config, Snapshot, Privacy, Demo & App API integration ----------


def test_config_load_merges_partial_calendar_with_defaults(tmp_path):
    cfg_path = tmp_path / "config.json"
    cfg_path.write_text(json.dumps({
        "calendar": {"refresh_minutes": 12},
    }), encoding="utf-8")
    cfg = Config(path=cfg_path)
    cal_cfg = cfg.get("calendar")
    assert cal_cfg["refresh_minutes"] == 12
    assert cal_cfg["horizon_hours"] == 168
    assert cal_cfg["reminder_minutes"] == [15, 0]
    assert cal_cfg["sources"] == []


def test_build_snapshot_and_apply_privacy_for_calendar():
    class FakeCalendar:
        def get(self, now=None):
            return [{
                "id": "cal:1",
                "title": "Secret Planning",
                "location": "HQ Room 9",
                "description": "Private notes",
                "source_name": "Personal Google",
                "provider": "google",
                "start_at": NOW + 600,
                "end_at": NOW + 2400,
            }]

        def get_sources_status(self):
            return [{
                "id": "g1",
                "name": "Personal Google",
                "provider": "google",
                "url_masked": "https://calendar.google.com/calendar/ical/***",
                "error": "boom",
                "status": "ok",
            }]

    snap = snapshot.build_snapshot(cfg={}, quotas=None, calendar=FakeCalendar(), now=NOW)
    assert len(snap["calendar"]) == 1
    assert len(snap["calendar_sources"]) == 1
    assert snap["calendar"][0]["title"] == "Secret Planning"

    masked = snapshot.apply_privacy(snap)
    assert masked["calendar"][0]["title"] == "•••"
    assert masked["calendar"][0]["location"] == ""
    assert masked["calendar"][0]["description"] == ""
    assert masked["calendar"][0]["source_name"] == "google"
    assert masked["calendar_sources"][0]["name"] == "•••"
    assert masked["calendar_sources"][0]["url_masked"] == ""
    assert masked["calendar_sources"][0]["error"] == ""


def test_demo_snapshot_includes_google_outlook_and_icloud():
    snap = demo.demo_snapshot(now=NOW)
    ev_providers = {e["provider"] for e in snap["calendar"]}
    src_providers = {s["provider"] for s in snap["calendar_sources"]}
    assert {"google", "outlook", "icloud"}.issubset(ev_providers)
    assert {"google", "outlook", "icloud"}.issubset(src_providers)


def test_app_calendar_api_validates_and_persists(tmp_path, monkeypatch):
    app = app_mod.App(demo=False)
    app.cfg = _make_cfg(tmp_path)
    monkeypatch.setattr(app, "_sync_calendar_view", lambda: None)
    monkeypatch.setattr(app, "push_config", lambda: None)

    assert app.calendar_add("")["ok"] is False
    assert app.calendar_add("ftp://bad.example/cal.ics")["ok"] is False

    added = app.calendar_add("webcal://p42-caldav.icloud.com/published/2/secret123", name="iOS")
    assert added["ok"] is True
    src = added["source"]
    assert "url" not in src
    assert src["url_masked"]
    assert src["provider"] == "icloud"
    assert len(app.cfg.get("calendar")["sources"]) == 1

    assert app.calendar_toggle(src["id"], False)["ok"] is True
    assert app.cfg.get("calendar")["sources"][0]["enabled"] is False
    assert app.calendar_toggle("nope", True)["ok"] is False

    assert app.calendar_reminders("not-a-list")["ok"] is False
    assert app.calendar_reminders([-5])["ok"] is False
    assert app.calendar_reminders([True])["ok"] is False
    rem = app.calendar_reminders([0, 30, 15, 15])
    assert rem == {"ok": True, "reminder_minutes": [30, 15, 0]}
    assert app.cfg.get("calendar")["reminder_minutes"] == [30, 15, 0]

    assert app.calendar_remove(src["id"])["ok"] is True
    assert app.cfg.get("calendar")["sources"] == []
    assert app.calendar_remove("nope")["ok"] is False


# ---------- Per-calendar reminders & source editing ----------


def test_parse_reminder_minutes():
    assert cal.parse_reminder_minutes(None) is None
    assert cal.parse_reminder_minutes("") is None
    assert cal.parse_reminder_minutes("   , ;  ") is None
    assert cal.parse_reminder_minutes("60, 15, 0") == [60, 15, 0]
    assert cal.parse_reminder_minutes("0; 15  60 15") == [60, 15, 0]
    assert cal.parse_reminder_minutes([5, 60, 5, 0]) == [60, 5, 0]
    assert cal.parse_reminder_minutes([]) == []

    for bad in ("abc", "15, nope", "-5", "10081", [-1], [10081], [True], ["15"], 15):
        with pytest.raises(ValueError):
            cal.parse_reminder_minutes(bad)


def test_calendar_store_update_source_clears_etag_and_manages_reminders(tmp_path, monkeypatch):
    monkeypatch.setattr(cal.time, "time", lambda: NOW)
    cache_path = tmp_path / "cache.json"
    url1 = "https://example.com/first.ics"
    url2 = "https://calendar.google.com/calendar/ical/user%40gmail.com/private-abc/basic.ics"
    feeds = {
        url1: (_ics(_vevent("UID:e1", "SUMMARY:First", "DTSTART:20261223T140000Z", "DURATION:PT30M")), '"etag-1"', False),
        url2: (_ics(_vevent("UID:e2", "SUMMARY:Second", "DTSTART:20261223T150000Z", "DURATION:PT30M")), '"etag-2"', False),
    }
    seen_etags = []

    def fetcher(u, etag=None):
        seen_etags.append((u, etag))
        return feeds[u]

    cfg = _make_cfg(tmp_path)
    store = cal.CalendarStore(cfg, cache_path=cache_path, fetcher=fetcher)
    src = store.add_source(url1, name="Original", reminder_minutes="60, 15")
    assert src["reminder_minutes"] == [60, 15]
    store.refresh()
    assert seen_etags[-1] == (url1, None)

    got = store.get_source(src["id"])
    assert got is not None and got["url"] == url1 and got["reminder_minutes"] == [60, 15]
    assert store.get_source("missing") is None

    # Events & status carry custom reminder_minutes
    assert store.get(now=NOW)[0]["reminder_minutes"] == [60, 15]
    assert store.get_sources_status()[0]["reminder_minutes"] == [60, 15]

    # Updating name/provider/reminders without changing URL preserves etag and updates cached event metadata
    updated_meta = store.update_source(src["id"], name="Renamed", provider="outlook", reminder_minutes=[])
    assert updated_meta["name"] == "Renamed"
    assert updated_meta["provider"] == "outlook"
    assert updated_meta["reminder_minutes"] == []
    assert store.get(now=NOW)[0]["source_name"] == "Renamed"
    assert store.get(now=NOW)[0]["provider"] == "outlook"
    assert store.get(now=NOW)[0]["reminder_minutes"] == []
    assert store.get_sources_status()[0]["reminder_minutes"] == []
    assert store._entries[src["id"]]["etag"] == '"etag-1"'

    # Changing URL clears cached etag/raw_ics, persists cache, and auto-detects provider when blank
    updated_url = store.update_source(src["id"], url=url2, name="Google Cal", provider="", reminder_minutes=None)
    assert updated_url["url"] == url2
    assert updated_url["provider"] == "google"
    assert "reminder_minutes" not in updated_url
    assert "etag" not in store._entries[src["id"]]
    assert "raw_ics" not in store._entries[src["id"]]
    persisted = json.loads(cache_path.read_text(encoding="utf-8"))
    assert "etag" not in persisted["sources"][src["id"]]
    assert "raw_ics" not in persisted["sources"][src["id"]]
    assert store.get_sources_status()[0]["reminder_minutes"] is None

    store.refresh()
    assert seen_etags[-1] == (url2, None)
    assert "reminder_minutes" not in store.get(now=NOW)[0]
    assert store.update_source("missing", name="X") is None


def test_calendar_notifier_per_source_reminder_override_and_silence():
    notifier = events.CalendarNotifier()
    start = NOW + 90 * 60
    ev_custom = _ev("c1", "Early Alert", start)
    ev_custom["reminder_minutes"] = [60]
    ev_muted = _ev("m1", "Muted Event", start)
    ev_muted["reminder_minutes"] = []
    ev_global = _ev("g1", "Global Event", start)
    evs = [ev_custom, ev_muted, ev_global]

    # Warm up before any trigger window
    assert notifier.check(evs, NOW, [15, 0]) is None

    # 60m before start: only ev_custom fires (overrides global [15, 0])
    n60 = notifier.check(evs, start - 60 * 60 + 5, [15, 0])
    assert n60 is not None
    assert n60["id"] == "c1"
    assert n60["lead_minutes"] == 60

    # 15m before start: only ev_global fires (ev_custom overridden to [60], ev_muted silenced)
    n15 = notifier.check(evs, start - 15 * 60 + 5, [15, 0])
    assert n15 is not None
    assert n15["id"] == "g1"
    assert n15["lead_minutes"] == 15
    assert n15["count"] == 1

    # 0m before start: only ev_global fires
    n0 = notifier.check(evs, start + 5, [15, 0])
    assert n0 is not None
    assert n0["id"] == "g1"
    assert n0["lead_minutes"] == 0
    assert n0["count"] == 1


def test_app_calendar_get_source_and_update_end_to_end(tmp_path, monkeypatch):
    app = app_mod.App(demo=False)
    app.cfg = _make_cfg(tmp_path)
    app.calendar = cal.CalendarStore(
        app.cfg,
        cache_path=tmp_path / "cache.json",
        fetcher=lambda u, etag=None: (_ics(), '"v1"', False),
    )
    monkeypatch.setattr(app, "_sync_calendar_view", lambda: None)

    assert app.calendar_get_source("missing") == {"ok": False, "error": "not_found"}
    assert app.calendar_add("https://example.com/a.ics", name="Bad", reminder_minutes="nope")["ok"] is False

    added = app.calendar_add(
        "https://example.com/a.ics", name="Work", provider="ics", reminder_minutes="60, 15, 0"
    )
    assert added["ok"] is True
    sid = added["source"]["id"]
    assert added["source"]["reminder_minutes"] == [60, 15, 0]

    fetched = app.calendar_get_source(sid)
    assert fetched["ok"] is True
    assert fetched["source"]["url"] == "https://example.com/a.ics"
    assert fetched["source"]["name"] == "Work"
    assert fetched["source"]["reminder_minutes"] == [60, 15, 0]

    assert app.calendar_update(sid, "https://example.com/a.ics", name="Work", reminder_minutes="bad")["ok"] is False
    assert app.calendar_update("missing", "https://example.com/a.ics", name="Work") == {"ok": False, "error": "not_found"}

    upd = app.calendar_update(
        sid,
        "webcal://p42-caldav.icloud.com/published/2/tok",
        name="Personal iCloud",
        provider="",
        reminder_minutes="30, 5",
    )
    assert upd["ok"] is True
    assert "url" not in upd["source"]
    assert upd["source"]["provider"] == "icloud"
    assert upd["source"]["name"] == "Personal iCloud"
    assert upd["source"]["reminder_minutes"] == [30, 5]

    fetched2 = app.calendar_get_source(sid)
    assert fetched2["source"]["url"] == "https://p42-caldav.icloud.com/published/2/tok"
    assert fetched2["source"]["reminder_minutes"] == [30, 5]

    # Empty string resets per-calendar reminder schedule to inherit global default (None)
    cleared = app.calendar_update(
        sid,
        "https://p42-caldav.icloud.com/published/2/tok",
        name="Personal iCloud",
        provider="icloud",
        reminder_minutes="",
    )
    assert cleared["ok"] is True
    assert cleared["source"]["reminder_minutes"] is None
    assert app.calendar_get_source(sid)["source"]["reminder_minutes"] is None


def test_vtimezone_honors_rrule_until_and_rdate_for_istanbul_post_2016():
    """Apple iCloud includes historical pre-2016 STANDARD (+0200, UNTIL=2013...) + permanent 2016 +0300."""
    vtz = "\r\n".join([
        "BEGIN:VTIMEZONE",
        "TZID:Europe/Istanbul",
        "BEGIN:STANDARD",
        "DTSTART:20111030T040000",
        "RRULE:FREQ=YEARLY;UNTIL=20131027T010000Z;BYMONTH=10;BYDAY=-1SU",
        "TZOFFSETFROM:+0300",
        "TZOFFSETTO:+0200",
        "END:STANDARD",
        "BEGIN:STANDARD",
        "DTSTART:20160907T000000",
        "RDATE:20160907T000000",
        "TZOFFSETFROM:+0300",
        "TZOFFSETTO:+0300",
        "END:STANDARD",
        "END:VTIMEZONE",
    ])
    ev = _vevent(
        "UID:tr-2026",
        "SUMMARY:Claude Kota Yenilenme Tarihi",
        "DTSTART;TZID=Europe/Istanbul:20261223T210000",
        "DTEND;TZID=Europe/Istanbul:20261223T220000",
    )
    evs = cal.parse_ics(_ics(vtz, ev), "icloud-1", "iCloud", "icloud", now=NOW)
    assert len(evs) == 1
    # 21:00+03:00 == 18:00Z, NOT 19:00Z!
    assert evs[0]["start_at"] == datetime(2026, 12, 23, 18, 0, tzinfo=timezone.utc).timestamp()
    assert evs[0]["end_at"] == datetime(2026, 12, 23, 19, 0, tzinfo=timezone.utc).timestamp()

