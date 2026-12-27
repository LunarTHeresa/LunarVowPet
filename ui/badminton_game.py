"""Desktop 60 FPS Badminton: keyboard-driven footwork, directional shots, charge hit-stop & animated HOMU rig."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import math
import random
import time
from collections import deque
from typing import Callable, Deque, Dict, Optional, Set, Tuple

from PyQt6.QtCore import QObject, QPointF, QRect, QRectF, Qt, QTimer
from PyQt6.QtGui import (
    QColor,
    QFont,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QRadialGradient,
)
from PyQt6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QWidget

from engine.homu_rig import HomuAnimState, paint_animated_homu
from ui.theme import disable_win11_dwm_frame, enforce_fixed_widget_size, paint_gothic_card

_GRAVITY = 760.0
_DRAG_X = 0.85
_DRAG_Y = 0.45
_MAX_FALL = 580.0

HOMU_MAX_SPEED = 365.0
HOMU_ACCEL = 2400.0
HOMU_DECEL = 2900.0
HOMU_DASH_SPEED = 700.0
HOMU_DASH_DUR = 0.17
HOMU_DASH_CD = 1.35
HOMU_JUMP_VEL = -715.0
HOMU_GRAVITY = 1750.0

MATCH_TARGET_POINTS = 7
DEUCE_CAP_POINTS = 10
NET_HEIGHT = 132.0
CHARGE_FULL_SEC = 0.65

DIFFICULTY_ORDER = ("casual", "normal", "blood_moon")
DIFFICULTY_PROFILES = {
    "casual": {
        "label": "休闲",
        "speed": 230.0,
        "accel": 1350.0,
        "react": (0.18, 0.26),
        "err": 32.0,
        "smash_prob": 0.14,
        "drop_prob": 0.16,
    },
    "normal": {
        "label": "标准",
        "speed": 295.0,
        "accel": 1850.0,
        "react": (0.11, 0.17),
        "err": 18.0,
        "smash_prob": 0.28,
        "drop_prob": 0.26,
    },
    "blood_moon": {
        "label": "血月",
        "speed": 355.0,
        "accel": 2400.0,
        "react": (0.06, 0.11),
        "err": 8.0,
        "smash_prob": 0.46,
        "drop_prob": 0.34,
    },
}


def _make_click_through(widget: QWidget) -> None:
    try:
        hwnd = int(widget.winId())
        ex_style = ctypes.windll.user32.GetWindowLongW(hwnd, -20)
        ctypes.windll.user32.SetWindowLongW(hwnd, -20, ex_style | 0x08000020)
    except Exception:
        pass


def _disable_ime(widget: QWidget) -> None:
    """Detach Windows IME context so pressing Shift to dash never invokes Pinyin input bar."""
    try:
        imm32 = ctypes.windll.imm32
        imm32.ImmAssociateContext.argtypes = [wintypes.HWND, wintypes.HANDLE]
        imm32.ImmAssociateContext.restype = wintypes.HANDLE
        imm32.ImmAssociateContext(wintypes.HWND(int(widget.winId())), None)
    except Exception:
        pass


def _vk_down(vk: int) -> bool:
    try:
        return bool(ctypes.windll.user32.GetAsyncKeyState(vk) & 0x8000)
    except Exception:
        return False


class BadmintonInputShield(QWidget):
    """Game-priority focus & input capture overlay (keyboard footwork + optional mouse swings, zero timer repaints)."""

    def __init__(
        self,
        on_left_press: Callable[[], None],
        on_left_release: Callable[[], None],
        on_right_press: Callable[[], None],
        on_right_release: Callable[[], None],
        on_key_escape: Callable[[], None],
        on_key_rematch: Callable[[], None],
        on_toggle_lock: Callable[[], None],
        on_dash: Callable[[], None],
        on_drop_press: Callable[[], None],
        on_drop_release: Callable[[], None],
        on_focus_lost: Callable[[], None],
    ) -> None:
        super().__init__(None)
        self._on_left_press = on_left_press
        self._on_left_release = on_left_release
        self._on_right_press = on_right_press
        self._on_right_release = on_right_release
        self._on_key_escape = on_key_escape
        self._on_key_rematch = on_key_rematch
        self._on_toggle_lock = on_toggle_lock
        self._on_dash = on_dash
        self._on_drop_press = on_drop_press
        self._on_drop_release = on_drop_release
        self._on_focus_lost = on_focus_lost

        self._held: Set[int] = set()
        self._jump_edge = False
        self._fixed_w = 1
        self._fixed_h = 1

        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.NoDropShadowWindowHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, False)
        self.setAttribute(Qt.WidgetAttribute.WA_InputMethodEnabled, False)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.ArrowCursor)
        self.setFixedSize(self._fixed_w, self._fixed_h)

    def configure(self, geo: QRect) -> None:
        w = max(480, int(geo.width()))
        h = max(360, int(geo.height()))
        self._fixed_w = w
        self._fixed_h = h
        self.setFixedSize(w, h)
        self.move(int(geo.left()), int(geo.top()))

    def clear_keys(self) -> None:
        self._held.clear()
        self._jump_edge = False

    def move_dir(self) -> int:
        if self.isVisible():
            left_win = _vk_down(0x41) or _vk_down(0x25)    # A / Left
            right_win = _vk_down(0x44) or _vk_down(0x27)   # D / Right
            if not left_win:
                self._held.discard(int(Qt.Key.Key_A))
                self._held.discard(int(Qt.Key.Key_Left))
            if not right_win:
                self._held.discard(int(Qt.Key.Key_D))
                self._held.discard(int(Qt.Key.Key_Right))
            return (1 if right_win else 0) - (1 if left_win else 0)
        left = int(Qt.Key.Key_A) in self._held or int(Qt.Key.Key_Left) in self._held
        right = int(Qt.Key.Key_D) in self._held or int(Qt.Key.Key_Right) in self._held
        return (1 if right else 0) - (1 if left else 0)

    def down_held(self) -> bool:
        if self.isVisible():
            down_win = _vk_down(0x53) or _vk_down(0x28)    # S / Down
            if not down_win:
                self._held.discard(int(Qt.Key.Key_S))
                self._held.discard(int(Qt.Key.Key_Down))
            return down_win
        return int(Qt.Key.Key_S) in self._held or int(Qt.Key.Key_Down) in self._held

    def consume_jump(self) -> bool:
        if self._jump_edge:
            self._jump_edge = False
            return True
        if self.isVisible():
            up_win = _vk_down(0x57) or _vk_down(0x26)      # W / Up
            if not up_win:
                self._held.discard(int(Qt.Key.Key_W))
                self._held.discard(int(Qt.Key.Key_Up))
            return up_win
        return int(Qt.Key.Key_W) in self._held or int(Qt.Key.Key_Up) in self._held

    def is_charge_physically_held(self) -> bool:
        if not self.isVisible():
            return True
        return _vk_down(0x20) or _vk_down(0x4A) or _vk_down(0x01)  # Space / J / LMB

    def showEvent(self, event) -> None:  # type: ignore[override]
        super().showEvent(event)
        disable_win11_dwm_frame(self)
        _disable_ime(self)

    def resizeEvent(self, event) -> None:  # type: ignore[override]
        super().resizeEvent(event)
        if self.width() != self._fixed_w or self.height() != self._fixed_h:
            enforce_fixed_widget_size(self, self._fixed_w, self._fixed_h)
            QTimer.singleShot(0, lambda: enforce_fixed_widget_size(self, self._fixed_w, self._fixed_h))

    def mousePressEvent(self, event) -> None:  # type: ignore[override]
        self.setFocus()
        if event.button() == Qt.MouseButton.LeftButton:
            self._on_left_press()
            event.accept()
        elif event.button() == Qt.MouseButton.RightButton:
            self._on_right_press()
            event.accept()

    def mouseReleaseEvent(self, event) -> None:  # type: ignore[override]
        if event.button() == Qt.MouseButton.LeftButton:
            self._on_left_release()
            event.accept()
        elif event.button() == Qt.MouseButton.RightButton:
            self._on_right_release()
            event.accept()

    def keyPressEvent(self, event) -> None:  # type: ignore[override]
        if event.isAutoRepeat():
            event.accept()
            return
        k = event.key()
        self._held.add(k)
        if k in (Qt.Key.Key_W, Qt.Key.Key_Up):
            self._jump_edge = True
        elif k in (Qt.Key.Key_Space, Qt.Key.Key_J):
            self._on_left_press()
        elif k == Qt.Key.Key_K:
            self._on_drop_press()
        elif k in (Qt.Key.Key_Shift, Qt.Key.Key_L):
            self._on_dash()
        elif k == Qt.Key.Key_Escape:
            self._on_key_escape()
        elif k == Qt.Key.Key_R:
            self._on_key_rematch()
        elif k == Qt.Key.Key_Tab:
            self._on_toggle_lock()
        event.accept()

    def keyReleaseEvent(self, event) -> None:  # type: ignore[override]
        if event.isAutoRepeat():
            event.accept()
            return
        k = event.key()
        self._held.discard(k)
        if k in (Qt.Key.Key_Space, Qt.Key.Key_J):
            self._on_left_release()
        elif k == Qt.Key.Key_K:
            self._on_drop_release()
        event.accept()

    def focusOutEvent(self, event) -> None:  # type: ignore[override]
        super().focusOutEvent(event)
        self.clear_keys()
        self._on_focus_lost()

    def paintEvent(self, _event) -> None:  # type: ignore[override]
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(14, 6, 16, 3))
        p.end()


class BadmintonCourtWindow(QWidget):
    """Translucent click-through desktop badminton court floor, OUT baselines, center net & banners."""

    def __init__(self) -> None:
        super().__init__(None)
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.NoDropShadowWindowHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)

        self._fixed_w = 1
        self._fixed_h = 1
        self._local_left = 72.0
        self._local_right = 1848.0
        self._local_net_x = 960.0
        self._local_floor_y = 218.0
        self._net_height = NET_HEIGHT

        self._net_shake = 0.0
        self._net_shake_phase = 0.0
        self._boundary_flash = 0.0
        self._visual_accum = 0.0
        self._banner_text = ""
        self._banner_accent = "gold"
        self._banner_persist = False
        self._banner_until = 0.0
        self._bg_cache: Optional[QPixmap] = None
        self._font_out = QFont("Microsoft YaHei UI", 8, QFont.Weight.Bold)
        self._font_zone = QFont("Microsoft YaHei UI", 10, QFont.Weight.DemiBold)
        self._font_banner_lg = QFont("Microsoft YaHei UI", 11, QFont.Weight.Bold)
        self._font_banner_sm = QFont("Microsoft YaHei UI", 10, QFont.Weight.Bold)
        self.setFixedSize(self._fixed_w, self._fixed_h)

    def showEvent(self, event) -> None:  # type: ignore[override]
        super().showEvent(event)
        disable_win11_dwm_frame(self)
        _make_click_through(self)

    def resizeEvent(self, event) -> None:  # type: ignore[override]
        super().resizeEvent(event)
        if self.width() != self._fixed_w or self.height() != self._fixed_h:
            enforce_fixed_widget_size(self, self._fixed_w, self._fixed_h)
            QTimer.singleShot(0, lambda: enforce_fixed_widget_size(self, self._fixed_w, self._fixed_h))

    def configure(
        self,
        geo: QRect,
        net_x: float,
        floor_y: float,
        court_left: float,
        court_right: float,
        net_height: float = NET_HEIGHT,
    ) -> None:
        w = max(480, int(geo.width()))
        h = max(228, min(260, int(geo.height() * 0.25)))
        x = int(geo.left())
        y = int(geo.bottom() - h + 1)
        self._fixed_w = w
        self._fixed_h = h
        self.setFixedSize(w, h)
        self.move(x, y)

        self._local_left = max(18.0, float(court_left - x))
        self._local_right = min(float(w - 18), float(court_right - x))
        self._local_net_x = float(net_x - x)
        self._local_floor_y = max(150.0, min(float(h - 14), float(floor_y - y)))
        self._net_height = max(72.0, min(self._local_floor_y - 52.0, float(net_height)))
        self._net_shake = 0.0
        self._boundary_flash = 0.0
        self._visual_accum = 0.0
        self._rebuild_bg_cache()
        self.update()

    def _rebuild_bg_cache(self) -> None:
        if self._fixed_w <= 2 or self._fixed_h <= 2:
            self._bg_cache = None
            return
        pm = QPixmap(self._fixed_w, self._fixed_h)
        pm.fill(Qt.GlobalColor.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        left = self._local_left
        right = self._local_right
        nx = self._local_net_x
        fy = self._local_floor_y
        back_y = fy - 38.0
        front_y = fy + 9.0
        inset = min(38.0, (right - left) * 0.03)

        p.setFont(self._font_out)
        if left > 24.0:
            p.fillRect(QRectF(8.0, back_y + 4.0, left - 10.0, front_y - back_y - 6.0), QColor(24, 10, 18, 72))
            p.setPen(QColor(255, 160, 182, 118))
            p.drawText(QRectF(8.0, back_y + 4.0, left - 10.0, front_y - back_y - 6.0), Qt.AlignmentFlag.AlignCenter, "OUT")
        if self._fixed_w - right > 24.0:
            p.fillRect(QRectF(right + 2.0, back_y + 4.0, self._fixed_w - right - 10.0, front_y - back_y - 6.0), QColor(24, 10, 18, 72))
            p.setPen(QColor(255, 160, 182, 118))
            p.drawText(QRectF(right + 2.0, back_y + 4.0, self._fixed_w - right - 10.0, front_y - back_y - 6.0), Qt.AlignmentFlag.AlignCenter, "OUT")

        court_poly = QPainterPath()
        court_poly.moveTo(left + inset, back_y)
        court_poly.lineTo(right - inset, back_y)
        court_poly.lineTo(right, front_y)
        court_poly.lineTo(left, front_y)
        court_poly.closeSubpath()

        floor_grad = QLinearGradient(0.0, back_y, 0.0, front_y)
        floor_grad.setColorAt(0.0, QColor(42, 16, 30, 122))
        floor_grad.setColorAt(0.55, QColor(58, 18, 36, 156))
        floor_grad.setColorAt(1.0, QColor(28, 10, 20, 180))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(floor_grad)
        p.drawPath(court_poly)

        p.save()
        p.setClipPath(court_poly)
        p.fillRect(QRectF(left, back_y, max(1.0, nx - left), front_y - back_y), QColor(255, 224, 172, 20))
        p.fillRect(QRectF(nx, back_y, max(1.0, right - nx), front_y - back_y), QColor(232, 46, 94, 24))
        p.restore()

        p.setPen(QPen(QColor(255, 232, 194, 186), 2.1, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(court_poly)

        p.setPen(QPen(QColor(255, 222, 178, 110), 1.3))
        p.drawLine(QPointF(left + inset * 0.45, back_y + 7.5), QPointF(right - inset * 0.45, back_y + 7.5))
        p.drawLine(QPointF(left + inset * 0.25, front_y - 7.5), QPointF(right - inset * 0.25, front_y - 7.5))

        svc_off = min(145.0, max(75.0, (right - left) * 0.11))
        p.setPen(QPen(QColor(255, 234, 200, 145), 1.7))
        for sign in (-1.0, 1.0):
            sx_back = nx + sign * svc_off * 0.94
            sx_front = nx + sign * svc_off * 1.02
            if left + 20.0 < sx_front < right - 20.0:
                p.drawLine(QPointF(sx_back, back_y), QPointF(sx_front, front_y))

        p.setPen(QPen(QColor(255, 230, 196, 130), 1.6, Qt.PenStyle.DashLine))
        p.drawLine(QPointF(nx, back_y), QPointF(nx, front_y))

        p.setFont(self._font_zone)
        l_mid = left + (nx - left) * 0.5
        r_mid = nx + (right - nx) * 0.5
        p.setPen(QColor(255, 228, 186, 170))
        p.drawText(QRectF(l_mid - 90.0, back_y + 10.0, 180.0, 26.0), Qt.AlignmentFlag.AlignCenter, "你的半场 · 吼姆")
        p.setPen(QColor(255, 192, 214, 175))
        p.drawText(QRectF(r_mid - 70.0, back_y + 10.0, 140.0, 26.0), Qt.AlignmentFlag.AlignCenter, "月下半场")
        p.end()
        self._bg_cache = pm

    def trigger_net_shake(self, intensity: float = 1.0) -> None:
        self._net_shake = min(1.4, max(self._net_shake, float(intensity)))
        self.update()

    def trigger_boundary_flash(self) -> None:
        prev = self._boundary_flash
        self._boundary_flash = 1.0
        if prev < 0.85:
            self.update()

    def show_banner(
        self,
        text: str,
        accent: str = "gold",
        persist: bool = False,
        duration: float = 1.35,
    ) -> None:
        self._banner_text = str(text or "")
        self._banner_accent = accent
        self._banner_persist = bool(persist)
        self._banner_until = 0.0 if persist else (time.time() + max(0.3, float(duration)))
        self.update()

    def clear_banner(self) -> None:
        if self._banner_text or self._banner_persist:
            self._banner_text = ""
            self._banner_persist = False
            self._banner_until = 0.0
            self.update()

    def step_visuals(self, dt: float) -> None:
        dirty = False
        if self._net_shake > 0.005:
            self._net_shake_phase += dt * 42.0
            self._net_shake = max(0.0, self._net_shake - dt * 2.4)
            dirty = True
        if self._boundary_flash > 0.005:
            self._boundary_flash = max(0.0, self._boundary_flash - dt * 3.2)
            dirty = True
        if self._banner_text and not self._banner_persist and time.time() >= self._banner_until:
            self._banner_text = ""
            self._banner_until = 0.0
            self._visual_accum = 0.0
            self.update()
            return
        if dirty:
            self._visual_accum += dt
            if self._visual_accum >= 0.032:
                self._visual_accum = 0.0
                self.update()
        else:
            self._visual_accum = 0.0

    def paintEvent(self, _event) -> None:  # type: ignore[override]
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        if self._bg_cache is None and self._fixed_w > 2 and self._fixed_h > 2:
            self._rebuild_bg_cache()
        if self._bg_cache is not None:
            p.drawPixmap(0, 0, self._bg_cache)

        nx = self._local_net_x
        fy = self._local_floor_y
        net_top_y = fy - self._net_height

        if self._boundary_flash > 0.01:
            b_alpha = int(170 * min(1.0, self._boundary_flash))
            p.setPen(QPen(QColor(255, 92, 130, b_alpha), 2.4, Qt.PenStyle.DashLine))
            p.drawLine(QPointF(nx, 8.0), QPointF(nx, net_top_y - 4.0))

        # Center Badminton Net
        sway_top = math.sin(self._net_shake_phase) * 7.5 * self._net_shake
        half_d = 9.0
        mesh_top_y = net_top_y + 6.0
        mesh_bot_y = fy + 2.0
        mesh_panel = QPainterPath()
        mesh_panel.moveTo(nx - half_d + sway_top, mesh_top_y)
        mesh_panel.lineTo(nx + half_d + sway_top, mesh_top_y - 4.0)
        mesh_panel.lineTo(nx + half_d, mesh_bot_y - 12.0)
        mesh_panel.lineTo(nx - half_d, mesh_bot_y + 2.0)
        mesh_panel.closeSubpath()

        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(28, 12, 22, 92))
        p.drawPath(mesh_panel)

        p.save()
        p.setClipPath(mesh_panel)
        p.setPen(QPen(QColor(248, 228, 236, 95), 0.9))
        step_y = 11.0
        cur_y = mesh_top_y - 8.0
        while cur_y <= mesh_bot_y + 12.0:
            frac = max(0.0, min(1.0, (cur_y - mesh_top_y) / max(1.0, mesh_bot_y - mesh_top_y)))
            sx = sway_top * (1.0 - frac)
            p.drawLine(QPointF(nx - half_d - 2.0 + sx, cur_y), QPointF(nx + half_d + 2.0 + sx, cur_y + 10.0))
            p.drawLine(QPointF(nx + half_d + 2.0 + sx, cur_y), QPointF(nx - half_d - 2.0 + sx, cur_y + 10.0))
            cur_y += step_y
        p.restore()

        p.setPen(QPen(QColor(136, 26, 54, 210), 2.4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawLine(QPointF(nx + half_d + sway_top, net_top_y - 4.0), QPointF(nx + half_d, fy - 12.0))
        p.setPen(QPen(QColor(204, 34, 74, 240), 3.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawLine(QPointF(nx - half_d + sway_top, net_top_y), QPointF(nx - half_d, fy + 4.0))

        tape = QPainterPath()
        tape.moveTo(nx - half_d + sway_top - 1.5, net_top_y - 2.0)
        tape.lineTo(nx + half_d + sway_top + 1.5, net_top_y - 6.0)
        tape.lineTo(nx + half_d + sway_top + 1.5, net_top_y + 2.5)
        tape.lineTo(nx - half_d + sway_top - 1.5, net_top_y + 6.5)
        tape.closeSubpath()
        p.setPen(QPen(QColor(82, 22, 42, 220), 1.3))
        p.setBrush(QColor(255, 244, 228, 242))
        p.drawPath(tape)

        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(248, 212, 138, 240))
        p.drawEllipse(QPointF(nx - half_d + sway_top, net_top_y - 3.5), 2.8, 2.8)
        p.drawEllipse(QPointF(nx + half_d + sway_top, net_top_y - 7.5), 2.4, 2.4)

        if self._banner_text:
            bw = 360.0 if self._banner_persist else 258.0
            bh = 36.0
            bx = max(14.0, min(self._fixed_w - bw - 14.0, nx - bw * 0.5))
            by = max(14.0, min(net_top_y - bh - 12.0, 28.0))
            pill = QRectF(bx, by, bw, bh)
            paint_gothic_card(p, pill, radius=11.0, show_bow=False)
            txt_c = QColor(255, 168, 186) if self._banner_accent == "crimson" else QColor(255, 224, 152)
            p.setPen(txt_c)
            p.setFont(self._font_banner_lg if self._banner_persist else self._font_banner_sm)
            p.drawText(pill, Qt.AlignmentFlag.AlignCenter, self._banner_text)

        p.end()


class ShuttlecockWindow(QWidget):
    """80x80 click-through feathered badminton shuttlecock rotating cork-first with style FX."""

    SIZE = 80

    def __init__(self) -> None:
        super().__init__(None)
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.NoDropShadowWindowHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setFixedSize(self.SIZE, self.SIZE)

        self.gx = 500.0
        self.gy = 300.0
        self.vx = 0.0
        self.vy = 0.0
        self.angle_deg = -35.0
        self.is_smash = False
        self.fx_style = "normal"    # "normal" | "smash" | "ultimate" | "blood_moon"
        self.trail: Deque[Tuple[float, float]] = deque(maxlen=11)

    def showEvent(self, event) -> None:  # type: ignore[override]
        super().showEvent(event)
        disable_win11_dwm_frame(self)
        _make_click_through(self)

    def resizeEvent(self, event) -> None:  # type: ignore[override]
        super().resizeEvent(event)
        if self.width() != self.SIZE or self.height() != self.SIZE:
            enforce_fixed_widget_size(self, self.SIZE, self.SIZE)
            QTimer.singleShot(0, lambda: enforce_fixed_widget_size(self, self.SIZE, self.SIZE))

    def sync_pos(self) -> None:
        half = self.SIZE * 0.5
        self.move(int(round(self.gx - half)), int(round(self.gy - half)))
        self.update()

    def paintEvent(self, _event) -> None:  # type: ignore[override]
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        cx, cy = self.SIZE * 0.5, self.SIZE * 0.5

        pts = list(self.trail)
        if self.fx_style == "ultimate":
            trail_rgb, base_r = (255, 232, 118), 5.6
        elif self.fx_style == "blood_moon":
            trail_rgb, base_r = (255, 76, 128), 5.2
        elif self.is_smash or self.fx_style == "smash":
            trail_rgb, base_r = (255, 212, 120), 4.6
        else:
            trail_rgb, base_r = (255, 118, 152), 3.2

        for idx, (tx, ty) in enumerate(pts[:-1]):
            frac = (idx + 1) / max(1, len(pts))
            lx = cx + max(-32.0, min(32.0, tx - self.gx))
            ly = cy + max(-32.0, min(32.0, ty - self.gy))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(trail_rgb[0], trail_rgb[1], trail_rgb[2], int(145 * frac)))
            painter.drawEllipse(QPointF(lx, ly), base_r * frac, base_r * frac)

        painter.save()
        painter.translate(cx, cy)
        painter.rotate(self.angle_deg)

        glow_r = 32.0 if self.fx_style in ("ultimate", "blood_moon") else (26.0 if self.is_smash else 19.0)
        glow = QRadialGradient(0.0, 0.0, glow_r)
        if self.fx_style == "ultimate":
            glow.setColorAt(0.0, QColor(255, 250, 198, 240))
            glow.setColorAt(0.45, QColor(255, 206, 72, 180))
            glow.setColorAt(1.0, QColor(255, 172, 42, 0))
        elif self.fx_style == "blood_moon":
            glow.setColorAt(0.0, QColor(255, 196, 216, 225))
            glow.setColorAt(0.50, QColor(220, 20, 82, 165))
            glow.setColorAt(1.0, QColor(140, 12, 58, 0))
        elif self.is_smash or self.fx_style == "smash":
            glow.setColorAt(0.0, QColor(255, 232, 166, 200))
            glow.setColorAt(0.55, QColor(246, 58, 102, 125))
            glow.setColorAt(1.0, QColor(246, 58, 102, 0))
        else:
            glow.setColorAt(0.0, QColor(255, 242, 246, 145))
            glow.setColorAt(0.6, QColor(238, 72, 112, 68))
            glow.setColorAt(1.0, QColor(238, 72, 112, 0))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(glow)
        painter.drawEllipse(QPointF(0.0, 0.0), glow_r, glow_r)

        ink = QColor(51, 27, 36)
        feathers = QPainterPath()
        feathers.moveTo(2.0, -4.5)
        feathers.lineTo(-16.0, -12.5)
        feathers.lineTo(-18.5, 0.0)
        feathers.lineTo(-16.0, 12.5)
        feathers.lineTo(2.0, 4.5)
        feathers.closeSubpath()
        painter.setPen(QPen(ink, 2.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        painter.setBrush(QColor(255, 248, 224) if self.fx_style == "ultimate" else QColor(252, 248, 250))
        painter.drawPath(feathers)

        painter.setPen(QPen(QColor(216, 198, 208), 1.0))
        for vy in (-8.5, -4.0, 0.0, 4.0, 8.5):
            painter.drawLine(QPointF(0.5, vy * 0.45), QPointF(-16.5, vy))

        painter.setPen(QPen(ink, 1.6))
        painter.setBrush(QColor(246, 186, 48) if self.fx_style == "ultimate" else QColor(220, 32, 74))
        painter.drawRoundedRect(QRectF(0.0, -5.2, 4.5, 10.4), 1.5, 1.5)

        painter.setPen(QPen(ink, 2.0))
        painter.setBrush(QColor(255, 236, 204))
        painter.drawEllipse(QPointF(5.5, 0.0), 5.2, 5.0)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(255, 252, 246, 210))
        painter.drawEllipse(QPointF(6.5, -1.6), 1.9, 1.4)
        painter.restore()
        painter.end()


class PlayerHomuWindow(QWidget):
    """Playable keyboard-controlled animated HOMU avatar on player's left half-court."""

    WIDTH = 276
    HEIGHT = 252
    LOCAL_CX = 104.0
    LOCAL_FOOT_Y = 192.0

    def __init__(self) -> None:
        super().__init__(None)
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.NoDropShadowWindowHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setFixedSize(self.WIDTH, self.HEIGHT)

        self.gx = 420.0
        self.foot_y = 980.0
        self.vx = 0.0
        self.vy = 0.0
        self.on_ground = True
        self.min_x = 104.0
        self.max_x = 924.0
        self.floor_y = 980.0
        self.clamped_at_net = False

        self._dash_timer = 0.0
        self._dash_cd = 0.0
        self._dash_dir = 1
        self._emote_until = 0.0

        self.anim_state = HomuAnimState()
        self._sync_move()

    @property
    def gy(self) -> float:
        return self.foot_y - 46.0

    def showEvent(self, event) -> None:  # type: ignore[override]
        super().showEvent(event)
        disable_win11_dwm_frame(self)
        _make_click_through(self)

    def resizeEvent(self, event) -> None:  # type: ignore[override]
        super().resizeEvent(event)
        if self.width() != self.WIDTH or self.height() != self.HEIGHT:
            enforce_fixed_widget_size(self, self.WIDTH, self.HEIGHT)
            QTimer.singleShot(0, lambda: enforce_fixed_widget_size(self, self.WIDTH, self.HEIGHT))

    def set_bounds(self, min_x: float, max_x: float, floor_y: float) -> None:
        self.min_x = float(min_x)
        self.max_x = max(self.min_x, float(max_x))
        self.floor_y = float(floor_y)
        self.clamped_at_net = False

    def _clamp_target_x(self, raw_x: float) -> float:
        self.clamped_at_net = raw_x > (self.max_x + 4.0)
        return max(self.min_x, min(self.max_x, raw_x))

    def reset_to_floor(self, start_x: float) -> None:
        self.gx = self._clamp_target_x(start_x)
        self.foot_y = self.floor_y
        self.vx = 0.0
        self.vy = 0.0
        self.on_ground = True
        self._dash_timer = 0.0
        self._dash_cd = 0.0
        self._emote_until = 0.0
        self.clamped_at_net = False
        self.anim_state = HomuAnimState(facing=1, on_ground=True, profile_amt=0.24)
        self._sync_move()
        self.update()

    def strike_point(self) -> Tuple[float, float]:
        """Return world coordinates of HOMU's raised racket sweet spot."""
        return self.gx + 28.0, self.foot_y - 68.0

    def trigger_swing(self, power: float = 0.0) -> None:
        self.anim_state.swing_flash = 1.0
        self.anim_state.swing_power = max(0.0, min(1.0, float(power)))
        self.anim_state.facing = 1
        self.update()

    def trigger_dash(self, move_dir: int) -> bool:
        if self._dash_cd > 0.0 or self._dash_timer > 0.0:
            return False
        self._dash_dir = move_dir if move_dir != 0 else self.anim_state.facing
        self._dash_timer = HOMU_DASH_DUR
        self._dash_cd = HOMU_DASH_CD
        self.vx = float(self._dash_dir) * HOMU_DASH_SPEED
        self.anim_state.facing = self._dash_dir
        return True

    def set_emote(self, emote: str, duration: float = 1.2) -> None:
        self.anim_state.emote = emote
        self._emote_until = time.time() + max(0.2, float(duration))
        self.update()

    def _sync_move(self) -> None:
        self.move(int(round(self.gx - self.LOCAL_CX)), int(round(self.foot_y - self.LOCAL_FOOT_Y)))

    def step_physics(
        self,
        dt: float,
        move_dir: int,
        jump_pressed: bool,
        shuttle_gx: float,
        shuttle_gy: float,
        charging: bool,
        charge_level: float,
        aim_mode: str,
    ) -> None:
        dt = max(0.002, min(0.045, float(dt)))
        now = time.time()

        if self._dash_cd > 0.0:
            self._dash_cd = max(0.0, self._dash_cd - dt)
        if self._dash_timer > 0.0:
            self._dash_timer = max(0.0, self._dash_timer - dt)
            self.vx = float(self._dash_dir) * HOMU_DASH_SPEED
        elif move_dir != 0:
            max_s = HOMU_MAX_SPEED * (0.72 if (charging and self.on_ground) else 1.0)
            target_vx = float(move_dir) * max_s
            delta = target_vx - self.vx
            step = HOMU_ACCEL * dt
            self.vx = target_vx if abs(delta) <= step else (self.vx + math.copysign(step, delta))
        else:
            step = HOMU_DECEL * dt
            self.vx = 0.0 if abs(self.vx) <= step else (self.vx - math.copysign(step, self.vx))

        raw_nx = self.gx + self.vx * dt
        self.clamped_at_net = raw_nx >= self.max_x and (move_dir > 0 or self.vx > 20.0)
        self.gx = max(self.min_x, min(self.max_x, raw_nx))
        if (self.gx <= self.min_x and self.vx < 0.0) or (self.gx >= self.max_x and self.vx > 0.0):
            self.vx = 0.0

        if jump_pressed and self.on_ground:
            self.vy = HOMU_JUMP_VEL
            self.on_ground = False

        was_on_ground = self.on_ground
        if not self.on_ground:
            self.vy += HOMU_GRAVITY * dt
            self.foot_y += self.vy * dt
            if self.foot_y >= self.floor_y:
                if not was_on_ground and self.vy > 180.0:
                    self.anim_state.land_squash = 1.0
                self.foot_y = self.floor_y
                self.vy = 0.0
                self.on_ground = True

        # Update multi-pose animation parameters
        st = self.anim_state
        st.vx = self.vx
        st.vy = self.vy
        st.on_ground = self.on_ground
        st.altitude = max(0.0, self.floor_y - self.foot_y)
        st.dash_timer = self._dash_timer
        st.dash_ready = 1.0 - min(1.0, self._dash_cd / HOMU_DASH_CD)
        st.charge = float(charge_level) if charging else 0.0
        st.aim_mode = aim_mode

        if st.swing_flash > 0.0:
            st.swing_flash = max(0.0, st.swing_flash - dt * 4.4)
        if st.land_squash > 0.0:
            st.land_squash = max(0.0, st.land_squash - dt * 5.2)

        if st.charge > 0.01 or st.swing_flash > 0.05:
            st.facing = 1
        elif self.vx < -45.0:
            st.facing = -1
        elif self.vx > 45.0:
            st.facing = 1
        else:
            st.facing = 1

        target_prof = 0.90 if (abs(self.vx) > 65.0 or self._dash_timer > 0.0) else 0.24
        st.profile_amt += (target_prof - st.profile_amt) * min(1.0, dt * 12.0)

        if self.on_ground and abs(self.vx) > 30.0:
            st.run_phase += dt * max(6.5, abs(self.vx) * 0.046)
        st.idle_phase += dt

        dx_l = shuttle_gx - self.gx
        dy_l = shuttle_gy - (self.foot_y - 52.0)
        d_len = max(1.0, math.hypot(dx_l, dy_l))
        st.look_dx = dx_l / d_len
        st.look_dy = dy_l / d_len

        if self._emote_until > 0.0 and now >= self._emote_until:
            self._emote_until = 0.0
            st.emote = "normal"

        self._sync_move()
        self.update()

    def paintEvent(self, _event) -> None:  # type: ignore[override]
        p = QPainter(self)
        paint_animated_homu(p, self.LOCAL_CX, self.LOCAL_FOOT_Y, self.anim_state, scale=1.0)
        p.end()


