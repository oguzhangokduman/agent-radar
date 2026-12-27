from datetime import datetime, timedelta

import pytest

from agent_radar import calendar_write as cw

HOME = "https://p01-caldav.icloud.com:443/1/calendars/"
PUB = "https://p01-caldav.icloud.com/published/2/TOKEN"


class Server:
    """Bellekte kucuk bir iCloud CalDAV taklidi."""

    def __init__(self):
        self.files, self.n, self.calls, self.fail = {}, 0, [], None

    def __call__(self, method, url, headers, body):
        self.calls.append((method, url))
        assert headers["Authorization"].startswith("Basic ")
        body = (body or b"").decode("utf-8")
        if self.fail and self.fail[0] == method:
            kind, self.fail = self.fail[1], None
            if kind == "after":
                self._store(url, body)
            if isinstance(kind, int):
                return kind, {}, b""
            raise TimeoutError()
        if method == "PROPFIND":
            if "current-user-principal" in body:
                return self._ms("<d:response><d:propstat><d:prop><d:current-user-principal><d:href>/1/principal/"
                                "</d:href></d:current-user-principal></d:prop></d:propstat></d:response>")
            if "calendar-home-set" in body:
                return self._ms("<d:response><d:propstat><d:prop><c:calendar-home-set><d:href>" + HOME +
                                "</d:href></c:calendar-home-set></d:prop></d:propstat></d:response>")
            return self._ms(self._cal("ev", "Ev", PUB) + self._cal("is", "İş", "") + self._cal("ev2", "Ev", ""))
        if method == "REPORT":
            return self._ms("".join(
                f"<d:response><d:propstat><d:prop><c:calendar-data>{cw.xml_escape(t)}</c:calendar-data>"
                "</d:prop></d:propstat></d:response>" for t, _ in self.files.values()))
        cur = self.files.get(url)
        if method == "GET":
            return (200, {"etag": cur[1]}, cur[0].encode("utf-8")) if cur else (404, {}, b"")
        if headers.get("If-None-Match") == "*" and cur:
            return 412, {}, b""
        if "If-Match" in headers and (not cur or cur[1] != headers["If-Match"]):
            return 412, {}, b""
        if method == "DELETE":
            del self.files[url]
            return 204, {}, b""
        self._store(url, body)
        return 201, {}, b""

    def _store(self, url, body):
        self.n += 1
        self.files[url] = (body, f'"{self.n}"')

    @staticmethod
    def _cal(slug, name, pub):
        p = f"<cs:publish-url><d:href>{pub}</d:href></cs:publish-url>" if pub else ""
        return (f"<d:response><d:href>/1/calendars/{slug}/</d:href><d:propstat><d:prop><d:displayname>{name}"
                f"</d:displayname><d:resourcetype><d:collection/><c:calendar/></d:resourcetype>{p}"
                "</d:prop></d:propstat></d:response>")

    @staticmethod
    def _ms(inner):
        return 207, {}, ('<d:multistatus xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav" '
                         f'xmlns:cs="http://calendarserver.org/ns/">{inner}</d:multistatus>').encode("utf-8")


CFG = {"calendar": {"sources": [
    {"id": "icloud-1", "name": "iCloud", "provider": "icloud", "url": PUB},
    {"id": "google-1", "name": "Google", "provider": "google", "url": "https://calendar.google.com/x"}]}}


@pytest.fixture
def env(tmp_path):
    srv = Server()
    w = cw.CalendarWriter(CFG, tmp_path / "s.json", lambda: cw.ICloud("a@b.c", "pw", srv))
    w.bind()
    return w, srv


def ok(fn, *a, **k):
    """Onizle, sonra donen kodla onayla."""
    out = fn(*a, **k)
    return fn(*a, **k, confirm=out["confirm"]) if out["status"] == "preview" else out


def day(n=10):
    return (datetime.now() + timedelta(days=n)).strftime("%Y-%m-%d")


def test_bind_uses_publish_url_and_only_icloud_is_writable(env):
    w, _ = env
    t = {x["source"]: x for x in w.targets()}
    assert t["icloud-1"]["writable"] and t["icloud-1"]["calendar"] == "Ev"
    assert not t["google-1"]["writable"]
    assert w.load()["targets"]["icloud-1"]["href"].endswith("/calendars/ev/")
    with pytest.raises(cw.CalendarError) as e:
        w.bind(name="Ev")
    assert e.value.code == "ambiguous_calendar"
    with pytest.raises(cw.CalendarError) as e:
        w.add("Google", "x", day())
    assert e.value.code == "not_writable"


