"""Windows yardimcilari (ctypes): calisma alani, DPI, pencere konumu, otomatik baslatma."""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import os
import sys

from .position import EDGES, Monitor, monitor_at

user32 = ctypes.windll.user32 if sys.platform == "win32" else None
kernel32 = ctypes.windll.kernel32 if sys.platform == "win32" else None

if user32:
    _H = ctypes.c_void_p
    user32.SetWindowPos.argtypes = [_H, _H, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_uint]
    user32.SetWindowPos.restype = wt.BOOL
    user32.ShowWindow.argtypes = [_H, ctypes.c_int]
    user32.FindWindowW.restype = _H
    user32.GetForegroundWindow.restype = _H
    user32.GetAncestor.argtypes = [_H, ctypes.c_uint]
    user32.GetAncestor.restype = _H
    user32.BringWindowToTop.argtypes = [_H]
    user32.SetForegroundWindow.argtypes = [_H]
    user32.GetWindowThreadProcessId.argtypes = [_H, ctypes.c_void_p]
    user32.GetDpiForWindow.argtypes = [_H]
    _user = ctypes.WinDLL("user32", use_last_error=True)
    _get_long = getattr(_user, "GetWindowLongPtrW", _user.GetWindowLongW)
    _set_long = getattr(_user, "SetWindowLongPtrW", _user.SetWindowLongW)
    _get_long.argtypes = [_H, ctypes.c_int]
    _get_long.restype = ctypes.c_ssize_t
    _set_long.argtypes = [_H, ctypes.c_int, ctypes.c_ssize_t]
    _set_long.restype = ctypes.c_ssize_t
    user32.GetMonitorInfoW.argtypes = [_H, ctypes.c_void_p]
    user32.GetWindowRect.argtypes = [_H, ctypes.POINTER(wt.RECT)]
    user32.IsWindowVisible.argtypes = [_H]
    user32.GetClassNameW.argtypes = [_H, wt.LPWSTR, ctypes.c_int]
    user32.SetWindowRgn.argtypes = [_H, _H, wt.BOOL]
    _monitor_cb = ctypes.WINFUNCTYPE(wt.BOOL, _H, _H, ctypes.POINTER(wt.RECT), wt.LPARAM)
    _window_cb = ctypes.WINFUNCTYPE(wt.BOOL, _H, wt.LPARAM)
    user32.EnumDisplayMonitors.argtypes = [_H, _H, _monitor_cb, wt.LPARAM]
    user32.EnumWindows.argtypes = [_window_cb, wt.LPARAM]
    shcore = ctypes.windll.shcore
    shcore.GetDpiForMonitor.argtypes = [_H, ctypes.c_int, ctypes.POINTER(wt.UINT), ctypes.POINTER(wt.UINT)]
    shell32 = ctypes.windll.shell32
    shell32.SHAppBarMessage.argtypes = [wt.DWORD, ctypes.c_void_p]
    shell32.SHAppBarMessage.restype = ctypes.c_size_t
    gdi32 = ctypes.windll.gdi32
    gdi32.CreateRoundRectRgn.argtypes = [ctypes.c_int] * 6
    gdi32.CreateRoundRectRgn.restype = _H
    gdi32.DeleteObject.argtypes = [_H]

SPI_GETWORKAREA = 48
SWP_NOACTIVATE, SWP_SHOWWINDOW, SWP_NOZORDER = 0x10, 0x40, 0x4
SWP_NOSIZE, SWP_NOMOVE, SWP_FRAMECHANGED = 0x1, 0x2, 0x20
SWP_NOCOPYBITS = 0x100  # do not drag the old rounded-corner pixels along while growing
HWND_TOPMOST = -1
SW_HIDE, SW_SHOWNA = 0, 8
GWL_EXSTYLE = -20
WS_EX_TOOLWINDOW, WS_EX_APPWINDOW, WS_EX_NOACTIVATE = 0x80, 0x40000, 0x08000000
MONITOR_DEFAULTTONEAREST = 2
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_NAME = "AgentRadar"


def set_dpi_aware():
    try:
        if user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)):  # per-monitor v2
            return
    except AttributeError:
        pass
    try:
        shcore.SetProcessDpiAwareness(2)
    except (AttributeError, OSError):
        user32.SetProcessDPIAware()


def primary_work_area():
    r = wt.RECT()
    user32.SystemParametersInfoW(SPI_GETWORKAREA, 0, ctypes.byref(r), 0)
    return (r.left, r.top, r.right, r.bottom)


class _MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", wt.DWORD), ("rcMonitor", wt.RECT), ("rcWork", wt.RECT), ("dwFlags", wt.DWORD)]