PlayerRacketWindow = PlayerHomuWindow


class BadmintonHudWindow(QWidget):
    """Clickable top-center First-to-7 scoreboard HUD with difficulty, focus-lock, rematch & exit."""

    WIDTH = 760
    HEIGHT = 58

    def __init__(
        self,
        on_stop: Callable[[], None],
        on_rematch: Optional[Callable[[], None]] = None,
        on_cycle_difficulty: Optional[Callable[[], None]] = None,
        on_toggle_mouse_lock: Optional[Callable[[], None]] = None,
    ) -> None:
        super().__init__(None)
        self._on_stop = on_stop
        self._on_rematch = on_rematch
        self._on_cycle_difficulty = on_cycle_difficulty
        self._on_toggle_mouse_lock = on_toggle_mouse_lock
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.NoDropShadowWindowHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setFixedSize(self.WIDTH, self.HEIGHT)

        lay = QHBoxLayout(self)
        lay.setContentsMargins(16, 12, 14, 12)
        lay.setSpacing(7)

        self._score_lbl = QLabel("🏸 抢7赛 · 吼姆 0 : 0 月下 · 连拍 0 · 最高 0")
        self._score_lbl.setStyleSheet("color: #FFE0A6; font-size: 12px; font-weight: 700; background: transparent;")
        lay.addWidget(self._score_lbl, 1)

        self._state_lbl = QLabel("A/D走位 · W跳 · 空格蓄力")
        self._state_lbl.setStyleSheet("color: #F4C8D8; font-size: 11px; background: transparent;")
        lay.addWidget(self._state_lbl)

        self._diff_btn = QPushButton("标准")
        self._diff_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._diff_btn.setToolTip("切换难度：休闲 / 标准 / 血月")
        self._diff_btn.clicked.connect(lambda: self._on_cycle_difficulty() if self._on_cycle_difficulty else None)
        lay.addWidget(self._diff_btn)

        self._lock_btn = QPushButton("🔒 控屏")
        self._lock_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._lock_btn.setToolTip("Tab 切换游戏独占按键 / 释放桌面点击")
        self._lock_btn.clicked.connect(lambda: self._on_toggle_mouse_lock() if self._on_toggle_mouse_lock else None)
        lay.addWidget(self._lock_btn)

        self._rematch_btn = QPushButton("🔄 再来一局")
        self._rematch_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._rematch_btn.clicked.connect(lambda: self._on_rematch() if self._on_rematch else None)
        lay.addWidget(self._rematch_btn)

        stop_btn = QPushButton("✕ 结束")
        stop_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        stop_btn.setStyleSheet(
            "QPushButton { background: rgba(178, 28, 66, 225); color: #FFF2F6; border: 1px solid #F6CF8C; "
            "border-radius: 7px; padding: 3px 9px; font-size: 11px; font-weight: 700; }"
            "QPushButton:hover { background: rgba(216, 40, 84, 245); }"
        )
        stop_btn.clicked.connect(self._on_stop)
        lay.addWidget(stop_btn)
        self.set_difficulty_label("标准")
        self.set_mouse_locked(True)
        self.set_match_over(False)

    def showEvent(self, event) -> None:  # type: ignore[override]
        super().showEvent(event)
        disable_win11_dwm_frame(self)

    def resizeEvent(self, event) -> None:  # type: ignore[override]
        super().resizeEvent(event)
        if self.width() != self.WIDTH or self.height() != self.HEIGHT:
            enforce_fixed_widget_size(self, self.WIDTH, self.HEIGHT)
            QTimer.singleShot(0, lambda: enforce_fixed_widget_size(self, self.WIDTH, self.HEIGHT))

    def place_top(self, geo: QRect) -> None:
        x = int(geo.center().x() - self.WIDTH * 0.5)
        y = int(geo.top() + 10)
        self.move(x, y)

    def set_difficulty_label(self, label: str) -> None:
        is_bm = label == "血月"
        bg = "rgba(154, 22, 56, 230)" if is_bm else "rgba(74, 26, 46, 200)"
        self._diff_btn.setText(label)
        self._diff_btn.setStyleSheet(
            f"QPushButton {{ background: {bg}; color: #FFE4AC; border: 1px solid rgba(246, 207, 140, 170); "
            "border-radius: 7px; padding: 3px 8px; font-size: 11px; font-weight: 700; }"
            "QPushButton:hover { background: rgba(188, 36, 76, 240); }"
        )

    def set_mouse_locked(self, locked: bool) -> None:
        self._lock_btn.setText("🔒 控屏" if locked else "🔓 桌面")
        bg = "rgba(74, 26, 46, 200)" if locked else "rgba(52, 86, 68, 220)"
        self._lock_btn.setStyleSheet(
            f"QPushButton {{ background: {bg}; color: #F9DCE6; border: 1px solid rgba(246, 207, 140, 145); "
            "border-radius: 7px; padding: 3px 8px; font-size: 11px; font-weight: 600; }"
        )

    def set_match_over(self, is_over: bool) -> None:
        if is_over:
            self._rematch_btn.setStyleSheet(
                "QPushButton { background: rgba(218, 148, 38, 240); color: #2B0D18; border: 1px solid #FFF2C6; "
                "border-radius: 7px; padding: 3px 10px; font-size: 11px; font-weight: 800; }"
                "QPushButton:hover { background: rgba(242, 174, 54, 250); }"
            )
            self._state_lbl.setStyleSheet("color: #FFE082; font-size: 11px; font-weight: 800; background: transparent;")
        else:
            self._rematch_btn.setStyleSheet(
                "QPushButton { background: rgba(74, 26, 46, 200); color: #F9DCE6; border: 1px solid rgba(246, 207, 140, 140); "
                "border-radius: 7px; padding: 3px 8px; font-size: 11px; font-weight: 600; }"
                "QPushButton:hover { background: rgba(112, 34, 62, 235); }"
            )
            self._state_lbl.setStyleSheet("color: #F4C8D8; font-size: 11px; font-weight: 600; background: transparent;")

    def set_score(
        self,
        rally: int,
        p_score: int,
        l_score: int,
        best: int,
        badge: str = "",
        match_point: bool = False,
    ) -> None:
        self._score_lbl.setText(f"🏸 抢7赛 · 吼姆 {p_score} : {l_score} 月下 · 连拍 {rally} · 最高 {best}")
        if badge:
            self._state_lbl.setText(badge)
        if match_point:
            self._state_lbl.setStyleSheet("color: #FFD54F; font-size: 11px; font-weight: 800; background: transparent;")

    def paintEvent(self, _event) -> None:  # type: ignore[override]
        p = QPainter(self)
        paint_gothic_card(p, QRectF(2, 4, self.width() - 4, self.height() - 6), radius=12.0, show_bow=False)
        p.end()