def test_preview_never_writes_then_confirm_adds_once(env):
    w, srv = env
    args = dict(source="iCloud", title="Diş; randevu, İstanbul", start=day() + "T14:00", location="Fatih")
    assert w.add(**args)["status"] == "preview" and not srv.files
    out = ok(w.add, **args, origin="hermes")
    assert out["status"] == "added" and out["event"]["minutes"] == 60
    text = next(iter(srv.files.values()))[0]
    assert "TRIGGER:-PT1H" in text and "hermes" not in text
    assert all(len(x.encode()) <= 75 for x in text.split("\r\n"))
    assert ok(w.add, **args)["status"] == "duplicate" and len(srv.files) == 1
    assert w.list()["events"][0]["origin"] == "hermes"


@pytest.mark.parametrize("istanbul", [True, False])
def test_ics_round_trip(istanbul):
    begin, _ = cw.parse_start(day() + "T09:30")
    ev = cw.read_events(cw.build_ics("u", "ğ" * 90, begin, False, timedelta(minutes=45), "", istanbul))[0]
    assert ev["start_dt"].timestamp() == begin.timestamp() and ev["summary"] == "ğ" * 90
    assert ev["duration"] == timedelta(minutes=45)


def test_all_day_alarm_is_previous_day_nine(env):
    w, srv = env
    out = ok(w.add, "icloud-1", "Son tarih", day(), days=2)
    text = next(iter(srv.files.values()))[0]
    assert out["event"]["days"] == 2 and "TRIGGER:-PT15H" in text and "DTSTART;VALUE=DATE:" in text


def test_timeout_resumes_without_duplicate(env):
    w, srv = env
    srv.fail = ("PUT", "after")
    with pytest.raises(cw.CalendarError) as e:
        ok(w.add, "iCloud", "Toplantı", day() + "T10:00")
    assert e.value.code == "network"
    assert ok(w.add, "iCloud", "Toplantı", day() + "T10:00")["status"] == "added"
    assert len(srv.files) == 1


def test_refused_put_leaves_no_record(env):
    w, srv = env
    srv.fail = ("PUT", 403)
    with pytest.raises(cw.CalendarError):
        ok(w.add, "iCloud", "Toplantı", day())
    assert not w.load()["events"]


def test_update_keeps_phone_edits_and_converts_kind(env):
    w, srv = env
    uid = ok(w.add, "iCloud", "Görüşme", day() + "T10:00", minutes=30)["id"]
    url = next(iter(srv.files))
    srv._store(url, srv.files[url][0].replace("END:VEVENT", "DESCRIPTION:telefon notu\r\nEND:VEVENT"))
    out = w.update(uid, start=day(12) + "T16:00")
    assert out["status"] == "preview" and out["after"]["minutes"] == 30
    assert ok(w.update, uid, start=day(12) + "T16:00")["status"] == "updated"
    text = srv.files[url][0]
    assert "telefon notu" in text and "SEQUENCE:1" in text and text.count("BEGIN:VALARM") == 1
    out = ok(w.update, uid, start=day(13), title="Görüşme 2")
    text = srv.files[url][0]
    assert out["after"] == {"title": "Görüşme 2", "start": day(13), "all_day": True, "location": "", "notes": "telefon notu", "days": 1}
    assert "TRIGGER:-PT15H" in text and "-PT1H" not in text and text.count("DTSTART;") == 1
    ok(w.update, uid, start=day(14) + "T08:00")
    text = srv.files[url][0]
    assert "TRIGGER:-PT1H" in text and "TRANSP" not in text
    assert ("BEGIN:VTIMEZONE" in text) == ("TZID=" in text)
    row = w.list()["events"][0]
    assert row["minutes"] == 60 and "days" not in row


def test_concurrent_phone_edit_is_not_overwritten(env):
    w, srv = env
    uid = ok(w.add, "iCloud", "Görüşme", day())["id"]
    srv.fail = ("PUT", 412)
    with pytest.raises(cw.CalendarError) as e:
        ok(w.update, uid, title="Yeni")
    assert e.value.code == "changed"


