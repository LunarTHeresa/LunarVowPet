"""Floating gothic dialogue bubble with typewriter reveal and live 5-band audio equalizer."""

from __future__ import annotations

import time
from typing import Callable, List, Optional

from PyQt6.QtCore import QPoint, QPointF, QRectF, Qt, QTimer
from PyQt6.QtGui import QColor, QFont, QFontMetrics, QGuiApplication, QPainter, QPainterPath, QPen
from PyQt6.QtWidgets import QWidget

from core.models import PetMood
from ui.theme import ACCENT_CRIMSON, ACCENT_GOLD, ACCENT_ROSE, TEXT_MUTED, TEXT_PRIMARY, disable_win11_dwm_frame, enforce_fixed_widget_size, paint_gothic_card


class SpeechBubble(QWidget):
    """Frameless translucent speech bubble floating cleanly above Luna."""

    def __init__(
        self,
        get_bands: Callable[[], List[float]],
        on_replay: Optional[Callable[[], None]] = None,
    ) -> None:
        super().__init__(None)
        self._get_bands = get_bands
        self._on_replay = on_replay

        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.NoDropShadowWindowHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setMouseTracking(True)

        self._full_text = ""
        self._display_text = ""
        self._shown_chars = 0
        self._mood = PetMood.IDLE
        self._opacity = 0.0
        self._hide_at = 0.0
        self._char_interval_ms = 36
        self._last_char_ts = 0.0
        self._anchor_center_x = 0
        self._anchor_top_y = 0
        self._anchor_bottom_y = 240
        self._tail_on_top = False
        self._hover_paused = False
        self._hover_btn = ""
        self._last_eq_active = True

        self._replay_rect = QRectF()
        self._close_rect = QRectF()
        self._click_through = False
        self._body_font = QFont("Microsoft YaHei UI", 10)
        self._badge_font = QFont("Microsoft YaHei UI", 8, QFont.Weight.Bold)
        self._sym_font = QFont("Segoe UI Symbol", 9)

        self._tick = QTimer(self)
        self._tick.setInterval(33)
        self._tick.timeout.connect(self._on_tick)

        self._target_w = 310
        self._target_h = 128
        self.setFixedSize(self._target_w, self._target_h)
        self.hide()

    def show_speech(self, text: str, mood: PetMood, duration_sec: float) -> None:
        self._hover_paused = False
        self._hover_btn = ""
        self._last_eq_active = True
        self._full_text = text.strip()
        self._display_text = self._full_text
        self._mood = mood
        self._shown_chars = 0
        self._last_char_ts = time.time()
        self._relayout()

        n = max(1, len(self._display_text))
        reveal_span = max(0.8, min(3.8, n * 0.04))
        self._char_interval_ms = max(16, int((reveal_span * 1000.0) / n))
        self._hide_at = time.time() + max(4.5, min(14.0, duration_sec + 3.0))
        self._opacity = 0.15

        self.show()
        self.raise_()
        if not self._tick.isActive():
            self._tick.start()
        self.update()

    def set_anchor(self, center_x: int, top_y: int, bottom_y: Optional[int] = None) -> None:
        self._anchor_center_x = center_x
        self._anchor_top_y = top_y
        self._anchor_bottom_y = bottom_y if bottom_y is not None else (top_y + 240)
        if self.isVisible():
            self._reposition()

    def set_click_through(self, enabled: bool) -> None:
        """Make bubble click-transparent during real-time desktop games so it never steals clicks/focus."""
        en = bool(enabled)
        if en == self._click_through:
            return
        self._click_through = en
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, en)
        try:
            import ctypes

            hwnd = int(self.winId())
            ex_style = ctypes.windll.user32.GetWindowLongW(hwnd, -20)
            if en:
                ctypes.windll.user32.SetWindowLongW(hwnd, -20, ex_style | 0x00000020)
            else:
                ctypes.windll.user32.SetWindowLongW(hwnd, -20, ex_style & ~0x00000020)
        except Exception:
            pass

    def _relayout(self) -> None:
        fm = QFontMetrics(self._body_font)
        max_bubble_h = 320
        overhead_h = 82  # card padding + header row + breathing margin
        text_rect = fm.boundingRect(0, 0, 296, 800, Qt.TextFlag.TextWordWrap, self._full_text)
        w = max(254, min(352, text_rect.width() + 56))
        card_inner_w = w - 40
        exact_rect = fm.boundingRect(0, 0, card_inner_w, 1200, Qt.TextFlag.TextWordWrap, self._full_text)
        h = max(108, exact_rect.height() + overhead_h)

        display_text = self._full_text
        if h > max_bubble_h:
            suffix = "…（完整内容见对话匣）"
            lo, hi = 0, len(self._full_text)
            best = suffix
            while lo <= hi:
                mid = (lo + hi) // 2
                cand = self._full_text[:mid].rstrip() + suffix
                ch = fm.boundingRect(0, 0, card_inner_w, 1200, Qt.TextFlag.TextWordWrap, cand).height() + overhead_h
                if ch <= max_bubble_h:
                    best = cand
                    lo = mid + 1
                else:
                    hi = mid - 1
            display_text = best
            h = max_bubble_h

        self._display_text = display_text
        self._target_w = w
        self._target_h = h
        self.setFixedSize(w, h)
        enforce_fixed_widget_size(self, w, h)
        self._reposition()

    def _reposition(self) -> None:
        screen = QGuiApplication.screenAt(QPoint(int(self._anchor_center_x), int(self._anchor_top_y)))
        if screen is None:
            screen = QGuiApplication.primaryScreen()
        geo = screen.availableGeometry() if screen else QRectF(0, 0, 1920, 1080).toRect()

        x = int(self._anchor_center_x - self.width() / 2)
        above_y = int(self._anchor_top_y - self.height() + 6)
        below_y = int(self._anchor_bottom_y + 4)
        if above_y < geo.top() + 8 and (below_y + self.height() <= geo.bottom() - 8):
            y = below_y
            self._tail_on_top = True
        else:
            y = max(geo.top() + 8, min(geo.bottom() - self.height() - 8, above_y))
            self._tail_on_top = False
        x = max(geo.left() + 8, min(geo.right() - self.width() - 8, x))
        self.move(x, y)

    def _on_tick(self) -> None:
        now = time.time()
        prev_shown = self._shown_chars
        prev_opacity = self._opacity
        total_len = len(self._display_text)
        if self._shown_chars < total_len:
            if (now - self._last_char_ts) * 1000.0 >= self._char_interval_ms:
                step = max(1, int(((now - self._last_char_ts) * 1000.0) / self._char_interval_ms))
                self._shown_chars = min(total_len, self._shown_chars + step)
                self._last_char_ts = now

        if now < self._hide_at or self._hover_paused:
            if self._hover_paused:
                self._hide_at = max(self._hide_at, now + 1.8)
            self._opacity = min(1.0, self._opacity + 0.16)
        else:
            self._opacity = max(0.0, self._opacity - 0.10)
            if self._opacity <= 0.02:
                self._tick.stop()
                self.hide()
                return

        chars_changed = self._shown_chars != prev_shown
        opacity_changed = abs(self._opacity - prev_opacity) > 1e-4
        bands = self._get_bands()
        eq_active = any(b > 0.06 for b in bands)
        if chars_changed or opacity_changed or eq_active or self._last_eq_active:
            self.update()
        self._last_eq_active = eq_active

    def enterEvent(self, event) -> None:  # type: ignore[override]
        self._hover_paused = True

    def leaveEvent(self, event) -> None:  # type: ignore[override]
        self._hover_paused = False
        self._hover_btn = ""
        self.unsetCursor()
        self._hide_at = max(self._hide_at, time.time() + 2.0)

    def mouseMoveEvent(self, event) -> None:  # type: ignore[override]
        pos = QPointF(event.position())
        hovered = ""
        if self._replay_rect.contains(pos):
            hovered = "replay"
        elif self._close_rect.contains(pos):
            hovered = "close"
        if hovered != self._hover_btn:
            self._hover_btn = hovered
            if hovered:
                self.setCursor(Qt.CursorShape.PointingHandCursor)
            else:
                self.setCursor(Qt.CursorShape.ArrowCursor)
            self.update()

    def mousePressEvent(self, event) -> None:  # type: ignore[override]
        if event.button() == Qt.MouseButton.RightButton:
            self._hide_at = 0.0
            self._opacity = 0.0
            self._hover_paused = False
            self._hover_btn = ""
            self._tick.stop()
            self.hide()
            return
        pos = QPointF(event.position())
        if self._close_rect.contains(pos):
            self._hide_at = 0.0
            self._opacity = 0.0
            self._hover_paused = False
            self._hover_btn = ""
            self._tick.stop()
            self.hide()
            return
        if self._replay_rect.contains(pos) and self._on_replay:
            self._on_replay()
            return
        # Extend display when clicked
        self._hide_at = time.time() + 5.0

    def showEvent(self, event) -> None:  # type: ignore[override]
        super().showEvent(event)
        disable_win11_dwm_frame(self)

    def resizeEvent(self, event) -> None:  # type: ignore[override]
        super().resizeEvent(event)
        if self.width() != self._target_w or self.height() != self._target_h:
            enforce_fixed_widget_size(self, self._target_w, self._target_h)
            QTimer.singleShot(0, lambda: enforce_fixed_widget_size(self, self._target_w, self._target_h))

    def paintEvent(self, event) -> None:  # type: ignore[override]
        if self._opacity <= 0.01:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setOpacity(self._opacity)

        card = QRectF(4, 14 if self._tail_on_top else 10, self.width() - 8, self.height() - 28 if self._tail_on_top else self.height() - 24)
        paint_gothic_card(painter, card, radius=16.0, highlight_intensity=0.25, show_bow=not self._tail_on_top)

        # Dynamic pointer tail pointing straight at Luna's head even when flipped below or clamped near screen edge
        tx = max(26.0, min(self.width() - 26.0, float(self._anchor_center_x - self.x())))
        tail = QPainterPath()
        if self._tail_on_top:
            ty = card.top()
            tail.moveTo(tx - 9, ty + 1)
            tail.lineTo(tx, ty - 11)
            tail.lineTo(tx + 9, ty + 1)
        else:
            ty = card.bottom()
            tail.moveTo(tx - 9, ty - 1)
            tail.lineTo(tx, ty + 11)
            tail.lineTo(tx + 9, ty - 1)
        tail.closeSubpath()
        painter.setBrush(QColor(12, 7, 16, 242))
        painter.setPen(QPen(ACCENT_CRIMSON, 1.4))
        painter.drawPath(tail)

        # Header row: Mood badge + 5-band audio equalizer + Replay + Close
        painter.setFont(self._badge_font)
        painter.setPen(ACCENT_GOLD)
        painter.drawText(QRectF(card.left() + 16, card.top() + 10, 120, 18), Qt.AlignmentFlag.AlignLeft, f"✦ {self._mood.label_zh}")

        # Equalizer bars
        bands = self._get_bands()
        eq_x0 = card.right() - 96
        eq_base_y = card.top() + 23
        painter.setPen(Qt.PenStyle.NoPen)
        for i, val in enumerate(bands[:5]):
            bh = max(3.0, min(14.0, 3.0 + val * 14.0))
            painter.setBrush(ACCENT_ROSE if val > 0.25 else ACCENT_CRIMSON)
            painter.drawRoundedRect(QRectF(eq_x0 + i * 5.5, eq_base_y - bh, 3.5, bh), 1.5, 1.5)

        # Replay & Close mini icons with soft hover pill highlight
        self._replay_rect = QRectF(card.right() - 56, card.top() + 7, 22, 20)
        self._close_rect = QRectF(card.right() - 32, card.top() + 7, 22, 20)
        painter.setFont(self._sym_font)
        for key, rect, glyph in (("replay", self._replay_rect, "↻"), ("close", self._close_rect, "✕")):
            hot = self._hover_btn == key
            if hot:
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor(216, 36, 78, 175))
                painter.drawRoundedRect(rect, 6.0, 6.0)
            painter.setPen(ACCENT_GOLD if hot else TEXT_MUTED)
            painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, glyph)

        # Subtle divider
        painter.setPen(QPen(QColor(232, 190, 118, 55), 1.0))
        painter.drawLine(QPointF(card.left() + 14, card.top() + 31), QPointF(card.right() - 14, card.top() + 31))

        # Body dialogue text (typewriter)
        painter.setPen(TEXT_PRIMARY)
        painter.setFont(self._body_font)
        visible = self._display_text[: self._shown_chars]
        painter.drawText(
            QRectF(card.left() + 16, card.top() + 36, card.width() - 32, card.height() - 42),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop | Qt.TextFlag.TextWordWrap,
            visible,
        )
        painter.end()
