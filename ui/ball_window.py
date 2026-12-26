"""Interactive full-desktop bouncing Crimson Ball toy for Luna to chase & juggle."""

from __future__ import annotations

import ctypes
import math
import random
import time
from collections import deque
from typing import Callable, Deque, Optional, Tuple

from PyQt6.QtCore import QPoint, QPointF, QRectF, Qt, QTimer
from PyQt6.QtGui import QBrush, QColor, QCursor, QMouseEvent, QPainter, QPainterPath, QPen, QRadialGradient
from PyQt6.QtWidgets import QApplication, QWidget

from ui.theme import disable_win11_dwm_frame, enforce_fixed_widget_size


class DesktopBallWindow(QWidget):
    """Lightweight 60Hz translucent desktop orb with gravity, bounces, drag-throw & pet juggle support."""

    SIZE = 84
    RADIUS = 24.0

    def __init__(
        self,
        on_bounce: Optional[Callable[[float], None]] = None,
        on_dismissed: Optional[Callable[[], None]] = None,
    ) -> None:
        super().__init__(None)
        self._on_bounce = on_bounce
        self._on_dismissed = on_dismissed

        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.NoDropShadowWindowHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setFixedSize(self.SIZE, self.SIZE)
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.OpenHandCursor)
        self.setToolTip("左键拖拽/丢出绯红铃球 · 月下会追着接球 · 右键收起")

        self._gx = 420.0
        self._gy = 240.0
        self._vx = 240.0
        self._vy = -380.0
        self._angle = 0.0
        self._spin = 180.0
        self._dragging = False
        self._drag_offset = QPoint()
        self._last_drag_pos = QPointF()
        self._last_drag_ts = 0.0
        self._pet_hit_cooldown_until = 0.0
        self._last_bounce_cb_ts = 0.0
        self._last_step_ts = time.perf_counter()

        self._timer = QTimer(self)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self._tick)

    def showEvent(self, event) -> None:  # type: ignore[override]
        super().showEvent(event)
        disable_win11_dwm_frame(self)

    def resizeEvent(self, event) -> None:  # type: ignore[override]
        super().resizeEvent(event)
        if self.width() != self.SIZE or self.height() != self.SIZE:
            enforce_fixed_widget_size(self, self.SIZE, self.SIZE)
            QTimer.singleShot(0, lambda: enforce_fixed_widget_size(self, self.SIZE, self.SIZE))

    def spawn_near(self, pet_cx: float, pet_cy: float) -> None:
        """Show orb beside Luna with a lively toss upward across desktop."""
        rect = self._screen_bounds()
        side = -1.0 if pet_cx > rect.center().x() else 1.0
        self._gx = max(rect.left() + self.RADIUS, min(rect.right() - self.RADIUS, pet_cx + side * 95.0))
        self._gy = max(rect.top() + self.RADIUS, min(rect.bottom() - self.RADIUS, pet_cy - 65.0))
        self._vx = side * random.uniform(220.0, 340.0)
        self._vy = -random.uniform(430.0, 560.0)
        self._spin = side * 260.0
        self._pet_hit_cooldown_until = time.time() + 0.45
        self._sync_window_pos()
        self.show()
        self.raise_()
        self._last_step_ts = time.perf_counter()
        if not self._timer.isActive():
            self._timer.start()
        self.update()

    def dismiss(self) -> None:
        """Stop physics timer cleanly and hide ball window."""
        self._timer.stop()
        self._dragging = False
        was_visible = self.isVisible()
        self.hide()
        if was_visible and self._on_dismissed:
            self._on_dismissed()

    @property
    def is_dragging(self) -> bool:
        return self._dragging

    def can_pet_hit(self) -> bool:
        return self.isVisible() and not self._dragging and time.time() >= self._pet_hit_cooldown_until

    def kick_by_pet(self, vx: float, vy: float) -> None:
        """Impart upward/lateral impulse when Luna intercepts and juggles the ball."""
        if not self.isVisible() or self._dragging:
            return
        self._vx = max(-760.0, min(760.0, float(vx)))
        self._vy = max(-860.0, min(-280.0, float(vy)))
        self._spin = max(-540.0, min(540.0, self._vx * 1.1))
        self._pet_hit_cooldown_until = time.time() + 0.42
        self._last_step_ts = time.perf_counter()

    def center_global(self) -> QPointF:
        return QPointF(self._gx, self._gy)

    def is_resting(self) -> bool:
        if self._dragging or not self.isVisible():
            return False
        rect = self._screen_bounds()
        near_floor = self._gy >= rect.bottom() - self.RADIUS - 4.0
        return near_floor and abs(self._vx) < 18.0 and abs(self._vy) < 18.0

    def _screen_bounds(self):
        screen = QApplication.screenAt(QPoint(int(self._gx), int(self._gy))) or QApplication.primaryScreen()
        return screen.availableGeometry()

    def _sync_window_pos(self) -> None:
        half = self.SIZE * 0.5
        self.move(int(round(self._gx - half)), int(round(self._gy - half)))

    def _tick(self) -> None:
        now_perf = time.perf_counter()
        dt = max(0.004, min(0.045, now_perf - self._last_step_ts))
        self._last_step_ts = now_perf
        if self._dragging:
            return

        rect = self._screen_bounds()
        left = rect.left() + self.RADIUS
        right = rect.right() - self.RADIUS
        top = rect.top() + self.RADIUS
        bottom = rect.bottom() - self.RADIUS

        self._vy += 1180.0 * dt
        self._gx += self._vx * dt
        self._gy += self._vy * dt
        self._angle = (self._angle + self._spin * dt) % 360.0

        bounced_speed = 0.0
        if self._gx < left:
            self._gx = left
            bounced_speed = max(bounced_speed, abs(self._vx))
            self._vx = abs(self._vx) * 0.84
            self._spin = -self._spin * 0.85
        elif self._gx > right:
            self._gx = right
            bounced_speed = max(bounced_speed, abs(self._vx))
            self._vx = -abs(self._vx) * 0.84
            self._spin = -self._spin * 0.85

        if self._gy < top:
            self._gy = top
            bounced_speed = max(bounced_speed, abs(self._vy))
            self._vy = abs(self._vy) * 0.78
        elif self._gy >= bottom:
            self._gy = bottom
            bounced_speed = max(bounced_speed, abs(self._vy))
            if abs(self._vy) > 95.0:
                self._vy = -abs(self._vy) * 0.76
            else:
                self._vy = 0.0
            self._vx *= math.exp(-1.55 * dt)
            self._spin = self._vx * 1.6
            if abs(self._vx) < 8.0:
                self._vx = 0.0
                self._spin = 0.0

        now = time.time()
        if bounced_speed > 170.0 and now - self._last_bounce_cb_ts >= 0.14:
            self._last_bounce_cb_ts = now
            if self._on_bounce:
                self._on_bounce(bounced_speed)

        self._sync_window_pos()
        self.update()

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.RightButton:
            self.dismiss()
            event.accept()
            return
        if event.button() == Qt.MouseButton.LeftButton:
            self._dragging = True
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            gp = event.globalPosition()
            self._drag_offset = event.globalPosition().toPoint() - self.pos()
            self._last_drag_pos = gp
            self._last_drag_ts = time.perf_counter()
            self._vx = 0.0
            self._vy = 0.0
            event.accept()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if not self._dragging:
            return
        gp = event.globalPosition()
        now = time.perf_counter()
        dt = max(0.008, now - self._last_drag_ts)
        self._vx = max(-1100.0, min(1100.0, (gp.x() - self._last_drag_pos.x()) / dt * 0.75))
        self._vy = max(-1100.0, min(1100.0, (gp.y() - self._last_drag_pos.y()) / dt * 0.75))
        self._last_drag_pos = gp
        self._last_drag_ts = now

        top_left = gp.toPoint() - self._drag_offset
        half = self.SIZE * 0.5
        self._gx = top_left.x() + half
        self._gy = top_left.y() + half
        self.move(top_left)
        self.update()
        event.accept()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self._dragging:
            self._dragging = False
            self.setCursor(Qt.CursorShape.OpenHandCursor)
            if abs(self._vx) < 25.0 and abs(self._vy) < 25.0:
                self._vx = random.uniform(-180.0, 180.0)
                self._vy = -420.0
            self._spin = self._vx * 1.2
            self._last_step_ts = time.perf_counter()
            event.accept()

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        cx, cy = self.SIZE * 0.5, self.SIZE * 0.5
        r = self.RADIUS

        # Subtle halo
        halo = QRadialGradient(cx, cy, r * 1.48)
        halo.setColorAt(0.0, QColor(255, 86, 126, 92))
        halo.setColorAt(0.65, QColor(218, 28, 72, 42))
        halo.setColorAt(1.0, QColor(218, 28, 72, 0))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(halo)
        painter.drawEllipse(QPointF(cx, cy), r * 1.48, r * 1.48)

        painter.save()
        painter.translate(cx, cy)
        painter.rotate(self._angle)

        # Glossy crimson gothic orb body
        body = QRadialGradient(-r * 0.32, -r * 0.35, r * 1.38)
        body.setColorAt(0.0, QColor(255, 188, 206))
        body.setColorAt(0.32, QColor(238, 48, 92))
        body.setColorAt(0.82, QColor(146, 16, 48))
        body.setColorAt(1.0, QColor(78, 8, 26))
        painter.setPen(QPen(QColor(51, 27, 36), 2.2))
        painter.setBrush(QBrush(body))
        painter.drawEllipse(QPointF(0.0, 0.0), r, r)

        # Champagne gold equatorial ribbon + crescent emblem
        painter.setPen(QPen(QColor(246, 212, 138, 220), 2.2))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawArc(QRectF(-r + 2.5, -r * 0.42, (r - 2.5) * 2.0, r * 0.84), 0, 360 * 16)

        star = QPainterPath()
        sr = 7.5
        star.moveTo(0, -sr)
        star.lineTo(sr * 0.3, -sr * 0.3)
        star.lineTo(sr, 0)
        star.lineTo(sr * 0.3, sr * 0.3)
        star.lineTo(0, sr)
        star.lineTo(-sr * 0.3, sr * 0.3)
        star.lineTo(-sr, 0)
        star.lineTo(-sr * 0.3, -sr * 0.3)
        star.closeSubpath()
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(255, 240, 190, 235))
        painter.drawPath(star)

        # Top specular shine
        painter.setBrush(QColor(255, 246, 250, 170))
        painter.drawEllipse(QPointF(-r * 0.34, -r * 0.38), r * 0.24, r * 0.14)
        painter.restore()


