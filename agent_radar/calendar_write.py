"""Radar'a ekli takvimlere onayli yazma (simdilik iCloud, CalDAV).

Radar arayuzu bu modulu kullanmaz; ajanlar `radar_calendar.py` komutuyla cagirir.
Sifre yalnizca Windows Kimlik Bilgileri Yoneticisi'nde durur.
"""
from __future__ import annotations

import base64
import contextlib
import ctypes
import hashlib
import json
import re
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import date, datetime, timedelta, timezone
from xml.sax.saxutils import escape as xml_escape

from .collectors.calendar import (
    UNFOLD_RE,
    WINDOWS_TO_IANA,
    _event_node_to_dict,
    _parse_event_blocks,
    _split_content_line,
    normalize_url,
)
from .config import APP_DIR

STATE_PATH = APP_DIR / "calendar_write.json"
CRED_TARGET = "agent-radar/icloud"
ICLOUD_ROOT = "https://caldav.icloud.com/"
WRITABLE = ("icloud",)
DEFAULT_MINUTES = 60
TIMED_TRIGGER = "-PT1H"
ALL_DAY_TRIGGER = "-PT15H"        # onceki gun 09:00
INFO_TRIGGER = "PT0S"             # bilgi kaydi: tam saatinde
INFO_MINUTES = 15
MAX_NOTES = 2000
D, C, CS = "{DAV:}", "{urn:ietf:params:xml:ns:caldav}", "{http://calendarserver.org/ns/}"


class CalendarError(Exception):
    def __init__(self, code: str, message: str, **extra):
        super().__init__(message)
        self.code = code
        self.extra = extra


# --- Windows Kimlik Bilgileri Yoneticisi -----------------------------------

class _CREDENTIAL(ctypes.Structure):
    _fields_ = [
        ("Flags", ctypes.c_uint32), ("Type", ctypes.c_uint32),
        ("TargetName", ctypes.c_wchar_p), ("Comment", ctypes.c_wchar_p),
        ("LastWritten", ctypes.c_uint64), ("CredentialBlobSize", ctypes.c_uint32),
        ("CredentialBlob", ctypes.c_void_p), ("Persist", ctypes.c_uint32),
        ("AttributeCount", ctypes.c_uint32), ("Attributes", ctypes.c_void_p),
        ("TargetAlias", ctypes.c_wchar_p), ("UserName", ctypes.c_wchar_p),
    ]


def _advapi():
    api = ctypes.WinDLL("advapi32", use_last_error=True)
    api.CredReadW.argtypes = [ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_uint32,
                              ctypes.POINTER(ctypes.POINTER(_CREDENTIAL))]
    api.CredWriteW.argtypes = [ctypes.POINTER(_CREDENTIAL), ctypes.c_uint32]
    api.CredDeleteW.argtypes = [ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_uint32]
    api.CredFree.argtypes = [ctypes.c_void_p]
    api.CredFree.restype = None
    return api


def save_credential(user: str, password: str, target: str = CRED_TARGET):
    blob = password.encode("utf-16-le")
    buf = ctypes.create_string_buffer(blob, len(blob))
    cred = _CREDENTIAL(Type=1, TargetName=target, UserName=user, Persist=2,
                       CredentialBlobSize=len(blob),
                       CredentialBlob=ctypes.cast(buf, ctypes.c_void_p))
    if not _advapi().CredWriteW(ctypes.byref(cred), 0):
        raise CalendarError("credential_store", f"CredWrite failed: {ctypes.get_last_error()}")


def load_credential(target: str = CRED_TARGET) -> tuple[str, str] | None:
    api = _advapi()
    ptr = ctypes.POINTER(_CREDENTIAL)()
    if not api.CredReadW(target, 1, 0, ctypes.byref(ptr)):
        return None
    try:
        c = ptr.contents
        return c.UserName or "", ctypes.string_at(c.CredentialBlob, c.CredentialBlobSize).decode("utf-16-le")
    finally:
        api.CredFree(ptr)


def delete_credential(target: str = CRED_TARGET) -> bool:
    return bool(_advapi().CredDeleteW(target, 1, 0))


