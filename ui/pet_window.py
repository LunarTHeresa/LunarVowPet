"""Frameless transparent PyQt6 PetWindow with accessories, window-perch, edge-peek, and adaptive FPS."""

from __future__ import annotations

import ctypes
import math
import os
import random
import time
from collections import deque
from typing import TYPE_CHECKING, Callable, Deque, List, Optional, Sequence, Tuple

import win32gui
from PyQt6.QtCore import QPoint, QPointF, QRectF, Qt, QTimer
from PyQt6.QtGui import QColor, QCursor, QFont, QGuiApplication, QPainter, QPen, QPixmap, QRadialGradient
from PyQt6.QtWidgets import QWidget

from core.models import AccessoryId, FocusState, PerfMode, PetMood
from core.paths import RESOURCE_ROOT
from engine.accessories import paint_head_accessories
from engine.animator import PetAnimator
from engine.audio_engine import AudioEngine
from engine.rig_renderer import ChibiRigRenderer
from engine.sprite_bank import SpriteBank
from engine.vfx import VfxEngine
from services.audio_react_service import MusicReactSnapshot
from services.window_watcher import get_idle_seconds, get_last_input_tick, list_real_user_windows
from ui.theme import ACCENT_CRIMSON, ACCENT_GOLD, BG_DARK_TOP, TEXT_PRIMARY, disable_win11_dwm_frame, enforce_fixed_widget_size

if TYPE_CHECKING:
    from engine.desk_renderer import DeskModeRenderer
    from services.audio_react_service import AudioReactService
    from services.input_monitor import DeskInputMonitor, DeskInputSnapshot
    from ui.badminton_game import DesktopBadmintonSession
    from ui.ball_window import DesktopBallWindow, DesktopButterflyWindow, DesktopLaserWindow

GWL_EXSTYLE = -20
WS_EX_TRANSPARENT = 0x00000020
_KEY_SCAN_CODES = (0x20, 0x0D, *range(0x30, 0x5B))


