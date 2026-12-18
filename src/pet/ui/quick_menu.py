"""真白右键极简指挥浮盘 —— 克制留白、统一视觉语言，严格避让人物轮廓绝不遮挡真白。"""
from typing import Optional

from PySide6.QtCore import QPoint, QRect, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QGuiApplication, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from pet.ui.icons import make_icon
from pet.ui.theme import get_theme


def compute_non_overlapping_menu_pos(
    anchor_rect: QRect,
    menu_size: QSize,
    screen_rect: Optional[QRect],
    gap: int = 8,
) -> QPoint:
    """在保证完全不与角色可见外接矩形相交的前提下，优先停靠右侧，其次左侧，再其次上方/下方。"""
    mw, mh = max(1, menu_size.width()), max(1, menu_size.height())
    pref_y = anchor_rect.top() + max(0, (anchor_rect.height() - mh) // 3)
    pref_x = anchor_rect.center().x() - mw // 2

    if screen_rect is None:
        return QPoint(anchor_rect.right() + gap, pref_y)

    margin = 8
    min_x = screen_rect.left() + margin
    max_x = max(min_x, screen_rect.right() - mw - margin)
    min_y = screen_rect.top() + margin
    max_y = max(min_y, screen_rect.bottom() - mh - margin)

    clamped_y = max(min_y, min(pref_y, max_y))
    clamped_x = max(min_x, min(pref_x, max_x))

    candidates = [
        QPoint(anchor_rect.right() + gap, clamped_y),
        QPoint(anchor_rect.left() - mw - gap, clamped_y),
        QPoint(clamped_x, anchor_rect.top() - mh - gap),
        QPoint(clamped_x, anchor_rect.bottom() + gap),
    ]
    for pt in candidates:
        rect = QRect(pt, menu_size)
        fits_screen = (
            rect.left() >= screen_rect.left() + 4
            and rect.right() <= screen_rect.right() - 4
            and rect.top() >= screen_rect.top() + 4
            and rect.bottom() <= screen_rect.bottom() - 4
        )
        if fits_screen and not rect.intersects(anchor_rect):
            return pt

    best_pt = candidates[0]
    best_area = -1
    for pt in candidates:
        rect = QRect(pt, menu_size)
        if rect.intersects(anchor_rect):
            continue
        inter = rect.intersected(screen_rect)
        area = inter.width() * inter.height() if not inter.isEmpty() else 0
        if area > best_area:
            best_area = area
            best_pt = pt
    return best_pt


def _build_circular_avatar(asset_manager, size: int, bg_hex: str, border_hex: str) -> QPixmap:
    """裁切真白上半身头像并绘制为圆角清晰小头像（带柔和底圆与细描边）。"""
    out = QPixmap(size, size)
    out.fill(Qt.GlobalColor.transparent)

    src = None
    if asset_manager is not None:
        try:
            clip = asset_manager.get("idle")
            if clip and clip.frames:
                src = clip.frames[0]
        except Exception:
            src = None
        if src is None or src.isNull():
            try:
                src = asset_manager.get_preview_pixmap("idle", 128)
            except Exception:
                src = None

    p = QPainter(out)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)

    clip_path = QPainterPath()
    clip_path.addEllipse(QRectF(1.0, 1.0, size - 2.0, size - 2.0))
    p.fillPath(clip_path, QColor(bg_hex))

    if src is not None and not src.isNull():
        sw, sh = src.width(), src.height()
        # 取立绘偏上中部的头部/发带区域，避免全身缩成看不清的小点
        crop = QRect(int(sw * 0.22), int(sh * 0.08), int(sw * 0.56), int(sh * 0.56))
        head = src.copy(crop).scaled(
            size - 2,
            size - 2,
            Qt.AspectRatioMode.KeepAspectRatioByExpanding,
            Qt.TransformationMode.SmoothTransformation,
        )
        p.save()
        p.setClipPath(clip_path)
        ox = (size - head.width()) // 2
        oy = (size - head.height()) // 2
        p.drawPixmap(ox, oy, head)
        p.restore()

    p.setPen(QPen(QColor(border_hex), 1.0))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawEllipse(QRectF(0.8, 0.8, size - 1.6, size - 1.6))
    p.end()
    return out


