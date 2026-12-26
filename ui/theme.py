"""Sweet Velvet Rose & Champagne-Gold Lace Gothic theme constants and custom painters."""

from __future__ import annotations

import ctypes

from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import QColor, QLinearGradient, QPainter, QPainterPath, QPen, QRadialGradient

BG_DARK_TOP = QColor(36, 14, 31, 238)
BG_DARK_BOT = QColor(18, 7, 20, 244)
BORDER_CRIMSON = QColor(238, 66, 108, 205)
BORDER_GOLD = QColor(244, 206, 140, 145)
TEXT_PRIMARY = QColor(255, 244, 248)
TEXT_MUTED = QColor(208, 174, 190)
ACCENT_CRIMSON = QColor(232, 48, 92)
ACCENT_ROSE = QColor(255, 134, 168)
ACCENT_GOLD = QColor(245, 206, 138)


def disable_win11_dwm_frame(widget) -> None:
    """Disable Windows 11 automatic rounded-rect DWM shadow/border around translucent widgets."""
    try:
        hwnd = int(widget.winId())
        dwmapi = ctypes.windll.dwmapi
        # DWMWA_NCRENDERING_POLICY = 2 -> DWMNCRP_DISABLED = 1
        dwmapi.DwmSetWindowAttribute(hwnd, 2, ctypes.byref(ctypes.c_int(1)), 4)
        # DWMWA_WINDOW_CORNER_PREFERENCE = 33 -> DWMWCP_DONOTROUND = 1
        dwmapi.DwmSetWindowAttribute(hwnd, 33, ctypes.byref(ctypes.c_int(1)), 4)
    except Exception:
        pass


def enforce_fixed_widget_size(widget, target_w: int, target_h: int) -> None:
    """Restore intended logical size immediately when Windows mixed-DPI WM_DPICHANGED shrinks a frameless window."""
    if widget.width() != target_w or widget.height() != target_h:
        widget.resize(target_w, target_h)
        wh = widget.windowHandle()
        if wh is not None:
            wh.resize(target_w, target_h)


def _draw_ribbon_bow(painter: QPainter, cx: float, cy: float, scale: float = 1.0) -> None:
    """Paint a delicate sweet crimson velvet ribbon bow crest."""
    painter.save()
    painter.translate(cx, cy)
    painter.scale(scale, scale)
    painter.setPen(QPen(QColor(245, 206, 138, 210), 1.1))
    painter.setBrush(QColor(218, 36, 78, 240))
    for sign in (-1, 1):
        loop = QPainterPath()
        loop.moveTo(0, 0)
        loop.cubicTo(sign * 8, -9, sign * 18, -6, sign * 15, 3)
        loop.cubicTo(sign * 10, 8, sign * 4, 4, 0, 1)
        painter.drawPath(loop)
        tail = QPainterPath()
        tail.moveTo(sign * 2, 2)
        tail.lineTo(sign * 9, 11)
        tail.lineTo(sign * 4, 9)
        tail.closeSubpath()
        painter.drawPath(tail)
    painter.setBrush(QColor(255, 234, 240))
    painter.drawEllipse(QPointF(0, 1), 3.2, 3.2)
    painter.restore()


def paint_gothic_card(
    painter: QPainter,
    rect: QRectF,
    radius: float = 18.0,
    highlight_intensity: float = 0.0,
    show_bow: bool = True,
) -> None:
    """Render a sweet berry-velvet glass card with champagne-gold lace trim & top ribbon bow."""
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)

    grad = QLinearGradient(rect.topLeft(), rect.bottomLeft())
    grad.setColorAt(0.0, BG_DARK_TOP)
    grad.setColorAt(1.0, BG_DARK_BOT)

    painter.setBrush(grad)
    rim = QColor(BORDER_CRIMSON)
    if highlight_intensity > 0:
        rim.setAlpha(min(255, int(205 + highlight_intensity * 50)))
    painter.setPen(QPen(rim, 1.6))
    painter.drawRoundedRect(rect, radius, radius)

    # Subtle top-center rosy glow
    bloom = QRadialGradient(rect.center().x(), rect.top() + 18, rect.width() * 0.48)
    bloom.setColorAt(0.0, QColor(255, 110, 152, 36))
    bloom.setColorAt(1.0, QColor(255, 110, 152, 0))
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(bloom)
    painter.drawRoundedRect(rect, radius, radius)

    # Inner champagne-gold stitched lace frame
    inner = rect.adjusted(4.0, 4.0, -4.0, -4.0)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.setPen(QPen(BORDER_GOLD, 1.0, Qt.PenStyle.DashLine))
    painter.drawRoundedRect(inner, max(4.0, radius - 3.5), max(4.0, radius - 3.5))

    # Cute corner rose-gold star sparkles
    painter.setBrush(ACCENT_GOLD)
    painter.setPen(Qt.PenStyle.NoPen)
    inset = 11.0
    for cx, cy in (
        (rect.left() + inset, rect.top() + inset),
        (rect.right() - inset, rect.top() + inset),
        (rect.left() + inset, rect.bottom() - inset),
        (rect.right() - inset, rect.bottom() - inset),
    ):
        star = QPainterPath()
        star.moveTo(cx, cy - 3.0)
        star.lineTo(cx + 3.0, cy)
        star.lineTo(cx, cy + 3.0)
        star.lineTo(cx - 3.0, cy)
        star.closeSubpath()
        painter.drawPath(star)

    if show_bow:
        _draw_ribbon_bow(painter, rect.center().x(), rect.top() + 2.0, scale=0.95)

    painter.restore()