class DesktopButterflyWindow(QWidget):
    """64x64 click-through translucent crimson-gold butterfly smoothly following the user's cursor."""

    SIZE = 64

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

        self._gx = 500.0
        self._gy = 400.0
        self._t = 0.0
        self._last_ts = time.perf_counter()

        self._timer = QTimer(self)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self._tick)

    def showEvent(self, event) -> None:  # type: ignore[override]
        super().showEvent(event)
        disable_win11_dwm_frame(self)
        try:
            hwnd = int(self.winId())
            ex_style = ctypes.windll.user32.GetWindowLongW(hwnd, -20)
            ctypes.windll.user32.SetWindowLongW(hwnd, -20, ex_style | 0x08000020)
        except Exception:
            pass

    def resizeEvent(self, event) -> None:  # type: ignore[override]
        super().resizeEvent(event)
        if self.width() != self.SIZE or self.height() != self.SIZE:
            enforce_fixed_widget_size(self, self.SIZE, self.SIZE)
            QTimer.singleShot(0, lambda: enforce_fixed_widget_size(self, self.SIZE, self.SIZE))

    def start(self) -> None:
        gp = QCursor.pos()
        self._gx = float(gp.x())
        self._gy = float(gp.y())
        self._t = 0.0
        self._last_ts = time.perf_counter()
        half = self.SIZE * 0.5
        self.move(int(round(self._gx - half)), int(round(self._gy - half)))
        self.show()
        self.raise_()
        if not self._timer.isActive():
            self._timer.start()
        self.update()

    def stop(self) -> None:
        self._timer.stop()
        self.hide()

    def center_global(self) -> QPointF:
        return QPointF(self._gx, self._gy)

    def _tick(self) -> None:
        now = time.perf_counter()
        dt = max(0.004, min(0.045, now - self._last_ts))
        self._last_ts = now
        self._t += dt

        gp = QCursor.pos()
        alpha = 1.0 - math.exp(-14.0 * dt)
        self._gx += (float(gp.x()) - self._gx) * alpha
        self._gy += (float(gp.y()) - self._gy) * alpha

        half = self.SIZE * 0.5
        self.move(int(round(self._gx - half)), int(round(self._gy - half)))
        self.update()

    def paintEvent(self, _event) -> None:  # type: ignore[override]
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        cx = self.SIZE * 0.5 + math.sin(self._t * 6.0) * 4.5
        cy = self.SIZE * 0.5 + math.cos(self._t * 8.0) * 5.0
        flap = 0.45 + 0.55 * abs(math.cos(self._t * 16.0))

        painter.save()
        painter.translate(cx, cy)
        glow = QRadialGradient(0.0, 0.0, 22.0)
        glow.setColorAt(0.0, QColor(255, 226, 154, 195))
        glow.setColorAt(0.6, QColor(238, 66, 108, 120))
        glow.setColorAt(1.0, QColor(238, 66, 108, 0))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(glow)
        painter.drawEllipse(QPointF(0.0, 0.0), 22.0, 22.0)

        painter.setPen(QPen(QColor(255, 232, 175), 1.5))
        for sign in (-1.0, 1.0):
            wing = QPainterPath()
            wing.moveTo(0.0, 0.0)
            wing.cubicTo(sign * 14.0 * flap, -14.0, sign * 18.0 * flap, 2.0, 0.0, 5.0)
            wing.cubicTo(sign * 13.0 * flap, 9.0, sign * 9.0 * flap, 14.0, 0.0, 6.0)
            painter.setBrush(QColor(236, 48, 96, 232))
            painter.drawPath(wing)

        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(255, 240, 196))
        painter.drawEllipse(QPointF(0.0, 2.0), 2.2, 5.0)
        painter.restore()
        painter.end()


