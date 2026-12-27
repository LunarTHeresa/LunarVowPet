"""Windows user-level Run-at-Startup registry helper & global Win32 hotkey filter."""

from __future__ import annotations

import ctypes
import pathlib
import sys
import winreg
from ctypes import wintypes
from typing import Callable, Optional

from PyQt6.QtCore import QAbstractNativeEventFilter

from core.paths import get_resource_root, is_frozen

RUN_REG_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_VALUE_NAME = "LunarVowDesktopPet"

WM_HOTKEY = 0x0312
MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_NOREPEAT = 0x4000
VK_L = 0x4C
VK_G = 0x47
VK_B = 0x42


def _launch_command() -> str:
    if is_frozen():
        return f'"{pathlib.Path(sys.executable).resolve()}"'
    py_exe = pathlib.Path(sys.executable)
    pyw = py_exe.with_name("pythonw.exe")
    runner = pyw if pyw.exists() else py_exe
    return f'"{runner}" "{get_resource_root() / "app.py"}"'


def is_autostart_enabled() -> bool:
    """Return True if HKCU Windows Run entry exists for LunarVowDesktopPet."""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_REG_PATH, 0, winreg.KEY_READ) as key:
            val, _ = winreg.QueryValueEx(key, RUN_VALUE_NAME)
            return bool(str(val).strip())
    except FileNotFoundError:
        return False
    except Exception:
        return False


def set_autostart_enabled(enabled: bool) -> bool:
    """Add or remove the zero-console user startup entry without admin privileges."""
    try:
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, RUN_REG_PATH, 0, winreg.KEY_SET_VALUE) as key:
            if enabled:
                winreg.SetValueEx(key, RUN_VALUE_NAME, 0, winreg.REG_SZ, _launch_command())
            else:
                try:
                    winreg.DeleteValue(key, RUN_VALUE_NAME)
                except FileNotFoundError:
                    pass
        return True
    except Exception:
        return False


class _MSG(ctypes.Structure):
    _fields_ = [
        ("hwnd", wintypes.HWND),
        ("message", wintypes.UINT),
        ("wParam", wintypes.WPARAM),
        ("lParam", wintypes.LPARAM),
        ("time", wintypes.DWORD),
        ("pt", wintypes.POINT),
    ]


class GlobalHotkeyFilter(QAbstractNativeEventFilter):
    """Low-overhead Win32 global hotkeys: Ctrl+Alt+L (show/hide), Ctrl+Alt+G (ghost lock), Ctrl+Alt+B (desk mode)."""

    ID_TOGGLE_VISIBLE = 1
    ID_TOGGLE_LOCK = 2
    ID_TOGGLE_DESK_MODE = 3

    def __init__(
        self,
        on_toggle_visible: Optional[Callable[[], None]] = None,
        on_toggle_lock: Optional[Callable[[], None]] = None,
        on_toggle_desk_mode: Optional[Callable[[], None]] = None,
    ) -> None:
        super().__init__()
        self._on_toggle_visible = on_toggle_visible
        self._on_toggle_lock = on_toggle_lock
        self._on_toggle_desk_mode = on_toggle_desk_mode
        self._registered_ids: list[int] = []

    def register(self) -> None:
        user32 = ctypes.windll.user32
        mods = MOD_CONTROL | MOD_ALT | MOD_NOREPEAT
        for hid, vk in (
            (self.ID_TOGGLE_VISIBLE, VK_L),
            (self.ID_TOGGLE_LOCK, VK_G),
            (self.ID_TOGGLE_DESK_MODE, VK_B),
        ):
            try:
                if user32.RegisterHotKey(None, hid, mods, vk):
                    self._registered_ids.append(hid)
            except Exception:
                pass

    def unregister(self) -> None:
        user32 = ctypes.windll.user32
        for hid in list(self._registered_ids):
            try:
                user32.UnregisterHotKey(None, hid)
            except Exception:
                pass
        self._registered_ids.clear()

    def nativeEventFilter(self, event_type, message):  # type: ignore[override]
        try:
            if bytes(event_type) == b"windows_generic_MSG" and message is not None:
                msg = _MSG.from_address(int(message))
                if msg.message == WM_HOTKEY:
                    hid = int(msg.wParam)
                    if hid == self.ID_TOGGLE_VISIBLE and self._on_toggle_visible:
                        self._on_toggle_visible()
                        return True, 0
                    if hid == self.ID_TOGGLE_LOCK and self._on_toggle_lock:
                        self._on_toggle_lock()
                        return True, 0
                    if hid == self.ID_TOGGLE_DESK_MODE and self._on_toggle_desk_mode:
                        self._on_toggle_desk_mode()
                        return True, 0
        except Exception:
            pass
        return False, 0
