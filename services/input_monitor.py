"""Privacy-safe Win32 keyboard zone & mouse monitor for Desk Mode (zero character logging)."""

from __future__ import annotations

import ctypes
import math
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Deque, Dict, Tuple

from services.window_watcher import get_last_input_tick

# Map standard Win32 VK codes strictly to (hand, col 0..9, row 0..3) on our 10x4 mini keyboard.
# Zero characters, strings, or keystroke sequences are ever stored or logged.
_VK_TO_SLOT: Dict[int, Tuple[str, int, int]] = {
    # Row 0 (number row)
    0xC0: ("left", 0, 0),   # ~
    0x31: ("left", 0, 0),   # 1
    0x32: ("left", 1, 0),   # 2
    0x33: ("left", 2, 0),   # 3
    0x34: ("left", 3, 0),   # 4
    0x35: ("left", 4, 0),   # 5
    0x36: ("right", 5, 0),  # 6
    0x37: ("right", 6, 0),  # 7
    0x38: ("right", 7, 0),  # 8
    0x39: ("right", 8, 0),  # 9
    0x30: ("right", 9, 0),  # 0
    0xBD: ("right", 9, 0),  # -
    0xBB: ("right", 9, 0),  # =
    0x08: ("right", 9, 0),  # Backspace
    # Row 1 (QWERTY)
    0x09: ("left", 0, 1),   # Tab
    0x51: ("left", 0, 1),   # Q
    0x57: ("left", 1, 1),   # W
    0x45: ("left", 2, 1),   # E
    0x52: ("left", 3, 1),   # R
    0x54: ("left", 4, 1),   # T
    0x59: ("right", 5, 1),  # Y
    0x55: ("right", 6, 1),  # U
    0x49: ("right", 7, 1),  # I
    0x4F: ("right", 8, 1),  # O
    0x50: ("right", 9, 1),  # P
    0xDB: ("right", 9, 1),  # [
    0xDD: ("right", 9, 1),  # ]
    # Row 2 (ASDF)
    0x14: ("left", 0, 2),   # CapsLock
    0x41: ("left", 0, 2),   # A
    0x53: ("left", 1, 2),   # S
    0x44: ("left", 2, 2),   # D
    0x46: ("left", 3, 2),   # F
    0x47: ("left", 4, 2),   # G
    0x48: ("right", 5, 2),  # H
    0x4A: ("right", 6, 2),  # J
    0x4B: ("right", 7, 2),  # K
    0x4C: ("right", 8, 2),  # L
    0xBA: ("right", 9, 2),  # ;
    0xDE: ("right", 9, 2),  # '
    0x0D: ("right", 9, 2),  # Enter
    # Row 3 (ZXCV + modifiers + space)
    0xA0: ("left", 0, 3),   # LShift
    0x10: ("left", 0, 3),   # Shift
    0x11: ("left", 0, 3),   # Ctrl
    0xA2: ("left", 0, 3),   # LCtrl
    0x5A: ("left", 1, 3),   # Z
    0x58: ("left", 2, 3),   # X
    0x43: ("left", 3, 3),   # C
    0x56: ("left", 3, 3),   # V
    0x42: ("left", 4, 3),   # B
    0x4E: ("right", 5, 3),  # N
    0x4D: ("right", 6, 3),  # M
    0xBC: ("right", 7, 3),  # ,
    0xBE: ("right", 7, 3),  # .
    0xBF: ("right", 8, 3),  # /
    0xA1: ("right", 9, 3),  # RShift
    0x25: ("right", 7, 3),  # Left Arrow
    0x28: ("right", 8, 3),  # Down Arrow
    0x26: ("right", 8, 2),  # Up Arrow
    0x27: ("right", 9, 3),  # Right Arrow
    0x20: ("center", 4, 3), # Space
    0x1B: ("left", 0, 0),   # Esc
}

_VK_LBUTTON = 0x01
_VK_RBUTTON = 0x02
_VK_MBUTTON = 0x04
_WATCHED_VKS = tuple(_VK_TO_SLOT.keys())


@dataclass
class DeskInputSnapshot:
    """Ephemeral zone-only input snapshot driving Bongo-Cat desk animations."""

    left_down: bool = False
    right_down: bool = False
    left_press_age: float = 9.0
    right_press_age: float = 9.0
    left_key_slot: Tuple[int, int] = (2, 2)
    right_key_slot: Tuple[int, int] = (7, 2)
    active_keys: Dict[Tuple[int, int], float] = field(default_factory=dict)
    mouse_nx: float = 0.5
    mouse_ny: float = 0.5
    lmb_down: bool = False
    rmb_down: bool = False
    mmb_down: bool = False
    lmb_glow: float = 0.0
    rmb_glow: float = 0.0
    mmb_glow: float = 0.0
    right_hand_mode: str = "mouse"
    hand_mouse_blend: float = 1.0
    apm: float = 0.0
    is_fast_typing: bool = False
    is_active: bool = False
    keys_delta: int = 0
    clicks_delta: int = 0


