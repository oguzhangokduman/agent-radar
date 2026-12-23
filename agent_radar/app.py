"""Tray uygulamasi: pywebview (cercevesiz, seffaf) + pystray + arka plan toplayicilar."""
from __future__ import annotations

import getpass
import json
import logging
import logging.handlers
import sys
import threading
import time
from pathlib import Path

from . import events, navigation, position as pos, winutil
from .activity import receipt
from .island_requests import IslandRequests
from .placement import Placement
from .config import APP_DIR, LOG_PATH, Config

log = logging.getLogger("agent_radar")
TITLE = "Agent Radar"
POLL_SECONDS = 5


def setup_logging():
    APP_DIR.mkdir(parents=True, exist_ok=True)
    h = logging.handlers.RotatingFileHandler(LOG_PATH, maxBytes=512_000, backupCount=2, encoding="utf-8")
    h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(threadName)s %(message)s"))
    log.setLevel(logging.INFO)
    log.addHandler(h)

    class _W:
        def write(self, s):
            if s.strip():
                log.info("stdio: %s", s.strip())
        def flush(self):
            pass
    if sys.stdout is None:
        sys.stdout = _W()
    if sys.stderr is None:
        sys.stderr = _W()
    sys.excepthook = lambda t, v, tb: log.error("uncaught", exc_info=(t, v, tb))
    threading.excepthook = lambda a: log.error("thread %s crashed", a.thread.name if a.thread else "?",
                                              exc_info=(a.exc_type, a.exc_value, a.exc_traceback))


class Api:
    """JS'nin cagirdigi koprü. Disariya yalnizca acik metodlar acilir; durum '_app' icinde."""

    def __init__(self, app):
        self._app = app

    def ready(self):            self._app.on_js_ready()
    def shape(self, s, w, h, radius, reduced):
        self._app.set_shape(s, w, h, radius, reduced)
    def wake(self):             self._app.wake()
    def rest(self):             self._app.rest()
    def state(self, s):         self._app.on_state(s)
    def focus(self):            self._app.focus()
    def pin(self, v):           self._app.pinned = bool(v)
    def drag_begin(self):       return self._app.drag_begin()
    def drag_end(self):         return self._app.drag_end()
    def open(self, task_id, action):
        return self._app.open_task(task_id, action)
    def read(self, task_id, token, value):
        return self._app.set_read(task_id, token, value)
    def answer(self, key, choice):
        return self._app.requests.answer(key, choice)
    def decide(self, task_id, token, choice):
        task = next((t for t in (self._app.snapshot or {}).get("tasks", []) if t["id"] == task_id), None)
        if choice not in ("once", "deny"):
            return False
        return navigation.hermes_permission(task, self._app.cfg.get("privacy"), choice, token)
    def set_lang(self, lang):   self._app.set_lang(lang)
    def calendar_get_source(self, source_id):
        return self._app.calendar_get_source(source_id)
    def calendar_add(self, url, name="", provider="", reminder_minutes=None):
        return self._app.calendar_add(url, name, provider, reminder_minutes)
    def calendar_update(self, source_id, url, name="", provider="", reminder_minutes=None):
        return self._app.calendar_update(source_id, url, name, provider, reminder_minutes)
    def calendar_remove(self, source_id):
        return self._app.calendar_remove(source_id)
    def calendar_toggle(self, source_id, enabled):
        return self._app.calendar_toggle(source_id, enabled)
    def calendar_refresh(self):
        return self._app.calendar_refresh()
    def calendar_reminders(self, minutes_list):
        return self._app.calendar_reminders(minutes_list)
    def log(self, msg):         log.warning("js: %s", msg)


