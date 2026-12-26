"""Frameless Sweet-Gothic character persona / system prompt editor dialog."""

from __future__ import annotations

from typing import Callable, Optional

from PyQt6.QtCore import QPointF, QRectF, Qt, QTimer
from PyQt6.QtGui import QPainter
from PyQt6.QtWidgets import QHBoxLayout, QLabel, QPlainTextEdit, QPushButton, QVBoxLayout, QWidget

from services.persona_brain import DEFAULT_PERSONA_PROMPT, PERSONA_TEMPLATES
from ui.theme import GOTHIC_QSS, disable_win11_dwm_frame, enforce_fixed_widget_size, paint_gothic_card


class PersonaEditorDialog(QWidget):
    """Editable role/system-prompt dialog with 4 presets, one-click reset, and mood-tag safety."""

    def __init__(self, on_save_persona: Callable[[str], None]) -> None:
        super().__init__(None)
        self._on_save_persona = on_save_persona
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.NoDropShadowWindowHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setStyleSheet(GOTHIC_QSS)
        self._target_w = 480
        self._target_h = 520
        self.setFixedSize(self._target_w, self._target_h)

        self._drag_offset: Optional[QPointF] = None
        self._template_buttons: dict[str, QPushButton] = {}
        self._build_ui()
        self.load_prompt("")
        self.hide()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 20, 18, 16)
        root.setSpacing(10)

        hdr = QHBoxLayout()
        hdr.setSpacing(8)
        title = QLabel("✦ 角色设定与人设编辑")
        title.setStyleSheet("font-size: 14px; font-weight: 700; color: #FFE0A6;")
        hdr.addWidget(title, 1)

        btn_close = QPushButton("✕")
        btn_close.setObjectName("GhostBtn")
        btn_close.setFixedSize(28, 26)
        btn_close.setStyleSheet("padding: 0px; font-size: 13px; font-weight: 700;")
        btn_close.clicked.connect(self.hide)
        hdr.addWidget(btn_close)
        root.addLayout(hdr)

        hint = QLabel(
            "修改后即时作用于在线对话与「凝视屏幕」；表情切换协议由系统自动附带，可自由编写任何性格、称呼或回答风格。"
        )
        hint.setWordWrap(True)
        hint.setStyleSheet("color: #DFC2D0; font-size: 11px;")
        root.addWidget(hint)

        tpl_row = QHBoxLayout()
        tpl_row.setSpacing(6)
        for key, label, prompt_text in PERSONA_TEMPLATES:
            btn = QPushButton(label)
            btn.setObjectName("GhostBtn")
            btn.setStyleSheet("padding: 5px 8px; font-size: 11px;")
            btn.clicked.connect(lambda _chk, k=key, p=prompt_text: self._apply_template(k, p))
            tpl_row.addWidget(btn, 1)
            self._template_buttons[key] = btn
        root.addLayout(tpl_row)

        self._editor = QPlainTextEdit()
        self._editor.setPlaceholderText("输入你想赋予她的性格、背景、口癖、称呼方式或回答要求……")
        self._editor.textChanged.connect(self._update_status_line)
        root.addWidget(self._editor, 1)

        self._status_lbl = QLabel("")
        self._status_lbl.setStyleSheet("color: #FFE0A6; font-size: 11px;")
        root.addWidget(self._status_lbl)

        foot = QHBoxLayout()
        foot.setSpacing(8)
        self._reset_btn = QPushButton("↺ 恢复默认")
        self._reset_btn.setObjectName("GhostBtn")
        self._reset_btn.clicked.connect(self._reset_to_default)
        foot.addWidget(self._reset_btn)

        cancel_btn = QPushButton("取消")
        cancel_btn.setObjectName("GhostBtn")
        cancel_btn.clicked.connect(self.hide)
        foot.addWidget(cancel_btn)

        self._save_btn = QPushButton("✦ 保存并生效")
        self._save_btn.clicked.connect(self._handle_save)
        foot.addWidget(self._save_btn, 1)
        root.addLayout(foot)

    def _apply_template(self, key: str, prompt_text: str) -> None:
        self._editor.setPlainText(prompt_text.strip())
        self._highlight_template(key)

    def _highlight_template(self, active_key: Optional[str]) -> None:
        for k, btn in self._template_buttons.items():
            if k == active_key:
                btn.setStyleSheet(
                    "background-color: rgba(212, 34, 78, 225); border: 1px solid #FFE0A6; "
                    "padding: 5px 8px; font-size: 11px; font-weight: 700;"
                )
            else:
                btn.setStyleSheet("padding: 5px 8px; font-size: 11px;")

    def _update_status_line(self) -> None:
        raw = self._editor.toPlainText().strip()
        is_default = (not raw) or (raw == DEFAULT_PERSONA_PROMPT.strip())
        mode_str = "默认月下人设" if is_default else "自定义人设"
        self._status_lbl.setText(f"当前 {len(raw)} 字 · {mode_str}（已自动隐藏 [MOOD] 格式要求）")
        matched_key: Optional[str] = None
        for key, _lbl, ptxt in PERSONA_TEMPLATES:
            if raw == ptxt.strip():
                matched_key = key
                break
        self._highlight_template(matched_key)

    def _reset_to_default(self) -> None:
        self._editor.setPlainText(DEFAULT_PERSONA_PROMPT.strip())

    def current_effective_prompt(self) -> str:
        raw = self._editor.toPlainText().strip()
        if not raw or raw == DEFAULT_PERSONA_PROMPT.strip():
            return ""
        return raw

    def _handle_save(self) -> None:
        self._on_save_persona(self.current_effective_prompt())
        self.hide()

    def load_prompt(self, custom_prompt: str) -> None:
        text = (custom_prompt or "").strip() or DEFAULT_PERSONA_PROMPT.strip()
        self._editor.blockSignals(True)
        self._editor.setPlainText(text)
        self._editor.blockSignals(False)
        self._update_status_line()

    def show_beside(self, anchor_rect: QRectF, screen_geo: QRectF) -> None:
        if anchor_rect.center().x() > screen_geo.center().x():
            x = int(anchor_rect.left() - self.width() - 10)
        else:
            x = int(anchor_rect.right() + 10)
        y = int(anchor_rect.center().y() - self.height() * 0.5)
        x = int(max(screen_geo.left() + 8, min(screen_geo.right() - self.width() - 8, x)))
        y = int(max(screen_geo.top() + 8, min(screen_geo.bottom() - self.height() - 8, y)))
        self.move(x, y)
        self.show()
        self.raise_()
        self.activateWindow()
        self._editor.setFocus()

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
