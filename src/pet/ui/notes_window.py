"""独立极简「真白 · 记事与日程」窗口 —— 一行智能速记、清单智能分组与 neri 风格舒展月历议程。"""
import datetime
from typing import Optional

from PySide6.QtCore import QPoint, QRect, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QKeySequence, QPainter, QPainterPath, QPen, QShortcut
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSizeGrip,
    QSizePolicy,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from pet.core.event_bus import bus, EVENT_NOTES_UPDATED
from pet.services.notes_service import (
    NotesService,
    format_repeat_label,
    parse_quick_capture,
    parse_remind_time,
)
from pet.ui.icons import make_icon
from pet.ui.note_editor import (
    MiniCalendarWidget,
    NoteEditDialog,
    NoteItemCard,
    format_friendly_remind,
)
from pet.ui.theme import (
    SegmentedControl,
    get_theme,
    make_ui_font,
    normalize_ui_font_key,
    normalize_ui_font_scale,
)


_WEEKDAY_CN = ("星期一", "星期二", "星期三", "星期四", "星期五", "星期六", "星期日")


class _DraggableHeader(QWidget):
    """顶部拖动句柄栏（不做屏幕边缘裁剪，允许自由移出屏幕边缘）。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._drag_offset: Optional[QPoint] = None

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


class NotesWindow(QWidget):
    """独立轻量记事与日程窗口：打开即用、即时落盘、一行智能速记、清单/月历双视图。"""

    open_settings_requested = Signal()
    open_timer_requested = Signal()

    def __init__(self, notes_service: NotesService, timer_service=None, config=None, parent=None):
        super().__init__(parent)
        self.notes = notes_service
        self.timers = timer_service
        self.config = config
        self._theme_name = "snow_blue"
        self._theme = get_theme("snow_blue")
        self._font_key = "noto_sans"
        self._scale_key = "normal"
        self._always_on_top = False
        self._active_bucket = "pending"  # pending / today / scheduled / note / done / tag:<name>
        self._descending = bool(config.get("notes_sort_desc", True)) if config and hasattr(config, "get") else True
        self._view_mode = "list"  # list / calendar
        self._selected_day = datetime.date.today().strftime("%Y-%m-%d")

        # 快捷附着状态（点击微胶囊附着到当前输入，回车后自动清零）
        self._override_remind_expr = ""
        self._override_repeat = ""
        self._override_kind = ""

        self.setObjectName("NotesWindowRoot")
        self._apply_window_flags()
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.resize(800, 580)
        self.setMinimumSize(650, 480)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(6, 6, 6, 6)
        outer.setSpacing(0)

        self.card_shell = QFrame(self)
        self.card_shell.setObjectName("NotesShell")
        self.card_shell.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        shell_lay = QVBoxLayout(self.card_shell)
        shell_lay.setContentsMargins(0, 0, 0, 0)
        shell_lay.setSpacing(0)

        # 1. 极简顶部栏
        self.header = _DraggableHeader(self.card_shell)
        self.header.setObjectName("NotesHeader")
        self.header.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.header.setFixedHeight(58)
        hl = QHBoxLayout(self.header)
        hl.setContentsMargins(18, 10, 14, 10)
        hl.setSpacing(10)

        self.lbl_head_icon = QLabel(self.header)
        title_col = QVBoxLayout()
        title_col.setSpacing(1)
        self.lbl_title = QLabel("记事与日程", self.header)
        self.lbl_title.setFont(make_ui_font(12.2, bold=True, ls=0.5))
        self.lbl_subtitle = QLabel("", self.header)
        self.lbl_subtitle.setFont(make_ui_font(9.2, bold=False, ls=0.3))
        title_col.addWidget(self.lbl_title)
        title_col.addWidget(self.lbl_subtitle)

        self.seg_view = SegmentedControl([("清单", "list"), ("月历", "calendar")], "list", parent=self.header)
        self.seg_view.changed.connect(self._switch_view)

        self.btn_pin = QPushButton("", self.header)
        self.btn_pin.setFixedSize(28, 28)
        self.btn_pin.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_pin.setToolTip("置顶 / 取消置顶")
        self.btn_pin.clicked.connect(self._toggle_pin)

        self.btn_close = QPushButton("", self.header)
        self.btn_close.setFixedSize(28, 28)
        self.btn_close.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_close.setToolTip("收起窗口 (Esc)")
        self.btn_close.clicked.connect(self.hide)

        hl.addWidget(self.lbl_head_icon)
        hl.addLayout(title_col, 1)
        hl.addWidget(self.seg_view)
        hl.addWidget(self.btn_pin)
        hl.addWidget(self.btn_close)
        shell_lay.addWidget(self.header)

        # 2. 顶部一行智能速记卡片
        cap_wrap = QWidget(self.card_shell)
        cap_wrap.setObjectName("QuickCaptureWrap")
        cap_wrap.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        cw_lay = QVBoxLayout(cap_wrap)
        cw_lay.setContentsMargins(16, 12, 16, 10)
        cw_lay.setSpacing(0)

        self.capture_card = QFrame(cap_wrap)
        self.capture_card.setObjectName("QuickCaptureCard")
        self.capture_card.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        cc_lay = QVBoxLayout(self.capture_card)
        cc_lay.setContentsMargins(12, 8, 10, 8)
        cc_lay.setSpacing(6)

        in_row = QHBoxLayout()
        in_row.setSpacing(8)
        self.lbl_plus_icon = QLabel(self.capture_card)
        self.ed_quick = QLineEdit(self.capture_card)
        self.ed_quick.setFont(make_ui_font(10.6, bold=False, ls=0.3))
        self.ed_quick.setPlaceholderText("记一件事… 例如「明天9点半交报告 #学习」或「每天8点背单词」，回车即记")
        self.ed_quick.textChanged.connect(self._on_quick_text_changed)
        self.ed_quick.returnPressed.connect(self._submit_quick_capture)

        self.btn_quick_add = QPushButton("添加", self.capture_card)
        self.btn_quick_add.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_quick_add.setFixedSize(58, 30)
        self.btn_quick_add.setFont(make_ui_font(10.0, bold=True, ls=0.5))
        self.btn_quick_add.clicked.connect(self._submit_quick_capture)

        in_row.addWidget(self.lbl_plus_icon)
        in_row.addWidget(self.ed_quick, 1)
        in_row.addWidget(self.btn_quick_add)
        cc_lay.addLayout(in_row)

        # 快捷附着微胶囊 + 实时解析预览行
        chip_row = QHBoxLayout()
        chip_row.setContentsMargins(20, 0, 0, 0)
        chip_row.setSpacing(6)

        self.lbl_preview_chip = QLabel("", self.capture_card)
        self.lbl_preview_chip.setFont(make_ui_font(9.0, bold=False, ls=0.25))
        self.lbl_preview_chip.hide()

        self._quick_attach_btns: list[tuple[str, QPushButton]] = []
        for label, action in (
            ("今天 18:00", "rem:18:00"),
            ("明天 09:00", "rem:明天 09:00"),
            ("30分钟后", "rem:+30m"),
            ("每天", "rep:daily"),
            ("工作日", "rep:weekdays"),
            ("随手便签", "kind:note"),
        ):
            qb = QPushButton(label, self.capture_card)
            qb.setCursor(Qt.CursorShape.PointingHandCursor)
            qb.setFixedHeight(22)
            qb.clicked.connect(lambda _=False, a=action: self._toggle_quick_attach(a))
            chip_row.addWidget(qb)
            self._quick_attach_btns.append((action, qb))

        chip_row.addWidget(self.lbl_preview_chip)
        chip_row.addStretch(1)

        self.btn_detail_add = QPushButton("详细新建…", self.capture_card)
        self.btn_detail_add.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_detail_add.setFixedHeight(22)
        self.btn_detail_add.clicked.connect(self._open_new_dialog)
        chip_row.addWidget(self.btn_detail_add)

        cc_lay.addLayout(chip_row)
        cw_lay.addWidget(self.capture_card)
        shell_lay.addWidget(cap_wrap)

        # 3. 双视图主体（清单 / 月历）
        self.stack = QStackedWidget(self.card_shell)
        self.stack.setObjectName("NotesStack")
        self.stack.addWidget(self._build_list_page())
        self.stack.addWidget(self._build_calendar_page())
        shell_lay.addWidget(self.stack, 1)

        # 4. 底部极简状态条（专注番茄钟 + 偏好设置入口 + 缩放角标）
        self.footer = QFrame(self.card_shell)
        self.footer.setObjectName("NotesFooter")
        self.footer.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.footer.setFixedHeight(36)
        fl = QHBoxLayout(self.footer)
        fl.setContentsMargins(16, 4, 8, 4)
        fl.setSpacing(8)

        self.lbl_timer_status = QLabel("", self.footer)
        self.lbl_timer_status.setFont(make_ui_font(9.2, bold=False, ls=0.25))
        self.btn_pomo = QPushButton("专注计时", self.footer)
        self.btn_pomo.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_pomo.setFixedHeight(24)
        self.btn_pomo.clicked.connect(self._on_pomo_clicked)

        self.btn_pref_link = QPushButton("提醒偏好", self.footer)
        self.btn_pref_link.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_pref_link.setFixedHeight(24)
        self.btn_pref_link.clicked.connect(self.open_settings_requested.emit)

        self.size_grip = QSizeGrip(self.footer)
        self.size_grip.setFixedSize(14, 14)

        fl.addWidget(self.lbl_timer_status)
        fl.addWidget(self.btn_pomo)
        fl.addStretch(1)
        fl.addWidget(self.btn_pref_link)
        fl.addWidget(self.size_grip, 0, Qt.AlignmentFlag.AlignBottom)
        shell_lay.addWidget(self.footer)

        outer.addWidget(self.card_shell)

        sc_esc = QShortcut(QKeySequence("Escape"), self)
        sc_esc.activated.connect(self.hide)

        self._bus_handler = lambda **kw: self.refresh_all()
        bus.on(EVENT_NOTES_UPDATED, self._bus_handler)

        self._tick_timer = QTimer(self)
        self._tick_timer.setInterval(1000)
        self._tick_timer.timeout.connect(self._refresh_footer_timer)

        self.set_theme("snow_blue")
        self.refresh_all()

    def _build_list_page(self) -> QWidget:
        page = QWidget(self.card_shell)
        page.setObjectName("NotesListPage")
        page.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        lay = QHBoxLayout(page)
        lay.setContentsMargins(16, 2, 16, 12)
        lay.setSpacing(14)

        # 左侧极简智能分组栏
        self.rail = QFrame(page)
        self.rail.setObjectName("NotesSideRail")
        self.rail.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.rail.setFixedWidth(164)
        self.rail_lay = QVBoxLayout(self.rail)
        self.rail_lay.setContentsMargins(8, 10, 8, 10)
        self.rail_lay.setSpacing(4)
        lay.addWidget(self.rail)

        # 右侧极简卡片区
        right_col = QVBoxLayout()
        right_col.setContentsMargins(0, 0, 0, 0)
        right_col.setSpacing(8)

        bar = QHBoxLayout()
        bar.setSpacing(8)
        self.lbl_bucket_title = QLabel("全部未完成", page)
        self.lbl_bucket_title.setFont(make_ui_font(11.4, bold=True, ls=0.45))

        self.ed_search = QLineEdit(page)
        self.ed_search.setFixedWidth(168)
        self.ed_search.setFixedHeight(28)
        self.ed_search.setPlaceholderText("搜索内容或标签…")
        self.ed_search.textChanged.connect(lambda _s: self._refresh_list_view())

        self.btn_sort = QPushButton("最新在前", page)
        self.btn_sort.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_sort.setFixedHeight(26)
        self.btn_sort.clicked.connect(self._toggle_sort_order)

        self.btn_clear_done = QPushButton("清理已完成", page)
        self.btn_clear_done.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_clear_done.setFixedHeight(26)
        self.btn_clear_done.clicked.connect(self._clear_done)

        bar.addWidget(self.lbl_bucket_title, 1)
        bar.addWidget(self.ed_search)
        bar.addWidget(self.btn_sort)
        bar.addWidget(self.btn_clear_done)
        right_col.addLayout(bar)

        self.list_scroll = QScrollArea(page)
        self.list_scroll.setWidgetResizable(True)
        self.list_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.list_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list_scroll.viewport().setObjectName("NotesListViewport")
        self.list_scroll.viewport().setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)

        self.list_host = QWidget(self.list_scroll)
        self.list_host.setObjectName("NotesListHost")
        self.list_host.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.list_lay = QVBoxLayout(self.list_host)
        self.list_lay.setContentsMargins(0, 2, 4, 8)
        self.list_lay.setSpacing(8)
        self.list_scroll.setWidget(self.list_host)
        right_col.addWidget(self.list_scroll, 1)

        lay.addLayout(right_col, 1)
        return page

    def _build_calendar_page(self) -> QWidget:
        page = QWidget(self.card_shell)
        page.setObjectName("NotesCalendarPage")
        page.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        lay = QHBoxLayout(page)
        lay.setContentsMargins(16, 2, 16, 12)
        lay.setSpacing(14)

        self.calendar = MiniCalendarWidget(self._theme, allow_clear=False, parent=page)
        self.calendar.date_selected.connect(self._on_calendar_day_changed)
        lay.addWidget(self.calendar, 11)

        self.day_pane = QFrame(page)
        self.day_pane.setObjectName("DayAgendaPane")
        self.day_pane.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        dp_lay = QVBoxLayout(self.day_pane)
        dp_lay.setContentsMargins(16, 14, 16, 14)
        dp_lay.setSpacing(8)

        self.lbl_day_title = QLabel("", self.day_pane)
        self.lbl_day_title.setFont(make_ui_font(14.0, bold=True, ls=0.5))
        self.lbl_day_sub = QLabel("", self.day_pane)
        self.lbl_day_sub.setFont(make_ui_font(9.5, bold=False, ls=0.3))
        dp_lay.addWidget(self.lbl_day_title)
        dp_lay.addWidget(self.lbl_day_sub)

        self.day_scroll = QScrollArea(self.day_pane)
        self.day_scroll.setWidgetResizable(True)
        self.day_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.day_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.day_scroll.viewport().setObjectName("DayAgendaViewport")
        self.day_scroll.viewport().setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)

        self.day_host = QWidget(self.day_scroll)
        self.day_host.setObjectName("DayAgendaHost")
        self.day_host.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.day_lay = QVBoxLayout(self.day_host)
        self.day_lay.setContentsMargins(0, 4, 2, 4)
        self.day_lay.setSpacing(8)
        self.day_scroll.setWidget(self.day_host)
        dp_lay.addWidget(self.day_scroll, 1)

        self.btn_add_on_day = QPushButton(" 在这一天添加日程", self.day_pane)
        self.btn_add_on_day.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_add_on_day.setFixedHeight(32)
        self.btn_add_on_day.clicked.connect(self._open_new_dialog)
        dp_lay.addWidget(self.btn_add_on_day)

        lay.addWidget(self.day_pane, 9)
        return page

    # ---------- 窗口状态 ----------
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
        self._apply_window_flags()
        self._style_header_buttons()

    def set_always_on_top(self, on_top: bool):
        val = bool(on_top)
        if val != self._always_on_top:
            self._always_on_top = val
            self._apply_window_flags()
            self._style_header_buttons()

    def open_window(self, anchor_rect: Optional[QRect] = None):
        if anchor_rect is not None and not self.isVisible():
            w, h = self.width(), self.height()
            x = anchor_rect.left() - w - 12
            screen = self.screen().availableGeometry() if self.screen() else None
            if screen is not None and x < screen.left() + 8:
                x = anchor_rect.right() + 12
            y = anchor_rect.top() + max(-60, (anchor_rect.height() - h) // 2)
            self.move(x, y)
        self.refresh_all()
        self.show()
        self.raise_()
        self.activateWindow()
        self.ed_quick.setFocus()
        if not self._tick_timer.isActive():
            self._tick_timer.start()

    def hideEvent(self, event):
        if self._tick_timer.isActive():
            self._tick_timer.stop()
        super().hideEvent(event)

    def closeEvent(self, event):
        if self._tick_timer.isActive():
            self._tick_timer.stop()
        bus.off(EVENT_NOTES_UPDATED, self._bus_handler)
        super().closeEvent(event)

    def set_typography(self, font_key: str = "noto_sans", scale_key: str = "normal"):
        self._font_key = normalize_ui_font_key(font_key)
        self._scale_key = normalize_ui_font_scale(scale_key)
        fk, sk = self._font_key, self._scale_key
        self.lbl_title.setFont(make_ui_font(12.2, bold=True, ls=0.5, font_key=fk, scale_key=sk))
        self.lbl_subtitle.setFont(make_ui_font(9.2, bold=False, ls=0.3, font_key=fk, scale_key=sk))
        self.ed_quick.setFont(make_ui_font(10.6, bold=False, ls=0.3, font_key=fk, scale_key=sk))
        self.btn_quick_add.setFont(make_ui_font(10.0, bold=True, ls=0.5, font_key=fk, scale_key=sk))
        self.lbl_preview_chip.setFont(make_ui_font(9.0, bold=False, ls=0.25, font_key=fk, scale_key=sk))
        self.lbl_timer_status.setFont(make_ui_font(9.2, bold=False, ls=0.25, font_key=fk, scale_key=sk))
        self.lbl_bucket_title.setFont(make_ui_font(11.4, bold=True, ls=0.45, font_key=fk, scale_key=sk))
        self.lbl_day_title.setFont(make_ui_font(14.0, bold=True, ls=0.5, font_key=fk, scale_key=sk))
        self.lbl_day_sub.setFont(make_ui_font(9.5, bold=False, ls=0.3, font_key=fk, scale_key=sk))
        self.seg_view.apply_theme(self._theme, font_key=fk, scale_key=sk)
        self.calendar.apply_typography(fk, sk)
        self.refresh_all()
        self.update()

    # ---------- 主题样式 ----------
    def set_theme(self, theme_name: str):
        self._theme_name = str(theme_name or "snow_blue")
        self._theme = get_theme(self._theme_name)
        t = self._theme

        self.card_shell.setStyleSheet(
            f"QFrame#NotesShell {{ background-color: {t['bg']}; border: 1px solid {t['border']}; border-radius: 14px; }}"
        )
        self.header.setStyleSheet(
            f"QWidget#NotesHeader {{ background-color: {t['bg']}; border-bottom: 1px solid {t['border']};"
            f" border-top-left-radius: 14px; border-top-right-radius: 14px; }}"
        )
        self.lbl_head_icon.setPixmap(make_icon("calendar", t["accent"], 19).pixmap(19, 19))
        self.lbl_title.setStyleSheet(f"color: {t['text']}; background: transparent;")
        self.lbl_subtitle.setStyleSheet(f"color: {t['text_muted']}; background: transparent;")
        self.seg_view.apply_theme(t, font_key=self._font_key, scale_key=self._scale_key)
        self._style_header_buttons()

        self.findChild(QWidget, "QuickCaptureWrap").setStyleSheet(f"QWidget#QuickCaptureWrap {{ background: {t['bg']}; }}")
        self.capture_card.setStyleSheet(
            f"QFrame#QuickCaptureCard {{ background-color: {t['card']}; border: 1px solid {t['border']}; border-radius: 12px; }}"
        )
        self.lbl_plus_icon.setPixmap(make_icon("plus", t["accent"], 16).pixmap(16, 16))
        self.ed_quick.setStyleSheet(
            f"QLineEdit {{ background: transparent; border: none; color: {t['text']};"
            f" selection-background-color: {t['accent']}; padding: 2px 0; }}"
        )
        self.btn_quick_add.setStyleSheet(
            f"QPushButton {{ background: {t['accent']}; color: #FFFFFF; border: none; border-radius: 8px; }}"
            f"QPushButton:hover {{ background: {t['accent_hover']}; }}"
            f"QPushButton:disabled {{ background: {t['switch_off']}; color: #FFFFFF; }}"
        )
        self._style_quick_attach_chips()
        self.btn_detail_add.setStyleSheet(
            f"QPushButton {{ background: transparent; color: {t['text_muted']}; border: none; font-size: 8.5pt; padding: 0 4px; }}"
            f"QPushButton:hover {{ color: {t['accent']}; }}"
        )

        scroll_qss = (
            f"QScrollArea {{ background: transparent; border: none; }}"
            f"QScrollBar:vertical {{ width: 6px; background: transparent; }}"
            f"QScrollBar::handle:vertical {{ background: {t['border']}; border-radius: 3px; min-height: 24px; }}"
            f"QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0px; }}"
        )
        self.list_scroll.setStyleSheet(scroll_qss)
        self.day_scroll.setStyleSheet(scroll_qss)

        self.findChild(QWidget, "NotesListPage").setStyleSheet(f"QWidget#NotesListPage {{ background: {t['bg']}; }}")
        self.findChild(QWidget, "NotesCalendarPage").setStyleSheet(f"QWidget#NotesCalendarPage {{ background: {t['bg']}; }}")
        self.list_scroll.viewport().setStyleSheet(f"QWidget#NotesListViewport {{ background: {t['bg']}; }}")
        self.list_host.setStyleSheet(f"QWidget#NotesListHost {{ background: {t['bg']}; }}")

        self.rail.setStyleSheet(
            f"QFrame#NotesSideRail {{ background-color: {t['sidebar']}; border: 1px solid {t['border']}; border-radius: 12px; }}"
        )
        self.lbl_bucket_title.setStyleSheet(f"color: {t['text']}; background: transparent;")
        self.ed_search.setStyleSheet(
            f"QLineEdit {{ background: {t['card']}; color: {t['text']}; border: 1px solid {t['border']};"
            f" border-radius: 14px; padding: 0 11px; font-size: 9pt; }}"
            f"QLineEdit:focus {{ border-color: {t['accent']}; }}"
        )
        soft_link_qss = (
            f"QPushButton {{ background: transparent; color: {t['text_muted']}; border: 1px solid transparent;"
            f" border-radius: 6px; padding: 0 8px; font-size: 8.8pt; }}"
            f"QPushButton:hover {{ color: {t['accent']}; background: {t['card_alt']}; }}"
        )
        self.btn_sort.setStyleSheet(soft_link_qss)
        self.btn_clear_done.setStyleSheet(soft_link_qss)

        self.calendar.apply_theme(t)
        self.day_pane.setStyleSheet(
            f"QFrame#DayAgendaPane {{ background-color: {t['card']}; border: 1px solid {t['border']}; border-radius: 12px; }}"
        )
        self.day_scroll.viewport().setStyleSheet(f"QWidget#DayAgendaViewport {{ background: {t['card']}; }}")
        self.day_host.setStyleSheet(f"QWidget#DayAgendaHost {{ background: {t['card']}; }}")
        self.lbl_day_title.setStyleSheet(f"color: {t['text']}; background: transparent;")
        self.lbl_day_sub.setStyleSheet(f"color: {t['text_muted']}; background: transparent;")
        self.btn_add_on_day.setIcon(make_icon("plus", t["accent"], 14))
        self.btn_add_on_day.setStyleSheet(
            f"QPushButton {{ background: {t['accent_soft']}; color: {t['accent']}; border: 1px solid {t['border']};"
            f" border-radius: 8px; font-size: 9.5pt; font-weight: bold; }}"
            f"QPushButton:hover {{ border-color: {t['accent']}; }}"
        )

        self.footer.setStyleSheet(
            f"QFrame#NotesFooter {{ background-color: {t['card']}; border-top: 1px solid {t['border']};"
            f" border-bottom-left-radius: 14px; border-bottom-right-radius: 14px; }}"
        )
        self.lbl_timer_status.setStyleSheet(f"color: {t['text_muted']}; background: transparent;")
        self.btn_pomo.setStyleSheet(soft_link_qss)
        self.btn_pref_link.setStyleSheet(soft_link_qss)

        self.refresh_all()
        self.update()

    def _style_header_buttons(self):
        t = self._theme
        pin_bg = t["accent_soft"] if self._always_on_top else "transparent"
        pin_fg = t["accent"] if self._always_on_top else t["text_muted"]
        self.btn_pin.setIcon(make_icon("pin", pin_fg, 14))
        self.btn_pin.setStyleSheet(
            f"QPushButton {{ background: {pin_bg}; border: none; border-radius: 7px; }}"
            f"QPushButton:hover {{ background: {t['card_alt']}; }}"
        )
        self.btn_close.setIcon(make_icon("close", t["text_muted"], 14))
        self.btn_close.setStyleSheet(
            f"QPushButton {{ background: transparent; border: none; border-radius: 7px; }}"
            f"QPushButton:hover {{ background: {t['card_alt']}; }}"
        )

    def _style_quick_attach_chips(self):
        t = self._theme
        for action, btn in self._quick_attach_btns:
            active = (
                (action.startswith("rem:") and self._override_remind_expr == action[4:])
                or (action.startswith("rep:") and self._override_repeat == action[4:])
                or (action.startswith("kind:") and self._override_kind == action[5:])
            )
            if active:
                btn.setStyleSheet(
                    f"QPushButton {{ background: {t['accent_soft']}; color: {t['accent']}; border: 1px solid {t['accent']};"
                    f" border-radius: 11px; padding: 0 9px; font-size: 8.5pt; font-weight: bold; }}"
                )
            else:
                btn.setStyleSheet(
                    f"QPushButton {{ background: {t['card_alt']}; color: {t['text_muted']}; border: 1px solid transparent;"
                    f" border-radius: 11px; padding: 0 9px; font-size: 8.5pt; }}"
                    f"QPushButton:hover {{ color: {t['text']}; border-color: {t['border']}; }}"
                )
        self.lbl_preview_chip.setStyleSheet(
            f"background: {t['accent_soft']}; color: {t['accent']}; border-radius: 9px; padding: 2px 8px; font-weight: bold;"
        )

    # ---------- 一行智能速记 ----------
    def _toggle_quick_attach(self, action: str):
        if action.startswith("rem:"):
            val = action[4:]
            self._override_remind_expr = "" if self._override_remind_expr == val else val
        elif action.startswith("rep:"):
            val = action[4:]
            self._override_repeat = "" if self._override_repeat == val else val
        elif action.startswith("kind:"):
            val = action[5:]
            self._override_kind = "" if self._override_kind == val else val
        self._style_quick_attach_chips()
        self._on_quick_text_changed(self.ed_quick.text())
        self.ed_quick.setFocus()

    def _compute_quick_preview(self, raw_text: str) -> dict:
        default_day = self._selected_day if self._view_mode == "calendar" else ""
        parsed = parse_quick_capture(raw_text, default_day=default_day)
        if self._override_kind:
            parsed["kind"] = self._override_kind
        if self._override_remind_expr and not parsed["remind_at"]:
            parsed["remind_at"] = parse_remind_time(self._override_remind_expr)
            if parsed["remind_at"] and parsed["kind"] == "todo":
                parsed["kind"] = "schedule"
        elif self._override_remind_expr:
            parsed["remind_at"] = parse_remind_time(self._override_remind_expr)
        if self._override_repeat:
            parsed["repeat"] = self._override_repeat
            if not parsed["remind_at"]:
                parsed["remind_at"] = parse_remind_time("09:00")
            parsed["kind"] = "schedule"
        return parsed

    def _on_quick_text_changed(self, text: str):
        has_txt = bool(str(text or "").strip())
        self.btn_quick_add.setEnabled(has_txt)
        if not has_txt and not (self._override_remind_expr or self._override_repeat or self._override_kind):
            self.lbl_preview_chip.hide()
            return
        parsed = self._compute_quick_preview(text)
        parts = []
        if parsed["remind_at"]:
            friendly, _ = format_friendly_remind(parsed["remind_at"], parsed["repeat"])
            parts.append(f"⏰ {friendly}")
        if parsed["tag"]:
            parts.append(f"#{parsed['tag']}")
        if parsed["kind"] == "note":
            parts.append("随手便签")
        if parts:
            self.lbl_preview_chip.setText(" · ".join(parts))
            self.lbl_preview_chip.show()
        else:
            self.lbl_preview_chip.hide()

    def _submit_quick_capture(self):
        raw = self.ed_quick.text().strip()
        if not raw:
            return
        parsed = self._compute_quick_preview(raw)
        if not parsed["content"]:
            return
        self.notes.add_note(
            parsed["content"],
            kind=parsed["kind"],
            remind_at=parsed["remind_at"],
            repeat=parsed["repeat"],
            tag=parsed["tag"],
        )
        self.ed_quick.clear()
        self._override_remind_expr = ""
        self._override_repeat = ""
        self._override_kind = ""
        self._style_quick_attach_chips()
        self.lbl_preview_chip.hide()
        self.ed_quick.setFocus()

    # ---------- 视图与数据刷新 ----------
    def _switch_view(self, mode: str):
        self._view_mode = "calendar" if mode == "calendar" else "list"
        self.seg_view.setValue(self._view_mode)
        self.stack.setCurrentIndex(1 if self._view_mode == "calendar" else 0)
        self._on_quick_text_changed(self.ed_quick.text())
        self.refresh_all()

    def _select_bucket(self, bucket: str):
        self._active_bucket = bucket
        self._refresh_rail()
        self._refresh_list_view()

    def _toggle_sort_order(self):
        self._descending = not self._descending
        self.btn_sort.setText("最新在前" if self._descending else "最早在前")
        self._refresh_list_view()

    def _on_calendar_day_changed(self, day_str: str):
        if day_str:
            self._selected_day = day_str
        self._refresh_calendar_view()

    def _clear_layout(self, lay: QVBoxLayout):
        while lay.count():
            it = lay.takeAt(0)
            w = it.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()

    def refresh_all(self):
        self._refresh_header_summary()
        self._refresh_rail()
        self._refresh_list_view()
        self._refresh_calendar_view()
        self._refresh_footer_timer()
        self._on_quick_text_changed(self.ed_quick.text())

    def _refresh_header_summary(self):
        now = datetime.datetime.now()
        date_str = f"{now.month} 月 {now.day} 日 {_WEEKDAY_CN[now.weekday()]}"
        up = self.notes.upcoming_reminders(now=now, limit=1)
        if up:
            nxt = up[0]
            friendly, _ = format_friendly_remind(nxt.get("remind_at", ""), nxt.get("repeat", "once"), now=now)
            self.lbl_subtitle.setText(f"{date_str}  ·  下一项 {friendly} {nxt['content']}")
        else:
            cnt = self.notes.counts_summary(now=now)["pending"]
            tail = f"还有 {cnt} 项未完成" if cnt else "当前轻松清空~"
            self.lbl_subtitle.setText(f"{date_str}  ·  {tail}")

    def _refresh_rail(self):
        self._clear_layout(self.rail_lay)
        t = self._theme
        counts = self.notes.counts_summary()
        sb_text = t.get("sidebar_text", t["text"])
        sb_muted = t.get("sidebar_muted", t["text_muted"])
        sb_active_bg = t.get("sidebar_active_bg", t["accent_soft"])
        sb_hover_bg = t.get("sidebar_hover_bg", t["card_alt"])
        sb_active_text = t.get("sidebar_active_text", t["accent"])

        def _add_rail_item(key: str, icon_name: str, label: str, num: int):
            active = self._active_bucket == key
            btn = QPushButton(self.rail)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setFixedHeight(34)
            hl = QHBoxLayout(btn)
            hl.setContentsMargins(9, 0, 9, 0)
            hl.setSpacing(8)
            ic = QLabel(btn)
            ic.setPixmap(make_icon(icon_name, sb_active_text if active else sb_muted, 14).pixmap(14, 14))
            ic.setStyleSheet("background: transparent;")
            lbl = QLabel(label, btn)
            lbl.setFont(make_ui_font(10.0, bold=active, ls=0.35, font_key=self._font_key, scale_key=self._scale_key))
            lbl.setStyleSheet(f"color: {sb_active_text if active else sb_text}; background: transparent;")
            cnt_lbl = QLabel(str(num) if num > 0 else "", btn)
            cnt_lbl.setFont(make_ui_font(9.0, bold=False, ls=0.25, font_key=self._font_key, scale_key=self._scale_key))
            cnt_lbl.setStyleSheet(f"color: {sb_active_text if active else sb_muted}; background: transparent;")
            hl.addWidget(ic)
            hl.addWidget(lbl, 1)
            hl.addWidget(cnt_lbl)
            if active:
                btn.setStyleSheet(
                    f"QPushButton {{ background: {sb_active_bg}; border: none; border-radius: 8px; }}"
                )
            else:
                btn.setStyleSheet(
                    f"QPushButton {{ background: transparent; border: none; border-radius: 8px; }}"
                    f"QPushButton:hover {{ background: {sb_hover_bg}; }}"
                )
            btn.clicked.connect(lambda _=False, k=key: self._select_bucket(k))
            self.rail_lay.addWidget(btn)

        _add_rail_item("pending", "bookmark", "全部未完成", counts["pending"])
        _add_rail_item("today", "calendar", "今日日程", counts["today"])
        _add_rail_item("scheduled", "bell", "定时提醒", counts["scheduled"])
        _add_rail_item("note", "edit", "随手便签", counts["note"])
        _add_rail_item("done", "check", "已完成", counts["done"])

        tags_map: dict[str, int] = counts["tags"]
        if tags_map:
            div = QFrame(self.rail)
            div.setFixedHeight(1)
            div.setStyleSheet(f"background: {t['border']}; border: none; margin: 4px 6px;")
            self.rail_lay.addWidget(div)

            lbl_t = QLabel("标签", self.rail)
            lbl_t.setFont(make_ui_font(9.0, bold=True, ls=0.35, font_key=self._font_key, scale_key=self._scale_key))
            lbl_t.setStyleSheet(f"color: {sb_muted}; padding: 2px 8px; background: transparent;")
            self.rail_lay.addWidget(lbl_t)

            for tg, tg_cnt in sorted(tags_map.items(), key=lambda kv: (-kv[1], kv[0]))[:8]:
                _add_rail_item(f"tag:{tg}", "star", f"#{tg}", tg_cnt)

        self.rail_lay.addStretch(1)
        self.btn_clear_done.setVisible(counts["done"] > 0)

    def _refresh_list_view(self):
        self._clear_layout(self.list_lay)
        q = self.ed_search.text().strip()
        today_s = datetime.date.today().strftime("%Y-%m-%d")

        bucket_titles = {
            "pending": "全部未完成",
            "today": "今日日程",
            "scheduled": "定时提醒",
            "note": "随手便签",
            "done": "已完成",
        }
        if self._active_bucket.startswith("tag:"):
            tg_name = self._active_bucket[4:]
            self.lbl_bucket_title.setText(f"#{tg_name}")
            items = self.notes.list_notes(include_done=False, descending=self._descending, query=q, tag=tg_name)
        elif self._active_bucket == "today":
            self.lbl_bucket_title.setText("今日日程")
            items = self.notes.list_notes(include_done=False, descending=self._descending, query=q, day=today_s)
        elif self._active_bucket == "scheduled":
            self.lbl_bucket_title.setText("定时提醒")
            items = self.notes.list_notes(include_done=False, descending=self._descending, query=q, scheduled_only=True)
        elif self._active_bucket == "note":
            self.lbl_bucket_title.setText("随手便签")
            items = self.notes.list_notes(include_done=False, descending=self._descending, query=q, kind="note")
        elif self._active_bucket == "done":
            self.lbl_bucket_title.setText("已完成")
            items = self.notes.list_notes(descending=self._descending, query=q, done_only=True)
        else:
            self.lbl_bucket_title.setText(bucket_titles.get(self._active_bucket, "全部未完成"))
            items = self.notes.list_notes(include_done=False, descending=self._descending, query=q)

        t = self._theme
        if not items:
            empty = QLabel(
                "没有找到匹配的记录。" if q else "这里空空的，在上方敲一行字就能立刻记下来~",
                self.list_host,
            )
            empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
            empty.setStyleSheet(f"color: {t['text_muted']}; padding: 48px 16px; background: transparent;")
            self.list_lay.addWidget(empty)
            self.list_lay.addStretch(1)
            return

        for it in items[:80]:
            card = NoteItemCard(it, t, parent=self.list_host)
            card.toggled.connect(self._on_toggle)
            card.pinned_toggled.connect(self._on_pin)
            card.snooze_requested.connect(self._on_snooze)
            card.reschedule_requested.connect(self._on_reschedule)
            card.edit_requested.connect(self._open_edit_dialog)
            card.delete_requested.connect(self._on_delete)
            self.list_lay.addWidget(card)
        self.list_lay.addStretch(1)
        self.list_lay.activate()
        self.list_host.adjustSize()

    def _refresh_calendar_view(self):
        yr, mo = self.calendar.current_year_month()
        self.calendar.set_marker_dates(self.notes.dates_with_items(yr, mo))
        day_s = self._selected_day or datetime.date.today().strftime("%Y-%m-%d")
        try:
            d = datetime.date.fromisoformat(day_s)
            self.lbl_day_title.setText(f"{d.month} 月 {d.day} 日")
            wd_txt = _WEEKDAY_CN[d.weekday()]
        except ValueError:
            self.lbl_day_title.setText(day_s)
            wd_txt = ""

        items = self.notes.list_notes(include_done=True, descending=False, day=day_s)
        # 当日按提醒时刻升序排列，无时刻排在后
        items.sort(key=lambda x: (bool(x.get("done")), x.get("remind_at") or "9999-99-99 99:99"))
        self.lbl_day_sub.setText(f"{wd_txt} · {len(items)} 项安排")

        self._clear_layout(self.day_lay)
        t = self._theme
        if not items:
            empty = QLabel("这一天还没有安排。\n可以在上方直接输入，或点下方按钮新建。", self.day_host)
            empty.setAlignment(Qt.AlignmentFlag.AlignLeft)
            empty.setWordWrap(True)
            empty.setStyleSheet(f"color: {t['text_muted']}; padding: 18px 2px; line-height: 1.6; background: transparent;")
            self.day_lay.addWidget(empty)
            self.day_lay.addStretch(1)
            return

        for it in items:
            ev = QFrame(self.day_host)
            ev.setObjectName("AgendaEventCard")
            ev.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            ev.setStyleSheet(
                f"QFrame#AgendaEventCard {{ background: {t['bg']}; border: 1px solid {t['border']}; border-radius: 10px; }}"
            )
            el = QVBoxLayout(ev)
            el.setContentsMargins(12, 10, 12, 9)
            el.setSpacing(6)

            top_r = QHBoxLayout()
            rem_s = str(it.get("remind_at") or "").strip()
            tm_txt = rem_s.split(" ")[-1] if " " in rem_s else "全天"
            lbl_tm = QLabel(tm_txt, ev)
            lbl_tm.setFont(QFont("Segoe UI", 12, QFont.Weight.Bold))
            lbl_tm.setStyleSheet(f"color: {t['accent']}; background: transparent;")

            done = bool(it.get("done"))
            pill_txt = "已完成" if done else format_repeat_label(str(it.get("repeat") or "once"))
            lbl_pill = QLabel(pill_txt, ev)
            lbl_pill.setFont(make_ui_font(8.8, bold=False, ls=0.25, font_key=self._font_key, scale_key=self._scale_key))
            p_bg = t["card_alt"] if done else t["accent_soft"]
            p_fg = t["text_muted"] if done else t["accent"]
            lbl_pill.setStyleSheet(f"background: {p_bg}; color: {p_fg}; border-radius: 9px; padding: 2px 8px;")
            top_r.addWidget(lbl_tm)
            top_r.addStretch(1)
            top_r.addWidget(lbl_pill)
            el.addLayout(top_r)

            title = QLabel(str(it.get("content", "")), ev)
            title.setWordWrap(True)
            title.setFont(make_ui_font(10.4, bold=False, ls=0.3, font_key=self._font_key, scale_key=self._scale_key))
            if done:
                title.setStyleSheet(f"color: {t['text_muted']}; text-decoration: line-through; background: transparent;")
            else:
                title.setStyleSheet(f"color: {t['text']}; background: transparent;")
            el.addWidget(title)

            act_r = QHBoxLayout()
            act_r.setSpacing(10)
            nid = str(it.get("id", ""))
            link_qss = (
                f"QPushButton {{ background: transparent; border: none; color: {t['accent']}; font-size: 8.8pt; padding: 0; }}"
                f"QPushButton:hover {{ text-decoration: underline; }}"
            )
            warn_qss = (
                f"QPushButton {{ background: transparent; border: none; color: {t['danger']}; font-size: 8.8pt; padding: 0; }}"
                f"QPushButton:hover {{ text-decoration: underline; }}"
            )

            b_done = QPushButton("恢复" if done else "完成", ev)
            b_done.setFixedHeight(20)
            b_done.setCursor(Qt.CursorShape.PointingHandCursor)
            b_done.setStyleSheet(link_qss)
            b_done.clicked.connect(lambda _=False, i=nid: self._on_toggle(i))
            act_r.addWidget(b_done)

            if rem_s and not done:
                b_snz = QPushButton("推迟10分", ev)
                b_snz.setFixedHeight(20)
                b_snz.setCursor(Qt.CursorShape.PointingHandCursor)
                b_snz.setStyleSheet(link_qss)
                b_snz.clicked.connect(lambda _=False, i=nid: self._on_snooze(i, 10))
                act_r.addWidget(b_snz)

            b_edit = QPushButton("编辑", ev)
            b_edit.setFixedHeight(20)
            b_edit.setCursor(Qt.CursorShape.PointingHandCursor)
            b_edit.setStyleSheet(link_qss)
            b_edit.clicked.connect(lambda _=False, row=dict(it): self._open_edit_dialog(row))
            act_r.addWidget(b_edit)

            b_del = QPushButton("删除", ev)
            b_del.setFixedHeight(20)
            b_del.setCursor(Qt.CursorShape.PointingHandCursor)
            b_del.setStyleSheet(warn_qss)
            b_del.clicked.connect(lambda _=False, i=nid: self._on_delete(i))
            act_r.addWidget(b_del)
            act_r.addStretch(1)
            el.addLayout(act_r)

            self.day_lay.addWidget(ev)
        self.day_lay.addStretch(1)
        self.day_lay.activate()
        self.day_host.adjustSize()

    def _refresh_footer_timer(self):
        if self.timers is None:
            self.lbl_timer_status.setText("专注计时随时待命")
            self.btn_pomo.setText("打开计时器")
            return
        items = self.timers.list_timers()
        if items:
            cur = items[0]
            m, s = divmod(int(cur.get("left", 0)), 60)
            paused_tag = " (已暂停)" if cur.get("paused") else ""
            self.lbl_timer_status.setText(f"⏱ {cur.get('label', '专注')} {m:02d}:{s:02d}{paused_tag}")
            self.btn_pomo.setText("展开计时器")
        else:
            self.lbl_timer_status.setText("专注计时空闲中")
            self.btn_pomo.setText("打开计时器")

    def _on_pomo_clicked(self):
        self.open_timer_requested.emit()

    # ---------- CRUD 交互 ----------
    def _on_toggle(self, nid: str):
        self.notes.toggle_note(nid)

    def _on_pin(self, nid: str):
        self.notes.toggle_pin(nid)

    def _on_snooze(self, nid: str, mins: int):
        self.notes.snooze_note(nid, minutes=mins)

    def _on_reschedule(self, nid: str, expr: str):
        self.notes.set_reminder(nid, expr)

    def _on_delete(self, nid: str):
        self.notes.delete_note(nid)

    def _clear_done(self):
        self.notes.clear_done()

    def _open_new_dialog(self):
        default_day = self._selected_day if self._view_mode == "calendar" else ""
        dlg = NoteEditDialog(item=None, theme_name=self._theme_name, default_day=default_day, parent=self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            data = dlg.result_payload()
            if data.get("content"):
                self.notes.add_note(
                    data["content"],
                    kind=data["kind"],
                    remind_at=data["remind_at"],
                    repeat=data["repeat"],
                    tag=data["tag"],
                    pinned=data["pinned"],
                )

    def _open_edit_dialog(self, item: dict):
        dlg = NoteEditDialog(item=item, theme_name=self._theme_name, parent=self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            if dlg.was_deleted:
                self.notes.delete_note(item["id"])
                return
            data = dlg.result_payload()
            if data.get("content"):
                self.notes.update_note(
                    item["id"],
                    content=data["content"],
                    kind=data["kind"],
                    remind_at=data["remind_at"],
                    repeat=data["repeat"],
                    tag=data["tag"],
                    pinned=data["pinned"],
                )

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        t = self._theme
        path = QPainterPath()
        path.addRoundedRect(4, 4, self.width() - 8, self.height() - 8, 15, 15)
        p.setPen(QPen(QColor(t["border"]), 1.0))
        p.setBrush(QColor(t["bg"]))
        p.drawPath(path)