# --- HTTP / CalDAV ----------------------------------------------------------

class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


_opener = urllib.request.build_opener(_NoRedirect)


def http_transport(method, url, headers, body, timeout=30):
    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with _opener.open(req, timeout=timeout) as r:
            return r.status, {k.lower(): v for k, v in r.headers.items()}, r.read()
    except urllib.error.HTTPError as e:
        with e:
            return e.code, {k.lower(): v for k, v in e.headers.items()}, e.read()


def _is_icloud(url: str) -> bool:
    p = urllib.parse.urlsplit(url)
    host = (p.hostname or "").lower()
    return p.scheme == "https" and (host == "icloud.com" or host.endswith(".icloud.com"))


class ICloud:
    def __init__(self, user: str, password: str, transport=http_transport):
        token = base64.b64encode(f"{user}:{password}".encode("utf-8")).decode("ascii")
        self._auth = "Basic " + token
        self._transport = transport

    def request(self, method, url, body=None, **headers):
        head = {"Authorization": self._auth, "User-Agent": "AgentRadar/1.0"}
        head.update({k.replace("_", "-"): v for k, v in headers.items()})
        data = body.encode("utf-8") if isinstance(body, str) else body
        for _ in range(5):
            if not _is_icloud(url):   # sifre baska sunucuya gitmesin
                raise CalendarError("bad_host", "CalDAV server pointed outside icloud.com")
            try:
                status, rh, rb = self._transport(method, url, head, data)
            except OSError as e:
                raise CalendarError("network", f"iCloud unreachable: {type(e).__name__}") from e
            if status in (301, 302, 307, 308) and rh.get("location"):
                url = urllib.parse.urljoin(url, rh["location"])
                continue
            if status == 401:
                raise CalendarError("auth", "iCloud rejected the Apple ID or app-specific password")
            return status, rh, rb, url
        raise CalendarError("redirect", "Too many redirects")

    def _multistatus(self, method, url, body, depth):
        status, _, raw, final = self.request(
            method, url, body, Depth=depth, Content_Type="application/xml; charset=utf-8")
        if status != 207:
            raise CalendarError("caldav", f"{method} returned HTTP {status}")
        try:
            return ET.fromstring(raw), final
        except ET.ParseError as e:
            raise CalendarError("caldav", "Unreadable CalDAV response") from e

    def _href_prop(self, url, prop, ns):
        root, final = self._multistatus(
            "PROPFIND", url,
            f'<d:propfind xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav">'
            f"<d:prop><{prop}/></d:prop></d:propfind>", "0")
        el = root.find(f".//{ns}{prop.split(':')[1]}/{D}href")
        if el is None or not el.text:
            raise CalendarError("caldav", f"iCloud did not return {prop}")
        return urllib.parse.urljoin(final, el.text.strip())

    def calendars(self) -> list[dict]:
        principal = self._href_prop(ICLOUD_ROOT, "d:current-user-principal", D)
        home = self._href_prop(principal, "c:calendar-home-set", C)
        root, final = self._multistatus(
            "PROPFIND", home,
            '<d:propfind xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav" '
            'xmlns:cs="http://calendarserver.org/ns/"><d:prop><d:displayname/><d:resourcetype/>'
            "<c:supported-calendar-component-set/><cs:publish-url/>"
            "<d:current-user-privilege-set/></d:prop></d:propfind>", "1")
        out = []
        for resp in root.findall(f"{D}response"):
            if resp.find(f".//{D}resourcetype/{C}calendar") is None:
                continue
            comps = [c.get("name") for c in resp.iter(f"{C}comp")]
            if comps and "VEVENT" not in comps:
                continue
            privs = {p.tag for w in resp.iter(f"{D}privilege") for p in w}
            pub = resp.find(f".//{CS}publish-url/{D}href")
            out.append({
                "href": urllib.parse.urljoin(final, (resp.findtext(f"{D}href") or "").strip()),
                "name": (resp.findtext(f".//{D}displayname") or "").strip(),
                "publish_url": (pub.text or "").strip() if pub is not None else "",
                "can_write": not privs or bool(privs & {D + "all", D + "write", D + "write-content", D + "bind"}),
            })
        return out

    def day_events(self, cal_href, start: datetime, end: datetime) -> list[dict]:
        fmt = "%Y%m%dT%H%M%SZ"
        root, _ = self._multistatus(
            "REPORT", cal_href,
            '<c:calendar-query xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav"><d:prop>'
            "<d:getetag/><c:calendar-data/></d:prop><c:filter><c:comp-filter name=\"VCALENDAR\">"
            f'<c:comp-filter name="VEVENT"><c:time-range start="{start.astimezone(timezone.utc).strftime(fmt)}" '
            f'end="{end.astimezone(timezone.utc).strftime(fmt)}"/></c:comp-filter></c:comp-filter>'
            "</c:filter></c:calendar-query>", "1")
        out = []
        for el in root.iter(f"{C}calendar-data"):
            out.extend(read_events(el.text or ""))
        return out

    def get(self, href) -> tuple[str, str] | None:
        status, h, raw, _ = self.request("GET", href)
        if status in (404, 410):
            return None
        if status != 200:
            raise CalendarError("caldav", f"GET returned HTTP {status}")
        return raw.decode("utf-8", errors="replace"), h.get("etag", "")

    def put(self, href, text, **cond) -> int:
        return self.request("PUT", href, text, Content_Type="text/calendar; charset=utf-8", **cond)[0]

    def delete(self, href, etag) -> int:
        return self.request("DELETE", href, If_Match=etag)[0]


