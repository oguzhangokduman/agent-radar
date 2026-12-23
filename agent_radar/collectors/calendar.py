"""Takvim toplayicisi: Google Calendar, Outlook, iCloud ve genel ICS/WebCal (yalnizca stdlib)."""
from __future__ import annotations

import calendar as pycal
import hashlib
import json
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import date, datetime, timedelta, timezone, tzinfo
from pathlib import Path

from ..common import clean_title
from ..config import CALENDAR_CACHE

try:
    from zoneinfo import ZoneInfo
except Exception:  # pragma: no cover
    ZoneInfo = None

MAX_RRULE_ITERS = 5000
MAX_RAW_CACHE_BYTES = 2_000_000
WINDOW_PAST_SECONDS = 6 * 3600
ONGOING_GRACE_SECONDS = 300

PROVIDER_LABELS = {
    "google": "Google Calendar",
    "outlook": "Outlook",
    "icloud": "iCloud",
    "ics": "ICS",
}

WEEKDAY_MAP = {"MO": 0, "TU": 1, "WE": 2, "TH": 3, "FR": 4, "SA": 5, "SU": 6}
BYDAY_RE = re.compile(r"^([+-]?\d+)?(MO|TU|WE|TH|FR|SA|SU)$", re.I)
DURATION_RE = re.compile(
    r"^([+-])?P(?:(\d+)W)?(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?)?$", re.I
)
OFFSET_RE = re.compile(r"^([+-])(\d{2}):?(\d{2})(?::?(\d{2}))?$")
TZ_OFFSET_NAME_RE = re.compile(r"^(?:UTC|GMT)?([+-])(\d{1,2})(?::?(\d{2}))?$", re.I)
ICS_DT_RE = re.compile(r"^(\d{4})(\d{2})(\d{2})(?:T(\d{2})(\d{2})(\d{2})?(Z)?)?$")
UNESCAPE_RE = re.compile(r"\\([nN,;\\])")
AI_RESET_RE = re.compile(
    r"\b(?:ai|claude|codex|gemini|chatgpt|openai|anthropic|cursor|antigravity|hermes|"
    r"hak(?:ki|lari?)?)\b"
    r"|\b(?:quota|kota|limit|reset|sifirla|yenile|kredi|credit|token)\w*"
)
UNFOLD_RE = re.compile(r"\n[ \t]")

# Windows -> IANA eslestirmesi (ZoneInfo varsa ve tzdata yukluyse kullanilir)
WINDOWS_TO_IANA = {
    "UTC": "UTC",
    "Turkey Standard Time": "Europe/Istanbul",
    "Eastern Standard Time": "America/New_York",
    "Central Standard Time": "America/Chicago",
    "Mountain Standard Time": "America/Denver",
    "Pacific Standard Time": "America/Los_Angeles",
    "GMT Standard Time": "Europe/London",
    "W. Europe Standard Time": "Europe/Berlin",
    "Central European Standard Time": "Europe/Berlin",
    "Central Europe Standard Time": "Europe/Budapest",
    "Romance Standard Time": "Europe/Paris",
    "Tokyo Standard Time": "Asia/Tokyo",
    "China Standard Time": "Asia/Shanghai",
    "India Standard Time": "Asia/Kolkata",
    "AUS Eastern Standard Time": "Australia/Sydney",
    "Russian Standard Time": "Europe/Moscow",
    "Arabian Standard Time": "Asia/Dubai",
    "E. South America Standard Time": "America/Sao_Paulo",
    "Singapore Standard Time": "Asia/Singapore",
    "Korea Standard Time": "Asia/Seoul",
}

# Sabit saat dilimi ofsetleri (dakika) - tzdata olmadiginda yedek
FIXED_TZ_MINUTES = {
    "UTC": 0,
    "Etc/UTC": 0,
    "GMT": 0,
    "Etc/GMT": 0,
    "Europe/Istanbul": 180,
    "Turkey Standard Time": 180,
    "Europe/Moscow": 180,
    "Russian Standard Time": 180,
    "Asia/Tokyo": 540,
    "Tokyo Standard Time": 540,
    "Asia/Shanghai": 480,
    "China Standard Time": 480,
    "Asia/Singapore": 480,
    "Singapore Standard Time": 480,
    "Asia/Seoul": 540,
    "Korea Standard Time": 540,
    "Asia/Kolkata": 330,
    "India Standard Time": 330,
    "Asia/Dubai": 240,
    "Arabian Standard Time": 240,
    "America/Sao_Paulo": -180,
    "E. South America Standard Time": -180,
}

# (standart_dakika, dst_dakika, kural_tipi) - tzdata olmadiginda ABD/AB DST destegi
DST_TZ_RULES = {
    "America/New_York": (-300, -240, "us"),
    "Eastern Standard Time": (-300, -240, "us"),
    "America/Toronto": (-300, -240, "us"),
    "America/Chicago": (-360, -300, "us"),
    "Central Standard Time": (-360, -300, "us"),
    "America/Denver": (-420, -360, "us"),
    "Mountain Standard Time": (-420, -360, "us"),
    "America/Los_Angeles": (-480, -420, "us"),
    "Pacific Standard Time": (-480, -420, "us"),
    "Europe/London": (0, 60, "eu"),
    "GMT Standard Time": (0, 60, "eu"),
    "Europe/Berlin": (60, 120, "eu"),
    "W. Europe Standard Time": (60, 120, "eu"),
    "Central European Standard Time": (60, 120, "eu"),
    "Central Europe Standard Time": (60, 120, "eu"),
    "Europe/Paris": (60, 120, "eu"),
    "Romance Standard Time": (60, 120, "eu"),
    "Europe/Amsterdam": (60, 120, "eu"),
    "Europe/Madrid": (60, 120, "eu"),
    "Europe/Rome": (60, 120, "eu"),
    "Europe/Zurich": (60, 120, "eu"),
    "Australia/Sydney": (600, 660, "au"),
    "AUS Eastern Standard Time": (600, 660, "au"),
}


def _nth_weekday_of_month(year: int, month: int, weekday: int, nth: int) -> int | None:
    """Ayin n'inci (veya negatifse sondan n'inci) haftanin gununu dondurur."""
    days_in_month = pycal.monthrange(year, month)[1]
    matches = [d for d in range(1, days_in_month + 1) if date(year, month, d).weekday() == weekday]
    if not matches:
        return None
    if nth > 0:
        return matches[nth - 1] if nth <= len(matches) else None
    idx = len(matches) + nth
    return matches[idx] if 0 <= idx < len(matches) else None


