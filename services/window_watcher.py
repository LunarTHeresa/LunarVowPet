"""Windows active foreground app, resource telemetry, idle timer, and Focus Guard."""

from __future__ import annotations

import ctypes
import datetime
import os
import time
from ctypes import wintypes
from typing import Dict, List, Optional, Tuple

import psutil
import win32gui
import win32process

from core.models import DesktopSnapshot, FocusState

GWL_EXSTYLE = -20
WS_EX_TOOLWINDOW = 0x00000080
DWMWA_CLOAKED = 14
_SHELL_CLASSES = ("progman", "workerw", "shell_traywnd", "shell_secondarytraywnd")
_SKIP_TITLES = ("program manager", "windows input experience")
_PID_NAME_CACHE: Dict[int, Tuple[float, str]] = {}
_PID_CACHE_TTL = 30.0


def _resolve_proc_name(pid: int) -> str:
    """Resolve process executable name with a short-lived bounded cache to avoid per-poll psutil overhead."""
    if not pid:
        return ""
    now = time.monotonic()
    cached = _PID_NAME_CACHE.get(pid)
    if cached is not None and (now - cached[0]) < _PID_CACHE_TTL:
        return cached[1]
    name = ""
    try:
        name = psutil.Process(pid).name()
    except Exception:
        name = ""
    if len(_PID_NAME_CACHE) >= 96:
        cutoff = now - _PID_CACHE_TTL
        stale = [k for k, (ts, _) in _PID_NAME_CACHE.items() if ts < cutoff]
        for k in stale:
            _PID_NAME_CACHE.pop(k, None)
        if len(_PID_NAME_CACHE) >= 96:
            _PID_NAME_CACHE.clear()
    _PID_NAME_CACHE[pid] = (now, name)
    return name


class _LASTINPUTINFO(ctypes.Structure):
    _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint)]


class _MONITORINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", ctypes.c_uint),
        ("rcMonitor", wintypes.RECT),
        ("rcWork", wintypes.RECT),
        ("dwFlags", ctypes.c_uint),
    ]


def is_foreground_fullscreen() -> bool:
    """Detect if the current foreground non-shell window covers its full monitor."""
    try:
        hwnd = win32gui.GetForegroundWindow()
        if not hwnd or not win32gui.IsWindowVisible(hwnd) or win32gui.IsIconic(hwnd):
            return False
        cls = (win32gui.GetClassName(hwnd) or "").lower()
        if cls in ("progman", "workerw", "shell_traywnd", "shell_secondarytraywnd"):
            return False
        title = win32gui.GetWindowText(hwnd) or ""
        if title == "Program Manager":
            return False
        l, t, r, b = win32gui.GetWindowRect(hwnd)
        mon = ctypes.windll.user32.MonitorFromWindow(wintypes.HWND(hwnd), 2)
        if not mon:
            return False
        mi = _MONITORINFO()
        mi.cbSize = ctypes.sizeof(_MONITORINFO)
        if not ctypes.windll.user32.GetMonitorInfoW(mon, ctypes.byref(mi)):
            return False
        mr = mi.rcMonitor
        if (mr.right - mr.left) < 640 or (mr.bottom - mr.top) < 480:
            return False
        return l <= mr.left + 2 and t <= mr.top + 2 and r >= mr.right - 2 and b >= mr.bottom - 2
    except Exception:
        return False


def get_last_input_tick() -> int:
    """Return raw Win32 LASTINPUTINFO.dwTime tick count for zero-syscall typing/idle gating."""
    info = _LASTINPUTINFO()
    info.cbSize = ctypes.sizeof(_LASTINPUTINFO)
    if ctypes.windll.user32.GetLastInputInfo(ctypes.byref(info)):
        return int(info.dwTime)
    return 0


def get_idle_seconds() -> float:
    """Measure keyboard/mouse idle duration using Win32 GetLastInputInfo."""
    info = _LASTINPUTINFO()
    info.cbSize = ctypes.sizeof(_LASTINPUTINFO)
    if ctypes.windll.user32.GetLastInputInfo(ctypes.byref(info)):
        millis = (ctypes.windll.kernel32.GetTickCount() - info.dwTime) & 0xFFFFFFFF
        return max(0.0, millis / 1000.0)
    return 0.0