# --- ICS --------------------------------------------------------------------

VTIMEZONE_TR = ["BEGIN:VTIMEZONE", "TZID:Europe/Istanbul", "BEGIN:STANDARD",
                "DTSTART:20160907T000000", "TZOFFSETFROM:+0300", "TZOFFSETTO:+0300",
                "TZNAME:+03", "END:STANDARD", "END:VTIMEZONE"]


def _is_istanbul() -> bool:
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                            r"SYSTEM\CurrentControlSet\Control\TimeZoneInformation") as k:
            name = str(winreg.QueryValueEx(k, "TimeZoneKeyName")[0]).split("\0")[0]
        return name == "Turkey Standard Time" or WINDOWS_TO_IANA.get(name) == "Europe/Istanbul"
    except OSError:
        return False


def _esc(s: str) -> str:
    return s.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")


def _fold(line: str) -> str:
    out, cur, size = [], "", 0
    for ch in line:
        n = len(ch.encode("utf-8"))
        if size + n > 74:
            out.append(cur)
            cur, size = " ", 1
        cur += ch
        size += n
    return "\r\n".join(out + [cur])


def _join(lines) -> str:
    return "\r\n".join(_fold(x) for x in lines) + "\r\n"


def parse_start(value: str) -> tuple[datetime, bool]:
    """'2027-01-15' -> tum gun; '2027-01-15T14:00' -> yerel saat."""
    s = (value or "").strip()
    try:
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", s):
            return datetime.combine(date.fromisoformat(s), datetime.min.time()).astimezone(), True
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}", s):
            return datetime.fromisoformat(s).astimezone(), False
    except ValueError:
        pass
    raise CalendarError("bad_date", "Use YYYY-MM-DD (all day) or YYYY-MM-DDTHH:MM (local time)")


def _time_lines(start: datetime, all_day: bool, duration: timedelta, istanbul: bool) -> list[str]:
    if all_day:
        end = start.date() + timedelta(days=max(1, round(duration / timedelta(days=1))))
        return [f"DTSTART;VALUE=DATE:{start:%Y%m%d}", f"DTEND;VALUE=DATE:{end:%Y%m%d}"]
    end = start + duration
    if istanbul:
        return [f"DTSTART;TZID=Europe/Istanbul:{start:%Y%m%dT%H%M%S}",
                f"DTEND;TZID=Europe/Istanbul:{end:%Y%m%dT%H%M%S}"]
    s, e = start.astimezone(timezone.utc), end.astimezone(timezone.utc)
    return [f"DTSTART:{s:%Y%m%dT%H%M%SZ}", f"DTEND:{e:%Y%m%dT%H%M%SZ}"]