class PetWindow(QWidget):
    """Hardware-blitted frameless transparent companion stage."""

    def __init__(
        self,
        sprites: SpriteBank,
        animator: PetAnimator,
        vfx: VfxEngine,
        audio: AudioEngine,
        on_headpat: Callable[[], None],
        on_poke: Callable[[int], None],
        on_drag_start: Callable[[], None],
        on_drag_end: Callable[[], None],
        on_right_click: Callable[[QPointF], None],
        on_open_bond: Callable[[], None],
        on_anchor_moved: Callable[[int, int], None],
        on_peek_return: Optional[Callable[[], None]] = None,
        on_perched: Optional[Callable[[], None]] = None,
        on_scale_changed: Optional[Callable[[float], None]] = None,
        on_toy_caught: Optional[Callable[[], None]] = None,
        on_double_click: Optional[Callable[[], None]] = None,
        on_edge_peeked: Optional[Callable[[], None]] = None,
        on_ball_juggled: Optional[Callable[[int], None]] = None,
        on_ball_dropped: Optional[Callable[[int], None]] = None,
        on_laser_pounced: Optional[Callable[[int], None]] = None,
        on_laser_stopped: Optional[Callable[[], None]] = None,
        on_badminton_stopped: Optional[Callable[[], None]] = None,
        on_desk_inputs_flush: Optional[Callable[[int, int], None]] = None,
    ) -> None:
        super().__init__(None)
        self._sprites = sprites
        self._animator = animator
        self._vfx = vfx
        self._audio = audio

        self._on_headpat = on_headpat
        self._on_poke = on_poke
        self._on_drag_start = on_drag_start
        self._on_drag_end = on_drag_end
        self._on_right_click = on_right_click
        self._on_open_bond = on_open_bond
        self._on_anchor_moved = on_anchor_moved
        self._on_peek_return = on_peek_return
        self._on_perched = on_perched
        self._on_scale_changed = on_scale_changed
        self._on_toy_caught = on_toy_caught
        self._on_double_click = on_double_click
        self._on_edge_peeked = on_edge_peeked
        self._on_ball_juggled = on_ball_juggled
        self._on_ball_dropped = on_ball_dropped
        self._on_laser_pounced = on_laser_pounced
        self._on_laser_stopped = on_laser_stopped
        self._on_badminton_stopped = on_badminton_stopped
        self._on_desk_inputs_flush = on_desk_inputs_flush

        self._pet_mode = "full"
        self._desk_renderer: Optional["DeskModeRenderer"] = None
        self._input_monitor: Optional["DeskInputMonitor"] = None
        self._audio_react: Optional["AudioReactService"] = None
        self._desk_show_counter = True
        self._desk_show_props = True
        self._desk_today_total = 0
        self._pending_desk_keys = 0
        self._pending_desk_clicks = 0
        self._last_desk_flush_ts = time.monotonic()
        self._last_desk_snap: Optional["DeskInputSnapshot"] = None
        self._music_snap = MusicReactSnapshot()
        self._last_music_emote_ts = 0.0
        self._last_fast_typing_ts = 0.0

        self._scale = 1.0
        self._target_w = 410
        self._target_h = 470
        self._rig = ChibiRigRenderer()
        self._perf_mode = PerfMode.AUTO
        self._fullscreen_throttled = False
        self._always_on_top = True
        self._patrol_enabled = False
        self._patrol_dir = -1
        self._patrol_next_ts = time.time() + 18.0
        self._patrol_until = 0.0
        self._patrol_vel_smooth = 0.0
        self._accessory = AccessoryId.NONE
        self._accessories: List[AccessoryId] = []
        self._facing_left = False
        self._gravity_enabled = True
        self._typing_react_enabled = True
        self._edge_peek_enabled = True
        self._window_perch_enabled = True
        self._perch_hwnd: Optional[int] = None
        self._perch_rel_x = 0.0
        self._perch_check_tick = 0
        self._cursor_zone = ""
        self._click_through_lock = False
        self._toy_mode = False
        self._toy_grace_until = 0.0
        self._edge_peek_grace_until = 0.0
        self._edge_peek_side = "right"
        self._edge_peek_geo = None
        self._butterfly: Optional["DesktopButterflyWindow"] = None
        self._ball: Optional["DesktopBallWindow"] = None
        self._laser: Optional["DesktopLaserWindow"] = None
        self._badminton: Optional["DesktopBadmintonSession"] = None
        self._laser_mode = False
        self._badminton_mode = False
        self._laser_pounce_count = 0
        self._laser_pounce_cooldown_until = 0.0
        self._weather_effect = "clear"
        self._fallback_umbrella_front: Optional[QPixmap] = None
        self._fallback_umbrella_back: Optional[QPixmap] = None
        self._fallback_umbrella_loaded = False
        self._ball_rally = 0
        self._ball_rest_handled = False
        self._last_dance_flip_ts = 0.0
        self._next_idle_action_ts = time.time() + random.uniform(22.0, 34.0)
        self._look_flip_at = 0.0
        self._talk_open_until = 0.0
        self._last_zzz_ts = 0.0

        self._bond_level = 1
        self._bond_title = "初遇月影"
        self._bond_xp = 20
        self._focus = FocusState()

        self._hovered = False
        self._hover_alpha = 0.0
        self._click_through = False
        self._drag_active = False
        self._drag_moved = False
        self._drag_press_global = QPointF()
        self._drag_last_global = QPointF()
        self._drag_last_ts = time.perf_counter()
        self._drag_vx = 0.0
        self._drag_vy = 0.0
        self._drag_samples: Deque[Tuple[float, float, float]] = deque(maxlen=12)
        self._physics_active = False
        self._physics_reason = ""
        self._throw_geo = None
        self._last_throw_trail_ts = 0.0
        self._vel_x = 0.0
        self._vel_y = 0.0
        self._bd_vx = 0.0
        self._bd_hop_y = 0.0
        self._bd_hop_vy = 0.0
        self._pos_fx = 0.0
        self._pos_fy = 0.0
        self._chase_moving = False
        self._drag_offset = QPointF()
        self._snap_target: Optional[tuple[int, int, int, int]] = None
        self._snap_preview_y: Optional[float] = None
        self._last_cursor_global = QPointF(-9999, -9999)
        self._last_hop_emote_ts = 0.0
        self._last_typing_emote_ts = 0.0
        self._poll_tick_idx = 0
        self._scale_hud_until = 0.0
        self._cached_geo = None
        self._cached_geo_ts = 0.0
        self._cached_geo_pos = (-99999, -99999)
        self._cached_idle_sec = 0.0
        self._cached_idle_ts = 0.0
        self._last_typing_input_tick = -1
        self._last_hit_test_pos = QPointF(-99999.0, -99999.0)
        self._last_hit_test_mood: Optional[PetMood] = None
        self._last_interactive = False

        self._shadow_stamp = QPixmap(128, 32)
        self._shadow_stamp.fill(Qt.GlobalColor.transparent)
        sp = QPainter(self._shadow_stamp)
        sp.setRenderHint(QPainter.RenderHint.Antialiasing)
        sp.translate(64.0, 16.0)
        sp.scale(1.0, 0.25)
        sgrad = QRadialGradient(0.0, 0.0, 62.0)
        sgrad.setColorAt(0.0, QColor(34, 12, 26, 255))
        sgrad.setColorAt(0.65, QColor(34, 12, 26, 115))
        sgrad.setColorAt(1.0, QColor(34, 12, 26, 0))
        sp.setPen(Qt.PenStyle.NoPen)
        sp.setBrush(sgrad)
        sp.drawEllipse(QPointF(0.0, 0.0), 62.0, 62.0)
        sp.end()
        self._shadow_src = QRectF(0.0, 0.0, 128.0, 32.0)
        self._font_scale_hud = QFont("Microsoft YaHei UI", 9, QFont.Weight.Bold)
        self._font_snap_hud = QFont("Microsoft YaHei UI", 8, QFont.Weight.Bold)
        self._font_pill_sm = QFont("Microsoft YaHei UI", 7, QFont.Weight.Bold)
        self._font_pill_md = QFont("Microsoft YaHei UI", 8, QFont.Weight.Bold)

        self._click_timer = QTimer(self)
        self._click_timer.setSingleShot(True)
        self._click_timer.setInterval(210)
        self._click_timer.timeout.connect(self._commit_single_poke)

        self._last_frame_ts = time.perf_counter()
        self._fps_counter = 0
        self._fps_window_ts = time.perf_counter()
        self.current_fps = 24

        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.NoDropShadowWindowHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setMouseTracking(True)

        self._apply_scale(1.0)
        self._place_initial()

        self._render_timer = QTimer(self)
        self._render_timer.setInterval(50)
        self._render_timer.timeout.connect(self._on_frame)
        self._render_timer.start()

        self._cursor_timer = QTimer(self)
        self._cursor_timer.setInterval(66)
        self._cursor_timer.timeout.connect(self._poll_cursor_and_hit_test)
        self._cursor_timer.start()

    def _apply_scale(self, scale: float) -> None:
        self._scale = max(0.50, min(2.00, float(scale)))
        self._cached_geo_ts = 0.0
        scr = QGuiApplication.screenAt(self.geometry().center()) or QGuiApplication.primaryScreen()
        dpr = float(scr.devicePixelRatio()) if scr is not None else 1.0
        self._rig.set_render_scale(self._scale, dpr)
        self._sprites.rebuild_cache(self._scale)
        if self._pet_mode == "desk":
            base_w, base_h = 400, 360
        else:
            base_w, base_h = 410, 470
        cw = int(round(base_w * self._scale))
        ch = int(round(base_h * self._scale))
        self._target_w = cw
        self._target_h = ch
        self.setFixedSize(cw, ch)
        enforce_fixed_widget_size(self, cw, ch)
        self._vfx.resize(cw, ch)
        self._vfx.set_scale(self._scale)
        self._emit_anchor()

    @property
    def pet_mode(self) -> str:
        return self._pet_mode

    @property
    def is_desk_mode(self) -> bool:
        return self._pet_mode == "desk"

    def _ensure_desk_renderer(self) -> "DeskModeRenderer":
        if self._desk_renderer is None:
            from engine.desk_renderer import DeskModeRenderer

            self._desk_renderer = DeskModeRenderer()
        return self._desk_renderer

    def set_input_monitor(self, monitor: Optional["DeskInputMonitor"]) -> None:
        self._input_monitor = monitor

    def set_audio_react(self, svc: Optional["AudioReactService"]) -> None:
        self._audio_react = svc
        if svc is None:
            self._music_snap = MusicReactSnapshot()
            self._animator.set_music_state(False, 0.0, 0.0)

    def set_desk_options(self, show_counter: bool, show_props: bool) -> None:
        self._desk_show_counter = bool(show_counter)
        self._desk_show_props = bool(show_props)
        self.update()

    def set_desk_today_total(self, total: int) -> None:
        self._desk_today_total = max(0, int(total))

    def flush_pending_desk_inputs(self) -> None:
        if (self._pending_desk_keys > 0 or self._pending_desk_clicks > 0) and self._on_desk_inputs_flush is not None:
            kd, cd = self._pending_desk_keys, self._pending_desk_clicks
            self._pending_desk_keys = 0
            self._pending_desk_clicks = 0
            self._last_desk_flush_ts = time.monotonic()
            self._on_desk_inputs_flush(kd, cd)

    def set_pet_mode(self, mode: str) -> None:
        clean = "desk" if str(mode or "").strip().lower() == "desk" else "full"
        if clean == self._pet_mode:
            return
        old_bottom = self.y() + self.height()
        old_cx = self.x() + self.width() / 2.0
        self._pet_mode = clean
        if clean == "desk":
            self._perch_hwnd = None
            self._physics_active = False
            self._physics_reason = ""
            self._animator.clear_special_states()
            self._ensure_desk_renderer()
        else:
            self.flush_pending_desk_inputs()
        self._last_hit_test_mood = None
        self._apply_scale(self._scale)
        self.move(int(old_cx - self.width() / 2.0), int(old_bottom - self.height()))
        self._clamp_to_screen()
        self._sync_pos_f()
        self._emit_anchor()
        self.update()

    def _sync_pos_f(self) -> None:
        self._pos_fx = float(self.x())
        self._pos_fy = float(self.y())

    def _move_f(self, x: float, y: float) -> None:
        self._pos_fx = float(x)
        self._pos_fy = float(y)
        ix = int(round(self._pos_fx))
        iy = int(round(self._pos_fy))
        if ix != self.x() or iy != self.y():
            self.move(ix, iy)

    def _perch_min_top_y(self, geo) -> int:
        sr = self._sprite_rect()
        return int(geo.top() + (sr.bottom() - 14.0 * self._scale) - (sr.top() + 52.0 * self._scale))

    def set_facing_left(self, left: bool) -> None:
        self._facing_left = bool(left)
        self.update()

    def set_gravity_enabled(self, enabled: bool) -> None:
        self._gravity_enabled = bool(enabled)

    def set_typing_react_enabled(self, enabled: bool) -> None:
        self._typing_react_enabled = bool(enabled)

    def set_edge_peek_enabled(self, enabled: bool) -> None:
        self._edge_peek_enabled = bool(enabled)

    def set_window_perch_enabled(self, enabled: bool) -> None:
        self._window_perch_enabled = bool(enabled)
        if not self._window_perch_enabled:
            self._perch_hwnd = None

    def set_click_through_lock(self, locked: bool) -> None:
        self._click_through_lock = bool(locked)
        if locked:
            self._hovered = False
            self._cursor_zone = ""
            self.unsetCursor()
            self._set_win32_click_through(True)
        else:
            self._set_win32_click_through(False)

    def set_butterfly_window(self, butterfly: Optional["DesktopButterflyWindow"]) -> None:
        self._butterfly = butterfly

    def set_laser_window(self, laser: Optional["DesktopLaserWindow"]) -> None:
        self._laser = laser

    def set_badminton_session(self, session: Optional["DesktopBadmintonSession"]) -> None:
        self._badminton = session

    @property
    def is_badminton_mode(self) -> bool:
        return self._badminton_mode

    def set_badminton_mode(self, enabled: bool) -> None:
        enabled_b = bool(enabled)
        if enabled_b == self._badminton_mode:
            return
        self._badminton_mode = enabled_b
        self._chase_moving = False
        self._bd_vx = 0.0
        self._bd_hop_y = 0.0
        self._bd_hop_vy = 0.0
        self._bd_anchor_pos = (-99999, -99999)
        self._bd_anchor_tick = 0
        if not enabled_b:
            self._animator.set_badminton_mode(False)
        else:
            # Flush any stale Win32 Esc edge bit before entering badminton
            try:
                ctypes.windll.user32.GetAsyncKeyState(0x1B)
            except Exception:
                pass
            if self._toy_mode:
                self.set_toy_mode(False)
            if self._laser_mode:
                self.set_laser_mode(False)
            if self.is_dancing:
                self.set_dance_mode(False)
            self._perch_hwnd = None
            self._animator.clear_special_states()
            self._vfx.clear_blood_moon()
            self._vfx.set_dance_mode(False)
            self._animator.set_badminton_mode(True)
            self._animator.set_mood(PetMood.HAPPY, hold_sec=3.5, force=True)
        self.update()

    @property
    def is_laser_mode(self) -> bool:
        return self._laser_mode

    def set_weather_effect(self, effect: str) -> None:
        clean = str(effect or "clear").strip().lower()
        self._weather_effect = clean
        self._animator.set_weather_effect(clean)
        self._vfx.set_weather_effect(clean)
        self.update()

    def set_night_ambient(self, active: bool) -> None:
        self._vfx.set_night_ambient(bool(active))

    def spawn_festival_celebration(self, emote: str = "🎉") -> None:
        sr = self._sprite_rect()
        self._vfx.spawn_festival_burst(sr.center().x(), sr.center().y(), emote=emote)

    def set_laser_mode(self, enabled: bool) -> None:
        enabled_b = bool(enabled)
        if enabled_b == self._laser_mode:
            return
        self._laser_mode = enabled_b
        self._chase_moving = False
        if not enabled_b:
            self._animator.set_laser_tilt(0.0)
            if self._laser is not None:
                self._laser.stop()
        else:
            if self._toy_mode:
                self.set_toy_mode(False)
            if self.is_dancing:
                self.set_dance_mode(False)
            self._perch_hwnd = None
            self._animator.clear_special_states()
            self._vfx.clear_blood_moon()
            self._vfx.set_dance_mode(False)
            self._laser_pounce_count = 0
            self._laser_pounce_cooldown_until = time.time() + 0.65
            self._animator.set_mood(PetMood.HAPPY, hold_sec=4.0, force=True)
            if self._laser is not None:
                self._laser.start()
        self.update()

    def set_toy_mode(self, enabled: bool) -> None:
        self._toy_mode = bool(enabled)
        self._chase_moving = False
        if not enabled:
            self._vfx.set_butterfly_toy(False)
            if self._butterfly is not None:
                self._butterfly.stop()
        else:
            if self.is_dancing:
                self.set_dance_mode(False)
            self._perch_hwnd = None
            self._animator.clear_special_states()
            self._vfx.clear_blood_moon()
            self._vfx.set_dance_mode(False)
            self._vfx.set_butterfly_toy(False)
            self._toy_grace_until = time.time() + 0.65
            self._animator.set_mood(PetMood.HAPPY, hold_sec=3.5, force=True)
            if self._butterfly is not None:
                self._butterfly.start()

    @property
    def is_toy_mode(self) -> bool:
        return self._toy_mode

    def set_ball_window(self, ball: Optional["DesktopBallWindow"]) -> None:
        self._ball = ball
        self._ball_rally = 0
        self._ball_rest_handled = False
        self._chase_moving = False

    def set_dance_mode(self, active: bool) -> None:
        self._perch_hwnd = None
        self._animator.set_dance_mode(active)
        self._vfx.set_dance_mode(active)
        self._last_dance_flip_ts = time.time()

    @property
    def is_dancing(self) -> bool:
        return self._animator.is_dancing

    def trigger_wave(self, duration_sec: float = 2.8) -> None:
        self._perch_hwnd = None
        self._vfx.clear_action_fx()
        self._next_idle_action_ts = time.time() + random.uniform(22.0, 34.0)
        self._animator.trigger_wave(duration_sec)
        self.spawn_emote("♪")

    def trigger_twirl(self, duration_sec: float = 1.5) -> None:
        self._perch_hwnd = None
        self._vfx.clear_action_fx()
        self._next_idle_action_ts = time.time() + random.uniform(22.0, 34.0)
        self._animator.trigger_twirl(duration_sec)
        self.spawn_emote("✨")

    def trigger_stretch(self, duration_sec: float = 2.6) -> None:
        self._perch_hwnd = None
        self._vfx.clear_action_fx()
        self._next_idle_action_ts = time.time() + random.uniform(22.0, 34.0)
        self._animator.trigger_stretch(duration_sec)
        self.spawn_emote("✨")

    def trigger_waltz(self, duration_sec: float = 6.5) -> None:
        self._perch_hwnd = None
        self._vfx.clear_action_fx()
        self._next_idle_action_ts = time.time() + random.uniform(22.0, 34.0)
        self._animator.trigger_waltz(duration_sec)
        sr = self._sprite_rect()
        self._vfx.trigger_waltz_petals(sr.center().x(), sr.center().y(), duration_sec)

    def trigger_hug_homu(self, duration_sec: float = 5.5) -> None:
        self._perch_hwnd = None
        self._vfx.clear_action_fx()
        self._next_idle_action_ts = time.time() + random.uniform(22.0, 34.0)
        self._animator.trigger_hug_homu(duration_sec)
        sr = self._sprite_rect()
        self._vfx.trigger_homu_crescent(sr.center().x(), sr.center().y(), duration_sec)

    def set_scale(self, scale: float) -> None:
        old_bottom = self.y() + self.height()
        old_cx = self.x() + self.width() / 2.0
        self._apply_scale(scale)
        self.move(int(old_cx - self.width() / 2.0), int(old_bottom - self.height()))
        self._clamp_to_screen()
        self._emit_anchor()

    def set_always_on_top(self, on_top: bool) -> None:
        if self._always_on_top == on_top:
            return
        self._always_on_top = on_top
        flags = (
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.Tool
            | Qt.WindowType.NoDropShadowWindowHint
        )
        if on_top:
            flags |= Qt.WindowType.WindowStaysOnTopHint
        was_visible = self.isVisible()
        self.setWindowFlags(flags)
        if was_visible:
            self.show()
            disable_win11_dwm_frame(self)

    def set_perf_mode(self, mode: PerfMode) -> None:
        self._perf_mode = mode
        self._vfx.set_perf_mode(mode)
        self._update_adaptive_interval()

    def set_fullscreen_throttled(self, throttled: bool) -> None:
        """Reduce idle render rate during fullscreen games/videos to keep overhead negligible."""
        b = bool(throttled)
        if b != self._fullscreen_throttled:
            self._fullscreen_throttled = b
            self._update_adaptive_interval()

    def _get_cached_geo(self):
        now = time.monotonic()
        pos = (self.x(), self.y())
        if self._cached_geo is None or pos != self._cached_geo_pos or (now - self._cached_geo_ts) >= 1.5:
            screen = QGuiApplication.screenAt(self.geometry().center()) or QGuiApplication.primaryScreen()
            self._cached_geo = screen.availableGeometry() if screen else None
            self._cached_geo_pos = pos
            self._cached_geo_ts = now
        return self._cached_geo

    def set_patrol_enabled(self, enabled: bool) -> None:
        enabled_b = bool(enabled)
        if enabled_b and not self._patrol_enabled:
            self._patrol_next_ts = time.time() + 1.0
            self._patrol_until = 0.0
        elif not enabled_b:
            self._patrol_until = 0.0
        self._patrol_enabled = enabled_b

    def set_accessories(self, accs: Sequence[AccessoryId]) -> None:
        cleaned: List[AccessoryId] = []
        seen = set()
        for a in accs:
            if a != AccessoryId.NONE and a not in seen:
                seen.add(a)
                cleaned.append(a)
        self._accessories = cleaned
        self._accessory = cleaned[0] if cleaned else AccessoryId.NONE
        self._animator.set_holding_homu(AccessoryId.HOMU_PLUSH in self._accessories)
        self.update()
        self._emit_anchor()

    def set_accessory(self, acc: AccessoryId) -> None:
        self.set_accessories([acc] if acc != AccessoryId.NONE else [])

    def set_hud_info(self, level: int, title: str, xp: int, focus: FocusState) -> None:
        self._bond_level = level
        self._bond_title = title
        self._bond_xp = xp
        self._focus = focus

    def _place_initial(self) -> None:
        screen = QGuiApplication.primaryScreen()
        if not screen:
            self.move(1200, 380)
            self._sync_pos_f()
            return
        geo = screen.availableGeometry()
        x = geo.right() - self.width() - 28
        y = geo.bottom() - self.height() - 4
        self.move(x, y)
        self._sync_pos_f()

    def summon_to_center(self) -> None:
        self._perch_hwnd = None
        self._animator.set_perching(False)
        self._animator.set_edge_peeking(False)
        screen = QGuiApplication.primaryScreen()
        if not screen:
            return
        geo = screen.availableGeometry()
        self.move(int(geo.center().x() - self.width() / 2), int(geo.center().y() - self.height() / 2))
        self._sync_pos_f()
        self._emit_anchor()
        self.show()
        self.raise_()

    def perch_on_foreground_window(self) -> bool:
        """Sit Luna cleanly on the title bar of a visible non-maximized user desktop window."""
        my_pid = os.getpid()
        chosen_rect = None
        prim = QGuiApplication.primaryScreen()
        for hwnd, _proc, _title, (l, t, r, b) in list_real_user_windows(exclude_pid=my_pid):
            scr = QGuiApplication.screenAt(QPoint((l + r) // 2, t)) or prim
            min_t = self._perch_min_top_y(scr.availableGeometry()) if scr else 160
            if (r - l) >= 360 and (b - t) >= 240 and t >= min_t:
                chosen_rect = (hwnd, l, t, r, b)
                break

        if chosen_rect is None:
            return False

        if self._toy_mode:
            self.set_toy_mode(False)
        if self.is_dancing:
            self.set_dance_mode(False)
        self._animator.set_edge_peeking(False)

        hwnd_p, l, t, r, _b = chosen_rect
        sr = self._sprite_rect()
        target_x = int(r - self.width() * 0.72)
        target_y = int(t - sr.bottom() + 14.0 * self._scale)
        self.move(target_x, target_y)
        self._clamp_to_screen()
        self._perch_hwnd = hwnd_p
        self._perch_rel_x = float(self.x() - l)
        self._animator.set_perching(True)
        self._vfx.spawn_emote("♪", sr.center().x() + 62.0 * self._scale, sr.top() + 62.0 * self._scale)
        self._emit_anchor()
        return True

    def trigger_edge_peek(self, side: Optional[str] = None) -> None:
        """Slide Luna cleanly to an outer screen edge and peek playfully without crossing mixed-DPI monitors."""
        screen = QGuiApplication.screenAt(self.geometry().center()) or QGuiApplication.primaryScreen()
        if not screen:
            return
        if self._toy_mode:
            self.set_toy_mode(False)
        if self.is_dancing:
            self.set_dance_mode(False)
        self._perch_hwnd = None
        self._vfx.clear_action_fx()
        self._next_idle_action_ts = time.time() + random.uniform(22.0, 34.0)
        geo = screen.availableGeometry()
        self._edge_peek_geo = geo
        if side is None:
            cy = int(geo.center().y())
            has_right_mon = QGuiApplication.screenAt(QPoint(geo.right() + 24, cy)) is not None
            has_left_mon = QGuiApplication.screenAt(QPoint(geo.left() - 24, cy)) is not None
            side = "right" if not has_right_mon else ("left" if not has_left_mon else "right")
        self._edge_peek_side = side
        self._edge_peek_grace_until = time.time() + 1.4
        sr = self._sprite_rect()
        if side == "left":
            self._facing_left = True
            target_x = int(geo.left() - self.width() * 0.56)
            emote_dx = 48.0 * self._scale
        else:
            self._facing_left = False
            target_x = int(geo.right() - self.width() * 0.44)
            emote_dx = -48.0 * self._scale
        self.move(target_x, int(geo.center().y() - self.height() * 0.35))
        self._sync_pos_f()
        self._animator.set_edge_peeking(True, side=side)
        self._vfx.spawn_emote("！？", sr.center().x() + emote_dx, sr.top() + 45.0 * self._scale, life=2.8)
        self._emit_anchor()

    def trigger_eat(self, snack_kind: str) -> None:
        self._vfx.clear_action_fx()
        self._next_idle_action_ts = time.time() + random.uniform(22.0, 34.0)
        self._animator.trigger_eat(3.2)
        sr = self._sprite_rect()
        front_dx = -16.0 if self._facing_left else 16.0
        self._vfx.spawn_snack(
            snack_kind,
            sr.center().x() + front_dx * self._scale,
            sr.bottom() - 142.0 * self._scale,
            life=3.2,
        )

    @staticmethod
    def _has_diff_dpi_neighbor(screen, probe_x: int, probe_y: int) -> bool:
        other = QGuiApplication.screenAt(QPoint(int(probe_x), int(probe_y)))
        if other is None or other == screen:
            return False
        return abs(other.devicePixelRatio() - screen.devicePixelRatio()) > 0.01

    def _walk_bounds(self, geo) -> tuple[int, int]:
        """Horizontal widget-X bounds so Luna's visual sprite reaches both screen edges cleanly."""
        sr = self._sprite_rect()
        min_x = int(geo.left() - sr.left() + 8)
        max_x = int(geo.right() - sr.right() - 8)
        scr = QGuiApplication.screenAt(geo.center()) or QGuiApplication.primaryScreen()
        if scr is not None:
            cy = int(geo.center().y())
            if self._has_diff_dpi_neighbor(scr, geo.left() - 24, cy):
                min_x = max(min_x, int(geo.left()))
            if self._has_diff_dpi_neighbor(scr, geo.right() + 24, cy):
                max_x = min(max_x, int(geo.right() - self.width()))
        if min_x > max_x:
            cx = int(geo.center().x() - self.width() / 2.0)
            return cx, cx
        return min_x, max_x

    def _clamp_to_screen(self) -> None:
        if self._animator.is_edge_peeking:
            return
        screen = QGuiApplication.screenAt(self.geometry().center()) or QGuiApplication.primaryScreen()
        if not screen:
            return
        geo = screen.availableGeometry()
        sr = self._sprite_rect()
        min_y = int(geo.top() - sr.top() - 52.0 * self._scale)
        max_y = int(geo.bottom() - self.height() + 8)
        cy = int(geo.center().y())
        left_pad = 0 if self._has_diff_dpi_neighbor(screen, geo.left() - 24, cy) else 24
        right_pad = 0 if self._has_diff_dpi_neighbor(screen, geo.right() + 24, cy) else 24
        x = max(geo.left() - left_pad, min(geo.right() - self.width() + right_pad, self.x()))
        y = max(min_y, min(max_y, self.y()))
        self.move(x, y)
        self._sync_pos_f()

    def _sprite_rect(self) -> QRectF:
        sw, sh = self._sprites.sprite_size()
        sx = (self.width() - sw) / 2.0
        sy = self.height() - sh - 34.0 * self._scale
        return QRectF(sx, sy, sw, sh)

    def _pill_rect(self) -> QRectF:
        pw = min(200.0, max(136.0, self.width() - 12.0))
        ph = 22.0 if self._scale < 0.72 else 24.0
        return QRectF((self.width() - pw) / 2.0, self.height() - ph - 6.0, pw, ph)

    def anchor_point_global(self) -> tuple[int, int]:
        if self._pet_mode == "desk":
            has_head = any(a not in (AccessoryId.NONE, AccessoryId.HOMU_PLUSH) for a in self._accessories)
            top_pad = 36.0 * self._scale if has_head else 62.0 * self._scale
            return int(self.x() + self.width() / 2), int(self.y() + top_pad)
        sr = self._sprite_rect()
        # Snug anchor just above Luna's real hair crown/halo (compensating 768x960 top transparent margin)
        has_head = any(a not in (AccessoryId.NONE, AccessoryId.HOMU_PLUSH) for a in self._accessories)
        top_pad = 34.0 * self._scale if has_head else 50.0 * self._scale
        return int(self.x() + self.width() / 2), int(self.y() + sr.top() + top_pad)

    def anchor_bottom_global(self) -> int:
        if self._pet_mode == "desk":
            return int(self.y() + self.height() - 12.0 * self._scale)
        sr = self._sprite_rect()
        return int(self.y() + sr.bottom())

    def _emit_anchor(self) -> None:
        cx, top_y = self.anchor_point_global()
        self._on_anchor_moved(cx, top_y)

    def _is_interactive_at(self, local_pt: QPointF) -> bool:
        if self._drag_active:
            return True
        if self._hover_alpha > 0.25 and self._pill_rect().contains(local_pt):
            return True
        if self._pet_mode == "desk":
            return self._ensure_desk_renderer().is_interactive_at(local_pt, self.width(), self.height())
        sr = self._sprite_rect()
        if sr.contains(local_pt):
            offsets = ((0.0, 0.0),)
            if self._hovered:
                offsets = ((0.0, 0.0), (6.0, 0.0), (-6.0, 0.0), (0.0, 6.0), (0.0, -6.0))
            for ox, oy in offsets:
                px = local_pt.x() + ox
                py = local_pt.y() + oy
                if sr.contains(QPointF(px, py)):
                    nx = (px - sr.left()) / max(1.0, sr.width())
                    if self._facing_left:
                        nx = 1.0 - nx
                    ny = (py - sr.top()) / max(1.0, sr.height())
                    if self._sprites.is_opaque_at(self._animator.mood, nx, ny):
                        return True
        return False

    def _find_snap_window_rect(self) -> Optional[tuple[int, int, int, int]]:
        """Find top-most visible user desktop window whose titlebar aligns with Luna's feet."""
        if not self._window_perch_enabled:
            return None
        sr = self._sprite_rect()
        feet_y = float(self.y()) + float(sr.bottom())
        center_x = float(self.x()) + float(sr.center().x())
        screen = QGuiApplication.screenAt(self.geometry().center()) or QGuiApplication.primaryScreen()
        min_t = self._perch_min_top_y(screen.availableGeometry()) if screen else 160
        for hwnd, _proc, _title, (l, t, r, b) in list_real_user_windows(exclude_pid=os.getpid()):
            if (r - l) >= 240 and (b - t) >= 120 and t >= min_t:
                if abs(feet_y - t) <= 34.0 and (l + 40.0) <= center_x <= (r - 40.0):
                    return (hwnd, l, t, r)
        return None

    def _set_win32_click_through(self, enable: bool) -> None:
        if enable == self._click_through:
            return
        self._click_through = enable
        try:
            hwnd = int(self.winId())
            ex_style = ctypes.windll.user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
            if enable:
                ctypes.windll.user32.SetWindowLongW(hwnd, GWL_EXSTYLE, ex_style | WS_EX_TRANSPARENT)
            else:
                ctypes.windll.user32.SetWindowLongW(hwnd, GWL_EXSTYLE, ex_style & ~WS_EX_TRANSPARENT)
        except Exception:
            pass

    def _poll_typing_rhythm(self) -> None:
        """Detect count-only typing rhythm via Win32 LSB bit (zero keystroke logging)."""
        if (
            self._pet_mode == "desk"
            or self._badminton_mode
            or not self._typing_react_enabled
            or self._drag_active
            or self._animator.locked_mood is not None
        ):
            return
        try:
            tick = get_last_input_tick()
            if tick == self._last_typing_input_tick:
                return
            self._last_typing_input_tick = tick
            get_key = ctypes.windll.user32.GetAsyncKeyState
            hits = 0
            for vk in _KEY_SCAN_CODES:
                if get_key(vk) & 0x0001:
                    hits += 1
            if hits > 0 and self._animator.mood != PetMood.SLEEPY:
                self._animator.trigger_typing_pulse()
                now = time.time()
                if now - self._last_typing_emote_ts >= 5.0:
                    self._last_typing_emote_ts = now
                    sr = self._sprite_rect()
                    self._vfx.spawn_emote("♪", sr.center().x() + 56.0 * self._scale, sr.top() + 58.0 * self._scale, life=1.4)
        except Exception:
            pass

    def _poll_cursor_and_hit_test(self) -> None:
        if not self.isVisible():
            return
        self._poll_tick_idx += 1
        if self._laser_mode or self._badminton_mode:
            try:
                if ctypes.windll.user32.GetAsyncKeyState(0x1B) & 0x0001:
                    if self._laser_mode:
                        self.set_laser_mode(False)
                        if self._on_laser_stopped:
                            self._on_laser_stopped()
                    if self._badminton_mode:
                        self.set_badminton_mode(False)
                        if self._badminton is not None:
                            self._badminton.stop()
                        if self._on_badminton_stopped:
                            self._on_badminton_stopped()
            except Exception:
                pass
        if self._poll_tick_idx % 3 == 0:
            self._poll_typing_rhythm()

        gpos = QPointF(QCursor.pos())
        if gpos != self._last_cursor_global:
            self._last_cursor_global = gpos
            head_gx = self.x() + self.width() / 2.0
            head_gy = self.y() + self.height() * 0.34
            rx = (gpos.x() - head_gx) / 380.0
            if self._facing_left:
                rx = -rx
            ry = (gpos.y() - head_gy) / 320.0
            self._animator.set_cursor_parallax(rx, ry)

        if self._click_through_lock:
            self._hovered = False
            self._set_win32_click_through(True)
            if self._cursor_timer.interval() != 110:
                self._cursor_timer.setInterval(110)
            return

        if self._badminton_mode:
            self._hovered = False
            self._set_win32_click_through(True)
            if self._cursor_timer.interval() != 50:
                self._cursor_timer.setInterval(50)
            return

        local = QPointF(gpos.x() - self.x(), gpos.y() - self.y())
        inside_box = 0 <= local.x() <= self.width() and 0 <= local.y() <= self.height()
        target_cursor_ms = 50 if (inside_box or self._drag_active or self._laser_mode) else 110
        if self._cursor_timer.interval() != target_cursor_ms:
            self._cursor_timer.setInterval(target_cursor_ms)

        zone = ""
        if inside_box:
            curr_mood = self._animator.mood
            if self._drag_active:
                interactive = True
            elif (
                local == self._last_hit_test_pos
                and curr_mood == self._last_hit_test_mood
                and not self._pill_rect().contains(local)
            ):
                interactive = self._last_interactive
            else:
                interactive = self._is_interactive_at(local)
                self._last_hit_test_pos = local
                self._last_hit_test_mood = curr_mood
                self._last_interactive = interactive
            self._hovered = interactive
            self._set_win32_click_through(not interactive)
            if interactive and self._animator.is_edge_peeking and time.time() >= self._edge_peek_grace_until:
                self._pop_out_from_edge()
            if self._drag_active:
                zone = "drag"
            elif interactive:
                if self._hover_alpha > 0.25 and self._pill_rect().contains(local):
                    zone = "pointer"
                else:
                    sr = self._sprite_rect()
                    ny = (local.y() - sr.top()) / max(1.0, sr.height())
                    zone = "pointer" if ny <= 0.52 else "body"
        else:
            self._hovered = False
            self._set_win32_click_through(False)

        if zone != self._cursor_zone:
            self._cursor_zone = zone
            if zone == "drag":
                self.setCursor(Qt.CursorShape.ClosedHandCursor)
            elif zone == "pointer":
                self.setCursor(Qt.CursorShape.PointingHandCursor)
            elif zone == "body":
                self.setCursor(Qt.CursorShape.OpenHandCursor)
            else:
                self.setCursor(Qt.CursorShape.ArrowCursor)

    def _pop_out_from_edge(self) -> None:
        geo = self._edge_peek_geo
        self._edge_peek_geo = None
        if geo is None:
            screen = QGuiApplication.screenAt(self.geometry().center()) or QGuiApplication.primaryScreen()
            geo = screen.availableGeometry() if screen else None
        if geo is not None:
            if self._edge_peek_side == "left":
                target_x = int(geo.left() + 36)
            else:
                target_x = int(geo.right() - self.width() - 36)
            self.move(target_x, int(geo.bottom() - self.height() - 4))
            self._sync_pos_f()
        self._animator.set_edge_peeking(False)
        sr = self._sprite_rect()
        self._vfx.spawn_emote("♥", sr.center().x() + 62.0 * self._scale, sr.top() + 62.0 * self._scale)
        self._emit_anchor()
        if self._on_peek_return:
            self._on_peek_return()

    def _update_adaptive_interval(self) -> None:
        if self._drag_active or self._physics_active or self._laser_mode or self._badminton_mode:
            if self._render_timer.interval() != 16:
                self._render_timer.setInterval(16)
            return
        now_m = time.monotonic()
        if (now_m - self._cached_idle_ts) >= 1.0:
            self._cached_idle_sec = get_idle_seconds()
            self._cached_idle_ts = now_m
        idle_sec = self._cached_idle_sec
        active = (
            self._hovered
            or self._toy_mode
            or self._laser_mode
            or self._badminton_mode
            or (self._ball is not None and self._ball.isVisible())
            or self._animator.is_active_motion
            or self._vfx.has_burst
            or self._audio.is_speaking
            or self._music_snap.active
            or bool(self._pet_mode == "desk" and self._last_desk_snap is not None and self._last_desk_snap.is_active)
        )
        if self._pet_mode == "desk" and self._last_desk_snap is not None and self._last_desk_snap.is_active:
            target_desk = 33 if self._perf_mode == PerfMode.ECO else 16
            if self._render_timer.interval() != target_desk:
                self._render_timer.setInterval(target_desk)
            return
        if self._perf_mode == PerfMode.ULTRA:
            target_ms = 16
        elif self._fullscreen_throttled and not active:
            target_ms = 500
        elif self._perf_mode == PerfMode.ECO:
            target_ms = 33 if active else (333 if idle_sec > 90 else 100)
        else:
            target_ms = 16 if active else (250 if idle_sec > 120 else 66)
        if self._render_timer.interval() != target_ms:
            self._render_timer.setInterval(target_ms)

    def _on_frame(self) -> None:
        if not self.isVisible():
            return
        now = time.perf_counter()
        dt = min(0.08, max(0.001, now - self._last_frame_ts))
        self._last_frame_ts = now

        self._fps_counter += 1
        if now - self._fps_window_ts >= 1.0:
            self.current_fps = max(1, int(round(self._fps_counter / (now - self._fps_window_ts))))
            self._fps_counter = 0
            self._fps_window_ts = now

        self._update_adaptive_interval()

        patrolling = False
        walk_speed = 1.0
        geo = self._get_cached_geo()

        # Poll WASAPI system music rhythm (works in both Full & Desk modes)
        if self._audio_react is not None:
            self._music_snap = self._audio_react.snapshot()
            self._animator.set_music_state(
                self._music_snap.active,
                self._music_snap.rms,
                self._music_snap.beat_pulse,
            )
            if (
                self._music_snap.active
                and self._music_snap.beat_pulse > 0.72
                and not self._drag_active
                and not self._badminton_mode
                and (time.monotonic() - self._last_music_emote_ts) >= 4.5
            ):
                self._last_music_emote_ts = time.monotonic()
                ex_m = self.width() * 0.5 + 70.0 * self._scale
                ey_m = (56.0 if self._pet_mode == "desk" else 130.0) * self._scale
                self._vfx.spawn_emote("♪", ex_m, ey_m, life=1.6)
        elif self._music_snap.active:
            self._music_snap = MusicReactSnapshot()
            self._animator.set_music_state(False, 0.0, 0.0)

        # Desk Mode branch: sync real-time keyboard/mouse zones cleanly and bypass wandering/physics
        if self._pet_mode == "desk":
            desk_r = self._ensure_desk_renderer()
            if self._input_monitor is not None:
                gp = QCursor.pos()
                scr_d = QGuiApplication.screenAt(gp) or QGuiApplication.primaryScreen()
                srect = scr_d.geometry() if scr_d else None
                rect_t = (srect.left(), srect.top(), srect.width(), srect.height()) if srect else (0, 0, 1920, 1080)
                snap_d = self._input_monitor.poll(dt, float(gp.x()), float(gp.y()), rect_t)
                self._last_desk_snap = snap_d
                desk_r.step(dt, snap_d)
                if snap_d.keys_delta or snap_d.clicks_delta:
                    self._pending_desk_keys += snap_d.keys_delta
                    self._pending_desk_clicks += snap_d.clicks_delta
                    self._desk_today_total += snap_d.keys_delta + snap_d.clicks_delta
                    if (self._pending_desk_keys + self._pending_desk_clicks) >= 100 or (
                        time.monotonic() - self._last_desk_flush_ts
                    ) >= 20.0:
                        self.flush_pending_desk_inputs()
                elif (self._pending_desk_keys or self._pending_desk_clicks) and (
                    time.monotonic() - self._last_desk_flush_ts
                ) >= 20.0:
                    self.flush_pending_desk_inputs()
                if snap_d.is_fast_typing and (time.monotonic() - self._last_fast_typing_ts) >= 8.0:
                    self._last_fast_typing_ts = time.monotonic()
                    if self._animator.locked_mood is None and not self._drag_active:
                        self._animator.set_mood(PetMood.CHEER, hold_sec=1.8, force=False)
                        self._vfx.spawn_emote("✨", self.width() * 0.5 + 78.0 * self._scale, 56.0 * self._scale, life=1.3)
            self._pose = self._animator.step(dt, voice_rms=self._audio.rms_level, patrol_active=False, walk_speed=1.0)
            self._vfx.step(dt, self.width() * 0.5, self.height() * 0.44)
            target_hover = 1.0 if (self._hovered or self._focus.active) else 0.0
            self._hover_alpha += (target_hover - self._hover_alpha) * min(1.0, dt * 8.0)
            self.update()
            return

        # Follow perched foreground window dynamically or gracefully dismount if minimized/closed
        if self._animator.is_perching and self._perch_hwnd is not None and not self._drag_active:
            self._perch_check_tick = (self._perch_check_tick + 1) % 4
            if self._perch_check_tick == 0:
                hwnd_p = self._perch_hwnd
                alive = False
                try:
                    alive = bool(win32gui.IsWindow(hwnd_p) and win32gui.IsWindowVisible(hwnd_p) and not win32gui.IsIconic(hwnd_p))
                except Exception:
                    alive = False
                if alive:
                    try:
                        l, t, r, _b = win32gui.GetWindowRect(hwnd_p)
                        min_t = self._perch_min_top_y(geo) if geo is not None else 160
                        if t < min_t:
                            alive = False
                        else:
                            sr_p = self._sprite_rect()
                            target_x = int(max(l - self.width() * 0.2, min(r - self.width() * 0.75, l + self._perch_rel_x)))
                            target_y = int(t - sr_p.bottom() + 14.0 * self._scale)
                            if abs(target_x - self.x()) > 1 or abs(target_y - self.y()) > 1:
                                self._move_f(float(target_x), float(target_y))
                                self._clamp_to_screen()
                                self._emit_anchor()
                    except Exception:
                        alive = False
                if not alive:
                    self._perch_hwnd = None
                    self._animator.set_perching(False)
                    sr_u = self._sprite_rect()
                    self._vfx.spawn_emote("！？", sr_u.center().x() + 56.0 * self._scale, sr_u.top() + 58.0 * self._scale)
                    if self._gravity_enabled:
                        self._vel_x = 0.0
                        self._vel_y = 60.0
                        self._physics_reason = "unperch"
                        self._physics_active = True

        if self._physics_active and (self._throw_geo is not None or geo is not None) and not self._drag_active:
            pgeo = self._throw_geo or geo
            sr_p = self._sprite_rect()
            is_throw = self._physics_reason == "throw"
            grav = 1120.0 if is_throw else 1650.0
            self._vel_y += grav * dt
            if is_throw:
                self._vel_x *= math.exp(-0.35 * dt)
            nx = self._pos_fx + self._vel_x * dt
            ny = self._pos_fy + self._vel_y * dt

            min_x_i, max_x_i = self._walk_bounds(pgeo)
            min_x = float(min_x_i)
            max_x = float(max_x_i)
            min_y = float(pgeo.top() - sr_p.top() + 8.0)
            floor_y = float(pgeo.bottom() - self.height() - 4)

            if nx <= min_x:
                nx = min_x
                if self._vel_x < 0:
                    self._vel_x = abs(self._vel_x) * 0.62
                    self._facing_left = False
                    if is_throw:
                        self._animator.bounce_impact(wall=True)
                        self._audio.play_swoosh()
                        self._vfx.spawn_bounce_burst(sr_p.center().x(), sr_p.center().y(), wall=True)
            elif nx >= max_x:
                nx = max_x
                if self._vel_x > 0:
                    self._vel_x = -abs(self._vel_x) * 0.62
                    self._facing_left = True
                    if is_throw:
                        self._animator.bounce_impact(wall=True)
                        self._audio.play_swoosh()
                        self._vfx.spawn_bounce_burst(sr_p.center().x(), sr_p.center().y(), wall=True)

            bounce_thresh = 210.0 if is_throw else 420.0
            if ny <= min_y:
                ny = min_y
                if self._vel_y < 0:
                    self._vel_y = abs(self._vel_y) * 0.45
                    if is_throw:
                        self._animator.bounce_impact(wall=True)
                        self._audio.play_swoosh()
                        self._vfx.spawn_bounce_burst(sr_p.center().x(), sr_p.top() + 36.0 * self._scale, wall=True)
            elif ny >= floor_y:
                ny = floor_y
                if abs(self._vel_y) > bounce_thresh:
                    self._vel_y = -abs(self._vel_y) * 0.44
                    self._vel_x *= 0.72
                    if is_throw:
                        self._animator.bounce_impact(wall=False)
                        self._audio.play_chime()
                        self._vfx.spawn_bounce_burst(sr_p.center().x(), sr_p.bottom() - 28.0 * self._scale, wall=False)
                else:
                    was_reason = self._physics_reason
                    self._vel_x = 0.0
                    self._vel_y = 0.0
                    self._physics_active = False
                    self._physics_reason = ""
                    self._throw_geo = None
                    if was_reason in ("throw", "unperch"):
                        self._audio.play_chime()
                    self._animator.land_impact()
                    self._vfx.spawn_emote("✨", sr_p.center().x() + 56.0 * self._scale, sr_p.top() + 58.0 * self._scale)
                    if was_reason == "throw":
                        self._on_drag_end()

            self._move_f(nx, ny)
            if self._physics_active and is_throw:
                self._animator.update_airborne_velocity(self._vel_x, self._vel_y)
                if now - self._last_throw_trail_ts >= 0.045:
                    self._last_throw_trail_ts = now
                    self._vfx.spawn_throw_trail(sr_p.center().x(), sr_p.center().y(), self._vel_x, self._vel_y)
            self._emit_anchor()

        elif self._toy_mode and geo is not None and not self._drag_active:
            self._look_flip_at = 0.0
            if self._butterfly is not None and self._butterfly.isVisible():
                bpos = self._butterfly.center_global()
                self._vfx.set_butterfly_toy(False)
            else:
                bpos = QPointF(QCursor.pos())
                self._vfx.set_butterfly_toy(True, bpos.x() - self.x(), bpos.y() - self.y())
            sr_t = self._sprite_rect()
            cx = float(self.x()) + sr_t.center().x()
            dx = bpos.x() - cx
            min_x, max_x = self._walk_bounds(geo)
            old_x = self.x()
            at_edge = (dx < 0 and old_x <= min_x + 1) or (dx > 0 and old_x >= max_x - 1)
            vert_ok = bpos.y() >= (self.y() + sr_t.top() - 75.0 * self._scale)
            caught = (
                time.time() >= self._toy_grace_until
                and vert_ok
                and (abs(dx) <= max(54.0 * self._scale, 42.0) or (at_edge and abs(dx) <= 120.0 * self._scale))
            )
            if caught:
                self.set_toy_mode(False)
                self._vel_x = 0.0
                self._vel_y = -430.0
                self._physics_reason = "hop"
                self._physics_active = True
                self._vfx.spawn_headpat_burst(sr_t.center().x(), sr_t.top() + 45.0 * self._scale)
                if self._on_toy_caught:
                    self._on_toy_caught()
            else:
                if abs(dx) > 12.0:
                    self._facing_left = dx < 0
                if at_edge or abs(dx) < 28.0:
                    self._chase_moving = False
                elif abs(dx) > 54.0:
                    self._chase_moving = True
                nx_f = self._pos_fx
                if self._chase_moving:
                    step_dir = 1.0 if dx > 0 else -1.0
                    nx_f = max(float(min_x), min(float(max_x), self._pos_fx + step_dir * min(abs(dx), dt * 210.0)))
                floor_y = float(geo.bottom() - self.height() - 4)
                dy_floor = floor_y - self._pos_fy
                ny_f = self._pos_fy + (math.copysign(min(abs(dy_floor), dt * 420.0), dy_floor) if abs(dy_floor) > 1.0 else 0.0)
                self._move_f(nx_f, ny_f)
                self._emit_anchor()
                patrolling = self._chase_moving and not at_edge
                walk_speed = 1.45

        elif self._laser_mode and geo is not None and not self._drag_active:
            self._look_flip_at = 0.0
            if self._laser is not None and self._laser.isVisible():
                lpos = self._laser.center_global()
                lspeed = self._laser.cursor_speed()
            else:
                lpos = QPointF(QCursor.pos())
                lspeed = 0.0
            sr_l = self._sprite_rect()
            cx_l = float(self.x()) + sr_l.center().x()
            head_cy_l = float(self.y()) + sr_l.top() + sr_l.height() * 0.28
            dx = lpos.x() - cx_l
            dy_head = lpos.y() - head_cy_l
            min_x, max_x = self._walk_bounds(geo)
            old_x = self.x()
            at_edge = (dx < 0 and old_x <= min_x + 1) or (dx > 0 and old_x >= max_x - 1)

            if abs(dx) > 10.0:
                self._facing_left = dx < 0

            # Cute curious head-tilt locked onto the crimson laser dot
            self._animator.set_laser_tilt(max(-13.0, min(13.0, dy_head * 0.045)))

            if at_edge or abs(dx) < 34.0:
                self._chase_moving = False
            elif abs(dx) > 62.0:
                self._chase_moving = True

            nx_f = self._pos_fx
            if self._chase_moving:
                step_dir = 1.0 if dx > 0 else -1.0
                nx_f = max(float(min_x), min(float(max_x), self._pos_fx + step_dir * min(abs(dx), dt * 290.0)))
            floor_y = float(geo.bottom() - self.height() - 4)
            dy_floor = floor_y - self._pos_fy
            ny_f = self._pos_fy + (math.copysign(min(abs(dy_floor), dt * 420.0), dy_floor) if abs(dy_floor) > 1.0 else 0.0)
            self._move_f(nx_f, ny_f)
            self._emit_anchor()
            patrolling = self._chase_moving and not at_edge
            walk_speed = 1.80

            now_l = time.time()
            vert_ok = lpos.y() >= (self.y() + sr_l.top() - 80.0 * self._scale)
            near_dot = abs(dx) <= max(62.0 * self._scale, 48.0) or (at_edge and abs(dx) <= 118.0 * self._scale)
            if near_dot and vert_ok and lspeed < 170.0 and now_l >= self._laser_pounce_cooldown_until:
                self._laser_pounce_cooldown_until = now_l + 2.2
                self._laser_pounce_count += 1
                self._vel_x = 0.0
                self._vel_y = -325.0
                self._physics_reason = "hop"
                self._physics_active = True
                self._animator.set_mood(PetMood.CHEER, hold_sec=1.6, force=True)
                self._vfx.spawn_headpat_burst(sr_l.center().x(), sr_l.top() + 52.0 * self._scale)
                self._vfx.spawn_emote("✨", sr_l.center().x() + 58.0 * self._scale, sr_l.top() + 54.0 * self._scale, life=1.4)
                if self._on_laser_pounced:
                    self._on_laser_pounced(self._laser_pounce_count)

        elif self._animator.is_dancing and not self._drag_active:
            self._look_flip_at = 0.0
            patrolling = False
            now_d = time.time()
            if geo is not None:
                min_x, max_x = self._walk_bounds(geo)
                sway_dx = math.sin(now_d * 3.35) * 32.0 * dt
                nx_f = max(float(min_x), min(float(max_x), self._pos_fx + sway_dx))
                self._move_f(nx_f, float(self.y()))
                self._emit_anchor()

        elif self._ball is not None and self._ball.isVisible() and geo is not None and not self._drag_active:
            self._look_flip_at = 0.0
            if self._animator.is_perching:
                self._perch_hwnd = None
                self._animator.set_perching(False)
            b_pt = self._ball.center_global()
            sr_b = self._sprite_rect()
            pet_cx = float(self.x()) + sr_b.center().x()
            dx = b_pt.x() - pet_cx
            if abs(dx) > 14.0:
                self._facing_left = dx < 0
            min_x, max_x = self._walk_bounds(geo)
            old_x = self.x()
            at_edge = (old_x <= min_x + 1 and dx < 0) or (old_x >= max_x - 1 and dx > 0)

            if self._animator.has_timed_action:
                self._chase_moving = False
            elif self._ball.is_dragging:
                if at_edge or abs(dx) < 56.0:
                    self._chase_moving = False
                elif abs(dx) > 96.0:
                    self._chase_moving = True
            else:
                if at_edge or abs(dx) < 22.0:
                    self._chase_moving = False
                elif abs(dx) > 48.0:
                    self._chase_moving = True

            chase_speed = 140.0 if self._ball.is_dragging else 285.0
            nx_f = self._pos_fx
            if self._chase_moving:
                nx_f = max(float(min_x), min(float(max_x), self._pos_fx + math.copysign(min(abs(dx), dt * chase_speed), dx)))
            floor_y = float(geo.bottom() - self.height() - 4)
            ny_f = self._pos_fy
            if not self._physics_active:
                dy_floor = floor_y - self._pos_fy
                ny_f = self._pos_fy + (math.copysign(min(abs(dy_floor), dt * 420.0), dy_floor) if abs(dy_floor) > 1.0 else 0.0)
            self._move_f(nx_f, ny_f)
            self._emit_anchor()
            patrolling = self._chase_moving and not at_edge
            walk_speed = 1.15 if self._ball.is_dragging else 1.55

            if self._ball.is_resting():
                if self._ball_rally > 0 and not self._ball_rest_handled:
                    self._ball_rest_handled = True
                    ended_rally = self._ball_rally
                    self._ball_rally = 0
                    if self._on_ball_dropped:
                        self._on_ball_dropped(ended_rally)
                if abs(dx) <= max(82.0 * self._scale, 66.0) or (at_edge and abs(dx) <= 135.0 * self._scale):
                    self._ball_rally = 0
                    self._ball_rest_handled = False
                    bias = (geo.center().x() - b_pt.x()) * 0.85
                    kick_vx = bias + random.choice((-1.0, 1.0)) * random.uniform(120.0, 240.0)
                    kick_vy = -random.uniform(550.0, 700.0)
                    self._ball.kick_by_pet(kick_vx, kick_vy)
                    self._animator.trigger_ball_kick(side=1 if dx >= 0 else -1)
                    self._animator.land_impact()
                    self._vfx.spawn_headpat_burst(sr_b.center().x(), sr_b.top() + 42.0 * self._scale)
                    self._vfx.spawn_emote("♪", sr_b.center().x() + 60.0 * self._scale, sr_b.top() + 50.0 * self._scale)
            else:
                self._ball_rest_handled = False
                top_y = self.y() + sr_b.top() + 56.0 * self._scale
                bot_y = self.y() + sr_b.bottom() + 14.0 * self._scale
                close_x = abs(dx) <= max(68.0 * self._scale, 52.0) or (at_edge and abs(dx) <= 115.0 * self._scale)
                if close_x and top_y <= b_pt.y() <= bot_y and self._ball.can_pet_hit():
                    self._ball_rally += 1
                    bias = (geo.center().x() - b_pt.x()) * 0.65
                    kick_vx = bias + random.uniform(-160.0, 160.0)
                    kick_vy = -random.uniform(560.0, 740.0)
                    self._ball.kick_by_pet(kick_vx, kick_vy)
                    self._animator.trigger_ball_kick(side=1 if dx >= 0 else -1)
                    self._animator._squash_vel = max(self._animator._squash_vel, 1.45)
                    self._vfx.spawn_headpat_burst(sr_b.center().x(), sr_b.top() + 38.0 * self._scale)
                    tag = f"★{self._ball_rally}" if self._ball_rally >= 3 else "♪"
                    self._vfx.spawn_emote(tag, sr_b.center().x() + 60.0 * self._scale, sr_b.top() + 50.0 * self._scale)
                    if self._on_ball_juggled:
                        self._on_ball_juggled(self._ball_rally)

        elif self._badminton_mode and self._badminton is not None and self._badminton.is_active and geo is not None and not self._drag_active:
            self._look_flip_at = 0.0
            if self._animator.is_perching:
                self._perch_hwnd = None
                self._animator.set_perching(False)
            sr_bd = self._sprite_rect()
            pet_cx = float(self.x()) + sr_bd.center().x()
            pet_cy = float(self.y()) + sr_bd.center().y()
            self._badminton.set_luna_pos(pet_cx, pet_cy)
            pet_top = float(self.y()) + sr_bd.top() + 36.0 * self._scale
            pet_bottom = float(self.y()) + sr_bd.bottom()
            min_x, max_x = self._walk_bounds(geo)
            luna_min_x = min(max_x, max(min_x, int(self._badminton.net_x + 48.0 * self._scale - sr_bd.center().x())))
            home_wx = max(float(luna_min_x), min(float(max_x), self._badminton.luna_home_x() - sr_bd.center().x()))
            if self._bd_hop_y < 0.0 or self._bd_hop_vy < 0.0:
                self._bd_hop_vy += 1100.0 * dt
                self._bd_hop_y += self._bd_hop_vy * dt
                if self._bd_hop_y >= 0.0:
                    self._bd_hop_y = 0.0
                    self._bd_hop_vy = 0.0
                    self._animator.land_impact()
            base_floor_y = float(geo.bottom() - self.height() - 4)
            floor_y = base_floor_y + self._bd_hop_y
            dy_floor = floor_y - self._pos_fy
            if self._bd_hop_y < 0.0:
                ny_f = floor_y
            else:
                ny_f = self._pos_fy + (math.copysign(min(abs(dy_floor), dt * 420.0), dy_floor) if abs(dy_floor) > 1.0 else 0.0)

            if self._badminton.needs_luna_serve():
                self._facing_left = True
                self._bd_vx = 0.0
                self._animator.trigger_badminton_swing(smash=False, duration_sec=0.34)
                self._badminton.serve_from_luna(pet_cx, pet_cy)
                self._vfx.spawn_emote("✨", sr_bd.center().x() + 58.0 * self._scale, sr_bd.top() + 52.0 * self._scale, life=1.3)
            elif self._badminton.state == "rally":
                spos = self._badminton.shuttle_pos()
                if abs(spos.x() - pet_cx) > 10.0:
                    self._facing_left = spos.x() < pet_cx

                accel = self._badminton.luna_accel() * dt
                if self._badminton.last_hitter == "player":
                    _, _, court_floor_y = self._badminton.court_bounds()
                    going_out = self._badminton.is_shuttle_going_out(court_floor_y)
                    if going_out:
                        dx_h = home_wx - self._pos_fx
                        desired_vx = 0.0 if abs(dx_h) < 18.0 else math.copysign(min(175.0, abs(dx_h) * 5.0), dx_h)
                    elif self._badminton.can_luna_react():
                        strike_y = float(geo.bottom()) - sr_bd.height() * 0.48
                        pred_x = self._badminton.predict_landing_x(strike_y) + self._badminton.luna_aim_error()
                        target_wx = max(float(luna_min_x), min(float(max_x), pred_x - sr_bd.center().x()))
                        dx_w = target_wx - self._pos_fx
                        if abs(dx_w) < 14.0:
                            desired_vx = 0.0
                        else:
                            spd_cap = min(self._badminton.luna_speed(), max(90.0, abs(dx_w) * 7.5))
                            desired_vx = math.copysign(spd_cap, dx_w)
                    else:
                        desired_vx = 0.0

                    delta_v = desired_vx - self._bd_vx
                    self._bd_vx = desired_vx if abs(delta_v) <= accel else (self._bd_vx + math.copysign(accel, delta_v))
                    self._chase_moving = abs(self._bd_vx) > 35.0
                    raw_nx = self._pos_fx + self._bd_vx * dt
                    nx_f = max(float(luna_min_x), min(float(max_x), raw_nx))
                    if (nx_f <= luna_min_x and self._bd_vx < 0.0) or (nx_f >= max_x and self._bd_vx > 0.0):
                        self._bd_vx = 0.0
                    self._move_f(nx_f, ny_f)
                    patrolling = self._chase_moving
                    walk_speed = 1.62

                    pet_cx = float(self.x()) + sr_bd.center().x()
                    close_x = abs(spos.x() - pet_cx) <= max(82.0 * self._scale, 68.0)
                    in_y = (pet_top - 44.0 * self._scale) <= spos.y() <= (pet_bottom + 14.0 * self._scale)
                    on_luna_half = spos.x() >= (self._badminton.net_x + 12.0)
                    if close_x and in_y and on_luna_half and not going_out and self._badminton.can_luna_hit():
                        is_smash = (
                            self._badminton.rally >= 3
                            and spos.y() < (pet_top + 105.0 * self._scale)
                            and random.random() < self._badminton.luna_smash_chance()
                        )
                        self._animator.trigger_badminton_swing(smash=is_smash, duration_sec=0.36)
                        if spos.y() < (pet_top + 65.0 * self._scale) and self._bd_hop_y == 0.0:
                            self._bd_hop_vy = -280.0
                        if self._badminton.hit_by_luna(pet_cx, float(self.y()) + sr_bd.center().y(), smash=is_smash):
                            self._vfx.spawn_headpat_burst(sr_bd.center().x(), sr_bd.top() + 48.0 * self._scale)
                            self._vfx.spawn_emote(
                                "⚡" if is_smash else "🏸",
                                sr_bd.center().x() + 58.0 * self._scale,
                                sr_bd.top() + 52.0 * self._scale,
                                life=1.35,
                            )
                else:
                    # Smoothly recover toward center of Luna's right half-court while watching left
                    self._facing_left = True
                    dx_h = home_wx - self._pos_fx
                    desired_vx = 0.0 if abs(dx_h) < 18.0 else math.copysign(min(175.0, abs(dx_h) * 5.0), dx_h)
                    delta_v = desired_vx - self._bd_vx
                    self._bd_vx = desired_vx if abs(delta_v) <= accel else (self._bd_vx + math.copysign(accel, delta_v))
                    self._chase_moving = abs(self._bd_vx) > 35.0
                    nx_f = max(float(luna_min_x), min(float(max_x), self._pos_fx + self._bd_vx * dt))
                    self._move_f(nx_f, ny_f)
                    patrolling = self._chase_moving
                    walk_speed = 1.10
            elif self._badminton.state in ("serve_pause", "player_serve"):
                self._facing_left = True
                accel = self._badminton.luna_accel() * dt
                dx_h = home_wx - self._pos_fx
                desired_vx = 0.0 if abs(dx_h) < 18.0 else math.copysign(min(175.0, abs(dx_h) * 5.0), dx_h)
                delta_v = desired_vx - self._bd_vx
                self._bd_vx = desired_vx if abs(delta_v) <= accel else (self._bd_vx + math.copysign(accel, delta_v))
                self._chase_moving = abs(self._bd_vx) > 35.0
                nx_f = max(float(luna_min_x), min(float(max_x), self._pos_fx + self._bd_vx * dt))
                self._move_f(nx_f, ny_f)
                patrolling = self._chase_moving
                walk_speed = 1.12
            else:
                self._facing_left = True
                self._chase_moving = False
                self._bd_vx = 0.0
                nx_f = max(float(luna_min_x), min(float(max_x), self._pos_fx))
                self._move_f(nx_f, ny_f)

            self._bd_anchor_tick += 1
            cur_ax, cur_ay = int(self.x()), int(self.y())
            if (
                abs(cur_ax - self._bd_anchor_pos[0]) >= 4
                or abs(cur_ay - self._bd_anchor_pos[1]) >= 4
                or self._bd_anchor_tick >= 4
            ):
                self._bd_anchor_pos = (cur_ax, cur_ay)
                self._bd_anchor_tick = 0
                self._emit_anchor()

        elif (
            self._patrol_enabled
            and not self._drag_active
            and not self._hovered
            and not self._laser_mode
            and not self._badminton_mode
            and not self._audio.is_speaking
            and not self._animator.is_perching
            and not self._animator.is_edge_peeking
            and not self._animator.has_timed_action
            and self._animator.mood != PetMood.SLEEPY
            and self._animator.locked_mood is None
        ):
            self._look_flip_at = 0.0
            now_p = time.time()
            if now_p >= self._patrol_next_ts and geo is not None:
                if self._patrol_until <= now_p:
                    self._patrol_until = now_p + random.uniform(4.0, 8.5)
                    if random.random() < 0.30:
                        self._patrol_dir = -self._patrol_dir
                if now_p < self._patrol_until:
                    floor_y = float(geo.bottom() - self.height() - 4)
                    dy_floor = floor_y - self._pos_fy
                    if dy_floor > 24.0:
                        ny_f = self._pos_fy + min(dy_floor, dt * 420.0)
                        self._move_f(self._pos_fx, ny_f)
                        self._emit_anchor()
                        patrolling = False
                    else:
                        patrolling = True
                        self._facing_left = self._patrol_dir < 0
                        min_x, max_x = self._walk_bounds(geo)
                        base_spd = 76.0 * max(0.75, min(1.3, self._scale))
                        stride_surge = 1.0 + 0.14 * math.sin(self._animator._walk_phase * 2.0 - 0.4)
                        target_vx = self._patrol_dir * base_spd * stride_surge
                        self._patrol_vel_smooth += (target_vx - self._patrol_vel_smooth) * (1.0 - math.exp(-14.0 * dt))
                        nx_f = self._pos_fx + self._patrol_vel_smooth * dt
                        walk_speed = 1.05
                        hit_edge = False
                        if nx_f <= min_x:
                            nx_f = float(min_x)
                            self._patrol_dir = 1
                            self._patrol_vel_smooth = 0.0
                            hit_edge = True
                        elif nx_f >= max_x:
                            nx_f = float(max_x)
                            self._patrol_dir = -1
                            self._patrol_vel_smooth = 0.0
                            hit_edge = True
                        ny_f = self._pos_fy + (math.copysign(min(abs(dy_floor), dt * 420.0), dy_floor) if abs(dy_floor) > 1.0 else 0.0)
                        self._move_f(nx_f, ny_f)
                        self._emit_anchor()
                        if time.time() - self._last_hop_emote_ts >= 7.0:
                            self._last_hop_emote_ts = time.time()
                            sr = self._sprite_rect()
                            self._vfx.spawn_emote("♪", sr.center().x() + 62.0 * self._scale, sr.top() + 62.0 * self._scale)
                        if hit_edge:
                            self._patrol_next_ts = now_p + random.uniform(10.0, 20.0)
                            self._patrol_until = 0.0
                else:
                    self._patrol_next_ts = now_p + random.uniform(10.0, 20.0)
                    self._patrol_until = 0.0

        if not patrolling:
            self._patrol_vel_smooth *= math.exp(-14.0 * dt)

        if self._drag_active or self._animator.is_edge_peeking:
            self._look_flip_at = 0.0

        if self._hovered and self._patrol_until > 0.0 and not self._drag_active and not self._animator.is_perching:
            now_h = time.time()
            self._patrol_until = 0.0
            self._patrol_next_ts = max(self._patrol_next_ts, now_h + 2.5)

        now_idle = time.time()
        if self._look_flip_at > 0.0 and now_idle >= self._look_flip_at and not self._drag_active:
            self._look_flip_at = 0.0
            self._facing_left = not self._facing_left

        if (
            not patrolling
            and not self._hovered
            and not self._drag_active
            and not self._physics_active
            and not self._toy_mode
            and not self._laser_mode
            and not self._badminton_mode
            and not (self._ball is not None and self._ball.isVisible())
            and not self._animator.is_dancing
            and not self._animator.is_perching
            and not self._animator.is_edge_peeking
            and not self._animator.is_blood_moon
            and not self._animator.is_eating
            and not self._animator.has_timed_action
            and not self._audio.is_speaking
            and self._animator.locked_mood is None
            and self._animator.mood != PetMood.SLEEPY
            and now_idle >= self._next_idle_action_ts
        ):
            self._next_idle_action_ts = now_idle + random.uniform(18.0, 32.0)
            sr_i = self._sprite_rect()
            ex_i = sr_i.center().x() + 58.0 * self._scale
            ey_i = sr_i.top() + 58.0 * self._scale
            act = random.choice(("wave", "twirl", "stretch", "waltz", "hug_homu", "hop_joy", "rest_sit", "look_around"))
            if act == "wave":
                self._animator.trigger_wave(2.8)
                self._vfx.spawn_emote("♪", ex_i, ey_i)
            elif act == "twirl":
                self._animator.trigger_twirl(1.5)
                self._vfx.spawn_emote("✨", ex_i, ey_i)
            elif act == "stretch":
                self._animator.trigger_stretch(2.6)
                self._vfx.spawn_emote("✨", ex_i, ey_i)
            elif act == "waltz":
                self.trigger_waltz(5.0)
            elif act == "hug_homu":
                self.trigger_hug_homu(4.5)
            elif act == "hop_joy":
                self._vel_x = 0.0
                self._vel_y = -320.0
                self._physics_reason = "idle_hop"
                self._physics_active = True
                self._animator.set_mood(PetMood.HAPPY, hold_sec=2.4)
                self._vfx.spawn_emote("♪", ex_i, ey_i)
            elif act == "look_around":
                self._facing_left = not self._facing_left
                self._look_flip_at = now_idle + 1.5
                self._vfx.spawn_emote("✨", ex_i, ey_i)
            else:
                self._animator.set_mood(PetMood.SIT, hold_sec=7.5)
                self._vfx.spawn_emote("♪", ex_i, ey_i)

        self._pose = self._animator.step(dt, voice_rms=self._audio.rms_level, patrol_active=patrolling, walk_speed=walk_speed)
        if self._animator.mood == PetMood.SLEEPY and not self._drag_active:
            now_wall = time.time()
            if now_wall - self._last_zzz_ts >= 4.5:
                self._last_zzz_ts = now_wall
                sr_z = self._sprite_rect()
                self._vfx.spawn_emote("Zzz", sr_z.center().x() + 58.0 * self._scale, sr_z.top() + 56.0 * self._scale, life=2.6)
        sr = self._sprite_rect()
        self._vfx.step(dt, sr.center().x(), sr.center().y())

        target_hover = 1.0 if (self._hovered or self._focus.active) else 0.0
        self._hover_alpha += (target_hover - self._hover_alpha) * min(1.0, dt * 8.0)

        self.update()

    def wheelEvent(self, event) -> None:  # type: ignore[override]
        delta = event.angleDelta().y()
        if delta == 0:
            return
        step = 0.05 if delta > 0 else -0.05
        new_scale = round(max(0.50, min(2.00, self._scale + step)), 2)
        if abs(new_scale - self._scale) >= 1e-3:
            self.set_scale(new_scale)
            self._scale_hud_until = time.time() + 1.2
            if self._on_scale_changed:
                self._on_scale_changed(new_scale)
        event.accept()

    def mousePressEvent(self, event) -> None:  # type: ignore[override]
        if event.button() == Qt.MouseButton.RightButton:
            self._on_right_click(event.globalPosition())
            return
        if event.button() == Qt.MouseButton.LeftButton:
            local = QPointF(event.position())
            if self._hover_alpha > 0.25 and self._pill_rect().contains(local):
                self._on_open_bond()
                return
            self._physics_active = False
            self._physics_reason = ""
            self._throw_geo = None
            self._perch_hwnd = None
            self._drag_active = True
            self._drag_moved = False
            self._drag_vx = 0.0
            self._drag_vy = 0.0
            now_m = time.perf_counter()
            self._drag_last_ts = now_m
            self._drag_press_global = event.globalPosition()
            self._drag_last_global = event.globalPosition()
            self._drag_samples.clear()
            self._drag_samples.append((now_m, event.globalPosition().x(), event.globalPosition().y()))
            self._drag_offset = event.globalPosition() - QPointF(self.pos())

    def mouseMoveEvent(self, event) -> None:  # type: ignore[override]
        local = QPointF(event.position())
        if self._drag_active:
            gpos = event.globalPosition()
            if not self._drag_moved and (gpos - self._drag_press_global).manhattanLength() > 6.0:
                self._drag_moved = True
                if self._toy_mode:
                    self.set_toy_mode(False)
                if self._laser_mode:
                    self.set_laser_mode(False)
                    if self._on_laser_stopped:
                        self._on_laser_stopped()
                if self._badminton_mode:
                    self.set_badminton_mode(False)
                    if self._badminton is not None:
                        self._badminton.stop()
                    if self._on_badminton_stopped:
                        self._on_badminton_stopped()
                self._vfx.clear_action_fx()
                self._vfx.clear_blood_moon()
                self._vfx.clear_snack()
                self._vfx.set_dance_mode(False)
                self._cursor_zone = "drag"
                self.setCursor(Qt.CursorShape.ClosedHandCursor)
                self._click_timer.stop()
                self._animator.begin_drag()
                self._on_drag_start()
            if self._drag_moved:
                now_t = time.perf_counter()
                dt_m = max(0.004, min(0.08, now_t - self._drag_last_ts))
                self._drag_last_ts = now_t
                dx = gpos.x() - self._drag_last_global.x()
                dy = gpos.y() - self._drag_last_global.y()
                self._drag_last_global = gpos
                self._drag_samples.append((now_t, gpos.x(), gpos.y()))
                self._drag_vx = self._drag_vx * 0.45 + (dx / dt_m) * 0.55
                self._drag_vy = self._drag_vy * 0.45 + (dy / dt_m) * 0.55
                self._animator.update_drag_velocity(dx)
                new_pos = gpos - self._drag_offset
                self.move(int(new_pos.x()), int(new_pos.y()))
                self._sync_pos_f()
                snap = self._find_snap_window_rect()
                self._snap_target = snap
                self._snap_preview_y = float(snap[2] - self.y()) if snap is not None else None
                self._emit_anchor()
            return

        sr = self._sprite_rect()
        in_head = False
        if self._pet_mode == "desk":
            in_head = local.y() <= self.height() * 0.62 and self._ensure_desk_renderer().is_interactive_at(
                local, self.width(), self.height()
            )
        elif sr.contains(local):
            nx = (local.x() - sr.left()) / max(1.0, sr.width())
            if self._facing_left:
                nx = 1.0 - nx
            ny = (local.y() - sr.top()) / max(1.0, sr.height())
            if ny <= 0.52 and self._sprites.is_opaque_at(self._animator.mood, nx, ny):
                in_head = True
        if self._animator.handle_head_motion(local.x() / max(0.5, self._scale), in_head):
            self._vfx.spawn_headpat_burst(local.x(), local.y())
            self._vfx.spawn_emote("♥", sr.center().x() + 62.0 * self._scale, sr.top() + 62.0 * self._scale)
            self._on_headpat()

    def _commit_single_poke(self) -> None:
        stage = self._animator.handle_poke()
        sr = self._sprite_rect()
        ex = sr.center().x() + 62.0 * self._scale
        ey = sr.top() + 62.0 * self._scale
        if stage == 1:
            self._vfx.spawn_emote("✨", ex, ey)
        elif stage == 2:
            self._vfx.spawn_emote("♥", ex, ey)
        elif stage == 3:
            self._vfx.spawn_emote("💢", ex, ey)
        elif stage == 4:
            self._vfx.trigger_blood_moon(sr.center().x(), sr.center().y())
        self._on_poke(stage)

    def _compute_throw_velocity(self, now_ts: Optional[float] = None) -> Tuple[float, float]:
        """Compute smooth release velocity over the recent 0.09s drag window (0 when paused before release)."""
        now_t = time.perf_counter() if now_ts is None else float(now_ts)
        recent = [s for s in self._drag_samples if now_t - s[0] <= 0.09]
        if len(recent) >= 2:
            t0, x0, y0 = recent[0]
            t1, x1, y1 = recent[-1]
            span = t1 - t0
            if span >= 0.008:
                return (x1 - x0) / span, (y1 - y0) / span
        if len(recent) == 1 and len(self._drag_samples) >= 2 and (now_t - self._drag_samples[-2][0]) <= 0.16:
            t0, x0, y0 = self._drag_samples[-2]
            t1, x1, y1 = self._drag_samples[-1]
            span = max(0.012, t1 - t0)
            return (x1 - x0) / span, (y1 - y0) / span
        return 0.0, 0.0

    def mouseReleaseEvent(self, event) -> None:  # type: ignore[override]
        if event.button() == Qt.MouseButton.LeftButton and self._drag_active:
            was_moved = self._drag_moved
            snap = self._snap_target
            self._drag_active = False
            self._drag_moved = False
            self._snap_target = None
            self._snap_preview_y = None
            self._cursor_zone = ""
            if was_moved:
                if self._pet_mode == "desk":
                    self._clamp_to_screen()
                    self._animator.end_drag()
                    self._on_drag_end()
                    self._emit_anchor()
                    return
                self._patrol_until = 0.0
                self._patrol_next_ts = time.time() + random.uniform(16.0, 26.0)
                screen = QGuiApplication.screenAt(self.geometry().center()) or QGuiApplication.primaryScreen()
                sr = self._sprite_rect()
                if snap is not None:
                    hwnd_p, l, t_snap, _r = snap
                    target_y = int(t_snap - sr.bottom() + 14.0 * self._scale)
                    self.move(self.x(), target_y)
                    self._clamp_to_screen()
                    self._perch_hwnd = hwnd_p
                    self._perch_rel_x = float(self.x() - l)
                    self._animator.end_drag()
                    self._animator.set_perching(True)
                    self._vfx.spawn_emote("♪", sr.center().x() + 62.0 * self._scale, sr.top() + 62.0 * self._scale)
                    self._emit_anchor()
                    if self._on_perched:
                        self._on_perched()
                    else:
                        self._on_drag_end()
                elif (
                    self._edge_peek_enabled
                    and screen
                    and (
                        (
                            QGuiApplication.screenAt(QPoint(screen.availableGeometry().right() + 24, int(self.y() + self.height() / 2))) is None
                            and QCursor.pos().x() >= screen.availableGeometry().right() - 10
                        )
                        or (
                            QGuiApplication.screenAt(QPoint(screen.availableGeometry().left() - 24, int(self.y() + self.height() / 2))) is None
                            and QCursor.pos().x() <= screen.availableGeometry().left() + 10
                        )
                    )
                    and (self.y() + sr.bottom() < screen.availableGeometry().bottom() - 80)
                ):
                    self._animator.end_drag()
                    peek_side = "left" if QCursor.pos().x() <= screen.availableGeometry().left() + 10 else "right"
                    self.trigger_edge_peek(side=peek_side)
                    if self._on_edge_peeked:
                        self._on_edge_peeked()
                else:
                    raw_vx, raw_vy = self._compute_throw_velocity()
                    if self._gravity_enabled and screen and math.hypot(raw_vx, raw_vy) > 260.0:
                        vx = max(-640.0, min(640.0, raw_vx * 0.62))
                        vy = max(-640.0, min(360.0, raw_vy * 0.62))
                        if abs(vx) > 220.0 and vy > -180.0:
                            vy = min(vy, -240.0)
                        self._throw_geo = screen.availableGeometry()
                        if abs(vx) > 60.0:
                            self._facing_left = vx < 0
                        self._vel_x = vx
                        self._vel_y = vy
                        self._physics_reason = "throw"
                        self._physics_active = True
                        self._last_throw_trail_ts = 0.0
                        self._animator.begin_throw(vx, vy)
                        self._vfx.spawn_bounce_burst(sr.center().x(), sr.center().y(), wall=True)
                    else:
                        self._clamp_to_screen()
                        self._animator.end_drag()
                        self._on_drag_end()
                        self._emit_anchor()
            else:
                self._click_timer.start()

    def mouseDoubleClickEvent(self, event) -> None:  # type: ignore[override]
        if event.button() == Qt.MouseButton.LeftButton:
            self._click_timer.stop()
            self._drag_active = False
            self._drag_moved = False
            if self._hover_alpha > 0.25 and self._pill_rect().contains(QPointF(event.position())):
                return
            if self._on_double_click:
                self._on_double_click()

    def trigger_blood_moon_fx(self) -> None:
        self._vfx.clear_action_fx()
        self._next_idle_action_ts = time.time() + random.uniform(22.0, 34.0)
        self._animator.trigger_blood_moon()
        sr = self._sprite_rect()
        self._vfx.trigger_blood_moon(sr.center().x(), sr.center().y())

    def spawn_celebration_hearts(self) -> None:
        sr = self._sprite_rect()
        self._vfx.spawn_headpat_burst(sr.center().x(), sr.top() + 42)
        self._vfx.spawn_emote("✨", sr.center().x() + 62.0 * self._scale, sr.top() + 62.0 * self._scale)

    def spawn_emote(self, symbol: str) -> None:
        sr = self._sprite_rect()
        self._vfx.spawn_emote(symbol, sr.center().x() + 62.0 * self._scale, sr.top() + 62.0 * self._scale)

    def keyPressEvent(self, event) -> None:  # type: ignore[override]
        if event.key() == Qt.Key.Key_Escape:
            handled = False
            if self._laser_mode:
                self.set_laser_mode(False)
                if self._on_laser_stopped:
                    self._on_laser_stopped()
                handled = True
            if self._badminton_mode:
                self.set_badminton_mode(False)
                if self._badminton is not None:
                    self._badminton.stop()
                if self._on_badminton_stopped:
                    self._on_badminton_stopped()
                handled = True
            if handled:
                event.accept()
                return
        super().keyPressEvent(event)

    def showEvent(self, event) -> None:  # type: ignore[override]
        super().showEvent(event)
        disable_win11_dwm_frame(self)
        self._last_frame_ts = time.perf_counter()
        if not self._render_timer.isActive():
            self._render_timer.start()
        if not self._cursor_timer.isActive():
            self._cursor_timer.start()

    def hideEvent(self, event) -> None:  # type: ignore[override]
        super().hideEvent(event)
        self._render_timer.stop()
        self._cursor_timer.stop()

    def resizeEvent(self, event) -> None:  # type: ignore[override]
        super().resizeEvent(event)
        self._cached_geo_ts = 0.0
        if self.width() != self._target_w or self.height() != self._target_h:
            enforce_fixed_widget_size(self, self._target_w, self._target_h)
            QTimer.singleShot(0, lambda: enforce_fixed_widget_size(self, self._target_w, self._target_h))

    @staticmethod
    def _blink_amount(t: float, mood: PetMood) -> float:
        """Smooth natural blinking cycle on pixel-matched IDLE sprite without mouth-flash."""
        if mood != PetMood.IDLE:
            return 0.0
        cycle = t % 7.6
        for start, dur in ((3.20, 0.16), (6.50, 0.15), (6.72, 0.15)):
            if start <= cycle <= start + dur:
                u = (cycle - start) / dur
                return math.sin(u * math.pi) ** 1.3
        return 0.0

    def paintEvent(self, event) -> None:  # type: ignore[override]
        pose = getattr(self, "_pose", None)
        if pose is None:
            pose = self._animator.step(0.016, 0.0, False)

        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)

        blink = self._blink_amount(pose.time_sec, pose.curr_mood)
        now_m = time.monotonic()
        if pose.voice_rms >= 0.08:
            self._talk_open_until = now_m + 0.075
        mouth_open = now_m < self._talk_open_until

        if self._pet_mode == "desk" and self._rig.ready:
            from services.input_monitor import DeskInputSnapshot

            desk_inp = self._last_desk_snap or DeskInputSnapshot()
            self._ensure_desk_renderer().paint_desk(
                painter=painter,
                rig=self._rig,
                vfx=self._vfx,
                pose=pose,
                inp=desk_inp,
                width=self.width(),
                height=self.height(),
                accessories=self._accessories,
                facing_left=self._facing_left,
                mouth_open=mouth_open,
                blink_amount=blink,
                weather_effect=self._weather_effect,
                music_bands=self._music_snap.bands,
                music_energy=self._music_snap.rms if self._music_snap.active else 0.0,
                show_counter=self._desk_show_counter,
                show_props=self._desk_show_props,
                today_total=self._desk_today_total,
            )
            sr = self._sprite_rect()
            if time.time() < self._scale_hud_until:
                painter.save()
                badge = QRectF((self.width() - 96.0) / 2.0, 8.0, 96.0, 24.0)
                painter.setBrush(BG_DARK_TOP)
                painter.setPen(QPen(ACCENT_GOLD, 1.3))
                painter.drawRoundedRect(badge, 10.0, 10.0)
                painter.setFont(self._font_scale_hud)
                painter.setPen(ACCENT_GOLD)
                painter.drawText(badge, Qt.AlignmentFlag.AlignCenter, f"🔍 {int(round(self._scale * 100))}%")
                painter.restore()
            if self._hover_alpha > 0.03:
                painter.save()
                painter.setOpacity(self._hover_alpha)
                pill = self._pill_rect()
                painter.setBrush(BG_DARK_TOP)
                painter.setPen(QPen(ACCENT_CRIMSON, 1.1))
                painter.drawRoundedRect(pill, 12.0, 12.0)
                painter.setFont(self._font_pill_sm if self._scale < 0.72 else self._font_pill_md)
                if self._focus.active:
                    m, s = divmod(self._focus.remaining_sec, 60)
                    label = f"⏱ {m:02d}:{s:02d} · Lv.{self._bond_level}"
                    painter.setPen(ACCENT_GOLD)
                else:
                    label = f"桌案 · Lv.{self._bond_level} · {self._bond_title}"
                    painter.setPen(TEXT_PRIMARY)
                painter.drawText(pill, Qt.AlignmentFlag.AlignCenter, label)
                painter.restore()
            painter.end()
            return

        sr = self._sprite_rect()
        cx, cy = sr.center().x(), sr.center().y()

        # Soft ground contact shadow beneath Luna's shoes (pre-baked radial stamp)
        if pose.shadow_alpha > 0.01 and pose.shadow_scale > 0.01:
            srx = 46.0 * self._scale * pose.shadow_scale
            sry = 9.0 * self._scale * pose.shadow_scale
            sx_c = sr.center().x() + pose.offset_x * 0.4
            sy_c = sr.bottom() - 15.0 * self._scale
            painter.save()
            painter.setOpacity(max(0.0, min(1.0, pose.shadow_alpha)))
            painter.drawPixmap(QRectF(sx_c - srx, sy_c - sry, srx * 2.0, sry * 2.0), self._shadow_stamp, self._shadow_src)
            painter.restore()

        self._vfx.paint_back(painter, cx, cy, pose.aura_energy)
        if self._music_snap.active:
            self._vfx.paint_music_spectrum(
                painter,
                cx,
                cy,
                self._music_snap.bands,
                self._music_snap.rms,
                desk_mode=False,
            )

        if self._rig.ready:
            self._rig.paint_rig(
                painter,
                pose,
                sr,
                accessories=self._accessories,
                facing_left=self._facing_left,
                mouth_open=mouth_open,
                blink_amount=blink,
                weather_effect=self._weather_effect,
            )
        else:
            pivot_x = sr.center().x() + pose.offset_x
            pivot_y = sr.bottom() + pose.offset_y

            painter.save()
            painter.translate(pivot_x, pivot_y)
            painter.rotate(pose.rotation_deg)
            painter.scale(-pose.scale_x if self._facing_left else pose.scale_x, pose.scale_y)
            draw_rect = QRectF(-sr.width() / 2.0, -sr.height(), sr.width(), sr.height())

            show_fb_umb = self._weather_effect == "rain" and pose.curr_mood != PetMood.DRAG
            if show_fb_umb and not self._fallback_umbrella_loaded:
                self._fallback_umbrella_loaded = True
                uf = RESOURCE_ROOT / "assets" / "accessories" / "gothic_umbrella_front.png"
                ub = RESOURCE_ROOT / "assets" / "accessories" / "gothic_umbrella_back.png"
                u_all = RESOURCE_ROOT / "assets" / "accessories" / "gothic_umbrella.png"
                if uf.exists() and ub.exists():
                    pf, pb = QPixmap(str(uf)), QPixmap(str(ub))
                    if not pf.isNull() and not pb.isNull():
                        self._fallback_umbrella_front = pf
                        self._fallback_umbrella_back = pb
                if self._fallback_umbrella_back is None and u_all.exists():
                    pa = QPixmap(str(u_all))
                    if not pa.isNull():
                        self._fallback_umbrella_back = pa

            def _paint_fb_umb(pm_u: Optional[QPixmap]) -> None:
                if pm_u is None:
                    return
                th = sr.height() * 0.78
                tw = th * (pm_u.width() / max(1.0, float(pm_u.height())))
                painter.save()
                painter.translate(sr.width() * 0.17, -sr.height() * 0.42)
                painter.rotate(-14.5 + math.sin(pose.time_sec * 2.2) * 1.8)
                painter.drawPixmap(
                    QRectF(-tw * 0.50, -th * 0.87, tw, th),
                    pm_u,
                    QRectF(0.0, 0.0, float(pm_u.width()), float(pm_u.height())),
                )
                painter.restore()

            if show_fb_umb:
                _paint_fb_umb(self._fallback_umbrella_back)

            curr_pm = self._sprites.pixmap(pose.curr_mood)
            if pose.curr_mood == PetMood.IDLE and mouth_open and blink < 0.65:
                talk_pm = self._sprites.extra_pixmap("talk")
                if talk_pm is not None:
                    curr_pm = talk_pm
            elif blink >= 0.65 and pose.curr_mood == PetMood.IDLE:
                blink_pm = self._sprites.extra_pixmap("blink")
                if blink_pm is not None:
                    curr_pm = blink_pm

            if pose.blend < 0.99 and pose.prev_mood != pose.curr_mood:
                prev_pm = self._sprites.pixmap(pose.prev_mood)
                if prev_pm is not None:
                    painter.setOpacity(1.0)
                    painter.drawPixmap(draw_rect, prev_pm, QRectF(0.0, 0.0, float(prev_pm.width()), float(prev_pm.height())))
            if curr_pm is not None:
                painter.setOpacity(pose.blend if pose.prev_mood != pose.curr_mood else 1.0)
                painter.drawPixmap(draw_rect, curr_pm, QRectF(0.0, 0.0, float(curr_pm.width()), float(curr_pm.height())))
            painter.setOpacity(1.0)

            dx_c, dy_c = self._sprites.head_offset(pose.curr_mood)
            if pose.blend < 0.99 and pose.prev_mood != pose.curr_mood:
                dx_p, dy_p = self._sprites.head_offset(pose.prev_mood)
                dx_h = dx_p + (dx_c - dx_p) * pose.blend
                dy_h = dy_p + (dy_c - dy_p) * pose.blend
            else:
                dx_h, dy_h = dx_c, dy_c

            painter.save()
            painter.translate(dx_h * self._scale, dy_h * self._scale)
            paint_head_accessories(painter, self._accessories, head_top_y=-sr.height() * 0.81, head_w=sr.width(), t=pose.time_sec)
            painter.restore()

            if show_fb_umb:
                _paint_fb_umb(self._fallback_umbrella_front)

            painter.restore()

        self._vfx.paint_front(painter)

        if time.time() < self._scale_hud_until:
            painter.save()
            badge = QRectF((self.width() - 96.0) / 2.0, max(8.0, sr.top() + 8.0), 96.0, 24.0)
            painter.setBrush(BG_DARK_TOP)
            painter.setPen(QPen(ACCENT_GOLD, 1.3))
            painter.drawRoundedRect(badge, 10.0, 10.0)
            painter.setFont(self._font_scale_hud)
            painter.setPen(ACCENT_GOLD)
            painter.drawText(badge, Qt.AlignmentFlag.AlignCenter, f"🔍 {int(round(self._scale * 100))}%")
            painter.restore()

        if self._snap_preview_y is not None and self._drag_moved:
            painter.save()
            bar_w = 180.0 * self._scale
            bar_x = (self.width() - bar_w) / 2.0
            bar_y = max(14.0, min(self.height() - 18.0, self._snap_preview_y))
            painter.setPen(QPen(ACCENT_GOLD, 2.5, Qt.PenStyle.DashLine))
            painter.drawLine(QPointF(bar_x, bar_y), QPointF(bar_x + bar_w, bar_y))
            tag = QRectF((self.width() - 130.0) / 2.0, max(4.0, bar_y - 24.0), 130.0, 20.0)
            painter.setBrush(BG_DARK_TOP)
            painter.setPen(QPen(ACCENT_GOLD, 1.0))
            painter.drawRoundedRect(tag, 8.0, 8.0)
            painter.setFont(self._font_snap_hud)
            painter.setPen(ACCENT_GOLD)
            painter.drawText(tag, Qt.AlignmentFlag.AlignCenter, "🪟 松手坐上窗口")
            painter.restore()

        if self._hover_alpha > 0.03 and not self._animator.is_edge_peeking:
            painter.save()
            painter.setOpacity(self._hover_alpha)
            pill = self._pill_rect()
            painter.setBrush(BG_DARK_TOP)
            painter.setPen(QPen(ACCENT_CRIMSON, 1.1))
            painter.drawRoundedRect(pill, 12.0, 12.0)

            painter.setFont(self._font_pill_sm if self._scale < 0.72 else self._font_pill_md)
            if self._focus.active:
                m, s = divmod(self._focus.remaining_sec, 60)
                label = f"⏱ {m:02d}:{s:02d} · Lv.{self._bond_level}" if self._scale < 0.72 else f"⏱ {m:02d}:{s:02d} · Lv.{self._bond_level} {self._bond_title}"
                painter.setPen(ACCENT_GOLD)
            else:
                label = f"♥ Lv.{self._bond_level} {self._bond_title}" if self._scale < 0.72 else f"♥ Lv.{self._bond_level} · {self._bond_title} ({self._bond_xp})"
                painter.setPen(TEXT_PRIMARY)
            painter.drawText(pill, Qt.AlignmentFlag.AlignCenter, label)
            painter.restore()

        painter.end()
