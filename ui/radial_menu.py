"""Sculpted 8-node orbiting sweet-gothic radial command menu with screen-edge clamping & click-outside dismiss."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Callable, List

from PyQt6.QtCore import QPoint, QPointF, QRectF, Qt, QTimer
from PyQt6.QtGui import QColor, QFont, QGuiApplication, QPainter, QPen, QRadialGradient
from PyQt6.QtWidgets import QWidget

from ui.theme import ACCENT_CRIMSON, ACCENT_GOLD, ACCENT_ROSE, TEXT_PRIMARY, disable_win11_dwm_frame, enforce_fixed_widget_size


@dataclass(frozen=True)
class RadialAction:
    key: str
    icon: str
    label: str


ACTIONS: List[RadialAction] = [
    RadialAction("chat", "💬", "对 话"),
    RadialAction("feed", "🍰", "投 喂"),
    RadialAction("cute", "🎀", "装 扮"),
    RadialAction("peek", "👁", "凝 视"),
    RadialAction("blood_moon", "🩸", "血 月"),
    RadialAction("focus", "⏱", "专 注"),
    RadialAction("gallery", "🎵", "语 音"),
    RadialAction("settings", "⚙", "调 律"),
]


class RadialMenu(QWidget):
    """Floating translucent 8-button radial medallion orbit around Luna."""

    def __init__(self, on_action: Callable[[str], None]) -> None:
        super().__init__(None)
        self._on_action = on_action
        self.setWindowFlags(
            Qt.WindowType.Popup
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.NoDropShadowWindowHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setMouseTracking(True)
        self._target_w = 360
        self._target_h = 360
        self.setFixedSize(self._target_w, self._target_h)
        self._progress = 0.0
        self._hovered_idx = -1

        self._anim = QTimer(self)
        self._anim.setInterval(16)
        self._anim.timeout.connect(self._step_anim)
        self.hide()

    def showEvent(self, event) -> None:  # type: ignore[override]
        super().showEvent(event)
        disable_win11_dwm_frame(self)

    def resizeEvent(self, event) -> None:  # type: ignore[override]
        super().resizeEvent(event)
        if self.width() != self._target_w or self.height() != self._target_h:
            enforce_fixed_widget_size(self, self._target_w, self._target_h)
            QTimer.singleShot(0, lambda: enforce_fixed_widget_size(self, self._target_w, self._target_h))

    def popup_at(self, global_center: QPointF) -> None:
        pt = QPoint(int(global_center.x()), int(global_center.y()))
        screen = QGuiApplication.screenAt(pt) or QGuiApplication.primaryScreen()
        x = int(global_center.x() - self.width() / 2)
        y = int(global_center.y() - self.height() / 2)
        if screen is not None:
            geo = screen.availableGeometry()
            x = max(geo.left() + 10, min(geo.right() - self.width() - 10, x))
            y = max(geo.top() + 10, min(geo.bottom() - self.height() - 10, y))
        self.move(x, y)
        self._progress = 0.08
        self._hovered_idx = -1
        self.show()
        self.raise_()
        self.activateWindow()
        self._anim.start()
        self.update()

    def _step_anim(self) -> None:
        self._progress = min(1.0, self._progress + 0.14)
        if self._progress >= 1.0:
            self._anim.stop()
        self.update()

    def _compute_centers(self) -> List[QPointF]:
        cx = self.width() / 2.0
        cy = self.height() / 2.0
        ease = 1.0 - (1.0 - self._progress) ** 3
        radius = 120.0 * ease
        out: List[QPointF] = []
        for idx in range(len(ACTIONS)):
            ang = math.radians(-90 + idx * (360.0 / len(ACTIONS)))
            out.append(QPointF(cx + math.cos(ang) * radius, cy + math.sin(ang) * radius))
        return out

    def mouseMoveEvent(self, event) -> None:  # type: ignore[override]
        pos = QPointF(event.position())
        centers = self._compute_centers()
        hovered = -1
        for i, c in enumerate(centers):
            if math.hypot(pos.x() - c.x(), pos.y() - c.y()) <= 30.0:
                hovered = i
                break
        if hovered != self._hovered_idx:
            self._hovered_idx = hovered
            self.update()

    def mousePressEvent(self, event) -> None:  # type: ignore[override]
        if event.button() == Qt.MouseButton.RightButton:
            self.hide()
            return
        pos = QPointF(event.position())
        if not self.rect().contains(pos.toPoint()):
            self.hide()
            return
        centers = self._compute_centers()
        for i, c in enumerate(centers):
            if math.hypot(pos.x() - c.x(), pos.y() - c.y()) <= 30.0:
                key = ACTIONS[i].key
                self.hide()
                self._on_action(key)
                return
        self.hide()

    def keyPressEvent(self, event) -> None:  # type: ignore[override]
        if event.key() == Qt.Key.Key_Escape:
            self.hide()

    def paintEvent(self, event) -> None:  # type: ignore[override]
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        ease = 1.0 - (1.0 - self._progress) ** 3
        painter.setOpacity(max(0.0, min(1.0, ease)))

        cx = self.width() / 2.0
        cy = self.height() / 2.0
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QColor(245, 206, 138, 130), 1.4, Qt.PenStyle.DashLine))
        painter.drawEllipse(QPointF(cx, cy), 120.0 * ease, 120.0 * ease)

        # Center gothic crest medallion
        hub_r = 26.0 * ease
        hub_grad = QRadialGradient(QPointF(cx, cy), max(1.0, hub_r))
        hub_grad.setColorAt(0.0, QColor(92, 18, 48, 220))
        hub_grad.setColorAt(1.0, QColor(24, 8, 22, 210))
        painter.setBrush(hub_grad)
        painter.setPen(QPen(ACCENT_GOLD, 1.4))
        painter.drawEllipse(QPointF(cx, cy), hub_r, hub_r)
        painter.setPen(ACCENT_GOLD)
        painter.setFont(QFont("Microsoft YaHei UI", 9, QFont.Weight.Bold))
        painter.drawText(QRectF(cx - hub_r, cy - hub_r, hub_r * 2, hub_r * 2), Qt.AlignmentFlag.AlignCenter, "月下")

        for i, (action, center) in enumerate(zip(ACTIONS, self._compute_centers())):
            hot = i == self._hovered_idx
            r = 29.5 if hot else 24.5

            grad = QRadialGradient(center, r)
            if hot:
                grad.setColorAt(0.0, QColor(218, 38, 86, 248))
                grad.setColorAt(1.0, QColor(72, 14, 44, 248))
            else:
                grad.setColorAt(0.0, QColor(58, 22, 48, 238))
                grad.setColorAt(1.0, QColor(22, 10, 24, 240))

            painter.setBrush(grad)
            painter.setPen(QPen(ACCENT_GOLD if hot else ACCENT_CRIMSON, 2.0 if hot else 1.3))
            painter.drawEllipse(center, r, r)

            painter.setPen(TEXT_PRIMARY)
            painter.setFont(QFont("Segoe UI Emoji", 12 if hot else 11))
            painter.drawText(QRectF(center.x() - r, center.y() - r + 2, r * 2, r * 1.15), Qt.AlignmentFlag.AlignCenter, action.icon)

            painter.setPen(ACCENT_GOLD if hot else ACCENT_ROSE)
            painter.setFont(QFont("Microsoft YaHei UI", 7, QFont.Weight.Bold))
            painter.drawText(QRectF(center.x() - r, center.y() + 2, r * 2, r * 0.9), Qt.AlignmentFlag.AlignCenter, action.label)

        painter.end()
