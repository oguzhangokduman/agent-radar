"""Ajanlarin takvim komutu. Cikti her zaman tek JSON nesnesidir."""
from __future__ import annotations

import argparse
import json
import re
import sys

from .calendar_write import CalendarError, CalendarWriter, ICloud, delete_credential, save_credential
from .collectors.calendar import CalendarStore, _unescape_ics
from .config import Config


def _published_name(cfg):
    store = CalendarStore(cfg)

    def name(source_id):
        raw = store._entries.get(source_id, {}).get("raw_ics") or ""
        m = re.search(r"^X-WR-CALNAME[^:\r\n]*:(.*)$", raw, re.M)
        return _unescape_ics(m.group(1).strip()) if m else ""
    return name


def login(cfg) -> dict:
    """Gizli giris penceresi; sifre komut satirina, gunluge veya ciktiya yazilmaz."""
    import tkinter as tk
    result = {"status": "closed"}
    root = tk.Tk()
    root.title("Agent Radar · iCloud Takvim")
    root.attributes("-topmost", True)
    root.resizable(False, False)
    box = tk.Frame(root, padx=22, pady=18)
    box.pack()
    tk.Label(box, justify="left", wraplength=380, text=(
        "Apple hesabının e-postasını ve account.apple.com > Oturum Açma ve Güvenlik > "
        "Uygulamaya Özel Parolalar bölümünde oluşturduğun parolayı gir.\n\n"
        "Normal Apple parolanı yazma. Bilgi yalnız bu bilgisayarda, "
        "Windows Kimlik Bilgileri Yöneticisi'nde saklanır.")).pack(anchor="w")
    tk.Label(box, text="Apple hesabı e-postası").pack(anchor="w", pady=(14, 2))
    user = tk.Entry(box, width=46)
    user.pack()
    tk.Label(box, text="Uygulamaya özel parola (xxxx-xxxx-xxxx-xxxx)").pack(anchor="w", pady=(10, 2))
    pw = tk.Entry(box, width=46, show="•")
    pw.pack()
    msg = tk.Label(box, text="", fg="#b00020", wraplength=380, justify="left")
    msg.pack(anchor="w", pady=(10, 4))

    def submit(_=None):
        u, p = user.get().strip(), pw.get().strip()
        if "@" not in u or not re.fullmatch(r"[A-Za-z]{4}(-?[A-Za-z]{4}){3}", p):
            msg.config(text="E-postayı ve 16 harfli uygulamaya özel parolayı kontrol et.")
            return
        btn.config(state="disabled")
        msg.config(text="Bağlanıyor…")
        root.update()
        try:
            client = ICloud(u, p)
            bound = CalendarWriter(cfg, client_factory=lambda: client,
                                   published_name=_published_name(cfg)).bind()
            save_credential(u, p)
            result.update(status="connected", targets=bound)
            root.destroy()
        except CalendarError as e:
            if e.code in ("ambiguous_calendar", "read_only", "no_source"):
                save_credential(u, p)     # giris dogru, yalniz takvim eslesmedi
                result.update(status="error", code=e.code, message=str(e), **e.extra)
                root.destroy()
                return
            msg.config(text="Apple bu bilgileri kabul etmedi." if e.code == "auth" else f"Bağlanamadı: {e}")
            btn.config(state="normal")

    btn = tk.Button(box, text="Bağlan", width=14, command=submit)
    btn.pack(anchor="e")
    root.bind("<Return>", submit)
    user.focus_force()
    root.mainloop()
    return result


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="radar_calendar", description="Write to calendars added to Agent Radar")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name, text in (("login", "connect iCloud (private window)"), ("logout", "forget the iCloud password"),
                       ("targets", "calendars and whether they are writable"), ("list", "upcoming events added by agents")):
        sub.add_parser(name, help=text)
    p = sub.add_parser("bind", help="choose the iCloud calendar by name")
    p.add_argument("--source", default="")
    p.add_argument("--calendar", required=True)
    p = sub.add_parser("add", help="preview; writes only with --confirm")
    p.add_argument("--source", required=True)
    p.add_argument("--title", required=True)
    p.add_argument("--start", required=True, help="YYYY-MM-DD or YYYY-MM-DDTHH:MM")
    p.add_argument("--location", default="")
    p.add_argument("--notes", default="", help="context shown in the event's notes")
    p.add_argument("--info", action="store_true", help="informational: 15 minutes, free, alert at start")
    p.add_argument("--origin", default="", help="local note about where it came from; not sent to the calendar")
    p.add_argument("--allow-same-title", action="store_true")
    q = sub.add_parser("update", help="preview; writes only with --confirm")
    q.add_argument("id")
    q.add_argument("--title")
    q.add_argument("--start")
    q.add_argument("--location")
    q.add_argument("--notes")
    c = sub.add_parser("cancel", help="preview; deletes only with --confirm")
    c.add_argument("id")
    for x in (p, q):
        x.add_argument("--minutes", type=int)
        x.add_argument("--days", type=int)
    for x in (p, q, c):
        x.add_argument("--confirm", default="", metavar="CODE",
                       help="code from the preview; only after the user approved it")
    r = sub.add_parser("reject", help="remember that the user declined it")
    r.add_argument("--title", required=True)
    r.add_argument("--start", required=True)
    a = vars(ap.parse_args(argv))
    cmd = a.pop("cmd")
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    cfg = Config()
    w = CalendarWriter(cfg, published_name=_published_name(cfg))
    try:
        if cmd == "login":
            out = login(cfg)
        elif cmd == "logout":
            out = {"status": "forgotten" if delete_credential() else "not_connected"}
        elif cmd == "targets":
            out = {"targets": w.targets()}
        elif cmd == "bind":
            out = {"status": "bound", "targets": w.bind(a["source"], a["calendar"])}
        elif cmd in ("update", "cancel"):
            out = getattr(w, cmd)(a.pop("id"), **a)
        else:
            out = getattr(w, cmd)(**a)
    except CalendarError as e:
        out = {"status": "error", "code": e.code, "message": str(e), **e.extra}
    print(json.dumps(out, ensure_ascii=False, indent=1))
    return 1 if out.get("status") in ("error", "closed") else 0