def _is_dst_active(dt: datetime, rule: str) -> bool:
    y = dt.year
    key = (dt.month, dt.day, dt.hour, dt.minute)
    if rule == "us":
        start = (3, _nth_weekday_of_month(y, 3, 6, 2) or 8, 2, 0)
        end = (11, _nth_weekday_of_month(y, 11, 6, 1) or 1, 2, 0)
        return start <= key < end
    if rule == "eu":
        start = (3, _nth_weekday_of_month(y, 3, 6, -1) or 25, 2, 0)
        end = (10, _nth_weekday_of_month(y, 10, 6, -1) or 25, 3, 0)
        return start <= key < end
    if rule == "au":
        # Guney yarikure: Ekim ilk Pazar 02:00 - Nisan ilk Pazar 03:00
        start = (10, _nth_weekday_of_month(y, 10, 6, 1) or 1, 2, 0)
        end = (4, _nth_weekday_of_month(y, 4, 6, 1) or 1, 3, 0)
        return key >= start or key < end
    return False


class _FallbackRuleTZ(tzinfo):
    def __init__(self, name: str, std_min: int, dst_min: int, rule: str):
        self.name = name
        self._std = timedelta(minutes=std_min)
        self._dst = timedelta(minutes=dst_min)
        self._rule = rule

    def utcoffset(self, dt):
        if dt is None:
            return self._std
        return self._dst if _is_dst_active(dt, self._rule) else self._std

    def dst(self, dt):
        if dt is None:
            return timedelta(0)
        return (self._dst - self._std) if _is_dst_active(dt, self._rule) else timedelta(0)

    def tzname(self, dt):
        return self.name


class _VTimezone(tzinfo):
    """RFC 5545 VTIMEZONE bloklarindan uretilen hafif tzinfo."""

    def __init__(self, tzid: str, rules: list[dict]):
        self.tzid = tzid
        self.rules = rules  # {"kind", "dtstart", "offset_to", "offset_from", "rrule"}

    def _offset_for(self, dt: datetime | None) -> timedelta:
        if not self.rules:
            return timedelta(0)
        if len(self.rules) == 1 or dt is None:
            return self.rules[0]["offset_to"]
        naive = dt.replace(tzinfo=None)
        best_trans: datetime | None = None
        best_offset: timedelta | None = None
        for r in self.rules:
            base: datetime = r["dtstart"]
            rrule = r.get("rrule")
            if not rrule:
                for trans in (base, *(r.get("rdates") or ())):
                    if trans <= naive and (best_trans is None or trans > best_trans):
                        best_trans = trans
                        best_offset = r["offset_to"]
                continue
            freq = rrule.get("FREQ", "")
            if freq != "YEARLY":
                continue
            until_local: datetime | None = None
            until_raw = rrule.get("UNTIL")
            if until_raw:
                u_naive = _parse_naive_dt(until_raw)
                if u_naive is not None:
                    until_local = (
                        u_naive + r.get("offset_from", timedelta(0))
                        if until_raw.upper().endswith("Z")
                        else u_naive
                    )
            months = _parse_int_list(rrule.get("BYMONTH")) or [base.month]
            byday_raw = rrule.get("BYDAY", "")
            bymonthday = _parse_int_list(rrule.get("BYMONTHDAY"))
            end_year = min(naive.year, until_local.year) if until_local is not None else naive.year
            cand_years = {end_year - 1, end_year}
            if until_local is None:
                cand_years.update((naive.year - 1, naive.year))
            for year in sorted(cand_years):
                if year < base.year:
                    continue
                for m in months:
                    days = _resolve_month_days(year, m, byday_raw, bymonthday, base.day)
                    for d in days:
                        cand = datetime(year, m, d, base.hour, base.minute, base.second)
                        if cand < base or cand > naive:
                            continue
                        if until_local is not None and cand > until_local:
                            continue
                        if best_trans is None or cand > best_trans:
                            best_trans = cand
                            best_offset = r["offset_to"]
        if best_offset is not None:
            return best_offset
        # Tum gecislerden onceyse ilk kuralin offset_from degerini kullan
        return self.rules[0].get("offset_from", self.rules[0]["offset_to"])

    def utcoffset(self, dt):
        return self._offset_for(dt)

    def dst(self, dt):
        return timedelta(0)

    def tzname(self, dt):
        return self.tzid


def _local_tz() -> tzinfo:
    return datetime.now().astimezone().tzinfo or timezone.utc


def _parse_offset(val: str) -> timedelta | None:
    m = OFFSET_RE.match((val or "").strip())
    if not m:
        return None
    sign = 1 if m.group(1) == "+" else -1
    hours = int(m.group(2))
    mins = int(m.group(3))
    secs = int(m.group(4) or 0)
    return sign * timedelta(hours=hours, minutes=mins, seconds=secs)


def _resolve_tz(tzid: str | None, vtz_map: dict[str, tzinfo]) -> tzinfo:
    if not tzid:
        return _local_tz()
    key = tzid.strip().strip('"')
    if not key:
        return _local_tz()
    if key in vtz_map:
        return vtz_map[key]
    low = key.lower()
    for k, v in vtz_map.items():
        if k.lower() == low:
            return v
    if ZoneInfo is not None:
        for cand in (key, WINDOWS_TO_IANA.get(key, "")):
            if not cand:
                continue
            try:
                return ZoneInfo(cand)
            except Exception:
                continue
    if key in FIXED_TZ_MINUTES:
        return timezone(timedelta(minutes=FIXED_TZ_MINUTES[key]))
    if key in DST_TZ_RULES:
        std_m, dst_m, rule = DST_TZ_RULES[key]
        return _FallbackRuleTZ(key, std_m, dst_m, rule)
    m = TZ_OFFSET_NAME_RE.match(key)
    if m:
        sign = 1 if m.group(1) == "+" else -1
        return timezone(sign * timedelta(hours=int(m.group(2)), minutes=int(m.group(3) or 0)))
    return _local_tz()


def normalize_url(url: str) -> str:
    """Bosluklari temizler; webcal:// ve webcals:// baglantilarini https:// yapar."""
    s = (url or "").strip()
    if not s:
        return ""
    low = s.lower()
    if low.startswith("webcals://"):
        return "https://" + s[len("webcals://"):]
    if low.startswith("webcal://"):
        return "https://" + s[len("webcal://"):]
    return s


