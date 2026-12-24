"""真白右键「双轨星环 · 舒展顶空」浮盘（B2-3）—— 无图标纯排版新月花瓣、内轨卫星、底部双拼底座、四主题与左右自动镜像。"""
import time
from typing import Optional

from PySide6.QtCore import QPoint, QPointF, QRect, QRectF, QSize, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetricsF,
    QGuiApplication,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
)
from PySide6.QtWidgets import QToolTip, QWidget

from pet.services.tts_service import TTS_LANG_BADGES, normalize_tts_language
from pet.ui.theme import (
    get_theme,
    make_ui_font,
    normalize_ui_font_key,
    normalize_ui_font_scale,
)


def compute_non_overlapping_menu_pos(
    anchor_rect: QRect,
    menu_size: QSize,
    screen_rect: Optional[QRect],
    gap: int = 2,
) -> QPoint:
    """在保证完全不与角色可见外接矩形相交的前提下，贴近角色左右侧并垂直居中对齐人物身形。"""
    mw, mh = max(1, menu_size.width()), max(1, menu_size.height())
    # 垂直居中对齐角色身形（微微下偏 8px，让真白头顶发带完全透气留白）
    pref_y = anchor_rect.center().y() - mh // 2 + 8
    pref_x = anchor_rect.center().x() - mw // 2

    if screen_rect is None:
        return QPoint(anchor_rect.right() + gap, pref_y)

    margin = 6
    min_x = screen_rect.left() + margin
    max_x = max(min_x, screen_rect.right() - mw - margin)
    min_y = screen_rect.top() + margin
    max_y = max(min_y, screen_rect.bottom() - mh - margin)

    clamped_y = max(min_y, min(pref_y, max_y))
    clamped_x = max(min_x, min(pref_x, max_x))

    # 优先选空间更宽裕的左右侧（靠近屏幕右半区优先停靠角色左侧，靠近左半区优先停靠右侧）
    space_left = anchor_rect.left() - screen_rect.left()
    space_right = screen_rect.right() - anchor_rect.right()
    if space_left > space_right + 40:
        side_order = [
            QPoint(anchor_rect.left() - mw - gap, clamped_y),
            QPoint(anchor_rect.right() + gap, clamped_y),
        ]
    else:
        side_order = [
            QPoint(anchor_rect.right() + gap, clamped_y),
            QPoint(anchor_rect.left() - mw - gap, clamped_y),
        ]

    candidates = [
        *side_order,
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


def _ui_font(
    pt: float,
    weight: QFont.Weight = QFont.Weight.Bold,
    family: str = "",
    *,
    ls: float = 0.0,
    font_key: str = "noto_sans",
    scale_key: str = "normal",
) -> QFont:
    return make_ui_font(
        pt,
        weight=weight,
        ls=ls,
        font_key=font_key,
        scale_key=scale_key,
        family_override=family,
    )


def _orbit_palette(theme_name: str) -> dict:
    """为 4 套主题定制 B2-3 双轨星环的专属柔彩与玻璃质感色板。"""
    t = get_theme(theme_name)
    is_dark = bool(t.get("is_dark"))
    if theme_name == "snow_blue":
        return {
            "is_dark": False,
            "hero_c1": "#547EE0",
            "hero_c2": "#3B62C6",
            "voice_c1": "#547EE0",
            "voice_c2": "#4168CA",
            "lang_bg": "#EBF2FF",
            "lang_fg": "#3B62C6",
            "rail_c1": QColor(96, 146, 232, 42),
            "rail_c2": QColor(88, 128, 224, 162),
            "rail_c3": QColor(64, 176, 152, 42),
            "node": QColor(92, 134, 226, 195),
            "pill_bg": QColor(255, 255, 255, 238),
            "pill_bg_hover": QColor(246, 249, 255, 248),
            "pill_border": QColor(210, 222, 242, 228),
            "text": "#1F2636",
            "text_sub": "#58657E",
            "dot_sep": "#D0DAE8",
            "danger": "#D1495B",
            "petals": {
                "notes": ("#D67432", "#FFFEFC", "#FFF4E8", "#F4DFC8"),
                "shot": ("#2B74BF", "#FDFFFF", "#ECF6FF", "#CBE3FA"),
                "timer": ("#248C68", "#FCFFFD", "#EBF9F2", "#C6EBDA"),
            },
            "moons": {
                "campus": "#4F78D8",
                "status": "#0284C7",
                "desktop": "#0D9488",
            },
        }
    if theme_name in ("obsidian", "midnight"):
        return {
            "is_dark": True,
            "hero_c1": "#5B7CFA",
            "hero_c2": "#425ED4",
            "voice_c1": "#5B7CFA",
            "voice_c2": "#4663D8",
            "lang_bg": "rgba(99,130,248,54)",
            "lang_fg": "#C7D7FE",
            "rail_c1": QColor(124, 156, 252, 46),
            "rail_c2": QColor(108, 142, 248, 178),
            "rail_c3": QColor(56, 189, 248, 48),
            "node": QColor(138, 168, 255, 215),
            "pill_bg": QColor(36, 42, 58, 236),
            "pill_bg_hover": QColor(47, 55, 76, 246),
            "pill_border": QColor(255, 255, 255, 42),
            "text": "#F1F5F9",
            "text_sub": "#CBD5E1",
            "dot_sep": "#52607A",
            "danger": "#F87171",
            "petals": {
                "notes": ("#F59E0B", "#293044", "#363142", "#69553A"),
                "shot": ("#38BDF8", "#263046", "#273B52", "#355D7E"),
                "timer": ("#34D399", "#263242", "#253E42", "#316658"),
            },
            "moons": {
                "campus": "#818CF8",
                "status": "#38BDF8",
                "desktop": "#34D399",
            },
        }
    if theme_name == "starlight":
        # 星穹夜语（深邃星夜主瓣 + 温润米白纸感副瓣，严格呼应 theme.py 的 is_dark=False 温润米白定位）
        return {
            "is_dark": False,
            "hero_c1": "#36467A",
            "hero_c2": "#5B7CFA",
            "voice_c1": "#445796",
            "voice_c2": "#5B7CFA",
            "lang_bg": "#EAEFFF",
            "lang_fg": "#3E56B8",
            "rail_c1": QColor(91, 124, 250, 48),
            "rail_c2": QColor(112, 128, 216, 168),
            "rail_c3": QColor(186, 152, 114, 48),
            "node": QColor(96, 122, 224, 200),
            "pill_bg": QColor(255, 252, 246, 246),
            "pill_bg_hover": QColor(248, 244, 255, 252),
            "pill_border": QColor(220, 212, 204, 232),
            "text": "#1F1B2B",
            "text_sub": "#433B52",
            "dot_sep": "#C8C0B8",
            "danger": "#D13F52",
            "petals": {
                "notes": ("#D47C2A", "#FFFEFB", "#FDF4E7", "#ECD9BF"),
                "shot": ("#3B6FD8", "#FDFEFF", "#EEF3FF", "#CDDDF8"),
                "timer": ("#248C68", "#FCFFFD", "#ECF9F3", "#C6E8D8"),
            },
            "moons": {
                "campus": "#5B7CFA",
                "status": "#3B82C4",
                "desktop": "#2A9472",
            },
        }
    # sakura (和纸樱霞 —— 默认典藏)
    return {
        "is_dark": is_dark,
        "hero_c1": "#BC547E",
        "hero_c2": "#8A4D8B",
        "voice_c1": "#C65B84",
        "voice_c2": "#9C4C8A",
        "lang_bg": "#FCEAF2",
        "lang_fg": "#B84A76",
        "rail_c1": QColor(196, 114, 158, 38),
        "rail_c2": QColor(152, 130, 212, 160),
        "rail_c3": QColor(102, 168, 214, 38),
        "node": QColor(156, 128, 212, 192),
        "pill_bg": QColor(255, 255, 255, 236),
        "pill_bg_hover": QColor(255, 248, 252, 248),
        "pill_border": QColor(228, 216, 234, 228),
        "text": "#23202E",
        "text_sub": "#524860",
        "dot_sep": "#DCD4E8",
        "danger": "#C84862",
        "petals": {
            "notes": ("#D67432", "#FFFEFC", "#FFF4E8", "#F4DFC8"),
            "shot": ("#2B74BF", "#FDFFFF", "#EDF6FF", "#CBE3FA"),
            "timer": ("#258C68", "#FCFFFD", "#EBF9F2", "#C6EBDA"),
        },
        "moons": {
            "campus": "#B65382",
            "status": "#3B7BC2",
            "desktop": "#2A906E",
        },
    }


class _TooltipProxy:
    """轻量兼容代理（供外部代码或自动化测试读取语音按钮当前提示文案）。"""

    def __init__(self, getter):
        self._getter = getter

    def toolTip(self) -> str:
        return str(self._getter() or "")


class PetQuickMenu(QWidget):
    """B2-3「舒展顶空 · 双轨星环」右键浮盘：4 片外轨花瓣 + 3 颗内轨卫星 + 底部双拼底座，自动左右镜像且零遮挡人物。"""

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

    # v6 舒展画布尺寸（460 × 352）：饱满大字重 + 宽字距，兼顾清晰呼吸感与零遮挡人物
    CANVAS_W = 460
    CANVAS_H = 352

    def __init__(self, asset_manager=None, parent=None):
        super().__init__(parent)
        self.assets = asset_manager
        self._theme_name = "sakura"
        self._theme = get_theme("sakura")
        self._pal = _orbit_palette("sakura")
        self._font_key = "noto_sans"
        self._scale_key = "normal"
        self._pet_name = "真白"
        self._locked = False
        self._tts_enabled = False
        self._tts_loading = False
        self._tts_lang = "zh"
        self._pending_todos: Optional[int] = None
        self._timer_badge: str = ""
        # side="left" 表示浮盘停靠在人物左侧（卫星朝右紧贴真白）；side="right" 时自动水平镜像
        self._dock_side: str = "left"
        self._last_hidden_ts: float = 0.0

        self._hover_id: str = ""
        self._press_id: str = ""
        self._hit_regions: list[tuple[str, QRectF, str]] = []
        self._layout_cache: dict = {}

        self.setWindowFlags(
            Qt.WindowType.Popup
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.NoDropShadowWindowHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setMouseTracking(True)
        self.setFixedSize(self.CANVAS_W, self.CANVAS_H)

        self.btn_tts = _TooltipProxy(self._voice_tooltip)
        self._rebuild_geometry()

    @property
    def last_hidden_ts(self) -> float:
        return self._last_hidden_ts

    def hideEvent(self, event):
        self._last_hidden_ts = time.monotonic()
        self._hover_id = ""
        self._press_id = ""
        QToolTip.hideText()
        super().hideEvent(event)

    def sizeHint(self) -> QSize:
        return QSize(self.CANVAS_W, self.CANVAS_H)

    def set_pet_name(self, name: str):
        self._pet_name = str(name or "真白").strip() or "真白"
        self.update()

    def set_theme(self, theme_name: str):
        self._theme_name = str(theme_name or "snow_blue")
        self._theme = get_theme(self._theme_name)
        self._pal = _orbit_palette(self._theme_name)
        self.update()

    def set_typography(self, font_key: str = "noto_sans", scale_key: str = "normal"):
        self._font_key = normalize_ui_font_key(font_key)
        self._scale_key = normalize_ui_font_scale(scale_key)
        self.update()

    def set_tts_state(self, enabled: bool, language: str = "", loading: bool = False):
        self._tts_enabled = bool(enabled)
        self._tts_loading = bool(loading)
        if language:
            self._tts_lang = normalize_tts_language(language)
        self._rebuild_geometry()
        self.update()

    def _voice_tooltip(self) -> str:
        if self._tts_loading:
            return "本地语音模型正在启动中…（点击取消并关闭）"
        if self._tts_enabled:
            return f"{self._pet_name}语音已开启（点击关闭并释放本地模型内存）"
        return f"{self._pet_name}语音已关闭（点击开启并拉起本地模型）"

    def _lang_tooltip(self) -> str:
        lang_names = {"zh": "中文", "ja": "日本語", "en": "English"}
        k = normalize_tts_language(self._tts_lang)
        return f"当前语音语言：{lang_names.get(k, '中文')}（点击切换 中 / 日 / EN）"

    def _mx(self, x: float, w: float) -> float:
        """当浮盘停靠在人物右侧时，对几何坐标做精确水平镜像，保证内轨卫星始终贴近人物。"""
        if self._dock_side == "right":
            return float(self.CANVAS_W) - (x + w)
        return x

    def _rebuild_geometry(self):
        """计算 B2-3 v6 舒展双轨星环的全部控件矩形、轨道圆弧与点击命中区。"""
        # 1) 外轨 4 片饱满新月花瓣（以 side="left" 为基准定义，side="right" 自动镜像）
        r_chat = QRectF(self._mx(36, 246), 12, 246, 58)
        r_chat_bar = QRectF(r_chat.right() - 90, r_chat.center().y() - 15.5, 78, 31)
        r_notes = QRectF(self._mx(16, 240), 80, 240, 52)
        r_shot = QRectF(self._mx(16, 240), 142, 240, 52)
        r_timer = QRectF(self._mx(36, 240), 204, 240, 52)

        # 2) 内轨 3 颗卫星胶囊（饱满双行卡片 132×50）
        m1_r = QRectF(self._mx(310, 132), 50, 132, 50)
        m2_r = QRectF(self._mx(296, 132), 126, 132, 50)
        m3_r = QRectF(self._mx(310, 132), 202, 132, 50)

        if self._dock_side == "right":
            m1_dot = QPointF(m1_r.right() + 10, m1_r.center().y())
            m2_dot = QPointF(m2_r.right() + 10, m2_r.center().y())
            m3_dot = QPointF(m3_r.right() + 10, m3_r.center().y())
            arc_rect = QRectF(self.CANVAS_W - (284 + 146), 26, 146, 252)
            arc_start, arc_span = -52 * 16, 104 * 16
        else:
            m1_dot = QPointF(m1_r.left() - 10, m1_r.center().y())
            m2_dot = QPointF(m2_r.left() - 10, m2_r.center().y())
            m3_dot = QPointF(m3_r.left() - 10, m3_r.center().y())
            arc_rect = QRectF(284, 26, 146, 252)
            arc_start, arc_span = 128 * 16, 104 * 16

        # 3) 底部双拼控制底座（46px 高，容纳 10.2–10.4pt Bold 宽字距文字）
        r_dock_l = QRectF(16, 282, 184, 46)
        r_voice = QRectF(r_dock_l.left() + 5, r_dock_l.top() + 5, 128, 36)
        r_lang = QRectF(r_dock_l.right() - 45, r_dock_l.top() + 5, 40, 36)

        r_dock_r = QRectF(208, 282, 236, 46)
        seg_w = r_dock_r.width() / 4.0
        r_lock = QRectF(r_dock_r.left(), r_dock_r.top(), seg_w, r_dock_r.height())
        r_settings = QRectF(r_dock_r.left() + seg_w, r_dock_r.top(), seg_w, r_dock_r.height())
        r_hide = QRectF(r_dock_r.left() + seg_w * 2, r_dock_r.top(), seg_w, r_dock_r.height())
        r_quit = QRectF(r_dock_r.left() + seg_w * 3, r_dock_r.top(), seg_w, r_dock_r.height())

        self._layout_cache = {
            "chat": r_chat,
            "chat_bar": r_chat_bar,
            "notes": r_notes,
            "shot": r_shot,
            "timer": r_timer,
            "campus": m1_r,
            "status": m2_r,
            "desktop": m3_r,
            "dots": (m1_dot, m2_dot, m3_dot),
            "arc_rect": arc_rect,
            "arc_start": arc_start,
            "arc_span": arc_span,
            "dock_l": r_dock_l,
            "voice": r_voice,
            "lang": r_lang,
            "dock_r": r_dock_r,
            "lock": r_lock,
            "settings": r_settings,
            "hide": r_hide,
            "quit": r_quit,
        }

        # 命中检测顺序：内嵌按钮（chat_bar）排在父花瓣（chat）之前
        lock_tip = "当前已锁定桌面位置（点击解锁）" if self._locked else f"锁定{self._pet_name}当前桌面位置"
        self._hit_regions = [
            ("chat_bar", r_chat_bar, "呼出悬浮快捷输入条（也可双击人物或按热键）"),
            ("chat", r_chat, f"打开与{self._pet_name}的连续对话窗口"),
            ("notes", r_notes, "打开日历与便签待办"),
            ("shot", r_shot, "区域框选截图并支持桌面置顶贴图"),
            ("timer", r_timer, "打开专注番茄钟与倒计时"),
            ("campus", m1_r, "一键认证连接 SNNU 校园网（离线可用）"),
            ("status", m2_r, "查看本机 CPU / 内存 / 电量状态"),
            ("desktop", m3_r, "一键最小化全部窗口显示桌面（Win+D）"),
            ("voice", r_voice, self._voice_tooltip()),
            ("lang", r_lang, self._lang_tooltip()),
            ("lock", r_lock, lock_tip),
            ("settings", r_settings, "打开偏好设置中心"),
            ("hide", r_hide, f"暂时隐藏{self._pet_name}到系统托盘"),
            ("quit", r_quit, f"退出{self._pet_name}"),
        ]

    def _hit_test(self, pos: QPointF) -> tuple[str, str]:
        for rid, rect, tip in self._hit_regions:
            if rect.contains(pos):
                return rid, tip
        return "", ""

    # ------------------------------------------------------------------
    # 高质感 QPainter 绘制（无图标纯排版 + 多层柔影 + 悬停微动效）
    # ------------------------------------------------------------------
    @staticmethod
    def _draw_soft_shadow(p: QPainter, rect: QRectF, radius: float, alpha: int = 18, dy: float = 5.5, spread: int = 8):
        p.save()
        p.setPen(Qt.PenStyle.NoPen)
        steps = 5
        for i in range(steps, 0, -1):
            t = i / steps
            pad = spread * t
            a = int(alpha * (1.0 - t) ** 1.7)
            if a <= 0:
                continue
            p.setBrush(QColor(15, 19, 36, a))
            p.drawRoundedRect(
                rect.adjusted(-pad, -pad * 0.25 + dy * t, pad, pad * 0.75 + dy * t),
                radius + pad * 0.4,
                radius + pad * 0.4,
            )
        p.restore()

    def _offset_for_state(self, rid: str, rect: QRectF) -> QRectF:
        if self._press_id == rid:
            return rect.translated(0, 1.0)
        if self._hover_id == rid:
            return rect.translated(0, -1.0)
        return rect

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHints(
            QPainter.RenderHint.Antialiasing
            | QPainter.RenderHint.SmoothPixmapTransform
            | QPainter.RenderHint.TextAntialiasing
        )
        pal = self._pal
        is_dark = bool(pal["is_dark"])
        ly = self._layout_cache

        # 1. 柔和发光星轨弧线
        p.save()
        arc_r: QRectF = ly["arc_rect"]
        rg = QLinearGradient(arc_r.left(), arc_r.top(), arc_r.left(), arc_r.bottom())
        rg.setColorAt(0.0, pal["rail_c1"])
        rg.setColorAt(0.5, pal["rail_c2"])
        rg.setColorAt(1.0, pal["rail_c3"])
        p.setPen(QPen(rg, 1.85))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawArc(arc_r, ly["arc_start"], ly["arc_span"])
        p.restore()

        # 2. 外轨主花瓣 #1：连续对话 + 内嵌「输入条 ↗」
        fk = self._font_key
        sk = self._scale_key
        r_chat = self._offset_for_state("chat", ly["chat"])
        self._draw_soft_shadow(p, r_chat, 29, alpha=42 if is_dark else 24, dy=6.5, spread=9)
        hg = QLinearGradient(r_chat.left(), r_chat.top(), r_chat.right(), r_chat.bottom())
        c1 = QColor(pal["hero_c1"])
        c2 = QColor(pal["hero_c2"])
        if self._hover_id == "chat":
            c1 = c1.lighter(107)
            c2 = c2.lighter(107)
        hg.setColorAt(0.0, c1)
        hg.setColorAt(1.0, c2)
        p.setBrush(hg)
        p.setPen(QPen(QColor(255, 255, 255, 62), 1.0) if is_dark else Qt.PenStyle.NoPen)
        p.drawRoundedRect(r_chat, 29, 29)

        # 左侧微光星芒圆点
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(255, 255, 255, 44))
        p.drawEllipse(QPointF(r_chat.left() + 28, r_chat.center().y()), 13, 13)
        p.setFont(_ui_font(9.6, QFont.Weight.Bold, "Segoe UI"))
        p.setPen(QColor("#FFFFFF"))
        p.drawText(QRectF(r_chat.left() + 15, r_chat.center().y() - 13, 26, 26), Qt.AlignmentFlag.AlignCenter, "✦")

        p.setFont(_ui_font(12.6, QFont.Weight.Bold, ls=1.4, font_key=fk, scale_key=sk))
        p.setPen(QColor("#FFFFFF"))
        p.drawText(QPointF(r_chat.left() + 50, r_chat.center().y() + 5.2), "连续对话")

        # 内嵌二级胶囊「输入条 ↗」
        r_cb = ly["chat_bar"].translated(r_chat.left() - ly["chat"].left(), r_chat.top() - ly["chat"].top())
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(255, 255, 255, 78 if self._hover_id == "chat_bar" else 48))
        p.drawRoundedRect(r_cb, 15.5, 15.5)
        p.setFont(_ui_font(10.0, QFont.Weight.Medium, ls=0.5, font_key=fk, scale_key=sk))
        p.setPen(QColor("#FFFFFF"))
        p.drawText(r_cb, Qt.AlignmentFlag.AlignCenter, "输入条 ↗")

        # 3. 外轨 3 片柔和纤薄花瓣（记事日程 / 框选截图 / 专注计时 —— Bold 700 + 宽字距饱满清晰）
        notes_badge = f"待办 {self._pending_todos:02d}" if (self._pending_todos or 0) > 0 else "待办"
        timer_badge = self._timer_badge or "番茄"
        secondary_specs = [
            ("notes", "记事日程", notes_badge),
            ("shot", "框选截图", "贴图"),
            ("timer", "专注计时", timer_badge),
        ]
        for rid, title, badge in secondary_specs:
            acc, pc1, pc2, pbd = pal["petals"][rid]
            r = self._offset_for_state(rid, ly[rid])
            self._draw_soft_shadow(p, r, 26, alpha=34 if is_dark else 16, dy=5.5, spread=8)
            g = QLinearGradient(r.left(), r.top(), r.right(), r.bottom())
            qc1, qc2 = QColor(pc1), QColor(pc2)
            if self._hover_id == rid:
                qc1 = qc1.lighter(112) if is_dark else qc1
                qc2 = qc2.lighter(116) if is_dark else qc2.darker(103)
            g.setColorAt(0.0, qc1)
            g.setColorAt(1.0, qc2)
            p.setBrush(g)
            p.setPen(QPen(QColor(pbd), 1.15))
            p.drawRoundedRect(r, 26, 26)

            # 左侧纤细竖向色条
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(acc))
            p.drawRoundedRect(QRectF(r.left() + 19, r.center().y() - 10, 4.2, 20), 2.1, 2.1)

            p.setFont(_ui_font(12.0, QFont.Weight.Bold, ls=1.4, font_key=fk, scale_key=sk))
            p.setPen(QColor(pal["text"]))
            p.drawText(QPointF(r.left() + 33, r.center().y() + 5.2), title)

            # 右侧清晰柔色数据徽标
            fb = _ui_font(9.8, QFont.Weight.Bold, ls=0.4, font_key=fk, scale_key=sk)
            p.setFont(fb)
            fm = QFontMetricsF(fb)
            bw = fm.horizontalAdvance(badge) + 22
            br = QRectF(r.right() - 13 - bw, r.center().y() - 13.5, bw, 27)
            bg_t = QColor(acc)
            bg_t.setAlpha(46 if is_dark else 30)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(bg_t)
            p.drawRoundedRect(br, 13.5, 13.5)
            p.setPen(QColor(acc))
            p.drawText(br, Qt.AlignmentFlag.AlignCenter, badge)

        # 4. 内轨 3 颗卫星胶囊（饱满 Bold 700 中文 + 清晰 8.8pt 英文/热键微标）
        moon_specs = [
            ("campus", "校园网", "SNNU", ly["dots"][0]),
            ("status", "电脑状态", "SYSTEM", ly["dots"][1]),
            ("desktop", "显示桌面", "WIN + D", ly["dots"][2]),
        ]
        moon_accents = pal.get("moons", {})
        for rid, label, sub_tag, dot_pt in moon_specs:
            m_acc = moon_accents.get(rid, "#5B7CFA")
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(m_acc) if self._hover_id == rid else pal["node"])
            p.drawEllipse(dot_pt, 4.0 if self._hover_id == rid else 3.5, 4.0 if self._hover_id == rid else 3.5)

            mr = self._offset_for_state(rid, ly[rid])
            self._draw_soft_shadow(p, mr, 18, alpha=30 if is_dark else 15, dy=4.5, spread=6.5)
            p.setBrush(pal["pill_bg_hover"] if self._hover_id == rid else pal["pill_bg"])
            bd_col = QColor(m_acc)
            bd_col.setAlpha(135 if self._hover_id == rid else 60)
            p.setPen(QPen(bd_col if self._hover_id == rid else pal["pill_border"], 1.05))
            p.drawRoundedRect(mr, 18, 18)

            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(m_acc))
            p.drawRoundedRect(QRectF(mr.left() + 12, mr.center().y() - 10, 3.8, 20), 1.9, 1.9)

            p.setFont(_ui_font(11.2, QFont.Weight.Bold, ls=1.2, font_key=fk, scale_key=sk))
            p.setPen(QColor(pal["text"]))
            p.drawText(QPointF(mr.left() + 23, mr.top() + 23.0), label)

            sub_col = QColor(m_acc)
            sub_col.setAlpha(230 if is_dark else 220)
            p.setFont(_ui_font(8.8, QFont.Weight.Bold, "Segoe UI", ls=1.0, scale_key=sk))
            p.setPen(sub_col)
            p.drawText(QPointF(mr.left() + 23, mr.top() + 40.0), sub_tag)

        # 5. 底部双拼底座 · 左胶囊：语音开关 + 语种切换
        dl = ly["dock_l"]
        self._draw_soft_shadow(p, dl, 23, alpha=34 if is_dark else 16, dy=5.0, spread=7)
        p.setBrush(pal["pill_bg"])
        p.setPen(QPen(pal["pill_border"], 1.0))
        p.drawRoundedRect(dl, 23, 23)

        vr = ly["voice"]
        p.setPen(Qt.PenStyle.NoPen)
        if self._tts_loading:
            vg = QLinearGradient(vr.left(), vr.top(), vr.right(), vr.bottom())
            vg.setColorAt(0.0, QColor("#E08312" if self._hover_id == "voice" else "#D97706"))
            vg.setColorAt(1.0, QColor("#B45309"))
            p.setBrush(vg)
            p.drawRoundedRect(vr, 18, 18)
            p.setBrush(QColor("#FEF3C7"))
            p.drawEllipse(QPointF(vr.left() + 14, vr.center().y()), 3.4, 3.4)
            p.setFont(_ui_font(9.8, QFont.Weight.Bold, ls=0.4, font_key=fk, scale_key=sk))
            p.setPen(QColor("#FFFBEB"))
            p.drawText(QPointF(vr.left() + 23, vr.center().y() + 4.3), "模型拉起中…")
        elif self._tts_enabled:
            vg = QLinearGradient(vr.left(), vr.top(), vr.right(), vr.bottom())
            vc1, vc2 = QColor(pal["voice_c1"]), QColor(pal["voice_c2"])
            if self._hover_id == "voice":
                vc1, vc2 = vc1.lighter(108), vc2.lighter(108)
            vg.setColorAt(0.0, vc1)
            vg.setColorAt(1.0, vc2)
            p.setBrush(vg)
            p.drawRoundedRect(vr, 18, 18)
            p.setBrush(QColor("#A7F3D0"))
            p.drawEllipse(QPointF(vr.left() + 16, vr.center().y()), 3.5, 3.5)
            p.setFont(_ui_font(10.2, QFont.Weight.Bold, ls=0.8, font_key=fk, scale_key=sk))
            p.setPen(QColor("#FFFFFF"))
            p.drawText(QPointF(vr.left() + 27, vr.center().y() + 4.5), "语音 · 已开")
        else:
            off_bg = QColor(255, 255, 255, 24 if self._hover_id == "voice" else 14) if is_dark else QColor("#ECE7F0" if self._hover_id == "voice" else "#F3EFF6")
            p.setBrush(off_bg)
            p.drawRoundedRect(vr, 18, 18)
            p.setBrush(QColor("#94A3B8" if is_dark else "#9E95AB"))
            p.drawEllipse(QPointF(vr.left() + 16, vr.center().y()), 3.5, 3.5)
            p.setFont(_ui_font(10.2, QFont.Weight.Bold, ls=0.8, font_key=fk, scale_key=sk))
            p.setPen(QColor(pal["text_sub"]))
            p.drawText(QPointF(vr.left() + 27, vr.center().y() + 4.5), "语音 · 已关")

        lr = ly["lang"]
        lang_key = normalize_tts_language(self._tts_lang)
        lang_badge = TTS_LANG_BADGES.get(lang_key, "中")
        p.setPen(Qt.PenStyle.NoPen)
        if is_dark:
            lbg = QColor(129, 140, 248, 74 if self._hover_id == "lang" else 48)
        else:
            lbg = QColor(pal["lang_bg"]).darker(104 if self._hover_id == "lang" else 100)
        p.setBrush(lbg)
        p.drawRoundedRect(lr, 18, 18)
        p.setFont(_ui_font(10.2, QFont.Weight.Bold, "Segoe UI" if lang_badge == "EN" else "", ls=0.4, font_key=fk, scale_key=sk))
        p.setPen(QColor(pal["lang_fg"]))
        p.drawText(lr, Qt.AlignmentFlag.AlignCenter, lang_badge)

        # 6. 底部双拼底座 · 右胶囊：自由/已锁 · 设置 · 隐藏 · 退出
        dr = ly["dock_r"]
        self._draw_soft_shadow(p, dr, 23, alpha=32 if is_dark else 15, dy=5.0, spread=7)
        p.setBrush(pal["pill_bg"])
        p.setPen(QPen(pal["pill_border"], 1.0))
        p.drawRoundedRect(dr, 23, 23)

        right_items = [
            ("lock", "已锁" if self._locked else "自由", pal["lang_fg"] if self._locked else pal["text_sub"]),
            ("settings", "设置", pal["text_sub"]),
            ("hide", "隐藏", pal["text_sub"]),
            ("quit", "退出", pal["danger"]),
        ]
        for idx, (rid, label, color_hex) in enumerate(right_items):
            seg = ly[rid]
            if self._hover_id == rid:
                p.setPen(Qt.PenStyle.NoPen)
                hb = QColor(255, 255, 255, 22) if is_dark else QColor(148, 132, 168, 26)
                if rid == "quit":
                    hb = QColor(239, 68, 68, 36 if is_dark else 26)
                p.setBrush(hb)
                p.drawRoundedRect(seg.adjusted(3, 5, -3, -5), 16, 16)
            p.setFont(_ui_font(10.4, QFont.Weight.Bold, ls=0.9, font_key=fk, scale_key=sk))
            p.setPen(QColor(color_hex))
            p.drawText(seg, Qt.AlignmentFlag.AlignCenter, label)
            if idx < 3:
                p.setPen(QColor(pal["dot_sep"]))
                p.drawText(QPointF(seg.right() - 2, dr.center().y() + 4.2), "·")

        p.end()

    # ------------------------------------------------------------------
    # 鼠标悬停 / 点击 / 键盘交互
    # ------------------------------------------------------------------
    def mouseMoveEvent(self, event):
        pos = event.position()
        rid, tip = self._hit_test(pos)
        if rid != self._hover_id:
            self._hover_id = rid
            self.setCursor(Qt.CursorShape.PointingHandCursor if rid else Qt.CursorShape.ArrowCursor)
            self.update()
        if tip:
            QToolTip.showText(event.globalPosition().toPoint(), tip, self)
        else:
            QToolTip.hideText()
        super().mouseMoveEvent(event)

    def leaveEvent(self, event):
        if self._hover_id or self._press_id:
            self._hover_id = ""
            self._press_id = ""
            self.setCursor(Qt.CursorShape.ArrowCursor)
            self.update()
        QToolTip.hideText()
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.RightButton:
            # 右键浮盘任意区域直接收起，方便再按右键秒关
            self.hide()
            event.accept()
            return
        if event.button() == Qt.MouseButton.LeftButton:
            rid, _ = self._hit_test(event.position())
            if rid:
                self._press_id = rid
                self.update()
                event.accept()
                return
            # 点击透明空白处即轻盈收起浮盘
            self.hide()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self._press_id:
            pressed = self._press_id
            self._press_id = ""
            rid, _ = self._hit_test(event.position())
            self.update()
            if rid == pressed:
                self._dispatch_action(rid)
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def _dispatch_action(self, rid: str):
        if rid == "chat":
            self._emit_chat_window()
        elif rid == "chat_bar":
            self._emit_chat_bar()
        elif rid == "notes":
            self._emit_notes()
        elif rid == "shot":
            self._emit_screenshot()
        elif rid == "timer":
            self._emit_timer()
        elif rid == "campus":
            self._emit_skill("connect_campus_wifi", {})
        elif rid == "status":
            self._emit_skill("system_status", {})
        elif rid == "desktop":
            self._emit_skill("show_desktop", {})
        elif rid == "voice":
            self._emit_toggle_tts()
        elif rid == "lang":
            self._emit_cycle_lang()
        elif rid == "lock":
            self._emit_toggle_lock()
        elif rid == "settings":
            self._emit_settings()
        elif rid == "hide":
            self._emit_visible()
        elif rid == "quit":
            self._emit_quit()

    def popup_at(
        self,
        global_pos: QPoint,
        locked: bool = False,
        anchor_rect: Optional[QRect] = None,
        tts_enabled: bool = False,
        tts_language: str = "zh",
        tts_loading: bool = False,
        pending_todos: Optional[int] = None,
        timer_badge: str = "",
    ):
        self._locked = bool(locked)
        self._tts_enabled = bool(tts_enabled)
        self._tts_loading = bool(tts_loading)
        self._tts_lang = normalize_tts_language(tts_language)
        self._pending_todos = pending_todos
        self._timer_badge = str(timer_badge or "").strip()
        self._hover_id = ""
        self._press_id = ""

        ref_pt = anchor_rect.center() if anchor_rect is not None else global_pos
        scr_obj = QGuiApplication.screenAt(ref_pt) or self.screen() or QGuiApplication.primaryScreen()
        screen_rect = scr_obj.availableGeometry() if scr_obj is not None else None

        # gap=0 配合画布内侧 12px 柔影边距，让星环卫星紧贴真白身侧且外接矩形严格零重叠
        if anchor_rect is not None and not anchor_rect.isEmpty():
            target = compute_non_overlapping_menu_pos(anchor_rect, self.size(), screen_rect, gap=0)
            self._dock_side = "right" if target.x() >= anchor_rect.center().x() else "left"
        else:
            virtual_anchor = QRect(global_pos.x() - 2, global_pos.y() - 2, 4, 4)
            target = compute_non_overlapping_menu_pos(virtual_anchor, self.size(), screen_rect, gap=0)
            self._dock_side = "left"

        self._rebuild_geometry()
        self.move(target)
        self.update()
        self.show()
        self.raise_()
        self.activateWindow()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self.hide()
            event.accept()
            return
        super().keyPressEvent(event)

    # ------------------------------------------------------------------
    # 信号派发（保持与原有 API / 测试 100% 兼容）
    # ------------------------------------------------------------------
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
        self._rebuild_geometry()
        self.update()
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
