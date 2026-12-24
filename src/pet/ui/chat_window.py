"""连续对话窗口 —— 借鉴 neri-carriage-lite 随身对话面板，支持多轮连续对话、头图、情绪头像与精简模式互切。"""
import html
from typing import Callable, Optional

from PySide6.QtCore import QPoint, QRect, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QKeySequence,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QShortcut,
)
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizeGrip,
    QVBoxLayout,
    QWidget,
)

from pet.core.logging import log_swallowed
from pet.core.state_machine import STATE_META, parse_pet_state
from pet.paths import UI_ASSETS
from pet.ui.avatar_utils import has_custom_avatar, load_mashiro_avatar
from pet.ui.icons import make_icon
from pet.ui.path_links import (
    format_bilingual_plain,
    open_path_in_explorer,
    render_bilingual_html,
)
from pet.ui.theme import (
    get_theme,
    make_ui_font,
    normalize_ui_font_key,
    normalize_ui_font_scale,
    resolve_ui_font_family,
    ui_font_scale_factor,
)


CHAT_QUICK_CHIPS = [
    ("今日待办", "查看我的待办"),
    ("框选截图", "帮我区域截图"),
    ("25分番茄钟", "定一个25分钟番茄钟"),
    ("连接校园网", "连接校园网"),
    ("电脑状态", "看看电脑现在CPU内存电量"),
]


class _CircleAvatar(QWidget):
    """圆形情绪头像微件：为每条真白回复渲染对应动作缩略图。"""

    def __init__(self, pixmap: Optional[QPixmap], bg_hex: str, border_hex: str, size: int = 30, parent=None):
        super().__init__(parent)
        self._pm = pixmap
        self._bg = QColor(bg_hex)
        self._border = QColor(border_hex)
        self.setFixedSize(size, size)

    def set_appearance(self, pixmap: Optional[QPixmap], bg_hex: str, border_hex: str):
        self._pm = pixmap
        self._bg = QColor(bg_hex)
        self._border = QColor(border_hex)
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)

        rect = QRectF(1, 1, self.width() - 2, self.height() - 2)
        path = QPainterPath()
        path.addEllipse(rect)

        p.save()
        p.setClipPath(path)
        p.fillRect(rect, self._bg)
        if self._pm is not None and not self._pm.isNull():
            p.drawPixmap(rect.toRect(), self._pm)
        p.restore()

        p.setPen(QPen(self._border, 1.0))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawEllipse(rect)