def detect_provider(url: str) -> str:
    """URL host/desenine gore saglayiciyi belirler: google, outlook, icloud veya ics."""
    norm = normalize_url(url)
    if not norm:
        return "ics"
    low = norm.lower()
    if low.startswith("file://"):
        return "ics"
    parsed = urllib.parse.urlparse(norm)
    host = (parsed.hostname or "").lower()
    if not host:
        return "ics"
    if host == "calendar.google.com" or host.endswith(".calendar.google.com"):
        return "google"
    if host in ("outlook.live.com", "outlook.office365.com", "outlook.office.com") or (
        host.endswith(".outlook.live.com")
        or host.endswith(".outlook.office365.com")
        or host.endswith(".outlook.office.com")
    ):
        return "outlook"
    if host == "icloud.com" or host.endswith(".icloud.com") or host == "apple.com" or host.endswith(".apple.com"):
        return "icloud"
    return "ics"


def mask_url(url: str) -> str:
    """Gizli token veya e-posta sizdirmadan URL ozeti dondurur."""
    norm = normalize_url(url)
    if not norm:
        return ""
    low = norm.lower()
    if low.startswith("file://"):
        path = urllib.request.url2pathname(urllib.parse.urlparse(norm).path)
        return f"file://…/{Path(path).name}"
    parsed = urllib.parse.urlparse(norm)
    if parsed.scheme not in ("http", "https"):
        return f"…/{Path(norm).name}"
    parts = parsed.path.split("/")
    masked_parts = []
    for i, seg in enumerate(parts):
        if not seg:
            masked_parts.append(seg)
            continue
        is_last = i == len(parts) - 1
        lower_seg = seg.lower()
        if lower_seg.startswith("private-"):
            masked_parts.append("private-***")
        elif "@" in seg or "%40" in lower_seg:
            masked_parts.append("***")
        elif is_last and lower_seg.endswith(".ics") and len(seg) <= 24:
            masked_parts.append(seg)
        elif len(seg) > 16 or (len(seg) >= 10 and re.fullmatch(r"[A-Fa-f0-9_-]+", seg)):
            masked_parts.append("***")
        else:
            masked_parts.append(seg)
    path_str = "/".join(masked_parts)
    query_str = ""
    if parsed.query:
        keys = [pair.split("=", 1)[0] for pair in parsed.query.split("&") if pair]
        query_str = "?" + "&".join(f"{k}=***" for k in keys if k)
    return f"{parsed.scheme}://{parsed.netloc}{path_str}{query_str}"


def _fold_tr(text: str) -> str:
    return (text or "").replace("İ", "i").replace("I", "i").replace("ı", "i").lower().replace("\u0307", "")


def is_ai_reset(title: str, description: str = "") -> bool:
    """Baslik veya aciklamada AI/kota sifirlama ile ilgili anahtar kelime var mi?"""
    blob = _fold_tr(f"{title or ''} {description or ''}")
    return bool(AI_RESET_RE.search(blob))


def _unescape_ics(val: str) -> str:
    def _rep(m: re.Match) -> str:
        ch = m.group(1)
        if ch in ("n", "N"):
            return "\n"
        return ch

    return UNESCAPE_RE.sub(_rep, val or "")


def _split_content_line(line: str) -> tuple[str, dict[str, str], str] | None:
    """ICS satirini (NAME, {PARAM: VAL}, VALUE) olarak ayirir."""
    in_quote = False
    colon_idx = -1
    for i, ch in enumerate(line):
        if ch == '"':
            in_quote = not in_quote
        elif ch == ":" and not in_quote:
            colon_idx = i
            break
    if colon_idx < 0:
        return None
    left = line[:colon_idx]
    value = line[colon_idx + 1:]

    parts: list[str] = []
    cur: list[str] = []
    in_quote = False
    for ch in left:
        if ch == '"':
            in_quote = not in_quote
            cur.append(ch)
        elif ch == ";" and not in_quote:
            parts.append("".join(cur))
            cur = []
        else:
            cur.append(ch)
    parts.append("".join(cur))

    name = parts[0].strip().upper()
    if not name:
        return None
    params: dict[str, str] = {}
    for p in parts[1:]:
        if "=" in p:
            k, v = p.split("=", 1)
            params[k.strip().upper()] = v.strip().strip('"')
    return name, params, value


def _parse_ics_dt(value: str, params: dict[str, str], vtz_map: dict[str, tzinfo]) -> tuple[datetime, bool] | None:
    raw = (value or "").strip()
    if not raw:
        return None
    m = ICS_DT_RE.match(raw)
    if not m:
        return None
    year, month, day = int(m.group(1)), int(m.group(2)), int(m.group(3))
    val_type = params.get("VALUE", "").upper()
    if val_type == "DATE" or m.group(4) is None:
        return datetime(year, month, day, 0, 0, 0, tzinfo=_local_tz()), True
    hour = int(m.group(4))
    minute = int(m.group(5))
    second = int(m.group(6) or 0)
    is_utc = m.group(7) == "Z"
    if is_utc:
        return datetime(year, month, day, hour, minute, second, tzinfo=timezone.utc), False
    tz = _resolve_tz(params.get("TZID"), vtz_map)
    return datetime(year, month, day, hour, minute, second, tzinfo=tz), False


def _parse_naive_dt(value: str) -> datetime | None:
    m = ICS_DT_RE.match((value or "").strip())
    if not m:
        return None
    return datetime(
        int(m.group(1)), int(m.group(2)), int(m.group(3)),
        int(m.group(4) or 0), int(m.group(5) or 0), int(m.group(6) or 0),
    )


def _parse_duration(value: str) -> timedelta | None:
    m = DURATION_RE.match((value or "").strip())
    if not m:
        return None
    sign = -1 if m.group(1) == "-" else 1
    weeks = int(m.group(2) or 0)
    days = int(m.group(3) or 0)
    hours = int(m.group(4) or 0)
    minutes = int(m.group(5) or 0)
    seconds = int(m.group(6) or 0)
    if not any((weeks, days, hours, minutes, seconds)):
        return timedelta(0)
    return sign * timedelta(weeks=weeks, days=days, hours=hours, minutes=minutes, seconds=seconds)


