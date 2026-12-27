"""Sleek floating Sweet-Gothic Glass Drawer: Chat, Cute Feed/Dress-up, Focus, Gallery, Settings/HUD."""

from __future__ import annotations

import datetime
import pathlib
import random
from typing import Callable, List, Optional, Sequence

from PyQt6.QtCore import QPointF, QRect, QRectF, Qt, QTimer, QUrl
from PyQt6.QtGui import QColor, QDesktopServices, QFont, QPainter, QPainterPath, QPen, QPixmap
from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSlider,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from core.models import AccessoryId, AppConfig, BondState, FocusState, PerfMode, PetMood, VoiceLine
from core.paths import RESOURCE_ROOT
from core.version import APP_VERSION
from services.ambient_service import normalize_birthday
from services.persona_brain import (
    PROVIDER_PRESETS,
    infer_default_model,
    is_local_endpoint,
    match_provider_preset,
)
from services.update_service import UpdateInfo
from ui.theme import ACCENT_GOLD, ACCENT_ROSE, GOTHIC_QSS, disable_win11_dwm_frame, enforce_fixed_widget_size, paint_gothic_card


def _build_mini_luna_avatar(size: int = 40) -> QPixmap:
    """Create a circular anti-aliased Luna miniature avatar with gold rim."""
    canvas = QPixmap(size, size)
    canvas.fill(Qt.GlobalColor.transparent)
    p = QPainter(canvas)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)

    src_path = RESOURCE_ROOT / "assets" / "sprites" / "idle.png"
    if not src_path.exists():
        src_path = RESOURCE_ROOT / "assets" / "sprites" / "part_head_sclera.png"

    clip = QPainterPath()
    clip.addEllipse(QRectF(2.0, 2.0, size - 4.0, size - 4.0))
    p.save()
    p.setClipPath(clip)
    p.fillRect(0, 0, size, size, QColor(54, 18, 42))
    if src_path.exists():
        pm = QPixmap(str(src_path))
        if not pm.isNull():
            face_crop = pm.copy(QRect(150, 145, 480, 440))
            p.drawPixmap(QRect(2, 2, size - 4, size - 4), face_crop)
    p.restore()
    p.setPen(QPen(ACCENT_GOLD, 1.6))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawEllipse(QRectF(1.5, 1.5, size - 3.0, size - 3.0))
    p.end()
    return canvas