def test_recurring_edit_is_refused(env):
    w, srv = env
    uid = ok(w.add, "iCloud", "Görüşme", day())["id"]
    url = next(iter(srv.files))
    srv._store(url, srv.files[url][0].replace("END:VEVENT", "RRULE:FREQ=WEEKLY\r\nEND:VEVENT"))
    with pytest.raises(cw.CalendarError) as e:
        ok(w.update, uid, title="Yeni")
    assert e.value.code == "recurring"


def test_cancel_only_own_and_readd(env):
    w, srv = env
    with pytest.raises(cw.CalendarError) as e:
        w.cancel("baskasi", confirm="x")
    assert e.value.code == "not_ours"
    uid = ok(w.add, "iCloud", "Görüşme", day())["id"]
    assert w.cancel(uid)["status"] == "preview" and srv.files
    assert ok(w.cancel, uid)["status"] == "cancelled" and not srv.files
    assert ok(w.add, "iCloud", "Görüşme", day())["id"] != uid


def test_deleted_on_phone_is_reported(env):
    w, srv = env
    uid = ok(w.add, "iCloud", "Görüşme", day())["id"]
    srv.files.clear()
    with pytest.raises(cw.CalendarError) as e:
        ok(w.update, uid, title="Yeni")
    assert e.value.code == "gone" and not w.list()["events"]


def test_rejected_is_remembered(env):
    w, _ = env
    w.reject("Diş Randevusu", day())
    assert w.add("iCloud", "diş randevusu!", day() + "T10:00")["rejected_before"]


@pytest.mark.parametrize("kw,code", [
    (dict(start="2020-01-01"), "past"), (dict(start="yarın"), "bad_date"), (dict(start="2027-02-30"), "bad_date"),
    (dict(start=day(), minutes=5), "bad_duration"), (dict(start=day(), title=" "), "bad_title")])
def test_bad_input(env, kw, code):
    w, srv = env
    with pytest.raises(cw.CalendarError) as e:
        w.add(**{"source": "iCloud", "title": "x", "confirm": "x", **kw})
    assert e.value.code == code and not srv.files


def test_password_is_not_sent_off_icloud():
    sent = []

    def redirect(method, url, headers, body):
        sent.append(url)
        return 302, {"location": "https://icloud.com.evil.example/"}, b""
    with pytest.raises(cw.CalendarError) as e:
        cw.ICloud("a", "b", redirect).calendars()
    assert e.value.code == "bad_host" and sent == [cw.ICLOUD_ROOT]


def test_corrupt_state_is_not_reset(env):
    w, _ = env
    w.path.write_text("{", encoding="utf-8")
    with pytest.raises(cw.CalendarError) as e:
        w.reject("x", day())
    assert e.value.code == "state" and w.path.read_text(encoding="utf-8") == "{"


def test_credential_round_trip():
    t = "agent-radar/pytest"
    cw.save_credential("a@b.c", "gizli-ş", t)
    try:
        assert cw.load_credential(t) == ("a@b.c", "gizli-ş")
    finally:
        assert cw.delete_credential(t)
    assert cw.load_credential(t) is None


def test_confirm_needs_matching_preview(env):
    w, srv = env
    with pytest.raises(cw.CalendarError) as e:
        w.add("iCloud", "Görüşme", day(), confirm="uydurma")
    assert e.value.code == "preview_first" and not srv.files
    uid = ok(w.add, "iCloud", "Görüşme", day())["id"]
    code = w.cancel(uid)["confirm"]
    url = next(iter(srv.files))
    srv._store(url, srv.files[url][0].replace("Görüşme", "Telefonda değişti"))
    with pytest.raises(cw.CalendarError) as e:
        w.cancel(uid, confirm=code)
    assert e.value.code == "changed" and srv.files


def test_lost_reply_replay_does_not_duplicate(env):
    w, srv = env
    a = dict(source="iCloud", title="Görüşme", start=day(), allow_same_title=True)
    code = w.add(**a)["confirm"]
    w.add(**a, confirm=code)
    assert w.add(**a, confirm=code)["repeated"] and len(srv.files) == 1
    assert ok(w.add, **a)["id"] != code.split(".")[0] and len(srv.files) == 2