def _alarm(title: str, all_day: bool, info: bool = False) -> list[str]:
    return ["BEGIN:VALARM", "ACTION:DISPLAY", f"DESCRIPTION:{_esc(title)}",
            f"TRIGGER:{ALL_DAY_TRIGGER if all_day else INFO_TRIGGER if info else TIMED_TRIGGER}", "END:VALARM"]


def _stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def build_ics(uid, title, start, all_day, duration, location="", istanbul=None, notes="", info=False) -> str:
    istanbul = _is_istanbul() if istanbul is None else istanbul
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Agent Radar//Calendar//EN", "CALSCALE:GREGORIAN"]
    if istanbul and not all_day:
        lines += VTIMEZONE_TR
    lines += ["BEGIN:VEVENT", f"UID:{uid}", f"DTSTAMP:{_stamp()}", "SEQUENCE:0", f"SUMMARY:{_esc(title)}"]
    lines += _time_lines(start, all_day, duration, istanbul)
    if location:
        lines.append(f"LOCATION:{_esc(location)}")
    if notes:
        lines.append(f"DESCRIPTION:{_esc(notes)}")
    if all_day or info:
        lines.append("TRANSP:TRANSPARENT")
    return _join(lines + _alarm(title, all_day, info) + ["END:VEVENT", "END:VCALENDAR"])


def read_events(text: str) -> list[dict]:
    tz, nodes = _parse_event_blocks(text)
    return [e for e in (_event_node_to_dict(n, tz) for n in nodes) if e and e["status"] != "CANCELLED"]


def edit_ics(text, *, title=None, location=None, notes=None, when=None, istanbul=None) -> str:
    """Yalniz verilen alanlari degistirir; telefonda yapilan diger duzenlemeler korunur."""
    istanbul = _is_istanbul() if istanbul is None else istanbul
    lines = [x for x in UNFOLD_RE.sub("", text.replace("\r\n", "\n").replace("\r", "\n")).split("\n") if x]
    ensure_single(text)
    old = read_events(text)[0]
    keep_alarms = alarm_triggers(text) != [ALL_DAY_TRIGGER if old["all_day"] else TIMED_TRIGGER]
    has_transp = any(x.upper().startswith("TRANSP") for x in lines)
    drop, new = {"DTSTAMP", "LAST-MODIFIED", "SEQUENCE"}, [f"DTSTAMP:{_stamp()}", f"LAST-MODIFIED:{_stamp()}"]
    kind_changed = False
    if title is not None:
        drop.add("SUMMARY")
        new.append(f"SUMMARY:{_esc(title)}")
    if location is not None:
        drop.add("LOCATION")
        if location:
            new.append(f"LOCATION:{_esc(location)}")
    if notes is not None:
        drop |= {"DESCRIPTION", "X-ALT-DESC"}
        if notes:
            new.append(f"DESCRIPTION:{_esc(notes)}")
    if when is not None:
        start, all_day, duration = when
        kind_changed = all_day != old["all_day"]
        drop |= {"DTSTART", "DTEND", "DURATION"}
        if kind_changed and not all_day and any(x.upper() == "TRANSP:TRANSPARENT" for x in lines):
            drop.add("TRANSP")      # tum gun varsayilanimiz
        new += _time_lines(start, all_day, duration, istanbul)
        if kind_changed and all_day and not has_transp:
            new.append("TRANSP:TRANSPARENT")
    out, stack, seq, skip = [], [], 0, False
    for line in lines:
        up = line.upper()
        if up.startswith("BEGIN:"):
            stack.append(up[6:].strip())
            if stack[-1] == "VALARM" and kind_changed and not keep_alarms:
                skip = True
            if stack[-1] == "VEVENT" and when and not when[1] and istanbul and \
                    not any(x.upper() == "TZID:EUROPE/ISTANBUL" for x in lines):
                out += VTIMEZONE_TR
        in_event = bool(stack) and stack[-1] == "VEVENT"
        if in_event and up == "END:VEVENT":
            out += new + [f"SEQUENCE:{seq + 1}"]
            if kind_changed and not keep_alarms:
                out += _alarm(title or old["summary"], when[1])
        keep = not skip
        if in_event and not up.startswith(("BEGIN:", "END:")):
            parsed = _split_content_line(line)
            if parsed and parsed[0] == "SEQUENCE" and parsed[2].strip().isdigit():
                seq = int(parsed[2])
            if parsed and parsed[0] in drop:
                keep = False
        if keep:
            out.append(line)
        if up.startswith("END:") and stack:
            if stack.pop() == "VALARM":
                skip = False
    return _join(out)