class FocusRingWidget(QWidget):
    """Custom-painted circular crimson moon-phase timer widget."""

    def __init__(self) -> None:
        super().__init__()
        self._progress = 1.0
        self._time_text = "25:00"
        self._active = False
        self.setFixedSize(172, 172)

    def set_state(self, focus: FocusState) -> None:
        self._active = focus.active
        total = max(1, focus.duration_min * 60)
        rem = focus.remaining_sec if focus.active else total
        self._progress = max(0.0, min(1.0, rem / total))
        mins, secs = divmod(rem, 60)
        self._time_text = f"{mins:02d}:{secs:02d}"
        self.update()

    def paintEvent(self, event) -> None:  # type: ignore[override]
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        cx, cy = self.width() / 2.0, self.height() / 2.0
        r = 70.0

        p.setPen(QPen(QColor(86, 30, 56, 180), 8.0))
        p.setBrush(QColor(24, 10, 24, 210))
        p.drawEllipse(QPointF(cx, cy), r, r)

        arc_rect = QRectF(cx - r, cy - r, r * 2, r * 2)
        p.setPen(QPen(ACCENT_ROSE if self._active else ACCENT_GOLD, 8.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawArc(arc_rect, 90 * 16, -int(360 * 16 * self._progress))

        p.setPen(QColor(255, 244, 248))
        p.setFont(QFont("Consolas", 21, QFont.Weight.Bold))
        p.drawText(QRectF(0, cy - 22, self.width(), 30), Qt.AlignmentFlag.AlignCenter, self._time_text)

        p.setPen(ACCENT_GOLD)
        p.setFont(QFont("Microsoft YaHei UI", 9))
        sub = "血月专注监督中" if self._active else "准备开启誓约"
        p.drawText(QRectF(0, cy + 12, self.width(), 22), Qt.AlignmentFlag.AlignCenter, sub)
        p.end()


class CompanionDrawer(QWidget):
    """Floating sweet-velvet companion drawer anchored alongside Luna."""

    def __init__(
        self,
        on_send_chat: Callable[[str], None],
        on_peek: Callable[[], None],
        on_replay_line: Callable[[str], None],
        on_play_gallery: Callable[[str], None],
        on_feed_snack: Callable[[str], None],
        on_set_accessory: Callable[[str], None],
        on_cute_action: Callable[[str], None],
        on_start_focus: Callable[[int], None],
        on_stop_focus: Callable[[], None],
        on_save_config: Callable[[dict], None],
        on_scale_preview: Callable[[float], None],
        on_preview_mood: Optional[Callable[[str], None]] = None,
        on_test_api: Optional[Callable[[str, str, str], None]] = None,
        on_set_alarm: Optional[Callable[[str, int], None]] = None,
        on_cancel_alarm: Optional[Callable[[], None]] = None,
        on_toggle_mood_lock: Optional[Callable[[bool], None]] = None,
        on_set_water_reminder: Optional[Callable[[int], None]] = None,
        on_volume_preview: Optional[Callable[[float], None]] = None,
        on_volume_release: Optional[Callable[[], None]] = None,
        on_clear_chat: Optional[Callable[[], None]] = None,
        on_stop_voice: Optional[Callable[[], None]] = None,
        on_set_autostart: Optional[Callable[[bool], None]] = None,
        on_daily_checkin: Optional[Callable[[], None]] = None,
        on_fetch_models: Optional[Callable[[str, str], None]] = None,
        on_open_persona: Optional[Callable[[], None]] = None,
        on_check_update: Optional[Callable[[], None]] = None,
        on_refresh_weather: Optional[Callable[[str], None]] = None,
        on_trigger_festival_preview: Optional[Callable[[], None]] = None,
        on_set_weather_mode: Optional[Callable[[str], None]] = None,
        on_patch_env_config: Optional[Callable[[dict], None]] = None,
        on_set_badminton_difficulty: Optional[Callable[[str], None]] = None,
    ) -> None:
        super().__init__(None)
        self._on_send_chat = on_send_chat
        self._on_peek = on_peek
        self._on_replay_line = on_replay_line
        self._on_play_gallery = on_play_gallery
        self._on_feed_snack = on_feed_snack
        self._on_set_accessory = on_set_accessory
        self._on_cute_action = on_cute_action
        self._on_start_focus = on_start_focus
        self._on_stop_focus = on_stop_focus
        self._on_save_config = on_save_config
        self._on_scale_preview = on_scale_preview
        self._on_preview_mood = on_preview_mood
        self._on_test_api = on_test_api
        self._on_set_alarm = on_set_alarm
        self._on_cancel_alarm = on_cancel_alarm
        self._on_toggle_mood_lock = on_toggle_mood_lock
        self._on_set_water_reminder = on_set_water_reminder
        self._on_volume_preview = on_volume_preview
        self._on_volume_release = on_volume_release
        self._on_clear_chat = on_clear_chat
        self._on_stop_voice = on_stop_voice
        self._on_set_autostart = on_set_autostart
        self._on_daily_checkin = on_daily_checkin
        self._on_fetch_models = on_fetch_models
        self._on_open_persona = on_open_persona
        self._on_check_update = on_check_update
        self._on_refresh_weather = on_refresh_weather
        self._on_trigger_festival_preview = on_trigger_festival_preview
        self._on_set_weather_mode = on_set_weather_mode
        self._on_patch_env_config = on_patch_env_config
        self._on_set_badminton_difficulty = on_set_badminton_difficulty
        self._last_enabled_weather_mode = "auto"
        self._latest_release_url = ""

        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.NoDropShadowWindowHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setStyleSheet(GOTHIC_QSS)
        self._target_w = 518
        self._target_h = 602
        self.setFixedSize(self._target_w, self._target_h)

        self._drag_offset: Optional[QPointF] = None
        self._tab_buttons: dict[str, QPushButton] = {}
        self._acc_buttons: dict[str, QPushButton] = {}
        self._mood_buttons: dict[str, QPushButton] = {}
        self._action_buttons: dict[str, tuple[QPushButton, str]] = {}
        self._bd_diff_buttons: dict[str, QPushButton] = {}
        self._size_buttons: dict[int, QPushButton] = {}
        self._focus_preset_buttons: dict[int, QPushButton] = {}
        self._filter_buttons: dict[str, QPushButton] = {}
        self._gallery_buttons: dict[str, QPushButton] = {}
        self._badge_labels: dict[str, tuple[QLabel, str, str]] = {}
        self._all_gallery_lines: List[VoiceLine] = []
        self._unlocked_ids: set[str] = set()
        self._active_voice_id: Optional[str] = None
        self._active_mood_val: str = PetMood.IDLE.value
        self._mood_locked = False
        self._focus_active_flag = False
        self._gallery_filter = "all"
        self._focus_minutes = 25
        self._last_loaded_api: tuple[str, str, str] = ("", "", "")
        self._last_auto_fetch_key: tuple[str, str] = ("", "")
        self._auto_fetch_timer = QTimer(self)
        self._auto_fetch_timer.setSingleShot(True)
        self._auto_fetch_timer.setInterval(800)
        self._auto_fetch_timer.timeout.connect(self._on_auto_fetch_timeout)

        self._build_ui()
        self.hide()

    @staticmethod
    def _make_transparent_scroll(widget: QWidget) -> QScrollArea:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setStyleSheet("QScrollArea { background: transparent; border: none; }")
        scroll.viewport().setAutoFillBackground(False)
        scroll.viewport().setStyleSheet("background: transparent;")
        widget.setAutoFillBackground(False)
        widget.setStyleSheet("background: transparent;")
        scroll.setWidget(widget)
        return scroll

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 18, 16, 14)
        root.setSpacing(10)

        # Header with circular mini Luna avatar
        hdr = QHBoxLayout()
        hdr.setSpacing(9)
        avatar = QLabel()
        avatar.setFixedSize(40, 40)
        avatar.setPixmap(_build_mini_luna_avatar(40))
        hdr.addWidget(avatar)

        title_col = QVBoxLayout()
        title_col.setSpacing(1)
        title = QLabel("月下誓约 · 绯红甜心匣")
        title.setStyleSheet("font-size: 14px; font-weight: 700; color: #FFE0A6;")
        sub = QLabel("Lunar Vow: Crimson Love · Collector Edition")
        sub.setStyleSheet("font-size: 10px; color: #CAA8BA;")
        title_col.addWidget(title)
        title_col.addWidget(sub)
        hdr.addLayout(title_col, 1)

        btn_close = QPushButton("✕")
        btn_close.setObjectName("GhostBtn")
        btn_close.setFixedSize(28, 26)
        btn_close.setStyleSheet("padding: 0px; font-size: 13px; font-weight: 700;")
        btn_close.clicked.connect(self.hide)
        hdr.addWidget(btn_close)
        root.addLayout(hdr)

        # 7 Sleek Tabs (simple interactions, rich games, and standalone Desk Mode cleanly separated)
        tabs = QHBoxLayout()
        tabs.setSpacing(4)
        for idx, (key, label) in enumerate(
            [
                ("chat", "💬 对话"),
                ("cute", "🎀 互动"),
                ("games", "🎮 游乐"),
                ("desk", "💻 桌案"),
                ("focus", "⏱ 专注"),
                ("gallery", "🎵 语音"),
                ("settings", "⚙ 调律"),
            ]
        ):
            btn = QPushButton(label)
            btn.setObjectName("GhostBtn")
            btn.setStyleSheet("padding: 5px 4px; font-size: 11px;")
            btn.clicked.connect(lambda _chk, k=key, i=idx: self.switch_tab(k))
            tabs.addWidget(btn)
            self._tab_buttons[key] = btn
        root.addLayout(tabs)

        self._stack = QStackedWidget()
        self._stack.addWidget(self._build_chat_tab())
        self._stack.addWidget(self._build_cute_tab())
        self._stack.addWidget(self._build_games_tab())
        self._stack.addWidget(self._build_desk_tab())
        self._stack.addWidget(self._build_focus_tab())
        self._stack.addWidget(self._build_gallery_tab())
        self._stack.addWidget(self._build_settings_tab())
        root.addWidget(self._stack, 1)

        self.switch_tab("chat")

    def _build_chat_tab(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 4, 0, 0)
        lay.setSpacing(7)

        # AI mode pill + shortcut to configure cloud AI
        mode_row = QHBoxLayout()
        mode_row.setSpacing(6)
        self._ai_badge = QLabel("✦ 52条原声离线模式 · 纯本地零联网")
        self._ai_badge.setStyleSheet(
            "background: rgba(52, 18, 42, 200); border: 1px solid rgba(245, 206, 138, 120); "
            "border-radius: 9px; padding: 4px 9px; font-size: 11px; color: #FFE0A6;"
        )
        mode_row.addWidget(self._ai_badge, 1)

        self._chat_persona_btn = QPushButton("✎ 人设")
        self._chat_persona_btn.setObjectName("GhostBtn")
        self._chat_persona_btn.setToolTip("编辑 AI 角色设定与说话风格")
        self._chat_persona_btn.setStyleSheet("padding: 4px 7px; font-size: 11px;")
        self._chat_persona_btn.clicked.connect(lambda: self._on_open_persona and self._on_open_persona())
        mode_row.addWidget(self._chat_persona_btn)

        cfg_jump = QPushButton("⚙ AI")
        cfg_jump.setObjectName("GhostBtn")
        cfg_jump.setToolTip("前往 AI 接口与模型设置")
        cfg_jump.setStyleSheet("padding: 4px 7px; font-size: 11px;")
        cfg_jump.clicked.connect(lambda: self.switch_tab("settings"))
        mode_row.addWidget(cfg_jump)

        clr_btn = QPushButton("🗑")
        clr_btn.setObjectName("GhostBtn")
        clr_btn.setToolTip("清空对话记录")
        clr_btn.setStyleSheet("padding: 4px 7px; font-size: 11px;")
        clr_btn.clicked.connect(self._handle_clear_chat_click)
        mode_row.addWidget(clr_btn)
        lay.addLayout(mode_row)

        self._chat_container = QWidget()
        self._chat_layout = QVBoxLayout(self._chat_container)
        self._chat_layout.setContentsMargins(2, 4, 6, 4)
        self._chat_layout.setSpacing(8)
        self._chat_layout.addStretch(1)
        scroll = self._make_transparent_scroll(self._chat_container)
        self._chat_scroll = scroll
        lay.addWidget(scroll, 1)

        chips = QHBoxLayout()
        chips.setSpacing(5)
        for label, payload in [
            ("夸夸我", "夸夸我嘛"),
            ("今天好累", "今天好累呀"),
            ("凝视屏幕", "__PEEK__"),
            ("不许吃醋", "不许乱吃醋哦"),
        ]:
            chip = QPushButton(label)
            chip.setObjectName("GhostBtn")
            chip.setStyleSheet("padding: 4px 8px; font-size: 11px;")
            if payload == "__PEEK__":
                chip.clicked.connect(self._on_peek)
            else:
                chip.clicked.connect(lambda _chk, p=payload: self._submit_chat(p))
            chips.addWidget(chip)
        lay.addLayout(chips)

        row = QHBoxLayout()
        self._chat_input = QLineEdit()
        self._chat_input.setPlaceholderText("对月下说点甜甜的话吧，人类…")
        self._chat_input.returnPressed.connect(lambda: self._submit_chat(self._chat_input.text()))
        row.addWidget(self._chat_input, 1)

        send_btn = QPushButton("诉说")
        send_btn.clicked.connect(lambda: self._submit_chat(self._chat_input.text()))
        row.addWidget(send_btn)
        lay.addLayout(row)
        return page

    def _build_cute_tab(self) -> QWidget:
        outer = QWidget()
        outer_lay = QVBoxLayout(outer)
        outer_lay.setContentsMargins(0, 0, 0, 0)

        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setAlignment(Qt.AlignmentFlag.AlignTop)
        lay.setSpacing(9)

        # 0. Virtual pet care status card (satiety & mood meters)
        care_card = QFrame()
        care_card.setStyleSheet(
            "QFrame { background: rgba(58, 18, 42, 195); border: 1px solid rgba(245, 206, 138, 130); border-radius: 11px; }"
        )
        care_lay = QGridLayout(care_card)
        care_lay.setContentsMargins(10, 8, 10, 8)
        care_lay.setHorizontalSpacing(8)
        care_lay.setVerticalSpacing(5)

        self._satiety_lbl = QLabel("🍰 饱食 85%")
        self._satiety_lbl.setStyleSheet("border: none; background: transparent; color: #FFE0A6; font-size: 11px; font-weight: 700;")
        self._satiety_bar = QProgressBar()
        self._satiety_bar.setRange(0, 100)
        self._satiety_bar.setValue(85)
        self._care_mood_lbl = QLabel("💖 心情 90%")
        self._care_mood_lbl.setStyleSheet("border: none; background: transparent; color: #FFB8CC; font-size: 11px; font-weight: 700;")
        self._care_mood_bar = QProgressBar()
        self._care_mood_bar.setRange(0, 100)
        self._care_mood_bar.setValue(90)
        care_lay.addWidget(self._satiety_lbl, 0, 0)
        care_lay.addWidget(self._satiety_bar, 0, 1)
        care_lay.addWidget(self._care_mood_lbl, 1, 0)
        care_lay.addWidget(self._care_mood_bar, 1, 1)
        lay.addWidget(care_card)

        # 1. Feeding snacks
        lbl1 = QLabel("🍓 投喂甜点")
        lbl1.setStyleSheet("color: #FFE0A6; font-weight: 700; font-size: 12px;")
        lay.addWidget(lbl1)

        snack_grid = QGridLayout()
        snack_grid.setSpacing(6)
        for idx, (kind, title) in enumerate([
            ("cake", "🍰 草莓蛋糕"),
            ("macaron", "🧁 马卡龙"),
            ("tomato", "🍅 番茄汁"),
            ("tea", "☕ 绯红红茶"),
        ]):
            b = QPushButton(title)
            b.setStyleSheet("padding: 7px 6px; font-size: 12px;")
            b.clicked.connect(lambda _chk, k=kind: self._on_feed_snack(k))
            snack_grid.addWidget(b, idx // 2, idx % 2)
        lay.addLayout(snack_grid)

        # 2. Cute stackable accessories (all 8 options freely toggleable in 3x3 grid)
        lbl2 = QLabel("🎀 配饰穿搭（可自由叠加）")
        lbl2.setStyleSheet("color: #FFE0A6; font-weight: 700; font-size: 12px; margin-top: 2px;")
        lay.addWidget(lbl2)

        acc_grid = QGridLayout()
        acc_grid.setSpacing(5)
        for idx, (acc, icon) in enumerate([
            (AccessoryId.NONE, "全部摘下"),
            (AccessoryId.HOMU_PLUSH, "🧸吼姆玩偶"),
            (AccessoryId.MOON_HALO, "🌙新月星环"),
            (AccessoryId.CROWN, "👑皇冠"),
            (AccessoryId.VELVET_BOW, "🎀蝴蝶结"),
            (AccessoryId.HEAD_BAT, "🦇小蝙蝠"),
            (AccessoryId.SUNGLASSES, "🕶墨镜"),
            (AccessoryId.CAT_HEADPHONES, "🎧猫耳机"),
            (AccessoryId.CRIMSON_ROSE, "🌹绯红蔷薇"),
        ]):
            b = QPushButton(icon)
            b.setObjectName("GhostBtn")
            b.setStyleSheet("padding: 6px 4px; font-size: 11px;")
            b.clicked.connect(lambda _chk, aid=acc.value: self._select_accessory_btn(aid))
            acc_grid.addWidget(b, idx // 3, idx % 3)
            self._acc_buttons[acc.value] = b
        lay.addLayout(acc_grid)

        # 3. Quick size switcher + wheel hint
        lbl_sz = QLabel("📏 体形大小")
        lbl_sz.setStyleSheet("color: #FFE0A6; font-weight: 700; font-size: 12px; margin-top: 2px;")
        lay.addWidget(lbl_sz)

        sz_row = QHBoxLayout()
        sz_row.setSpacing(5)
        for pct, label in [(75, "娇小 75%"), (100, "标准 100%"), (130, "大号 130%"), (165, "超大 165%")]:
            sb = QPushButton(label)
            sb.setObjectName("GhostBtn")
            sb.setStyleSheet("padding: 5px 4px; font-size: 11px;")
            sb.clicked.connect(lambda _chk, p=pct: self._select_preset_scale(p))
            sz_row.addWidget(sb)
            self._size_buttons[pct] = sb
        lay.addLayout(sz_row)

        # 4. Living cute behaviors & physics toy
        lbl3 = QLabel("🐾 互动玩法")
        lbl3.setStyleSheet("color: #FFE0A6; font-weight: 700; font-size: 12px; margin-top: 2px;")
        lay.addWidget(lbl3)

        actions_grid = QGridLayout()
        actions_grid.setSpacing(5)
        actions = [
            ("💃 月下圆舞", "waltz"),
            ("🧸 抱抱吼姆", "hug_homu"),
            ("👋 挥手打招呼", "wave"),
            ("🌀 优雅转圈圈", "twirl"),
            ("🙆 伸个大懒腰", "stretch"),
            ("🔴 玩弹跳红球", "ball"),
            ("💃 节奏应援舞", "dance"),
            ("🔮 今日血月占卜", "fortune"),
            ("📅 每日誓约签到", "checkin"),
            ("🪟 坐窗口标题栏", "perch"),
            ("👀 屏边暗中观察", "edge_peek"),
            ("🦋 追逐蝴蝶光点", "toy"),
            ("🔴 激光笔逗月下", "laser"),
            ("☔ 雨天撑伞", "toggle_rain"),
            ("🔄 水平镜像转身", "mirror"),
            ("🐾 蹦跳散步", "toggle_patrol"),
            ("🩸 血月狂宴", "blood_moon"),
        ]
        for idx, (text, key) in enumerate(actions):
            b = QPushButton(text)
            b.setObjectName("GhostBtn")
            b.setStyleSheet("text-align: left; padding: 7px 10px; font-size: 11px;")
            b.clicked.connect(lambda _chk, k=key: self._on_cute_action(k))
            self._action_buttons[key] = (b, text)
            if idx == len(actions) - 1 and len(actions) % 2 == 1:
                actions_grid.addWidget(b, idx // 2, 0, 1, 2)
            else:
                actions_grid.addWidget(b, idx // 2, idx % 2)
        lay.addLayout(actions_grid)

        # 5. 11-Mood Live Preview Grid + Random + Expressive Lock toggle
        mood_hdr = QHBoxLayout()
        lbl4 = QLabel("🎭 表情实时切换")
        lbl4.setStyleSheet("color: #FFE0A6; font-weight: 700; font-size: 12px;")
        mood_hdr.addWidget(lbl4)
        mood_hdr.addStretch(1)

        self._mood_lock_btn = QPushButton("🔓 自动复原")
        self._mood_lock_btn.setObjectName("GhostBtn")
        self._mood_lock_btn.setStyleSheet("padding: 3px 8px; font-size: 11px;")
        self._mood_lock_btn.clicked.connect(self._toggle_mood_lock_btn)
        mood_hdr.addWidget(self._mood_lock_btn)
        lay.addLayout(mood_hdr)

        mood_grid = QGridLayout()
        mood_grid.setSpacing(5)
        mood_items = [
            (PetMood.IDLE, "😊 待机"),
            (PetMood.HAPPY, "✨ 开心"),
            (PetMood.SHY, "😳 害羞"),
            (PetMood.YANDERE, "🩸 血月"),
            (PetMood.POUT, "😤 鼓嘴"),
            (PetMood.SLEEPY, "💤 犯困"),
            (PetMood.PAT, "💕 摸头"),
            (PetMood.DRAG, "😭 拖拽"),
            (PetMood.EAT, "🍰 进食"),
            (PetMood.SIT, "🪟 晃腿"),
            (PetMood.CHEER, "🌟 欢呼"),
        ]
        for i, (m, label) in enumerate(mood_items):
            mb = QPushButton(label)
            mb.setObjectName("GhostBtn")
            mb.setStyleSheet("padding: 5px 4px; font-size: 11px;")
            mb.clicked.connect(lambda _chk, mv=m.value: self._click_preview_mood(mv))
            mood_grid.addWidget(mb, i // 4, i % 4)
            self._mood_buttons[m.value] = mb

        rnd_mood_btn = QPushButton("🎲 随机")
        rnd_mood_btn.setObjectName("GhostBtn")
        rnd_mood_btn.setStyleSheet("padding: 5px 4px; font-size: 11px;")
        rnd_mood_btn.clicked.connect(self._pick_random_mood)
        mood_grid.addWidget(rnd_mood_btn, 2, 3)
        lay.addLayout(mood_grid)

        lay.addStretch(1)
        scroll = self._make_transparent_scroll(page)
        outer_lay.addWidget(scroll, 1)
        return outer

    def sync_mode_states(
        self,
        patrol: bool,
        dance: bool,
        ball: bool,
        toy: bool,
        laser: bool = False,
        rain: bool = False,
        badminton: bool = False,
        desk_mode: bool = False,
        music_react: bool = False,
    ) -> None:
        flags = {
            "toggle_patrol": patrol,
            "dance": dance,
            "ball": ball,
            "toy": toy,
            "laser": laser,
            "toggle_rain": rain,
            "badminton": badminton,
            "music_react": music_react,
        }
        for key, active in flags.items():
            entry = self._action_buttons.get(key)
            if entry is None:
                continue
            btn, orig_label = entry
            if active:
                btn.setText(f"● {orig_label}")
                btn.setStyleSheet(
                    "background-color: rgba(212, 34, 78, 230); border: 1px solid #FFE0A6; "
                    "text-align: left; padding: 7px 10px; font-size: 11px; font-weight: 700;"
                )
            else:
                btn.setText(orig_label)
                btn.setStyleSheet("text-align: left; padding: 7px 10px; font-size: 11px;")

        if hasattr(self, "_desk_full_btn") and hasattr(self, "_desk_active_btn"):
            active_css = (
                "background-color: rgba(212, 34, 78, 232); border: 1px solid #FFE0A6; "
                "padding: 8px 10px; font-size: 12px; font-weight: 700;"
            )
            idle_css = "padding: 8px 10px; font-size: 12px;"
            self._desk_full_btn.setText("● 🌙 全身自由形态" if not desk_mode else "🌙 全身自由形态")
            self._desk_full_btn.setStyleSheet(idle_css if desk_mode else active_css)
            self._desk_active_btn.setText("● 💻 桌案伴打形态" if desk_mode else "💻 桌案伴打形态")
            self._desk_active_btn.setStyleSheet(active_css if desk_mode else idle_css)

    def _select_preset_scale(self, pct: int) -> None:
        self._scale_slider.setValue(pct)
        self._highlight_size_buttons(pct)

    def _highlight_size_buttons(self, pct: int) -> None:
        for k, btn in self._size_buttons.items():
            if abs(k - pct) <= 3:
                btn.setStyleSheet("background-color: rgba(212, 34, 78, 230); border: 1px solid #FFE0A6; padding: 5px 4px; font-size: 11px; font-weight: 700;")
            else:
                btn.setStyleSheet("padding: 5px 4px; font-size: 11px;")

    def sync_scale(self, scale: float) -> None:
        pct = int(round(scale * 100))
        self._scale_slider.blockSignals(True)
        self._scale_slider.setValue(max(50, min(200, pct)))
        self._scale_slider.blockSignals(False)
        self._scale_lbl.setText(f"角色大小：{pct}%")
        self._highlight_size_buttons(pct)

    def _click_preview_mood(self, mv: str) -> None:
        self.highlight_mood(mv)
        if self._on_preview_mood:
            self._on_preview_mood(mv)

    def _pick_random_mood(self) -> None:
        candidates = [m.value for m in PetMood if m.value != self._active_mood_val]
        self._click_preview_mood(random.choice(candidates))

    def highlight_mood(self, mv: str) -> None:
        self._active_mood_val = mv
        for k, btn in self._mood_buttons.items():
            if k == mv:
                btn.setStyleSheet("background-color: rgba(212, 34, 78, 230); border: 1px solid #FFE0A6; padding: 5px 4px; font-size: 11px; font-weight: 700;")
            else:
                btn.setStyleSheet("padding: 5px 4px; font-size: 11px;")

    def _toggle_mood_lock_btn(self) -> None:
        self._mood_locked = not self._mood_locked
        self.set_mood_lock(self._mood_locked)
        if self._on_toggle_mood_lock:
            self._on_toggle_mood_lock(self._mood_locked)

    def _build_games_tab(self) -> QWidget:
        """Dedicated Game Center tab keeping gameplay-rich modes separate from simple pet interactions."""
        outer = QWidget()
        outer_lay = QVBoxLayout(outer)
        outer_lay.setContentsMargins(0, 0, 0, 0)

        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setAlignment(Qt.AlignmentFlag.AlignTop)
        lay.setSpacing(10)

        # Card 1: Desktop Badminton (HOMU vs Luna)
        bd_card = QFrame()
        bd_card.setStyleSheet(
            "QFrame { background: rgba(58, 18, 42, 200); border: 1px solid rgba(245, 206, 138, 145); border-radius: 12px; }"
        )
        bd_lay = QVBoxLayout(bd_card)
        bd_lay.setContentsMargins(12, 10, 12, 10)
        bd_lay.setSpacing(7)

        bd_title = QLabel("🏸 桌面羽毛球 · 吼姆 vs 月下")
        bd_title.setStyleSheet("border: none; background: transparent; color: #FFE0A6; font-size: 13px; font-weight: 700;")
        bd_lay.addWidget(bd_title)

        bd_sub = QLabel("真实步法限制 + 四向控球 + 蓄力跳杀（抢7胜制，6:6 平分加赛，含出界/触网判罚）")
        bd_sub.setWordWrap(True)
        bd_sub.setStyleSheet("border: none; background: transparent; color: #EAD0DC; font-size: 11px;")
        bd_lay.addWidget(bd_sub)

        self._game_bd_stats_lbl = QLabel("战绩 0 胜 0 负 · 最高连拍 0 拍")
        self._game_bd_stats_lbl.setStyleSheet("border: none; background: transparent; color: #FFD580; font-size: 11px; font-weight: 700;")
        bd_lay.addWidget(self._game_bd_stats_lbl)

        diff_row = QHBoxLayout()
        diff_row.setSpacing(5)
        diff_lbl = QLabel("对手强度：")
        diff_lbl.setStyleSheet("border: none; background: transparent; color: #F4C8D8; font-size: 11px;")
        diff_row.addWidget(diff_lbl)
        for dkey, dlabel in (("casual", "休闲"), ("normal", "标准"), ("blood_moon", "血月")):
            db = QPushButton(dlabel)
            db.setObjectName("GhostBtn")
            db.clicked.connect(lambda _chk=False, dk=dkey: self._click_bd_difficulty(dk))
            diff_row.addWidget(db, 1)
            self._bd_diff_buttons[dkey] = db
        bd_lay.addLayout(diff_row)

        keys_box = QLabel(
            "• 移动：A / D（或 ← / →）跑动，W / ↑ 跳跃，Shift / L 冲刺\n"
            "• 击球：长按 空格 / J / 左键 蓄力挥拍（越满球速越快），K / 右键 网前轻吊\n"
            "• 控球路：挥拍配合 A 深场高远 · D 平抽 · S / 空中 起跳暴扣\n"
            "• 快捷：Tab 切换控屏，R 重开一局，Esc 退出对战"
        )
        keys_box.setWordWrap(True)
        keys_box.setStyleSheet(
            "background: rgba(28, 12, 24, 175); border: 1px solid rgba(255, 220, 232, 42); "
            "border-radius: 8px; padding: 7px 9px; color: #F8E4EC; font-size: 10.5px;"
        )
        bd_lay.addWidget(keys_box)

        bd_btn = QPushButton("🏸 开始 / 结束羽毛球对战")
        bd_btn.setObjectName("GhostBtn")
        bd_btn.setStyleSheet("text-align: center; padding: 8px 12px; font-size: 12px; font-weight: 700;")
        bd_btn.clicked.connect(lambda _chk=False: self._on_cute_action("badminton"))
        self._action_buttons["badminton"] = (bd_btn, "🏸 开始 / 结束羽毛球对战")
        bd_lay.addWidget(bd_btn)
        lay.addWidget(bd_card)

        # Card 2: Desktop Mini-Games (RPS & Quick Q&A)
        mg_card = QFrame()
        mg_card.setStyleSheet(
            "QFrame { background: rgba(58, 18, 42, 200); border: 1px solid rgba(245, 206, 138, 130); border-radius: 12px; }"
        )
        mg_lay = QVBoxLayout(mg_card)
        mg_lay.setContentsMargins(12, 10, 12, 10)
        mg_lay.setSpacing(7)

        mg_title = QLabel("✊ 猜拳 & ❓ 快问快答")
        mg_title.setStyleSheet("border: none; background: transparent; color: #FFE0A6; font-size: 13px; font-weight: 700;")
        mg_lay.addWidget(mg_title)

        mg_sub = QLabel("和月下玩石头剪刀布或崩坏3 / 月下誓约快问快答，互动赢好感度与心情加成。")
        mg_sub.setWordWrap(True)
        mg_sub.setStyleSheet("border: none; background: transparent; color: #EAD0DC; font-size: 11px;")
        mg_lay.addWidget(mg_sub)

        self._game_mg_stats_lbl = QLabel("猜拳 0 胜 0 负 · 问答正确 0 / 0")
        self._game_mg_stats_lbl.setStyleSheet("border: none; background: transparent; color: #FFB8CC; font-size: 11px; font-weight: 700;")
        mg_lay.addWidget(self._game_mg_stats_lbl)

        mg_btn = QPushButton("🎮 打开猜拳 / 快问快答")
        mg_btn.setStyleSheet("padding: 8px 12px; font-size: 12px; font-weight: 700;")
        mg_btn.clicked.connect(lambda _chk=False: self._on_cute_action("minigame"))
        mg_lay.addWidget(mg_btn)
        lay.addWidget(mg_card)

        self.sync_badminton_difficulty("normal")
        lay.addStretch(1)
        scroll = self._make_transparent_scroll(page)
        outer_lay.addWidget(scroll, 1)
        return outer

    def _build_desk_tab(self) -> QWidget:
        """Standalone Desk Companion (Bongo-Cat) & WASAPI Music Rhythm module tab."""
        outer = QWidget()
        outer_lay = QVBoxLayout(outer)
        outer_lay.setContentsMargins(0, 0, 0, 0)

        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setAlignment(Qt.AlignmentFlag.AlignTop)
        lay.setSpacing(10)

        # Card 1: Bongo-Cat Desk Companion Form
        dk_card = QFrame()
        dk_card.setStyleSheet(
            "QFrame { background: rgba(58, 18, 42, 200); border: 1px solid rgba(245, 206, 138, 145); border-radius: 12px; }"
        )
        dk_lay = QVBoxLayout(dk_card)
        dk_lay.setContentsMargins(12, 10, 12, 10)
        dk_lay.setSpacing(8)

        dk_title = QLabel("💻 桌案伴打形态 · Bongo-Cat")
        dk_title.setStyleSheet("border: none; background: transparent; color: #FFE0A6; font-size: 13px; font-weight: 700;")
        dk_lay.addWidget(dk_title)

        dk_sub = QLabel(
            "手绘甜美哥特桌案、机械键盘与无线鼠标，实时分区同步敲键与控鼠（零字符记录）；"
            "完整适配全部 13 种表情、8 款可叠加配饰（含吼姆玩偶）与雨天小红伞。"
        )
        dk_sub.setWordWrap(True)
        dk_sub.setStyleSheet("border: none; background: transparent; color: #EAD0DC; font-size: 11px;")
        dk_lay.addWidget(dk_sub)

        mode_row = QHBoxLayout()
        mode_row.setSpacing(8)
        self._desk_full_btn = QPushButton("● 🌙 全身自由形态")
        self._desk_full_btn.setObjectName("GhostBtn")
        self._desk_full_btn.setStyleSheet(
            "background-color: rgba(212, 34, 78, 232); border: 1px solid #FFE0A6; "
            "padding: 8px 10px; font-size: 12px; font-weight: 700;"
        )
        self._desk_full_btn.clicked.connect(lambda _chk=False: self._on_cute_action("full_mode"))
        mode_row.addWidget(self._desk_full_btn, 1)

        self._desk_active_btn = QPushButton("💻 桌案伴打形态")
        self._desk_active_btn.setObjectName("GhostBtn")
        self._desk_active_btn.setStyleSheet("padding: 8px 10px; font-size: 12px;")
        self._desk_active_btn.clicked.connect(lambda _chk=False: self._on_cute_action("desk_mode_on"))
        mode_row.addWidget(self._desk_active_btn, 1)
        dk_lay.addLayout(mode_row)

        hk_note = QLabel("快捷键：Ctrl+Alt+B 随时一键切换「桌案 ↔ 全身」形态")
        hk_note.setStyleSheet("border: none; background: transparent; color: #CAA8BA; font-size: 10.5px;")
        dk_lay.addWidget(hk_note)

        self._desk_stats_lbl = QLabel("今日敲击 0 次（键盘 0 · 鼠标 0）· 累计 0 次（每 500 次 +3 好感）")
        self._desk_stats_lbl.setWordWrap(True)
        self._desk_stats_lbl.setStyleSheet(
            "background: rgba(28, 12, 24, 175); border: 1px solid rgba(255, 220, 232, 42); "
            "border-radius: 8px; padding: 7px 9px; color: #FFD580; font-size: 11px; font-weight: 700;"
        )
        dk_lay.addWidget(self._desk_stats_lbl)

        self._chk_desk_counter = QCheckBox("显示桌案今日敲击计数与高速 APM 徽章")
        self._chk_desk_counter.setStyleSheet("background: transparent;")
        self._chk_desk_counter.toggled.connect(
            lambda chk: self._on_patch_env_config and self._on_patch_env_config({"desk_show_counter": bool(chk)})
        )
        dk_lay.addWidget(self._chk_desk_counter)

        self._chk_desk_props = QCheckBox("摆放桌案绯红红茶与马卡龙摆件")
        self._chk_desk_props.setStyleSheet("background: transparent;")
        self._chk_desk_props.toggled.connect(
            lambda chk: self._on_patch_env_config and self._on_patch_env_config({"desk_show_props": bool(chk)})
        )
        dk_lay.addWidget(self._chk_desk_props)

        acc_jump = QPushButton("🎀 前往装扮穿搭（8 款配饰全适配桌案模式）")
        acc_jump.setObjectName("GhostBtn")
        acc_jump.setStyleSheet("padding: 7px 10px; font-size: 11px;")
        acc_jump.clicked.connect(lambda _chk=False: self.switch_tab("cute"))
        dk_lay.addWidget(acc_jump)
        lay.addWidget(dk_card)

        # Card 2: Zero-Dependency WASAPI Music Rhythm
        mr_card = QFrame()
        mr_card.setStyleSheet(
            "QFrame { background: rgba(58, 18, 42, 200); border: 1px solid rgba(245, 206, 138, 130); border-radius: 12px; }"
        )
        mr_lay = QVBoxLayout(mr_card)
        mr_lay.setContentsMargins(12, 10, 12, 10)
        mr_lay.setSpacing(8)

        mr_title = QLabel("🎵 听歌音频律动 · WASAPI")
        mr_title.setStyleSheet("border: none; background: transparent; color: #FFE0A6; font-size: 13px; font-weight: 700;")
        mr_lay.addWidget(mr_title)

        mr_sub = QLabel(
            "零第三方依赖捕获 Windows 系统声音回环，随低音鼓点轻快点头晃马尾，"
            "并在全身（径向光环）与桌案（双翼灯带）双模式下展开绯红鎏金水晶频谱。"
        )
        mr_sub.setWordWrap(True)
        mr_sub.setStyleSheet("border: none; background: transparent; color: #EAD0DC; font-size: 11px;")
        mr_lay.addWidget(mr_sub)

        mr_btn = QPushButton("🎵 开启 / 关闭听歌音频律动")
        mr_btn.setObjectName("GhostBtn")
        mr_btn.setStyleSheet("text-align: left; padding: 8px 12px; font-size: 12px; font-weight: 700;")
        mr_btn.clicked.connect(lambda _chk=False: self._on_cute_action("music_react"))
        self._action_buttons["music_react"] = (mr_btn, "🎵 开启 / 关闭听歌音频律动")
        mr_lay.addWidget(mr_btn)
        lay.addWidget(mr_card)

        lay.addStretch(1)
        scroll = self._make_transparent_scroll(page)
        outer_lay.addWidget(scroll, 1)
        return outer

    def _click_bd_difficulty(self, diff: str) -> None:
        self.sync_badminton_difficulty(diff)
        if self._on_set_badminton_difficulty:
            self._on_set_badminton_difficulty(diff)

    def sync_badminton_difficulty(self, diff: str) -> None:
        clean = str(diff or "normal")
        for key, btn in self._bd_diff_buttons.items():
            if key == clean:
                btn.setStyleSheet("background-color: rgba(212, 34, 78, 230); border: 1px solid #FFE0A6; padding: 4px 6px; font-size: 11px; font-weight: 700;")
            else:
                btn.setStyleSheet("padding: 4px 6px; font-size: 11px;")

    def set_mood_lock(self, locked: bool) -> None:
        self._mood_locked = bool(locked)
        if locked:
            self._mood_lock_btn.setText("🔒 已锁定当前表情")
            self._mood_lock_btn.setStyleSheet("background-color: rgba(212, 34, 78, 230); border: 1px solid #FFE0A6; padding: 3px 8px; font-size: 11px; font-weight: 700;")
        else:
            self._mood_lock_btn.setText("🔓 自动复原")
            self._mood_lock_btn.setStyleSheet("padding: 3px 8px; font-size: 11px;")

    def _select_accessory_btn(self, aid: str) -> None:
        self._on_set_accessory(aid)

    def highlight_accessories(self, active_ids: Sequence[str]) -> None:
        active = {str(s) for s in active_ids if s not in ("", "none", "auto")}
        for k, btn in self._acc_buttons.items():
            is_on = (k == "none" and not active) or (k in active)
            if is_on:
                btn.setStyleSheet("background-color: rgba(212, 34, 78, 230); border: 1px solid #FFE0A6; padding: 6px 4px; font-size: 11px; font-weight: 700;")
            else:
                btn.setStyleSheet("padding: 6px 4px; font-size: 11px;")

    def highlight_accessory(self, aid: str) -> None:
        self.highlight_accessories([aid] if aid not in ("", "none", "auto") else [])

    def set_ai_mode(self, connected: bool, model: str = "", error_hint: str = "") -> None:
        if connected and error_hint:
            short = error_hint if len(error_hint) <= 18 else error_hint[:17] + "…"
            self._ai_badge.setText(f"⚠ 云端异常（{short}）· 暂用离线")
            self._ai_badge.setToolTip(error_hint)
            self._ai_badge.setStyleSheet(
                "background: rgba(88, 34, 24, 215); border: 1px solid rgba(255, 168, 128, 165); "
                "border-radius: 9px; padding: 4px 9px; font-size: 11px; color: #FFD8C4;"
            )
        elif connected:
            m = model or "Cloud AI"
            self._ai_badge.setText(f"✦ 云端AI已连接 · {m}")
            self._ai_badge.setToolTip(f"当前已连接模型：{m}")
            self._ai_badge.setStyleSheet(
                "background: rgba(34, 62, 48, 210); border: 1px solid rgba(130, 236, 178, 150); "
                "border-radius: 9px; padding: 4px 9px; font-size: 11px; color: #D8FFE6;"
            )
        else:
            total = len(self._all_gallery_lines) or 52
            self._ai_badge.setText(f"✦ {total}条原声离线模式 · 纯本地零联网")
            self._ai_badge.setToolTip("填写 API 配置并保存后即可切换为在线大模型对话")
            self._ai_badge.setStyleSheet(
                "background: rgba(52, 18, 42, 200); border: 1px solid rgba(245, 206, 138, 120); "
                "border-radius: 9px; padding: 4px 9px; font-size: 11px; color: #FFE0A6;"
            )

    def _submit_chat(self, text: str) -> None:
        clean = text.strip()
        if not clean:
            return
        self._chat_input.clear()
        self._on_send_chat(clean)

    def append_chat_message(self, role: str, text: str) -> None:
        frame = QFrame()
        is_user = role == "user"
        bg = "rgba(88, 52, 34, 180)" if is_user else "rgba(104, 22, 50, 190)"
        border = "rgba(245, 206, 138, 145)" if is_user else "rgba(238, 66, 108, 180)"
        frame.setStyleSheet(f"QFrame {{ background: {bg}; border: 1px solid {border}; border-radius: 11px; }}")
        fl = QHBoxLayout(frame)
        fl.setContentsMargins(10, 7, 10, 7)

        lbl = QLabel(("你：" if is_user else "月下：") + text)
        lbl.setWordWrap(True)
        lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        lbl.setStyleSheet("border: none; background: transparent; font-size: 12px;")
        fl.addWidget(lbl, 1)

        if not is_user:
            rep = QPushButton("🔊")
            rep.setObjectName("GhostBtn")
            rep.setFixedSize(26, 24)
            rep.setStyleSheet("padding: 0px; font-size: 11px;")
            rep.clicked.connect(lambda _chk, t=text: self._on_replay_line(t))
            fl.addWidget(rep)

        count = self._chat_layout.count()
        self._chat_layout.insertWidget(max(0, count - 1), frame)
        while self._chat_layout.count() > 31:
            old = self._chat_layout.takeAt(0)
            if old.widget():
                old.widget().deleteLater()
        QTimer.singleShot(25, lambda: self._chat_scroll.verticalScrollBar().setValue(self._chat_scroll.verticalScrollBar().maximum()))

    def _build_focus_tab(self) -> QWidget:
        outer = QWidget()
        outer_lay = QVBoxLayout(outer)
        outer_lay.setContentsMargins(0, 0, 0, 0)

        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setAlignment(Qt.AlignmentFlag.AlignTop)
        lay.setSpacing(10)

        desc = QLabel("开启「誓约专注」后，月下会乖乖坐在你身边；偷懒去看视频、打游戏或聊天摸鱼时她会抓包警告哦！")
        desc.setWordWrap(True)
        desc.setStyleSheet("color: #E2C6D2; font-size: 12px;")
        lay.addWidget(desc)

        ring_row = QHBoxLayout()
        ring_row.addStretch(1)
        self._focus_ring = FocusRingWidget()
        ring_row.addWidget(self._focus_ring)
        ring_row.addStretch(1)
        lay.addLayout(ring_row)

        presets = QHBoxLayout()
        for mins in (15, 25, 45):
            b = QPushButton(f"{mins} 分钟")
            b.setObjectName("GhostBtn")
            b.clicked.connect(lambda _chk, m=mins: self._select_focus_minutes(m))
            presets.addWidget(b)
            self._focus_preset_buttons[mins] = b
        lay.addLayout(presets)
        self._highlight_focus_presets()

        actions = QHBoxLayout()
        self._focus_start_btn = QPushButton("✦ 开启誓约专注")
        self._focus_start_btn.clicked.connect(lambda: self._on_start_focus(self._focus_minutes))
        actions.addWidget(self._focus_start_btn)

        self._focus_stop_btn = QPushButton("提前结束")
        self._focus_stop_btn.setObjectName("GhostBtn")
        self._focus_stop_btn.clicked.connect(self._on_stop_focus)
        actions.addWidget(self._focus_stop_btn)
        lay.addLayout(actions)

        # Health Water Cycle & Custom Countdown Alarm Card
        rem_card = QFrame()
        rem_card.setStyleSheet(
            "QFrame { background: rgba(54, 18, 40, 190); border: 1px solid rgba(245, 206, 138, 125); border-radius: 12px; }"
        )
        rl = QVBoxLayout(rem_card)
        rl.setContentsMargins(10, 8, 10, 8)
        rl.setSpacing(6)

        rl_hdr = QLabel("⏰ 定时闹钟 & 护眼喝水提醒")
        rl_hdr.setStyleSheet("border: none; background: transparent; color: #FFE0A6; font-weight: 700; font-size: 12px;")
        rl.addWidget(rl_hdr)

        water_row = QHBoxLayout()
        w_lbl = QLabel("定时喝水提醒：")
        w_lbl.setStyleSheet("border: none; background: transparent; font-size: 11px;")
        water_row.addWidget(w_lbl)
        self._water_combo = QComboBox()
        self._water_combo.addItem("关闭", 0)
        self._water_combo.addItem("每 30 分钟", 30)
        self._water_combo.addItem("每 45 分钟", 45)
        self._water_combo.addItem("每 60 分钟", 60)
        self._water_combo.currentIndexChanged.connect(self._on_water_combo_changed)
        water_row.addWidget(self._water_combo, 1)
        rl.addLayout(water_row)

        alarm_row = QHBoxLayout()
        alarm_row.setSpacing(5)
        self._alarm_text = QLineEdit()
        self._alarm_text.setPlaceholderText("提醒内容，如：取外卖/开会")
        alarm_row.addWidget(self._alarm_text, 1)

        self._alarm_mins = QLineEdit("15")
        self._alarm_mins.setFixedWidth(42)
        self._alarm_mins.setAlignment(Qt.AlignmentFlag.AlignCenter)
        alarm_row.addWidget(self._alarm_mins)

        m_unit = QLabel("分")
        m_unit.setStyleSheet("border: none; background: transparent; font-size: 11px;")
        alarm_row.addWidget(m_unit)

        alarm_btn = QPushButton("设定")
        alarm_btn.setStyleSheet("padding: 5px 10px; font-size: 11px;")
        alarm_btn.clicked.connect(self._emit_set_alarm)
        alarm_row.addWidget(alarm_btn)

        self._alarm_cancel_btn = QPushButton("取消")
        self._alarm_cancel_btn.setObjectName("GhostBtn")
        self._alarm_cancel_btn.setStyleSheet("padding: 5px 8px; font-size: 11px;")
        self._alarm_cancel_btn.setEnabled(False)
        self._alarm_cancel_btn.clicked.connect(self._emit_cancel_alarm)
        alarm_row.addWidget(self._alarm_cancel_btn)
        rl.addLayout(alarm_row)

        self._alarm_status = QLabel("当前暂无倒计时闹钟")
        self._alarm_status.setStyleSheet("border: none; background: transparent; color: #EAD0DC; font-size: 11px;")
        rl.addWidget(self._alarm_status)
        lay.addWidget(rem_card)

        lay.addStretch(1)
        scroll = self._make_transparent_scroll(page)
        outer_lay.addWidget(scroll, 1)
        return outer

    def _on_water_combo_changed(self) -> None:
        if self._on_set_water_reminder:
            self._on_set_water_reminder(int(self._water_combo.currentData() or 0))

    def _emit_set_alarm(self) -> None:
        text = self._alarm_text.text().strip() or "时间到啦，人类"
        try:
            mins = max(1, min(480, int(self._alarm_mins.text().strip())))
        except Exception:
            mins = 15
            self._alarm_mins.setText("15")
        if self._on_set_alarm:
            self._on_set_alarm(text, mins)

    def _emit_cancel_alarm(self) -> None:
        if self._on_cancel_alarm:
            self._on_cancel_alarm()

    def set_alarm_status(self, text: str, active: Optional[bool] = None) -> None:
        self._alarm_status.setText(text)
        if active is not None:
            self._alarm_cancel_btn.setEnabled(bool(active))

    def _handle_clear_chat_click(self) -> None:
        self.clear_chat_messages()
        if self._on_clear_chat:
            self._on_clear_chat()

    def clear_chat_messages(self) -> None:
        while self._chat_layout.count() > 1:
            old = self._chat_layout.takeAt(0)
            if old.widget():
                old.widget().deleteLater()

    def _select_focus_minutes(self, mins: int) -> None:
        self._focus_minutes = mins
        self._highlight_focus_presets()
        if not self._focus_active_flag:
            self._focus_ring.set_state(FocusState(active=False, remaining_sec=mins * 60, duration_min=mins))

    def _highlight_focus_presets(self) -> None:
        for mins, btn in self._focus_preset_buttons.items():
            if mins == self._focus_minutes:
                btn.setStyleSheet("background-color: rgba(212, 34, 78, 225); border: 1px solid #FFE0A6; font-weight: 700;")
            else:
                btn.setStyleSheet("")

    def update_focus(self, focus: FocusState) -> None:
        self._focus_active_flag = bool(focus.active)
        self._focus_ring.set_state(focus)
        if focus.active:
            self._focus_start_btn.setText("✦ 专注监督中...")
            self._focus_start_btn.setEnabled(False)
        else:
            self._focus_start_btn.setText("✦ 开启誓约专注")
            self._focus_start_btn.setEnabled(True)

    def _build_gallery_tab(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setSpacing(8)

        card = QFrame()
        card.setStyleSheet("QFrame { background: rgba(60, 18, 44, 190); border: 1px solid rgba(245, 206, 138, 145); border-radius: 12px; }")
        cl = QVBoxLayout(card)
        cl.setContentsMargins(12, 10, 12, 10)
        cl.setSpacing(6)

        self._bond_title = QLabel("Lv.1 · 初遇月影")
        self._bond_title.setStyleSheet("border: none; background: transparent; font-size: 14px; font-weight: 700; color: #FFE0A6;")
        cl.addWidget(self._bond_title)

        self._bond_bar = QProgressBar()
        self._bond_bar.setRange(0, 100)
        cl.addWidget(self._bond_bar)

        stats_row = QHBoxLayout()
        self._bond_stats = QLabel("好感 20 XP · 摸头 0 · 投喂 0 · 对话 0")
        self._bond_stats.setStyleSheet("border: none; background: transparent; color: #EAD0DC; font-size: 11px;")
        stats_row.addWidget(self._bond_stats, 1)

        self._unlocked_lbl = QLabel("已解锁 0 / 52")
        self._unlocked_lbl.setStyleSheet("border: none; background: transparent; color: #FFE0A6; font-size: 11px; font-weight: 700;")
        stats_row.addWidget(self._unlocked_lbl)

        rnd_btn = QPushButton("🎲 随机听")
        rnd_btn.setObjectName("GhostBtn")
        rnd_btn.setStyleSheet("padding: 3px 7px; font-size: 10px;")
        rnd_btn.clicked.connect(self._play_random_gallery)
        stats_row.addWidget(rnd_btn)

        stp_btn = QPushButton("⏹ 停播")
        stp_btn.setObjectName("GhostBtn")
        stp_btn.setStyleSheet("padding: 3px 7px; font-size: 10px;")
        stp_btn.clicked.connect(self._stop_gallery_voice)
        stats_row.addWidget(stp_btn)
        cl.addLayout(stats_row)

        streak_row = QHBoxLayout()
        self._streak_lbl = QLabel("🔥 连签 0 天 · 红球最高 0 连击 · 占卜 0 次")
        self._streak_lbl.setStyleSheet("border: none; background: transparent; color: #FFE0A6; font-size: 11px;")
        streak_row.addWidget(self._streak_lbl, 1)

        self._checkin_btn = QPushButton("📅 今日签到")
        self._checkin_btn.setObjectName("GhostBtn")
        self._checkin_btn.setStyleSheet("padding: 3px 8px; font-size: 10px;")
        self._checkin_btn.clicked.connect(self._trigger_daily_checkin)
        streak_row.addWidget(self._checkin_btn)
        cl.addLayout(streak_row)
        lay.addWidget(card)

        ach_grid = QGridLayout()
        ach_grid.setSpacing(4)
        badges = [
            ("pats", "💕 温柔守护", "摸头≥10"),
            ("feeds", "🍰 甜点投喂", "投喂≥5"),
            ("rally", "🔴 红球大师", "接球≥5"),
            ("fortune", "🔮 命运占卜", "占卜≥3"),
            ("streak", "🔥 三日誓约", "连签≥3天"),
            ("focus", "⏱ 专注同契", "专注≥1次"),
        ]
        for idx, (bkey, title, cond) in enumerate(badges):
            badge = QLabel(f"{title} · {cond}")
            badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
            badge.setStyleSheet(
                "background: rgba(34, 16, 28, 175); border: 1px solid rgba(255, 220, 232, 35); "
                "border-radius: 7px; padding: 3px 4px; font-size: 10px; color: #9F8A96;"
            )
            ach_grid.addWidget(badge, idx // 3, idx % 3)
            self._badge_labels[bkey] = (badge, title, cond)
        lay.addLayout(ach_grid)

        # Category filter strip
        filters = [
            ("all", "全部"),
            ("greet", "问候"),
            ("interact", "互动"),
            ("treat", "甜点/装"),
            ("focus", "专注/窗"),
            ("yandere", "血月"),
            ("chat", "对话"),
        ]
        f_row = QHBoxLayout()
        f_row.setSpacing(4)
        for fkey, flabel in filters:
            fb = QPushButton(flabel)
            fb.setObjectName("GhostBtn")
            fb.setStyleSheet("padding: 3px 5px; font-size: 10px;")
            fb.clicked.connect(lambda _chk, k=fkey: self._set_gallery_filter(k))
            f_row.addWidget(fb)
            self._filter_buttons[fkey] = fb
        lay.addLayout(f_row)

        cont = QWidget()
        self._gallery_layout = QVBoxLayout(cont)
        self._gallery_layout.setContentsMargins(2, 2, 6, 2)
        self._gallery_layout.setSpacing(6)
        self._gallery_layout.addStretch(1)
        scroll = self._make_transparent_scroll(cont)
        lay.addWidget(scroll, 1)
        self._highlight_filter_buttons()
        return page

    @staticmethod
    def _matches_gallery_filter(cat: str, fkey: str) -> bool:
        if fkey == "all":
            return True
        groups = {
            "greet": {"greeting", "official", "bond"},
            "interact": {"pat", "poke", "drag", "drop", "action", "toy"},
            "treat": {"feed", "dress"},
            "focus": {"focus", "peek", "window", "idle", "app", "care"},
            "yandere": {"yandere"},
            "chat": {"chat"},
        }
        return cat in groups.get(fkey, set())

    def _set_gallery_filter(self, fkey: str) -> None:
        self._gallery_filter = fkey
        self._highlight_filter_buttons()
        self._rebuild_gallery_rows()

    def _highlight_filter_buttons(self) -> None:
        for k, btn in self._filter_buttons.items():
            if k == self._gallery_filter:
                btn.setStyleSheet("background-color: rgba(212, 34, 78, 225); border: 1px solid #FFE0A6; padding: 3px 5px; font-size: 10px; font-weight: 700;")
            else:
                btn.setStyleSheet("padding: 3px 5px; font-size: 10px;")

    def _play_random_gallery(self) -> None:
        pool = [vl for vl in self._all_gallery_lines if self._matches_gallery_filter(vl.category, self._gallery_filter)]
        if not pool:
            pool = list(self._all_gallery_lines)
        if pool:
            self._on_play_gallery(random.choice(pool).id)

    def _stop_gallery_voice(self) -> None:
        if self._on_stop_voice:
            self._on_stop_voice()

    def _trigger_daily_checkin(self) -> None:
        if self._on_daily_checkin:
            self._on_daily_checkin()

    def populate_gallery(self, lines: List[VoiceLine]) -> None:
        self._all_gallery_lines = list(lines)
        self._rebuild_gallery_rows()

    def _rebuild_gallery_rows(self) -> None:
        self._gallery_buttons.clear()
        while self._gallery_layout.count() > 1:
            item = self._gallery_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

        for vl in self._all_gallery_lines:
            if not self._matches_gallery_filter(vl.category, self._gallery_filter):
                continue
            mark = "✦" if vl.id in self._unlocked_ids else "▶"
            short = vl.text if len(vl.text) <= 20 else vl.text[:19] + "…"
            row = QPushButton(f"{mark} [{vl.mood.label_zh}] {short} ({vl.duration:.1f}s)")
            row.setToolTip(vl.text)
            row.setObjectName("GhostBtn")
            row.clicked.connect(lambda _chk, lid=vl.id: self._on_play_gallery(lid))
            self._gallery_layout.insertWidget(self._gallery_layout.count() - 1, row)
            self._gallery_buttons[vl.id] = row
        self._style_gallery_buttons()

        total = len(self._all_gallery_lines)
        unlocked = len([v for v in self._all_gallery_lines if v.id in self._unlocked_ids])
        self._unlocked_lbl.setText(f"已解锁 {unlocked} / {total}")

    def _style_gallery_buttons(self) -> None:
        for lid, btn in self._gallery_buttons.items():
            if lid == self._active_voice_id:
                btn.setStyleSheet(
                    "background-color: rgba(188, 28, 68, 220); border: 1px solid #FFE0A6; "
                    "text-align: left; padding: 7px 10px; font-size: 12px; font-weight: 700;"
                )
            else:
                btn.setStyleSheet("text-align: left; padding: 7px 10px; font-size: 12px;")

    def set_active_voice_id(self, line_id: Optional[str]) -> None:
        self._active_voice_id = line_id
        self._style_gallery_buttons()

    def update_bond(self, state: BondState) -> None:
        self._bond_title.setText(f"Lv.{state.level} · 「{state.title}」")
        span = max(1, state.next_level_xp - state.level_floor_xp)
        pct = 100 if state.level >= 10 else int(min(100, ((state.affection_xp - state.level_floor_xp) / span) * 100))
        self._bond_bar.setValue(pct)
        self._bond_stats.setText(
            f"好感 {state.affection_xp} XP · 摸头 {state.total_pats} · 投喂 {state.total_feeds} · 对话 {state.total_chats}"
        )
        desk_today = int(state.desk_today_keys) + int(state.desk_today_clicks)
        desk_suffix = f" · 敲击 {desk_today:,}" if desk_today > 0 else ""
        self._streak_lbl.setText(
            f"🔥 连签 {state.checkin_streak} · 红球 {state.ball_best_rally} · 羽球 {state.badminton_best_rally} · 占卜 {state.total_fortunes}{desk_suffix}"
        )
        if hasattr(self, "_desk_stats_lbl"):
            self._desk_stats_lbl.setText(
                f"今日敲击 {desk_today:,} 次（键盘 {int(state.desk_today_keys):,} · 鼠标 {int(state.desk_today_clicks):,}）"
                f" · 累计 {int(state.desk_total_inputs):,} 次（每 500 次 +3 好感）"
            )
        if hasattr(self, "_game_bd_stats_lbl"):
            self._game_bd_stats_lbl.setText(
                f"战绩 {state.badminton_wins} 胜 {state.badminton_losses} 负 · 最高连拍 {state.badminton_best_rally} 拍"
            )
        if hasattr(self, "_game_mg_stats_lbl"):
            self._game_mg_stats_lbl.setText(
                f"猜拳 {state.rps_wins} 胜 {state.rps_losses} 负 · 问答正确 {state.quiz_correct} / {state.quiz_total}"
            )
        today_str = datetime.date.today().isoformat()
        checked_today = state.last_checkin_date == today_str
        self._checkin_btn.setText("✅ 今日已签" if checked_today else "📅 今日签到")
        if checked_today:
            self._checkin_btn.setStyleSheet(
                "background-color: rgba(44, 96, 66, 210); border: 1px solid #9CF2C4; padding: 3px 8px; font-size: 10px; color: #E4FFF0;"
            )
        else:
            self._checkin_btn.setStyleSheet("padding: 3px 8px; font-size: 10px;")

        unlocked_flags = {
            "pats": state.total_pats >= 10,
            "feeds": state.total_feeds >= 5,
            "rally": state.ball_best_rally >= 5,
            "fortune": state.total_fortunes >= 3,
            "streak": state.checkin_streak >= 3,
            "focus": state.focus_completed >= 1,
        }
        for bkey, (lbl, title, cond) in self._badge_labels.items():
            ok = unlocked_flags.get(bkey, False)
            if ok:
                lbl.setText(f"✦ {title}")
                lbl.setStyleSheet(
                    "background: rgba(154, 24, 58, 195); border: 1px solid #FFE0A6; "
                    "border-radius: 7px; padding: 3px 4px; font-size: 10px; color: #FFE8C2; font-weight: 700;"
                )
            else:
                lbl.setText(f"{title} · {cond}")
                lbl.setStyleSheet(
                    "background: rgba(34, 16, 28, 175); border: 1px solid rgba(255, 220, 232, 35); "
                    "border-radius: 7px; padding: 3px 4px; font-size: 10px; color: #9F8A96;"
                )

        self._satiety_lbl.setText(f"🍰 饱食 {state.satiety}%")
        self._satiety_bar.setValue(state.satiety)
        self._care_mood_lbl.setText(f"💖 心情 {state.mood_score}%")
        self._care_mood_bar.setValue(state.mood_score)
        new_unlocked = set(state.unlocked_lines)
        if new_unlocked != self._unlocked_ids:
            self._unlocked_ids = new_unlocked
            self._rebuild_gallery_rows()

    def _build_settings_tab(self) -> QWidget:
        page = QWidget()
        outer = QVBoxLayout(page)
        outer.setContentsMargins(0, 0, 0, 0)

        self._perf_hud = QLabel("资源占用：内存 -- MB · CPU --% · -- FPS · 显存 0 MB")
        self._perf_hud.setStyleSheet(
            "background: rgba(46, 18, 38, 215); border: 1px solid rgba(245, 206, 138, 125); "
            "border-radius: 9px; padding: 6px 10px; color: #FFE0A6; font-size: 11px;"
        )
        outer.addWidget(self._perf_hud)

        body = QWidget()
        lay = QVBoxLayout(body)
        lay.setSpacing(8)

        self._scale_lbl = QLabel("角色大小：100%")
        lay.addWidget(self._scale_lbl)
        self._scale_slider = QSlider(Qt.Orientation.Horizontal)
        self._scale_slider.setRange(50, 200)
        self._scale_slider.valueChanged.connect(self._handle_scale_slider)
        lay.addWidget(self._scale_slider)

        self._vol_lbl = QLabel("语音与音效音量：85%")
        lay.addWidget(self._vol_lbl)
        self._vol_slider = QSlider(Qt.Orientation.Horizontal)
        self._vol_slider.setRange(0, 100)
        self._vol_slider.valueChanged.connect(self._handle_vol_slider)
        self._vol_slider.sliderReleased.connect(self._handle_vol_release)
        lay.addWidget(self._vol_slider)

        self._chk_top = QCheckBox("始终置顶显示 (Always on Top)")
        self._chk_spy = QCheckBox("智能前台感知 (看视频/写代码/游戏反应)")
        self._chk_patrol = QCheckBox("允许沿着任务栏 Q 弹蹦跳散步")
        self._chk_perch = QCheckBox("拖至窗口标题栏自动坐上栖息并跟随")
        self._chk_peek = QCheckBox("偶尔躲在屏幕边缘「暗中观察」")
        self._chk_gravity = QCheckBox("开启桌面物理抛起与重力弹跳")
        self._chk_typing = QCheckBox("开启打字律动陪伴（零按键记录）")
        self._chk_chime = QCheckBox("整点轻声语音报时")
        self._chk_ghost = QCheckBox("鼠标穿透锁定（游戏防误触 · Ctrl+Alt+G）")
        self._chk_autostart = QCheckBox("🚀 开机自动静默启动（无黑框）")
        lay.addWidget(self._chk_top)
        lay.addWidget(self._chk_spy)
        lay.addWidget(self._chk_patrol)
        lay.addWidget(self._chk_perch)
        lay.addWidget(self._chk_peek)
        lay.addWidget(self._chk_gravity)
        lay.addWidget(self._chk_typing)
        lay.addWidget(self._chk_chime)
        lay.addWidget(self._chk_ghost)
        lay.addWidget(self._chk_autostart)

        lay.addWidget(QLabel("性能节能模式"))
        self._perf_combo = QComboBox()
        self._perf_combo.addItem("自动变频 (互动60Hz / 挂机24Hz / 离开5Hz)", PerfMode.AUTO.value)
        self._perf_combo.addItem("极致省电 (适合核显/轻薄本: 30Hz/12Hz)", PerfMode.ECO.value)
        self._perf_combo.addItem("满帧炫彩 (锁定60Hz丝滑特效)", PerfMode.ULTRA.value)
        lay.addWidget(self._perf_combo)

        lay.addWidget(QLabel("AI自由对话实时发声引擎"))
        self._tts_combo = QComboBox()
        self._tts_combo.addItem("仅本地原声克隆语音包 (默认 · 零网络零显存)", "pack_only")
        self._tts_combo.addItem("RTX 声纹克隆 (Qwen3-TTS · 用完自动释放显存)", "gpu")
        self._tts_combo.addItem("极速云端 TTS (0 MB VRAM · 需自定义自由对话)", "edge")
        lay.addWidget(self._tts_combo)

        lay.addWidget(QLabel("互动语音冷却"))
        self._cooldown_combo = QComboBox()
        for label, secs in [
            ("关闭冷却（每次互动都说话）", 0),
            ("30 秒", 30),
            ("60 秒（推荐 · 温柔防刷屏）", 60),
            ("120 秒（安静伴随）", 120),
            ("300 秒（极简静谧）", 300),
        ]:
            self._cooldown_combo.addItem(label, secs)
        lay.addWidget(self._cooldown_combo)

        lay.addWidget(QLabel("AI 服务商（支持主流模型与兼容接口）"))
        self._provider_combo = QComboBox()
        for preset in PROVIDER_PRESETS:
            self._provider_combo.addItem(preset.label, preset.key)
        self._provider_combo.currentIndexChanged.connect(self._on_provider_selected)
        lay.addWidget(self._provider_combo)

        lay.addWidget(QLabel("AI 接口地址（留空纯离线）"))
        self._api_url = QLineEdit()
        self._api_url.setPlaceholderText("如 https://api.deepseek.com（留空则纯离线）")
        self._api_url.textChanged.connect(lambda _t: self._schedule_auto_fetch(False))
        self._api_url.editingFinished.connect(lambda: self._schedule_auto_fetch(False))
        lay.addWidget(self._api_url)

        lay.addWidget(QLabel("API Key (Ollama 等本地模型可留空)"))
        self._api_key = QLineEdit()
        self._api_key.setEchoMode(QLineEdit.EchoMode.Password)
        self._api_key.setPlaceholderText("sk-...（粘贴后自动读取可用模型）")
        self._api_key.textChanged.connect(lambda _t: self._schedule_auto_fetch(False))
        self._api_key.editingFinished.connect(lambda: self._schedule_auto_fetch(False))
        lay.addWidget(self._api_key)

        lay.addWidget(QLabel("对话与识屏模型（填入地址与 Key 自动拉取）"))
        model_row = QHBoxLayout()
        model_row.setSpacing(6)
        self._api_model = QComboBox()
        self._api_model.setEditable(True)
        self._api_model.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self._api_model.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self._api_model.setMinimumContentsLength(14)
        if self._api_model.lineEdit() is not None:
            self._api_model.lineEdit().setPlaceholderText("粘贴 API Key 后自动拉取实时模型，也可手动输入")
        model_row.addWidget(self._api_model, 1)

        self._fetch_models_btn = QPushButton("🔄 获取")
        self._fetch_models_btn.setObjectName("GhostBtn")
        self._fetch_models_btn.setStyleSheet("padding: 6px 10px; font-size: 11px;")
        self._fetch_models_btn.setToolTip("从当前 API 接口自动获取可用模型列表")
        self._fetch_models_btn.clicked.connect(lambda: self._emit_fetch_models(auto=False))
        model_row.addWidget(self._fetch_models_btn)
        lay.addLayout(model_row)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(6)
        self._test_api_btn = QPushButton("✦ 测试 API 连通性")
        self._test_api_btn.setObjectName("GhostBtn")
        self._test_api_btn.clicked.connect(self._emit_test_api)
        btn_row.addWidget(self._test_api_btn)

        save_btn = QPushButton("✦ 保存并生效")
        save_btn.clicked.connect(self._emit_save)
        btn_row.addWidget(save_btn, 1)
        lay.addLayout(btn_row)

        self._persona_btn = QPushButton("✎ 编辑角色设定（当前：默认月下人设）")
        self._persona_btn.setObjectName("GhostBtn")
        self._persona_btn.setStyleSheet("padding: 6px 10px; font-size: 12px;")
        self._persona_btn.clicked.connect(lambda: self._on_open_persona and self._on_open_persona())
        lay.addWidget(self._persona_btn)

        self._api_test_status = QLabel("")
        self._api_test_status.setWordWrap(True)
        self._api_test_status.setStyleSheet("color: #EAD0DC; font-size: 11px;")
        lay.addWidget(self._api_test_status)

        # Weather, Day/Night & Festival/Birthday card
        env_card = QFrame()
        env_card.setStyleSheet(
            "QFrame { background: rgba(54, 18, 40, 190); border: 1px solid rgba(245, 206, 138, 120); border-radius: 11px; }"
        )
        el = QVBoxLayout(env_card)
        el.setContentsMargins(10, 8, 10, 8)
        el.setSpacing(6)

        env_hdr = QLabel("🌦️ 昼夜、天气与节日联动")
        env_hdr.setStyleSheet("border: none; background: transparent; color: #FFE0A6; font-weight: 700; font-size: 12px;")
        el.addWidget(env_hdr)

        self._chk_weather_enabled = QCheckBox("开启天气与撑伞特效联动（点击即刻生效）")
        self._chk_weather_enabled.setStyleSheet("background: transparent;")
        self._chk_weather_enabled.toggled.connect(self._on_weather_master_toggled)
        el.addWidget(self._chk_weather_enabled)

        self._weather_combo = QComboBox()
        self._weather_combo.addItem("自动获取实时天气（推荐）", "auto")
        self._weather_combo.addItem("☀️ 晴朗（默认微风花瓣）", "clear")
        self._weather_combo.addItem("🌧 下雨（撑哥特小伞 + 雨丝）", "rain")
        self._weather_combo.addItem("❄️ 下雪（飘微雪 + 轻颤）", "snow")
        self._weather_combo.addItem("🚫 关闭天气特效", "off")
        self._weather_combo.currentIndexChanged.connect(self._on_weather_combo_changed)
        el.addWidget(self._weather_combo)

        city_row = QHBoxLayout()
        city_row.setSpacing(6)
        self._weather_city = QLineEdit()
        self._weather_city.setPlaceholderText("城市名（留空自动定位，如 北京 / Tokyo）")
        city_row.addWidget(self._weather_city, 1)

        self._refresh_weather_btn = QPushButton("🔄 刷新")
        self._refresh_weather_btn.setObjectName("GhostBtn")
        self._refresh_weather_btn.setStyleSheet("padding: 5px 9px; font-size: 11px;")
        self._refresh_weather_btn.clicked.connect(
            lambda: self._on_refresh_weather and self._on_refresh_weather(self._weather_city.text().strip())
        )
        city_row.addWidget(self._refresh_weather_btn)
        el.addLayout(city_row)

        self._weather_status_lbl = QLabel("天气状态：等待刷新…")
        self._weather_status_lbl.setWordWrap(True)
        self._weather_status_lbl.setStyleSheet("border: none; background: transparent; color: #EAD0DC; font-size: 11px;")
        el.addWidget(self._weather_status_lbl)

        bday_row = QHBoxLayout()
        bday_row.setSpacing(6)
        self._birthday_input = QLineEdit()
        self._birthday_input.setPlaceholderText("你的生日 MM-DD（如 05-20）")
        self._birthday_input.editingFinished.connect(self._on_birthday_finished)
        bday_row.addWidget(self._birthday_input, 1)

        fest_btn = QPushButton("🎉 节日预览")
        fest_btn.setObjectName("GhostBtn")
        fest_btn.setStyleSheet("padding: 5px 9px; font-size: 11px;")
        fest_btn.clicked.connect(lambda: self._on_trigger_festival_preview and self._on_trigger_festival_preview())
        bday_row.addWidget(fest_btn)
        el.addLayout(bday_row)

        self._chk_late_night = QCheckBox("深夜 (00:00–05:00) 自动微倦陪伴并轻声催睡")
        self._chk_late_night.setStyleSheet("background: transparent;")
        self._chk_late_night.toggled.connect(
            lambda chk: self._on_patch_env_config and self._on_patch_env_config({"late_night_sleepy_enabled": bool(chk)})
        )
        el.addWidget(self._chk_late_night)
        lay.addWidget(env_card)

        # GitHub Releases One-Click Update Checker card
        upd_card = QFrame()
        upd_card.setStyleSheet(
            "QFrame { background: rgba(54, 18, 40, 190); border: 1px solid rgba(245, 206, 138, 120); border-radius: 11px; }"
        )
        ul = QVBoxLayout(upd_card)
        ul.setContentsMargins(10, 8, 10, 8)
        ul.setSpacing(6)

        upd_top = QHBoxLayout()
        upd_top.setSpacing(6)
        ver_lbl = QLabel(f"🔄 版本与更新 · {APP_VERSION}")
        ver_lbl.setStyleSheet("border: none; background: transparent; color: #FFE0A6; font-weight: 700; font-size: 12px;")
        upd_top.addWidget(ver_lbl, 1)
        ul.addLayout(upd_top)

        self._chk_auto_update = QCheckBox("启动时静默检查 GitHub Releases 新版本")
        self._chk_auto_update.setStyleSheet("background: transparent;")
        self._chk_auto_update.toggled.connect(
            lambda chk: self._on_patch_env_config and self._on_patch_env_config({"auto_check_updates": bool(chk)})
        )
        ul.addWidget(self._chk_auto_update)

        upd_btns = QHBoxLayout()
        upd_btns.setSpacing(6)
        self._check_update_btn = QPushButton("🔄 一键检查更新")
        self._check_update_btn.setObjectName("GhostBtn")
        self._check_update_btn.setStyleSheet("padding: 6px 10px; font-size: 11px;")
        self._check_update_btn.clicked.connect(self._emit_check_update)
        upd_btns.addWidget(self._check_update_btn, 1)

        self._open_release_btn = QPushButton("⬇ 下载新版")
        self._open_release_btn.setStyleSheet("padding: 6px 10px; font-size: 11px;")
        self._open_release_btn.clicked.connect(self._open_release_page)
        self._open_release_btn.hide()
        upd_btns.addWidget(self._open_release_btn)
        ul.addLayout(upd_btns)

        self._update_status_lbl = QLabel(f"当前运行 {APP_VERSION}，点击即可比对 GitHub 最新版本")
        self._update_status_lbl.setWordWrap(True)
        self._update_status_lbl.setStyleSheet("border: none; background: transparent; color: #EAD0DC; font-size: 11px;")
        ul.addWidget(self._update_status_lbl)
        lay.addWidget(upd_card)

        hotkey_hint = QLabel("快捷键：Ctrl+Alt+L 显隐 · Ctrl+Alt+B 桌案模式 · Ctrl+Alt+G 穿透锁定 · 滚轮缩放")
        hotkey_hint.setStyleSheet("color: #CAA8BA; font-size: 11px;")
        lay.addWidget(hotkey_hint)
        lay.addStretch(1)

        scroll = self._make_transparent_scroll(body)
        outer.addWidget(scroll, 1)
        return page

    def set_persona_status(self, is_custom: bool) -> None:
        if hasattr(self, "_persona_btn"):
            tag = "已自定义人设" if is_custom else "默认月下人设"
            self._persona_btn.setText(f"✎ 编辑角色设定（当前：{tag}）")

    def set_weather_status(self, text: str, ok: bool = True) -> None:
        if hasattr(self, "_weather_status_lbl"):
            color = "#9CF2C4" if ok else "#FF96A8"
            self._weather_status_lbl.setStyleSheet(f"border: none; background: transparent; color: {color}; font-size: 11px;")
            self._weather_status_lbl.setText(text)

    def _on_weather_master_toggled(self, checked: bool) -> None:
        target = (self._last_enabled_weather_mode or "auto") if checked else "off"
        if target == "off" and checked:
            target = "auto"
        self._weather_combo.blockSignals(True)
        for idx in range(self._weather_combo.count()):
            if self._weather_combo.itemData(idx) == target:
                self._weather_combo.setCurrentIndex(idx)
                break
        self._weather_combo.blockSignals(False)
        if self._on_set_weather_mode:
            self._on_set_weather_mode(target)

    def _on_weather_combo_changed(self) -> None:
        mode = str(self._weather_combo.currentData() or "auto")
        if mode != "off":
            self._last_enabled_weather_mode = mode
        self._chk_weather_enabled.blockSignals(True)
        self._chk_weather_enabled.setChecked(mode != "off")
        self._chk_weather_enabled.blockSignals(False)
        if self._on_set_weather_mode:
            self._on_set_weather_mode(mode)

    def _on_birthday_finished(self) -> None:
        raw_bday = self._birthday_input.text().strip()
        norm_bday = normalize_birthday(raw_bday)
        if raw_bday and not norm_bday:
            self.set_weather_status("生日格式请写如 05-20（月-日），未保存无效输入。", ok=False)
            return
        if norm_bday != raw_bday:
            self._birthday_input.setText(norm_bday)
        if self._on_patch_env_config:
            self._on_patch_env_config({"user_birthday": norm_bday})
            if norm_bday:
                self.set_weather_status(f"已保存生日 ({norm_bday})，生日当天会自动触发惊喜~", ok=True)

    def _emit_check_update(self) -> None:
        self.set_update_checking()
        if self._on_check_update:
            self._on_check_update()

    def set_update_checking(self) -> None:
        self._check_update_btn.setEnabled(False)
        self._check_update_btn.setText("⏳ 检查中...")
        self._update_status_lbl.setStyleSheet("border: none; background: transparent; color: #FFE0A6; font-size: 11px;")
        self._update_status_lbl.setText("⏳ 正在查询 GitHub Releases 最新版本...")

    def set_update_result(self, info: UpdateInfo) -> None:
        self._check_update_btn.setEnabled(True)
        self._check_update_btn.setText("🔄 一键检查更新")
        if not info.ok:
            self._open_release_btn.hide()
            self._update_status_lbl.setStyleSheet("border: none; background: transparent; color: #FF96A8; font-size: 11px;")
            self._update_status_lbl.setText(info.error or "检查更新失败")
            return
        if info.has_update:
            self._latest_release_url = info.release_url
            self._open_release_btn.show()
            notes = f"\n更新说明：{info.release_notes}" if info.release_notes else ""
            self._update_status_lbl.setStyleSheet("border: none; background: transparent; color: #FFE0A6; font-size: 11px; font-weight: 700;")
            self._update_status_lbl.setText(
                f"✨ 发现新版本 {info.latest_version}（当前 {info.current_version}）！{notes}"
            )
        else:
            self._open_release_btn.hide()
            self._update_status_lbl.setStyleSheet("border: none; background: transparent; color: #9CF2C4; font-size: 11px;")
            self._update_status_lbl.setText(f"✅ 已是最新版本 ({info.latest_version})")

    def _open_release_page(self) -> None:
        url = self._latest_release_url or "https://github.com/LunarTHeresa/LunarVowPet/releases/latest"
        QDesktopServices.openUrl(QUrl(url))

    def set_autostart_state(self, enabled: bool) -> None:
        self._chk_autostart.setChecked(bool(enabled))

    def _handle_vol_slider(self, val: int) -> None:
        self._vol_lbl.setText(f"语音与音效音量：{val}%")
        if self._on_volume_preview:
            self._on_volume_preview(max(0.0, min(1.0, val / 100.0)))

    def _handle_vol_release(self) -> None:
        if self._on_volume_release:
            self._on_volume_release()

    def _handle_scale_slider(self, val: int) -> None:
        self._scale_lbl.setText(f"角色大小：{val}%")
        self._highlight_size_buttons(val)
        self._on_scale_preview(val / 100.0)

    @staticmethod
    def _is_mismatched_preset_model(model: str, base_url: str) -> bool:
        clean_m = (model or "").strip()
        if not clean_m or not (base_url or "").strip():
            return False
        cur_preset = match_provider_preset(base_url)
        if cur_preset.key == "custom":
            return False
        for p in PROVIDER_PRESETS:
            if p.key != cur_preset.key and clean_m in p.fallback_models:
                return clean_m not in cur_preset.fallback_models
        return False

    def _populate_model_choices(self, models: List[str], desired_model: Optional[str] = None, prefer_first: bool = False) -> None:
        url = self._api_url.text().strip()
        cur = (self._api_model.currentText() if desired_model is None else desired_model).strip()
        if self._is_mismatched_preset_model(cur, url):
            cur = ""

        deduped: List[str] = []
        seen = set()
        for m in models:
            s = str(m or "").strip()
            if s and s not in seen:
                seen.add(s)
                deduped.append(s)

        self._api_model.blockSignals(True)
        self._api_model.clear()
        for m in deduped:
            self._api_model.addItem(m)

        if prefer_first and deduped and cur not in deduped:
            self._api_model.setCurrentIndex(0)
        elif cur and cur in deduped:
            self._api_model.setCurrentIndex(deduped.index(cur))
        elif cur:
            self._api_model.setEditText(cur)
        elif deduped:
            self._api_model.setCurrentIndex(0)
        else:
            self._api_model.setEditText("")
        self._api_model.blockSignals(False)

    def _sync_provider_combo_to_url(self, url: str) -> None:
        preset = match_provider_preset(url)
        self._provider_combo.blockSignals(True)
        for idx in range(self._provider_combo.count()):
            if self._provider_combo.itemData(idx) == preset.key:
                self._provider_combo.setCurrentIndex(idx)
                break
        self._provider_combo.blockSignals(False)

    def _on_provider_selected(self, idx: int) -> None:
        pkey = str(self._provider_combo.itemData(idx) or "custom")
        preset = match_provider_preset("", key=pkey)
        if pkey == "custom":
            self._api_key.setPlaceholderText("sk-...（粘贴后自动读取可用模型）")
            self._api_test_status.setStyleSheet("color: #EAD0DC; font-size: 11px;")
            self._api_test_status.setText("已选自定义接口：填入兼容地址与 Key 后将自动从接口拉取模型。")
            return

        self._api_url.blockSignals(True)
        self._api_url.setText(preset.base_url)
        self._api_url.blockSignals(False)
        # Keep model box empty until live /models fetch succeeds so hardcoded names never masquerade as fetched models
        self._populate_model_choices([], desired_model="")
        if preset.requires_key:
            self._api_key.setPlaceholderText("sk-...（粘贴后自动拉取实时模型）")
        else:
            self._api_key.setPlaceholderText("本地 Ollama 无需填写 API Key")

        self._last_auto_fetch_key = ("", "")
        has_key_or_local = bool(self._api_key.text().strip()) or not preset.requires_key
        if has_key_or_local and self._on_fetch_models is not None:
            self._schedule_auto_fetch(immediate=True)
        else:
            self._api_test_status.setStyleSheet("color: #FFE0A6; font-size: 11px;")
            self._api_test_status.setText(f"已填入 {preset.label} 接口地址，粘贴 API Key 后自动拉取实时模型列表。")

    def _schedule_auto_fetch(self, immediate: bool = False) -> None:
        url = self._api_url.text().strip()
        key = self._api_key.text().strip()
        self._sync_provider_combo_to_url(url)
        looks_valid_url = bool(url) and ("." in url or "localhost" in url.lower())
        has_auth = len(key) >= 8 or is_local_endpoint(url)
        if looks_valid_url and has_auth and self._on_fetch_models is not None:
            if (url, key) != self._last_auto_fetch_key:
                self._auto_fetch_timer.start(80 if immediate else 550)
        else:
            self._auto_fetch_timer.stop()

    def _on_auto_fetch_timeout(self) -> None:
        self._emit_fetch_models(auto=True)

    def _emit_fetch_models(self, auto: bool = False) -> None:
        url = self._api_url.text().strip()
        key = self._api_key.text().strip()
        if not url:
            if not auto:
                self.set_api_test_result(False, "请先填写 API 接口地址或选择服务商预设。")
            return
        if auto and (url, key) == self._last_auto_fetch_key:
            return
        if self._on_fetch_models is None:
            return
        self._last_auto_fetch_key = (url, key)
        self._fetch_models_btn.setEnabled(False)
        self._fetch_models_btn.setText("⏳")
        self._api_test_status.setStyleSheet("color: #FFE0A6; font-size: 11px;")
        self._api_test_status.setText("⏳ 正在从接口实时读取可用模型列表...")
        self._on_fetch_models(url, key)

    def set_fetched_models(self, ok: bool, models: List[str], msg: str) -> None:
        self._fetch_models_btn.setEnabled(True)
        self._fetch_models_btn.setText("🔄 获取")
        if models:
            # On live success, replace stale/retired text with the server's real models
            self._populate_model_choices(list(models), prefer_first=bool(ok))
        color = "#9CF2C4" if ok else ("#FFE0A6" if models else "#FF96A8")
        self._api_test_status.setStyleSheet(f"color: {color}; font-size: 11px;")
        self._api_test_status.setText(msg)

    def load_config(self, cfg: AppConfig, force_api: bool = False) -> None:
        self.sync_scale(cfg.scale)
        vol_pct = int(round(cfg.volume * 100))
        self._vol_lbl.setText(f"语音与音效音量：{vol_pct}%")
        self._vol_slider.blockSignals(True)
        self._vol_slider.setValue(vol_pct)
        self._vol_slider.blockSignals(False)
        self._chk_top.setChecked(cfg.always_on_top)
        self._chk_spy.setChecked(cfg.app_spy_enabled)
        self._chk_patrol.setChecked(cfg.patrol_enabled)
        self._chk_perch.setChecked(cfg.window_perch_enabled)
        self._chk_peek.setChecked(cfg.edge_peek_enabled)
        self._chk_gravity.setChecked(cfg.gravity_enabled)
        self._chk_typing.setChecked(cfg.typing_react_enabled)
        self._chk_desk_counter.blockSignals(True)
        self._chk_desk_counter.setChecked(bool(getattr(cfg, "desk_show_counter", True)))
        self._chk_desk_counter.blockSignals(False)
        self._chk_desk_props.blockSignals(True)
        self._chk_desk_props.setChecked(bool(getattr(cfg, "desk_show_props", True)))
        self._chk_desk_props.blockSignals(False)
        self._last_music_react_loaded = bool(getattr(cfg, "music_react_enabled", True))
        self._chk_chime.setChecked(cfg.hourly_chime_enabled)
        self._chk_ghost.setChecked(cfg.click_through_lock)

        self._water_combo.blockSignals(True)
        for idx in range(self._water_combo.count()):
            if self._water_combo.itemData(idx) == cfg.water_reminder_min:
                self._water_combo.setCurrentIndex(idx)
        self._water_combo.blockSignals(False)
        for idx in range(self._perf_combo.count()):
            if self._perf_combo.itemData(idx) == cfg.perf_mode:
                self._perf_combo.setCurrentIndex(idx)
        for idx in range(self._tts_combo.count()):
            if self._tts_combo.itemData(idx) == cfg.tts_mode:
                self._tts_combo.setCurrentIndex(idx)
        for idx in range(self._cooldown_combo.count()):
            if self._cooldown_combo.itemData(idx) == cfg.voice_cooldown_sec:
                self._cooldown_combo.setCurrentIndex(idx)

        new_api = (cfg.api_base_url, cfg.api_key, cfg.model)
        raw_url_changed = new_api[0] != self._last_loaded_api[0]
        url_changed = force_api or (not self._api_url.hasFocus() and raw_url_changed)
        if url_changed:
            self._api_url.blockSignals(True)
            self._api_url.setText(cfg.api_base_url)
            self._api_url.blockSignals(False)
            self._sync_provider_combo_to_url(cfg.api_base_url)
        if force_api or (not self._api_key.hasFocus() and new_api[1] != self._last_loaded_api[1]):
            self._api_key.blockSignals(True)
            self._api_key.setText(cfg.api_key)
            self._api_key.blockSignals(False)
        model_focused = self._api_model.hasFocus() or (
            self._api_model.lineEdit() is not None and self._api_model.lineEdit().hasFocus()
        )
        if force_api or (not model_focused and (new_api[2] != self._last_loaded_api[2] or raw_url_changed)):
            choices: List[str] = []
            if not raw_url_changed and self._api_model.count() > 0:
                choices = [self._api_model.itemText(i) for i in range(self._api_model.count())]
            if cfg.model and cfg.model not in choices:
                choices.insert(0, cfg.model)
            self._populate_model_choices(choices, desired_model=cfg.model)
        self._last_loaded_api = new_api
        self.set_persona_status(bool((getattr(cfg, "custom_system_prompt", "") or "").strip()))

        w_mode = str(getattr(cfg, "weather_mode", "auto") or "auto").strip().lower()
        if w_mode != "off":
            self._last_enabled_weather_mode = w_mode
        self._chk_weather_enabled.blockSignals(True)
        self._chk_weather_enabled.setChecked(w_mode != "off")
        self._chk_weather_enabled.blockSignals(False)

        self._weather_combo.blockSignals(True)
        for idx in range(self._weather_combo.count()):
            if self._weather_combo.itemData(idx) == w_mode:
                self._weather_combo.setCurrentIndex(idx)
                break
        self._weather_combo.blockSignals(False)
        if not self._weather_city.hasFocus():
            self._weather_city.setText(getattr(cfg, "weather_city", "") or "")
        if not self._birthday_input.hasFocus():
            self._birthday_input.setText(getattr(cfg, "user_birthday", "") or "")
        self._chk_late_night.blockSignals(True)
        self._chk_late_night.setChecked(bool(getattr(cfg, "late_night_sleepy_enabled", True)))
        self._chk_late_night.blockSignals(False)
        self._chk_auto_update.blockSignals(True)
        self._chk_auto_update.setChecked(bool(getattr(cfg, "auto_check_updates", True)))
        self._chk_auto_update.blockSignals(False)

    def update_metrics(self, rss_mb: float, cpu_pct: float, fps: int, gpu_active: bool) -> None:
        vram_note = "按需克隆中" if gpu_active else "0 MB"
        self._perf_hud.setText(f"资源占用：内存 {rss_mb:.1f} MB · CPU {cpu_pct:.1f}% · {fps} FPS · 显存 {vram_note}")

    def _emit_test_api(self) -> None:
        self._api_test_status.setStyleSheet("color: #FFE0A6; font-size: 11px;")
        self._api_test_status.setText("⏳ 正在检测 API 连通性...")
        if self._on_test_api:
            self._on_test_api(
                self._api_url.text().strip(),
                self._api_key.text().strip(),
                self._api_model.currentText().strip(),
            )

    def set_api_test_result(self, ok: bool, msg: str) -> None:
        self._api_test_status.setStyleSheet(f"color: {'#9CF2C4' if ok else '#FF96A8'}; font-size: 11px;")
        self._api_test_status.setText(msg)

    def _emit_save(self) -> None:
        if self._on_set_autostart:
            self._on_set_autostart(self._chk_autostart.isChecked())
        cd_val = self._cooldown_combo.currentData()
        raw_url = self._api_url.text().strip()
        raw_key = self._api_key.text().strip()
        raw_model = self._api_model.currentText().strip()
        if raw_url and not raw_model:
            raw_model = infer_default_model(raw_url, raw_model)
            if raw_model:
                self._api_model.setEditText(raw_model)
        raw_bday = self._birthday_input.text().strip()
        norm_bday = normalize_birthday(raw_bday)
        if raw_bday and not norm_bday:
            self.set_weather_status("生日格式请写如 05-20（月-日），已暂忽略无效输入。", ok=False)
        elif norm_bday != raw_bday:
            self._birthday_input.setText(norm_bday)

        self._on_save_config(
            {
                "scale": round(self._scale_slider.value() / 100.0, 2),
                "volume": round(self._vol_slider.value() / 100.0, 2),
                "always_on_top": self._chk_top.isChecked(),
                "app_spy_enabled": self._chk_spy.isChecked(),
                "patrol_enabled": self._chk_patrol.isChecked(),
                "window_perch_enabled": self._chk_perch.isChecked(),
                "edge_peek_enabled": self._chk_peek.isChecked(),
                "gravity_enabled": self._chk_gravity.isChecked(),
                "typing_react_enabled": self._chk_typing.isChecked(),
                "desk_show_counter": self._chk_desk_counter.isChecked(),
                "desk_show_props": self._chk_desk_props.isChecked(),
                "music_react_enabled": bool(getattr(self, "_last_music_react_loaded", True)),
                "hourly_chime_enabled": self._chk_chime.isChecked(),
                "click_through_lock": self._chk_ghost.isChecked(),
                "water_reminder_min": int(self._water_combo.currentData() or 0),
                "voice_cooldown_sec": int(60 if cd_val is None else cd_val),
                "perf_mode": self._perf_combo.currentData(),
                "tts_mode": self._tts_combo.currentData(),
                "weather_mode": str(self._weather_combo.currentData() or "auto"),
                "weather_city": self._weather_city.text().strip(),
                "user_birthday": norm_bday,
                "late_night_sleepy_enabled": self._chk_late_night.isChecked(),
                "auto_check_updates": self._chk_auto_update.isChecked(),
                "api_base_url": raw_url,
                "api_key": raw_key,
                "model": raw_model,
                "vision_model": raw_model,
            }
        )
        if raw_url and (raw_key or is_local_endpoint(raw_url)):
            self.set_api_test_result(True, f"✦ 已保存并生效（模型：{raw_model or '默认'}）")
        elif raw_url and not raw_key:
            self.set_api_test_result(False, "✦ 已保存配置，但未填写 API Key（当前仍为本地离线模式）")
        else:
            self.set_api_test_result(True, "✦ 已保存配置（当前为纯本地离线模式）")

    def switch_tab(self, key: str) -> None:
        order = {"chat": 0, "cute": 1, "games": 2, "desk": 3, "focus": 4, "gallery": 5, "settings": 6}
        self._stack.setCurrentIndex(order.get(key, 0))
        for k, btn in self._tab_buttons.items():
            if k == key:
                btn.setStyleSheet("background-color: rgba(212, 34, 78, 230); border: 1px solid #FFE0A6; padding: 5px 4px; font-size: 11px; font-weight: 700;")
            else:
                btn.setStyleSheet("padding: 5px 4px; font-size: 11px;")

    def show_beside(self, pet_rect: QRectF, screen_geo: QRectF, tab_key: Optional[str] = None) -> None:
        if tab_key:
            self.switch_tab(tab_key)
        if pet_rect.center().x() > screen_geo.center().x():
            x = int(pet_rect.left() - self.width() + 12)
        else:
            x = int(pet_rect.right() - 12)
        y = int(pet_rect.bottom() - self.height() - 10)
        x = int(max(screen_geo.left() + 8, min(screen_geo.right() - self.width() - 8, x)))
        y = int(max(screen_geo.top() + 8, min(screen_geo.bottom() - self.height() - 8, y)))
        self.move(x, y)
        self.show()
        self.raise_()
        self.activateWindow()

    def mousePressEvent(self, event) -> None:  # type: ignore[override]
        if event.button() == Qt.MouseButton.LeftButton and event.position().y() <= 46:
            self._drag_offset = event.globalPosition() - QPointF(self.pos())

    def mouseMoveEvent(self, event) -> None:  # type: ignore[override]
        if self._drag_offset is not None:
            pos = event.globalPosition() - self._drag_offset
            self.move(int(pos.x()), int(pos.y()))

    def mouseReleaseEvent(self, event) -> None:  # type: ignore[override]
        self._drag_offset = None

    def keyPressEvent(self, event) -> None:  # type: ignore[override]
        if event.key() == Qt.Key.Key_Escape:
            self.hide()

    def showEvent(self, event) -> None:  # type: ignore[override]
        super().showEvent(event)
        disable_win11_dwm_frame(self)

    def resizeEvent(self, event) -> None:  # type: ignore[override]
        super().resizeEvent(event)
        if self.width() != self._target_w or self.height() != self._target_h:
            enforce_fixed_widget_size(self, self._target_w, self._target_h)
            QTimer.singleShot(0, lambda: enforce_fixed_widget_size(self, self._target_w, self._target_h))

    def paintEvent(self, event) -> None:  # type: ignore[override]
        p = QPainter(self)
        paint_gothic_card(p, QRectF(2, 8, self.width() - 4, self.height() - 10), radius=18.0, show_bow=True)
        p.end()
