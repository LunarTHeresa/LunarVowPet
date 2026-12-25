"""Custom Pillow-rendered crimson crescent moon system tray controller."""

from __future__ import annotations

from typing import Callable, Optional

from PIL import Image, ImageDraw
from PyQt6.QtGui import QAction, QIcon, QImage, QPixmap
from PyQt6.QtWidgets import QMenu, QSystemTrayIcon


def _build_crimson_moon_icon() -> QIcon:
    size = 64
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    # Outer deep crimson velvet medallion
    draw.ellipse([3, 3, 60, 60], fill=(22, 10, 22, 255), outline=(228, 42, 82, 255), width=3)
    draw.ellipse([7, 7, 56, 56], outline=(235, 195, 122, 190), width=1)

    # Crescent moon shape (outer rose-crimson circle minus offset dark circle)
    moon = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    mdraw = ImageDraw.Draw(moon)
    mdraw.ellipse([14, 13, 50, 49], fill=(242, 62, 98, 255))
    mdraw.ellipse([23, 10, 56, 43], fill=(0, 0, 0, 0))
    img.alpha_composite(moon)

    # Tiny gold star glint
    draw.ellipse([40, 17, 45, 22], fill=(248, 218, 148, 255))

    qimg = QImage(img.tobytes("raw", "RGBA"), size, size, QImage.Format.Format_RGBA8888).copy()
    return QIcon(QPixmap.fromImage(qimg))


class PetTray(QSystemTrayIcon):
    """System tray menu for quick access to Lunar Vow controls."""

    def __init__(
        self,
        on_toggle_visible: Callable[[], None],
        on_summon_center: Callable[[], None],
        on_open_chat: Callable[[], None],
        on_blood_moon: Callable[[], None],
        on_peek: Callable[[], None],
        on_toggle_mute: Callable[[], None],
        on_quit: Callable[[], None],
        on_set_scale: Optional[Callable[[float], None]] = None,
        on_toggle_click_through: Optional[Callable[[bool], None]] = None,
        on_toggle_toy: Optional[Callable[[], None]] = None,
        on_toggle_ball: Optional[Callable[[], None]] = None,
        on_toggle_dance: Optional[Callable[[], None]] = None,
        on_draw_fortune: Optional[Callable[[], None]] = None,
        on_wave: Optional[Callable[[], None]] = None,
        on_twirl: Optional[Callable[[], None]] = None,
    ) -> None:
        super().__init__(_build_crimson_moon_icon())
        self.setToolTip("月下誓约 · 予爱以心")

        menu = QMenu()
        menu.setStyleSheet(
            """
            QMenu {
                background-color: #150A18;
                color: #FBF3F6;
                border: 1px solid #C8224A;
                padding: 4px;
            }
            QMenu::item { padding: 6px 18px; border-radius: 5px; }
            QMenu::item:selected { background-color: #9A1434; }
            """
        )

        def _add(text: str, fn: Callable[[], None]) -> None:
            act = QAction(text, menu)
            act.triggered.connect(fn)
            menu.addAction(act)

        _add("显示 / 隐藏 月下 (Ctrl+Alt+L)", on_toggle_visible)
        _add("召唤至屏幕中央", on_summon_center)
        menu.addSeparator()
        _add("💬 打开月下对话", on_open_chat)
        _add("👁 凝视当前屏幕", on_peek)
        _add("🩸 血月狂宴 Overdrive", on_blood_moon)
        if on_toggle_toy is not None:
            _add("🦋 逗月下玩 (蝴蝶光点)", on_toggle_toy)
        if on_toggle_ball is not None:
            _add("🔴 玩弹跳红球", on_toggle_ball)
        if on_toggle_dance is not None:
            _add("💃 节奏应援舞", on_toggle_dance)
        if on_wave is not None:
            _add("👋 挥手打招呼", on_wave)
        if on_twirl is not None:
            _add("🌀 优雅转圈圈", on_twirl)
        if on_draw_fortune is not None:
            _add("🔮 今日血月占卜", on_draw_fortune)

        if on_set_scale is not None:
            size_menu = menu.addMenu("📏 角色大小")
            size_menu.setStyleSheet(menu.styleSheet())
            for label, val in [
                ("娇小 · 75%", 0.75),
                ("标准 · 100%", 1.00),
                ("大号 · 130%", 1.30),
                ("豪华 · 160%", 1.60),
                ("巨幕 · 190%", 1.90),
            ]:
                s_act = QAction(label, size_menu)
                s_act.triggered.connect(lambda _chk=False, v=val: on_set_scale(v))
                size_menu.addAction(s_act)

        self._act_ghost: Optional[QAction] = None
        if on_toggle_click_through is not None:
            menu.addSeparator()
            self._act_ghost = QAction("👻 鼠标穿透锁定 (Ctrl+Alt+G)", menu)
            self._act_ghost.setCheckable(True)
            self._act_ghost.toggled.connect(on_toggle_click_through)
            menu.addAction(self._act_ghost)

        menu.addSeparator()
        self._act_mute = QAction("🔇 静音模式", menu)
        self._act_mute.setCheckable(True)
        self._act_mute.triggered.connect(lambda _chk=False: on_toggle_mute())
        menu.addAction(self._act_mute)
        _add("退出伴侣", on_quit)

        self.setContextMenu(menu)
        self.activated.connect(lambda reason: on_toggle_visible() if reason == QSystemTrayIcon.ActivationReason.DoubleClick else None)

    def sync_muted(self, muted: bool) -> None:
        self._act_mute.blockSignals(True)
        self._act_mute.setChecked(bool(muted))
        self._act_mute.blockSignals(False)

    def sync_click_through_lock(self, locked: bool) -> None:
        if self._act_ghost is not None:
            self._act_ghost.blockSignals(True)
            self._act_ghost.setChecked(locked)
            self._act_ghost.blockSignals(False)
