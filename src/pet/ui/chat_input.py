"""Raycast Spotlight 质感悬浮输入胶囊 + 轻量历史与纯字快捷指令抽屉（真白）。"""
import html

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from pet.ui.icons import make_icon
from pet.ui.path_links import open_path_in_explorer, render_bilingual_html, render_rich_html
from pet.ui.theme import (
    get_theme,
    make_ui_font,
    normalize_ui_font_key,
    normalize_ui_font_scale,
    resolve_ui_font_family,
    ui_font_scale_factor,
)


QUICK_CHIPS = [
    ("电脑状态", "看看电脑现在CPU内存电量"),
    ("番茄钟", "定一个25分钟番茄钟"),
    ("截屏", "帮我截个屏"),
    ("待办", "查看我的待办"),
    ("剪贴板", "总结一下剪贴板内容"),
    ("天气", "查一下今天天气"),
]


class ChatHistoryPopup(QWidget):
    """附着在输入胶囊上方的轻量对话记录与快捷指令抽屉。"""

    quick_command = Signal(str)
    clear_requested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setFixedSize(388, 272)
        self._theme = get_theme("snow_blue")
        self._font_key = "noto_sans"
        self._scale_key = "normal"

        root = QVBoxLayout(self)
        root.setContentsMargins(14, 12, 14, 12)
        root.setSpacing(8)

        header = QHBoxLayout()
        header.setSpacing(6)
        self.lbl_title = QLabel("对话记录", self)
        self.lbl_title.setFont(make_ui_font(10.5, bold=True, ls=0.4, font_key=self._font_key, scale_key=self._scale_key))
        self.btn_clear = QPushButton("清空", self)
        self.btn_clear.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_clear.setFixedHeight(22)
        self.btn_close = QPushButton("", self)
        self.btn_close.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_close.setFixedSize(22, 22)

        self.btn_clear.clicked.connect(self.clear_requested.emit)
        self.btn_close.clicked.connect(self.hide)
        header.addWidget(self.lbl_title, 1)
        header.addWidget(self.btn_clear)
        header.addWidget(self.btn_close)
        root.addLayout(header)

        self.viewer = QTextBrowser(self)
        self.viewer.setOpenLinks(False)
        self.viewer.setOpenExternalLinks(False)
        self.viewer.anchorClicked.connect(lambda url: open_path_in_explorer(url.toString()))
        self.viewer.setFont(make_ui_font(10.2, bold=False, ls=0.3, font_key=self._font_key, scale_key=self._scale_key))
        root.addWidget(self.viewer, 1)

        self._chip_buttons: list[QPushButton] = []
        for row_idx in range(2):
            row = QHBoxLayout()
            row.setSpacing(6)
            for label, cmd in QUICK_CHIPS[row_idx * 3 : (row_idx + 1) * 3]:
                btn = QPushButton(label, self)
                btn.setCursor(Qt.CursorShape.PointingHandCursor)
                btn.setFixedHeight(28)
                btn.clicked.connect(lambda _=False, c=cmd: self.quick_command.emit(c))
                row.addWidget(btn)
                self._chip_buttons.append(btn)
            root.addLayout(row)

        self.set_theme("snow_blue")
        self.set_history([])

    def set_theme(self, theme_name: str):
        self._theme = get_theme(theme_name)
        self._apply_styles()

    def set_typography(self, font_key: str = "noto_sans", scale_key: str = "normal"):
        self._font_key = normalize_ui_font_key(font_key)
        self._scale_key = normalize_ui_font_scale(scale_key)
        self.lbl_title.setFont(make_ui_font(10.5, bold=True, ls=0.4, font_key=self._font_key, scale_key=self._scale_key))
        self.viewer.setFont(make_ui_font(10.2, bold=False, ls=0.3, font_key=self._font_key, scale_key=self._scale_key))
        self._apply_styles()

    def _apply_styles(self):
        t = self._theme
        fam = resolve_ui_font_family(self._font_key)
        fac = ui_font_scale_factor(self._scale_key)
        self.lbl_title.setStyleSheet(f"color: {t['text']}; background: transparent;")
        self.btn_clear.setFont(make_ui_font(9.0, bold=False, ls=0.0, font_key=self._font_key, scale_key=self._scale_key))
        self.btn_clear.setStyleSheet(
            f"QPushButton {{ background: {t['card_alt']}; color: {t['text_muted']}; border: 1px solid {t['border']};"
            f" border-radius: 6px; padding: 0 8px; }}"
            f"QPushButton:hover {{ color: {t['danger']}; border-color: {t['danger']}; }}"
        )
        self.btn_close.setIcon(make_icon("close", t["text_muted"], 12))
        self.btn_close.setStyleSheet(
            f"QPushButton {{ background: transparent; border: none; border-radius: 6px; }}"
            f"QPushButton:hover {{ background: {t['card_alt']}; }}"
        )
        self.viewer.setStyleSheet(
            f"QTextBrowser {{ background-color: {t['bg']}; color: {t['text']}; border: 1px solid {t['border']};"
            f" border-radius: 8px; padding: 6px; }}"
        )
        chip_font = make_ui_font(9.8, bold=False, ls=0.0, font_key=self._font_key, scale_key=self._scale_key)
        chip_qss = (
            f"QPushButton {{ background: {t['card_alt']}; color: {t['text']}; border: 1px solid {t['border']};"
            f" border-radius: 6px; padding: 2px 8px; }}"
            f"QPushButton:hover {{ border-color: {t['accent']}; color: {t['accent']}; }}"
        )
        for btn in self._chip_buttons:
            btn.setFont(chip_font)
            btn.setStyleSheet(chip_qss)
        self.update()

    def set_history(self, items: list[dict]):
        t = self._theme
        if not items:
            self.viewer.setHtml(
                f"<div style='color:{t['text_muted']}; text-align:center; padding-top:44px; font-size:9pt;'>"
                "暂无对话记录<br/>输入内容回车发送，或点下方快捷操作</div>"
            )
            return

        blocks = []
        for msg in items[-24:]:
            role = msg.get("role", "user")
            raw_text = str(msg.get("text", ""))
            tm = html.escape(str(msg.get("time", "")))
            if role == "user":
                text_html = html.escape(raw_text).replace("\n", "<br/>")
                blocks.append(
                    f"<div style='margin:4px 0 6px 28px; text-align:right;'>"
                    f"<span style='display:inline-block; background:{t['accent_soft']}; color:{t['text']};"
                    f" padding:5px 9px; border-radius:8px; font-size:9.5pt;'>{text_html}</span>"
                    f"<div style='font-size:8pt; color:{t['text_muted']};'>你 {tm}</div></div>"
                )
            else:
                text_html = render_bilingual_html(
                    raw_text,
                    t["accent"],
                    t["text"],
                    muted_color=t["text_muted"],
                    spoken_text=str(msg.get("spoken_text", "")),
                    spoken_lang=str(msg.get("spoken_lang", "")),
                    zh_text=str(msg.get("zh_text", "")),
                )
                blocks.append(
                    f"<div style='margin:4px 28px 6px 0; text-align:left;'>"
                    f"<span style='display:inline-block; background:{t['card']}; color:{t['text']};"
                    f" border:1px solid {t['border']}; padding:5px 9px; border-radius:8px; font-size:9.5pt;'>{text_html}</span>"
                    f"<div style='font-size:8pt; color:{t['text_muted']};'>真白 {tm}</div></div>"
                )
        self.viewer.setHtml("".join(blocks))
        sb = self.viewer.verticalScrollBar()
        if sb is not None:
            sb.setValue(sb.maximum())

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        t = self._theme
        path = QPainterPath()
        path.addRoundedRect(2, 2, self.width() - 4, self.height() - 4, 12, 12)
        p.setPen(QPen(QColor(t["border"]), 1.1))
        p.setBrush(QColor(*t["bubble_rgba"]))
        p.drawPath(path)