def _parse_rrule(value: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for item in (value or "").split(";"):
        if "=" in item:
            k, v = item.split("=", 1)
            out[k.strip().upper()] = v.strip().upper()
    return out


def _parse_int_list(raw: str | None) -> list[int]:
    if not raw:
        return []
    out = []
    for tok in raw.split(","):
        tok = tok.strip()
        if not tok:
            continue
        try:
            out.append(int(tok))
        except ValueError:
            continue
    return out


def _parse_byday(raw: str | None) -> list[tuple[int | None, int]]:
    if not raw:
        return []
    out = []
    for tok in raw.split(","):
        m = BYDAY_RE.match(tok.strip())
        if not m:
            continue
        nth = int(m.group(1)) if m.group(1) else None
        out.append((nth, WEEKDAY_MAP[m.group(2).upper()]))
    return out


def _resolve_month_days(
    year: int, month: int, byday_raw: str | None, bymonthday: list[int], default_day: int
) -> list[int]:
    days_in_month = pycal.monthrange(year, month)[1]
    byday = _parse_byday(byday_raw)

    day_set: set[int] | None = None
    if bymonthday:
        resolved = set()
        for md in bymonthday:
            if md > 0 and md <= days_in_month:
                resolved.add(md)
            elif md < 0:
                d = days_in_month + 1 + md
                if 1 <= d <= days_in_month:
                    resolved.add(d)
        day_set = resolved

    if byday:
        bd_set = set()
        for nth, wd in byday:
            if nth is None:
                for d in range(1, days_in_month + 1):
                    if date(year, month, d).weekday() == wd:
                        bd_set.add(d)
            else:
                d = _nth_weekday_of_month(year, month, wd, nth)
                if d is not None:
                    bd_set.add(d)
        day_set = bd_set if day_set is None else (day_set & bd_set)

    if day_set is None:
        return [default_day] if 1 <= default_day <= days_in_month else []
    return sorted(day_set)


def _add_months(year: int, month: int, delta: int) -> tuple[int, int]:
    total = year * 12 + (month - 1) + delta
    return total // 12, (total % 12) + 1


def _with_time_in_tz(y: int, m: int, d: int, base: datetime) -> datetime:
    """Hedef tarih + DTSTART'in duvar saati ve tzinfo'su ile datetime olusturur."""
    return datetime(y, m, d, base.hour, base.minute, base.second, tzinfo=base.tzinfo)


def _expand_rrule(
    dtstart: datetime,
    all_day: bool,
    rrule: dict[str, str],
    win_start_ts: float,
    win_end_ts: float,
    vtz_map: dict[str, tzinfo],
) -> list[datetime]:
    """RRULE'u [win_start_ts, win_end_ts] penceresinde (COUNT/UNTIL uyarak) acar."""
    freq = rrule.get("FREQ", "")
    if freq not in ("DAILY", "WEEKLY", "MONTHLY", "YEARLY"):
        return [dtstart]
    try:
        interval = max(1, int(rrule.get("INTERVAL", "1")))
    except ValueError:
        interval = 1

    max_count: int | None = None
    if "COUNT" in rrule:
        try:
            max_count = max(0, int(rrule["COUNT"]))
        except ValueError:
            max_count = None
        if max_count == 0:
            return []

    until_ts: float | None = None
    if "UNTIL" in rrule:
        u_raw = rrule["UNTIL"]
        u_params = {"VALUE": "DATE"} if len(u_raw) == 8 and u_raw.isdigit() else {}
        parsed_u = _parse_ics_dt(u_raw, u_params, vtz_map)
        if parsed_u:
            u_dt, u_all_day = parsed_u
            if u_all_day:
                until_ts = (u_dt + timedelta(days=1) - timedelta(seconds=1)).timestamp()
            else:
                until_ts = u_dt.timestamp()

    bymonth = set(_parse_int_list(rrule.get("BYMONTH")))
    bymonthday = _parse_int_list(rrule.get("BYMONTHDAY"))
    byday_raw = rrule.get("BYDAY")
    byday = _parse_byday(byday_raw)
    wkst = WEEKDAY_MAP.get(rrule.get("WKST", "MO"), 0)

    start_ts = dtstart.timestamp()
    win_start_dt = datetime.fromtimestamp(win_start_ts, tz=dtstart.tzinfo)
    results: list[datetime] = []
    seen_total = 0
    iters = 0

    def _emit(cand: datetime) -> bool:
        """True donerse dur."""
        nonlocal seen_total
        if cand < dtstart:
            return False
        ts = cand.timestamp()
        if until_ts is not None and ts > until_ts:
            return True
        if ts > win_end_ts:
            return True
        seen_total += 1
        if ts >= win_start_ts:
            results.append(cand)
        if max_count is not None and seen_total >= max_count:
            return True
        return False

    if freq == "DAILY":
        cur_date = dtstart.date()
        # COUNT yoksa ve baslangic pencereden cok eskiyse hizli ileri sar
        if max_count is None and start_ts < win_start_ts:
            gap_days = (win_start_dt.date() - cur_date).days
            steps = max(0, (gap_days // interval) - 1)
            cur_date += timedelta(days=steps * interval)
        while iters < MAX_RRULE_ITERS:
            iters += 1
            if (
                (not bymonth or cur_date.month in bymonth)
                and (not bymonthday or cur_date.day in bymonthday or (cur_date.day - pycal.monthrange(cur_date.year, cur_date.month)[1] - 1) in bymonthday)
                and (not byday or any(wd == cur_date.weekday() for _, wd in byday))
            ):
                cand = _with_time_in_tz(cur_date.year, cur_date.month, cur_date.day, dtstart)
                if _emit(cand):
                    break
            elif _with_time_in_tz(cur_date.year, cur_date.month, cur_date.day, dtstart).timestamp() > win_end_ts:
                break
            cur_date += timedelta(days=interval)

    elif freq == "WEEKLY":
        # Haftanin WKST baslangicina hizala
        delta_to_wkst = (dtstart.weekday() - wkst) % 7
        week_start = dtstart.date() - timedelta(days=delta_to_wkst)
        target_wds = sorted({wd for _, wd in byday}) if byday else [dtstart.weekday()]
        # Hafta ici ofset sirasina gore sirala
        target_offsets = sorted((wd - wkst) % 7 for wd in target_wds)
        if max_count is None and start_ts < win_start_ts:
            gap_days = (win_start_dt.date() - week_start).days
            step_days = interval * 7
            steps = max(0, (gap_days // step_days) - 1)
            week_start += timedelta(days=steps * step_days)
        while iters < MAX_RRULE_ITERS:
            iters += 1
            stop = False
            for off in target_offsets:
                cur_date = week_start + timedelta(days=off)
                if cur_date < dtstart.date():
                    continue
                if bymonth and cur_date.month not in bymonth:
                    continue
                if bymonthday:
                    dim = pycal.monthrange(cur_date.year, cur_date.month)[1]
                    if cur_date.day not in bymonthday and (cur_date.day - dim - 1) not in bymonthday:
                        continue
                cand = _with_time_in_tz(cur_date.year, cur_date.month, cur_date.day, dtstart)
                if _emit(cand):
                    stop = True
                    break
            if stop:
                break
            if _with_time_in_tz(week_start.year, week_start.month, week_start.day, dtstart).timestamp() > win_end_ts:
                break
            week_start += timedelta(days=interval * 7)

    elif freq == "MONTHLY":
        y, m = dtstart.year, dtstart.month
        if max_count is None and start_ts < win_start_ts:
            gap_months = (win_start_dt.year - y) * 12 + (win_start_dt.month - m)
            steps = max(0, (gap_months // interval) - 1)
            y, m = _add_months(y, m, steps * interval)
        while iters < MAX_RRULE_ITERS:
            iters += 1
            if not bymonth or m in bymonth:
                stop = False
                for d in _resolve_month_days(y, m, byday_raw, bymonthday, dtstart.day):
                    cand = _with_time_in_tz(y, m, d, dtstart)
                    if cand < dtstart:
                        continue
                    if _emit(cand):
                        stop = True
                        break
                if stop:
                    break
            if _with_time_in_tz(y, m, 1, dtstart).timestamp() > win_end_ts:
                break
            y, m = _add_months(y, m, interval)

    elif freq == "YEARLY":
        y = dtstart.year
        months = sorted(bymonth) if bymonth else ([m for m in range(1, 13)] if byday_raw and not bymonthday else [dtstart.month])
        if max_count is None and start_ts < win_start_ts:
            gap_years = win_start_dt.year - y
            steps = max(0, (gap_years // interval) - 1)
            y += steps * interval
        while iters < MAX_RRULE_ITERS:
            iters += 1
            stop = False
            for m in months:
                for d in _resolve_month_days(y, m, byday_raw, bymonthday, dtstart.day):
                    cand = _with_time_in_tz(y, m, d, dtstart)
                    if cand < dtstart:
                        continue
                    if _emit(cand):
                        stop = True
                        break
                if stop:
                    break
            if stop:
                break
            if _with_time_in_tz(y, 1, 1, dtstart).timestamp() > win_end_ts:
                break
            y += interval

    return results


def _build_vtimezone(props: list[tuple[str, dict[str, str], str]], subs: list[dict]) -> tuple[str, tzinfo] | None:
    tzid = ""
    for name, _, val in props:
        if name == "TZID":
            tzid = val.strip().strip('"')
            break
    if not tzid:
        return None
    rules = []
    for sub in subs:
        kind = sub["kind"]
        if kind not in ("STANDARD", "DAYLIGHT"):
            continue
        dt_start = None
        off_to = None
        off_from = None
        rrule = None
        rdates = []
        for name, _, val in sub["props"]:
            if name == "DTSTART":
                dt_start = _parse_naive_dt(val)
            elif name == "TZOFFSETTO":
                off_to = _parse_offset(val)
            elif name == "TZOFFSETFROM":
                off_from = _parse_offset(val)
            elif name == "RRULE":
                rrule = _parse_rrule(val)
            elif name == "RDATE":
                for part in val.split(","):
                    rd = _parse_naive_dt(part)
                    if rd is not None:
                        rdates.append(rd)
        if off_to is None:
            continue
        rules.append({
            "kind": kind,
            "dtstart": dt_start or datetime(1970, 1, 1),
            "offset_to": off_to,
            "offset_from": off_from if off_from is not None else off_to,
            "rrule": rrule,
            "rdates": rdates,
        })
    if not rules:
        return None
    return tzid, _VTimezone(tzid, rules)


def _extract_alarm_minutes(alarms: list[list[tuple[str, dict[str, str], str]]]) -> list[int]:
    out = []
    for props in alarms:
        for name, params, val in props:
            if name != "TRIGGER":
                continue
            if params.get("VALUE", "").upper() == "DATE-TIME":
                continue
            if params.get("RELATED", "").upper() == "END":
                continue
            td = _parse_duration(val)
            if td is None:
                continue
            secs = td.total_seconds()
            if secs <= 0:
                out.append(int(round(-secs / 60.0)))
    return sorted(set(out))


def _parse_event_blocks(text: str) -> tuple[dict[str, tzinfo], list[dict]]:
    normalized = (text or "").replace("\r\n", "\n").replace("\r", "\n")
    unfolded = UNFOLD_RE.sub("", normalized)

    vtz_map: dict[str, tzinfo] = {}
    events: list[dict] = []
    stack: list[dict] = []

    for raw_line in unfolded.split("\n"):
        line = raw_line.strip("\ufeff")
        if not line:
            continue
        upper = line.upper()
        if upper.startswith("BEGIN:"):
            kind = upper.split(":", 1)[1].strip()
            stack.append({"kind": kind, "props": [], "subs": []})
            continue
        if upper.startswith("END:"):
            if not stack:
                continue
            node = stack.pop()
            if node["kind"] == "VTIMEZONE":
                built = _build_vtimezone(node["props"], node["subs"])
                if built:
                    vtz_map[built[0]] = built[1]
            elif node["kind"] == "VEVENT":
                events.append(node)
            elif stack:
                stack[-1]["subs"].append(node)
            continue
        if not stack:
            continue
        parsed = _split_content_line(line)
        if parsed:
            stack[-1]["props"].append(parsed)

    return vtz_map, events


def _event_node_to_dict(node: dict, vtz_map: dict[str, tzinfo]) -> dict | None:
    uid = ""
    summary = ""
    description = ""
    location = ""
    status = ""
    dtstart_info = None
    dtend_info = None
    duration = None
    rrule = None
    exdates_ts: set[int] = set()
    exdates_dates: set[date] = set()
    recurrence_id_info = None

    for name, params, val in node["props"]:
        if name == "UID":
            uid = _unescape_ics(val).strip()
        elif name == "SUMMARY":
            summary = _unescape_ics(val)
        elif name == "DESCRIPTION":
            description = _unescape_ics(val)
        elif name == "LOCATION":
            location = _unescape_ics(val)
        elif name == "STATUS":
            status = val.strip().upper()
        elif name == "DTSTART":
            dtstart_info = _parse_ics_dt(val, params, vtz_map)
        elif name == "DTEND":
            dtend_info = _parse_ics_dt(val, params, vtz_map)
        elif name == "DURATION":
            duration = _parse_duration(val)
        elif name == "RRULE":
            rrule = _parse_rrule(val)
        elif name == "EXDATE":
            for part in val.split(","):
                ex = _parse_ics_dt(part, params, vtz_map)
                if ex:
                    ex_dt, ex_all_day = ex
                    if ex_all_day:
                        exdates_dates.add(ex_dt.date())
                    else:
                        exdates_ts.add(int(round(ex_dt.timestamp())))
        elif name == "RECURRENCE-ID":
            recurrence_id_info = _parse_ics_dt(val, params, vtz_map)

    if not dtstart_info:
        return None
    start_dt, all_day = dtstart_info
    if dtend_info:
        dur = dtend_info[0] - start_dt
    elif duration is not None:
        dur = duration
    elif all_day:
        dur = timedelta(days=1)
    else:
        dur = timedelta(0)
    if dur.total_seconds() < 0:
        dur = timedelta(0)

    if not uid:
        digest = hashlib.sha1(f"{summary}:{start_dt.isoformat()}".encode("utf-8")).hexdigest()[:12]
        uid = f"noid-{digest}"

    alarm_props = [s["props"] for s in node["subs"] if s["kind"] == "VALARM"]
    return {
        "uid": uid,
        "summary": summary,
        "description": description,
        "location": location,
        "status": status,
        "start_dt": start_dt,
        "duration": dur,
        "all_day": all_day,
        "rrule": rrule,
        "exdates_ts": exdates_ts,
        "exdates_dates": exdates_dates,
        "recurrence_id": recurrence_id_info,
        "alarms": _extract_alarm_minutes(alarm_props),
    }


def _make_event_item(
    ev: dict, start_dt: datetime, source_id: str, source_name: str, provider: str
) -> dict:
    start_ts = start_dt.timestamp()
    end_ts = (start_dt + ev["duration"]).timestamp()
    summary = ev["summary"]
    description = ev["description"]
    return {
        "id": f"cal:{source_id}:{ev['uid']}:{int(start_ts)}",
        "uid": ev["uid"],
        "source_id": source_id,
        "source_name": source_name,
        "provider": provider,
        "title": clean_title(summary or "(adsız)", 140),
        "start_at": start_ts,
        "end_at": end_ts,
        "all_day": bool(ev["all_day"]),
        "location": clean_title(ev["location"], 100),
        "description": clean_title(description, 400),
        "category": "ai_reset" if is_ai_reset(summary, description) else "event",
        "alarm_minutes": list(ev["alarms"]),
    }


def parse_ics(
    text: str,
    source_id: str,
    source_name: str,
    provider: str,
    now: float | None = None,
    horizon_hours: float = 168,
) -> list[dict]:
    """RFC 5545 ICS icerigini yaklasan ve devam eden etkinlik listesine ayristirir."""
    if not text:
        return []
    now_val = time.time() if now is None else float(now)
    win_start = now_val - WINDOW_PAST_SECONDS
    win_end = now_val + horizon_hours * 3600.0
    keep_after = now_val - ONGOING_GRACE_SECONDS

    vtz_map, raw_events = _parse_event_blocks(text)
    parsed_events = []
    for node in raw_events:
        ev = _event_node_to_dict(node, vtz_map)
        if ev:
            parsed_events.append(ev)

    # RECURRENCE-ID gecersiz kilmalarini UID bazinda topla (CANCELLED olsa da master'i bastirir)
    override_ts: dict[str, set[int]] = {}
    override_dates: dict[str, set[date]] = {}
    for ev in parsed_events:
        rec = ev["recurrence_id"]
        if not rec:
            continue
        rec_dt, rec_all_day = rec
        if rec_all_day:
            override_dates.setdefault(ev["uid"], set()).add(rec_dt.date())
        else:
            override_ts.setdefault(ev["uid"], set()).add(int(round(rec_dt.timestamp())))

    out: list[dict] = []
    for ev in parsed_events:
        if ev["status"] == "CANCELLED":
            continue
        is_override = ev["recurrence_id"] is not None
        uid = ev["uid"]

        if ev["rrule"] and not is_override:
            # Uzun sureli/tum gun tekrar eden etkinliklerin devam eden orneklerini de yakala
            dur_pad = min(ev["duration"].total_seconds(), 31 * 86400)
            search_start = min(win_start, now_val - dur_pad - ONGOING_GRACE_SECONDS)
            occurrences = _expand_rrule(
                ev["start_dt"], ev["all_day"], ev["rrule"], search_start, win_end, vtz_map
            )
            ov_t = override_ts.get(uid, set())
            ov_d = override_dates.get(uid, set())
            ex_t = ev["exdates_ts"]
            ex_d = ev["exdates_dates"]
            for occ_dt in occurrences:
                occ_ts = int(round(occ_dt.timestamp()))
                if occ_ts in ex_t or occ_ts in ov_t:
                    continue
                if ev["all_day"] and (occ_dt.date() in ex_d or occ_dt.date() in ov_d):
                    continue
                item = _make_event_item(ev, occ_dt, source_id, source_name, provider)
                if item["end_at"] > keep_after and item["start_at"] <= win_end:
                    out.append(item)
        else:
            item = _make_event_item(ev, ev["start_dt"], source_id, source_name, provider)
            if item["end_at"] > keep_after and item["start_at"] <= win_end:
                out.append(item)

    out.sort(key=lambda e: (e["start_at"], e["title"]))
    return out


def fetch_ics(
    url: str, timeout: int = 20, etag: str | None = None
) -> tuple[str | None, str | None, bool]:
    """Yerel dosya, file:// veya http(s)/webcal(s) kaynagindan ICS indirir."""
    norm = normalize_url(url)
    if not norm:
        raise ValueError("Empty calendar URL")

    parsed = urllib.parse.urlparse(norm)
    scheme = (parsed.scheme or "").lower()

    if scheme == "file":
        path = Path(urllib.request.url2pathname(parsed.path))
        return path.read_text(encoding="utf-8", errors="replace"), None, False

    if scheme in ("http", "https"):
        headers = {"User-Agent": "AgentRadar/1.0"}
        if etag:
            headers["If-None-Match"] = etag
        req = urllib.request.Request(norm, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read()
                charset = resp.headers.get_content_charset() or "utf-8"
                text = raw.decode(charset, errors="replace")
                return text, resp.headers.get("ETag"), False
        except urllib.error.HTTPError as e:
            if e.code == 304:
                return None, etag, True
            raise

    # Windows surucu harfi (C:\...) veya yerel dosya yolu
    if not scheme or (len(scheme) == 1 and scheme.isalpha()):
        path = Path(os.path.expanduser(norm))
        return path.read_text(encoding="utf-8", errors="replace"), None, False

    raise ValueError(f"Unsupported calendar URL scheme: {scheme}")


def _validate_url(url: str) -> str:
    """URL'yi normallestirir ve desteklenen semayi dogrular."""
    norm = normalize_url(url)
    if not norm:
        raise ValueError("Calendar URL cannot be empty")
    parsed = urllib.parse.urlparse(norm)
    scheme = (parsed.scheme or "").lower()
    if scheme and scheme not in ("http", "https", "file") and not (len(scheme) == 1 and scheme.isalpha()):
        raise ValueError(f"Unsupported calendar URL scheme: {scheme}")
    return norm


_UNSET = object()
MAX_REMINDER_MINUTES = 10080


def parse_reminder_minutes(val) -> list[int] | None:
    """Hatirlatma dakikalarini azalan tekil liste olarak ayristirir; bos/None ise None dondurur."""
    if val is None:
        return None
    if isinstance(val, str):
        s = val.strip()
        if not s:
            return None
        tokens = [tok for tok in re.split(r"[,;\s]+", s) if tok]
        if not tokens:
            return None
        cleaned: set[int] = set()
        for tok in tokens:
            try:
                iv = int(tok)
            except ValueError as exc:
                raise ValueError(f"Invalid reminder minutes value: {tok!r}") from exc
            if iv < 0 or iv > MAX_REMINDER_MINUTES:
                raise ValueError(f"Reminder minutes must be between 0 and {MAX_REMINDER_MINUTES}")
            cleaned.add(iv)
        return sorted(cleaned, reverse=True)
    if isinstance(val, (list, tuple)):
        cleaned = set()
        for item in val:
            if isinstance(item, bool) or not isinstance(item, int):
                raise ValueError(f"Reminder minutes must be integers: {item!r}")
            if item < 0 or item > MAX_REMINDER_MINUTES:
                raise ValueError(f"Reminder minutes must be between 0 and {MAX_REMINDER_MINUTES}")
            cleaned.add(item)
        return sorted(cleaned, reverse=True)
    raise ValueError("Reminder minutes must be a string, list of integers, or None")


def make_source(
    url: str,
    name: str = "",
    provider: str = "",
    enabled: bool = True,
    reminder_minutes=None,
) -> dict:
    """Yeni takvim kaynagi sozlugu olusturur ve URL'yi dogrular."""
    norm = _validate_url(url)
    parsed = urllib.parse.urlparse(norm)
    scheme = (parsed.scheme or "").lower()
    prov = (provider or detect_provider(norm)).strip().lower()
    if prov not in PROVIDER_LABELS:
        prov = "ics"
    if not name:
        if scheme == "file" or not scheme or (len(scheme) == 1 and scheme.isalpha()):
            name = Path(norm).stem or PROVIDER_LABELS[prov]
        else:
            name = PROVIDER_LABELS[prov]
    src = {
        "id": f"{prov}-{uuid.uuid4().hex[:8]}",
        "name": clean_title(name, 80),
        "url": norm,
        "provider": prov,
        "enabled": bool(enabled),
    }
    rem = parse_reminder_minutes(reminder_minutes)
    if rem is not None:
        src["reminder_minutes"] = rem
    return src


class CalendarStore:
    """Onbellekli coklu-takvim deposu; arka planda periyodik olarak yeniler."""

    def __init__(self, cfg, cache_path=CALENDAR_CACHE, fetcher=fetch_ics):
        self.cfg = cfg
        self.cache_path = Path(cache_path)
        self.fetcher = fetcher
        self._lock = threading.RLock()
        self._entries: dict[str, dict] = {}
        self._last_refresh: float | None = None
        self._force_next = False
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._thread: threading.Thread | None = None
        self._load()

    def _load(self):
        try:
            data = json.loads(self.cache_path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                self._entries = data.get("sources", {}) if isinstance(data.get("sources"), dict) else {}
                self._last_refresh = data.get("updated_at")
        except (OSError, ValueError):
            pass

    def _save(self):
        with self._lock:
            payload = {"updated_at": self._last_refresh, "sources": self._entries}
        try:
            self.cache_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.cache_path.with_suffix(".tmp")
            tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            tmp.replace(self.cache_path)
        except OSError:
            pass

    def _cal_cfg(self) -> dict:
        cal = self.cfg.get("calendar")
        return cal if isinstance(cal, dict) else {}

    def _sources(self) -> list[dict]:
        srcs = self._cal_cfg().get("sources", [])
        return srcs if isinstance(srcs, list) else []

    def get(self, now: float | None = None, horizon_hours: float | None = None) -> list[dict]:
        now_val = time.time() if now is None else float(now)
        horizon = (
            float(self._cal_cfg().get("horizon_hours", 168))
            if horizon_hours is None
            else float(horizon_hours)
        )
        keep_after = now_val - ONGOING_GRACE_SECONDS
        win_end = now_val + horizon * 3600.0
        src_map = {s["id"]: s for s in self._sources() if s.get("id") and s.get("enabled", True)}

        out = []
        with self._lock:
            for sid, src in src_map.items():
                entry = self._entries.get(sid)
                if not entry:
                    continue
                rem = src.get("reminder_minutes")
                has_rem = isinstance(rem, list)
                for ev in entry.get("events", []):
                    if ev.get("end_at", 0) > keep_after and ev.get("start_at", 0) <= win_end:
                        item = dict(ev)
                        if has_rem:
                            item["reminder_minutes"] = list(rem)
                        out.append(item)
        out.sort(key=lambda e: (e.get("start_at", 0), e.get("title", "")))
        return out

    def get_sources_status(self) -> list[dict]:
        out = []
        with self._lock:
            for src in self._sources():
                sid = src.get("id", "")
                url = src.get("url", "")
                enabled = bool(src.get("enabled", True))
                entry = self._entries.get(sid, {})
                rem = src.get("reminder_minutes")
                out.append({
                    "id": sid,
                    "name": src.get("name", sid),
                    "provider": src.get("provider") or detect_provider(url),
                    "enabled": enabled,
                    "status": entry.get("status", "pending" if enabled else "disabled"),
                    "last_sync": entry.get("last_sync"),
                    "error": entry.get("error", ""),
                    "event_count": int(entry.get("event_count", 0)),
                    "url_masked": mask_url(url),
                    "reminder_minutes": list(rem) if isinstance(rem, list) else None,
                })
        return out

    def refresh(self, force: bool = False):
        cal_cfg = self._cal_cfg()
        horizon = float(cal_cfg.get("horizon_hours", 168))
        sources = self._sources()
        now_val = time.time()

        for src in sources:
            if self._stop.is_set():
                return
            sid = src.get("id")
            if not sid or not src.get("enabled", True):
                continue
            url = src.get("url", "")
            name = src.get("name", sid)
            provider = src.get("provider") or detect_provider(url)
            with self._lock:
                prev = dict(self._entries.get(sid, {}))
            etag = None if force else prev.get("etag")
            try:
                text, new_etag, not_modified = self.fetcher(url, etag=etag)
                if not_modified:
                    events = prev.get("events", [])
                    raw_ics = prev.get("raw_ics")
                    if raw_ics:
                        events = parse_ics(
                            raw_ics, sid, name, provider, now=now_val, horizon_hours=horizon
                        )
                    entry = {
                        **prev,
                        "etag": new_etag if new_etag is not None else prev.get("etag"),
                        "events": events,
                        "event_count": len(events),
                        "status": "ok",
                        "last_sync": now_val,
                        "error": "",
                    }
                else:
                    raw_text = text or ""
                    events = parse_ics(
                        raw_text, sid, name, provider, now=now_val, horizon_hours=horizon
                    )
                    entry = {
                        "etag": new_etag,
                        "events": events,
                        "event_count": len(events),
                        "status": "ok",
                        "last_sync": now_val,
                        "error": "",
                    }
                    if len(raw_text.encode("utf-8", errors="ignore")) <= MAX_RAW_CACHE_BYTES:
                        entry["raw_ics"] = raw_text
            except Exception as e:
                entry = {
                    **prev,
                    "events": prev.get("events", []),
                    "event_count": int(prev.get("event_count", len(prev.get("events", [])))),
                    "status": "error",
                    "error": clean_title(str(e), 200),
                }
            with self._lock:
                self._entries[sid] = entry

        with self._lock:
            self._last_refresh = time.time()
        self._save()

    def refresh_async(self, force: bool = False):
        if force:
            self._force_next = True
        self._wake.set()

    def start(self):
        if self._thread and self._thread.is_alive():
            return

        def run():
            while not self._stop.is_set():
                interval = max(1, float(self._cal_cfg().get("refresh_minutes", 5))) * 60.0
                forced = self._force_next
                stale = not self._last_refresh or (time.time() - self._last_refresh >= interval)
                if forced or stale:
                    self._force_next = False
                    self.refresh(force=forced)
                self._wake.wait(30)
                self._wake.clear()

        self._thread = threading.Thread(target=run, name="calendar-poller", daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()
        self._wake.set()

    def _save_sources(self, sources: list[dict]):
        cal = dict(self._cal_cfg())
        cal["sources"] = sources
        self.cfg.set("calendar", cal)

    def get_source(self, source_id: str) -> dict | None:
        with self._lock:
            for src in self._sources():
                if src.get("id") == source_id:
                    out = dict(src)
                    if isinstance(out.get("reminder_minutes"), list):
                        out["reminder_minutes"] = list(out["reminder_minutes"])
                    return out
        return None

    def add_source(
        self,
        url: str,
        name: str = "",
        provider: str = "",
        enabled: bool = True,
        reminder_minutes=None,
    ) -> dict:
        src = make_source(
            url, name=name, provider=provider, enabled=enabled, reminder_minutes=reminder_minutes
        )
        sources = list(self._sources())
        sources.append(src)
        self._save_sources(sources)
        if src["enabled"]:
            self.refresh_async(force=True)
        return src

    def update_source(
        self,
        source_id: str,
        *,
        url=None,
        name=None,
        provider=None,
        reminder_minutes=_UNSET,
    ) -> dict | None:
        with self._lock:
            sources = [dict(s) for s in self._sources()]
            target = None
            for s in sources:
                if s.get("id") == source_id:
                    target = s
                    break
            if target is None:
                return None

            old_url = target.get("url", "")
            old_name = target.get("name", "")
            old_provider = target.get("provider", "")

            if url is not None:
                target["url"] = _validate_url(url)

            if provider is not None:
                prov = (str(provider).strip() or detect_provider(target.get("url", ""))).lower()
                if prov not in PROVIDER_LABELS:
                    prov = "ics"
                target["provider"] = prov
            elif not target.get("provider"):
                target["provider"] = detect_provider(target.get("url", ""))

            if name is not None:
                raw_name = str(name).strip()
                if not raw_name:
                    parsed = urllib.parse.urlparse(target.get("url", ""))
                    scheme = (parsed.scheme or "").lower()
                    prov = target.get("provider") or "ics"
                    if scheme == "file" or not scheme or (len(scheme) == 1 and scheme.isalpha()):
                        raw_name = Path(target.get("url", "")).stem or PROVIDER_LABELS[prov]
                    else:
                        raw_name = PROVIDER_LABELS[prov]
                target["name"] = clean_title(raw_name, 80)

            if reminder_minutes is not _UNSET:
                rem = parse_reminder_minutes(reminder_minutes)
                if rem is None:
                    target.pop("reminder_minutes", None)
                else:
                    target["reminder_minutes"] = rem

            self._save_sources(sources)

            url_changed = target.get("url", "") != old_url
            meta_changed = (
                target.get("name", "") != old_name or target.get("provider", "") != old_provider
            )
            entry = self._entries.get(source_id)
            cache_dirty = False
            if entry is not None:
                if url_changed:
                    entry.pop("etag", None)
                    entry.pop("raw_ics", None)
                    cache_dirty = True
                if meta_changed and not url_changed:
                    new_name = target.get("name", source_id)
                    new_prov = target.get("provider") or detect_provider(target.get("url", ""))
                    for ev in entry.get("events", []):
                        ev["source_name"] = new_name
                        ev["provider"] = new_prov
                    cache_dirty = True

            result = dict(target)
            if isinstance(result.get("reminder_minutes"), list):
                result["reminder_minutes"] = list(result["reminder_minutes"])

        if cache_dirty:
            self._save()
        if url_changed and result.get("enabled", True):
            self.refresh_async(force=True)
        return result

    def remove_source(self, source_id: str) -> bool:
        sources = self._sources()
        kept = [s for s in sources if s.get("id") != source_id]
        if len(kept) == len(sources):
            return False
        self._save_sources(kept)
        with self._lock:
            self._entries.pop(source_id, None)
        self._save()
        return True

    def set_source_enabled(self, source_id: str, enabled: bool) -> bool:
        sources = [dict(s) for s in self._sources()]
        found = False
        for s in sources:
            if s.get("id") == source_id:
                s["enabled"] = bool(enabled)
                found = True
                break
        if not found:
            return False
        self._save_sources(sources)
        if enabled:
            self.refresh_async(force=True)
        return True