def work_area_at(x, y):
    """(x,y) noktasina en yakin monitorun calisma alani; olmazsa birincil."""
    try:
        hmon = user32.MonitorFromPoint(wt.POINT(int(x), int(y)), MONITOR_DEFAULTTONEAREST)
        mi = _MONITORINFO()
        mi.cbSize = ctypes.sizeof(mi)
        if hmon and user32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
            w = mi.rcWork
            return (w.left, w.top, w.right, w.bottom)
    except Exception:
        pass
    return primary_work_area()


def rect_tuple(r):
    return r.left, r.top, r.right, r.bottom


class _MONITORINFOEX(ctypes.Structure):
    _fields_ = _MONITORINFO._fields_ + [("device", wt.WCHAR * 32)]


def monitors():
    found = []

    @_monitor_cb
    def collect(handle, dc, rect, data):
        mi = _MONITORINFOEX(cbSize=ctypes.sizeof(_MONITORINFOEX))
        if user32.GetMonitorInfoW(handle, ctypes.byref(mi)):
            x, y = wt.UINT(96), wt.UINT(96)
            shcore.GetDpiForMonitor(handle, 0, ctypes.byref(x), ctypes.byref(y))
            found.append(Monitor(mi.device, rect_tuple(mi.rcMonitor), rect_tuple(mi.rcWork),
                                 bool(mi.dwFlags & 1), x.value / 96, handle))
        return True

    user32.EnumDisplayMonitors(None, None, collect, 0)
    return sorted(found, key=lambda m: (not m.primary, m.rect[:2], m.id))


class _APPBARDATA(ctypes.Structure):
    _fields_ = [("cbSize", wt.DWORD), ("hWnd", wt.HWND), ("callback", wt.UINT),
                ("edge", wt.UINT), ("rect", wt.RECT), ("lParam", wt.LPARAM)]


def window_rect(hwnd):
    r = wt.RECT()
    return rect_tuple(r) if hwnd and user32.GetWindowRect(hwnd, ctypes.byref(r)) else None


