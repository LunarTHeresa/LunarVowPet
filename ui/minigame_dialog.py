"""Frameless Sweet-Gothic desktop mini-game dialog (Rock-Paper-Scissors & Quick Q&A)."""

from __future__ import annotations

from collections import deque
from typing import Callable, Deque, Optional

from PyQt6.QtCore import QPointF, QRectF, Qt, QTimer
from PyQt6.QtGui import QPainter
from PyQt6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from core.models import BondState
from services.minigame_service import (
    RPS_LABELS,
    QuizAnswerResult,
    QuizQuestion,
    RpsRoundResult,
    pick_quiz_question,
)
from ui.theme import GOTHIC_QSS, disable_win11_dwm_frame, enforce_fixed_widget_size, paint_gothic_card

_RPS_EMOJI = {"rock": "✊", "scissors": "✌️", "paper": "🖐"}


class MiniGameDialog(QWidget):
    """Lightweight interactive Rock-Paper-Scissors & Quick Q&A card anchored beside Luna."""

    def __init__(
        self,
        on_rps_choice: Callable[[str], None],
        on_quiz_answer: Callable[[QuizQuestion, int], None],
    ) -> None:
        super().__init__(None)
        self._on_rps_choice = on_rps_choice
        self._on_quiz_answer = on_quiz_answer

        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.NoDropShadowWindowHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setStyleSheet(GOTHIC_QSS)
        self._target_w = 400
        self._target_h = 468
        self.setFixedSize(self._target_w, self._target_h)

        self._drag_offset: Optional[QPointF] = None
        self._tab_btns: dict[int, QPushButton] = {}
        self._recent_qids: Deque[str] = deque(maxlen=6)
        self._current_q: Optional[QuizQuestion] = None
        self._quiz_answered = False
        self._rps_streak = 0
        self._quiz_streak = 0
        self._last_state: Optional[BondState] = None

        self._build_ui()
        self._load_next_question()
        self.switch_tab(0)
        self.hide()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 20, 18, 16)
        root.setSpacing(10)

        hdr = QHBoxLayout()
        hdr.setSpacing(8)
        title = QLabel("🎮 月下桌面小游戏")
        title.setStyleSheet("font-size: 14px; font-weight: 700; color: #FFE0A6;")
        hdr.addWidget(title, 1)

        btn_close = QPushButton("✕")
        btn_close.setObjectName("GhostBtn")
        btn_close.setFixedSize(28, 26)
        btn_close.setStyleSheet("padding: 0px; font-size: 13px; font-weight: 700;")
        btn_close.clicked.connect(self.hide)
        hdr.addWidget(btn_close)
        root.addLayout(hdr)

        tab_row = QHBoxLayout()
        tab_row.setSpacing(6)
        for idx, text in ((0, "✊ 血月猜拳"), (1, "❓ 快问快答")):
            b = QPushButton(text)
            b.setObjectName("GhostBtn")
            b.setStyleSheet("padding: 5px 8px; font-size: 12px;")
            b.clicked.connect(lambda _chk, i=idx: self.switch_tab(i))
            tab_row.addWidget(b, 1)
            self._tab_btns[idx] = b
        root.addLayout(tab_row)

        self._status_lbl = QLabel("🍰 饱食 85% · 💖 心情 90% · 胜 0 / 负 0 / 平 0")
        self._status_lbl.setStyleSheet(
            "background: rgba(54, 18, 40, 195); border: 1px solid rgba(245, 206, 138, 120); "
            "border-radius: 9px; padding: 5px 9px; color: #FFE0A6; font-size: 11px; font-weight: 700;"
        )
        root.addWidget(self._status_lbl)

        self._stack = QStackedWidget()
        self._stack.addWidget(self._build_rps_tab())
        self._stack.addWidget(self._build_quiz_tab())
        root.addWidget(self._stack, 1)

    def _build_rps_tab(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 2, 0, 0)
        lay.setSpacing(10)

        arena = QFrame()
        arena.setStyleSheet(
            "QFrame { background: rgba(46, 15, 36, 205); border: 1px solid rgba(238, 66, 108, 160); border-radius: 13px; }"
        )
        al = QVBoxLayout(arena)
        al.setContentsMargins(14, 14, 14, 14)
        al.setSpacing(10)

        vs_row = QHBoxLayout()
        vs_row.setSpacing(8)
        self._rps_player_lbl = QLabel("你\n[ ? ]")
        self._rps_player_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._rps_player_lbl.setStyleSheet("border: none; background: transparent; color: #FFE0A6; font-size: 16px; font-weight: 700;")

        vs_mid = QLabel("VS")
        vs_mid.setAlignment(Qt.AlignmentFlag.AlignCenter)
        vs_mid.setStyleSheet("border: none; background: transparent; color: #FF7FA4; font-size: 14px; font-weight: 700;")

        self._rps_luna_lbl = QLabel("月下\n[ ? ]")
        self._rps_luna_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._rps_luna_lbl.setStyleSheet("border: none; background: transparent; color: #FFB8CC; font-size: 16px; font-weight: 700;")

        vs_row.addWidget(self._rps_player_lbl, 1)
        vs_row.addWidget(vs_mid)
        vs_row.addWidget(self._rps_luna_lbl, 1)
        al.addLayout(vs_row)

        self._rps_badge = QLabel("选一个手势和月下一决胜负吧~")
        self._rps_badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._rps_badge.setStyleSheet(
            "border: none; background: rgba(74, 24, 52, 185); border-radius: 8px; "
            "padding: 5px 8px; color: #FFE8F0; font-size: 12px; font-weight: 700;"
        )
        al.addWidget(self._rps_badge)

        self._rps_quote = QLabel("“哼哼，我会认真看穿人类的心思哦~”")
        self._rps_quote.setWordWrap(True)
        self._rps_quote.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._rps_quote.setMinimumHeight(60)
        self._rps_quote.setStyleSheet("border: none; background: transparent; color: #F5DCE6; font-size: 12px;")
        al.addWidget(self._rps_quote)
        lay.addWidget(arena, 1)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)
        for key in ("rock", "scissors", "paper"):
            b = QPushButton(RPS_LABELS[key])
            b.setStyleSheet("padding: 10px 6px; font-size: 13px; font-weight: 700;")
            b.clicked.connect(lambda _chk, k=key: self._on_rps_choice(k))
            btn_row.addWidget(b, 1)
        lay.addLayout(btn_row)
        return page

    def _build_quiz_tab(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 2, 0, 0)
        lay.setSpacing(8)

        q_card = QFrame()
        q_card.setStyleSheet(
            "QFrame { background: rgba(46, 15, 36, 205); border: 1px solid rgba(238, 66, 108, 160); border-radius: 12px; }"
        )
        ql = QVBoxLayout(q_card)
        ql.setContentsMargins(12, 11, 12, 11)
        self._quiz_q_lbl = QLabel("")
        self._quiz_q_lbl.setWordWrap(True)
        self._quiz_q_lbl.setStyleSheet("border: none; background: transparent; color: #FFF2F6; font-size: 13px; font-weight: 700;")
        ql.addWidget(self._quiz_q_lbl)
        lay.addWidget(q_card)

        self._quiz_opt_btns: list[QPushButton] = []
        for idx in range(3):
            b = QPushButton("")
            b.setObjectName("GhostBtn")
            b.setStyleSheet("text-align: left; padding: 8px 12px; font-size: 12px;")
            b.clicked.connect(lambda _chk, i=idx: self._click_quiz_opt(i))
            lay.addWidget(b)
            self._quiz_opt_btns.append(b)

        self._quiz_reply_lbl = QLabel("猜猜看月下的小秘密吧，答对加更多好感哦~")
        self._quiz_reply_lbl.setWordWrap(True)
        self._quiz_reply_lbl.setMinimumHeight(44)
        self._quiz_reply_lbl.setStyleSheet(
            "background: rgba(34, 14, 28, 190); border: 1px solid rgba(245, 206, 138, 90); "
            "border-radius: 9px; padding: 6px 10px; color: #F5DCE6; font-size: 12px;"
        )
        lay.addWidget(self._quiz_reply_lbl)

        foot = QHBoxLayout()
        foot.setSpacing(8)
        self._quiz_skip_btn = QPushButton("↻ 换一题")
        self._quiz_skip_btn.setObjectName("GhostBtn")
        self._quiz_skip_btn.clicked.connect(self._load_next_question)
        foot.addWidget(self._quiz_skip_btn)

        self._quiz_next_btn = QPushButton("下一题 ➔")
        self._quiz_next_btn.setEnabled(False)
        self._quiz_next_btn.clicked.connect(self._load_next_question)
        foot.addWidget(self._quiz_next_btn, 1)
        lay.addLayout(foot)
        return page

    def switch_tab(self, idx: int) -> None:
        tab_i = 0 if idx == 0 else 1
        self._stack.setCurrentIndex(tab_i)
        for k, btn in self._tab_btns.items():
            if k == tab_i:
                btn.setStyleSheet("background-color: rgba(212, 34, 78, 230); border: 1px solid #FFE0A6; padding: 5px 8px; font-size: 12px; font-weight: 700;")
            else:
                btn.setStyleSheet("padding: 5px 8px; font-size: 12px;")
        if self._last_state is not None:
            self.sync_bond(self._last_state)

    def _refresh_status_line(self) -> None:
        st = self._last_state
        sat = st.satiety if st else 85
        mood = st.mood_score if st else 90
        if self._stack.currentIndex() == 0:
            w = st.rps_wins if st else 0
            l = st.rps_losses if st else 0
            d = st.rps_draws if st else 0
            extra = f" · 🔥{self._rps_streak}连胜" if self._rps_streak >= 2 else ""
            self._status_lbl.setText(f"🍰 饱食 {sat}% · 💖 心情 {mood}% · 胜 {w} / 负 {l} / 平 {d}{extra}")
        else:
            ok_n = st.quiz_correct if st else 0
            tot = st.quiz_total if st else 0
            extra = f" · 🔥{self._quiz_streak}连对" if self._quiz_streak >= 2 else ""
            self._status_lbl.setText(f"🍰 饱食 {sat}% · 💖 心情 {mood}% · 答对 {ok_n}/{tot}{extra}")

    def sync_bond(self, state: BondState) -> None:
        self._last_state = state
        self._refresh_status_line()

    def show_rps_result(self, res: RpsRoundResult, state: BondState, streak: int) -> None:
        self._rps_streak = streak
        self._last_state = state
        self._rps_player_lbl.setText(f"你\n{_RPS_EMOJI.get(res.player, '?')} {RPS_LABELS.get(res.player, '').split()[-1]}")
        self._rps_luna_lbl.setText(f"月下\n{_RPS_EMOJI.get(res.luna, '?')} {RPS_LABELS.get(res.luna, '').split()[-1]}")
        if res.outcome == "win":
            self._rps_badge.setText(f"🎉 你赢啦！ (+{res.xp_delta} XP · 月下吃醋鼓嘴中)")
            self._rps_badge.setStyleSheet(
                "border: none; background: rgba(154, 48, 34, 210); border-radius: 8px; "
                "padding: 5px 8px; color: #FFE8C2; font-size: 12px; font-weight: 700;"
            )
        elif res.outcome == "lose":
            self._rps_badge.setText(f"😈 月下赢啦！ (+{res.xp_delta} XP · 心情 +{res.mood_delta})")
            self._rps_badge.setStyleSheet(
                "border: none; background: rgba(132, 24, 62, 215); border-radius: 8px; "
                "padding: 5px 8px; color: #FFD4E6; font-size: 12px; font-weight: 700;"
            )
        else:
            self._rps_badge.setText(f"💞 心有灵犀平局！ (+{res.xp_delta} XP)")
            self._rps_badge.setStyleSheet(
                "border: none; background: rgba(74, 24, 52, 195); border-radius: 8px; "
                "padding: 5px 8px; color: #FFE0A6; font-size: 12px; font-weight: 700;"
            )
        self._rps_quote.setText(f"“{res.reply}”")
        self._refresh_status_line()

    def _load_next_question(self) -> None:
        q = pick_quiz_question(exclude_ids=list(self._recent_qids))
        self._current_q = q
        self._recent_qids.append(q.qid)
        self._quiz_answered = False
        self._quiz_q_lbl.setText(q.question)
        letters = ("A", "B", "C")
        for idx, btn in enumerate(self._quiz_opt_btns):
            btn.setText(f"{letters[idx]}. {q.options[idx]}")
            btn.setEnabled(True)
            btn.setStyleSheet("text-align: left; padding: 8px 12px; font-size: 12px;")
        self._quiz_reply_lbl.setText("选出你心中的答案吧~")
        self._quiz_next_btn.setEnabled(False)

    def _click_quiz_opt(self, idx: int) -> None:
        if self._quiz_answered or self._current_q is None:
            return
        self._quiz_answered = True
        self._on_quiz_answer(self._current_q, idx)

    def show_quiz_result(
        self,
        q: QuizQuestion,
        chosen_idx: int,
        res: QuizAnswerResult,
        state: BondState,
        streak: int,
    ) -> None:
        self._quiz_streak = streak
        self._last_state = state
        for idx, btn in enumerate(self._quiz_opt_btns):
            btn.setEnabled(False)
            if idx == q.answer_index:
                btn.setStyleSheet(
                    "background-color: rgba(44, 96, 66, 225); border: 1px solid #9CF2C4; "
                    "text-align: left; padding: 8px 12px; font-size: 12px; font-weight: 700; color: #E4FFF0;"
                )
            elif idx == chosen_idx and not res.correct:
                btn.setStyleSheet(
                    "background-color: rgba(154, 20, 52, 225); border: 1px solid #FF96A8; "
                    "text-align: left; padding: 8px 12px; font-size: 12px; color: #FFE8EE;"
                )
            else:
                btn.setStyleSheet("text-align: left; padding: 8px 12px; font-size: 12px; color: #9F8A96;")
        prefix = f"✦ 答对啦 (+{res.xp_delta} XP)！" if res.correct else f"✕ 差一点 (+{res.xp_delta} XP)！"
        self._quiz_reply_lbl.setText(f"{prefix}\n“{res.reply}”")
        self._quiz_next_btn.setEnabled(True)
        self._refresh_status_line()

    def show_beside(self, anchor_rect: QRectF, screen_geo: QRectF) -> None:
        if anchor_rect.center().x() > screen_geo.center().x():
            x = int(anchor_rect.left() - self.width() + 10)
        else:
            x = int(anchor_rect.right() - 10)
        y = int(anchor_rect.center().y() - self.height() / 2)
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