def classify_window(proc_name: str, title: str) -> str:
    """Map foreground window process and title into a semantic activity category."""
    p = proc_name.lower()
    t = title.lower()

    if any(k in p for k in ("code.exe", "cursor.exe", "pycharm", "idea", "devenv", "windowsterminal", "pwsh", "cmd.exe", "antigravity")):
        return "code"
    if any(k in p for k in ("yuanshen", "genshin", "starrail", "bh3", "honkai", "steam", "valorant", "leagueoflegends", "minecraft")):
        return "game"
    if any(k in p for k in ("potplayer", "vlc", "mpv", "bilibili", "douyu", "huya")):
        return "video"
    if any(k in t for k in ("bilibili", "youtube", "twitch", "抖音", "番剧", "直播", "爱奇艺", "腾讯视频")):
        return "video"
    if any(k in p for k in ("qq.exe", "wechat", "weixin", "discord", "telegram")):
        return "chat"
    if any(k in t for k in ("github", "stackoverflow", "localhost", "python", "documentation", "docs")):
        return "code"
    if any(k in p for k in ("chrome", "msedge", "firefox", "brave")):
        return "browser"
    return "other"


def _is_dwm_cloaked(hwnd: int) -> bool:
    """Return True if a Windows 10/11 window is cloaked (hidden UWP/virtual-desktop frame)."""
    try:
        cloaked = ctypes.c_int(0)
        hr = ctypes.windll.dwmapi.DwmGetWindowAttribute(
            wintypes.HWND(hwnd),
            DWMWA_CLOAKED,
            ctypes.byref(cloaked),
            ctypes.sizeof(cloaked),
        )
        return hr == 0 and cloaked.value != 0
    except Exception:
        return False


def list_real_user_windows(
    exclude_pid: Optional[int] = None,
    max_count: int = 0,
) -> List[Tuple[int, str, str, Tuple[int, int, int, int]]]:
    """Enumerate visible non-iconic user windows in Z-order, skipping tool/cloaked/shell windows."""
    results: List[Tuple[int, str, str, Tuple[int, int, int, int]]] = []

    def _enum_cb(hwnd: int, _extra: object) -> bool:
        try:
            if not win32gui.IsWindowVisible(hwnd) or win32gui.IsIconic(hwnd):
                return True
            cls = (win32gui.GetClassName(hwnd) or "").lower()
            if cls in _SHELL_CLASSES:
                return True
            title = (win32gui.GetWindowText(hwnd) or "").strip()
            if not title or title.lower() in _SKIP_TITLES:
                return True
            ex_style = ctypes.windll.user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
            if ex_style & WS_EX_TOOLWINDOW:
                return True
            if _is_dwm_cloaked(hwnd):
                return True
            l, t, r, b = win32gui.GetWindowRect(hwnd)
            if (r - l) < 120 or (b - t) < 80:
                return True
            _, pid = win32process.GetWindowThreadProcessId(hwnd)
            if exclude_pid is not None and pid == exclude_pid:
                return True
            proc_name = _resolve_proc_name(pid)
            results.append((hwnd, proc_name, title, (l, t, r, b)))
            if max_count > 0 and len(results) >= max_count:
                return False
        except Exception:
            pass
        return True

    try:
        win32gui.EnumWindows(_enum_cb, None)
    except Exception:
        pass
    return results


def find_first_real_user_window(
    exclude_pid: Optional[int] = None,
) -> Optional[Tuple[int, str, str, Tuple[int, int, int, int]]]:
    """Return top-most visible non-cloaked user window without walking the whole desktop tree."""
    wins = list_real_user_windows(exclude_pid=exclude_pid, max_count=1)
    return wins[0] if wins else None