def taskbar_layout(displays):
    """Discover Shell taskbar HWND/edge per display; live polling uses GetWindowRect only."""
    def query(message, **fields):
        data = _APPBARDATA(cbSize=ctypes.sizeof(_APPBARDATA), **fields)
        return shell32.SHAppBarMessage(message, ctypes.byref(data)), data

    state, _ = query(4)  # ABM_GETSTATE
    auto_hide = bool(state & 1)
    has_pos, pos = query(5)  # ABM_GETTASKBARPOS (primary only)
    discovered = {}

    @_window_cb
    def collect(hwnd, data):
        name = ctypes.create_unicode_buffer(64)
        user32.GetClassNameW(hwnd, name, len(name))
        if name.value not in ('Shell_TrayWnd', 'Shell_SecondaryTrayWnd'):
            return True
        live = window_rect(hwnd)
        if not live:
            return True
        l, t, r, b = live
        primary = name.value == 'Shell_TrayWnd'
        # A hidden bar can mostly be outside its monitor (even inside its
        # neighbour). ABM_GETAUTOHIDEBAREX below takes precedence in that case.
        m = next((m for m in displays if m.primary), None) if primary else None
        if m is None:
            m = monitor_at(displays, ((l+r)//2, (t+b)//2))
        ml, mt, mr, mb = m.rect
        distances = (abs(l-ml)+abs(r-ml), abs(t-mt)+abs(b-mt),
                     abs(l-mr)+abs(r-mr), abs(t-mb)+abs(b-mb))
        edges = (0, 2) if b-t > r-l else (1, 3)
        edge = min(edges, key=distances.__getitem__)
        full = live
        if primary and has_pos and pos.edge < 4:
            edge, full = pos.edge, rect_tuple(pos.rect)
        discovered[m.id] = (hwnd, EDGES[edge], full, auto_hide)
        return True

    if displays:
        user32.EnumWindows(collect, 0)
    for m in displays:
        for i, edge in enumerate(EDGES):
            hwnd, _ = query(11, edge=i, rect=wt.RECT(*m.rect))  # ABM_GETAUTOHIDEBAREX
            if hwnd:
                live = window_rect(hwnd)
                if live:
                    full = rect_tuple(pos.rect) if m.primary and has_pos else live
                    discovered[m.id] = (hwnd, edge, full, True)
                break
    return discovered


def round_region(hwnd, w, h, radius):
    """Clip the actual HWND, including its WebView2 child and hit-test area."""
    d = max(2, min(w, h, round(radius * 2)))
    region = gdi32.CreateRoundRectRgn(0, 0, w+1, h+1, d, d)
    if region and user32.SetWindowRgn(hwnd, region, True):
        return  # Win32 owns this HRGN now
    if region:
        gdi32.DeleteObject(region)
    raise ctypes.WinError()


def conceal_region(hwnd):
    """Hide rounded-window backing pixels before its first real frame."""
    user32.ShowWindow(hwnd, SW_HIDE)
    round_region(hwnd, 1, 1, 1)


def find_window(title, own=False):
    if not own:
        return user32.FindWindowW(None, title)
    found = []
    user32.GetWindowTextW.argtypes = [_H, wt.LPWSTR, ctypes.c_int]

    @_window_cb
    def collect(hwnd, data):
        pid = wt.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value == os.getpid():
            text = ctypes.create_unicode_buffer(128)
            user32.GetWindowTextW(hwnd, text, len(text))
            if text.value == title:
                found.append(hwnd)
                return False
        return True

    user32.EnumWindows(collect, 0)
    return found[0] if found else None


def dpi_scale(hwnd=None):
    try:
        if hwnd:
            return user32.GetDpiForWindow(hwnd) / 96.0
        return user32.GetDpiForSystem() / 96.0
    except Exception:
        return 1.0


def cursor_pos():
    p = wt.POINT()
    user32.GetCursorPos(ctypes.byref(p))
    return p.x, p.y


def extended_style(hwnd):
    ctypes.set_last_error(0)
    style = _get_long(hwnd, GWL_EXSTYLE)
    if not style and ctypes.get_last_error():
        raise ctypes.WinError(ctypes.get_last_error())
    return style


def set_toolwindow(hwnd):
    ex = extended_style(hwnd)
    tool = (ex | WS_EX_TOOLWINDOW) & ~WS_EX_APPWINDOW
    if ex != tool:
        ctypes.set_last_error(0)
        old = _set_long(hwnd, GWL_EXSTYLE, tool)
        if not old and ctypes.get_last_error():
            raise ctypes.WinError(ctypes.get_last_error())
        flags = SWP_FRAMECHANGED | SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE
        if not user32.SetWindowPos(hwnd, None, 0, 0, 0, 0, flags):
            raise ctypes.WinError()
    return extended_style(hwnd)


def set_noactivate(hwnd, enabled: bool):
    """Panel acikken klavye girisi icin WS_EX_NOACTIVATE'i kaldir, adaya donunce geri ekle."""
    if not hwnd or not user32:
        return
    try:
        ex = extended_style(hwnd)
        want = (ex | WS_EX_NOACTIVATE) if enabled else (ex & ~WS_EX_NOACTIVATE)
        if ex != want:
            ctypes.set_last_error(0)
            _set_long(hwnd, GWL_EXSTYLE, want)
    except Exception:
        pass


def place(hwnd, left, top, w, h, show=True):
    flags = SWP_NOACTIVATE | SWP_NOCOPYBITS | (SWP_SHOWWINDOW if show else 0)
    user32.SetWindowPos(hwnd, ctypes.c_void_p(HWND_TOPMOST), int(left), int(top), int(w), int(h), flags)


def hide(hwnd):
    user32.ShowWindow(hwnd, SW_HIDE)


def foreground_is(hwnd):
    fg = user32.GetForegroundWindow()
    return bool(fg) and (fg == hwnd or user32.GetAncestor(fg, 2) == hwnd)


def activate(hwnd):
    """Ön plana al (AttachThreadInput numarasi: tray tiklamasindan sonra guvenilir)."""
    try:
        fg = user32.GetForegroundWindow()
        t1 = user32.GetWindowThreadProcessId(fg, None) if fg else 0
        t2 = kernel32.GetCurrentThreadId()
        if t1 and t1 != t2:
            user32.AttachThreadInput(t2, t1, True)
        user32.BringWindowToTop(hwnd)
        user32.SetForegroundWindow(hwnd)
        if t1 and t1 != t2:
            user32.AttachThreadInput(t2, t1, False)
    except Exception:
        pass


def esc_pressed():
    return bool(user32.GetAsyncKeyState(0x1B) & 0x8000)


def single_instance(name="Local\\AgentRadarSingleton"):
    h = kernel32.CreateMutexW(None, False, name)
    already = kernel32.GetLastError() == 183
    return h, already


# ---- otomatik baslatma (HKCU Run) ----
def autostart_enabled():
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            winreg.QueryValueEx(k, RUN_NAME)
            return True
    except OSError:
        return False


def set_autostart(enabled, command=None):
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
        if enabled:
            winreg.SetValueEx(k, RUN_NAME, 0, winreg.REG_SZ, command)
        else:
            try:
                winreg.DeleteValue(k, RUN_NAME)
            except OSError:
                pass