class PetQuickMenu(QWidget):
    """极简 macOS / Linear 风格右键指挥浮盘：去除了冗杂动作图格，紧凑精致且绝不遮挡真白。"""

    open_chat_window = Signal()
    open_chat_bar = Signal()
    open_notes = Signal()
    open_timer = Signal()
    start_region_screenshot = Signal()
    run_quick_skill = Signal(str, dict)
    toggle_lock = Signal(bool)
    open_settings = Signal()
    toggle_visible = Signal()
    request_quit = Signal()

    def __init__(self, asset_manager=None, parent=None):
        super().__init__(parent)
        self.assets = asset_manager
        self._theme_name = "snow_blue"
        self._theme = get_theme("snow_blue")
        self._locked = False

        self.setWindowFlags(
            Qt.WindowType.Popup
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.NoDropShadowWindowHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setFixedWidth(270)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(8, 8, 8, 8)
        outer.setSpacing(0)

        self.shell = QFrame(self)
        self.shell.setObjectName("QuickMenuShell")
        self.shell.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        root = QVBoxLayout(self.shell)
        root.setContentsMargins(10, 10, 10, 9)
        root.setSpacing(8)

        # 1. 极简角色身份顶栏（圆头像 + 真白 + 状态徽标 + 快捷锁定按钮）
        hdr = QHBoxLayout()
        hdr.setContentsMargins(2, 0, 0, 2)
        hdr.setSpacing(8)

        self.lbl_avatar = QLabel(self.shell)
        self.lbl_avatar.setFixedSize(26, 26)
        self.lbl_avatar.setStyleSheet("background: transparent;")

        self.lbl_name = QLabel("真白", self.shell)
        self.lbl_name.setFont(QFont("Microsoft YaHei", 9.8, QFont.Weight.Bold))

        self.lbl_status = QLabel("自由活动", self.shell)
        self.lbl_status.setFont(QFont("Microsoft YaHei", 8.2))

        self.btn_lock = QPushButton("", self.shell)
        self.btn_lock.setFixedSize(26, 26)
        self.btn_lock.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_lock.setToolTip("锁定 / 解锁桌面位置")
        self.btn_lock.clicked.connect(self._emit_toggle_lock)

        hdr.addWidget(self.lbl_avatar)
        hdr.addWidget(self.lbl_name)
        hdr.addWidget(self.lbl_status)
        hdr.addStretch(1)
        hdr.addWidget(self.btn_lock)
        root.addLayout(hdr)

        # 2. 统一质感的 2×2 核心功能卡片（柔色圆角图标徽章 + 留白标题，克制耐看）
        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(6)
        grid.setVerticalSpacing(6)
        self._core_btns: list[tuple[str, QPushButton]] = []
        core_defs = [
            ("chat", "连续对话", self._emit_chat_window),
            ("calendar", "记事日程", self._emit_notes),
            ("camera", "框选截图", self._emit_screenshot),
            ("clock", "专注计时", self._emit_timer),
        ]
        for idx, (ic_name, title, cb) in enumerate(core_defs):
            btn = QPushButton(self.shell)
            btn.setObjectName("QuickCoreCard")
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setFixedHeight(44)

            bl = QHBoxLayout(btn)
            bl.setContentsMargins(8, 0, 8, 0)
            bl.setSpacing(7)

            badge = QLabel(btn)
            badge.setFixedSize(26, 26)
            badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
            badge.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

            tx = QLabel(title, btn)
            tx.setFont(QFont("Microsoft YaHei", 9.1, QFont.Weight.DemiBold))
            tx.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

            bl.addWidget(badge)
            bl.addWidget(tx, 1)
            btn._badge = badge
            btn._tx = tx
            btn.clicked.connect(cb)
            grid.addWidget(btn, idx // 2, idx % 2)
            self._core_btns.append((ic_name, btn))
        root.addLayout(grid)

        # 分割线 1
        self._div1 = QFrame(self.shell)
        self._div1.setFixedHeight(1)
        root.addWidget(self._div1)

        # 3. 轻量命令清单（Linear / Raycast 风格无边框高呼吸感菜单行）
        cmd_box = QVBoxLayout()
        cmd_box.setContentsMargins(0, 0, 0, 0)
        cmd_box.setSpacing(2)
        self._cmd_rows: list[tuple[str, QPushButton]] = []
        cmd_defs = [
            ("edit", "快捷输入条", "双击", self._emit_chat_bar),
            ("wifi", "连接校园网", "SNNU", lambda: self._emit_skill("connect_campus_wifi", {})),
            ("cpu", "电脑状态", "监控", lambda: self._emit_skill("system_status", {})),
            ("home", "显示桌面", "Win+D", lambda: self._emit_skill("show_desktop", {})),
        ]
        for ic_name, label, hint, cb in cmd_defs:
            row_btn = QPushButton(self.shell)
            row_btn.setObjectName("QuickCmdRow")
            row_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            row_btn.setFixedHeight(31)

            rl = QHBoxLayout(row_btn)
            rl.setContentsMargins(8, 0, 8, 0)
            rl.setSpacing(8)

            ic_l = QLabel(row_btn)
            ic_l.setFixedSize(16, 16)
            ic_l.setAlignment(Qt.AlignmentFlag.AlignCenter)
            ic_l.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

            tx_l = QLabel(label, row_btn)
            tx_l.setFont(QFont("Microsoft YaHei", 9.0))
            tx_l.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

            ht_l = QLabel(hint, row_btn)
            ht_l.setFont(QFont("Microsoft YaHei", 8.2))
            ht_l.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

            rl.addWidget(ic_l)
            rl.addWidget(tx_l, 1)
            rl.addWidget(ht_l)
            row_btn._ic = ic_l
            row_btn._tx = tx_l
            row_btn._ht = ht_l
            row_btn.clicked.connect(cb)
            cmd_box.addWidget(row_btn)
            self._cmd_rows.append((ic_name, row_btn))
        root.addLayout(cmd_box)

        # 分割线 2
        self._div2 = QFrame(self.shell)
        self._div2.setFixedHeight(1)
        root.addWidget(self._div2)

        # 4. 极简三键底栏（设置 / 隐藏 / 退出）
        foot = QHBoxLayout()
        foot.setContentsMargins(0, 0, 0, 0)
        foot.setSpacing(4)

        self.btn_settings = QPushButton(" 设置", self.shell)
        self.btn_hide = QPushButton(" 隐藏", self.shell)
        self.btn_quit = QPushButton(" 退出", self.shell)
        for fb in (self.btn_settings, self.btn_hide, self.btn_quit):
            fb.setCursor(Qt.CursorShape.PointingHandCursor)
            fb.setFixedHeight(28)
            foot.addWidget(fb, 1)

        self.btn_settings.clicked.connect(self._emit_settings)
        self.btn_hide.clicked.connect(self._emit_visible)
        self.btn_quit.clicked.connect(self._emit_quit)
        root.addLayout(foot)

        outer.addWidget(self.shell)
        self.set_theme("snow_blue")

    def set_theme(self, theme_name: str):
        self._theme_name = str(theme_name or "snow_blue")
        self._theme = get_theme(self._theme_name)
        t = self._theme

        self.shell.setStyleSheet(
            f"QFrame#QuickMenuShell {{ background: {t['card']}; border: 1px solid {t['border']}; border-radius: 14px; }}"
        )

        self.lbl_avatar.setPixmap(_build_circular_avatar(self.assets, 26, t["accent_soft"], t["border"]))
        self.lbl_name.setStyleSheet(f"color: {t['text']}; background: transparent;")
        self._refresh_lock_state()

        core_qss = (
            f"QPushButton#QuickCoreCard {{ background: {t['bg']}; border: 1px solid {t['border']}; border-radius: 10px; }}"
            f"QPushButton#QuickCoreCard:hover {{ background: {t['accent_soft']}; border-color: {t['accent']}; }}"
        )
        for ic_name, btn in self._core_btns:
            btn.setStyleSheet(core_qss)
            btn._badge.setStyleSheet(
                f"background: {t['accent_soft']}; border-radius: 7px;"
            )
            btn._badge.setPixmap(make_icon(ic_name, t["accent"], 14).pixmap(14, 14))
            btn._tx.setStyleSheet(f"color: {t['text']}; background: transparent;")

        div_qss = f"background: {t['border']}; border: none;"
        self._div1.setStyleSheet(div_qss)
        self._div2.setStyleSheet(div_qss)

        row_qss = (
            f"QPushButton#QuickCmdRow {{ background: transparent; border: none; border-radius: 8px; }}"
            f"QPushButton#QuickCmdRow:hover {{ background: {t['card_alt']}; }}"
        )
        for ic_name, rb in self._cmd_rows:
            rb.setStyleSheet(row_qss)
            rb._ic.setStyleSheet("background: transparent;")
            rb._ic.setPixmap(make_icon(ic_name, t["text_muted"], 14).pixmap(14, 14))
            rb._tx.setStyleSheet(f"color: {t['text']}; background: transparent;")
            rb._ht.setStyleSheet(f"color: {t['text_muted']}; background: transparent;")

        foot_qss = (
            f"QPushButton {{ background: transparent; color: {t['text_muted']}; border: none;"
            f" border-radius: 7px; font-size: 8.6pt; padding: 0 4px; }}"
            f"QPushButton:hover {{ background: {t['card_alt']}; color: {t['text']}; }}"
        )
        self.btn_settings.setIcon(make_icon("sliders", t["text_muted"], 13))
        self.btn_settings.setStyleSheet(foot_qss)
        self.btn_hide.setIcon(make_icon("eye", t["text_muted"], 13))
        self.btn_hide.setStyleSheet(foot_qss)

        quit_hover_bg = "#3B1D24" if t.get("is_dark") else "#FEF2F2"
        self.btn_quit.setIcon(make_icon("power", t["text_muted"], 13))
        self.btn_quit.setStyleSheet(
            f"QPushButton {{ background: transparent; color: {t['text_muted']}; border: none;"
            f" border-radius: 7px; font-size: 8.6pt; padding: 0 4px; }}"
            f"QPushButton:hover {{ background: {quit_hover_bg}; color: {t['danger']}; }}"
        )
        self.update()

    def _refresh_lock_state(self):
        t = self._theme
        if self._locked:
            self.lbl_status.setText("已锁定")
            self.lbl_status.setStyleSheet(
                f"background: {t['accent_soft']}; color: {t['accent']}; border-radius: 6px; padding: 2px 7px;"
            )
            self.btn_lock.setIcon(make_icon("lock", t["accent"], 13))
            self.btn_lock.setStyleSheet(
                f"QPushButton {{ background: {t['accent_soft']}; border: none; border-radius: 7px; }}"
                f"QPushButton:hover {{ background: {t['card_alt']}; }}"
            )
            self.btn_lock.setToolTip("当前已锁定位置，点击解锁")
        else:
            self.lbl_status.setText("自由活动")
            self.lbl_status.setStyleSheet(
                f"background: {t['card_alt']}; color: {t['text_muted']}; border-radius: 6px; padding: 2px 7px;"
            )
            self.btn_lock.setIcon(make_icon("lock", t["text_muted"], 13))
            self.btn_lock.setStyleSheet(
                f"QPushButton {{ background: transparent; border: none; border-radius: 7px; }}"
                f"QPushButton:hover {{ background: {t['card_alt']}; }}"
            )
            self.btn_lock.setToolTip("锁定真白当前桌面位置")

    def popup_at(
        self,
        global_pos: QPoint,
        locked: bool = False,
        anchor_rect: Optional[QRect] = None,
    ):
        self._locked = bool(locked)
        self._refresh_lock_state()
        self.adjustSize()

        ref_pt = anchor_rect.center() if anchor_rect is not None else global_pos
        scr_obj = QGuiApplication.screenAt(ref_pt) or self.screen() or QGuiApplication.primaryScreen()
        screen_rect = scr_obj.availableGeometry() if scr_obj is not None else None

        if anchor_rect is not None and not anchor_rect.isEmpty():
            target = compute_non_overlapping_menu_pos(anchor_rect, self.size(), screen_rect, gap=8)
        else:
            virtual_anchor = QRect(global_pos.x() - 2, global_pos.y() - 2, 4, 4)
            target = compute_non_overlapping_menu_pos(virtual_anchor, self.size(), screen_rect, gap=8)

        self.move(target)
        self.show()
        self.raise_()
        self.activateWindow()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self.hide()
            event.accept()
            return
        super().keyPressEvent(event)

    def _emit_chat_window(self):
        self.hide()
        self.open_chat_window.emit()

    def _emit_chat_bar(self):
        self.hide()
        self.open_chat_bar.emit()

    def _emit_notes(self):
        self.hide()
        self.open_notes.emit()

    def _emit_timer(self):
        self.hide()
        self.open_timer.emit()

    def _emit_screenshot(self):
        self.hide()
        self.start_region_screenshot.emit()

    def _emit_skill(self, name: str, args: dict):
        self.hide()
        self.run_quick_skill.emit(name, args)

    def _emit_toggle_lock(self):
        self._locked = not self._locked
        self.hide()
        self.toggle_lock.emit(self._locked)

    def _emit_settings(self):
        self.hide()
        self.open_settings.emit()

    def _emit_visible(self):
        self.hide()
        self.toggle_visible.emit()

    def _emit_quit(self):
        self.hide()
        self.request_quit.emit()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        for inset, alpha, rad in ((2, 6, 18), (4, 10, 16), (6, 14, 15)):
            p.setBrush(QColor(15, 23, 42, alpha))
            p.drawRoundedRect(
                inset,
                inset + 1,
                self.width() - inset * 2,
                self.height() - inset * 2,
                rad,
                rad,
            )
