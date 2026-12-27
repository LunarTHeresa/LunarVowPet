"""Custom Qt-rendered crimson crescent moon system tray controller."""

from __future__ import annotations

from typing import Callable, Optional

from PyQt6.QtCore import QRectF, Qt
from PyQt6.QtGui import QAction, QColor, QIcon, QPainter, QPainterPath, QPen, QPixmap
from PyQt6.QtWidgets import QMenu, QSystemTrayIcon


def _build_crimson_moon_icon() -> QIcon:
    size = 64
    pm = QPixmap(size, size)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)

    # Outer deep crimson velvet medallion + champagne-gold inner ring
    p.setBrush(QColor(22, 10, 22, 255))
    p.setPen(QPen(QColor(228, 42, 82, 255), 3.0))
    p.drawEllipse(QRectF(3.0, 3.0, 57.0, 57.0))

    p.setBrush(Qt.BrushStyle.NoBrush)
    p.setPen(QPen(QColor(235, 195, 122, 190), 1.0))
    p.drawEllipse(QRectF(7.0, 7.0, 49.0, 49.0))

    # Crescent moon shape (outer rose-crimson circle minus offset circle)
    outer = QPainterPath()
    outer.addEllipse(QRectF(14.0, 13.0, 36.0, 36.0))
    cut = QPainterPath()
    cut.addEllipse(QRectF(23.0, 10.0, 33.0, 33.0))
    crescent = outer.subtracted(cut)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(242, 62, 98, 255))
    p.drawPath(crescent)

    # Tiny gold star glint
    p.setBrush(QColor(248, 218, 148, 255))
    p.drawEllipse(QRectF(40.0, 17.0, 5.0, 5.0))
    p.end()
    return QIcon(pm)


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
        on_toggle_laser: Optional[Callable[[], None]] = None,
        on_open_minigame: Optional[Callable[[], None]] = None,
        on_check_update: Optional[Callable[[], None]] = None,
        on_set_weather_mode: Optional[Callable[[str], None]] = None,
        on_toggle_badminton: Optional[Callable[[], None]] = None,
        on_toggle_desk_mode: Optional[Callable[[], None]] = None,
        on_toggle_music_react: Optional[Callable[[], None]] = None,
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
        self._act_desk_mode: Optional[QAction] = None
        if on_toggle_desk_mode is not None:
            self._act_desk_mode = QAction("💻 桌案伴打模式 (Ctrl+Alt+B)", menu)
            self._act_desk_mode.setCheckable(True)
            self._act_desk_mode.triggered.connect(lambda _chk=False: on_toggle_desk_mode())
            menu.addAction(self._act_desk_mode)
        self._act_music_react: Optional[QAction] = None
        if on_toggle_music_react is not None:
            self._act_music_react = QAction("🎵 听歌音频律动", menu)
            self._act_music_react.setCheckable(True)
            self._act_music_react.triggered.connect(lambda _chk=False: on_toggle_music_react())
            menu.addAction(self._act_music_react)
        menu.addSeparator()
        _add("💬 打开月下对话", on_open_chat)
        _add("👁 凝视当前屏幕", on_peek)
        _add("🩸 血月狂宴 Overdrive", on_blood_moon)
        if on_toggle_toy is not None:
            _add("🦋 逗月下玩 (蝴蝶光点)", on_toggle_toy)
        if on_toggle_laser is not None:
            _add("🔴 激光笔逗月下", on_toggle_laser)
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

        if on_toggle_badminton is not None or on_open_minigame is not None:
            games_menu = menu.addMenu("🎮 游乐厅")
            games_menu.setStyleSheet(menu.styleSheet())
            if on_toggle_badminton is not None:
                g_bd = QAction("🏸 桌面羽毛球（吼姆 vs 月下）", games_menu)
                g_bd.triggered.connect(on_toggle_badminton)
                games_menu.addAction(g_bd)
            if on_open_minigame is not None:
                g_mg = QAction("✊ 猜拳 / 快问快答", games_menu)
                g_mg.triggered.connect(on_open_minigame)
                games_menu.addAction(g_mg)

        self._weather_actions: dict[str, QAction] = {}
        if on_set_weather_mode is not None:
            weather_menu = menu.addMenu("🌦️ 天气特效")
            weather_menu.setStyleSheet(menu.styleSheet())
            for label, mode in [
                ("🌐 自动实时天气", "auto"),
                ("☀️ 晴朗微风", "clear"),
                ("🌧 下雨撑伞", "rain"),
                ("❄️ 下雪微雪", "snow"),
                ("🚫 关闭天气特效", "off"),
            ]:
                w_act = QAction(label, weather_menu)
                w_act.setCheckable(True)
                w_act.triggered.connect(lambda _chk=False, m=mode: on_set_weather_mode(m))
                weather_menu.addAction(w_act)
                self._weather_actions[mode] = w_act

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
        if on_check_update is not None:
            _add("🔄 检查 GitHub 更新", on_check_update)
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

    def sync_weather_mode(self, mode: str) -> None:
        clean = str(mode or "auto").strip().lower()
        for key, act in self._weather_actions.items():
            act.blockSignals(True)
            act.setChecked(key == clean)
            act.blockSignals(False)

    def sync_desk_mode(self, is_desk: bool) -> None:
        if self._act_desk_mode is not None:
            self._act_desk_mode.blockSignals(True)
            self._act_desk_mode.setChecked(bool(is_desk))
            self._act_desk_mode.blockSignals(False)

    def sync_music_react(self, enabled: bool) -> None:
        if self._act_music_react is not None:
            self._act_music_react.blockSignals(True)
            self._act_music_react.setChecked(bool(enabled))
            self._act_music_react.blockSignals(False)
