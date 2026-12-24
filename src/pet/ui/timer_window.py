"""真白专注计时浮窗 —— 环形进度表盘、倒计时/正计时双模式、暂停续时与极简迷你悬浮胶囊。"""
import math
import time
from typing import Optional

from PySide6.QtCore import QPoint, QRect, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QKeySequence, QPainter, QPainterPath, QPen, QShortcut
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from pet.services.timer_service import TimerService
from pet.ui.icons import make_icon
from pet.ui.quick_menu import compute_non_overlapping_menu_pos
from pet.ui.theme import (
    SegmentedControl,
    get_theme,
    make_ui_font,
    normalize_ui_font_key,
    normalize_ui_font_scale,
)


def _fmt_clock(seconds: int) -> str:
    sec = max(0, int(seconds))
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    if h > 0:
        return f"{h:02d}:{m:02d}:{s:02d}"
    return f"{m:02d}:{s:02d}"


class _RingProgressDial(QWidget):
    """平滑抗锯齿环形表盘：既可用于展开态大表盘，也可缩成 24px 迷你进度环。"""

    def __init__(self, size: int = 164, stroke: float = 8.0, show_text: bool = True, parent=None):
        super().__init__(parent)
        self._stroke = float(stroke)
        self._show_text = bool(show_text)
        self._progress = 0.0  # 0.0 .. 1.0
        self._time_text = "25:00"
        self._sub_text = "准备开始"
        self._theme = get_theme("snow_blue")
        self._font_key = "noto_sans"
        self._scale_key = "normal"
        self.setFixedSize(size, size)

    def set_theme(self, theme: dict):
        self._theme = theme
        self.update()

    def set_typography(self, font_key: str = "noto_sans", scale_key: str = "normal"):
        self._font_key = normalize_ui_font_key(font_key)
        self._scale_key = normalize_ui_font_scale(scale_key)
        self.update()

    def set_state(self, progress: float, time_text: str = "", sub_text: str = ""):
        self._progress = max(0.0, min(1.0, float(progress)))
        if time_text:
            self._time_text = time_text
        self._sub_text = sub_text
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        t = self._theme

        margin = self._stroke / 2.0 + 3.0
        rect = QRectF(margin, margin, self.width() - 2 * margin, self.height() - 2 * margin)

        # 底轨圆环
        track_pen = QPen(QColor(t["border"]), self._stroke, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
        p.setPen(track_pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawEllipse(rect)

        # 进度圆弧（从 12 点钟方向顺时针）
        if self._progress > 0.001:
            arc_pen = QPen(QColor(t["accent"]), self._stroke, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
            p.setPen(arc_pen)
            span = int(round(-self._progress * 360 * 16))
            p.drawArc(rect, 90 * 16, span)

            if self._show_text and self._progress < 0.999:
                angle = math.radians(90.0 - self._progress * 360.0)
                cx = rect.center().x() + (rect.width() / 2.0) * math.cos(angle)
                cy = rect.center().y() - (rect.height() / 2.0) * math.sin(angle)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor("#FFFFFF"))
                p.drawEllipse(QRectF(cx - 2.6, cy - 2.6, 5.2, 5.2))

        if self._show_text:
            p.setPen(QColor(t["text"]))
            font_sz = 20 if len(self._time_text) <= 5 else 16
            p.setFont(QFont("Consolas", font_sz, QFont.Weight.Bold))
            p.drawText(
                QRectF(0, self.height() * 0.28, self.width(), self.height() * 0.34),
                Qt.AlignmentFlag.AlignCenter,
                self._time_text,
            )
            p.setPen(QColor(t["text_muted"]))
            p.setFont(make_ui_font(9.4, bold=False, ls=0.35, font_key=self._font_key, scale_key=self._scale_key))
            p.drawText(
                QRectF(14, self.height() * 0.59, self.width() - 28, 22),
                Qt.AlignmentFlag.AlignCenter,
                self._sub_text,
            )


class TimerWindow(QWidget):
    """专注计时与番茄钟浮窗：支持倒计时/正计时双模式、暂停续时、多任务列表与极简迷你悬浮胶囊。"""

    def __init__(self, timer_service: TimerService, parent=None):
        super().__init__(parent)
        self.timers = timer_service
        self._theme_name = "snow_blue"
        self._theme = get_theme("snow_blue")
        self._font_key = "noto_sans"
        self._scale_key = "normal"
        self._always_on_top = True
        self._mode = "countdown"  # countdown / stopwatch
        self._mini_mode = False
        self._preset_minutes = 25
        self._active_timer_id: Optional[str] = None
        self._drag_offset: Optional[QPoint] = None

        # 正计时状态（轻量单实例）
        self._sw_running = False
        self._sw_elapsed = 0.0
        self._sw_started_ts = 0.0

        self.setObjectName("TimerWindowRoot")
        self._apply_window_flags()
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(5, 5, 5, 5)
        outer.setSpacing(0)

        # ---- A. 展开态完整卡片 ----
        self.full_card = QFrame(self)
        self.full_card.setObjectName("TimerFullCard")
        self.full_card.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.full_card.setFixedWidth(316)
        fl = QVBoxLayout(self.full_card)
        fl.setContentsMargins(14, 11, 14, 14)
        fl.setSpacing(10)

        # 顶栏：模式切换 + 迷你化 + 置顶 + 关闭
        hdr = QHBoxLayout()
        hdr.setSpacing(6)
        self.seg_mode = SegmentedControl([("倒计时", "countdown"), ("正计时", "stopwatch")], "countdown", parent=self.full_card)
        self.seg_mode.changed.connect(self._switch_mode)

        self.btn_mini = QPushButton("", self.full_card)
        self.btn_mini.setFixedSize(26, 26)
        self.btn_mini.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_mini.setToolTip("收缩为迷你悬浮胶囊")
        self.btn_mini.clicked.connect(lambda: self.set_mini_mode(True))

        self.btn_pin = QPushButton("", self.full_card)
        self.btn_pin.setFixedSize(26, 26)
        self.btn_pin.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_pin.setToolTip("置顶 / 取消置顶")
        self.btn_pin.clicked.connect(self._toggle_pin)

        self.btn_close = QPushButton("", self.full_card)
        self.btn_close.setFixedSize(26, 26)
        self.btn_close.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_close.setToolTip("收起浮窗 (Esc)")
        self.btn_close.clicked.connect(self.hide)

        hdr.addWidget(self.seg_mode)
        hdr.addStretch(1)
        hdr.addWidget(self.btn_mini)
        hdr.addWidget(self.btn_pin)
        hdr.addWidget(self.btn_close)
        fl.addLayout(hdr)

        # 中央大表盘
        self.dial = _RingProgressDial(size=164, stroke=8.0, show_text=True, parent=self.full_card)
        fl.addWidget(self.dial, 0, Qt.AlignmentFlag.AlignCenter)

        # 倒计时快捷时长 + 任务名（正计时模式下隐藏）
        self.preset_host = QWidget(self.full_card)
        self.preset_host.setStyleSheet("background: transparent;")
        pl = QVBoxLayout(self.preset_host)
        pl.setContentsMargins(0, 0, 0, 0)
        pl.setSpacing(7)

        chip_row = QHBoxLayout()
        chip_row.setSpacing(5)
        self._preset_btns: list[tuple[int, QPushButton]] = []
        for mins in (5, 15, 25, 45):
            pb = QPushButton(f"{mins}分", self.preset_host)
            pb.setCursor(Qt.CursorShape.PointingHandCursor)
            pb.setFixedHeight(26)
            pb.clicked.connect(lambda _=False, m=mins: self._pick_preset(m))
            chip_row.addWidget(pb, 1)
            self._preset_btns.append((mins, pb))

        self.spn_custom = QSpinBox(self.preset_host)
        self.spn_custom.setRange(1, 240)
        self.spn_custom.setValue(25)
        self.spn_custom.setSuffix("分")
        self.spn_custom.setButtonSymbols(QSpinBox.ButtonSymbols.NoButtons)
        self.spn_custom.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.spn_custom.setToolTip("自定义分钟数（可输入或滚轮调节）")
        self.spn_custom.setFixedWidth(58)
        self.spn_custom.setFixedHeight(26)
        self.spn_custom.valueChanged.connect(self._on_custom_min_changed)
        chip_row.addWidget(self.spn_custom)
        pl.addLayout(chip_row)

        self.ed_label = QLineEdit(self.preset_host)
        self.ed_label.setPlaceholderText("专注主题（可选，如 番茄钟 / 写作业 / 泡面）")
        self.ed_label.setFixedHeight(30)
        pl.addWidget(self.ed_label)
        fl.addWidget(self.preset_host)

        # 主控制按钮行
        ctrl_row = QHBoxLayout()
        ctrl_row.setSpacing(7)
        self.btn_primary = QPushButton(" 开始专注", self.full_card)
        self.btn_primary.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_primary.setFixedHeight(34)
        self.btn_primary.setFont(make_ui_font(10.2, bold=True, ls=0.45))
        self.btn_primary.clicked.connect(self._on_primary_clicked)

        self.btn_plus5 = QPushButton("+5分", self.full_card)
        self.btn_plus5.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_plus5.setFixedHeight(34)
        self.btn_plus5.setFixedWidth(54)
        self.btn_plus5.clicked.connect(self._on_plus5_clicked)

        self.btn_reset = QPushButton("", self.full_card)
        self.btn_reset.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_reset.setFixedSize(34, 34)
        self.btn_reset.setToolTip("重置 / 结束计时")
        self.btn_reset.clicked.connect(self._on_reset_clicked)

        ctrl_row.addWidget(self.btn_primary, 1)
        ctrl_row.addWidget(self.btn_plus5)
        ctrl_row.addWidget(self.btn_reset)
        fl.addLayout(ctrl_row)

        # 多倒计时切换条（仅存在多条计时时显现）
        self.multi_host = QWidget(self.full_card)
        self.multi_host.setStyleSheet("background: transparent;")
        self.multi_lay = QVBoxLayout(self.multi_host)
        self.multi_lay.setContentsMargins(0, 2, 0, 0)
        self.multi_lay.setSpacing(4)
        self.multi_host.hide()
        fl.addWidget(self.multi_host)

        outer.addWidget(self.full_card)

        # ---- B. 迷你悬浮胶囊态（挂在屏幕角落不遮挡视野） ----
        self.mini_pill = QFrame(self)
        self.mini_pill.setObjectName("TimerMiniPill")
        self.mini_pill.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.mini_pill.setFixedSize(204, 42)
        ml = QHBoxLayout(self.mini_pill)
        ml.setContentsMargins(10, 4, 9, 4)
        ml.setSpacing(7)

        self.mini_ring = _RingProgressDial(size=24, stroke=3.0, show_text=False, parent=self.mini_pill)
        self.lbl_mini_time = QLabel("25:00", self.mini_pill)
        self.lbl_mini_time.setFont(QFont("Consolas", 11, QFont.Weight.Bold))

        self.btn_mini_toggle = QPushButton("", self.mini_pill)
        self.btn_mini_toggle.setFixedSize(24, 24)
        self.btn_mini_toggle.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_mini_toggle.setToolTip("暂停 / 继续")
        self.btn_mini_toggle.clicked.connect(self._on_primary_clicked)

        self.btn_mini_expand = QPushButton("", self.mini_pill)
        self.btn_mini_expand.setFixedSize(24, 24)
        self.btn_mini_expand.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_mini_expand.setToolTip("展开完整计时盘")
        self.btn_mini_expand.clicked.connect(lambda: self.set_mini_mode(False))

        ml.addWidget(self.mini_ring)
        ml.addWidget(self.lbl_mini_time, 1)
        ml.addWidget(self.btn_mini_toggle)
        ml.addWidget(self.btn_mini_expand)
        self.mini_pill.hide()
        outer.addWidget(self.mini_pill)

        sc_esc = QShortcut(QKeySequence("Escape"), self)
        sc_esc.activated.connect(self.hide)

        self._poll_timer = QTimer(self)
        self._poll_timer.setInterval(300)
        self._poll_timer.timeout.connect(self.refresh_ui)

        self.set_theme("snow_blue")
        self.refresh_ui()
        self.adjustSize()

    def _apply_window_flags(self):
        flags = Qt.WindowType.FramelessWindowHint | Qt.WindowType.Tool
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
        self._style_controls()

    def set_always_on_top(self, on_top: bool):
        val = bool(on_top)
        if val != self._always_on_top:
            self._always_on_top = val
            self._apply_window_flags()
            self._style_controls()

    def set_mini_mode(self, mini: bool):
        self._mini_mode = bool(mini)
        self.full_card.setVisible(not self._mini_mode)
        self.mini_pill.setVisible(self._mini_mode)
        self.layout().activate()
        if self._mini_mode:
            self.setFixedSize(self.mini_pill.width() + 10, self.mini_pill.height() + 10)
        else:
            self.setMinimumSize(0, 0)
            self.setMaximumSize(16777215, 16777215)
            self.adjustSize()
        self.update()

    def open_window(self, anchor_rect: Optional[QRect] = None):
        if anchor_rect is not None and not self.isVisible():
            self.adjustSize()
            scr_obj = self.screen()
            screen = scr_obj.availableGeometry() if scr_obj is not None else None
            pt = compute_non_overlapping_menu_pos(anchor_rect, self.size(), screen, gap=10)
            self.move(pt)
        self.refresh_ui()
        self.show()
        self.raise_()
        self.activateWindow()
        if not self._poll_timer.isActive():
            self._poll_timer.start()

    def hideEvent(self, event):
        if self._poll_timer.isActive() and not self._sw_running:
            self._poll_timer.stop()
        super().hideEvent(event)

    def set_typography(self, font_key: str = "noto_sans", scale_key: str = "normal"):
        self._font_key = normalize_ui_font_key(font_key)
        self._scale_key = normalize_ui_font_scale(scale_key)
        fk, sk = self._font_key, self._scale_key
        self.dial.set_typography(fk, sk)
        self.btn_primary.setFont(make_ui_font(10.2, bold=True, ls=0.45, font_key=fk, scale_key=sk))
        self.seg_mode.apply_theme(self._theme, font_key=fk, scale_key=sk)
        self.update()

    def set_theme(self, theme_name: str):
        self._theme_name = str(theme_name or "snow_blue")
        self._theme = get_theme(self._theme_name)
        t = self._theme
        self.seg_mode.apply_theme(t, font_key=self._font_key, scale_key=self._scale_key)
        self.dial.set_theme(t)
        self.mini_ring.set_theme(t)
        self._style_controls()
        self.refresh_ui()
        self.update()

    def _style_controls(self):
        t = self._theme
        self.full_card.setStyleSheet(
            f"QFrame#TimerFullCard {{ background: {t['bg']}; border: 1px solid {t['border']}; border-radius: 14px; }}"
        )
        self.mini_pill.setStyleSheet(
            f"QFrame#TimerMiniPill {{ background: {t['card']}; border: 1px solid {t['border']}; border-radius: 21px; }}"
        )
        self.lbl_mini_time.setStyleSheet(f"color: {t['text']}; background: transparent;")

        ic_qss = (
            f"QPushButton {{ background: transparent; border: none; border-radius: 7px; }}"
            f"QPushButton:hover {{ background: {t['card_alt']}; }}"
        )
        self.btn_mini.setIcon(make_icon("minimize", t["text_muted"], 14))
        self.btn_mini.setStyleSheet(ic_qss)
        self.btn_close.setIcon(make_icon("close", t["text_muted"], 14))
        self.btn_close.setStyleSheet(ic_qss)

        pin_bg = t["accent_soft"] if self._always_on_top else "transparent"
        pin_fg = t["accent"] if self._always_on_top else t["text_muted"]
        self.btn_pin.setIcon(make_icon("pin", pin_fg, 14))
        self.btn_pin.setStyleSheet(
            f"QPushButton {{ background: {pin_bg}; border: none; border-radius: 7px; }}"
            f"QPushButton:hover {{ background: {t['card_alt']}; }}"
        )

        self.btn_mini_expand.setIcon(make_icon("expand", t["text_muted"], 13))
        self.btn_mini_expand.setStyleSheet(ic_qss)
        self.btn_mini_toggle.setStyleSheet(ic_qss)

        for mins, pb in self._preset_btns:
            if mins == self._preset_minutes:
                pb.setStyleSheet(
                    f"QPushButton {{ background: {t['accent_soft']}; color: {t['accent']}; border: 1px solid {t['accent']};"
                    f" border-radius: 8px; font-size: 8.8pt; font-weight: bold; }}"
                )
            else:
                pb.setStyleSheet(
                    f"QPushButton {{ background: {t['card']}; color: {t['text']}; border: 1px solid {t['border']};"
                    f" border-radius: 8px; font-size: 8.8pt; }}"
                    f"QPushButton:hover {{ border-color: {t['accent']}; }}"
                )

        self.spn_custom.setStyleSheet(
            f"QSpinBox {{ background: {t['card']}; color: {t['text']}; border: 1px solid {t['border']};"
            f" border-radius: 8px; padding: 0 4px; font-size: 8.8pt; }}"
            f"QSpinBox:focus {{ border-color: {t['accent']}; }}"
            f"QSpinBox::up-button, QSpinBox::down-button {{ width: 0px; border: none; background: transparent; }}"
        )
        self.ed_label.setStyleSheet(
            f"QLineEdit {{ background: {t['card']}; color: {t['text']}; border: 1px solid {t['border']};"
            f" border-radius: 8px; padding: 0 10px; font-size: 9pt; }}"
            f"QLineEdit:focus {{ border-color: {t['accent']}; }}"
        )
        self.btn_primary.setStyleSheet(
            f"QPushButton {{ background: {t['accent']}; color: #FFFFFF; border: none; border-radius: 9px; }}"
            f"QPushButton:hover {{ background: {t['accent_hover']}; }}"
        )
        soft_qss = (
            f"QPushButton {{ background: {t['card']}; color: {t['text']}; border: 1px solid {t['border']};"
            f" border-radius: 9px; font-size: 9pt; }}"
            f"QPushButton:hover {{ border-color: {t['accent']}; color: {t['accent']}; }}"
        )
        self.btn_plus5.setStyleSheet(soft_qss)
        self.btn_reset.setIcon(make_icon("reset", t["text_muted"], 15))
        self.btn_reset.setStyleSheet(soft_qss)

    def _switch_mode(self, mode: str):
        self._mode = "stopwatch" if mode == "stopwatch" else "countdown"
        self.seg_mode.setValue(self._mode)
        self.preset_host.setVisible(self._mode == "countdown")
        self.btn_plus5.setVisible(self._mode == "countdown")
        self.refresh_ui()
        self.adjustSize()

    def _pick_preset(self, mins: int):
        self._preset_minutes = int(mins)
        self.spn_custom.blockSignals(True)
        self.spn_custom.setValue(self._preset_minutes)
        self.spn_custom.blockSignals(False)
        self._style_controls()
        self.refresh_ui()

    def _on_custom_min_changed(self, val: int):
        self._preset_minutes = max(1, int(val))
        self._style_controls()
        self.refresh_ui()

    def _current_countdown(self) -> Optional[dict]:
        items = self.timers.list_timers()
        if not items:
            self._active_timer_id = None
            return None
        for it in items:
            if it["id"] == self._active_timer_id:
                return it
        self._active_timer_id = items[0]["id"]
        return items[0]

    def _stopwatch_seconds(self) -> int:
        if self._sw_running:
            return int(self._sw_elapsed + max(0.0, time.monotonic() - self._sw_started_ts))
        return int(self._sw_elapsed)

    def _on_primary_clicked(self):
        if self._mode == "stopwatch":
            if self._sw_running:
                self._sw_elapsed += max(0.0, time.monotonic() - self._sw_started_ts)
                self._sw_running = False
            else:
                self._sw_started_ts = time.monotonic()
                self._sw_running = True
                if not self._poll_timer.isActive():
                    self._poll_timer.start()
            self.refresh_ui()
            return

        cur = self._current_countdown()
        if cur is None:
            secs = max(1, int(self._preset_minutes)) * 60
            label = self.ed_label.text().strip() or ("番茄钟" if self._preset_minutes == 25 else f"{self._preset_minutes}分钟专注")
            self._active_timer_id = self.timers.add_timer(secs, label=label)
            if not self._poll_timer.isActive():
                self._poll_timer.start()
        else:
            self.timers.toggle_pause(cur["id"])
        self.refresh_ui()

    def _on_plus5_clicked(self):
        cur = self._current_countdown()
        if cur is not None:
            self.timers.add_seconds(cur["id"], 300)
        else:
            self._pick_preset(min(240, self._preset_minutes + 5))
        self.refresh_ui()

    def _on_reset_clicked(self):
        if self._mode == "stopwatch":
            self._sw_running = False
            self._sw_elapsed = 0.0
            self.refresh_ui()
            return
        cur = self._current_countdown()
        if cur is not None:
            self.timers.cancel_timer(cur["id"])
            self._active_timer_id = None
        self.refresh_ui()

    def refresh_ui(self):
        t = self._theme
        if self._mode == "stopwatch":
            secs = self._stopwatch_seconds()
            txt = _fmt_clock(secs)
            prog = (secs % 60) / 60.0 if secs > 0 else 0.0
            sub = "正计时运行中" if self._sw_running else ("已暂停" if secs > 0 else "点击开始正计时")
            self.dial.set_state(prog, txt, sub)
            self.mini_ring.set_state(prog)
            self.lbl_mini_time.setText(txt)
            self.btn_primary.setText(" 暂停" if self._sw_running else (" 继续" if secs > 0 else " 开始计时"))
            self.btn_primary.setIcon(make_icon("pause" if self._sw_running else "play", "#FFFFFF", 14))
            self.btn_mini_toggle.setIcon(make_icon("pause" if self._sw_running else "play", t["accent"], 13))
            self.multi_host.hide()
            return

        items = self.timers.list_timers()
        cur = self._current_countdown()
        if cur is None:
            txt = _fmt_clock(self._preset_minutes * 60)
            self.dial.set_state(0.0, txt, "准备专注")
            self.mini_ring.set_state(0.0)
            self.lbl_mini_time.setText(txt)
            self.btn_primary.setText(" 开始专注")
            self.btn_primary.setIcon(make_icon("play", "#FFFFFF", 14))
            self.btn_mini_toggle.setIcon(make_icon("play", t["accent"], 13))
        else:
            total = max(1, int(cur.get("total", 1) or 1))
            left = max(0, int(cur.get("left", 0) or 0))
            paused = bool(cur.get("paused", False))
            prog = max(0.0, min(1.0, (total - left) / total))
            txt = _fmt_clock(left)
            sub = f"{cur.get('label', '专注')} · 已暂停" if paused else str(cur.get("label", "专注中"))
            self.dial.set_state(prog, txt, sub)
            self.mini_ring.set_state(prog)
            self.lbl_mini_time.setText(txt)
            self.btn_primary.setText(" 继续" if paused else " 暂停")
            self.btn_primary.setIcon(make_icon("play" if paused else "pause", "#FFFFFF", 14))
            self.btn_mini_toggle.setIcon(make_icon("play" if paused else "pause", t["accent"], 13))

        # 若同时运行多个倒计时，下方紧凑列显切换按钮
        while self.multi_lay.count():
            it = self.multi_lay.takeAt(0)
            w = it.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()

        if len(items) > 1:
            self.multi_host.show()
            for it in items:
                active = it["id"] == self._active_timer_id
                mb = QPushButton(f"{it['label']}  ·  {_fmt_clock(it['left'])}", self.multi_host)
                mb.setCursor(Qt.CursorShape.PointingHandCursor)
                mb.setFixedHeight(26)
                mb.setStyleSheet(
                    f"QPushButton {{ background: {t['accent_soft'] if active else t['card']};"
                    f" color: {t['accent'] if active else t['text']};"
                    f" border: 1px solid {t['accent'] if active else t['border']};"
                    f" border-radius: 7px; font-size: 8.6pt; text-align: left; padding: 0 10px; }}"
                )
                mb.clicked.connect(lambda _=False, tid=it["id"]: self._select_timer(tid))
                self.multi_lay.addWidget(mb)
        else:
            self.multi_host.hide()

    def _select_timer(self, tid: str):
        self._active_timer_id = tid
        self.refresh_ui()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._drag_offset is not None and (event.buttons() & Qt.MouseButton.LeftButton):
            self.move(event.globalPosition().toPoint() - self._drag_offset)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self._drag_offset is not None:
            self._drag_offset = None
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        base_rad = 22 if self._mini_mode else 15
        for inset, alpha in ((1, 10), (3, 16)):
            rad = base_rad + (3 - inset)
            p.setBrush(QColor(15, 23, 42, alpha))
            p.drawRoundedRect(inset, inset + 1, self.width() - inset * 2, self.height() - inset * 2, rad, rad)