class DesktopBadmintonSession(QObject):
    """Orchestrates 60 Hz badminton court, keyboard HOMU kinematics, directional charge swings & AI."""

    def __init__(
        self,
        on_player_hit: Optional[Callable[[int, bool, bool], None]] = None,
        on_luna_hit: Optional[Callable[[int, bool], None]] = None,
        on_point_scored: Optional[Callable[[bool, int, int, int], None]] = None,
        on_stopped: Optional[Callable[[], None]] = None,
        on_net_touch: Optional[Callable[[bool], None]] = None,
        on_match_finished: Optional[Callable[[bool, int, int, int], None]] = None,
        on_charge_max: Optional[Callable[[], None]] = None,
        on_raise_pet: Optional[Callable[[], None]] = None,
        on_difficulty_changed: Optional[Callable[[str], None]] = None,
    ) -> None:
        super().__init__(None)
        self._on_player_hit = on_player_hit
        self._on_luna_hit = on_luna_hit
        self._on_point_scored = on_point_scored
        self._on_stopped = on_stopped
        self._on_net_touch = on_net_touch
        self._on_match_finished = on_match_finished
        self._on_charge_max = on_charge_max
        self._on_raise_pet = on_raise_pet
        self._on_difficulty_changed = on_difficulty_changed

        self.input_shield = BadmintonInputShield(
            on_left_press=self.start_charge,
            on_left_release=self.release_swing,
            on_right_press=lambda: self.trigger_drop_swing(True),
            on_right_release=lambda: self.trigger_drop_swing(False),
            on_key_escape=self.stop,
            on_key_rematch=self.rematch,
            on_toggle_lock=self.toggle_mouse_lock,
            on_dash=self.trigger_dash,
            on_drop_press=lambda: self.trigger_drop_swing(True),
            on_drop_release=lambda: self.trigger_drop_swing(False),
            on_focus_lost=self._cancel_held_inputs,
        )
        self.court = BadmintonCourtWindow()
        self.shuttle = ShuttlecockWindow()
        self.homu = PlayerHomuWindow()
        self.racket = self.homu
        self.hud = BadmintonHudWindow(
            on_stop=self.stop,
            on_rematch=self.rematch,
            on_cycle_difficulty=self.cycle_difficulty,
            on_toggle_mouse_lock=self.toggle_mouse_lock,
        )

        self._active = False
        self._show_windows = True
        self._mouse_locked = True
        self._difficulty = "normal"
        self._geo = QRect(0, 0, 1920, 1040)
        self._state = "idle"
        self._server = "luna"
        self._last_hitter = "luna"
        self._rally = 0
        self._player_score = 0
        self._luna_score = 0
        self._best_rally = 0
        self._serve_due_ts = 0.0
        self._player_serve_auto_ts = 0.0
        self._player_hit_cd = 0.0
        self._luna_hit_cd = 0.0
        self._luna_react_ts = 0.0
        self._luna_aim_err = 0.0
        self._last_pet_cx = 1400.0
        self._last_pet_cy = 820.0
        self._last_step_ts = time.perf_counter()

        # Swing timing, charge, drop & hit-stop
        self._charging = False
        self._charge_level = 0.0
        self._charge_started_ts = 0.0
        self._charge_max_notified = False
        self._swing_window_until = 0.0
        self._swing_window_charge = 0.0
        self._swing_window_aim = "drive"
        self._drop_window_until = 0.0
        self._right_drop_held = False
        self._hitstop_left = 0.0

        # O(1) ballistic landing prediction cache (invalidated per shot & direct shuttle mutation)
        self._shot_seq = 0
        self._pred_shot_seq = -1
        self._pred_expected_gx = 0.0
        self._pred_expected_vx = 0.0
        self._pred_map: Dict[int, float] = {}

        self._timer = QTimer(self)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self._tick)

    @property
    def is_active(self) -> bool:
        return self._active

    @property
    def state(self) -> str:
        return self._state

    @property
    def server(self) -> str:
        return self._server

    @property
    def last_hitter(self) -> str:
        return self._last_hitter

    @property
    def rally(self) -> int:
        return self._rally

    @property
    def player_score(self) -> int:
        return self._player_score

    @property
    def luna_score(self) -> int:
        return self._luna_score

    @property
    def charge_level(self) -> float:
        return self._charge_level

    @property
    def difficulty(self) -> str:
        return self._difficulty

    @property
    def mouse_locked(self) -> bool:
        return self._mouse_locked

    @property
    def net_x(self) -> float:
        return float(self._geo.center().x())

    @property
    def net_top_y(self) -> float:
        _, _, floor_y = self.court_bounds()
        return floor_y - NET_HEIGHT

    def court_bounds(self) -> Tuple[float, float, float]:
        """Return `(court_left, court_right, floor_y)` inside active screen geometry."""
        court_left = float(self._geo.left() + 72)
        court_right = float(self._geo.right() - 72)
        floor_y = float(self._geo.bottom() - 22)
        return court_left, court_right, floor_y

    def luna_home_x(self) -> float:
        _, court_right, _ = self.court_bounds()
        return self.net_x + (court_right - self.net_x) * 0.54

    def luna_speed(self) -> float:
        return float(DIFFICULTY_PROFILES[self._difficulty]["speed"])

    def luna_accel(self) -> float:
        return float(DIFFICULTY_PROFILES[self._difficulty]["accel"])

    def luna_smash_chance(self) -> float:
        return float(DIFFICULTY_PROFILES[self._difficulty]["smash_prob"])

    def shuttle_pos(self) -> QPointF:
        return QPointF(self.shuttle.gx, self.shuttle.gy)

    def set_luna_pos(self, pet_cx: float, pet_cy: float) -> None:
        self._last_pet_cx = max(self.net_x + 56.0, float(pet_cx))
        self._last_pet_cy = float(pet_cy)

    def can_luna_react(self, now: Optional[float] = None) -> bool:
        t = time.time() if now is None else float(now)
        return t >= self._luna_react_ts

    def luna_aim_error(self) -> float:
        return self._luna_aim_err

    def can_luna_hit(self, now: Optional[float] = None) -> bool:
        t = time.time() if now is None else float(now)
        return self._active and self._state == "rally" and self._last_hitter == "player" and t >= self._luna_hit_cd

    def needs_luna_serve(self, now: Optional[float] = None) -> bool:
        t = time.time() if now is None else float(now)
        return self._active and self._state == "serve_pause" and self._server == "luna" and t >= self._serve_due_ts

    def set_difficulty(self, diff: str) -> None:
        if diff not in DIFFICULTY_PROFILES:
            diff = "normal"
        self._difficulty = diff
        self.hud.set_difficulty_label(str(DIFFICULTY_PROFILES[diff]["label"]))
        if self._active:
            self.court.show_banner(f"难度：{DIFFICULTY_PROFILES[diff]['label']}模式", accent="gold", duration=1.1)
            if self._mouse_locked and self._show_windows:
                self.input_shield.setFocus()
        if self._on_difficulty_changed:
            self._on_difficulty_changed(diff)

    def cycle_difficulty(self) -> str:
        idx = DIFFICULTY_ORDER.index(self._difficulty)
        nxt = DIFFICULTY_ORDER[(idx + 1) % len(DIFFICULTY_ORDER)]
        self.set_difficulty(nxt)
        return nxt

    def set_mouse_locked(self, locked: bool) -> None:
        self._mouse_locked = bool(locked)
        self.hud.set_mouse_locked(self._mouse_locked)
        if not self._active or not self._show_windows:
            return
        if self._mouse_locked:
            self._raise_layers()
        else:
            self._cancel_held_inputs()
            self.input_shield.hide()

    def toggle_mouse_lock(self) -> bool:
        self.set_mouse_locked(not self._mouse_locked)
        return self._mouse_locked

    def _raise_layers(self) -> None:
        if not self._show_windows:
            return
        if self._mouse_locked:
            self.input_shield.show()
            self.input_shield.raise_()
            self.input_shield.activateWindow()
            self.input_shield.setFocus()
        self.court.show()
        self.court.raise_()
        if self._on_raise_pet:
            self._on_raise_pet()
        self.homu.show()
        self.homu.raise_()
        self.shuttle.show()
        self.shuttle.raise_()
        self.hud.show()
        self.hud.raise_()

    def _cancel_held_inputs(self) -> None:
        self._charging = False
        self._charge_level = 0.0
        self._charge_max_notified = False
        self._right_drop_held = False
        self.homu.anim_state.charge = 0.0

    def _resolve_aim_mode(self, charge: float = 0.0, force_drop: bool = False) -> str:
        if force_drop or self._right_drop_held:
            return "drop"
        if self.input_shield.down_held() or not self.homu.on_ground:
            return "smash"
        mv = self.input_shield.move_dir()
        if mv < 0:
            return "clear"
        if mv > 0 or charge >= 0.35:
            return "drive"
        return "clear"

    def trigger_dash(self) -> None:
        if not self._active or self._state in ("idle", "match_over"):
            return
        self.homu.trigger_dash(self.input_shield.move_dir())

    def trigger_drop_swing(self, held: bool) -> None:
        self._right_drop_held = bool(held)
        if not held or not self._active or self._state in ("idle", "match_over"):
            return
        self._charging = False
        self._charge_level = 0.0
        self._charge_max_notified = False
        self.homu.trigger_swing(power=0.35)
        now = time.time()
        if self._state == "player_serve":
            self.launch_player_serve(charge=0.0, aim_mode="drop")
            return
        if self._state == "rally":
            self._drop_window_until = now + 0.22
            if (
                self._last_hitter != "player"
                and now >= self._player_hit_cd
                and self._in_homu_strike_zone(self.shuttle.gx, self.shuttle.gy, reach_pad=18.0)
            ):
                self._drop_window_until = 0.0
                self._handle_player_racket_hit(now, charge=0.0, perfect_release=False, aim_mode="drop")

    def start_charge(self) -> None:
        if not self._active or self._state in ("idle", "match_over"):
            return
        self._charging = True
        self._charge_level = 0.0
        self._charge_started_ts = time.time()
        self._charge_max_notified = False

    def release_swing(self) -> None:
        if not self._active:
            return
        pwr = self._charge_level
        aim = self._resolve_aim_mode(charge=pwr, force_drop=False)
        self._charging = False
        self._charge_level = 0.0
        self._charge_max_notified = False
        self.homu.trigger_swing(power=pwr)
        now = time.time()
        if self._state == "player_serve":
            self.launch_player_serve(charge=pwr, aim_mode=aim)
            return
        if self._state == "rally":
            self._swing_window_until = now + 0.22
            self._swing_window_charge = pwr
            self._swing_window_aim = aim
            if (
                self._last_hitter != "player"
                and now >= self._player_hit_cd
                and self._in_homu_strike_zone(self.shuttle.gx, self.shuttle.gy, reach_pad=18.0)
            ):
                self._swing_window_until = 0.0
                self._handle_player_racket_hit(
                    now,
                    charge=pwr,
                    perfect_release=(pwr >= 0.55),
                    aim_mode=aim,
                )

    def _in_homu_strike_zone(self, gx: float, gy: float, reach_pad: float = 0.0) -> bool:
        """Strict half-court capsule hitbox around HOMU + raised racket."""
        if gx > (self.net_x + 4.0):
            return False
        dx = gx - self.homu.gx
        dy = gy - self.homu.foot_y
        return (-56.0 - reach_pad) <= dx <= (88.0 + reach_pad) and (-155.0 - reach_pad) <= dy <= 18.0

    def start(
        self,
        screen_geo: QRect,
        pet_cx: float,
        pet_cy: float,
        best_rally: int = 0,
        show_windows: bool = True,
    ) -> None:
        self._geo = QRect(screen_geo)
        self._active = True
        self._show_windows = bool(show_windows)
        self._mouse_locked = True
        self._rally = 0
        self._player_score = 0
        self._luna_score = 0
        self._best_rally = max(0, int(best_rally))
        self._server = "luna"
        self._last_pet_cx = max(self.net_x + 72.0, float(pet_cx))
        self._last_pet_cy = float(pet_cy)
        self._player_hit_cd = 0.0
        self._luna_hit_cd = 0.0
        self._luna_react_ts = 0.0
        self._luna_aim_err = 0.0
        self._swing_window_until = 0.0
        self._drop_window_until = 0.0
        self._hitstop_left = 0.0
        self._cancel_held_inputs()
        self.input_shield.clear_keys()
        self._last_step_ts = time.perf_counter()

        court_left, court_right, floor_y = self.court_bounds()
        self.input_shield.configure(self._geo)
        self.court.configure(self._geo, self.net_x, floor_y, court_left, court_right, NET_HEIGHT)
        self.court.clear_banner()

        self.homu.set_bounds(
            min_x=court_left + 32.0,
            max_x=self.net_x - 36.0,
            floor_y=floor_y,
        )
        self.homu.reset_to_floor(court_left + (self.net_x - court_left) * 0.45)

        self.hud.place_top(self._geo)
        self.hud.set_mouse_locked(True)
        self.hud.set_difficulty_label(str(DIFFICULTY_PROFILES[self._difficulty]["label"]))
        self.hud.set_match_over(False)
        self.hud.set_score(0, 0, 0, self._best_rally, badge="月下发球！")
        self.serve_from_luna(self._last_pet_cx, self._last_pet_cy)

        if show_windows:
            self._raise_layers()
        if not self._timer.isActive():
            self._timer.start()

    def rematch(self, pet_cx: Optional[float] = None, pet_cy: Optional[float] = None) -> None:
        if not self._active:
            return
        court_left, _, floor_y = self.court_bounds()
        self._player_score = 0
        self._luna_score = 0
        self._rally = 0
        self._server = "luna"
        self._luna_react_ts = 0.0
        self._luna_aim_err = 0.0
        self._swing_window_until = 0.0
        self._drop_window_until = 0.0
        self._hitstop_left = 0.0
        self._cancel_held_inputs()
        self.input_shield.clear_keys()
        self.homu.reset_to_floor(court_left + (self.net_x - court_left) * 0.45)
        if pet_cx is not None:
            self._last_pet_cx = max(self.net_x + 72.0, float(pet_cx))
        if pet_cy is not None:
            self._last_pet_cy = float(pet_cy)
        self.court.clear_banner()
        self.hud.set_match_over(False)
        self.serve_from_luna(self._last_pet_cx, self._last_pet_cy)
        self._raise_layers()

    def stop(self) -> None:
        was_active = self._active
        self._active = False
        self._state = "idle"
        self._timer.stop()
        self._cancel_held_inputs()
        self.input_shield.clear_keys()
        self.court.clear_banner()
        self.input_shield.hide()
        self.court.hide()
        self.shuttle.hide()
        self.homu.hide()
        self.hud.hide()
        # Free multi-megabyte translucent backing stores whenever badminton is closed
        self.input_shield._fixed_w = 1
        self.input_shield._fixed_h = 1
        self.input_shield.setFixedSize(1, 1)
        self.court._bg_cache = None
        self.court._fixed_w = 1
        self.court._fixed_h = 1
        self.court.setFixedSize(1, 1)
        if was_active and self._on_stopped:
            self._on_stopped()

    @staticmethod
    def _solve_shot_velocity(
        start_x: float,
        start_y: float,
        target_x: float,
        floor_y: float,
        net_x: float,
        net_top_y: float,
        vy_init: float,
        min_net_clear: float = 20.0,
        max_vx: float = 1600.0,
    ) -> Tuple[float, float]:
        """Solve exact discrete `(vx, vy)` matching `step_physics` so shots clear the net and hit `target_x`."""
        dx = float(target_x) - float(start_x)
        if abs(dx) < 12.0:
            dx = math.copysign(12.0, net_x - start_x if abs(net_x - start_x) > 1.0 else 1.0)
        vy_cand = float(vy_init)
        dt_sim = 0.016
        best_vx, best_vy = math.copysign(400.0, dx), vy_cand

        for _ in range(9):
            gy = float(start_y)
            vy = vy_cand
            x_unit = 0.0
            drag_x = 1.0
            samples: list[Tuple[float, float]] = [(0.0, gy)]
            for _step in range(210):
                drag_x *= math.exp(-_DRAG_X * dt_sim)
                vy = min(_MAX_FALL, (vy + _GRAVITY * dt_sim) * math.exp(-_DRAG_Y * dt_sim))
                x_unit += drag_x * dt_sim
                gy += vy * dt_sim
                samples.append((x_unit, gy))
                if gy >= floor_y:
                    break
            total_x_unit = max(0.18, x_unit)
            vx_cand = max(-max_vx, min(max_vx, dx / total_x_unit))
            best_vx, best_vy = vx_cand, vy_cand

            # Verify clearance when crossing net_x
            frac_to_net = (net_x - start_x) / dx
            if 0.02 <= frac_to_net <= 0.98:
                req_x_unit = frac_to_net * total_x_unit
                cross_y = start_y
                for idx in range(1, len(samples)):
                    u0, y0 = samples[idx - 1]
                    u1, y1 = samples[idx]
                    if u1 >= req_x_unit:
                        span = max(1e-6, u1 - u0)
                        t = max(0.0, min(1.0, (req_x_unit - u0) / span))
                        cross_y = y0 + (y1 - y0) * t
                        break
                if cross_y <= (net_top_y - min_net_clear):
                    break
                if vy_cand <= -1180.0:
                    break
                vy_cand = max(-1180.0, vy_cand - 125.0)
            else:
                break
        return best_vx, best_vy

    def begin_player_serve(self) -> None:
        self._state = "player_serve"
        self._server = "player"
        self._last_hitter = "luna"
        self._rally = 0
        self._player_serve_auto_ts = time.time() + 8.0
        sx, sy = self.homu.strike_point()
        self.shuttle.gx = sx + 14.0
        self.shuttle.gy = sy - 4.0
        self.shuttle.vx = 0.0
        self.shuttle.vy = 0.0
        self.shuttle.angle_deg = -25.0
        self.shuttle.is_smash = False
        self.shuttle.fx_style = "normal"
        self.shuttle.trail.clear()
        self.shuttle.sync_pos()
        self.court.show_banner("🏸 你的发球！按 空格/左键 发球 · K 短球", accent="gold", duration=2.2)
        self.hud.set_score(0, self._player_score, self._luna_score, self._best_rally, badge="你的发球：空格/左键(蓄力) K轻吊")

    def launch_player_serve(self, charge: float = 0.0, aim_mode: str = "clear") -> None:
        if not self._active:
            return
        _court_left, court_right, floor_y = self.court_bounds()
        nx = self.net_x
        top_net_y = self.net_top_y
        now = time.time()
        charge = max(0.0, min(1.0, float(charge)))
        self._state = "rally"
        self._last_hitter = "player"
        self._player_hit_cd = now + 0.30
        self._luna_hit_cd = now + 0.16
        self._rally = 1
        self._best_rally = max(self._best_rally, self._rally)

        prof = DIFFICULTY_PROFILES[self._difficulty]
        r_lo, r_hi = prof["react"]
        self._luna_react_ts = now + random.uniform(r_lo, r_hi) + 0.05 * charge
        self._luna_aim_err = random.uniform(-prof["err"], prof["err"])

        right_span = max(200.0, court_right - nx)
        if aim_mode == "drop":
            aim_x = nx + random.uniform(100.0, min(185.0, right_span * 0.38))
            vx, vy = self._solve_shot_velocity(
                self.shuttle.gx, self.shuttle.gy, aim_x, floor_y, nx, top_net_y, -740.0, min_net_clear=22.0, max_vx=1200.0
            )
            self.shuttle.vx, self.shuttle.vy = vx, vy
            self.shuttle.is_smash = False
            self.shuttle.fx_style = "normal"
            badge = "🪶 吼姆短球发球！"
        elif charge >= 0.45 or aim_mode == "drive":
            aim_x = court_right - random.uniform(85.0, 180.0)
            vy_req = -760.0 + 180.0 * charge
            vx, vy = self._solve_shot_velocity(
                self.shuttle.gx, self.shuttle.gy, aim_x, floor_y, nx, top_net_y, vy_req, min_net_clear=26.0, max_vx=1380.0
            )
            self.shuttle.vx, self.shuttle.vy = vx, vy
            self.shuttle.is_smash = charge >= 0.45
            self.shuttle.fx_style = "ultimate" if charge >= 0.85 else ("smash" if charge >= 0.45 else "normal")
            badge = "⚡ 平快发球！"
        else:
            aim_x = nx + right_span * random.uniform(0.55, 0.84)
            vy_req = -940.0 - 60.0 * charge
            vx, vy = self._solve_shot_velocity(
                self.shuttle.gx, self.shuttle.gy, aim_x, floor_y, nx, top_net_y, vy_req, min_net_clear=80.0, max_vx=1280.0
            )
            self.shuttle.vx, self.shuttle.vy = vx, vy
            self.shuttle.is_smash = False
            self.shuttle.fx_style = "normal"
            badge = "↗ 高远发球！"

        self._invalidate_prediction_cache()
        self.shuttle.angle_deg = math.degrees(math.atan2(self.shuttle.vy, self.shuttle.vx))
        self.shuttle.sync_pos()
        self.hud.set_score(self._rally, self._player_score, self._luna_score, self._best_rally, badge=badge)
        if self._on_player_hit:
            self._on_player_hit(self._rally, self.shuttle.is_smash, charge >= 0.85)

    def serve_from_luna(self, pet_cx: float, pet_cy: float) -> None:
        court_left, court_right, floor_y = self.court_bounds()
        serve_x = max(self.net_x + 72.0, min(court_right - 36.0, float(pet_cx)))
        self._last_pet_cx = serve_x
        self._last_pet_cy = float(pet_cy)
        self._state = "rally"
        self._server = "luna"
        self._last_hitter = "luna"
        self._rally = 0
        self._luna_hit_cd = time.time() + 0.45
        self._player_hit_cd = time.time() + 0.22

        self.shuttle.gx = serve_x
        self.shuttle.gy = float(pet_cy) - 42.0
        self.shuttle.trail.clear()
        self.shuttle.is_smash = False
        self.shuttle.fx_style = "normal"

        target_x = max(court_left + 85.0, min(self.net_x - 125.0, self.homu.gx + random.uniform(-65.0, 65.0)))
        vx, vy = self._solve_shot_velocity(
            self.shuttle.gx, self.shuttle.gy, target_x, floor_y, self.net_x, self.net_top_y, -930.0, min_net_clear=70.0, max_vx=1240.0
        )
        self.shuttle.vx, self.shuttle.vy = vx, vy
        self._invalidate_prediction_cache()
        self.shuttle.angle_deg = math.degrees(math.atan2(self.shuttle.vy, self.shuttle.vx))
        self.shuttle.sync_pos()
        self.hud.set_score(self._rally, self._player_score, self._luna_score, self._best_rally, badge="月下发球，注意站位~")

    def hit_by_luna(self, pet_cx: float, pet_cy: float, smash: bool = False) -> bool:
        if not self.can_luna_hit():
            return False
        court_left, court_right, floor_y = self.court_bounds()
        sx = max(self.net_x + 56.0, min(court_right - 36.0, float(pet_cx)))
        self._last_pet_cx = sx
        self._last_pet_cy = float(pet_cy)
        self._last_hitter = "luna"
        self._luna_hit_cd = time.time() + 0.35
        self._player_hit_cd = time.time() + 0.16
        self._rally += 1
        self._best_rally = max(self._best_rally, self._rally)

        nx = self.net_x
        top_net_y = self.net_top_y
        left_span = max(200.0, nx - court_left)
        prof = DIFFICULTY_PROFILES[self._difficulty]
        do_drop = (not smash) and (random.random() < float(prof["drop_prob"])) and self.shuttle.gy > top_net_y - 260.0

        if do_drop:
            aim_x = nx - random.uniform(110.0, min(210.0, left_span * 0.36))
            vx, vy = self._solve_shot_velocity(
                self.shuttle.gx, self.shuttle.gy, aim_x, floor_y, nx, top_net_y, -700.0, min_net_clear=22.0, max_vx=1160.0
            )
            self.shuttle.is_smash = False
            self.shuttle.fx_style = "normal"
            self.shuttle.vx, self.shuttle.vy = vx, vy
            badge = f"🪶 月下放网前！({self._rally}拍)"
        elif smash:
            aim_x = court_left + left_span * (0.18 if self.homu.gx > court_left + left_span * 0.45 else 0.56)
            vy_req = -360.0 if self.shuttle.gy < (top_net_y - 80.0) else -640.0
            vx, vy = self._solve_shot_velocity(
                self.shuttle.gx, self.shuttle.gy, aim_x, floor_y, nx, top_net_y, vy_req, min_net_clear=22.0, max_vx=1380.0
            )
            self.shuttle.is_smash = True
            self.shuttle.fx_style = "blood_moon" if self._difficulty == "blood_moon" else "smash"
            self.shuttle.vx, self.shuttle.vy = vx, vy
            badge = f"⚡ 月下扣杀！({self._rally}拍)"
        else:
            deep_x = court_left + random.uniform(75.0, left_span * 0.38)
            mid_x = court_left + left_span * random.uniform(0.42, 0.72)
            aim_x = deep_x if self.homu.gx > court_left + left_span * 0.48 else mid_x
            vx, vy = self._solve_shot_velocity(
                self.shuttle.gx, self.shuttle.gy, aim_x, floor_y, nx, top_net_y, -random.uniform(910.0, 1020.0), min_net_clear=80.0, max_vx=1280.0
            )
            self.shuttle.is_smash = False
            self.shuttle.fx_style = "normal"
            self.shuttle.vx, self.shuttle.vy = vx, vy
            badge = f"🏸 月下高远回击 ({self._rally}拍)"

        self._invalidate_prediction_cache()
        self.shuttle.angle_deg = math.degrees(math.atan2(self.shuttle.vy, self.shuttle.vx))
        self.hud.set_score(self._rally, self._player_score, self._luna_score, self._best_rally, badge=badge)
        if self._on_luna_hit:
            self._on_luna_hit(self._rally, bool(smash))
        return True

    @staticmethod
    def _is_match_won(p_score: int, l_score: int) -> bool:
        return (
            ((p_score >= MATCH_TARGET_POINTS or l_score >= MATCH_TARGET_POINTS) and abs(p_score - l_score) >= 2)
            or p_score >= DEUCE_CAP_POINTS
            or l_score >= DEUCE_CAP_POINTS
        )

    def _award_point(self, player_won: bool, reason: str, now: float) -> None:
        ended_rally = self._rally
        self._best_rally = max(self._best_rally, ended_rally)
        if player_won:
            self._player_score += 1
            self._server = "player"
            self.homu.set_emote("win", 1.3)
        else:
            self._luna_score += 1
            self._server = "luna"
            self.homu.set_emote("miss", 1.3)

        if self._is_match_won(self._player_score, self._luna_score):
            self._state = "match_over"
            self.hud.set_match_over(True)
            if self._player_score > self._luna_score:
                hud_badge = f"🏆 吼姆获胜 {self._player_score}:{self._luna_score}！"
                banner = f"🏆 吼姆赢下本局！ {self._player_score} : {self._luna_score}"
                accent = "gold"
            else:
                hud_badge = f"👑 月下获胜 {self._player_score}:{self._luna_score}！"
                banner = f"👑 月下获胜！ {self._player_score} : {self._luna_score}"
                accent = "crimson"
            self.court.show_banner(banner, accent=accent, persist=True)
            self.hud.set_score(ended_rally, self._player_score, self._luna_score, self._best_rally, badge=hud_badge)
            if self._on_match_finished:
                self._on_match_finished(
                    self._player_score > self._luna_score,
                    self._player_score,
                    self._luna_score,
                    self._best_rally,
                )
            return

        self._state = "serve_pause"
        self._serve_due_ts = now + 1.10

        p, l = self._player_score, self._luna_score
        is_deuce = p >= MATCH_TARGET_POINTS - 1 and l >= MATCH_TARGET_POINTS - 1 and p == l
        p_mp = ((p + 1 >= MATCH_TARGET_POINTS and (p + 1 - l) >= 2) or (p + 1 >= DEUCE_CAP_POINTS)) and p >= l
        l_mp = ((l + 1 >= MATCH_TARGET_POINTS and (l + 1 - p) >= 2) or (l + 1 >= DEUCE_CAP_POINTS)) and l >= p
        match_pt = p_mp or l_mp

        if reason == "out":
            badge = "📣 月下出界，你得分！" if player_won else "📣 出界失分 (OUT)！"
            self.court.show_banner("出界失分 (OUT)！", accent="gold" if player_won else "crimson", duration=1.25)
        elif reason == "net_fault":
            badge = "⚠️ 月下触网，你得分！" if player_won else "⚠️ 触网失分！"
            self.court.show_banner("月下触网失分！" if player_won else "触网失分！", accent="gold" if player_won else "crimson", duration=1.25)
        elif is_deuce:
            badge = f"🔥 平分加赛 DEUCE ({p}:{l})！"
            self.court.show_banner("🔥 平分加赛 DEUCE！", accent="gold", duration=1.4)
        elif match_pt:
            badge = "🔥 你的赛点！" if p_mp else "🔥 月下赛点！"
            self.court.show_banner(badge, accent="gold", duration=1.4)
        else:
            badge = "🎉 吼姆得分！" if player_won else "😈 月下得分~"

        self.hud.set_score(
            ended_rally,
            self._player_score,
            self._luna_score,
            self._best_rally,
            badge=badge,
            match_point=bool(match_pt or is_deuce),
        )
        if self._on_point_scored:
            self._on_point_scored(player_won, ended_rally, self._player_score, self._luna_score)

    def step_physics(self, dt: float) -> None:
        dt = max(0.002, min(0.045, float(dt)))
        top = float(self._geo.top() + 54)
        court_left, court_right, floor = self.court_bounds()
        nx = self.net_x
        top_net_y = self.net_top_y

        prev_gx = self.shuttle.gx
        prev_gy = self.shuttle.gy

        self.shuttle.vx *= math.exp(-_DRAG_X * dt)
        self.shuttle.vy = min(_MAX_FALL, (self.shuttle.vy + _GRAVITY * dt) * math.exp(-_DRAG_Y * dt))
        self.shuttle.gx += self.shuttle.vx * dt
        self.shuttle.gy += self.shuttle.vy * dt
        now = time.time()
        if not (
            math.isfinite(self.shuttle.gx)
            and math.isfinite(self.shuttle.gy)
            and math.isfinite(self.shuttle.vx)
            and math.isfinite(self.shuttle.vy)
        ):
            self._invalidate_prediction_cache()
            self._award_point(player_won=(self._last_hitter == "luna"), reason="out", now=now)
            return

        if self.shuttle.gy <= top:
            self.shuttle.gy = top
            if self.shuttle.vy < 0:
                self.shuttle.vy = abs(self.shuttle.vy) * 0.42

        # Immediate OUT if shuttle leaves visible desktop arena laterally
        if self.shuttle.gx < (self._geo.left() - 12.0) or self.shuttle.gx > (self._geo.right() + 12.0):
            self._award_point(player_won=(self._last_hitter == "luna"), reason="out", now=now)
            return

        # Center badminton net crossing check
        crossed_lr = prev_gx < nx <= self.shuttle.gx
        crossed_rl = prev_gx > nx >= self.shuttle.gx
        if crossed_lr or crossed_rl:
            span = max(1e-5, abs(self.shuttle.gx - prev_gx))
            t_c = max(0.0, min(1.0, abs(nx - prev_gx) / span))
            cross_y = prev_gy + (self.shuttle.gy - prev_gy) * t_c
            if cross_y >= top_net_y - 4.0:
                self.court.trigger_net_shake(1.0)
                if cross_y <= top_net_y + 12.0 and abs(self.shuttle.vx) >= 120.0:
                    self.shuttle.gx = nx + (10.0 if crossed_lr else -10.0)
                    self.shuttle.gy = top_net_y - 4.0
                    self.shuttle.vx *= 0.56
                    self.shuttle.vy = min(self.shuttle.vy, -155.0)
                    self._invalidate_prediction_cache()
                    if self._on_net_touch:
                        self._on_net_touch(False)
                else:
                    self.shuttle.gx = nx - 10.0 if prev_gx < nx else nx + 10.0
                    self.shuttle.gy = min(floor - 6.0, cross_y)
                    self.shuttle.vx = -self.shuttle.vx * 0.22
                    self.shuttle.vy = max(130.0, abs(self.shuttle.vy) * 0.24)
                    self.shuttle.is_smash = False
                    self.shuttle.fx_style = "normal"
                    self.shuttle.angle_deg = math.degrees(math.atan2(self.shuttle.vy, self.shuttle.vx))
                    self.shuttle.sync_pos()
                    if self._on_net_touch:
                        self._on_net_touch(True)
                    self._award_point(player_won=(self._last_hitter == "luna"), reason="net_fault", now=now)
                    return

        spd = math.hypot(self.shuttle.vx, self.shuttle.vy)
        if spd > 18.0:
            self.shuttle.angle_deg = math.degrees(math.atan2(self.shuttle.vy, self.shuttle.vx))
        self.shuttle.trail.append((self.shuttle.gx, self.shuttle.gy))
        self.shuttle.sync_pos()
        if self._pred_shot_seq == self._shot_seq:
            self._pred_expected_gx = self.shuttle.gx
            self._pred_expected_vx = self.shuttle.vx

        # Manual player capsule strike check (strictly left half-court)
        if self._last_hitter != "player" and now >= self._player_hit_cd:
            if now <= self._drop_window_until and self._in_homu_strike_zone(self.shuttle.gx, self.shuttle.gy, reach_pad=18.0):
                self._drop_window_until = 0.0
                self._handle_player_racket_hit(now, charge=0.0, perfect_release=False, aim_mode="drop")
                return
            if now <= self._swing_window_until and self._in_homu_strike_zone(self.shuttle.gx, self.shuttle.gy, reach_pad=18.0):
                self._swing_window_until = 0.0
                self._handle_player_racket_hit(
                    now,
                    charge=self._swing_window_charge,
                    perfect_release=(self._swing_window_charge >= 0.55),
                    aim_mode=self._swing_window_aim,
                )
                return
            if self._charging and self._in_homu_strike_zone(self.shuttle.gx, self.shuttle.gy, reach_pad=0.0):
                pwr = self._charge_level
                aim = self._resolve_aim_mode(charge=pwr, force_drop=False)
                self._charging = False
                self._charge_level = 0.0
                self._charge_max_notified = False
                self.homu.trigger_swing(power=pwr)
                self._handle_player_racket_hit(now, charge=pwr, perfect_release=False, aim_mode=aim)
                return

        if self.shuttle.gy >= floor:
            self.shuttle.gy = floor
            self.shuttle.vx = 0.0
            self.shuttle.vy = 0.0
            self.shuttle.sync_pos()

            if self.shuttle.gx < court_left or self.shuttle.gx > court_right:
                self._award_point(player_won=(self._last_hitter == "luna"), reason="out", now=now)
                return

            self._award_point(player_won=(self.shuttle.gx >= nx), reason="floor", now=now)

    def _handle_player_racket_hit(
        self,
        now: float,
        charge: float = 0.0,
        perfect_release: bool = False,
        aim_mode: str = "drive",
    ) -> None:
        self._last_hitter = "player"
        self._player_hit_cd = now + 0.30
        self._luna_hit_cd = now + 0.14
        self._rally += 1
        self._best_rally = max(self._best_rally, self._rally)
        self.homu.anim_state.swing_flash = 1.0
        self.homu.anim_state.swing_power = max(charge, self.homu.anim_state.swing_power)

        _court_left, court_right, floor_y = self.court_bounds()
        nx = self.net_x
        top_net_y = self.net_top_y
        charge = max(0.0, min(1.0, float(charge)))
        right_span = max(220.0, court_right - nx)

        mid_right = nx + right_span * 0.5
        if self._last_pet_cx >= mid_right:
            open_corner_x = nx + random.uniform(135.0, right_span * 0.42)
        else:
            open_corner_x = court_right - random.uniform(80.0, right_span * 0.30)

        prof = DIFFICULTY_PROFILES[self._difficulty]
        r_lo, r_hi = prof["react"]
        self._luna_react_ts = now + random.uniform(r_lo, r_hi) + 0.08 * charge + (0.04 if not self.homu.on_ground else 0.0)
        err_lim = prof["err"] * (1.0 + 1.15 * charge)
        self._luna_aim_err = random.uniform(-err_lim, err_lim)

        is_max = charge >= 0.78
        if is_max and aim_mode in ("smash", "drive"):
            self._hitstop_left = 0.055

        is_heavy = False
        if aim_mode == "drop":
            aim_x = nx + random.uniform(95.0, min(185.0, right_span * 0.36))
            vx, vy = self._solve_shot_velocity(
                self.shuttle.gx, self.shuttle.gy, aim_x, floor_y, nx, top_net_y, -700.0, min_net_clear=22.0, max_vx=1200.0
            )
            self.shuttle.vx, self.shuttle.vy = vx, vy
            self.shuttle.is_smash = False
            self.shuttle.fx_style = "normal"
            badge = f"🪶 网前轻吊！({self._rally}拍)"
        elif aim_mode == "smash":
            is_heavy = True
            self.shuttle.is_smash = True
            self.shuttle.fx_style = "ultimate" if is_max else "smash"
            above_tape = self.shuttle.gy < (top_net_y - 16.0)
            if (not self.homu.on_ground) or above_tape:
                vy_req = (95.0 * charge) if (is_max and not self.homu.on_ground) else (-180.0 + 210.0 * charge)
                vx, vy = self._solve_shot_velocity(
                    self.shuttle.gx,
                    self.shuttle.gy,
                    open_corner_x,
                    floor_y,
                    nx,
                    top_net_y,
                    vy_req,
                    min_net_clear=18.0,
                    max_vx=1650.0 if is_max else 1480.0,
                )
            else:
                # Below net tape -> execute crisp low piercing drive cleanly over net
                vy_req = -680.0 + 180.0 * charge
                vx, vy = self._solve_shot_velocity(
                    self.shuttle.gx, self.shuttle.gy, open_corner_x, floor_y, nx, top_net_y, vy_req, min_net_clear=24.0, max_vx=1520.0
                )
            if is_max and vx < 1460.0 and above_tape:
                # Ensure MAX smash from high point carries unmistakable raw speed
                vx = min(1680.0, max(1460.0, vx))
            self.shuttle.vx, self.shuttle.vy = vx, vy
            if is_max and not self.homu.on_ground:
                badge = f"🌟 满蓄力飞身跳杀！({self._rally}拍)"
            elif is_max:
                badge = f"⚡ 满蓄力暴扣！({self._rally}拍)"
            else:
                badge = f"⚡ 重扣！({self._rally}拍)"
        elif aim_mode == "drive":
            is_heavy = charge >= 0.40
            self.shuttle.is_smash = is_heavy
            self.shuttle.fx_style = "ultimate" if is_max else ("smash" if is_heavy else "normal")
            aim_x = open_corner_x if charge >= 0.40 else (nx + right_span * random.uniform(0.54, 0.80))
            vy_req = (-640.0 + 230.0 * charge) if self.shuttle.gy < (top_net_y - 45.0) else (-760.0 + 160.0 * charge)
            vx, vy = self._solve_shot_velocity(
                self.shuttle.gx,
                self.shuttle.gy,
                aim_x,
                floor_y,
                nx,
                top_net_y,
                vy_req,
                min_net_clear=24.0,
                max_vx=1540.0 if is_max else 1360.0,
            )
            self.shuttle.vx, self.shuttle.vy = vx, vy
            badge = f"💥 满蓄力极速平抽！({self._rally}拍)" if is_max else (f"→ 蓄力平抽 ({self._rally}拍)" if is_heavy else f"→ 平抽快球 ({self._rally}拍)")
        else:
            depth = 0.58 + 0.30 * charge
            aim_x = nx + right_span * depth
            vx, vy = self._solve_shot_velocity(
                self.shuttle.gx, self.shuttle.gy, aim_x, floor_y, nx, top_net_y, -930.0 - 95.0 * charge, min_net_clear=85.0, max_vx=1280.0
            )
            self.shuttle.is_smash = False
            self.shuttle.fx_style = "smash" if is_max else "normal"
            self.shuttle.vx, self.shuttle.vy = vx, vy
            badge = f"↗ 深场高远球 ({self._rally}拍)"

        self._invalidate_prediction_cache()
        self.shuttle.angle_deg = math.degrees(math.atan2(self.shuttle.vy, self.shuttle.vx))
        self.hud.set_score(self._rally, self._player_score, self._luna_score, self._best_rally, badge=badge)
        if self._on_player_hit:
            self._on_player_hit(self._rally, is_heavy, is_max)

    def _invalidate_prediction_cache(self) -> None:
        self._shot_seq += 1
        self._pred_map.clear()

    def _simulate_landing_x(self, target_y: float) -> float:
        """Forward ballistic simulation matching `step_physics` 1-to-1 with O(1) per-shot cache."""
        gx, gy = self.shuttle.gx, self.shuttle.gy
        vx, vy = self.shuttle.vx, self.shuttle.vy
        ty_key = int(round(float(target_y) / 4.0))
        if (
            self._pred_shot_seq == self._shot_seq
            and ty_key in self._pred_map
            and abs(gx - self._pred_expected_gx) <= 35.0
            and abs(vx - self._pred_expected_vx) <= 45.0
        ):
            return self._pred_map[ty_key]

        if self._pred_shot_seq != self._shot_seq:
            self._pred_map.clear()
            self._pred_shot_seq = self._shot_seq
        self._pred_expected_gx = gx
        self._pred_expected_vx = vx

        top = float(self._geo.top() + 54)
        nx = self.net_x
        top_net_y = self.net_top_y
        step_dt = 0.032

        for _ in range(75):
            prev_gx, prev_gy = gx, gy
            vx *= math.exp(-_DRAG_X * step_dt)
            vy = min(_MAX_FALL, (vy + _GRAVITY * step_dt) * math.exp(-_DRAG_Y * step_dt))
            gx += vx * step_dt
            gy += vy * step_dt
            if gy <= top:
                gy = top
                if vy < 0:
                    vy = abs(vy) * 0.42
            if (prev_gx < nx <= gx) or (prev_gx > nx >= gx):
                span = max(1e-5, abs(gx - prev_gx))
                t_c = max(0.0, min(1.0, abs(nx - prev_gx) / span))
                cross_y = prev_gy + (gy - prev_gy) * t_c
                if cross_y > top_net_y + 12.0:
                    gx = nx - 10.0 if prev_gx < nx else nx + 10.0
                    break
                if cross_y >= top_net_y - 4.0 and abs(vx) >= 120.0:
                    vx *= 0.56
                    vy = min(vy, -155.0)
            if vy > 0 and gy >= target_y:
                break
        self._pred_map[ty_key] = gx
        return gx

    def is_shuttle_going_out(self, target_y: Optional[float] = None) -> bool:
        court_left, court_right, floor_y = self.court_bounds()
        land_x = self._simulate_landing_x(floor_y if target_y is None else float(target_y))
        return land_x < court_left or land_x > court_right

    def predict_landing_x(self, target_y: float) -> float:
        gx = self._simulate_landing_x(target_y)
        court_left, court_right, _ = self.court_bounds()
        return max(court_left + 12.0, min(court_right - 12.0, gx))

    def _tick(self) -> None:
        if not self._active:
            return
        now_perf = time.perf_counter()
        dt = max(0.004, min(0.045, now_perf - self._last_step_ts))
        self._last_step_ts = now_perf

        now = time.time()
        if self._charging:
            if (
                self.input_shield.isVisible()
                and (now - self._charge_started_ts) > 0.12
                and not self.input_shield.is_charge_physically_held()
            ):
                self.release_swing()
            else:
                self._charge_level = min(1.0, self._charge_level + dt / CHARGE_FULL_SEC)
                if self._charge_level >= 0.99 and not self._charge_max_notified:
                    self._charge_max_notified = True
                    if self._on_charge_max:
                        self._on_charge_max()

        aim = self._resolve_aim_mode(charge=self._charge_level, force_drop=self._right_drop_held)
        move_dir = self.input_shield.move_dir()
        jump_req = self.input_shield.consume_jump()
        self.homu.step_physics(
            dt=dt,
            move_dir=move_dir,
            jump_pressed=jump_req,
            shuttle_gx=self.shuttle.gx,
            shuttle_gy=self.shuttle.gy,
            charging=self._charging,
            charge_level=self._charge_level,
            aim_mode=aim,
        )
        if self.homu.clamped_at_net:
            self.court.trigger_boundary_flash()
        self.court.step_visuals(dt)

        if self._hitstop_left > 0.0:
            self._hitstop_left = max(0.0, self._hitstop_left - dt)
            return

        if self._state == "rally":
            self.step_physics(dt)
        elif self._state == "player_serve":
            sx, sy = self.homu.strike_point()
            self.shuttle.gx = sx + 14.0
            self.shuttle.gy = sy - 4.0
            self.shuttle.sync_pos()
            if (not self._charging and now >= self._player_serve_auto_ts) or (
                self._charging and (now - self._charge_started_ts) > 3.5
            ):
                self._cancel_held_inputs()
                self.launch_player_serve(charge=0.0, aim_mode="clear")
        elif self._state == "serve_pause":
            if self._server == "player" and now >= self._serve_due_ts:
                self.begin_player_serve()
            elif self._server == "luna" and now >= self._serve_due_ts + 0.55:
                self.serve_from_luna(self._last_pet_cx, self._last_pet_cy)
