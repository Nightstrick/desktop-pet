"""真白右键精致指挥浮盘 —— 柔和渐变顶栏、清晰字号层级、胶囊快捷徽章与严格人物避让。"""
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

from pet.paths import UI_ASSETS
from pet.services.tts_service import TTS_LANG_BADGES, normalize_tts_language
from pet.ui.icons import make_icon, make_icon_pixmap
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


def _build_circular_avatar(
    asset_manager,
    size: int,
    bg_hex: str,
    border_hex: str,
    dpr: float = 2.0,
) -> QPixmap:
    """高分屏 2x DPR 渲染真白圆形 Q 版头像：优先加载 assets/ui/mashiro_avatar.png，其次高清裁切真白面部。"""
    phys = max(32, int(round(size * dpr)))
    out = QPixmap(phys, phys)
    out.fill(Qt.GlobalColor.transparent)

    src = None
    is_dedicated_avatar = False
    custom_avatar_path = UI_ASSETS / "mashiro_avatar.png"
    if custom_avatar_path.exists():
        pm_custom = QPixmap(str(custom_avatar_path))
        if not pm_custom.isNull():
            src = pm_custom
            is_dedicated_avatar = True

    if src is None and asset_manager is not None:
        try:
            # 注意 dpr=1.0 获取原始物理像素，避免 drawPixmap 受源图 DPR 影响缩成左上角 1/4
            src = asset_manager.get_preview_pixmap("idle", 256, dpr=1.0)
        except Exception:
            src = None
        if src is None or src.isNull():
            try:
                clip = asset_manager.get("idle")
                if clip and clip.frames:
                    src = clip.frames[0]
            except Exception:
                src = None

    p = QPainter(out)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)

    pad = max(2.0, 1.4 * dpr)
    clip_path = QPainterPath()
    clip_path.addEllipse(QRectF(pad, pad, phys - pad * 2.0, phys - pad * 2.0))
    p.fillPath(clip_path, QColor(bg_hex))

    if src is not None and not src.isNull():
        sw, sh = src.width(), src.height()
        inner = max(16, int(round(phys - pad * 2.0)))
        if is_dedicated_avatar:
            cropped = src
        else:
            # 从全身 Q 版立绘紧贴面部与蝴蝶结发带居中裁切，确保圆框饱满清晰
            crop = QRect(int(sw * 0.24), int(sh * 0.11), int(sw * 0.52), int(sh * 0.52))
            cropped = src.copy(crop)
        head = cropped.scaled(
            inner,
            inner,
            Qt.AspectRatioMode.KeepAspectRatioByExpanding,
            Qt.TransformationMode.SmoothTransformation,
        )
        # 显式归零为 1.0 DPR，确保按物理像素居中铺满 out 画布
        head.setDevicePixelRatio(1.0)
        p.save()
        p.setClipPath(clip_path)
        ox = (phys - head.width()) // 2
        oy = (phys - head.height()) // 2
        p.drawPixmap(ox, oy, head)
        p.restore()

    ring_w = max(1.5, 1.3 * dpr)
    p.setPen(QPen(QColor(border_hex), ring_w))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawEllipse(QRectF(ring_w, ring_w, phys - ring_w * 2.0, phys - ring_w * 2.0))
    p.end()
    out.setDevicePixelRatio(dpr)
    return out


def _ui_font(pt: float, weight: QFont.Weight = QFont.Weight.Normal) -> QFont:
    f = QFont("Microsoft YaHei")
    f.setPointSizeF(float(pt))
    f.setWeight(weight)
    return f


