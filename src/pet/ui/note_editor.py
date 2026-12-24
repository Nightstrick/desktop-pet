"""极简记事视觉组件：舒展自适应月历、悬停操作双行便签卡片与日程编辑弹窗。"""
import datetime
from typing import Optional

from PySide6.QtCore import QDate, QPoint, Qt, QTime, Signal
from PySide6.QtGui import QColor, QFont, QKeySequence, QPainter, QPainterPath, QPen, QShortcut
from PySide6.QtWidgets import (
    QDateEdit,
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QPushButton,
    QSizePolicy,
    QSpinBox,
    QTimeEdit,
    QVBoxLayout,
    QWidget,
)

from pet.services.notes_service import format_repeat_label, normalize_repeat, parse_remind_time
from pet.ui.icons import make_icon
from pet.ui.theme import SegmentedControl, ToggleSwitch, build_dialog_qss, build_menu_qss, get_theme, make_ui_font


_WEEKDAY_CN = ("星期一", "星期二", "星期三", "星期四", "星期五", "星期六", "星期日")


def format_friendly_remind(remind_at: str, repeat: str = "once", now: Optional[datetime.datetime] = None) -> tuple[str, bool]:
    """将 'YYYY-MM-DD HH:MM' 转成简洁友好的展示文案，并返回是否已过期。"""
    s = str(remind_at or "").strip()
    if not s:
        return "", False
    try:
        dt = datetime.datetime.strptime(s, "%Y-%m-%d %H:%M")
    except ValueError:
        return s, False

    ref = now or datetime.datetime.now()
    hhmm = dt.strftime("%H:%M")
    overdue = dt < ref
    rep = normalize_repeat(repeat)
    if rep == "daily":
        return f"每天 {hhmm}", overdue
    if rep == "weekdays":
        return f"工作日 {hhmm}", overdue
    if rep == "weekends":
        return f"周末 {hhmm}", overdue
    if rep == "weekly":
        return f"每{_WEEKDAY_CN[dt.weekday()].replace('星期', '周')} {hhmm}", overdue
    if rep == "biweekly":
        return f"每两周 {_WEEKDAY_CN[dt.weekday()].replace('星期', '周')} {hhmm}", overdue
    if rep == "monthly":
        return f"每月 {dt.day}日 {hhmm}", overdue
    if rep == "yearly":
        return f"每年 {dt.month:02d}-{dt.day:02d} {hhmm}", overdue
    if rep.startswith("every:"):
        return f"{format_repeat_label(rep)} {hhmm}", overdue

    delta_days = (dt.date() - ref.date()).days
    if delta_days == 0:
        return f"今天 {hhmm}", overdue
    if delta_days == 1:
        return f"明天 {hhmm}", overdue
    if delta_days == 2:
        return f"后天 {hhmm}", overdue
    if delta_days == -1:
        return f"昨天 {hhmm}", True
    return dt.strftime("%m-%d %H:%M"), overdue