def ensure_single(text: str):
    """Telefonda tekrar eden seriye donusen kayda dokunma."""
    _, nodes = _parse_event_blocks(text)
    if len(nodes) != 1 or any(p[0] in ("RRULE", "RDATE", "RECURRENCE-ID") for p in nodes[0]["props"]):
        raise CalendarError("recurring", "This event became recurring; change it on the phone")


def alarm_triggers(text: str) -> list[str]:
    _, nodes = _parse_event_blocks(text)
    return [val.strip().upper() for n in nodes for s in n["subs"] if s["kind"] == "VALARM"
            for name, _, val in s["props"] if name == "TRIGGER"]


def _token(*parts) -> str:
    return hashlib.sha256(json.dumps(parts, ensure_ascii=False, default=str).encode("utf-8")).hexdigest()[:16]


# --- Servis -----------------------------------------------------------------

def fold_title(s: str) -> str:
    s = unicodedata.normalize("NFKD", (s or "").replace("ı", "i").replace("İ", "i").casefold())
    return " ".join(re.sub(r"[^\w\s]", " ", "".join(c for c in s if not unicodedata.combining(c))).split())


def _when_text(start: datetime, all_day: bool) -> str:
    return start.strftime("%Y-%m-%d" if all_day else "%Y-%m-%dT%H:%M")


def _clean_notes(s: str) -> str:
    s = "\n".join(x.rstrip() for x in (s or "").replace("\r\n", "\n").replace("\r", "\n").split("\n")).strip()
    if len(s) > MAX_NOTES:
        raise CalendarError("bad_notes", f"Notes must be at most {MAX_NOTES} characters")
    return s


def _public(ev: dict, notes: bool = True) -> dict:
    out = {"title": ev["summary"], "start": _when_text(ev["start_dt"].astimezone(), ev["all_day"]),
           "all_day": ev["all_day"], "location": ev["location"]}
    if notes:
        out["notes"] = "\n".join(x.rstrip() for x in ev["description"].split("\n")).strip()
    if ev["all_day"]:
        out["days"] = max(1, round(ev["duration"] / timedelta(days=1)))
    else:
        out["minutes"] = round(ev["duration"].total_seconds() / 60)
    return out