class _ChatBannerHeader(QWidget):
    """顶部星夜窗边风景横幅 + 真白实时头像 + 拖动句柄与窗口操作按钮。"""

    pin_toggled = Signal()
    tts_toggled = Signal()
    notes_clicked = Signal()
    timer_clicked = Signal()
    clear_clicked = Signal()
    compact_clicked = Signal()
    close_clicked = Signal()

    def __init__(self, asset_manager=None, parent=None):
        super().__init__(parent)
        self.assets = asset_manager
        self._theme = get_theme("snow_blue")
        self._pet_name = "真白"
        self._status_text = "连续对话 · 离线规则"
        self._pinned = True
        self._tts_enabled = False
        self._tts_speaking = False
        self._tts_loading = False
        self._drag_offset: Optional[QPoint] = None
        self._banner_pm: Optional[QPixmap] = None
        self._load_banner()

        self.setFixedHeight(74)

        root = QHBoxLayout(self)
        root.setContentsMargins(14, 10, 12, 10)
        root.setSpacing(10)

        avatar_pm = load_mashiro_avatar(self.assets, size=48, dpr=2.0, emotion="idle")
        self.avatar = _CircleAvatar(avatar_pm, "#EEF2FF", "#C8D3F5", size=48, parent=self)

        title_col = QVBoxLayout()
        title_col.setSpacing(2)
        self.lbl_name = QLabel(self._pet_name, self)
        self.lbl_name.setFont(make_ui_font(12.2, bold=True, ls=0.6))
        self.lbl_status = QLabel(self._status_text, self)
        self.lbl_status.setFont(make_ui_font(9.2, bold=False, ls=0.3))
        title_col.addStretch(1)
        title_col.addWidget(self.lbl_name)
        title_col.addWidget(self.lbl_status)
        title_col.addStretch(1)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(4)

        self.btn_tts = QPushButton("", self)
        self.btn_tts.setToolTip("开启 / 关闭真白语音播报")
        self.btn_pin = QPushButton("", self)
        self.btn_pin.setToolTip("置顶 / 取消置顶")
        self.btn_notes = QPushButton("", self)
        self.btn_notes.setToolTip("打开日历与便签")
        self.btn_timer = QPushButton("", self)
        self.btn_timer.setToolTip("打开专注计时器")
        self.btn_clear = QPushButton("", self)
        self.btn_clear.setToolTip("清空当前对话记录")
        self.btn_compact = QPushButton("", self)
        self.btn_compact.setToolTip("精简为悬浮输入条 (Ctrl+Shift+M)")
        self.btn_close = QPushButton("", self)
        self.btn_close.setToolTip("收起对话窗口 (Esc)")

        for b in (self.btn_tts, self.btn_pin, self.btn_notes, self.btn_timer, self.btn_clear, self.btn_compact, self.btn_close):
            b.setFixedSize(28, 28)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            btn_row.addWidget(b)

        self.btn_tts.clicked.connect(self.tts_toggled.emit)
        self.btn_pin.clicked.connect(self.pin_toggled.emit)
        self.btn_notes.clicked.connect(self.notes_clicked.emit)
        self.btn_timer.clicked.connect(self.timer_clicked.emit)
        self.btn_clear.clicked.connect(self.clear_clicked.emit)
        self.btn_compact.clicked.connect(self.compact_clicked.emit)
        self.btn_close.clicked.connect(self.close_clicked.emit)

        root.addWidget(self.avatar)
        root.addLayout(title_col, 1)
        root.addLayout(btn_row)

        self.apply_theme("snow_blue")

    def _load_banner(self):
        p = UI_ASSETS / "chat_banner.png"
        if p.exists():
            pm = QPixmap(str(p))
            if not pm.isNull():
                self._banner_pm = pm

    def reload_banner_if_needed(self):
        if self._banner_pm is None:
            self._load_banner()
            self.update()

    def set_pet_name(self, name: str):
        self._pet_name = str(name or "真白").strip() or "真白"
        self.lbl_name.setText(self._pet_name)

    def set_status(self, text: str):
        self._status_text = str(text or "")
        self.lbl_status.setText(self._status_text)

    def set_emotion_avatar(self, emotion: str):
        st = parse_pet_state(emotion, parse_pet_state("idle"))
        pm = load_mashiro_avatar(self.assets, size=48, dpr=2.0, emotion=st.value, prefer_custom=True)
        if pm is not None:
            self.avatar.set_appearance(pm, "#EEF2FF", "#D8C6B8")

    def refresh_avatar(self):
        pm = load_mashiro_avatar(self.assets, size=48, dpr=2.0, emotion="idle", prefer_custom=True)
        if pm is not None:
            self.avatar.set_appearance(pm, "#EEF2FF", "#D8C6B8")

    def set_pinned(self, pinned: bool):
        self._pinned = bool(pinned)
        self._style_buttons()

    def set_tts_state(self, enabled: bool, speaking: bool = False, loading: bool = False):
        self._tts_enabled = bool(enabled)
        self._tts_speaking = bool(speaking)
        self._tts_loading = bool(loading)
        self._style_buttons()

    def apply_theme(self, theme_name: str):
        self._theme = get_theme(theme_name)
        self.lbl_name.setStyleSheet("color: #FFF9F0; background: transparent;")
        self.lbl_status.setStyleSheet("color: #E2DCF0; background: transparent;")
        self._style_buttons()
        self.update()

    def _style_buttons(self):
        if self._tts_loading:
            tts_bg = "rgba(245, 178, 70, 128)"
            tts_color = "#FFF8E1"
            tts_ic = "volume"
            self.btn_tts.setToolTip("正在拉起本地真白语音模型…（点击取消并关闭）")
        elif self._tts_speaking:
            tts_bg = "rgba(255, 224, 150, 92)"
            tts_color = "#FFE4B5"
            tts_ic = "volume"
            self.btn_tts.setToolTip("真白正在朗读中（点击打断当前播报）")
        elif self._tts_enabled:
            tts_bg = "rgba(255, 255, 255, 58)"
            tts_color = "#FFE4B5"
            tts_ic = "volume"
            self.btn_tts.setToolTip("真白语音已开启（点击关闭并释放本地模型内存）")
        else:
            tts_bg = "rgba(255, 255, 255, 24)"
            tts_color = "#D5D0E0"
            tts_ic = "volume_off"
            self.btn_tts.setToolTip("点击开启语音并拉起本地模型")
        self.btn_tts.setIcon(make_icon(tts_ic, tts_color, 14))
        self.btn_tts.setStyleSheet(
            f"QPushButton {{ background: {tts_bg}; border: none; border-radius: 7px; }}"
            f"QPushButton:hover {{ background: rgba(255, 255, 255, 76); }}"
        )

        pin_bg = "rgba(255, 255, 255, 58)" if self._pinned else "rgba(255, 255, 255, 24)"
        pin_color = "#FFE4B5" if self._pinned else "#F7EFE6"
        self.btn_pin.setIcon(make_icon("pin", pin_color, 14))
        self.btn_pin.setStyleSheet(
            f"QPushButton {{ background: {pin_bg}; border: none; border-radius: 7px; }}"
            f"QPushButton:hover {{ background: rgba(255, 255, 255, 72); }}"
        )
        normal_qss = (
            "QPushButton { background: rgba(255, 255, 255, 24); border: none; border-radius: 7px; }"
            "QPushButton:hover { background: rgba(255, 255, 255, 62); }"
        )
        self.btn_notes.setIcon(make_icon("calendar", "#FFF6EA", 14))
        self.btn_timer.setIcon(make_icon("clock", "#FFF6EA", 14))
        self.btn_clear.setIcon(make_icon("trash", "#FFF6EA", 14))
        self.btn_compact.setIcon(make_icon("minimize", "#FFF6EA", 14))
        self.btn_close.setIcon(make_icon("close", "#FFF6EA", 14))
        for b in (self.btn_notes, self.btn_timer, self.btn_clear, self.btn_compact, self.btn_close):
            b.setStyleSheet(normal_qss)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)

        w, h = float(self.width()), float(self.height())
        path = QPainterPath()
        r = 14.0
        path.moveTo(0, h)
        path.lineTo(0, r)
        path.quadTo(0, 0, r, 0)
        path.lineTo(w - r, 0)
        path.quadTo(w, 0, w, r)
        path.lineTo(w, h)
        path.closeSubpath()

        p.save()
        p.setClipPath(path)

        if self._banner_pm is not None and not self._banner_pm.isNull():
            scaled = self._banner_pm.scaled(
                self.size(),
                Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                Qt.TransformationMode.SmoothTransformation,
            )
            sx = max(0, (scaled.width() - self.width()) // 2)
            sy = max(0, (scaled.height() - self.height()) // 2)
            p.drawPixmap(0, 0, scaled, sx, sy, self.width(), self.height())
            overlay = QLinearGradient(0, 0, w, 0)
            overlay.setColorAt(0.0, QColor(24, 29, 52, 205))
            overlay.setColorAt(0.55, QColor(34, 41, 70, 168))
            overlay.setColorAt(1.0, QColor(42, 48, 78, 150))
            p.fillRect(self.rect(), overlay)
        else:
            c1, c2 = self._theme.get("header_grad", ("#232A45", "#3C4C78"))
            grad = QLinearGradient(0, 0, w, h)
            grad.setColorAt(0.0, QColor(c1))
            grad.setColorAt(1.0, QColor(c2))
            p.fillRect(self.rect(), grad)

        p.restore()
        p.setPen(QPen(QColor(216, 184, 152, 165), 1.5))
        p.drawLine(0, int(h) - 1, int(w), int(h) - 1)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            win = self.window()
            if win is not None:
                self._drag_offset = event.globalPosition().toPoint() - win.frameGeometry().topLeft()
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._drag_offset is not None and (event.buttons() & Qt.MouseButton.LeftButton):
            win = self.window()
            if win is not None:
                # 刻意不做屏幕边缘裁剪，允许用户把连续对话窗口部分拖出屏幕边缘
                win.move(event.globalPosition().toPoint() - self._drag_offset)
                event.accept()
                return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self._drag_offset is not None:
            self._drag_offset = None
            event.accept()
            return
        super().mouseReleaseEvent(event)


class _AutoGrowTextEdit(QPlainTextEdit):
    """自适应高度的多行对话输入栏：Enter 发送，Shift+Enter 换行，Esc 收起，Ctrl+Shift+M 精简。"""

    send_pressed = Signal()
    escape_pressed = Signal()
    compact_pressed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFont(make_ui_font(10.4, bold=False, ls=0.3))
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setFixedHeight(36)
        self.textChanged.connect(self._adjust_height)

    def _adjust_height(self):
        doc_lines = max(1, int(self.document().size().height()))
        target = min(90, max(36, doc_lines * 22 + 12))
        if self.height() != target:
            self.setFixedHeight(target)

    def keyPressEvent(self, event):
        key = event.key()
        mods = event.modifiers()
        if (mods & Qt.KeyboardModifier.ControlModifier) and (mods & Qt.KeyboardModifier.ShiftModifier) and key == Qt.Key.Key_M:
            self.compact_pressed.emit()
            event.accept()
            return
        if key == Qt.Key.Key_Escape:
            self.escape_pressed.emit()
            event.accept()
            return
        if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and not (mods & Qt.KeyboardModifier.ShiftModifier):
            self.send_pressed.emit()
            event.accept()
            return
        super().keyPressEvent(event)


class ChatWindow(QWidget):
    """真白专用连续对话窗口：顶部风景头图、情绪消息流、窗口内高危确认、多行自适应输入。"""

    submitted = Signal(str)
    compact_requested = Signal(str)
    clear_requested = Signal()
    open_notes_requested = Signal()
    open_timer_requested = Signal()
    tts_toggled = Signal()
    confirm_answered = Signal(bool)

    def __init__(self, asset_manager=None, parent=None):
        super().__init__(parent)
        self.assets = asset_manager
        self._theme_name = "snow_blue"
        self._theme = get_theme("snow_blue")
        self._font_key = "noto_sans"
        self._scale_key = "normal"
        self._pet_name = "真白"
        self._always_on_top = True
        self._busy = False
        self._history_items: list[dict] = []
        self._last_render_key: tuple = ()
        self._follow_latest = True
        self._rebuilding_scroll = False
        self._confirm_cb: Optional[Callable[[bool], None]] = None
        self._dot_phase = 0

        self.setObjectName("ChatWindowRoot")
        self._apply_window_flags()
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.resize(420, 580)
        self.setMinimumSize(360, 440)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(6, 6, 6, 6)
        outer.setSpacing(0)

        self.frame_card = QFrame(self)
        self.frame_card.setObjectName("ChatMainCard")
        card_lay = QVBoxLayout(self.frame_card)
        card_lay.setContentsMargins(0, 0, 0, 0)
        card_lay.setSpacing(0)

        # 1. 顶部 Banner
        self.header = _ChatBannerHeader(asset_manager=self.assets, parent=self.frame_card)
        self.header.tts_toggled.connect(self.tts_toggled.emit)
        self.header.pin_toggled.connect(self._toggle_pin)
        self.header.notes_clicked.connect(self.open_notes_requested.emit)
        self.header.timer_clicked.connect(self.open_timer_requested.emit)
        self.header.clear_clicked.connect(self.clear_requested.emit)
        self.header.compact_clicked.connect(self._request_compact)
        self.header.close_clicked.connect(self.hide)
        card_lay.addWidget(self.header)

        # 2. 消息流滚动区
        self.scroll = QScrollArea(self.frame_card)
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.viewport().setObjectName("ChatViewport")
        self.scroll.viewport().setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)

        self.messages_host = QWidget(self.scroll)
        self.messages_host.setObjectName("ChatMessagesHost")
        self.messages_host.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.messages_lay = QVBoxLayout(self.messages_host)
        self.messages_lay.setContentsMargins(14, 14, 14, 12)
        self.messages_lay.setSpacing(10)
        self.messages_lay.addStretch(1)
        self.scroll.setWidget(self.messages_host)

        sb = self.scroll.verticalScrollBar()
        if sb is not None:
            sb.valueChanged.connect(self._on_scroll_changed)
            sb.rangeChanged.connect(self._on_scroll_range_changed)

        card_lay.addWidget(self.scroll, 1)

        # 3. 窗口内高危确认条
        self.confirm_bar = QFrame(self.frame_card)
        self.confirm_bar.setObjectName("ChatConfirmBar")
        self.confirm_bar.hide()
        cf_lay = QVBoxLayout(self.confirm_bar)
        cf_lay.setContentsMargins(12, 9, 12, 9)
        cf_lay.setSpacing(6)
        self.lbl_confirm_title = QLabel("敏感操作确认", self.confirm_bar)
        self.lbl_confirm_title.setFont(make_ui_font(10.2, bold=True, ls=0.4))
        self.lbl_confirm_body = QLabel("", self.confirm_bar)
        self.lbl_confirm_body.setWordWrap(True)
        self.lbl_confirm_body.setFont(make_ui_font(10.0, bold=False, ls=0.3))
        cf_btns = QHBoxLayout()
        cf_btns.setSpacing(8)
        cf_btns.addStretch(1)
        self.btn_confirm_cancel = QPushButton("取消", self.confirm_bar)
        self.btn_confirm_cancel.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_confirm_ok = QPushButton("确认执行", self.confirm_bar)
        self.btn_confirm_ok.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_confirm_ok.clicked.connect(lambda: self._resolve_confirm(True))
        self.btn_confirm_cancel.clicked.connect(lambda: self._resolve_confirm(False))
        cf_btns.addWidget(self.btn_confirm_cancel)
        cf_btns.addWidget(self.btn_confirm_ok)
        cf_lay.addWidget(self.lbl_confirm_title)
        cf_lay.addWidget(self.lbl_confirm_body)
        cf_lay.addLayout(cf_btns)
        card_lay.addWidget(self.confirm_bar)

        # 4. 底部快捷指令 + 多行输入区 + 调整角标
        self.footer = QFrame(self.frame_card)
        self.footer.setObjectName("ChatFooter")
        ft_lay = QVBoxLayout(self.footer)
        ft_lay.setContentsMargins(12, 8, 12, 8)
        ft_lay.setSpacing(6)

        chips_row = QHBoxLayout()
        chips_row.setSpacing(6)
        self._chip_buttons: list[QPushButton] = []
        for label, cmd in CHAT_QUICK_CHIPS:
            cb = QPushButton(label, self.footer)
            cb.setCursor(Qt.CursorShape.PointingHandCursor)
            cb.setFixedHeight(24)
            cb.clicked.connect(lambda _=False, c=cmd: self._submit_text(c, from_editor=False))
            chips_row.addWidget(cb)
            self._chip_buttons.append(cb)
        chips_row.addStretch(1)
        ft_lay.addLayout(chips_row)

        self.composer_box = QFrame(self.footer)
        self.composer_box.setObjectName("ChatComposerBox")
        cp_lay = QHBoxLayout(self.composer_box)
        cp_lay.setContentsMargins(8, 4, 6, 4)
        cp_lay.setSpacing(6)

        self.editor = _AutoGrowTextEdit(self.composer_box)
        self.editor.setPlaceholderText("和真白继续聊聊…（Enter 发送，Shift+Enter 换行）")
        self.editor.send_pressed.connect(self._on_send_clicked)
        self.editor.escape_pressed.connect(self.hide)
        self.editor.compact_pressed.connect(self._request_compact)
        self.editor.textChanged.connect(self._update_send_state)

        self.btn_send = QPushButton(" 发送", self.composer_box)
        self.btn_send.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_send.setFixedSize(68, 32)
        self.btn_send.setFont(make_ui_font(10.0, bold=True, ls=0.5))
        self.btn_send.clicked.connect(self._on_send_clicked)

        cp_lay.addWidget(self.editor, 1)
        cp_lay.addWidget(self.btn_send, 0, Qt.AlignmentFlag.AlignBottom)
        ft_lay.addWidget(self.composer_box)

        meta_row = QHBoxLayout()
        meta_row.setContentsMargins(2, 0, 0, 0)
        self.lbl_hint = QLabel("Esc 收起 · Ctrl+Shift+M 精简为输入条", self.footer)
        self.lbl_hint.setFont(make_ui_font(8.8, bold=False, ls=0.25))
        self.size_grip = QSizeGrip(self.footer)
        self.size_grip.setFixedSize(14, 14)
        meta_row.addWidget(self.lbl_hint, 1)
        meta_row.addWidget(self.size_grip, 0, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignBottom)
        ft_lay.addLayout(meta_row)

        card_lay.addWidget(self.footer)
        outer.addWidget(self.frame_card)

        self._busy_timer = QTimer(self)
        self._busy_timer.setInterval(450)
        self._busy_timer.timeout.connect(self._tick_busy_dots)
        self._busy_label: Optional[QLabel] = None

        sc_compact = QShortcut(QKeySequence("Ctrl+Shift+M"), self)
        sc_compact.activated.connect(self._request_compact)
        sc_esc = QShortcut(QKeySequence("Escape"), self)
        sc_esc.activated.connect(self.hide)

        self.set_theme("snow_blue")
        self._rebuild_messages(force=True)
        self._update_send_state()

    def _apply_window_flags(self):
        flags = Qt.WindowType.FramelessWindowHint | Qt.WindowType.Window
        if self._always_on_top:
            flags |= Qt.WindowType.WindowStaysOnTopHint
        was_vis = self.isVisible()
        self.setWindowFlags(flags)
        if was_vis:
            self.show()
            self.raise_()

    def _toggle_pin(self):
        self._always_on_top = not self._always_on_top
        self.header.set_pinned(self._always_on_top)
        self._apply_window_flags()

    def set_always_on_top(self, on_top: bool):
        val = bool(on_top)
        if val != self._always_on_top:
            self._always_on_top = val
            self.header.set_pinned(val)
            self._apply_window_flags()

    def set_typography(self, font_key: str = "noto_sans", scale_key: str = "normal"):
        self._font_key = normalize_ui_font_key(font_key)
        self._scale_key = normalize_ui_font_scale(scale_key)
        fk, sk = self._font_key, self._scale_key
        self.header.lbl_name.setFont(make_ui_font(12.2, bold=True, ls=0.6, font_key=fk, scale_key=sk))
        self.header.lbl_status.setFont(make_ui_font(9.2, bold=False, ls=0.3, font_key=fk, scale_key=sk))
        self.lbl_confirm_title.setFont(make_ui_font(10.2, bold=True, ls=0.4, font_key=fk, scale_key=sk))
        self.lbl_confirm_body.setFont(make_ui_font(10.0, bold=False, ls=0.3, font_key=fk, scale_key=sk))
        self.editor.setFont(make_ui_font(10.4, bold=False, ls=0.3, font_key=fk, scale_key=sk))
        self.btn_send.setFont(make_ui_font(10.0, bold=True, ls=0.5, font_key=fk, scale_key=sk))
        self.lbl_hint.setFont(make_ui_font(8.8, bold=False, ls=0.25, font_key=fk, scale_key=sk))
        self.set_theme(self._theme_name)

    def set_theme(self, theme_name: str):
        self._theme_name = str(theme_name or "snow_blue")
        self._theme = get_theme(self._theme_name)
        t = self._theme

        self.header.apply_theme(self._theme_name)
        self.frame_card.setStyleSheet(
            f"QFrame#ChatMainCard {{ background-color: {t['bg']}; border: 1px solid {t['border']}; border-radius: 14px; }}"
        )
        self.scroll.setStyleSheet(
            f"QScrollArea {{ background: {t['bg']}; border: none; }}"
            f"QScrollBar:vertical {{ width: 6px; background: transparent; }}"
            f"QScrollBar::handle:vertical {{ background: {t['border']}; border-radius: 3px; min-height: 24px; }}"
            f"QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0px; }}"
        )
        vp = self.scroll.viewport()
        if vp is not None:
            vp.setStyleSheet(f"QWidget#ChatViewport {{ background-color: {t['bg']}; }}")
        self.messages_host.setStyleSheet(f"QWidget#ChatMessagesHost {{ background-color: {t['bg']}; }}")

        self.confirm_bar.setStyleSheet(
            f"QFrame#ChatConfirmBar {{ background-color: {t['warn_bg']}; border-top: 1px solid {t['warn_border']}; border-bottom: 1px solid {t['warn_border']}; }}"
        )
        self.lbl_confirm_title.setStyleSheet(f"color: {t['warn_text']}; background: transparent;")
        self.lbl_confirm_body.setStyleSheet(f"color: {t['text']}; background: transparent;")
        self.btn_confirm_ok.setStyleSheet(
            f"QPushButton {{ background: {t['warn_border']}; color: #FFFFFF; border: none; border-radius: 6px; padding: 5px 12px; font-weight: bold; }}"
            f"QPushButton:hover {{ background: #B45309; }}"
        )
        self.btn_confirm_cancel.setStyleSheet(
            f"QPushButton {{ background: {t['card']}; color: {t['text']}; border: 1px solid {t['border']}; border-radius: 6px; padding: 5px 10px; }}"
            f"QPushButton:hover {{ border-color: {t['accent']}; }}"
        )

        self.footer.setStyleSheet(
            f"QFrame#ChatFooter {{ background-color: {t['card']}; border-top: 1px solid {t['border']};"
            f" border-bottom-left-radius: 14px; border-bottom-right-radius: 14px; }}"
        )
        fam = resolve_ui_font_family(self._font_key)
        pt_chip = round(9.2 * ui_font_scale_factor(self._scale_key), 2)
        chip_qss = (
            f"QPushButton {{ background: {t['card_alt']}; color: {t['text']}; border: 1px solid {t['border']};"
            f" border-radius: 12px; padding: 0 9px; font-family: '{fam}'; font-size: {pt_chip}pt; }}"
            f"QPushButton:hover {{ border-color: {t['accent']}; color: {t['accent']}; }}"
        )
        for cb in self._chip_buttons:
            cb.setStyleSheet(chip_qss)

        self.composer_box.setStyleSheet(
            f"QFrame#ChatComposerBox {{ background: {t['bg']}; border: 1px solid {t['border']}; border-radius: 10px; }}"
        )
        self.editor.setStyleSheet(
            f"QPlainTextEdit {{ background: transparent; border: none; color: {t['text']};"
            f" selection-background-color: {t['accent']}; }}"
        )
        self.btn_send.setIcon(make_icon("send", "#FFFFFF", 14))
        self.btn_send.setStyleSheet(
            f"QPushButton {{ background-color: {t['accent']}; color: #FFFFFF; border: none; border-radius: 8px; }}"
            f"QPushButton:hover {{ background-color: {t['accent_hover']}; }}"
            f"QPushButton:disabled {{ background-color: {t['switch_off']}; color: #FFFFFF; }}"
        )
        self.lbl_hint.setStyleSheet(f"color: {t['text_muted']}; background: transparent;")
        self._rebuild_messages(force=True)
        self.update()

    def set_pet_name(self, name: str):
        self._pet_name = str(name or "真白").strip() or "真白"
        self.header.set_pet_name(self._pet_name)
        self.editor.setPlaceholderText(f"和{self._pet_name}继续聊聊…（Enter 发送，Shift+Enter 换行）")

    def refresh_avatar(self):
        self.header.refresh_avatar()
        self._rebuild_messages(force=True)

    def set_tts_state(self, enabled: bool, speaking: bool = False, loading: bool = False):
        self.header.set_tts_state(enabled, speaking, loading)

    def set_ai_status(self, state: str, label: str = ""):
        if state == "thinking":
            self.header.set_status("正在思考并处理中…")
            self.header.set_emotion_avatar("thinking")
        else:
            self.header.set_status(label or "连续对话模式")
            last_emo = "idle"
            for m in reversed(self._history_items):
                if m.get("role") == "assistant" and m.get("emotion"):
                    last_emo = str(m["emotion"])
                    break
            self.header.set_emotion_avatar(last_emo)

    def set_busy(self, busy: bool):
        val = bool(busy)
        if val == self._busy:
            return
        self._busy = val
        if val:
            self._dot_phase = 0
            self._busy_timer.start()
        else:
            self._busy_timer.stop()
        self._update_send_state()
        self._rebuild_messages(force=True)
        if not val and self.isVisible():
            self.editor.setFocus()

    def _tick_busy_dots(self):
        if not self._busy or self._busy_label is None:
            return
        self._dot_phase = (self._dot_phase + 1) % 3
        dots = "." * (self._dot_phase + 1)
        self._busy_label.setText(f"{self._pet_name}正在窗边思考中{dots}")

    def set_draft(self, text: str):
        self.editor.setPlainText(str(text or ""))
        cur = self.editor.textCursor()
        cur.movePosition(cur.MoveOperation.End)
        self.editor.setTextCursor(cur)
        self._update_send_state()

    def get_draft(self) -> str:
        return self.editor.toPlainText()

    def set_history(self, items: list[dict]):
        new_items = list(items or [])
        had_new = len(new_items) != len(self._history_items) or (
            bool(new_items) and bool(self._history_items) and new_items[-1] != self._history_items[-1]
        )
        self._history_items = new_items
        if had_new:
            self._follow_latest = True
        last_emo = "idle"
        for m in reversed(self._history_items):
            if m.get("role") == "assistant" and m.get("emotion"):
                last_emo = str(m["emotion"])
                break
        if not self._busy:
            self.header.set_emotion_avatar(last_emo)
        self._rebuild_messages(force=False)

    def show_confirm(self, prompt: str, title: str = "敏感操作确认", on_answer: Optional[Callable[[bool], None]] = None):
        self._confirm_cb = on_answer
        self.lbl_confirm_title.setText((title or "敏感操作确认").replace("⚠️", "").strip())
        self.lbl_confirm_body.setText(str(prompt or "").strip())
        self.confirm_bar.show()
        self._scroll_to_bottom_soon()

    def hide_confirm(self):
        self._confirm_cb = None
        self.confirm_bar.hide()

    def _resolve_confirm(self, approved: bool):
        cb, self._confirm_cb = self._confirm_cb, None
        self.confirm_bar.hide()
        if callable(cb):
            try:
                cb(approved)
            except Exception as exc:
                log_swallowed("chat_window.confirm_cb", exc)
        else:
            self.confirm_answered.emit(approved)

    def open_window(self, anchor_rect: Optional[QRect] = None):
        self.header.reload_banner_if_needed()
        if anchor_rect is not None and not self.isVisible():
            w, h = self.width(), self.height()
            x = anchor_rect.right() - 16
            screen = self.screen().availableGeometry() if self.screen() else None
            if screen is not None and x + w > screen.right():
                x = anchor_rect.left() - w + 16
            y = anchor_rect.top() + max(-40, (anchor_rect.height() - h) // 2)
            self.move(x, y)
        self._follow_latest = True
        self.show()
        self.raise_()
        self.activateWindow()
        self.editor.setFocus()
        self._scroll_to_bottom_soon()

    def _update_send_state(self):
        has_text = bool(self.editor.toPlainText().strip())
        self.btn_send.setEnabled(has_text and not self._busy)
        for cb in self._chip_buttons:
            cb.setEnabled(not self._busy)

    def _request_compact(self):
        draft = self.editor.toPlainText().strip()
        self.hide()
        self.compact_requested.emit(draft)

    def _on_send_clicked(self):
        self._submit_text(self.editor.toPlainText(), from_editor=True)

    def _submit_text(self, text: str, from_editor: bool = True):
        msg = str(text or "").strip()
        if not msg or self._busy:
            return
        self._follow_latest = True
        if from_editor:
            self.editor.clear()
        self.submitted.emit(msg)
        self.editor.setFocus()

    def _on_scroll_changed(self, value: int):
        if self._rebuilding_scroll:
            return
        sb = self.scroll.verticalScrollBar()
        if sb is None:
            return
        self._follow_latest = (sb.maximum() - value) <= 32

    def _on_scroll_range_changed(self, _min_v: int, max_v: int):
        if not self._follow_latest:
            return
        sb = self.scroll.verticalScrollBar()
        if sb is not None and max_v >= 0:
            sb.setValue(max_v)

    def _scroll_to_bottom_soon(self):
        QTimer.singleShot(0, self._scroll_to_bottom_now)
        QTimer.singleShot(45, self._scroll_to_bottom_now)

    def _scroll_to_bottom_now(self):
        if not self._follow_latest:
            return
        sb = self.scroll.verticalScrollBar()
        if sb is not None:
            sb.setValue(sb.maximum())

    def _finish_rebuild_scroll(self, follow: bool, saved_value: int):
        sb = self.scroll.verticalScrollBar()
        if sb is not None:
            if follow or self._follow_latest:
                sb.setValue(sb.maximum())
            else:
                sb.setValue(min(saved_value, sb.maximum()))
        self._rebuilding_scroll = False

    def _clear_messages_layout(self):
        self._busy_label = None
        while self.messages_lay.count():
            item = self.messages_lay.takeAt(0)
            w = item.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()

    def _copy_message(self, text: str, btn: QPushButton, spoken_text: str = "", zh_text: str = ""):
        from PySide6.QtWidgets import QApplication

        cb = QApplication.clipboard()
        if cb is not None:
            cb.setText(format_bilingual_plain(text, spoken_text, zh_text))
        btn.setIcon(make_icon("check", self._theme["success"], 12))
        QTimer.singleShot(1100, lambda: btn.setIcon(make_icon("copy", self._theme["text_muted"], 12)))

    def _build_assistant_row(self, item: dict) -> QWidget:
        t = self._theme
        row = QWidget(self.messages_host)
        hl = QHBoxLayout(row)
        hl.setContentsMargins(0, 0, 18, 0)
        hl.setSpacing(8)

        emo = str(item.get("emotion") or "speaking")
        st = parse_pet_state(emo, parse_pet_state("speaking"))
        if has_custom_avatar():
            pm = load_mashiro_avatar(self.assets, size=30, dpr=2.0, emotion=st.value, prefer_custom=True)
        else:
            pm = self.assets.get_preview_pixmap(st.value, size=30, dpr=2.0) if self.assets else None
        av = _CircleAvatar(pm, t["accent_soft"], t["border"], size=30, parent=row)
        hl.addWidget(av, 0, Qt.AlignmentFlag.AlignTop)

        col = QVBoxLayout()
        col.setSpacing(3)

        card = QFrame(row)
        card.setObjectName("AssistantBubbleCard")
        card.setStyleSheet(
            f"QFrame#AssistantBubbleCard {{ background-color: {t['card']}; border: 1px solid {t['border']};"
            f" border-top-left-radius: 4px; border-top-right-radius: 12px;"
            f" border-bottom-left-radius: 12px; border-bottom-right-radius: 12px; }}"
        )
        cl = QVBoxLayout(card)
        cl.setContentsMargins(10, 8, 10, 8)
        cl.setSpacing(4)

        raw_text = str(item.get("text", ""))
        spoken_text = str(item.get("spoken_text", ""))
        spoken_lang = str(item.get("spoken_lang", ""))
        zh_text = str(item.get("zh_text", ""))
        lbl = QLabel(card)
        lbl.setFont(make_ui_font(10.2, bold=False, ls=0.3, font_key=self._font_key, scale_key=self._scale_key))
        lbl.setWordWrap(True)
        lbl.setTextFormat(Qt.TextFormat.RichText)
        lbl.setOpenExternalLinks(False)
        lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextBrowserInteraction)
        lbl.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        lbl.setText(
            render_bilingual_html(
                raw_text,
                t["accent"],
                t["text"],
                muted_color=t["text_muted"],
                spoken_text=spoken_text,
                spoken_lang=spoken_lang,
                zh_text=zh_text,
            )
        )
        lbl.linkActivated.connect(lambda link: open_path_in_explorer(link))
        lbl.setStyleSheet(
            f"QLabel {{ background: transparent; border: none;"
            f" selection-background-color: {t['accent']}; selection-color: #FFFFFF; }}"
        )
        cl.addWidget(lbl)

        col.addWidget(card)

        meta_row = QHBoxLayout()
        meta_row.setContentsMargins(4, 0, 2, 0)
        meta_row.setSpacing(6)
        st_label = STATE_META.get(st, {}).get("label", "")
        tm = str(item.get("time", ""))
        meta_txt = " · ".join(x for x in (st_label, tm) if x)
        m_lbl = QLabel(meta_txt, row)
        m_lbl.setFont(make_ui_font(8.6, bold=False, ls=0.25, font_key=self._font_key, scale_key=self._scale_key))
        m_lbl.setStyleSheet(f"color: {t['text_muted']}; background: transparent;")
        btn_cp = QPushButton("", row)
        btn_cp.setFixedSize(18, 18)
        btn_cp.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_cp.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        btn_cp.setToolTip("复制回复内容")
        btn_cp.setIcon(make_icon("copy", t["text_muted"], 11))
        btn_cp.setStyleSheet("QPushButton { background: transparent; border: none; border-radius: 4px; }")
        btn_cp.clicked.connect(
            lambda _=False, s=raw_text, b=btn_cp, sp=spoken_text, zh=zh_text: self._copy_message(s, b, sp, zh)
        )
        meta_row.addWidget(m_lbl)
        meta_row.addWidget(btn_cp)
        meta_row.addStretch(1)
        col.addLayout(meta_row)

        hl.addLayout(col, 1)
        return row

    def _build_user_row(self, item: dict) -> QWidget:
        t = self._theme
        row = QWidget(self.messages_host)
        hl = QHBoxLayout(row)
        hl.setContentsMargins(36, 0, 0, 0)
        hl.addStretch(1)

        col = QVBoxLayout()
        col.setSpacing(2)

        card = QFrame(row)
        card.setObjectName("UserBubbleCard")
        card.setStyleSheet(
            f"QFrame#UserBubbleCard {{ background-color: {t['accent']}; border: none;"
            f" border-top-left-radius: 12px; border-top-right-radius: 12px;"
            f" border-bottom-left-radius: 12px; border-bottom-right-radius: 4px; }}"
        )
        cl = QVBoxLayout(card)
        cl.setContentsMargins(11, 7, 11, 7)

        raw_text = str(item.get("text", ""))
        lbl = QLabel(card)
        lbl.setFont(make_ui_font(10.2, bold=False, ls=0.3, font_key=self._font_key, scale_key=self._scale_key))
        lbl.setWordWrap(True)
        lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        lbl.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        lbl.setText(raw_text)
        lbl.setStyleSheet("color: #FFFFFF; background: transparent; border: none;")
        cl.addWidget(lbl)
        col.addWidget(card, 0, Qt.AlignmentFlag.AlignRight)

        tm = str(item.get("time", ""))
        if tm:
            t_lbl = QLabel(f"你 · {tm}", row)
            t_lbl.setFont(make_ui_font(8.6, bold=False, ls=0.25, font_key=self._font_key, scale_key=self._scale_key))
            t_lbl.setAlignment(Qt.AlignmentFlag.AlignRight)
            t_lbl.setStyleSheet(f"color: {t['text_muted']}; background: transparent;")
            col.addWidget(t_lbl)

        hl.addLayout(col)
        return row

    def _build_busy_row(self) -> QWidget:
        t = self._theme
        row = QWidget(self.messages_host)
        hl = QHBoxLayout(row)
        hl.setContentsMargins(0, 0, 32, 0)
        hl.setSpacing(8)
        if has_custom_avatar():
            pm = load_mashiro_avatar(self.assets, size=30, dpr=2.0, emotion="thinking", prefer_custom=True)
        else:
            pm = self.assets.get_preview_pixmap("thinking", size=30, dpr=2.0) if self.assets else None
        av = _CircleAvatar(pm, t["accent_soft"], t["border"], size=30, parent=row)
        hl.addWidget(av, 0, Qt.AlignmentFlag.AlignTop)

        card = QFrame(row)
        card.setObjectName("BusyBubbleCard")
        card.setStyleSheet(
            f"QFrame#BusyBubbleCard {{ background-color: {t['card_alt']}; border: 1px dashed {t['border']}; border-radius: 10px; }}"
        )
        cl = QHBoxLayout(card)
        cl.setContentsMargins(10, 7, 12, 7)
        dots = "." * (self._dot_phase + 1)
        self._busy_label = QLabel(f"{self._pet_name}正在窗边思考中{dots}", card)
        self._busy_label.setFont(make_ui_font(9.8, bold=False, ls=0.3, font_key=self._font_key, scale_key=self._scale_key))
        self._busy_label.setStyleSheet(f"color: {t['text_muted']}; background: transparent;")
        cl.addWidget(self._busy_label)
        hl.addWidget(card)
        hl.addStretch(1)
        return row

    def _rebuild_messages(self, force: bool = False):
        tail = self._history_items[-1] if self._history_items else None
        key = (
            len(self._history_items),
            tail.get("text") if tail else "",
            tail.get("spoken_text") if tail else "",
            tail.get("zh_text") if tail else "",
            tail.get("time") if tail else "",
            self._busy,
            self._theme_name,
            self._pet_name,
        )
        if not force and key == self._last_render_key:
            return
        self._last_render_key = key

        sb = self.scroll.verticalScrollBar()
        was_following = self._follow_latest
        saved_val = sb.value() if sb is not None else 0
        self._rebuilding_scroll = True

        self._clear_messages_layout()
        t = self._theme

        if not self._history_items and not self._busy:
            welcome = QFrame(self.messages_host)
            welcome.setObjectName("ChatWelcomeCard")
            welcome.setStyleSheet(
                f"QFrame#ChatWelcomeCard {{ background-color: {t['card']}; border: 1px solid {t['border']}; border-radius: 12px; }}"
            )
            wl = QVBoxLayout(welcome)
            wl.setContentsMargins(16, 16, 16, 16)
            wl.setSpacing(6)
            w_title = QLabel(f"{self._pet_name}在窗边等你呢~", welcome)
            w_title.setFont(make_ui_font(11.4, bold=True, ls=0.45, font_key=self._font_key, scale_key=self._scale_key))
            w_title.setStyleSheet(f"color: {t['text']}; background: transparent;")
            w_desc = QLabel(
                "这里可以连续多轮聊天、安排日程提醒、搜索桌面文件或操控电脑；发送后窗口会保持开启方便追问。",
                welcome,
            )
            w_desc.setWordWrap(True)
            w_desc.setFont(make_ui_font(9.8, bold=False, ls=0.3, font_key=self._font_key, scale_key=self._scale_key))
            w_desc.setStyleSheet(f"color: {t['text_muted']}; background: transparent;")
            wl.addWidget(w_title)
            wl.addWidget(w_desc)
            self.messages_lay.addWidget(welcome)
        else:
            for item in self._history_items[-60:]:
                if item.get("role") == "user":
                    self.messages_lay.addWidget(self._build_user_row(item))
                else:
                    self.messages_lay.addWidget(self._build_assistant_row(item))

        if self._busy:
            self.messages_lay.addWidget(self._build_busy_row())

        self.messages_lay.addStretch(1)
        self._follow_latest = was_following
        self.messages_lay.activate()
        self.messages_host.adjustSize()
        if sb is not None:
            if was_following:
                sb.setValue(sb.maximum())
            else:
                sb.setValue(min(saved_val, sb.maximum()))
        QTimer.singleShot(0, lambda f=was_following, v=saved_val: self._finish_rebuild_scroll(f, v))
        if was_following:
            QTimer.singleShot(45, self._scroll_to_bottom_now)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        t = self._theme
        path = QPainterPath()
        path.addRoundedRect(4, 4, self.width() - 8, self.height() - 8, 15, 15)
        p.setPen(QPen(QColor(t["border"]), 1.0))
        p.setBrush(QColor(t["bg"]))
        p.drawPath(path)