class _StatusDot(QWidget):
    """输入条左侧迷你 AI 状态灯（绿=大模型在线 / 琥珀=离线规则 / 蓝=思考中）。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(10, 10)
        self._color = QColor("#D97706")
        self.setToolTip("当前模式：离线规则兜底")

    def set_status(self, state: str, label: str = ""):
        colors = {
            "online": "#059669",
            "thinking": "#4F6DF5",
            "offline": "#D97706",
        }
        self._color = QColor(colors.get(state, "#D97706"))
        if label:
            self.setToolTip(label)
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(self._color)
        p.drawEllipse(1, 1, 8, 8)


class ChatInputBar(QWidget):
    """极简圆角悬浮输入条：支持 AI 状态指示、展开连续对话窗口、线性历史按钮与上下方向键回溯。"""

    submitted = Signal(str)
    history_toggled = Signal()
    expand_requested = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setFixedSize(416, 50)
        self._theme = get_theme("snow_blue")
        self._font_key = "noto_sans"
        self._scale_key = "normal"
        self._sent_history: list[str] = []
        self._hist_cursor = 0

        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 6, 8, 6)
        layout.setSpacing(6)

        self.status_dot = _StatusDot(self)

        self.btn_history = QPushButton("", self)
        self.btn_history.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_history.setFixedSize(26, 26)
        self.btn_history.setToolTip("展开/收起对话记录与快捷指令")
        self.btn_history.clicked.connect(self.history_toggled.emit)

        self.edit = QLineEdit(self)
        self.edit.setPlaceholderText("和真白说点什么… (↑↓)")
        self.edit.setFont(make_ui_font(10.6, bold=False, ls=0.3, font_key=self._font_key, scale_key=self._scale_key))
        self.edit.installEventFilter(self)

        self.btn_send = QPushButton("发送", self)
        self.btn_send.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_send.setFixedSize(56, 30)
        self.btn_send.setFont(make_ui_font(10.2, bold=True, ls=0.5, font_key=self._font_key, scale_key=self._scale_key))

        self.btn_expand = QPushButton("", self)
        self.btn_expand.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_expand.setFixedSize(24, 24)
        self.btn_expand.setToolTip("展开连续对话窗口 (Ctrl+Shift+M)")
        self.btn_expand.clicked.connect(self._request_expand)

        self.btn_close = QPushButton("", self)
        self.btn_close.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_close.setFixedSize(22, 22)

        self.btn_send.clicked.connect(self._send)
        self.edit.returnPressed.connect(self._send)
        self.btn_close.clicked.connect(self.hide)

        layout.addWidget(self.status_dot)
        layout.addWidget(self.btn_history)
        layout.addWidget(self.edit, 1)
        layout.addWidget(self.btn_send)
        layout.addWidget(self.btn_expand)
        layout.addWidget(self.btn_close)

        self.set_theme("snow_blue")

    def set_typography(self, font_key: str = "noto_sans", scale_key: str = "normal"):
        self._font_key = normalize_ui_font_key(font_key)
        self._scale_key = normalize_ui_font_scale(scale_key)
        self.edit.setFont(make_ui_font(10.6, bold=False, ls=0.3, font_key=self._font_key, scale_key=self._scale_key))
        self.btn_send.setFont(make_ui_font(10.2, bold=True, ls=0.5, font_key=self._font_key, scale_key=self._scale_key))
        self.update()

    def set_theme(self, theme_name: str):
        self._theme = get_theme(theme_name)
        t = self._theme
        self.edit.setStyleSheet(
            f"QLineEdit {{ background: transparent; border: none; color: {t['text']};"
            f" selection-background-color: {t['accent']}; }}"
        )
        self.btn_send.setStyleSheet(
            f"QPushButton {{ background-color: {t['accent']}; color: #FFFFFF; border: none; border-radius: 14px; }}"
            f"QPushButton:hover {{ background-color: {t['accent_hover']}; }}"
        )
        self.btn_history.setIcon(make_icon("history", t["text_muted"], 14))
        self.btn_history.setStyleSheet(
            f"QPushButton {{ background: transparent; border: none; border-radius: 6px; }}"
            f"QPushButton:hover {{ background-color: {t['card_alt']}; }}"
        )
        self.btn_expand.setIcon(make_icon("expand", t["text_muted"], 13))
        self.btn_expand.setStyleSheet(
            f"QPushButton {{ background: transparent; border: none; border-radius: 6px; }}"
            f"QPushButton:hover {{ background-color: {t['card_alt']}; }}"
        )
        self.btn_close.setIcon(make_icon("close", t["text_muted"], 12))
        self.btn_close.setStyleSheet(
            f"QPushButton {{ background: transparent; border: none; border-radius: 6px; }}"
            f"QPushButton:hover {{ background-color: {t['card_alt']}; }}"
        )
        self.update()

    def set_ai_status(self, state: str, label: str = ""):
        self.status_dot.set_status(state, label)

    def _request_expand(self):
        draft = self.edit.text().strip()
        self.edit.clear()
        self.hide()
        self.expand_requested.emit(draft)

    def _send(self):
        text = self.edit.text().strip()
        if not text:
            return
        if not self._sent_history or self._sent_history[-1] != text:
            self._sent_history.append(text)
            if len(self._sent_history) > 30:
                self._sent_history = self._sent_history[-30:]
        self._hist_cursor = len(self._sent_history)
        self.edit.clear()
        self.hide()
        self.submitted.emit(text)

    def eventFilter(self, obj, event):
        if obj is self.edit and event.type() == event.Type.KeyPress:
            mods = event.modifiers()
            if (mods & Qt.KeyboardModifier.ControlModifier) and (mods & Qt.KeyboardModifier.ShiftModifier) and event.key() == Qt.Key.Key_M:
                self._request_expand()
                return True
            if event.key() == Qt.Key.Key_Up and self._sent_history:
                self._hist_cursor = max(0, self._hist_cursor - 1)
                self.edit.setText(self._sent_history[self._hist_cursor])
                return True
            if event.key() == Qt.Key.Key_Down and self._sent_history:
                self._hist_cursor = min(len(self._sent_history), self._hist_cursor + 1)
                if self._hist_cursor >= len(self._sent_history):
                    self.edit.clear()
                else:
                    self.edit.setText(self._sent_history[self._hist_cursor])
                return True
        return super().eventFilter(obj, event)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self.hide()
            event.accept()
            return
        super().keyPressEvent(event)

    def open_bar(self):
        self._hist_cursor = len(self._sent_history)
        self.show()
        self.raise_()
        self.activateWindow()
        self.edit.setFocus()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        t = self._theme

        path = QPainterPath()
        path.addRoundedRect(2, 2, self.width() - 4, self.height() - 4, 18, 18)
        p.setPen(QPen(QColor(*t["bubble_border_rgba"]), 1.1))
        p.setBrush(QColor(*t["bubble_rgba"]))
        p.drawPath(path)