GOTHIC_QSS = """
QWidget {
    color: #FFF4F8;
    font-family: "Microsoft YaHei UI", "PingFang SC", sans-serif;
    font-size: 13px;
}
QLineEdit, QPlainTextEdit, QComboBox, QSpinBox {
    background-color: rgba(44, 18, 38, 215);
    border: 1px solid rgba(238, 66, 108, 155);
    border-radius: 10px;
    padding: 6px 10px;
    color: #FFF4F8;
    selection-background-color: #E8305C;
}
QPlainTextEdit {
    padding: 8px 10px;
}
QLineEdit:focus, QPlainTextEdit:focus, QComboBox:focus {
    border: 1px solid #F5CE8A;
}
QComboBox QLineEdit {
    background: transparent;
    border: none;
    padding: 0px;
    color: #FFF4F8;
}
QComboBox QAbstractItemView {
    background-color: #1F0B1C;
    border: 1px solid #E8305C;
    selection-background-color: #AD1842;
    color: #FFF4F8;
    outline: 0px;
}
QPushButton {
    background-color: rgba(188, 30, 74, 215);
    border: 1px solid rgba(245, 206, 138, 155);
    border-radius: 11px;
    padding: 6px 14px;
    color: #FFF7FA;
    font-weight: 600;
}
QPushButton:hover {
    background-color: rgba(232, 48, 96, 240);
    border: 1px solid #FFE0A6;
}
QPushButton:pressed {
    background-color: rgba(142, 18, 52, 245);
}
QPushButton#GhostBtn {
    background-color: rgba(58, 24, 48, 175);
    border: 1px solid rgba(238, 66, 108, 125);
    font-weight: 500;
}
QPushButton#GhostBtn:hover {
    background-color: rgba(124, 28, 62, 215);
    border: 1px solid #F5CE8A;
}
QCheckBox {
    spacing: 8px;
    color: #FADCE6;
}
QCheckBox::indicator {
    width: 16px;
    height: 16px;
    border-radius: 5px;
    border: 1px solid #E03868;
    background-color: rgba(34, 14, 28, 210);
}
QCheckBox::indicator:checked {
    background-color: #E8305C;
    border: 1px solid #FFE0A6;
}
QSlider::groove:horizontal {
    height: 5px;
    border-radius: 2px;
    background: rgba(78, 36, 62, 190);
}
QSlider::sub-page:horizontal {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #C21C4A, stop:1 #FF86A8);
    border-radius: 2px;
}
QSlider::handle:horizontal {
    width: 14px;
    height: 14px;
    margin: -5px 0;
    border-radius: 7px;
    background: #FFE0A6;
    border: 1px solid #9E1436;
}
QScrollArea, QScrollArea > QWidget, QScrollArea > QWidget > QWidget {
    background: transparent;
    border: none;
}
QScrollBar:vertical {
    width: 6px;
    background: transparent;
}
QScrollBar::handle:vertical {
    background: rgba(238, 66, 108, 145);
    border-radius: 3px;
    min-height: 24px;
}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
    height: 0px;
}
QProgressBar {
    background-color: rgba(44, 18, 38, 200);
    border: 1px solid rgba(245, 206, 138, 130);
    border-radius: 7px;
    text-align: center;
    height: 13px;
    color: transparent;
}
QProgressBar::chunk {
    border-radius: 6px;
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #C21C4A, stop:0.6 #FF5C8D, stop:1 #FFE0A6);
}
"""