class App(Placement):
    def __init__(self, demo=False):
        self.demo = demo
        self.cfg = Config()
        self.window = None
        self.hwnd = 0
        self.icon = None
        self.stop = threading.Event()
        self.ready = threading.Event()
        self.lock = threading.RLock()
        self.init_placement()
        self.hidden = True
        self.js_state = "hidden"
        self.pinned = False
        self.seen_fg = False
        self.panel_opened = 0.0
        self.last_focus_close = 0.0
        self.snapshot = None
        self.quotas = None
        self.calendar = None
        self.prev_tasks = None
        self.requests = IslandRequests(self)
        self.quit_signal = None
        self.restarted = False

    def on_state(self, state):
        self.js_state = state
        if state == 'panel':
            self.panel_opened = time.time()
            self.seen_fg = False
            if self.window is not None:
                self.window.focus = True
            winutil.set_noactivate(self.hwnd, False)
            self.focus()
        else:
            if self.window is not None:
                self.window.focus = False
            winutil.set_noactivate(self.hwnd, True)

    def focus(self):
        if self.hwnd:
            winutil.set_noactivate(self.hwnd, False)
            winutil.activate(self.hwnd)
        form = getattr(self.window, "native", None) if self.window is not None else None
        if form is not None:
            try:
                from System import Action

                def _focus_ui():
                    try:
                        form.Activate()
                        browser = getattr(form, "browser", None)
                        wv = getattr(browser, "webview", None) if browser is not None else None
                        if wv is not None:
                            wv.Focus()
                    except Exception:
                        pass

                form.Invoke(Action(_focus_ui))
            except Exception:
                pass

    def open_task(self, task_id, action):
        task = next((t for t in (self.snapshot or {}).get("tasks", []) if t["id"] == task_id), None)
        result = navigation.perform(task, action, self.cfg.get("privacy"))
        if result and action in ("reply", "output") and receipt(task):
            self.set_read(task_id, receipt(task), True)
        return result

    def set_read(self, task_id, token, value):
        task = next((t for t in (self.snapshot or {}).get("tasks", []) if t["id"] == task_id), None)
        if not task or not token or token != receipt(task) or not isinstance(value, bool):
            return False
        with self.lock:
            seen = [k for k in self.cfg.get("read_items", []) if k != token]
            if value:
                seen.append(token)
            self.cfg.set("read_items", seen[-500:])
        return True

    def set_lang(self, lang):
        self.cfg.set("lang", "en" if lang == "en" else "tr")
        self.refresh_tray(menu=True)

    def _sync_calendar_view(self):
        self.snapshot = self.collect()
        self.push_update()

    def _calendar_cfg_mut(self):
        cal = self.cfg.data.get("calendar")
        if not isinstance(cal, dict):
            cal = {"refresh_minutes": 5, "horizon_hours": 168, "reminder_minutes": [15, 0], "sources": []}
            self.cfg.data["calendar"] = cal
        if not isinstance(cal.get("sources"), list):
            cal["sources"] = []
        return cal

    @staticmethod
    def _public_calendar_source(src):
        from .collectors.calendar import mask_url
        public_src = {k: v for k, v in src.items() if k != "url"}
        public_src["url_masked"] = mask_url(src.get("url", ""))
        rem = src.get("reminder_minutes")
        public_src["reminder_minutes"] = list(rem) if isinstance(rem, list) else None
        return public_src

    def calendar_get_source(self, source_id):
        src = None
        if self.calendar:
            src = self.calendar.get_source(source_id)
        else:
            with self.lock:
                cal = self._calendar_cfg_mut()
                for s in cal["sources"]:
                    if s.get("id") == source_id:
                        src = dict(s)
                        if isinstance(src.get("reminder_minutes"), list):
                            src["reminder_minutes"] = list(src["reminder_minutes"])
                        break
        if not src:
            return {"ok": False, "error": "not_found"}
        rem = src.get("reminder_minutes")
        return {
            "ok": True,
            "source": {
                "id": src.get("id", ""),
                "name": src.get("name", ""),
                "provider": src.get("provider", "ics"),
                "url": src.get("url", ""),
                "enabled": bool(src.get("enabled", True)),
                "reminder_minutes": list(rem) if isinstance(rem, list) else None,
            },
        }

    def calendar_add(self, url, name="", provider="", reminder_minutes=None):
        url = str(url or "").strip()
        if not url:
            return {"ok": False, "error": "Calendar URL cannot be empty"}
        from .collectors.calendar import make_source, parse_reminder_minutes
        try:
            rem = parse_reminder_minutes(reminder_minutes)
            if self.calendar:
                src = self.calendar.add_source(
                    url, name=name, provider=provider, reminder_minutes=rem
                )
                if src.get("enabled", True):
                    self.calendar.refresh_async(force=True)
            else:
                src = make_source(url, name=name, provider=provider, reminder_minutes=rem)
                with self.lock:
                    cal = self._calendar_cfg_mut()
                    cal["sources"].append(src)
                    self.cfg.save()
        except Exception as e:
            return {"ok": False, "error": str(e)}
        self._sync_calendar_view()
        return {"ok": True, "source": self._public_calendar_source(src)}

    def calendar_update(self, source_id, url, name="", provider="", reminder_minutes=None):
        url = str(url or "").strip()
        if not url:
            return {"ok": False, "error": "Calendar URL cannot be empty"}
        from .collectors.calendar import (
            PROVIDER_LABELS,
            _validate_url,
            detect_provider,
            parse_reminder_minutes,
        )
        from .common import clean_title
        try:
            norm_url = _validate_url(url)
            rem = parse_reminder_minutes(reminder_minutes)
            if self.calendar:
                src = self.calendar.update_source(
                    source_id,
                    url=norm_url,
                    name=name,
                    provider=provider,
                    reminder_minutes=rem,
                )
                if src is None:
                    return {"ok": False, "error": "not_found"}
                if src.get("enabled", True):
                    self.calendar.refresh_async(force=True)
            else:
                with self.lock:
                    cal = self._calendar_cfg_mut()
                    target = None
                    for s in cal["sources"]:
                        if s.get("id") == source_id:
                            target = s
                            break
                    if target is None:
                        return {"ok": False, "error": "not_found"}
                    target["url"] = norm_url
                    prov = (str(provider or "").strip() or detect_provider(norm_url)).lower()
                    target["provider"] = prov if prov in PROVIDER_LABELS else "ics"
                    raw_name = str(name or "").strip()
                    if not raw_name:
                        raw_name = PROVIDER_LABELS[target["provider"]]
                    target["name"] = clean_title(raw_name, 80)
                    if rem is None:
                        target.pop("reminder_minutes", None)
                    else:
                        target["reminder_minutes"] = rem
                    src = dict(target)
                    self.cfg.save()
        except Exception as e:
            return {"ok": False, "error": str(e)}
        self._sync_calendar_view()
        return {"ok": True, "source": self._public_calendar_source(src)}

    def calendar_remove(self, source_id):
        if self.calendar:
            ok = self.calendar.remove_source(source_id)
        else:
            with self.lock:
                cal = self._calendar_cfg_mut()
                kept = [s for s in cal["sources"] if s.get("id") != source_id]
                ok = len(kept) != len(cal["sources"])
                if ok:
                    cal["sources"] = kept
                    self.cfg.save()
        self._sync_calendar_view()
        return {"ok": bool(ok)}

    def calendar_toggle(self, source_id, enabled):
        flag = bool(enabled)
        if self.calendar:
            ok = self.calendar.set_source_enabled(source_id, flag)
            if ok and flag:
                self.calendar.refresh_async(force=True)
        else:
            with self.lock:
                cal = self._calendar_cfg_mut()
                ok = False
                for s in cal["sources"]:
                    if s.get("id") == source_id:
                        s["enabled"] = flag
                        ok = True
                        break
                if ok:
                    self.cfg.save()
        self._sync_calendar_view()
        return {"ok": bool(ok)}

    def calendar_refresh(self):
        if not self.calendar:
            self._sync_calendar_view()
            return {"ok": True}

        def _run():
            try:
                self.calendar.refresh(force=True)
                self._sync_calendar_view()
            except Exception:
                log.exception("calendar refresh failed")

        threading.Thread(target=_run, name="calendar-refresh", daemon=True).start()
        return {"ok": True}

    def calendar_reminders(self, minutes_list):
        if not isinstance(minutes_list, (list, tuple)):
            return {"ok": False, "error": "Reminder list must be a list of non-negative integers"}
        cleaned = []
        for item in minutes_list:
            if isinstance(item, bool) or not isinstance(item, int) or item < 0:
                return {"ok": False, "error": "Reminder minutes must be non-negative integers"}
            if item not in cleaned:
                cleaned.append(item)
        cleaned.sort(reverse=True)
        with self.lock:
            cal = self._calendar_cfg_mut()
            cal["reminder_minutes"] = cleaned
            self.cfg.save()
        self.push_config()
        return {"ok": True, "reminder_minutes": cleaned}

    # ---------- JS cagrilari ----------
    def js(self, code):
        if not (self.window and self.ready.is_set()):
            return None
        try:
            return self.window.evaluate_js(code)
        except Exception as e:
            log.warning("evaluate_js failed: %s", e)

    def push_config(self):
        max_w, max_h = self.limits()
        c = {"island_visible": bool(self.cfg.get("island_visible")), "lang": self.cfg.get("lang"),
             "maxW": max_w, "maxH": max_h, "draggable": self.can_drag(),
             "calendar_reminders": list((self.cfg.get("calendar") or {}).get("reminder_minutes", [15, 0]))}
        self.js(f"AR.config({json.dumps(c)})")

    def on_js_ready(self):
        log.info("JS hazir")
        if not self.native_ready.wait(10):
            log.error("Radar native window not ready")
            return
        self.ready.set()
        self.push_config()
        self.push_update()
        greeting = None
        if not self.demo and self.cfg.get("island_visible"):
            name = "" if self.cfg.get("privacy") else self.cfg.get("greeting_name", getpass.getuser())
            greeting = {"name": str(name).strip()[:32], "restarted": self.restarted}
        self.js(f"AR.start({json.dumps(greeting)})")
        if not self.demo and not getattr(self, "request_thread", None):
            self.request_thread = threading.Thread(target=self.requests.serve, name="permissions", daemon=True)
            self.request_thread.start()

    # ---------- tray eylemleri ----------
    def tray_toggle(self):
        if time.time() - self.last_focus_close < 0.45:   # tray tiklamasi paneli odak kaybiyla zaten kapatti
            return
        if self.hidden:
            self.wake()
        self.js("AR.toggle()")

    def toggle_island(self):
        self.cfg.toggle("island_visible")
        self.push_config()
        self.refresh_tray(menu=True)

    def toggle_mute(self):
        self.cfg.toggle("muted")
        self.refresh_tray(menu=True)

    def toggle_privacy(self):
        self.cfg.toggle("privacy")
        self.push_update(force=True)
        self.refresh_tray(menu=True)

    def toggle_autostart(self):
        on = not winutil.autostart_enabled()
        exe = sys.executable
        if exe.lower().endswith("python.exe"):
            exe = exe[:-10] + "pythonw.exe"
        launcher = Path(__file__).resolve().parent.parent / "run_radar.pyw"
        try:
            winutil.set_autostart(on, f'"{exe}" "{launcher}"')
        except OSError as e:
            log.error("autostart: %s", e)
        self.refresh_tray(menu=True)

    def quit(self):
        if self.quit_signal:
            self.quit_signal.set()
        log.info("cikis istendi")
        self.stop.set()
        try:
            if self.calendar:
                self.calendar.stop()
        except Exception:
            pass
        try:
            if self.quotas:
                self.quotas.stop()
        except Exception:
            pass
        # Finish any pending WinForms Invoke before disposing the native handle.
        self.motion.set()
        worker = getattr(self, 'placement_thread', None)
        if worker and worker is not threading.current_thread():
            worker.join(timeout=1)
        try:
            if self.icon:
                self.icon.stop()
        except Exception:
            pass
        try:
            if self.window:
                self.window.destroy()
        except Exception:
            pass

    def set_position(self, *, mode=None, monitor=None, toggle_lock=False):
        with self.lock:
            if mode in pos.MODES:
                self.cfg.set('position_mode', mode)
            if monitor is not None:
                self.cfg.set('monitor', monitor)
            if toggle_lock:
                self.cfg.toggle('position_locked')
            self.drag_origin = None
            self.refresh_displays()
            self.update_anchor(snap=monitor is not None)
            self.motion.set()
        log.info('konum: %s ekran=%s kilit=%s', self.mode(), self.monitor.id, self.cfg.get('position_locked'))
        self.push_config()
        self.refresh_tray(menu=True)

    def build_tray(self):
        import pystray
        from .tray import STR, make_icon
        S = lambda k: STR.get(self.cfg.get("lang"), STR["tr"])[k]
        def mode_item(mode):
            return pystray.MenuItem(lambda _: S(mode), lambda icon, item: self.set_position(mode=mode),
                                    checked=lambda _: self.mode() == mode, radio=True)

        def display_item(index, m):
            l, t, r, b = m.rect
            return pystray.MenuItem(lambda _: f'{index} · {r-l}×{b-t}' + (f' ({S("primary")})' if m.primary else ''),
                                    lambda icon, item: self.set_position(monitor=m.id),
                                    checked=lambda _: self.monitor.id == m.id, radio=True)

        position_menu = pystray.Menu(
            *(mode_item(mode) for mode in pos.MODES), pystray.Menu.SEPARATOR,
            pystray.MenuItem(lambda _: S('lock'), lambda icon, item: self.set_position(toggle_lock=True),
                             checked=lambda _: bool(self.cfg.get('position_locked')),
                             enabled=lambda _: self.mode() == 'manual'))
        display_menu = pystray.Menu(lambda: [display_item(i, m) for i, m in enumerate(self.displays, 1)])
        menu = pystray.Menu(
            pystray.MenuItem(lambda i: S("open"), lambda i, it: self.tray_toggle(), default=True, visible=False),
            pystray.MenuItem(lambda i: S("island_hide") if self.cfg.get("island_visible") else S("island_show"),
                             lambda i, it: self.toggle_island()),
            pystray.MenuItem(lambda i: S("mute"), lambda i, it: self.toggle_mute(),
                             checked=lambda it: bool(self.cfg.get("muted"))),
            pystray.MenuItem(lambda i: S("privacy"), lambda i, it: self.toggle_privacy(),
                             checked=lambda it: bool(self.cfg.get("privacy"))),
            pystray.MenuItem(lambda _: S("position"), position_menu),
            pystray.MenuItem(lambda _: S("screen"), display_menu),
            pystray.MenuItem(lambda i: S("autostart"), lambda i, it: self.toggle_autostart(),
                             checked=lambda it: winutil.autostart_enabled()),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem(lambda i: S("quit"), lambda i, it: self.quit()),
        )
        self.icon = pystray.Icon("agent-radar", make_icon("grey", 0), TITLE, menu)

    def refresh_tray(self, menu=False):
        if not self.icon:
            return
        try:
            if menu:
                self.icon.update_menu()
            snap = self.snapshot
            if snap:
                from .tray import STR, make_icon
                sm = snap["summary"]
                self.icon.icon = make_icon(sm["status"], sm["count"])
                S = STR.get(self.cfg.get("lang"), STR["tr"])
                bits = [f"{sm['working']} {S['work']}"] if sm["working"] else []
                bits += [f"{sm['waiting']} {S['wait']}"] if sm["waiting"] else []
                bits += [f"{sm['error']} {S['err']}"] if sm["error"] else []
                if sm.get("warnings"):
                    bits.append(f"{sm['warnings']} " + ("uyarı" if self.cfg.get("lang") == "tr" else "alerts"))
                self.icon.title = f"{TITLE}: " + (" · ".join(bits) or S["calm"])
        except Exception:
            log.exception("tray guncellenemedi")

    # ---------- veri dongusu ----------
    def collect(self):
        if self.demo:
            from .demo import demo_snapshot
            return demo_snapshot()
        from .snapshot import build_snapshot
        return build_snapshot(self.cfg, self.quotas, self.calendar)

    def push_update(self, force=False):
        snap = self.snapshot
        if not snap:
            return
        from .collectors.hermes import activity_label
        from .snapshot import apply_privacy, partition_tasks
        private = self.cfg.get("privacy")
        view = apply_privacy(snap) if private else snap
        groups = partition_tasks(view["tasks"], view["generated_at"])
        seen = set(self.cfg.get("read_items", []))
        tasks = []
        for section, group in groups.items():
            for task in group:
                row = dict(task, section=section, actions=navigation.actions(task, private))
                if token := receipt(task):
                    row.update(receipt=token, read=token in seen)
                for key in ("open_path", "output_file", "transcript"):
                    row.pop(key, None)
                if row["id"].startswith("hermes:"):
                    row["detail_tr"] = activity_label(row["detail"], "tr", row["state"])
                tasks.append(row)
        self.js(f"AR.update({json.dumps(dict(view, tasks=tasks))})")

    def request_hermes(self, task):
        def gone():
            return not any(t["id"] == task["id"] and t["state"] == "waiting"
                           for t in (self.snapshot or {}).get("tasks", []))

        if self.requests.unavailable() or gone():
            return
        review = navigation.hermes_permission(task, self.cfg.get("privacy"))
        if not review:
            return  # Clarifications and offline gateways stay in the original session.
        args = json.loads(review["text"])
        text = json.dumps({"session_id": task["id"], "tool_input": args})
        label = "Düzenleme" if self.cfg.get("lang") == "tr" else "Edit"
        if "command" in args:
            label = "Komut" if self.cfg.get("lang") == "tr" else "Command"
        always = [["", "permanent"]] if review.get("always") else None
        choice = self.requests.ask("Hermes", label, text, time.monotonic()+85, gone, always)
        if choice in ("allow", "deny", "always") and not gone():
            ok = navigation.hermes_permission(task, self.cfg.get("privacy"),
                                              "once" if choice == "allow" else choice, review["token"])
            if not ok:
                self.js("AR.notify(" + json.dumps(dict(kind="waiting", app="Hermes", count=1,
                        id=task["id"], title="Hermes’te kontrol et" if self.cfg.get("lang") == "tr"
                        else "Check in Hermes")) + ")")

    def loop(self):
        n = 0
        notices = events.Notifications()
        cal_notifier = events.CalendarNotifier()
        cal_pending = []
        while not self.stop.is_set():
            try:
                snap = self.collect()
                evs = events.diff(self.prev_tasks, snap["tasks"])
                self.prev_tasks = snap["tasks"]
                self.snapshot = snap
                self.push_update()
                self.refresh_tray()
                if not self.demo:
                    waiting = {e["id"] for e in evs if e["kind"] == "waiting"}
                    for task in snap["tasks"]:
                        if task["id"] in waiting and task["id"].startswith("hermes:"):
                            threading.Thread(target=self.request_hermes, args=(task,), daemon=True).start()
                note = notices.next(evs, snap["tasks"], time.monotonic())
                cal_note = cal_notifier.check(
                    snap.get("calendar", []),
                    snap["generated_at"],
                    (self.cfg.get("calendar") or {}).get("reminder_minutes", [15, 0]),
                )
                if cal_note:
                    cal_pending.append(cal_note)
                if self.demo and n == 2:
                    note = {"kind": "waiting", "count": 1, "title": "Ödeme sayfasındaki sepet hatasını düzelt", "app": "Claude Code", "model": ""}
                if note is None and cal_pending:
                    note = cal_pending.pop(0)
                if note and not self.cfg.get("muted"):
                    if self.cfg.get("privacy"):
                        note = dict(note, title="•••")
                    self.js(f"AR.notify({json.dumps(note)})")
                    log.info("bildirim: %s", note["kind"])
            except Exception:
                log.exception("dongu hatasi")
            n += 1
            self.stop.wait(POLL_SECONDS)

    def watch_focus(self):
        while not self.stop.wait(0.12):
            try:
                if self.js_state != "panel" or not self.hwnd:
                    continue
                fg = winutil.foreground_is(self.hwnd)
                if fg and winutil.esc_pressed():
                    self.last_focus_close = 0
                    self.js("AR.closePanel()")
                    continue
                if fg:
                    self.seen_fg = True
                elif not self.pinned and (self.seen_fg or time.time() - self.panel_opened > 2.0):
                    self.last_focus_close = time.time()
                    self.js("AR.closePanel()")
            except Exception:
                log.exception("odak izleme")

    # ---------- baslangic ----------
    def configure_native_window(self):
        from System import Action
        form = self.window.native

        def apply(*_):
            hwnd = form.Handle.ToInt64()
            style = winutil.set_toolwindow(hwnd)
            if hwnd != self.hwnd:
                # WinForms can recreate its HWND; the region belongs to the old handle.
                if self.region and not self.hidden:
                    w, h, diameter = self.region
                    winutil.round_region(hwnd, w, h, diameter / 2)
                self.hwnd = hwnd
                self.frame = None
                self.motion.set()
            log.info("pencere hwnd=%s visible=%s exstyle=0x%08x ShowInTaskbar=%s",
                     hwnd, form.Visible, style, form.ShowInTaskbar)

        def visible(*_):
            if form.Visible:
                apply()

        def closed(sender, args):
            reason = str(args.CloseReason)
            # Restart Manager also reports WindowsShutDown for an app update.
            # Only the explicit tray action or a user Alt+F4 stops supervision.
            alt_f4 = reason == "UserClosing" and all(
                winutil.user32.GetAsyncKeyState(key) & 0x8000 for key in (0x12, 0x73))
            if self.quit_signal and alt_f4:
                self.quit_signal.set()
            log.info("pencere kapandi: %s, alt_f4=%s", reason, alt_f4)
            self.stop.set()
            self.motion.set()

        def install():
            # Never paint the WinForms resize grip in the corner while the
            # window grows (the WebView2 child lags one frame behind).
            try:
                from System.Windows.Forms import SizeGripStyle
                form.SizeGripStyle = SizeGripStyle.Hide
            except Exception:
                log.exception("size grip")
            # Avoid changing ShowInTaskbar: it can recreate the HWND while
            # WebView2 is still initializing against that handle.
            form.HandleCreated += apply
            # A shutdown query can be cancelled without ever closing this form.
            form.FormClosed += closed
            form.VisibleChanged += visible
            apply()
            winutil.conceal_region(self.hwnd)

        form.Invoke(Action(install))

    def bootstrap(self):
        for _ in range(100):
            self.hwnd = winutil.find_window(TITLE, own=True)
            if self.hwnd:
                break
            time.sleep(0.1)
        log.info("pencere hwnd=%s dpi_scale=%.2f", self.hwnd, winutil.dpi_scale(self.hwnd))
        if self.hwnd:
            self.configure_native_window()
        with self.lock:
            self.refresh_displays()
        log.info('ekranlar: %s; konum: %s ekran=%s', self.displays, self.mode(), self.monitor.id)
        self.placement_thread = threading.Thread(target=self.animate, name='placement', daemon=True)
        self.placement_thread.start()
        self.native_ready.set()
        if not self.demo:
            from .collectors.calendar import CalendarStore
            from .collectors.quotas import QuotaStore
            self.quotas = QuotaStore(interval=self.cfg.get("quota_refresh_minutes", 10) * 60)
            self.quotas.start()
            self.calendar = CalendarStore(self.cfg)
            self.calendar.start()
        self.build_tray()
        threading.Thread(target=self.icon.run, name="tray", daemon=True).start()
        threading.Thread(target=self.loop, name="poll", daemon=True).start()
        threading.Thread(target=self.watch_focus, name="focus", daemon=True).start()
        log.info("tray + dongu baslatildi (demo=%s)", self.demo)


def run(demo=False, quit_signal=None, restarted=False):
    setup_logging()
    winutil.set_dpi_aware()
    mutex, already = winutil.single_instance("Local\\AgentRadarDemo" if demo else "Local\\AgentRadarSingleton")
    if already:
        if quit_signal:
            quit_signal.set()
        log.warning("baska bir Agent Radar zaten calisiyor; cikiliyor")
        return
    log.info("Agent Radar basliyor (demo=%s, python %s)", demo, sys.version.split()[0])
    import webview
    app = App(demo=demo)
    app.quit_signal = quit_signal
    app.restarted = restarted
    html = (Path(__file__).parent / "ui.html").read_text(encoding="utf-8")
    app.window = webview.create_window(
        TITLE, html=html, js_api=Api(app), width=60, height=60, frameless=True, easy_drag=False,
        transparent=False, on_top=True, shadow=False, hidden=True, resizable=False, min_size=(1, 1),
        focus=False, background_color="#000000")
    try:
        webview.start(app.bootstrap, gui="edgechromium", private_mode=False,
                      storage_path=str(APP_DIR / "webview"))
    except Exception:
        log.exception("webview coktu")
        raise
    finally:
        app.stop.set()
        log.info("Agent Radar kapandi")