class CalendarWriter:
    def __init__(self, cfg, state_path=STATE_PATH, client_factory=None, published_name=None):
        self.cfg = cfg
        self.path = state_path
        self._factory = client_factory or self._default_client
        self._published_name = published_name or (lambda sid: "")
        self._client = None

    @staticmethod
    def _default_client():
        cred = load_credential()
        if not cred:
            raise CalendarError("not_connected", "iCloud is not connected; run: radar_calendar.py login")
        return ICloud(*cred)

    @property
    def client(self):
        if self._client is None:
            self._client = self._factory()
        return self._client

    # durum dosyasi
    def load(self) -> dict:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            data = {}
        except (OSError, ValueError) as e:   # bozuk kaydi sessizce sifirlama
            raise CalendarError("state", f"Cannot read {self.path.name}: {e}") from e
        for k, v in (("targets", {}), ("events", {}), ("rejected", {})):
            data.setdefault(k, v)
        return data

    def save(self, data):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(self.path)

    @contextlib.contextmanager
    def lock(self, timeout=60):
        """Ayni anda iki ajan yazmasin."""
        import msvcrt
        self.path.parent.mkdir(parents=True, exist_ok=True)
        try:
            f = open(self.path.with_suffix(".lock"), "a+b")
        except OSError as e:
            raise CalendarError("no_access", "This process may not write to the Agent Radar folder; "
                                "run the command outside the sandbox with the user's approval") from e
        with f:
            end = time.time() + timeout
            while True:
                try:
                    f.seek(0)
                    msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
                    break
                except OSError:
                    if time.time() > end:
                        raise CalendarError("busy", "Another agent is writing to the calendar") from None
                    time.sleep(0.2)
            try:
                yield
            finally:
                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)

    # hedefler
    def sources(self) -> list[dict]:
        cal = self.cfg.get("calendar") or {}
        return [s for s in cal.get("sources", []) if s.get("id") and s.get("enabled", True)]

    def targets(self) -> list[dict]:
        bound = self.load()["targets"]
        return [{"source": s["id"], "name": s.get("name", ""), "provider": s.get("provider", ""),
                 "calendar": bound.get(s["id"], {}).get("name", ""), "writable": s["id"] in bound}
                for s in self.sources()]

    def bind(self, source_id="", name="") -> list[dict]:
        """Radar kaynagini iCloud'daki gercek takvimle eslestirir."""
        cals = self.client.calendars()
        found = []
        for s in self.sources():
            if s.get("provider") not in WRITABLE or (source_id and s["id"] != source_id):
                continue
            token = urllib.parse.urlsplit(normalize_url(s.get("url", ""))).path.rstrip("/")
            want = name or self._published_name(s["id"])
            hits = [] if name else [c for c in cals if token and c["publish_url"] and
                                    urllib.parse.urlsplit(normalize_url(c["publish_url"])).path.rstrip("/") == token]
            how = "publish_url"
            if not hits:
                hits, how = [c for c in cals if want and c["name"] == want and (name or not c["publish_url"])], "name"
            if len(hits) != 1:
                raise CalendarError("ambiguous_calendar", "Could not match the Radar source to one iCloud calendar",
                                    source=s["id"], calendars=[c["name"] for c in cals])
            if not hits[0]["can_write"]:
                raise CalendarError("read_only", "This iCloud calendar is read-only", calendar=hits[0]["name"])
            found.append((s["id"], {"href": hits[0]["href"], "name": hits[0]["name"], "matched_by": how}))
        if not found:
            raise CalendarError("no_source", "No enabled iCloud calendar in Agent Radar")
        with self.lock():
            data = self.load()
            data["targets"].update(found)
            self.save(data)
        return [{"source": sid, "calendar": t["name"], "matched_by": t["matched_by"]} for sid, t in found]

    def _target(self, data, source) -> tuple[str, dict]:
        active = {s["id"]: s for s in self.sources()}
        hits = [sid for sid, s in active.items()
                if source == sid or fold_title(source) == fold_title(s.get("name", ""))]
        if len(hits) != 1:
            raise CalendarError("unknown_calendar", "Pick one calendar from `targets`")
        if hits[0] not in data["targets"]:
            raise CalendarError("not_writable", "This calendar is not connected for writing yet")
        return hits[0], data["targets"][hits[0]]

    @staticmethod
    def _duration(all_day, minutes, days) -> timedelta:
        if (all_day and minutes is not None) or (not all_day and days is not None):
            raise CalendarError("bad_duration", "Use --days for all-day events and --minutes for timed events")
        n = days if all_day else minutes
        if n is not None and not 1 <= n <= (366 if all_day else 14 * 1440):
            raise CalendarError("bad_duration", "Duration is out of range")
        return timedelta(days=days or 1) if all_day else timedelta(minutes=minutes or DEFAULT_MINUTES)

    @staticmethod
    def _future(start, all_day):
        now = datetime.now().astimezone()
        if (start.date() < now.date()) if all_day else (start < now):
            raise CalendarError("past", "The start time is in the past")

    @staticmethod
    def _title(title):
        t = " ".join((title or "").split())
        if not t or len(t) > 140:
            raise CalendarError("bad_title", "Title must be 1-140 characters")
        return t

    @staticmethod
    def _reject_key(title, start) -> str:
        return f"{fold_title(title)}|{start:%Y-%m-%d}"

    def _verify(self, href, want: dict, uid: str):
        got = self.client.get(href)
        events = read_events(got[0]) if got else []
        if len(events) != 1 or events[0]["uid"] != uid or _public(events[0]) != want:
            raise CalendarError("verify", "Written, but reading it back did not match; check the calendar",
                                expected=want, found=_public(events[0]) if events else None)

    def add(self, source, title, start, minutes=None, days=None, location="", notes="", info=False, origin="",
            confirm="", allow_same_title=False) -> dict:
        title, location = self._title(title), " ".join((location or "").split())
        notes = _clean_notes(notes)
        begin, all_day = parse_start(start)
        self._future(begin, all_day)
        duration = self._duration(all_day, INFO_MINUTES if info and minutes is None and not all_day else minutes, days)
        want = _public({"summary": title, "start_dt": begin, "all_day": all_day,
                        "location": location, "description": notes, "duration": duration})
        brief = {k: v for k, v in want.items() if k != "notes"}
        check = _token("add", want, info)
        confirm_uid = confirm.partition(".")[0]
        with self.lock():
            data = self.load()
            sid, target = self._target(data, source)
            seed = f"{sid}|{fold_title(title)}|{want['start']}"
            mine = {"agent-radar-" + hashlib.sha256(f"{seed}|{n}".encode("utf-8")).hexdigest()[:32]: n
                    for n in range(50)}
            done = data["events"].get(confirm_uid) if confirm_uid in mine and confirm == f"{confirm_uid}.{check}" else None
            if done and done["status"] == "active":    # yanit kaybolduysa ikinci kayit acma
                return {"status": "added", "id": confirm_uid, "calendar": target["name"], "event": want, "repeated": True}
            day = begin.replace(hour=0, minute=0)
            same_day = [_public(e, notes=False) for e in self.client.day_events(target["href"], day, day + timedelta(days=1))]
            same = [e for e in same_day if fold_title(e["title"]) == fold_title(title)]
            known = [data["events"][u] for u in mine if u in data["events"]]
            if not same:      # sunucu listesi eksik donse de kendi kaydimizi bil
                same = [{k: r[k] for k in brief if k in r} for r in known if r["status"] == "active"]
            uid = next((u for u in mine if data["events"].get(u, {}).get("status", "pending") == "pending"), None)
            if uid is None:
                raise CalendarError("too_many", "Too many copies of this event")
            rec = data["events"].get(uid)
            resume = bool(rec)
            if same and not allow_same_title and not (resume and brief in same):
                return {"status": "duplicate", "calendar": target["name"], "existing": same}
            preview = {"calendar": target["name"], "event": want, "alert":
                       "previous day 09:00" if all_day else "at start" if info else "1 hour before"}
            if not confirm:
                return {"status": "preview", **preview, "same_day": same_day, "confirm": f"{uid}.{check}",
                        "rejected_before": self._reject_key(title, begin) in data["rejected"]}
            if confirm != f"{uid}.{check}":
                raise CalendarError("preview_first", "Preview again and confirm with the code it returns")
            href = target["href"].rstrip("/") + f"/{uid}.ics"
            if rec and rec["href"] != href and self.client.get(rec["href"]):
                href = rec["href"]     # yarim kalan kayit eski takvime yazilmis
            data["events"][uid] = {"source": sid, "href": href, **want, "origin": origin[:200], "info": bool(info),
                                   "status": "pending", "at": int(time.time())}
            self.save(data)    # baglanti koparsa ayni UID ile devam edilir
            code = self.client.put(href, build_ics(uid, title, begin, all_day, duration, location,
                                                   notes=notes, info=info), If_None_Match="*")
            if code not in (200, 201, 204, 412):
                del data["events"][uid]
                self.save(data)
                raise CalendarError("caldav", f"iCloud refused the event (HTTP {code})")
            self._verify(href, want, uid)
            data["events"][uid]["status"] = "active"
            data["rejected"].pop(self._reject_key(title, begin), None)
            self.save(data)
            return {"status": "added", "id": uid, **preview}

    def _own(self, data, uid) -> tuple[dict, str, str]:
        rec = data["events"].get(uid)
        if not rec or rec["status"] == "cancelled":
            raise CalendarError("not_ours", "Only events added by an agent can be changed; see `list`")
        got = self.client.get(rec["href"])
        if not got:
            rec["status"] = "cancelled"
            self.save(data)
            raise CalendarError("gone", "The event was already deleted from the calendar")
        ensure_single(got[0])
        events = read_events(got[0])
        if len(events) != 1 or events[0]["uid"] != uid:
            raise CalendarError("not_ours", "The calendar entry is no longer the one the agent added")
        if not got[1]:
            raise CalendarError("no_etag", "iCloud sent no version tag; not changing the event")
        return rec, got[0], got[1]

    def update(self, uid, title=None, start=None, minutes=None, days=None, location=None, notes=None, confirm="") -> dict:
        if all(v is None for v in (title, start, minutes, days, location, notes)):
            raise CalendarError("nothing", "Nothing to change")
        with self.lock():
            data = self.load()
            rec, text, etag = self._own(data, uid)
            cur = read_events(text)[0]
            before, when = _public(cur), None
            new = dict(cur)
            if title is not None:
                new["summary"] = title = self._title(title)
            if location is not None:
                new["location"] = location = " ".join(location.split())
            if notes is not None:
                new["description"] = notes = _clean_notes(notes)
            if start is not None or minutes is not None or days is not None:
                begin, all_day = parse_start(start) if start else (cur["start_dt"].astimezone(), cur["all_day"])
                self._future(begin, all_day)
                dur = self._duration(all_day, minutes, days)
                if minutes is None and days is None and all_day == cur["all_day"]:
                    dur = cur["duration"]
                when = (begin, all_day, dur)
                new.update(start_dt=begin, all_day=all_day, duration=dur)
            want = _public(new)
            fresh = edit_ics(text, title=title, location=location, notes=notes, when=when)
            token = _token("update", uid, etag, want)
            if not confirm:
                return {"status": "preview", "id": uid, "before": before, "after": want,
                        "alerts": alarm_triggers(fresh), "confirm": token}
            if confirm != token:
                raise CalendarError("changed", "The event or the request changed; preview again")
            code = self.client.put(rec["href"], fresh, If_Match=etag)
            if code == 412:
                raise CalendarError("changed", "The event changed meanwhile; preview again")
            if code not in (200, 201, 204):
                raise CalendarError("caldav", f"iCloud refused the change (HTTP {code})")
            self._verify(rec["href"], want, uid)
            for k in ("minutes", "days"):
                rec.pop(k, None)
            rec.update(want, status="active", at=int(time.time()))
            self.save(data)
            return {"status": "updated", "id": uid, "before": before, "after": want}

    def cancel(self, uid, confirm="") -> dict:
        with self.lock():
            data = self.load()
            rec, text, etag = self._own(data, uid)
            shown = _public(read_events(text)[0])
            token = _token("cancel", uid, etag)
            if not confirm:
                return {"status": "preview", "id": uid, "delete": shown, "confirm": token}
            if confirm != token:
                raise CalendarError("changed", "The event changed; preview again")
            code = self.client.delete(rec["href"], etag)
            if code == 412:
                raise CalendarError("changed", "The event changed meanwhile; preview again")
            if code not in (200, 202, 204, 404, 410):
                raise CalendarError("caldav", f"iCloud refused the deletion (HTTP {code})")
            if self.client.get(rec["href"]):
                raise CalendarError("verify", "Deletion was accepted but the event is still there")
            rec.update(status="cancelled", at=int(time.time()))
            self.save(data)
            return {"status": "cancelled", "id": uid, "deleted": shown}

    def reject(self, title, start) -> dict:
        title = self._title(title)
        begin, _ = parse_start(start)
        with self.lock():
            data = self.load()
            data["rejected"][self._reject_key(title, begin)] = {"title": title, "at": int(time.time())}
            self.save(data)
        return {"status": "rejected", "title": title, "date": f"{begin:%Y-%m-%d}"}

    def list(self) -> dict:
        data = self.load()
        today = datetime.now().strftime("%Y-%m-%d")
        rows = [{"id": uid, **{k: v for k, v in r.items() if k not in ("href", "at")}}
                for uid, r in data["events"].items() if r["status"] != "cancelled" and r["start"] >= today]
        return {"events": sorted(rows, key=lambda r: r["start"]), "rejected": sorted(data["rejected"])}
