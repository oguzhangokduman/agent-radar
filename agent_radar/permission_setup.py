"""Install/remove only Radar's PermissionRequest entries, preserving existing hooks."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

from .common import HOME, LOCALAPPDATA


def configure(path, source, script, enable):
    original = path.read_bytes() if path.exists() else None
    if not enable and original is None:
        return
    data = json.loads(original) if original is not None else {}
    hooks = data.setdefault("hooks", {})
    entries = hooks.get("PermissionRequest", [])
    if not isinstance(entries, list):
        raise ValueError("Unexpected PermissionRequest format")
    argv = [sys._base_executable, "-I", str(script), source]
    command = subprocess.list2cmdline(argv)
    hook = {"type": "command", "command": command, "timeout": 100}
    if source == "Codex":
        hook["commandWindows"] = command
    else:
        hook["command"] = command.replace("\\", "/")
    clean = [e for e in entries if not (len(e.get("hooks", [])) == 1 and
             str(script).replace("\\", "/") in e["hooks"][0].get("command", "").replace("\\", "/"))]
    if enable:
        clean.append({"hooks": [hook]})
    if clean == entries:
        return
    if clean:
        hooks["PermissionRequest"] = clean
    else:
        hooks.pop("PermissionRequest", None)
    path.parent.mkdir(parents=True, exist_ok=True)
    if original is not None:
        path.with_suffix(f".agent-radar-{time.time_ns()}.bak").write_bytes(original)
    tmp = path.with_suffix(f".{os.getpid()}.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2)+"\n", encoding="utf-8")
    if (path.read_bytes() if path.exists() else None) != original:
        tmp.unlink()
        raise RuntimeError("Settings changed during installation")
    tmp.replace(path)


def install(enable):
    script = LOCALAPPDATA / "agent-radar" / "permission_prompt.py"
    if enable:
        script.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(Path(__file__).with_name(script.name), script)
    configure(HOME / ".codex/hooks.json", "Codex", script, enable)
    configure(HOME / ".claude/settings.json", "Claude Code", script, enable)