class DeskInputMonitor:
    """Lightweight privacy-safe zone monitor for synchronized desk-mode typing and mouse control."""

    def __init__(self) -> None:
        self._prev_down: Dict[int, bool] = {}
        self._prev_mouse_down: Tuple[bool, bool, bool] = (False, False, False)
        self._last_tick = -1
        self._last_cursor = (-99999.0, -99999.0)
        self._mouse_nx = 0.5
        self._mouse_ny = 0.5

        self._left_hold = False
        self._right_hold = False
        self._left_press_age = 9.0
        self._right_press_age = 9.0
        self._left_slot: Tuple[int, int] = (2, 2)
        self._right_slot: Tuple[int, int] = (7, 2)
        self._space_toggle = False
        self._active_keys: Dict[Tuple[int, int], float] = {}

        self._lmb_down = False
        self._rmb_down = False
        self._mmb_down = False
        self._lmb_glow = 0.0
        self._rmb_glow = 0.0
        self._mmb_glow = 0.0

        self._right_hand_mode = "mouse"
        self._hand_mouse_blend = 1.0
        self._action_times: Deque[float] = deque(maxlen=240)
        self._last_active_ts = -10.0

    def _record_action(self, now: float) -> None:
        self._action_times.append(now)
        self._last_active_ts = now

    def _prune_apm(self, now: float) -> float:
        cutoff = now - 10.0
        while self._action_times and self._action_times[0] < cutoff:
            self._action_times.popleft()
        return len(self._action_times) * 6.0

    def _trigger_key_zone(self, hand: str, col: int, row: int, now: float) -> None:
        slot = (max(0, min(9, int(col))), max(0, min(3, int(row))))
        self._active_keys[slot] = 1.0
        if hand == "center":
            use_right = (self._right_hand_mode == "keyboard") and self._space_toggle
            self._space_toggle = not self._space_toggle
            hand = "right" if use_right else "left"
            slot = (5, 3) if use_right else (4, 3)
            self._active_keys[slot] = 1.0

        if hand == "right":
            self._right_slot = slot
            self._right_press_age = 0.0
            if not (self._lmb_down or self._rmb_down):
                self._right_hand_mode = "keyboard"
        else:
            self._left_slot = slot
            self._left_press_age = 0.0
        self._record_action(now)

    def inject_key_event(self, hand: str, col: int = 2, row: int = 2, now: float | None = None) -> None:
        """Synthetic zone press for deterministic testing and visual QA rendering."""
        t = time.monotonic() if now is None else float(now)
        self._trigger_key_zone(hand, col, row, t)
        if hand == "right":
            self._right_hold = True
        else:
            self._left_hold = True

    def inject_mouse_event(
        self,
        nx: float,
        ny: float,
        lmb: bool = False,
        rmb: bool = False,
        mmb: bool = False,
        now: float | None = None,
    ) -> None:
        """Synthetic mouse move/click for deterministic testing and visual QA rendering."""
        t = time.monotonic() if now is None else float(now)
        self._mouse_nx = max(0.0, min(1.0, float(nx)))
        self._mouse_ny = max(0.0, min(1.0, float(ny)))
        self._right_hand_mode = "mouse"
        self._lmb_down = bool(lmb)
        self._rmb_down = bool(rmb)
        self._mmb_down = bool(mmb)
        if lmb:
            self._lmb_glow = 1.0
            self._record_action(t)
        if rmb:
            self._rmb_glow = 1.0
            self._record_action(t)
        if mmb:
            self._mmb_glow = 1.0
            self._record_action(t)
        self._last_active_ts = t

    def release_synthetic(self) -> None:
        self._left_hold = False
        self._right_hold = False
        self._lmb_down = False
        self._rmb_down = False
        self._mmb_down = False

    def build_snapshot(self, keys_delta: int = 0, clicks_delta: int = 0, now: float | None = None) -> DeskInputSnapshot:
        t = time.monotonic() if now is None else float(now)
        apm = self._prune_apm(t)
        is_active = (
            self._left_hold
            or self._right_hold
            or self._lmb_down
            or self._rmb_down
            or self._mmb_down
            or (t - self._last_active_ts) <= 0.45
            or bool(self._active_keys)
        )
        return DeskInputSnapshot(
            left_down=self._left_hold,
            right_down=self._right_hold,
            left_press_age=self._left_press_age,
            right_press_age=self._right_press_age,
            left_key_slot=self._left_slot,
            right_key_slot=self._right_slot,
            active_keys=dict(self._active_keys),
            mouse_nx=self._mouse_nx,
            mouse_ny=self._mouse_ny,
            lmb_down=self._lmb_down,
            rmb_down=self._rmb_down,
            mmb_down=self._mmb_down,
            lmb_glow=self._lmb_glow,
            rmb_glow=self._rmb_glow,
            mmb_glow=self._mmb_glow,
            right_hand_mode=self._right_hand_mode,
            hand_mouse_blend=self._hand_mouse_blend,
            apm=apm,
            is_fast_typing=(apm >= 140.0),
            is_active=is_active,
            keys_delta=keys_delta,
            clicks_delta=clicks_delta,
        )

    def poll(
        self,
        dt: float,
        cursor_x: float,
        cursor_y: float,
        screen_rect: Tuple[int, int, int, int],
    ) -> DeskInputSnapshot:
        """Poll Win32 input state without storing characters, returning zero-syscall fast path when idle."""
        dt = max(0.001, min(0.1, float(dt)))
        now = time.monotonic()
        keys_delta = 0
        clicks_delta = 0

        # Decay transient glows & press timers smoothly
        self._left_press_age = min(9.0, self._left_press_age + dt)
        self._right_press_age = min(9.0, self._right_press_age + dt)
        glow_decay = dt * 5.2
        if self._active_keys:
            next_keys: Dict[Tuple[int, int], float] = {}
            for slot, val in self._active_keys.items():
                nv = val - glow_decay
                if nv > 0.02:
                    next_keys[slot] = nv
            self._active_keys = next_keys
        self._lmb_glow = max(0.0, self._lmb_glow - dt * 5.5)
        self._rmb_glow = max(0.0, self._rmb_glow - dt * 5.5)
        self._mmb_glow = max(0.0, self._mmb_glow - dt * 5.5)

        # Mouse movement check
        sx, sy, sw, sh = screen_rect
        moved = math.hypot(cursor_x - self._last_cursor[0], cursor_y - self._last_cursor[1]) > 3.5
        if moved:
            self._last_cursor = (float(cursor_x), float(cursor_y))
            self._mouse_nx = max(0.0, min(1.0, (cursor_x - sx) / max(1.0, float(sw))))
            self._mouse_ny = max(0.0, min(1.0, (cursor_y - sy) / max(1.0, float(sh))))
            self._right_hand_mode = "mouse"
            self._last_active_ts = now

        # Fast-path idle skip when Win32 input tick hasn't advanced and nothing is held
        tick = get_last_input_tick()
        any_held = self._left_hold or self._right_hold or self._lmb_down or self._rmb_down or self._mmb_down
        if tick != self._last_tick or any_held or moved:
            self._last_tick = tick
            try:
                get_key = ctypes.windll.user32.GetAsyncKeyState
                # Mouse buttons
                m_states = (
                    int(get_key(_VK_LBUTTON)),
                    int(get_key(_VK_RBUTTON)),
                    int(get_key(_VK_MBUTTON)),
                )
                l_now = (m_states[0] & 0x8000) != 0
                r_now = (m_states[1] & 0x8000) != 0
                m_now = (m_states[2] & 0x8000) != 0
                pl, pr, pm = self._prev_mouse_down
                if (l_now and not pl) or ((m_states[0] & 0x0001) != 0 and not l_now):
                    self._lmb_glow = 1.0
                    self._right_hand_mode = "mouse"
                    clicks_delta += 1
                    self._record_action(now)
                if (r_now and not pr) or ((m_states[1] & 0x0001) != 0 and not r_now):
                    self._rmb_glow = 1.0
                    self._right_hand_mode = "mouse"
                    clicks_delta += 1
                    self._record_action(now)
                if (m_now and not pm) or ((m_states[2] & 0x0001) != 0 and not m_now):
                    self._mmb_glow = 1.0
                    self._right_hand_mode = "mouse"
                    clicks_delta += 1
                    self._record_action(now)
                self._prev_mouse_down = (l_now, r_now, m_now)
                self._lmb_down, self._rmb_down, self._mmb_down = l_now, r_now, m_now

                # Keyboard zones
                left_hold = False
                right_hold = False
                for vk in _WATCHED_VKS:
                    st = int(get_key(vk))
                    down = (st & 0x8000) != 0
                    edge = (st & 0x0001) != 0
                    prev = self._prev_down.get(vk, False)
                    hand, col, row = _VK_TO_SLOT[vk]
                    if (down and not prev) or (edge and not down):
                        self._trigger_key_zone(hand, col, row, now)
                        keys_delta += 1
                    if down:
                        if hand == "right":
                            right_hold = True
                        elif hand == "left":
                            left_hold = True
                        else:
                            left_hold = True
                        self._active_keys[(col, row)] = max(self._active_keys.get((col, row), 0.0), 0.85)
                    self._prev_down[vk] = down
                self._left_hold = left_hold
                self._right_hold = right_hold
            except Exception:
                pass

        # Smooth right-hand transition between keyboard and mouse
        target_blend = 1.0 if self._right_hand_mode == "mouse" else 0.0
        alpha = 1.0 - math.exp(-18.0 * dt)
        self._hand_mouse_blend += (target_blend - self._hand_mouse_blend) * alpha
        if abs(self._hand_mouse_blend - target_blend) < 0.005:
            self._hand_mouse_blend = target_blend

        return self.build_snapshot(keys_delta=keys_delta, clicks_delta=clicks_delta, now=now)