class _DayCellButton(QPushButton):
    """月历单日按钮：自适应舒展尺寸、今天细框、选中高亮与提醒小圆点。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.day_key: str = ""
        self._has_dot: bool = False
        self._dot_color = QColor("#4F6DF5")
        self.setMinimumSize(34, 36)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFont(make_ui_font(9.8, bold=False, ls=0.25))

    def set_dot(self, has_dot: bool, color: str):
        self._has_dot = bool(has_dot)
        self._dot_color = QColor(color)
        self.update()

    def paintEvent(self, event):
        super().paintEvent(event)
        if self._has_dot:
            p = QPainter(self)
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(self._dot_color)
            p.drawEllipse(self.width() // 2 - 2, self.height() - 6, 4, 4)


class MiniCalendarWidget(QFrame):
    """舒展极简月历面板（借鉴 neri-carriage-lite 月历网格）：切月、今日定位与提醒圆点。"""

    date_selected = Signal(str)

    def __init__(self, theme: Optional[dict] = None, allow_clear: bool = True, parent=None):
        super().__init__(parent)
        self.setObjectName("MiniCalendar")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self._theme = theme or get_theme("snow_blue")
        self._allow_clear = bool(allow_clear)
        today = datetime.date.today()
        self._view_year = today.year
        self._view_month = today.month
        self._selected_day: str = "" if allow_clear else today.strftime("%Y-%m-%d")
        self._marker_days: set[str] = set()

        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(10)

        hdr = QHBoxLayout()
        hdr.setSpacing(6)
        self.lbl_month = QLabel("", self)
        self.lbl_month.setFont(make_ui_font(12.2, bold=True, ls=0.45))

        self.btn_prev = QPushButton("‹", self)
        self.btn_today = QPushButton("今", self)
        self.btn_next = QPushButton("›", self)
        self.btn_all = QPushButton("全部", self)
        for b in (self.btn_prev, self.btn_today, self.btn_next):
            b.setFixedSize(26, 26)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_all.setFixedHeight(26)
        self.btn_all.setCursor(Qt.CursorShape.PointingHandCursor)
        if not self._allow_clear:
            self.btn_all.hide()

        self.btn_prev.clicked.connect(lambda: self._shift_month(-1))
        self.btn_next.clicked.connect(lambda: self._shift_month(1))
        self.btn_today.clicked.connect(self._go_today)
        self.btn_all.clicked.connect(lambda: self.select_day(""))

        hdr.addWidget(self.lbl_month, 1)
        hdr.addWidget(self.btn_prev)
        hdr.addWidget(self.btn_today)
        hdr.addWidget(self.btn_next)
        hdr.addWidget(self.btn_all)
        lay.addLayout(hdr)

        grid = QGridLayout()
        grid.setContentsMargins(0, 2, 0, 0)
        grid.setHorizontalSpacing(4)
        grid.setVerticalSpacing(4)

        self._week_labels: list[QLabel] = []
        for col_i, w_name in enumerate(("一", "二", "三", "四", "五", "六", "日")):
            wl = QLabel(w_name, self)
            wl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            wl.setFont(make_ui_font(9.0, bold=False, ls=0.25))
            wl.setFixedHeight(22)
            grid.addWidget(wl, 0, col_i)
            self._week_labels.append(wl)

        self._day_buttons: list[_DayCellButton] = []
        for idx in range(42):
            btn = _DayCellButton(self)
            btn.clicked.connect(lambda _=False, b=btn: self._on_day_clicked(b.day_key))
            grid.addWidget(btn, 1 + idx // 7, idx % 7)
            self._day_buttons.append(btn)

        lay.addLayout(grid, 1)
        self._render_grid()

    def current_year_month(self) -> tuple[int, int]:
        return self._view_year, self._view_month

    def selected_day(self) -> str:
        return self._selected_day

    def set_marker_dates(self, days: set[str]):
        self._marker_days = set(days or ())
        self._render_grid()

    def select_day(self, day_str: str):
        val = str(day_str or "").strip()
        if self._allow_clear and val and val == self._selected_day:
            val = ""
        self._selected_day = val
        if val:
            try:
                d = datetime.date.fromisoformat(val)
                self._view_year, self._view_month = d.year, d.month
            except ValueError:
                pass
        self._render_grid()
        self.date_selected.emit(self._selected_day)

    def _shift_month(self, delta: int):
        m = self._view_month + delta
        y = self._view_year
        while m < 1:
            m += 12
            y -= 1
        while m > 12:
            m -= 12
            y += 1
        self._view_year, self._view_month = y, m
        self._render_grid()
        self.date_selected.emit(self._selected_day)

    def _go_today(self):
        today = datetime.date.today()
        self._view_year, self._view_month = today.year, today.month
        self._selected_day = today.strftime("%Y-%m-%d")
        self._render_grid()
        self.date_selected.emit(self._selected_day)

    def _on_day_clicked(self, day_str: str):
        if not day_str:
            return
        self.select_day(day_str)

    def apply_theme(self, theme: dict):
        self._theme = theme
        self._render_grid()

    def apply_typography(self, font_key: str = "noto_sans", scale_key: str = "normal"):
        self.lbl_month.setFont(make_ui_font(12.2, bold=True, ls=0.45, font_key=font_key, scale_key=scale_key))
        for wl in self._week_labels:
            wl.setFont(make_ui_font(9.0, bold=False, ls=0.25, font_key=font_key, scale_key=scale_key))
        for btn in self._day_buttons:
            btn.setFont(make_ui_font(9.8, bold=False, ls=0.25, font_key=font_key, scale_key=scale_key))
        self.update()

    def _render_grid(self):
        t = self._theme
        self.setStyleSheet(
            f"QFrame#MiniCalendar {{ background-color: {t['card']}; border: 1px solid {t['border']}; border-radius: 12px; }}"
        )
        self.lbl_month.setText(f"{self._view_year} 年 {self._view_month} 月")
        self.lbl_month.setStyleSheet(f"color: {t['text']}; background: transparent;")

        nav_qss = (
            f"QPushButton {{ background: {t['card_alt']}; color: {t['text']}; border: 1px solid {t['border']};"
            f" border-radius: 13px; font-size: 9pt; padding: 0 5px; }}"
            f"QPushButton:hover {{ border-color: {t['accent']}; color: {t['accent']}; }}"
        )
        for b in (self.btn_prev, self.btn_today, self.btn_next):
            b.setStyleSheet(nav_qss)
        if self._allow_clear:
            if not self._selected_day:
                self.btn_all.setStyleSheet(
                    f"QPushButton {{ background: {t['accent_soft']}; color: {t['accent']}; border: 1px solid {t['accent']};"
                    f" border-radius: 13px; font-size: 8.5pt; font-weight: bold; padding: 0 9px; }}"
                )
            else:
                self.btn_all.setStyleSheet(nav_qss)

        for wl in self._week_labels:
            wl.setStyleSheet(f"color: {t['text_muted']}; background: transparent;")

        today_str = datetime.date.today().strftime("%Y-%m-%d")
        first_day = datetime.date(self._view_year, self._view_month, 1)
        offset = first_day.weekday()
        start_day = first_day - datetime.timedelta(days=offset)

        for idx, btn in enumerate(self._day_buttons):
            cur = start_day + datetime.timedelta(days=idx)
            k = cur.strftime("%Y-%m-%d")
            in_month = cur.month == self._view_month
            is_today = k == today_str
            is_selected = k == self._selected_day
            has_dot = k in self._marker_days

            btn.day_key = k
            btn.setText(str(cur.day))
            if is_selected:
                btn.setStyleSheet(
                    f"QPushButton {{ background: {t['accent']}; color: #FFFFFF; border: none; border-radius: 8px; font-weight: bold; }}"
                )
                btn.set_dot(has_dot, "#FFFFFF")
            elif is_today:
                btn.setStyleSheet(
                    f"QPushButton {{ background: {t['accent_soft']}; color: {t['accent']}; border: 1px solid {t['accent']}; border-radius: 8px; font-weight: bold; }}"
                )
                btn.set_dot(has_dot, t["accent"])
            elif in_month:
                btn.setStyleSheet(
                    f"QPushButton {{ background: transparent; color: {t['text']}; border: none; border-radius: 8px; }}"
                    f"QPushButton:hover {{ background: {t['card_alt']}; }}"
                )
                btn.set_dot(has_dot, t["accent"])
            else:
                btn.setStyleSheet(
                    f"QPushButton {{ background: transparent; color: {t['text_muted']}; border: none; border-radius: 8px; }}"
                    f"QPushButton:hover {{ background: {t['card_alt']}; }}"
                )
                btn.set_dot(has_dot, t["text_muted"])


class NoteItemCard(QFrame):
    """极简双行记事卡片：左勾选、中双行清晰层级、右悬停操作条 + 双击编辑 + 右键菜单。"""

    toggled = Signal(str)
    pinned_toggled = Signal(str)
    snooze_requested = Signal(str, int)
    reschedule_requested = Signal(str, str)
    edit_requested = Signal(dict)
    delete_requested = Signal(str)

    def __init__(self, item: dict, theme: dict, parent=None):
        super().__init__(parent)
        self.item = dict(item)
        self._theme = theme
        self._hovered = False
        self.setObjectName("NoteItemCard")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

        done = bool(self.item.get("done"))
        pinned = bool(self.item.get("pinned"))
        nid = str(self.item.get("id", ""))
        rem_str = str(self.item.get("remind_at") or "").strip()

        root = QHBoxLayout(self)
        root.setContentsMargins(12, 10, 10, 10)
        root.setSpacing(10)

        self.btn_chk = QPushButton("", self)
        self.btn_chk.setFixedSize(22, 22)
        self.btn_chk.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_chk.setToolTip("标记完成 / 恢复未完成")
        self.btn_chk.setStyleSheet("QPushButton { border: none; background: transparent; }")
        self.btn_chk.setIcon(make_icon("check" if done else "circle", theme["success"] if done else theme["text_muted"], 16))
        self.btn_chk.clicked.connect(lambda: self.toggled.emit(nid))
        root.addWidget(self.btn_chk, 0, Qt.AlignmentFlag.AlignTop)

        center = QVBoxLayout()
        center.setContentsMargins(0, 0, 0, 0)
        center.setSpacing(4)

        title_row = QHBoxLayout()
        title_row.setContentsMargins(0, 0, 0, 0)
        title_row.setSpacing(5)
        if pinned:
            pin_ic = QLabel(self)
            pin_ic.setPixmap(make_icon("star", theme["warn_border"], 12).pixmap(12, 12))
            pin_ic.setStyleSheet("background: transparent;")
            title_row.addWidget(pin_ic, 0, Qt.AlignmentFlag.AlignVCenter)

        self.lbl_title = QLabel(str(self.item.get("content", "")), self)
        self.lbl_title.setWordWrap(True)
        self.lbl_title.setFont(make_ui_font(10.5, bold=False, ls=0.3))
        if done:
            self.lbl_title.setStyleSheet(f"color: {theme['text_muted']}; text-decoration: line-through; background: transparent;")
        else:
            self.lbl_title.setStyleSheet(f"color: {theme['text']}; background: transparent;")
        title_row.addWidget(self.lbl_title, 1)
        center.addLayout(title_row)

        # 第 2 行：克制展示有价值的微胶囊（提醒 / 标签 / 随手便签）
        meta_row = QHBoxLayout()
        meta_row.setContentsMargins(0, 0, 0, 0)
        meta_row.setSpacing(6)
        has_meta = False

        if rem_str:
            friendly, overdue = format_friendly_remind(rem_str, str(self.item.get("repeat") or "once"))
            if done or (self.item.get("reminded") and str(self.item.get("repeat") or "once") == "once"):
                r_bg, r_fg = theme["card_alt"], theme["text_muted"]
                r_txt = f"⏰ {friendly} · 已提醒" if not done else f"⏰ {friendly}"
            elif overdue:
                r_bg, r_fg = theme["warn_soft"], theme["warn_text"]
                r_txt = f"⏰ {friendly}"
            else:
                r_bg, r_fg = theme["accent_soft"], theme["accent"]
                r_txt = f"⏰ {friendly}"
            lbl_rem = QLabel(r_txt, self)
            lbl_rem.setFont(make_ui_font(9.0, bold=False, ls=0.25))
            lbl_rem.setStyleSheet(
                f"background: {r_bg}; color: {r_fg}; border-radius: 5px; padding: 1px 6px;"
            )
            meta_row.addWidget(lbl_rem)
            has_meta = True

        tag_s = str(self.item.get("tag") or "").strip()
        if tag_s:
            lbl_tag = QLabel(f"#{tag_s}", self)
            lbl_tag.setFont(make_ui_font(9.0, bold=False, ls=0.25))
            lbl_tag.setStyleSheet(
                f"background: {theme['card_alt']}; color: {theme['text_muted']}; border-radius: 5px; padding: 1px 6px;"
            )
            meta_row.addWidget(lbl_tag)
            has_meta = True

        if (self.item.get("kind") or "todo") == "note":
            lbl_kind = QLabel("便签", self)
            lbl_kind.setFont(make_ui_font(9.0, bold=False, ls=0.25))
            lbl_kind.setStyleSheet(
                f"background: {theme['card_alt']}; color: {theme['text_muted']}; border-radius: 5px; padding: 1px 6px;"
            )
            meta_row.addWidget(lbl_kind)
            has_meta = True

        if not has_meta and self.item.get("created_at"):
            lbl_dt = QLabel(str(self.item.get("created_at", "")), self)
            lbl_dt.setFont(make_ui_font(8.8, bold=False, ls=0.2))
            lbl_dt.setStyleSheet(f"color: {theme['text_muted']}; background: transparent;")
            meta_row.addWidget(lbl_dt)
            has_meta = True

        if has_meta:
            meta_row.addStretch(1)
            center.addLayout(meta_row)

        root.addLayout(center, 1)

        # 右侧悬停操作条（平时隐藏，悬停显现，视觉安静清爽）
        self.action_host = QWidget(self)
        self.action_host.setStyleSheet("background: transparent;")
        al = QHBoxLayout(self.action_host)
        al.setContentsMargins(0, 0, 0, 0)
        al.setSpacing(2)

        act_qss = (
            f"QPushButton {{ background: transparent; border: none; border-radius: 6px; }}"
            f"QPushButton:hover {{ background: {theme['card_alt']}; }}"
        )

        self.btn_pin = QPushButton("", self.action_host)
        self.btn_pin.setFixedSize(24, 24)
        self.btn_pin.setToolTip("取消置顶" if pinned else "置顶")
        self.btn_pin.setIcon(make_icon("star", theme["warn_border"] if pinned else theme["text_muted"], 13))
        self.btn_pin.setStyleSheet(act_qss)
        self.btn_pin.clicked.connect(lambda: self.pinned_toggled.emit(nid))
        al.addWidget(self.btn_pin)

        if rem_str and not done:
            self.btn_snooze = QPushButton("", self.action_host)
            self.btn_snooze.setFixedSize(24, 24)
            self.btn_snooze.setToolTip("推迟 10 分钟")
            self.btn_snooze.setIcon(make_icon("bell", theme["accent"], 13))
            self.btn_snooze.setStyleSheet(act_qss)
            self.btn_snooze.clicked.connect(lambda: self.snooze_requested.emit(nid, 10))
            al.addWidget(self.btn_snooze)

        self.btn_edit = QPushButton("", self.action_host)
        self.btn_edit.setFixedSize(24, 24)
        self.btn_edit.setToolTip("编辑（也可双击卡片）")
        self.btn_edit.setIcon(make_icon("edit", theme["text_muted"], 13))
        self.btn_edit.setStyleSheet(act_qss)
        self.btn_edit.clicked.connect(lambda: self.edit_requested.emit(dict(self.item)))
        al.addWidget(self.btn_edit)

        self.btn_del = QPushButton("", self.action_host)
        self.btn_del.setFixedSize(24, 24)
        self.btn_del.setToolTip("删除")
        self.btn_del.setIcon(make_icon("trash", theme["text_muted"], 13))
        self.btn_del.setStyleSheet(act_qss)
        self.btn_del.clicked.connect(lambda: self.delete_requested.emit(nid))
        al.addWidget(self.btn_del)

        self.action_host.hide()
        root.addWidget(self.action_host, 0, Qt.AlignmentFlag.AlignTop)

        self._apply_card_style(False)

    def _apply_card_style(self, hovered: bool):
        t = self._theme
        if hovered:
            self.setStyleSheet(
                f"QFrame#NoteItemCard {{ background: {t['card']}; border: 1px solid {t['accent']}; border-radius: 10px; }}"
            )
        else:
            self.setStyleSheet(
                f"QFrame#NoteItemCard {{ background: {t['card']}; border: 1px solid {t['border']}; border-radius: 10px; }}"
            )

    def enterEvent(self, event):
        self._hovered = True
        self.action_host.show()
        self._apply_card_style(True)
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._hovered = False
        self.action_host.hide()
        self._apply_card_style(False)
        super().leaveEvent(event)

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.edit_requested.emit(dict(self.item))
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def contextMenuEvent(self, event):
        nid = str(self.item.get("id", ""))
        done = bool(self.item.get("done"))
        pinned = bool(self.item.get("pinned"))
        menu = QMenu(self)
        menu.setStyleSheet(build_menu_qss(self._theme))

        act_done = menu.addAction("恢复未完成" if done else "标记完成")
        act_done.triggered.connect(lambda: self.toggled.emit(nid))

        act_edit = menu.addAction("编辑详情…")
        act_edit.triggered.connect(lambda: self.edit_requested.emit(dict(self.item)))

        act_pin = menu.addAction("取消置顶" if pinned else "置顶显示")
        act_pin.triggered.connect(lambda: self.pinned_toggled.emit(nid))

        menu.addSeparator()
        act_s10 = menu.addAction("推迟 10 分钟提醒")
        act_s10.triggered.connect(lambda: self.snooze_requested.emit(nid, 10))
        act_s60 = menu.addAction("推迟 1 小时提醒")
        act_s60.triggered.connect(lambda: self.snooze_requested.emit(nid, 60))
        act_tmr = menu.addAction("改到明天 09:00")
        act_tmr.triggered.connect(lambda: self.reschedule_requested.emit(nid, "明天 09:00"))

        menu.addSeparator()
        act_del = menu.addAction("删除")
        act_del.triggered.connect(lambda: self.delete_requested.emit(nid))

        menu.exec(event.globalPos())
        event.accept()


class _DialogDragHeader(QWidget):
    """无边框弹窗顶部拖动句柄。"""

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


class NoteEditDialog(QDialog):
    """无边框圆角日程/便签编辑卡片：分段胶囊、可视化日期时间选择、快捷芯片与一键删除。"""

    def __init__(self, item: Optional[dict] = None, theme_name: str = "snow_blue", default_day: str = "", parent=None):
        super().__init__(parent)
        self._item = dict(item or {})
        self._theme_name = str(theme_name or "snow_blue")
        self._theme = get_theme(self._theme_name)
        self._is_edit = bool(self._item.get("id"))
        self.was_deleted = False

        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.Dialog)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setModal(True)
        self.setMinimumWidth(452)

        t = self._theme

        outer = QVBoxLayout(self)
        outer.setContentsMargins(6, 6, 6, 6)
        outer.setSpacing(0)

        self.shell = QFrame(self)
        self.shell.setObjectName("NoteEditShell")
        self.shell.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        root = QVBoxLayout(self.shell)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # 1. 清爽无边框顶栏（彻底告别黑色系统标题栏）
        hdr = _DialogDragHeader(self.shell)
        hdr.setObjectName("NoteEditHeader")
        hdr.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        hdr.setFixedHeight(50)
        hl = QHBoxLayout(hdr)
        hl.setContentsMargins(18, 10, 12, 10)
        hl.setSpacing(8)

        ic_lbl = QLabel(hdr)
        ic_lbl.setPixmap(make_icon("edit" if self._is_edit else "calendar", t["accent"], 17).pixmap(17, 17))
        ic_lbl.setStyleSheet("background: transparent;")
        lbl_title = QLabel("编辑日程与便签" if self._is_edit else "新建日程与便签", hdr)
        lbl_title.setFont(QFont("Microsoft YaHei", 11.5, QFont.Weight.Bold))
        lbl_title.setStyleSheet(f"color: {t['text']}; background: transparent;")

        btn_x = QPushButton("", hdr)
        btn_x.setFixedSize(26, 26)
        btn_x.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_x.setToolTip("关闭 (Esc)")
        btn_x.setIcon(make_icon("close", t["text_muted"], 13))
        btn_x.setStyleSheet(
            f"QPushButton {{ background: transparent; border: none; border-radius: 7px; }}"
            f"QPushButton:hover {{ background: {t['card_alt']}; }}"
        )
        btn_x.clicked.connect(self.reject)

        hl.addWidget(ic_lbl)
        hl.addWidget(lbl_title, 1)
        hl.addWidget(btn_x)
        root.addWidget(hdr)

        # 2. 主体分组卡片内容
        body = QWidget(self.shell)
        body.setObjectName("NoteEditBody")
        body.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        bl = QVBoxLayout(body)
        bl.setContentsMargins(18, 14, 18, 14)
        bl.setSpacing(12)

        # 卡片 A：事项正文 + 类型胶囊 + 标签芯片
        card_main = QFrame(body)
        card_main.setObjectName("EditSectionCard")
        card_main.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        cm = QVBoxLayout(card_main)
        cm.setContentsMargins(14, 12, 14, 12)
        cm.setSpacing(10)

        self.ed_content = QLineEdit(card_main)
        self.ed_content.setObjectName("NoteMainInput")
        self.ed_content.setFont(QFont("Microsoft YaHei", 11.5, QFont.Weight.Bold))
        self.ed_content.setPlaceholderText("想记点什么？（例如：蓝桥缴费、交实验报告）")
        self.ed_content.setText(str(self._item.get("content", "")))
        self.ed_content.returnPressed.connect(self._on_accept)
        cm.addWidget(self.ed_content)

        div1 = QFrame(card_main)
        div1.setFixedHeight(1)
        div1.setStyleSheet(f"background: {t['border']}; border: none;")
        cm.addWidget(div1)

        # 类型分段胶囊（零下拉框）
        kind_row = QHBoxLayout()
        kind_row.setSpacing(10)
        lbl_k = QLabel("类型", card_main)
        lbl_k.setFont(QFont("Microsoft YaHei", 9.5))
        lbl_k.setStyleSheet(f"color: {t['text_muted']}; background: transparent;")
        cur_kind = str(self._item.get("kind") or ("schedule" if default_day else "todo"))
        if cur_kind not in ("todo", "schedule", "note"):
            cur_kind = "todo"
        self.seg_kind = SegmentedControl(
            [("待办", "todo"), ("日程", "schedule"), ("随手便签", "note")],
            cur_kind,
            theme=t,
            parent=card_main,
        )
        kind_row.addWidget(lbl_k)
        kind_row.addWidget(self.seg_kind, 1)
        cm.addLayout(kind_row)

        # 标签一行：预设芯片 + 紧凑自填输入框
        tag_row = QHBoxLayout()
        tag_row.setSpacing(6)
        lbl_tg = QLabel("标签", card_main)
        lbl_tg.setFont(QFont("Microsoft YaHei", 9.5))
        lbl_tg.setStyleSheet(f"color: {t['text_muted']}; background: transparent;")
        tag_row.addWidget(lbl_tg)

        self._tag_buttons: list[tuple[str, QPushButton]] = []
        for tname in ("学习", "工作", "生活", "灵感"):
            tb = QPushButton(f"#{tname}", card_main)
            tb.setCursor(Qt.CursorShape.PointingHandCursor)
            tb.setFixedHeight(26)
            tb.clicked.connect(lambda _=False, n=tname: self._toggle_tag_chip(n))
            tag_row.addWidget(tb)
            self._tag_buttons.append((tname, tb))

        self.ed_tag = QLineEdit(card_main)
        self.ed_tag.setObjectName("NoteTagInput")
        self.ed_tag.setFixedHeight(26)
        self.ed_tag.setPlaceholderText("自填…")
        self.ed_tag.setText(str(self._item.get("tag", "")))
        self.ed_tag.textChanged.connect(lambda _s: self._refresh_tag_chips())
        tag_row.addWidget(self.ed_tag, 1)
        cm.addLayout(tag_row)

        bl.addWidget(card_main)

        # 卡片 B：定时提醒（开关折叠 + 可视化日期/时间控件 + 一键快捷芯片 + 重复周期）
        card_rem = QFrame(body)
        card_rem.setObjectName("EditSectionCard")
        card_rem.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        card_rem.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._card_rem = card_rem
        cr = QVBoxLayout(card_rem)
        cr.setContentsMargins(14, 11, 14, 11)
        cr.setSpacing(10)

        init_rem_str = str(self._item.get("remind_at") or "").strip()
        if not init_rem_str and default_day:
            init_rem_str = f"{default_day} 09:00"
        has_init_rem = bool(init_rem_str)

        rem_head = QHBoxLayout()
        rem_head.setSpacing(8)
        rem_ic = QLabel(card_rem)
        rem_ic.setPixmap(make_icon("bell", t["accent"], 15).pixmap(15, 15))
        rem_ic.setStyleSheet("background: transparent;")
        lbl_rem_title = QLabel("定时提醒", card_rem)
        lbl_rem_title.setFont(QFont("Microsoft YaHei", 10, QFont.Weight.Bold))
        lbl_rem_title.setStyleSheet(f"color: {t['text']}; background: transparent;")
        self.lbl_rem_preview = QLabel("", card_rem)
        self.lbl_rem_preview.setFont(QFont("Microsoft YaHei", 8.8))
        self.lbl_rem_preview.setStyleSheet(f"color: {t['accent']}; background: transparent;")

        self.sw_remind = ToggleSwitch(has_init_rem, accent_color=t["accent"], off_color=t["switch_off"], parent=card_rem)
        self.sw_remind.toggled.connect(self._on_remind_toggled)
        rem_head.addWidget(rem_ic)
        rem_head.addWidget(lbl_rem_title)
        rem_head.addWidget(self.lbl_rem_preview, 1)
        rem_head.addWidget(self.sw_remind)
        cr.addLayout(rem_head)

        self.rem_detail_box = QWidget(card_rem)
        self.rem_detail_box.setStyleSheet("background: transparent;")
        rdl = QVBoxLayout(self.rem_detail_box)
        rdl.setContentsMargins(0, 2, 0, 0)
        rdl.setSpacing(9)

        # 解析初始日期与时刻
        init_dt = self._parse_initial_dt(init_rem_str)

        dt_row = QHBoxLayout()
        dt_row.setSpacing(8)
        self.date_edit = QDateEdit(self.rem_detail_box)
        self.date_edit.setDisplayFormat("yyyy-MM-dd")
        self.date_edit.setCalendarPopup(True)
        self.date_edit.setDate(QDate(init_dt.year, init_dt.month, init_dt.day))
        self.date_edit.dateChanged.connect(lambda _d: self._update_rem_preview())

        self.time_edit = QTimeEdit(self.rem_detail_box)
        self.time_edit.setDisplayFormat("HH:mm")
        self.time_edit.setTime(QTime(init_dt.hour, init_dt.minute))
        self.time_edit.timeChanged.connect(lambda _t: self._update_rem_preview())

        dt_row.addWidget(self.date_edit, 3)
        dt_row.addWidget(self.time_edit, 2)
        rdl.addLayout(dt_row)

        # 快捷日期/时刻微胶囊
        quick_row = QHBoxLayout()
        quick_row.setSpacing(5)
        self._quick_time_btns: list[QPushButton] = []
        for ql, qmode in (
            ("+15分", "rel:15"),
            ("+1小时", "rel:60"),
            ("今天18:30", "today:18:30"),
            ("明天09:00", "tmr:09:00"),
            ("明晚20:00", "tmr:20:00"),
        ):
            qb = QPushButton(ql, self.rem_detail_box)
            qb.setCursor(Qt.CursorShape.PointingHandCursor)
            qb.setFixedHeight(24)
            qb.clicked.connect(lambda _=False, m=qmode: self._apply_quick_dt(m))
            quick_row.addWidget(qb)
            self._quick_time_btns.append(qb)
        quick_row.addStretch(1)
        rdl.addLayout(quick_row)

        # 重复周期多选项芯片网格 + 自定义每 N 小时/天/周（彻底取代少选项下拉框）
        rep_head = QHBoxLayout()
        rep_head.setSpacing(8)
        lbl_rep = QLabel("重复周期", self.rem_detail_box)
        lbl_rep.setFont(QFont("Microsoft YaHei", 9.2))
        lbl_rep.setStyleSheet(f"color: {t['text_muted']}; background: transparent;")
        rep_head.addWidget(lbl_rep)
        rep_head.addStretch(1)
        rdl.addLayout(rep_head)

        cur_rep = normalize_repeat(str(self._item.get("repeat") or "once"))
        self._repeat_code = cur_rep
        self._repeat_is_custom = cur_rep.startswith("every:")
        custom_n, custom_u = 3, "d"
        if self._repeat_is_custom:
            parts = cur_rep.split(":")
            if len(parts) == 3 and parts[1].isdigit() and parts[2] in ("h", "d", "w"):
                custom_n, custom_u = int(parts[1]), parts[2]

        rep_grid = QGridLayout()
        rep_grid.setContentsMargins(0, 0, 0, 0)
        rep_grid.setHorizontalSpacing(5)
        rep_grid.setVerticalSpacing(5)
        self._repeat_btns: list[tuple[str, QPushButton]] = []
        rep_defs = [
            ("仅一次", "once"),
            ("每天", "daily"),
            ("工作日", "weekdays"),
            ("周末", "weekends"),
            ("每周", "weekly"),
            ("每两周", "biweekly"),
            ("每月", "monthly"),
            ("每年", "yearly"),
            ("自定义", "__custom__"),
        ]
        for idx_r, (r_label, r_code) in enumerate(rep_defs):
            rb = QPushButton(r_label, self.rem_detail_box)
            rb.setCursor(Qt.CursorShape.PointingHandCursor)
            rb.setFixedHeight(26)
            rb.clicked.connect(lambda _=False, rc=r_code: self._select_repeat_option(rc))
            rep_grid.addWidget(rb, idx_r // 5, idx_r % 5)
            self._repeat_btns.append((r_code, rb))
        rdl.addLayout(rep_grid)

        self.custom_rep_row = QWidget(self.rem_detail_box)
        self.custom_rep_row.setStyleSheet("background: transparent;")
        crl = QHBoxLayout(self.custom_rep_row)
        crl.setContentsMargins(0, 2, 0, 0)
        crl.setSpacing(6)
        lbl_every = QLabel("每隔", self.custom_rep_row)
        lbl_every.setStyleSheet(f"color: {t['text_muted']}; background: transparent;")
        self.spn_rep_interval = QSpinBox(self.custom_rep_row)
        self.spn_rep_interval.setRange(1, 365)
        self.spn_rep_interval.setValue(custom_n)
        self.spn_rep_interval.setButtonSymbols(QSpinBox.ButtonSymbols.NoButtons)
        self.spn_rep_interval.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.spn_rep_interval.setToolTip("重复间隔数值（可输入或滚轮调节）")
        self.spn_rep_interval.setFixedWidth(56)
        self.spn_rep_interval.setFixedHeight(30)
        self.spn_rep_interval.valueChanged.connect(lambda _v: self._sync_custom_repeat())
        self.seg_rep_unit = SegmentedControl(
            [("小时", "h"), ("天", "d"), ("周", "w")],
            custom_u,
            theme=t,
            parent=self.custom_rep_row,
        )
        self.seg_rep_unit.changed.connect(lambda _v: self._sync_custom_repeat())
        crl.addWidget(lbl_every)
        crl.addWidget(self.spn_rep_interval)
        crl.addWidget(self.seg_rep_unit, 1)
        self.custom_rep_row.setVisible(self._repeat_is_custom)
        rdl.addWidget(self.custom_rep_row)

        cr.addWidget(self.rem_detail_box)
        bl.addWidget(card_rem)

        # 卡片 C：置顶开关
        card_opt = QFrame(body)
        card_opt.setObjectName("EditSectionCard")
        card_opt.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        co = QHBoxLayout(card_opt)
        co.setContentsMargins(14, 10, 14, 10)
        co.setSpacing(8)
        pin_ic = QLabel(card_opt)
        pin_ic.setPixmap(make_icon("star", t["warn_border"], 15).pixmap(15, 15))
        pin_ic.setStyleSheet("background: transparent;")
        lbl_pin = QLabel("置顶显示", card_opt)
        lbl_pin.setFont(QFont("Microsoft YaHei", 9.8))
        lbl_pin.setStyleSheet(f"color: {t['text']}; background: transparent;")
        lbl_pin_sub = QLabel("固定在清单最上方", card_opt)
        lbl_pin_sub.setFont(QFont("Microsoft YaHei", 8.8))
        lbl_pin_sub.setStyleSheet(f"color: {t['text_muted']}; background: transparent;")
        self.sw_pinned = ToggleSwitch(
            bool(self._item.get("pinned", False)),
            accent_color=t["accent"],
            off_color=t["switch_off"],
            parent=card_opt,
        )
        co.addWidget(pin_ic)
        co.addWidget(lbl_pin)
        co.addWidget(lbl_pin_sub, 1)
        co.addWidget(self.sw_pinned)
        bl.addWidget(card_opt)

        root.addWidget(body, 1)

        # 3. 底部简洁操作栏
        ftr = QFrame(self.shell)
        ftr.setObjectName("NoteEditFooter")
        ftr.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        fl = QHBoxLayout(ftr)
        fl.setContentsMargins(18, 10, 18, 12)
        fl.setSpacing(8)

        if self._is_edit:
            self.btn_delete = QPushButton("删除此条", ftr)
            self.btn_delete.setCursor(Qt.CursorShape.PointingHandCursor)
            self.btn_delete.setStyleSheet(
                f"QPushButton {{ background: transparent; border: none; color: {t['danger']}; font-size: 9.5pt; padding: 4px 6px; }}"
                f"QPushButton:hover {{ text-decoration: underline; }}"
            )
            self.btn_delete.clicked.connect(self._on_delete_clicked)
            fl.addWidget(self.btn_delete)

        fl.addStretch(1)
        self.btn_cancel = QPushButton("取消", ftr)
        self.btn_cancel.setProperty("class", "SoftBtn")
        self.btn_cancel.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_cancel.clicked.connect(self.reject)

        self.btn_ok = QPushButton(" 保存", ftr)
        self.btn_ok.setProperty("class", "PrimaryBtn")
        self.btn_ok.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_ok.setIcon(make_icon("check", "#FFFFFF", 14))
        self.btn_ok.clicked.connect(self._on_accept)

        fl.addWidget(self.btn_cancel)
        fl.addWidget(self.btn_ok)
        root.addWidget(ftr)

        outer.addWidget(self.shell)

        sc_save = QShortcut(QKeySequence("Ctrl+Return"), self)
        sc_save.activated.connect(self._on_accept)
        sc_esc = QShortcut(QKeySequence("Escape"), self)
        sc_esc.activated.connect(self.reject)

        self._apply_styles()
        self._refresh_tag_chips()
        self._refresh_repeat_chips()
        self._on_remind_toggled(has_init_rem)
        self.ed_content.setFocus()
        self.ed_content.selectAll()

    def _parse_initial_dt(self, raw_str: str) -> datetime.datetime:
        if raw_str:
            norm = parse_remind_time(raw_str) or raw_str
            try:
                return datetime.datetime.strptime(norm, "%Y-%m-%d %H:%M")
            except ValueError:
                pass
        later = datetime.datetime.now() + datetime.timedelta(hours=1)
        return later.replace(minute=(later.minute // 15) * 15, second=0, microsecond=0)

    def _apply_styles(self):
        t = self._theme
        self.setStyleSheet(
            build_dialog_qss(t)
            + f"""
            QFrame#NoteEditShell {{
                background-color: {t['bg']};
                border: 1px solid {t['border']};
                border-radius: 14px;
            }}
            QWidget#NoteEditHeader {{
                background-color: {t['bg']};
                border-bottom: 1px solid {t['border']};
                border-top-left-radius: 14px;
                border-top-right-radius: 14px;
            }}
            QWidget#NoteEditBody {{
                background-color: {t['bg']};
            }}
            QFrame#EditSectionCard {{
                background-color: {t['card']};
                border: 1px solid {t['border']};
                border-radius: 11px;
            }}
            QLineEdit#NoteMainInput {{
                background: transparent;
                border: none;
                color: {t['text']};
                padding: 2px 0;
            }}
            QLineEdit#NoteTagInput {{
                background: {t['bg']};
                color: {t['text']};
                border: 1px solid {t['border']};
                border-radius: 13px;
                padding: 0 9px;
                font-size: 8.8pt;
            }}
            QLineEdit#NoteTagInput:focus {{
                border: 1.2px solid {t['accent']};
            }}
            QSpinBox {{
                background: {t['bg']};
                color: {t['text']};
                border: 1px solid {t['border']};
                border-radius: 7px;
                padding: 2px 6px;
                font-size: 9.5pt;
            }}
            QSpinBox:focus {{
                border: 1.4px solid {t['accent']};
            }}
            QSpinBox::up-button, QSpinBox::down-button {{
                width: 0px;
                border: none;
                background: transparent;
            }}
            QFrame#NoteEditFooter {{
                background-color: {t['card']};
                border-top: 1px solid {t['border']};
                border-bottom-left-radius: 14px;
                border-bottom-right-radius: 14px;
            }}
            QCalendarWidget QWidget {{
                background-color: {t['card']};
                color: {t['text']};
            }}
            QCalendarWidget QAbstractItemView:enabled {{
                background-color: {t['card']};
                color: {t['text']};
                selection-background-color: {t['accent']};
                selection-color: #FFFFFF;
            }}
            """
        )
        pill_qss = (
            f"QPushButton {{ background: {t['card_alt']}; color: {t['text_muted']}; border: 1px solid transparent;"
            f" border-radius: 12px; padding: 0 9px; font-size: 8.5pt; }}"
            f"QPushButton:hover {{ color: {t['accent']}; border-color: {t['accent']}; background: {t['accent_soft']}; }}"
        )
        for qb in self._quick_time_btns:
            qb.setStyleSheet(pill_qss)

    def _toggle_tag_chip(self, tag_name: str):
        cur = self.ed_tag.text().strip()
        self.ed_tag.setText("" if cur == tag_name else tag_name)

    def _refresh_tag_chips(self):
        t = self._theme
        cur = self.ed_tag.text().strip()
        for tname, btn in self._tag_buttons:
            if cur == tname:
                btn.setStyleSheet(
                    f"QPushButton {{ background: {t['accent_soft']}; color: {t['accent']}; border: 1px solid {t['accent']};"
                    f" border-radius: 13px; padding: 0 9px; font-size: 8.8pt; font-weight: bold; }}"
                )
            else:
                btn.setStyleSheet(
                    f"QPushButton {{ background: {t['card_alt']}; color: {t['text_muted']}; border: 1px solid transparent;"
                    f" border-radius: 13px; padding: 0 9px; font-size: 8.8pt; }}"
                    f"QPushButton:hover {{ color: {t['text']}; border-color: {t['border']}; }}"
                )

    def _select_repeat_option(self, code: str):
        if code == "__custom__":
            self._repeat_is_custom = True
            self.custom_rep_row.setVisible(True)
            self._sync_custom_repeat()
        else:
            self._repeat_is_custom = False
            self._repeat_code = code
            self.custom_rep_row.setVisible(False)
            self._update_rem_preview()
        self._refresh_repeat_chips()
        self._fit_dialog_height()

    def _sync_custom_repeat(self):
        if self._repeat_is_custom:
            n = max(1, int(self.spn_rep_interval.value()))
            u = str(self.seg_rep_unit.value() or "d")
            self._repeat_code = f"every:{n}:{u}"
            self._update_rem_preview()

    def _refresh_repeat_chips(self):
        t = self._theme
        for code, btn in self._repeat_btns:
            active = (code == "__custom__" and self._repeat_is_custom) or (
                not self._repeat_is_custom and code == self._repeat_code
            )
            if active:
                btn.setStyleSheet(
                    f"QPushButton {{ background: {t['accent_soft']}; color: {t['accent']}; border: 1px solid {t['accent']};"
                    f" border-radius: 8px; padding: 0 6px; font-size: 8.6pt; font-weight: bold; }}"
                )
            else:
                btn.setStyleSheet(
                    f"QPushButton {{ background: {t['card_alt']}; color: {t['text_muted']}; border: 1px solid transparent;"
                    f" border-radius: 8px; padding: 0 6px; font-size: 8.6pt; }}"
                    f"QPushButton:hover {{ color: {t['text']}; border-color: {t['border']}; }}"
                )

    def _fit_dialog_height(self):
        if hasattr(self, "_card_rem"):
            self._card_rem.adjustSize()
        self.shell.layout().activate()
        self.layout().activate()
        hint = self.sizeHint()
        self.resize(max(self.minimumWidth(), hint.width()), hint.height())

    def _on_remind_toggled(self, enabled: bool):
        self.rem_detail_box.setVisible(bool(enabled))
        self._update_rem_preview()
        self._fit_dialog_height()

    def _apply_quick_dt(self, mode: str):
        now = datetime.datetime.now()
        if mode.startswith("rel:"):
            target = now + datetime.timedelta(minutes=int(mode.split(":")[1]))
        elif mode.startswith("today:"):
            hh, mm = map(int, mode.split(":")[1:])
            target = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
        else:
            hh, mm = map(int, mode.split(":")[1:])
            target = (now + datetime.timedelta(days=1)).replace(hour=hh, minute=mm, second=0, microsecond=0)
        self.date_edit.setDate(QDate(target.year, target.month, target.day))
        self.time_edit.setTime(QTime(target.hour, target.minute))
        self._update_rem_preview()

    def _update_rem_preview(self):
        if not self.sw_remind.isChecked():
            self.lbl_rem_preview.setText("未开启")
            self.lbl_rem_preview.setStyleSheet(f"color: {self._theme['text_muted']}; background: transparent;")
            return
        d = self.date_edit.date()
        tm = self.time_edit.time()
        rem_str = f"{d.year():04d}-{d.month():02d}-{d.day():02d} {tm.hour():02d}:{tm.minute():02d}"
        friendly, _ = format_friendly_remind(rem_str, self._repeat_code)
        self.lbl_rem_preview.setText(friendly)
        self.lbl_rem_preview.setStyleSheet(f"color: {self._theme['accent']}; background: transparent; font-weight: bold;")

    def _on_delete_clicked(self):
        self.was_deleted = True
        self.accept()

    def _on_accept(self):
        if not self.ed_content.text().strip():
            self.ed_content.setFocus()
            return
        self.accept()

    def result_payload(self) -> dict:
        rem_str = ""
        if self.sw_remind.isChecked():
            d = self.date_edit.date()
            tm = self.time_edit.time()
            rem_str = f"{d.year():04d}-{d.month():02d}-{d.day():02d} {tm.hour():02d}:{tm.minute():02d}"
        return {
            "content": self.ed_content.text().strip(),
            "kind": str(self.seg_kind.value() or "todo"),
            "tag": self.ed_tag.text().strip(),
            "remind_at": rem_str,
            "repeat": self._repeat_code if rem_str else "once",
            "pinned": bool(self.sw_pinned.isChecked()),
        }

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        for inset, alpha, rad in ((1, 10, 18), (3, 16, 16)):
            p.setBrush(QColor(15, 23, 42, alpha))
            p.drawRoundedRect(inset, inset + 1, self.width() - inset * 2, self.height() - inset * 2, rad, rad)