def capture_desktop_snapshot() -> DesktopSnapshot:
    """Sample current foreground app (falling back past Luna's own windows), resource stats, and time."""
    proc_name = ""
    title = ""
    my_pid = os.getpid()
    use_fallback = True
    try:
        hwnd = win32gui.GetForegroundWindow()
        if hwnd:
            fg_cls = (win32gui.GetClassName(hwnd) or "").lower()
            fg_title = (win32gui.GetWindowText(hwnd) or "").strip()
            _, pid = win32process.GetWindowThreadProcessId(hwnd)
            if pid != my_pid and fg_cls not in _SHELL_CLASSES and fg_title and fg_title.lower() not in _SKIP_TITLES:
                title = fg_title
                proc_name = _resolve_proc_name(pid)
                use_fallback = False
    except Exception:
        pass

    if use_fallback:
        top_win = find_first_real_user_window(exclude_pid=my_pid)
        if top_win is not None:
            _hwnd, proc_name, title, _rect = top_win

    cpu = float(psutil.cpu_percent(interval=None))
    ram = float(psutil.virtual_memory().percent)
    batt_pct: Optional[int] = None
    batt_plug: Optional[bool] = None
    try:
        batt = psutil.sensors_battery()
        if batt is not None:
            batt_pct = int(batt.percent)
            batt_plug = bool(batt.power_plugged)
    except Exception:
        pass

    now = datetime.datetime.now()
    return DesktopSnapshot(
        process=proc_name,
        title=title[:80],
        category=classify_window(proc_name, title),
        cpu_percent=round(cpu, 1),
        ram_percent=round(ram, 1),
        battery_percent=batt_pct,
        battery_plugged=batt_plug,
        idle_seconds=round(get_idle_seconds(), 1),
        hour=now.hour,
        is_christmas_eve=(now.month == 12 and now.day == 24),
    )


class WindowWatcher:
    """Debounced active-window and Pomodoro Focus Guard monitor."""

    def __init__(self) -> None:
        self._last_spy_ts = time.time() - 60.0
        self._last_focus_catch_ts = 0.0
        self._idle_announced = False
        self._focus_active = False
        self._focus_end_ts = 0.0
        self._focus_duration_min = 25

    def start_focus(self, duration_min: int = 25) -> FocusState:
        self._focus_duration_min = max(1, min(120, int(duration_min)))
        self._focus_active = True
        self._focus_end_ts = time.time() + self._focus_duration_min * 60
        return self.focus_state()

    def stop_focus(self) -> FocusState:
        self._focus_active = False
        self._focus_end_ts = 0.0
        return self.focus_state()

    def focus_state(self) -> FocusState:
        """Return current focus timer snapshot without mutating active completion state."""
        now = time.time()
        remaining = max(0, int(round(self._focus_end_ts - now))) if self._focus_active else 0
        completed = bool(self._focus_active and remaining == 0)
        return FocusState(
            active=self._focus_active,
            remaining_sec=remaining,
            duration_min=self._focus_duration_min,
            completed=completed,
        )

    def poll(self, spy_enabled: bool, spy_interval_sec: int) -> Tuple[DesktopSnapshot, FocusState, Optional[str]]:
        """Return (snapshot, focus_state, triggered_line_id)."""
        snap = capture_desktop_snapshot()
        now = time.time()

        if self._focus_active and now >= self._focus_end_ts:
            self._focus_active = False
            focus = FocusState(
                active=False,
                remaining_sec=0,
                duration_min=self._focus_duration_min,
                completed=True,
            )
            return snap, focus, "focus_done"

        focus = self.focus_state()

        if focus.active and snap.category in ("video", "game", "chat"):
            if now - self._last_focus_catch_ts >= 25.0:
                self._last_focus_catch_ts = now
                return snap, focus, "focus_catch"

        if snap.idle_seconds < 30.0:
            self._idle_announced = False
        elif snap.idle_seconds >= 180.0 and not self._idle_announced:
            self._idle_announced = True
            return snap, focus, "idle_sleepy"

        if spy_enabled and not is_foreground_fullscreen() and (now - self._last_spy_ts >= max(30, int(spy_interval_sec))):
            if snap.cpu_percent >= 85.0:
                self._last_spy_ts = now
                return snap, focus, "app_cpu"
            if snap.category == "video":
                self._last_spy_ts = now
                return snap, focus, "app_video"
            if snap.category == "game":
                self._last_spy_ts = now
                return snap, focus, "app_game"
            if snap.category == "code":
                self._last_spy_ts = now
                return snap, focus, "app_code"

        return snap, focus, None