class DesktopLaserWindow(QWidget):
    """64x64 click-through translucent laser pointer dot smoothly tracking cursor movement."""

    SIZE = 64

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

        self._gx = 500.0
        self._gy = 400.0
        self._speed = 0.0
        self._t = 0.0
        self._last_ts = time.perf_counter()
        self._trail: Deque[Tuple[float, float]] = deque(maxlen=6)

        self._timer = QTimer(self)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self._tick)

    def showEvent(self, event) -> None:  # type: ignore[override]
        super().showEvent(event)
        disable_win11_dwm_frame(self)
        try:
            hwnd = int(self.winId())
            ex_style = ctypes.windll.user32.GetWindowLongW(hwnd, -20)
            ctypes.windll.user32.SetWindowLongW(hwnd, -20, ex_style | 0x08000020)
        except Exception:
            pass

    def resizeEvent(self, event) -> None:  # type: ignore[override]
        super().resizeEvent(event)
        if self.width() != self.SIZE or self.height() != self.SIZE:
            enforce_fixed_widget_size(self, self.SIZE, self.SIZE)
            QTimer.singleShot(0, lambda: enforce_fixed_widget_size(self, self.SIZE, self.SIZE))

    def start(self) -> None:
        gp = QCursor.pos()
        self._gx = float(gp.x())
        self._gy = float(gp.y())
        self._speed = 0.0
        self._t = 0.0
        self._trail.clear()
        self._last_ts = time.perf_counter()
        half = self.SIZE * 0.5
        self.move(int(round(self._gx - half)), int(round(self._gy - half)))
        self.show()
        self.raise_()
        if not self._timer.isActive():
            self._timer.start()
        self.update()

    def stop(self) -> None:
        self._timer.stop()
        self._trail.clear()
        self.hide()

    def center_global(self) -> QPointF:
        return QPointF(self._gx, self._gy)

    def cursor_speed(self) -> float:
        return self._speed

    def _tick(self) -> None:
        now = time.perf_counter()
        dt = max(0.004, min(0.045, now - self._last_ts))
        self._last_ts = now
        self._t += dt

        gp = QCursor.pos()
        prev_x, prev_y = self._gx, self._gy
        alpha = 1.0 - math.exp(-26.0 * dt)
        self._gx += (float(gp.x()) - self._gx) * alpha
        self._gy += (float(gp.y()) - self._gy) * alpha
        self._speed = math.hypot(self._gx - prev_x, self._gy - prev_y) / dt
        self._trail.append((self._gx, self._gy))

        half = self.SIZE * 0.5
        self.move(int(round(self._gx - half)), int(round(self._gy - half)))
        self.update()

    def paintEvent(self, _event) -> None:  # type: ignore[override]
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        cx, cy = self.SIZE * 0.5, self.SIZE * 0.5

        # Soft fading crimson motion trail
        pts = list(self._trail)
        for idx, (tx, ty) in enumerate(pts[:-1]):
            frac = (idx + 1) / max(1, len(pts))
            lx = cx + max(-22.0, min(22.0, tx - self._gx))
            ly = cy + max(-22.0, min(22.0, ty - self._gy))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(255, 36, 86, int(110 * frac)))
            painter.drawEllipse(QPointF(lx, ly), 3.6 * frac, 3.6 * frac)

        # Pulsing outer laser bloom + crisp targeting reticle
        pulse = 0.85 + 0.15 * math.sin(self._t * 14.0)
        glow = QRadialGradient(cx, cy, 20.0 * pulse)
        glow.setColorAt(0.0, QColor(255, 72, 110, 235))
        glow.setColorAt(0.45, QColor(255, 22, 68, 130))
        glow.setColorAt(1.0, QColor(255, 22, 68, 0))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(glow)
        painter.drawEllipse(QPointF(cx, cy), 20.0 * pulse, 20.0 * pulse)

        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QColor(255, 196, 210, 180), 1.3))
        painter.drawEllipse(QPointF(cx, cy), 9.5 * pulse, 9.5 * pulse)

        # Hot laser core dot
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(255, 28, 76, 250))
        painter.drawEllipse(QPointF(cx, cy), 5.2, 5.2)
        painter.setBrush(QColor(255, 244, 248, 255))
        painter.drawEllipse(QPointF(cx, cy), 2.5, 2.5)
        painter.end()