class PetQuickMenu(QWidget):
    """精致卡片式右键指挥浮盘：渐变身份顶栏、主次分明功能卡、键帽快捷清单与三键底栏。"""

    open_chat_window = Signal()
    open_chat_bar = Signal()
    open_notes = Signal()
    open_timer = Signal()
    start_region_screenshot = Signal()
    run_quick_skill = Signal(str, dict)
    toggle_tts = Signal(bool)
    cycle_tts_language = Signal(str)
    toggle_lock = Signal(bool)
    open_settings = Signal()
    toggle_visible = Signal()
    request_quit = Signal()

    def __init__(self, asset_manager=None, parent=None):
        super().__init__(parent)
        self.assets = asset_manager
        self._theme_name = "snow_blue"
        self._theme = get_theme("snow_blue")
        self._pet_name = "真白"
        self._locked = False
        self._tts_enabled = False
        self._tts_lang = "zh"

        self.setWindowFlags(
            Qt.WindowType.Popup
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.NoDropShadowWindowHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setFixedWidth(348)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(10, 10, 10, 10)
        outer.setSpacing(0)

        self.shell = QFrame(self)
        self.shell.setObjectName("QuickMenuShell")
        self.shell.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        shell_lay = QVBoxLayout(self.shell)
        shell_lay.setContentsMargins(0, 0, 0, 0)
        shell_lay.setSpacing(0)

        # ------------------------------------------------------------------
        # 1. 柔和渐变身份顶栏（高清头像 + 名字/状态双行 + 统一胶囊控制坞）
        # ------------------------------------------------------------------
        self.header = QFrame(self.shell)
        self.header.setObjectName("QuickMenuHeader")
        self.header.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        hdr = QHBoxLayout(self.header)
        hdr.setContentsMargins(14, 13, 12, 13)
        hdr.setSpacing(11)

        self.lbl_avatar = QLabel(self.header)
        self.lbl_avatar.setFixedSize(42, 42)
        self.lbl_avatar.setStyleSheet("background: transparent;")

        id_col = QVBoxLayout()
        id_col.setContentsMargins(0, 0, 0, 0)
        id_col.setSpacing(3)

        self.lbl_name = QLabel(self._pet_name, self.header)
        self.lbl_name.setFont(_ui_font(12.2, QFont.Weight.Bold))

        self.lbl_status = QLabel("● 自由活动", self.header)
        self.lbl_status.setFont(_ui_font(9.0))

        id_col.addWidget(self.lbl_name)
        id_col.addWidget(self.lbl_status)

        # 统一质感的右侧三键迷你控制坞（语种 / 语音 / 锁定）
        self.ctrl_dock = QFrame(self.header)
        self.ctrl_dock.setObjectName("QuickCtrlDock")
        self.ctrl_dock.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        dock_lay = QHBoxLayout(self.ctrl_dock)
        dock_lay.setContentsMargins(3, 3, 3, 3)
        dock_lay.setSpacing(2)

        self.btn_lang = QPushButton("中", self.ctrl_dock)
        self.btn_lang.setFixedSize(34, 29)
        self.btn_lang.setFont(_ui_font(9.5, QFont.Weight.Bold))
        self.btn_lang.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_lang.setToolTip("切换语音语言（中文 / 日语 / 英语）")
        self.btn_lang.clicked.connect(self._emit_cycle_lang)

        self.btn_tts = QPushButton("", self.ctrl_dock)
        self.btn_tts.setFixedSize(31, 29)
        self.btn_tts.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_tts.setToolTip("开启 / 关闭真白语音播报")
        self.btn_tts.clicked.connect(self._emit_toggle_tts)

        self.btn_lock = QPushButton("", self.ctrl_dock)
        self.btn_lock.setFixedSize(31, 29)
        self.btn_lock.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_lock.setToolTip("锁定 / 解锁桌面位置")
        self.btn_lock.clicked.connect(self._emit_toggle_lock)

        dock_lay.addWidget(self.btn_lang)
        dock_lay.addWidget(self.btn_tts)
        dock_lay.addWidget(self.btn_lock)

        hdr.addWidget(self.lbl_avatar)
        hdr.addLayout(id_col, 1)
        hdr.addWidget(self.ctrl_dock)
        shell_lay.addWidget(self.header)

        # ------------------------------------------------------------------
        # 2. 主体区：2×2 分层功能卡 + 嵌入式快捷工具清单
        # ------------------------------------------------------------------
        body = QWidget(self.shell)
        body.setStyleSheet("background: transparent;")
        body_lay = QVBoxLayout(body)
        body_lay.setContentsMargins(12, 11, 12, 11)
        body_lay.setSpacing(10)

        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(8)
        self._core_btns: list[tuple[str, str, QPushButton]] = []
        core_defs = [
            ("chat", "primary", "连续对话", "多轮聊天", self._emit_chat_window),
            ("calendar", "amber", "记事日程", "待办提醒", self._emit_notes),
            ("camera", "sky", "框选截图", "贴图复制", self._emit_screenshot),
            ("clock", "emerald", "专注计时", "番茄倒数", self._emit_timer),
        ]
        for idx, (ic_name, tone, title, subtitle, cb) in enumerate(core_defs):
            btn = QPushButton(body)
            btn.setObjectName("QuickCorePrimary" if tone == "primary" else "QuickCoreCard")
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setFixedHeight(64)

            bl = QHBoxLayout(btn)
            bl.setContentsMargins(11, 8, 9, 8)
            bl.setSpacing(10)

            badge = QLabel(btn)
            badge.setFixedSize(36, 36)
            badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
            badge.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

            tcol = QVBoxLayout()
            tcol.setContentsMargins(0, 0, 0, 0)
            tcol.setSpacing(2)

            tx = QLabel(title, btn)
            tx.setFont(_ui_font(10.8, QFont.Weight.Bold))
            tx.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

            sub = QLabel(subtitle, btn)
            sub.setFont(_ui_font(9.0))
            sub.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

            tcol.addWidget(tx)
            tcol.addWidget(sub)

            bl.addWidget(badge, 0, Qt.AlignmentFlag.AlignVCenter)
            bl.addLayout(tcol, 1)
            btn._badge = badge
            btn._tx = tx
            btn._sub = sub
            btn.clicked.connect(cb)
            grid.addWidget(btn, idx // 2, idx % 2)
            self._core_btns.append((ic_name, tone, btn))
        body_lay.addLayout(grid)

        # 嵌入式快捷工具分组卡（更清晰的层次与键帽徽章）
        self.cmd_group = QFrame(body)
        self.cmd_group.setObjectName("QuickCmdGroup")
        self.cmd_group.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        cmd_box = QVBoxLayout(self.cmd_group)
        cmd_box.setContentsMargins(5, 5, 5, 5)
        cmd_box.setSpacing(2)

        self._cmd_rows: list[tuple[str, QPushButton]] = []
        cmd_defs = [
            ("edit", "快捷输入条", "双击", self._emit_chat_bar),
            ("wifi", "连接校园网", "SNNU", lambda: self._emit_skill("connect_campus_wifi", {})),
            ("cpu", "电脑状态", "监控", lambda: self._emit_skill("system_status", {})),
            ("home", "显示桌面", "Win+D", lambda: self._emit_skill("show_desktop", {})),
        ]
        for ic_name, label, hint, cb in cmd_defs:
            row_btn = QPushButton(self.cmd_group)
            row_btn.setObjectName("QuickCmdRow")
            row_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            row_btn.setFixedHeight(38)

            rl = QHBoxLayout(row_btn)
            rl.setContentsMargins(7, 0, 8, 0)
            rl.setSpacing(10)

            ic_l = QLabel(row_btn)
            ic_l.setFixedSize(26, 26)
            ic_l.setAlignment(Qt.AlignmentFlag.AlignCenter)
            ic_l.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

            tx_l = QLabel(label, row_btn)
            tx_l.setFont(_ui_font(10.5, QFont.Weight.DemiBold))
            tx_l.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

            ht_l = QLabel(hint, row_btn)
            ht_l.setFont(_ui_font(9.0))
            ht_l.setFixedHeight(23)
            ht_l.setAlignment(Qt.AlignmentFlag.AlignCenter)
            ht_l.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

            rl.addWidget(ic_l, 0, Qt.AlignmentFlag.AlignVCenter)
            rl.addWidget(tx_l, 1, Qt.AlignmentFlag.AlignVCenter)
            rl.addWidget(ht_l, 0, Qt.AlignmentFlag.AlignVCenter)
            row_btn._ic = ic_l
            row_btn._tx = tx_l
            row_btn._ht = ht_l
            row_btn.clicked.connect(cb)
            cmd_box.addWidget(row_btn)
            self._cmd_rows.append((ic_name, row_btn))
        body_lay.addWidget(self.cmd_group)
        shell_lay.addWidget(body)

        # ------------------------------------------------------------------
        # 3. 柔和底栏（设置 / 隐藏 / 退出，饱满触控区与清晰大字号）
        # ------------------------------------------------------------------
        self.footer = QFrame(self.shell)
        self.footer.setObjectName("QuickMenuFooter")
        self.footer.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        foot = QHBoxLayout(self.footer)
        foot.setContentsMargins(10, 6, 10, 7)
        foot.setSpacing(6)

        self.btn_settings = QPushButton(" 设置", self.footer)
        self.btn_hide = QPushButton(" 隐藏", self.footer)
        self.btn_quit = QPushButton(" 退出", self.footer)
        for fb in (self.btn_settings, self.btn_hide, self.btn_quit):
            fb.setCursor(Qt.CursorShape.PointingHandCursor)
            fb.setFont(_ui_font(10.2, QFont.Weight.DemiBold))
            fb.setFixedHeight(34)
            fb.setIconSize(QSize(15, 15))
            foot.addWidget(fb, 1)

        self.btn_settings.clicked.connect(self._emit_settings)
        self.btn_hide.clicked.connect(self._emit_visible)
        self.btn_quit.clicked.connect(self._emit_quit)
        shell_lay.addWidget(self.footer)

        outer.addWidget(self.shell)
        self.set_theme("snow_blue")

    def set_pet_name(self, name: str):
        self._pet_name = str(name or "真白").strip() or "真白"
        self.lbl_name.setText(self._pet_name)

    def _header_gradient(self, t: dict) -> tuple[str, str]:
        name = self._theme_name
        if name == "sakura":
            return "#FBEAF0", "#FFF9FB"
        if name == "midnight":
            return "#232A3C", "#1B1F27"
        if name == "starlight":
            return "#ECEAF8", "#FAF7F2"
        return "#ECF1FF", "#FAFBFF"

    def _card_tone_colors(self, tone: str, t: dict) -> tuple[str, str]:
        """为 4 张核心卡返回克制和谐的 (图标徽章底色, 图标色)。"""
        dark = bool(t.get("is_dark"))
        if tone == "primary":
            return t["accent"], "#FFFFFF"
        if tone == "amber":
            return ("#342815", "#FBBF24") if dark else ("#FEF3C7", "#D97706")
        if tone == "sky":
            return ("#1B2A44", "#60A5FA") if dark else ("#EBF3FF", "#3B82F6")
        if tone == "emerald":
            return ("#152F27", "#34D399") if dark else ("#E8F8F0", "#059669")
        return t["accent_soft"], t["accent"]

    def set_theme(self, theme_name: str):
        self._theme_name = str(theme_name or "snow_blue")
        self._theme = get_theme(self._theme_name)
        t = self._theme
        dark = bool(t.get("is_dark"))

        self.shell.setStyleSheet(
            f"QFrame#QuickMenuShell {{ background: {t['card']}; border: 1px solid {t['border']}; border-radius: 16px; }}"
        )

        g0, g1 = self._header_gradient(t)
        self.header.setStyleSheet(
            f"QFrame#QuickMenuHeader {{"
            f" background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 {g0}, stop:1 {g1});"
            f" border-bottom: 1px solid {t['border']};"
            f" border-top-left-radius: 15px; border-top-right-radius: 15px;"
            f"}}"
        )
        dock_bg = t["bg"] if dark else t["card"]
        self.ctrl_dock.setStyleSheet(
            f"QFrame#QuickCtrlDock {{ background: {dock_bg}; border: 1px solid {t['border']}; border-radius: 10px; }}"
        )

        avatar_ring = t["accent"] if not dark else t["border"]
        self.lbl_avatar.setPixmap(
            _build_circular_avatar(self.assets, 42, t["card"], avatar_ring, dpr=2.0)
        )
        self.lbl_name.setStyleSheet(f"color: {t['text']}; background: transparent;")
        self._refresh_lock_state()

        # 2×2 核心功能卡片（首卡轻强调，其余三卡柔和协调）
        primary_bg = "#212A42" if dark else t["accent_soft"]
        primary_hover = "#273352" if dark else g0
        primary_border = t["accent"] if dark else t["border"]
        primary_qss = (
            f"QPushButton#QuickCorePrimary {{"
            f" background: {primary_bg}; border: 1px solid {primary_border}; border-radius: 12px; }}"
            f"QPushButton#QuickCorePrimary:hover {{"
            f" background: {primary_hover}; border: 1.5px solid {t['accent']}; }}"
        )
        normal_qss = (
            f"QPushButton#QuickCoreCard {{"
            f" background: {t['bg']}; border: 1px solid {t['border']}; border-radius: 12px; }}"
            f"QPushButton#QuickCoreCard:hover {{"
            f" background: {t['accent_soft']}; border: 1.5px solid {t['accent']}; }}"
        )
        for ic_name, tone, btn in self._core_btns:
            btn.setStyleSheet(primary_qss if tone == "primary" else normal_qss)
            b_bg, b_fg = self._card_tone_colors(tone, t)
            btn._badge.setStyleSheet(f"background: {b_bg}; border-radius: 9px;")
            btn._badge.setPixmap(make_icon_pixmap(ic_name, b_fg, 17, dpr=2.0))
            btn._tx.setStyleSheet(f"color: {t['text']}; background: transparent;")
            btn._sub.setStyleSheet(f"color: {t['text_muted']}; background: transparent;")

        # 嵌入式快捷工具清单
        grp_bg = t["sidebar"] if dark else t["bg"]
        self.cmd_group.setStyleSheet(
            f"QFrame#QuickCmdGroup {{ background: {grp_bg}; border: 1px solid {t['border']}; border-radius: 12px; }}"
        )
        row_hover = t["card_alt"] if dark else t["card"]
        row_qss = (
            f"QPushButton#QuickCmdRow {{ background: transparent; border: 1px solid transparent; border-radius: 8px; }}"
            f"QPushButton#QuickCmdRow:hover {{ background: {row_hover}; border-color: {t['border']}; }}"
        )
        ic_chip_bg = t["card_alt"] if dark else t["accent_soft"]
        kbd_bg = t["card"]
        for ic_name, rb in self._cmd_rows:
            rb.setStyleSheet(row_qss)
            rb._ic.setStyleSheet(
                f"background: {ic_chip_bg}; border: none; border-radius: 8px;"
            )
            rb._ic.setPixmap(make_icon_pixmap(ic_name, t["accent"], 14, dpr=2.0))
            rb._tx.setStyleSheet(f"color: {t['text']}; background: transparent;")
            rb._ht.setStyleSheet(
                f"background: {kbd_bg}; color: {t['text_muted']}; border: 1px solid {t['border']};"
                f" border-radius: 6px; padding: 0px 8px;"
            )

        # 底栏
        self.footer.setStyleSheet(
            f"QFrame#QuickMenuFooter {{"
            f" background: {t['bg']};"
            f" border-top: 1px solid {t['border']};"
            f" border-bottom-left-radius: 15px; border-bottom-right-radius: 15px;"
            f"}}"
        )
        foot_qss = (
            f"QPushButton {{ background: transparent; color: {t['text']}; border: 1px solid transparent;"
            f" border-radius: 8px; padding: 0 6px; }}"
            f"QPushButton:hover {{ background: {t['card']}; border-color: {t['border']}; color: {t['accent']}; }}"
        )
        self.btn_settings.setIcon(make_icon("sliders", t["text_muted"], 15))
        self.btn_settings.setStyleSheet(foot_qss)
        self.btn_hide.setIcon(make_icon("eye", t["text_muted"], 15))
        self.btn_hide.setStyleSheet(foot_qss)

        quit_hover_bg = "#3B1D24" if dark else "#FFF1F2"
        quit_hover_bd = "#7F1D1D" if dark else "#FECDD3"
        self.btn_quit.setIcon(make_icon("power", t["danger"], 15))
        self.btn_quit.setStyleSheet(
            f"QPushButton {{ background: transparent; color: {t['text_muted']}; border: 1px solid transparent;"
            f" border-radius: 8px; padding: 0 6px; }}"
            f"QPushButton:hover {{ background: {quit_hover_bg}; border-color: {quit_hover_bd}; color: {t['danger']}; }}"
        )
        self.update()

    def _refresh_lock_state(self):
        t = self._theme
        if self._locked:
            self.lbl_status.setText("● 已锁定位置")
            self.lbl_status.setStyleSheet(f"color: {t['accent']}; background: transparent;")
            self.btn_lock.setIcon(make_icon("lock", "#FFFFFF", 14))
            self.btn_lock.setStyleSheet(
                f"QPushButton {{ background: {t['accent']}; border: none; border-radius: 7px; }}"
                f"QPushButton:hover {{ background: {t['accent_hover']}; }}"
            )
            self.btn_lock.setToolTip("当前已锁定位置，点击解锁")
        else:
            self.lbl_status.setText("● 自由活动")
            self.lbl_status.setStyleSheet(f"color: {t['text_muted']}; background: transparent;")
            self.btn_lock.setIcon(make_icon("lock", t["text_muted"], 14))
            self.btn_lock.setStyleSheet(
                f"QPushButton {{ background: transparent; border: none; border-radius: 7px; }}"
                f"QPushButton:hover {{ background: {t['card_alt']}; }}"
            )
            self.btn_lock.setToolTip("锁定真白当前桌面位置")

        lang_key = normalize_tts_language(self._tts_lang)
        self.btn_lang.setText(TTS_LANG_BADGES.get(lang_key, "中"))
        lang_names = {"zh": "中文", "ja": "日本語", "en": "English"}
        self.btn_lang.setToolTip(f"当前语音语言：{lang_names.get(lang_key, '中文')}（点击切换 中/日/EN）")
        if self._tts_enabled:
            self.btn_lang.setStyleSheet(
                f"QPushButton {{ background: {t['accent_soft']}; color: {t['accent']}; border: none; border-radius: 7px; }}"
                f"QPushButton:hover {{ background: {t['card_alt']}; }}"
            )
            self.btn_tts.setIcon(make_icon("volume", "#FFFFFF", 14))
            self.btn_tts.setStyleSheet(
                f"QPushButton {{ background: {t['accent']}; border: none; border-radius: 7px; }}"
                f"QPushButton:hover {{ background: {t['accent_hover']}; }}"
            )
            self.btn_tts.setToolTip("真白语音已开启，点击关闭")
        else:
            self.btn_lang.setStyleSheet(
                f"QPushButton {{ background: transparent; color: {t['text_muted']}; border: none; border-radius: 7px; }}"
                f"QPushButton:hover {{ background: {t['card_alt']}; color: {t['text']}; }}"
            )
            self.btn_tts.setIcon(make_icon("volume_off", t["text_muted"], 14))
            self.btn_tts.setStyleSheet(
                f"QPushButton {{ background: transparent; border: none; border-radius: 7px; }}"
                f"QPushButton:hover {{ background: {t['card_alt']}; }}"
            )
            self.btn_tts.setToolTip("真白语音已关闭，点击开启")

    def popup_at(
        self,
        global_pos: QPoint,
        locked: bool = False,
        anchor_rect: Optional[QRect] = None,
        tts_enabled: bool = False,
        tts_language: str = "zh",
    ):
        self._locked = bool(locked)
        self._tts_enabled = bool(tts_enabled)
        self._tts_lang = normalize_tts_language(tts_language)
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

    def _emit_cycle_lang(self):
        order = ("zh", "ja", "en")
        cur = normalize_tts_language(self._tts_lang)
        nxt = order[(order.index(cur) + 1) % len(order)]
        self._tts_lang = nxt
        self._refresh_lock_state()
        self.cycle_tts_language.emit(nxt)

    def _emit_toggle_tts(self):
        self._tts_enabled = not self._tts_enabled
        self.hide()
        self.toggle_tts.emit(self._tts_enabled)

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
        shadow_rgb = (6, 8, 16) if self._theme.get("is_dark") else (15, 23, 42)
        for inset, alpha, rad in ((2, 5, 21), (4, 8, 19), (6, 12, 18), (8, 16, 17)):
            p.setBrush(QColor(shadow_rgb[0], shadow_rgb[1], shadow_rgb[2], alpha))
            p.drawRoundedRect(
                inset,
                inset + 2,
                self.width() - inset * 2,
                self.height() - inset * 2,
                rad,
                rad,
            )