def test_foreign_event_at_our_address_is_untouched(env):
    w, srv = env
    uid = ok(w.add, "iCloud", "Görüşme", day())["id"]
    url = next(iter(srv.files))
    srv._store(url, srv.files[url][0].replace(uid, "baskasi"))
    with pytest.raises(cw.CalendarError) as e:
        w.cancel(uid)
    assert e.value.code == "not_ours" and srv.files


def test_pending_resumes_in_original_calendar(env):
    w, srv = env
    srv.fail = ("PUT", "after")
    with pytest.raises(cw.CalendarError):
        ok(w.add, "iCloud", "Görüşme", day())
    w.bind(name="İş")
    ok(w.add, "iCloud", "Görüşme", day())
    assert len(srv.files) == 1


@pytest.mark.parametrize("prop", ["RRULE:FREQ=WEEKLY", "RDATE;VALUE=DATE:20300101"])
def test_series_cannot_be_cancelled(env, prop):
    w, srv = env
    uid = ok(w.add, "iCloud", "Görüşme", day())["id"]
    url = next(iter(srv.files))
    srv._store(url, srv.files[url][0].replace("END:VEVENT", prop + "\r\nEND:VEVENT"))
    with pytest.raises(cw.CalendarError) as e:
        w.cancel(uid)
    assert e.value.code == "recurring"


def test_missing_etag_blocks_changes(env):
    w, srv = env
    uid = ok(w.add, "iCloud", "Görüşme", day())["id"]
    url = next(iter(srv.files))
    srv.files[url] = (srv.files[url][0], "")
    with pytest.raises(cw.CalendarError) as e:
        w.cancel(uid)
    assert e.value.code == "no_etag"


def test_custom_phone_alarm_and_busy_survive_kind_change(env):
    w, srv = env
    uid = ok(w.add, "iCloud", "Görüşme", day() + "T10:00")["id"]
    url = next(iter(srv.files))
    srv._store(url, srv.files[url][0].replace("-PT1H", "-PT5M").replace("BEGIN:VALARM", "TRANSP:OPAQUE\r\nBEGIN:VALARM"))
    assert w.update(uid, start=day())["alerts"] == ["-PT5M"]
    ok(w.update, uid, start=day())
    text = srv.files[url][0]
    assert "-PT5M" in text and "-PT15H" not in text and "TRANSP:OPAQUE" in text and "TRANSPARENT" not in text


def test_known_other_publish_url_is_not_matched_by_name(tmp_path):
    cfg = {"calendar": {"sources": [{**CFG["calendar"]["sources"][0], "url": PUB + "X"}]}}
    srv = Server()
    srv._cal = lambda slug, name, pub: Server._cal(slug, name, pub) if slug == "ev" else ""
    w = cw.CalendarWriter(cfg, tmp_path / "s.json", lambda: cw.ICloud("a", "b", srv), lambda sid: "Ev")
    with pytest.raises(cw.CalendarError) as e:
        w.bind()
    assert e.value.code == "ambiguous_calendar"


def test_notes_are_written_bound_to_preview_and_editable(env):
    w, srv = env
    a = dict(source="iCloud", title="Görüşme", start=day() + "T10:00")
    code = w.add(**a, notes="İlk satır; a, b  \r\nikinci")["confirm"]
    with pytest.raises(cw.CalendarError) as e:
        w.add(**a, notes="başka", confirm=code)
    assert e.value.code == "preview_first" and not srv.files
    out = ok(w.add, **a, notes="İlk satır; a, b  \r\nikinci")
    assert out["event"]["notes"] == "İlk satır; a, b\nikinci"
    dup = w.add(**a)
    assert dup["status"] == "duplicate" and "notes" not in dup["existing"][0]
    assert ok(w.update, out["id"], notes="yeni")["after"]["notes"] == "yeni"
    assert ok(w.update, out["id"], title="Görüşme 2")["after"]["notes"] == "yeni"
    with pytest.raises(cw.CalendarError):
        w.add(**a, notes="x" * 2001)


def test_info_event_is_free_short_and_alerts_at_start(env):
    w, srv = env
    uid = ok(w.add, "iCloud", "Gönderi paylaşılacak", day() + "T10:00", info=True)["id"]
    text = next(iter(srv.files.values()))[0]
    assert "TRIGGER:PT0S" in text and "TRANSP:TRANSPARENT" in text
    assert ok(w.update, uid, start=day() + "T12:00")["after"]["minutes"] == 15
    assert "TRIGGER:PT0S" in next(iter(srv.files.values()))[0]
