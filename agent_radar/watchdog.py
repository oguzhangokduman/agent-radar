"""Session-local supervisor for the Windows tray app. No scheduled task or service."""
from __future__ import annotations

import ctypes
import logging
import secrets
import subprocess
import sys
import time
from pathlib import Path

from . import winutil
from .config import APP_DIR

ROOT = Path(__file__).resolve().parent.parent


class QuitSignal:
    """Both processes hold the same event. It disappears when both have exited."""

    def __init__(self, name):
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.CreateEventW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_wchar_p]
        kernel.CreateEventW.restype = ctypes.c_void_p
        self.handle = ctypes.c_void_p(kernel.CreateEventW(None, True, False, name))
        if not self.handle:
            raise ctypes.WinError(ctypes.get_last_error())
        self.kernel = kernel

    def set(self):
        if not self.kernel.SetEvent(self.handle):
            raise ctypes.WinError(ctypes.get_last_error())

    def wait(self, seconds):
        result = self.kernel.WaitForSingleObject(self.handle, int(seconds * 1000))
        if result not in (0, 258):  # WAIT_OBJECT_0, WAIT_TIMEOUT
            raise ctypes.WinError(ctypes.get_last_error())
        return result == 0


def supervise(command, quit_signal, launch=subprocess.call):
    delay = 3
    restarted = False
    while not quit_signal.wait(0):
        started = time.monotonic()
        try:
            code = launch(command + (["--restarted"] if restarted else []), cwd=ROOT)
        except OSError as exc:
            code = str(exc)
        if quit_signal.wait(0):
            logging.info("Radar exit requested. Supervisor stopped.")
            return
        if time.monotonic() - started >= 120:
            delay = 3
        logging.warning("Unexpected Radar exit (%s). Restart in %s seconds.", code, delay)
        if quit_signal.wait(delay):
            return
        # An app update can briefly resemble logoff. Never start during a real
        # shutdown; if the session survives, resume when Windows clears the flag.
        while winutil.user32.GetSystemMetrics(0x2000):  # SM_SHUTTINGDOWN
            if quit_signal.wait(1):
                return
        delay = min(60, delay * 2)
        restarted = True


def run():
    mutex, already = winutil.single_instance(r"Local\AgentRadarSupervisor")
    if already:
        return
    APP_DIR.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(filename=APP_DIR / "watchdog.log", encoding="utf-8", level=logging.INFO,
                        format="%(asctime)s %(message)s")
    logging.info("Radar supervisor started.")
    name = "Local\\AgentRadarQuit-" + secrets.token_hex(16)
    signal = QuitSignal(name)
    supervise([sys.executable, "-E", "-m", "agent_radar", "--worker", name], signal)
