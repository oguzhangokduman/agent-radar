"""Standalone PermissionRequest hook. Only stdout of this specific invocation carries a decision."""
import json
import os
from pathlib import Path
import re
import sys
import time


def describe(request):
    if not isinstance(request, dict) or request.get("hook_event_name") != "PermissionRequest":
        return None
    tool, args = request.get("tool_name"), request.get("tool_input")
    if not isinstance(tool, str) or not re.fullmatch(r"[\w.:-]{1,150}", tool):
        return None
    if not isinstance(args, dict) or tool in ("AskUserQuestion", "ExitPlanMode"):
        return None
    data = {key: request[key] for key in ("cwd", "session_id", "turn_id", "tool_input") if key in request}
    text = json.dumps(data, ensure_ascii=False, indent=2)
    # Let the native prompt handle oversized requests and invisible direction changes.
    if len(text) > 32000 or re.search(r"[\u200b-\u200f\u202a-\u202e\u2066-\u2069]", text):
        return None
    return tool, text


def decision(choice):
    if choice not in ("allow", "deny"):
        return {}
    return {"hookSpecificOutput": {"hookEventName": "PermissionRequest", "decision": {"behavior": choice}}}


def prompt(source, tool, text):
    import tkinter as tk
    root = tk.Tk()
    root.title("Agent Radar  ·  " + source)
    root.configure(bg="#11161e")
    root.attributes("-topmost", True)
    root.minsize(400, 300)
    w, h = min(560, root.winfo_screenwidth()-50), min(455, root.winfo_screenheight()-100)
    root.geometry(f"{w}x{h}-24-80")
    result = None
    deadline = time.monotonic()+85

    def close(choice=None):
        nonlocal result
        if time.monotonic() < deadline:
            result = choice
        root.destroy()

    def label(value, color, size):
        return tk.Label(root, text=value, fg=color, bg="#11161e", font=("Segoe UI", size, "bold"),
                        anchor="w", wraplength=w-44, justify="left")

    label(source + "  ·  İzin isteği", "#ffbd60", 11).pack(fill="x", padx=18, pady=(14, 4))
    label(tool, "#f0f5ff", 14).pack(fill="x", padx=18)
    status = label("", "#afbed2", 9)
    status.pack(fill="x", padx=18, pady=(4, 8))
    bar = tk.Frame(root, bg="#11161e")
    bar.pack(side="bottom", fill="x", padx=16, pady=14)
    body = tk.Frame(root, bg="#090e15")
    body.pack(fill="both", expand=True, padx=16)
    scroll = tk.Scrollbar(body)
    scroll.pack(side="right", fill="y")
    view = tk.Text(body, wrap="char", font=("Consolas", 10), padx=10, pady=10, bg="#090e15",
                   fg="#dce7f6", relief="flat", yscrollcommand=scroll.set)
    scroll.configure(command=view.yview)
    view.pack(fill="both", expand=True)
    view.insert("1.0", text)
    view.configure(state="disabled")

    def button(title, color, callback, side):
        b = tk.Button(bar, text=title, command=callback, bg=color, fg="white", relief="flat",
                      padx=12, pady=7, cursor="hand2", font=("Segoe UI", 10, "bold"))
        b.pack(side=side, padx=3)
        return b

    def confirm():
        allow.configure(text="Onayı doğrula", state="disabled")
        root.after(500, lambda: allow.configure(state="normal", command=lambda: close("allow")))
        root.after(6000, lambda: allow.configure(text="Bir kez onayla", command=confirm))

    button("Uygulamada sor", "#293442", close, "left")
    allow = button("Bir kez onayla", "#14634d", confirm, "right")
    button("Reddet", "#822e40", lambda: close("deny"), "right")
    root.protocol("WM_DELETE_WINDOW", close)
    root.bind("<Escape>", lambda event: close())

    def tick():
        left = deadline-time.monotonic()
        if left <= 0:
            close()
            return
        status.configure(text=f"Yalnız bu işlem için  ·  {int(left)+1} sn sonra uygulamaya döner")
        root.after(500, tick)

    tick()
    root.mainloop()
    return result


def run():
    if len(sys.argv) != 2 or sys.argv[1] not in ("Codex", "Claude Code"):
        return {}
    config = Path(os.environ["APPDATA"]) / "agent-radar/config.json"
    if config.exists() and json.loads(config.read_text(encoding="utf-8")).get("privacy"):
        return {}
    spec = describe(json.loads(sys.stdin.buffer.read(512000)))
    return decision(prompt(sys.argv[1], *spec)) if spec else {}


if __name__ == "__main__":
    try:
        answer = run()
    except Exception:
        answer = {}
    print(json.dumps(answer))
