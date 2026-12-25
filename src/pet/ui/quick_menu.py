"""真白右键「双轨星环 · 舒展顶空」浮盘（B2-3）—— 无图标纯排版新月花瓣、内轨卫星、底部双拼底座、F2 星潮涟漪动效与相对位置无界跟随。"""
import math
import time
from typing import Optional

from PySide6.QtCore import QEvent, QPoint, QPointF, QRect, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetricsF,
    QGuiApplication,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QRadialGradient,
)
from PySide6.QtWidgets import QApplication, QToolTip, QWidget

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
    preferred_side: str = "",
) -> QPoint:
    """在保证完全不与角色可见外接矩形相交的前提下，贴近角色左右侧并垂直居中对齐人物身形。"""
    mw, mh = max(1, menu_size.width()), max(1, menu_size.height())
    # 垂直居中对齐角色身形（微微下偏 8px，让真白头顶发带完全透气留白）
    pref_y = anchor_rect.center().y() - mh // 2 + 8
    pref_x = anchor_rect.center().x() - mw // 2

    if screen_rect is None:
        if preferred_side == "left":
            return QPoint(anchor_rect.left() - mw - gap, pref_y)
        return QPoint(anchor_rect.right() + gap, pref_y)

    margin = 6
    min_x = screen_rect.left() + margin
    max_x = max(min_x, screen_rect.right() - mw - margin)
    min_y = screen_rect.top() + margin
    max_y = max(min_y, screen_rect.bottom() - mh - margin)

    clamped_y = max(min_y, min(pref_y, max_y))
    clamped_x = max(min_x, min(pref_x, max_x))

    # 拖动跟随时优先维持当前停靠侧，撞到屏幕边缘才平滑翻转到另一侧；首次弹出按空间更宽裕的一侧停靠
    space_left = anchor_rect.left() - screen_rect.left()
    space_right = screen_rect.right() - anchor_rect.right()
    if preferred_side == "left":
        prefer_left = True
    elif preferred_side == "right":
        prefer_left = False
    else:
        prefer_left = space_left > space_right + 40

    if prefer_left:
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


def _lerp(a: float, b: float, k: float) -> float:
    return a + (b - a) * k


def _lerp_color(c1: QColor, c2: QColor, k: float) -> QColor:
    k = max(0.0, min(1.0, k))
    return QColor(
        int(_lerp(c1.red(), c2.red(), k)),
        int(_lerp(c1.green(), c2.green(), k)),
        int(_lerp(c1.blue(), c2.blue(), k)),
        int(_lerp(c1.alpha(), c2.alpha(), k)),
    )


def _draw_four_point_star(p: QPainter, center: QPointF, r: float, color: QColor, rot_deg: float = 0.0):
    p.save()
    p.translate(center)
    if rot_deg:
        p.rotate(rot_deg)
    path = QPainterPath()
    ir = r * 0.24
    pts = [
        QPointF(0.0, -r),
        QPointF(ir, -ir),
        QPointF(r, 0.0),
        QPointF(ir, ir),
        QPointF(0.0, r),
        QPointF(-ir, ir),
        QPointF(-r, 0.0),
        QPointF(-ir, -ir),
    ]
    path.moveTo(pts[0])
    for pt in pts[1:]:
        path.lineTo(pt)
    path.closeSubpath()
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(color)
    p.drawPath(path)
    p.restore()


def _ui_font(
    pt: float,
    weight: QFont.Weight = QFont.Weight.Bold,
    family: str = "",
    *,
    ls: float = 0.0,
    font_key: str = "wenkai",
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

    def __init__(self, asset_manager=None, pet_window=None, parent=None):
        super().__init__(parent)
        self.assets = asset_manager
        self._pet_window = pet_window
        self._theme_name = "sakura"
        self._theme = get_theme("sakura")
        self._pal = _orbit_palette("sakura")
        self._font_key = "wenkai"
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

        # 相对位置锁定：展开后拖动/散步保持与人物相对向量恒定，上下左右均可自由超出屏幕边缘
        self._pet_offset: Optional[QPoint] = None
        self._anchor_offset: Optional[QPoint] = None

        # F2「星潮涟漪 · 聚光星仪」实时动效状态（隐藏时自动停帧，后台 0% CPU）
        self._anim_elapsed: float = 0.0
        self._open_ts: float = 0.0
        self._last_tick_ts: float = 0.0
        self._comet_u: float = 0.50
        self._comet_vel: float = 0.0
        self._comet_color: QColor = QColor(self._pal["hero_c2"])
        self._comet_trail: list[tuple[float, QColor]] = []
        # 缝隙粘滞记忆：跨按钮间隙移动时保持上一个有效目标，彻底消除回中折返跳动
        self._comet_target_id: str = ""
        self._pointer_inside: bool = False
        self._hover_lost_ts: float = 0.0
        # 悬停抵达聚焦小涟漪：列表项为 [age_sec, arc_u, QColor]
        self._arrival_ripples: list[list] = []
        # 8 颗外缘留白碎星尘种子：(基准x, 基准y, 相位, 半径, 调色槽, 是否四角星芒)
        self._stardust_seeds: tuple[tuple[float, float, float, float, str, bool], ...] = (
            (14.0, 74.0, 0.00, 2.9, "campus", False),
            (446.0, 46.0, 0.18, 2.7, "hero", True),
            (12.0, 254.0, 0.37, 2.5, "status", False),
            (448.0, 266.0, 0.55, 3.0, "campus", False),
            (294.0, 24.0, 0.28, 2.5, "hero", True),
            (270.0, 266.0, 0.72, 2.4, "desktop", False),
            (450.0, 154.0, 0.86, 2.8, "status", False),
            (22.0, 168.0, 0.63, 2.3, "campus", False),
        )

        # 使用 Tool 而非 Popup：左键拖动真白时不吞点击也不关闭浮盘，允许浮盘随人物顺滑跟随；
        # 点外部桌面/其他应用或打开设置/对话窗口时，通过 ActivationChange 自动优雅收起。
        self.setWindowFlags(
            Qt.WindowType.Tool
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.NoDropShadowWindowHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setMouseTracking(True)
        self.setFixedSize(self.CANVAS_W, self.CANVAS_H)

        self.btn_tts = _TooltipProxy(self._voice_tooltip)
        self._deactivate_timer = QTimer(self)
        self._deactivate_timer.setSingleShot(True)
        self._deactivate_timer.setInterval(0)
        self._deactivate_timer.timeout.connect(self._maybe_hide_after_deactivate)

        self._anim_timer = QTimer(self)
        self._anim_timer.setInterval(33)  # ~30 FPS 轻量 QPainter 动效，隐藏时停帧 0% CPU
        self._anim_timer.timeout.connect(self._on_anim_tick)
        self._rebuild_geometry()

    def set_pet_window(self, pet_window):
        self._pet_window = pet_window

    def changeEvent(self, event):
        if event.type() == QEvent.Type.ActivationChange and self.isVisible() and not self.isActiveWindow():
            self._deactivate_timer.start()
        super().changeEvent(event)

    def _maybe_hide_after_deactivate(self):
        if not self.isVisible() or self.isActiveWindow():
            return
        active = QApplication.activeWindow()
        # 仅在切到真白本体窗口（如左键点击或拖动真白）时保持展开跟随，其余焦点切换自动关闭
        try:
            if self._pet_window is not None and active is self._pet_window:
                return
        except RuntimeError:
            self._pet_window = None
        self.hide()

    def follow_anchor(self, anchor_rect: Optional[QRect] = None, pet_pos: Optional[QPoint] = None):
        """拖动或自主散步时保持与人物的固定相对位置，上下左右均可自由超出屏幕边缘，不再硬卡屏边。"""
        if not self.isVisible():
            return
        target: Optional[QPoint] = None
        if pet_pos is not None and self._pet_offset is not None:
            # 优先使用 PetWindow 左上角坐标 + 相对偏移，彻底消除帧动画外接框抖动
            target = pet_pos + self._pet_offset
        elif anchor_rect is not None and not anchor_rect.isEmpty():
            if self._anchor_offset is not None:
                target = anchor_rect.topLeft() + self._anchor_offset
            else:
                mw, mh = self.width(), self.height()
                pref_y = anchor_rect.center().y() - mh // 2 + 8
                if self._dock_side == "right":
                    target = QPoint(anchor_rect.right(), pref_y)
                else:
                    target = QPoint(anchor_rect.left() - mw, pref_y)
        elif self._pet_window is not None and self._pet_offset is not None:
            try:
                target = self._pet_window.pos() + self._pet_offset
            except RuntimeError:
                self._pet_window = None
        if target is not None and self.pos() != target:
            self.move(target)

    @property
    def last_hidden_ts(self) -> float:
        return self._last_hidden_ts

    def hideEvent(self, event):
        if hasattr(self, "_deactivate_timer") and self._deactivate_timer.isActive():
            self._deactivate_timer.stop()
        if hasattr(self, "_anim_timer") and self._anim_timer.isActive():
            self._anim_timer.stop()
        self._last_hidden_ts = time.monotonic()
        self._hover_id = ""
        self._press_id = ""
        self._comet_target_id = ""
        self._pointer_inside = False
        self._hover_lost_ts = 0.0
        self._comet_trail.clear()
        self._arrival_ripples.clear()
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
        if not self._hover_id:
            self._comet_color = QColor(self._pal["hero_c2"])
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

    def _hit_test_full(self, pos: QPointF) -> tuple[str, Optional[QRectF], str]:
        for rid, rect, tip in self._hit_regions:
            if rect.contains(pos):
                return rid, rect, tip
        return "", None, ""

    def _hit_test(self, pos: QPointF) -> tuple[str, str]:
        rid, _rect, tip = self._hit_test_full(pos)
        return rid, tip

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

    # ------------------------------------------------------------------
    # F2「星潮涟漪 · 聚光星仪」动效引擎（碎星尘 + 鼠标指向流光 + 涟漪）
    # ------------------------------------------------------------------
    def _arc_point(self, u: float) -> QPointF:
        """采样星轨圆弧上的坐标，保证 u=0 恒在顶部（连续对话/校园网）、u=1 恒在底部（专注计时/显示桌面）。"""
        ly = self._layout_cache
        arc_r: QRectF = ly["arc_rect"]
        start_deg = ly["arc_start"] / 16.0
        span_deg = ly["arc_span"] / 16.0
        eff_u = (1.0 - u) if self._dock_side == "right" else u
        rad = math.radians(start_deg + eff_u * span_deg)
        return QPointF(
            arc_r.center().x() + arc_r.width() * 0.5 * math.cos(rad),
            arc_r.center().y() - arc_r.height() * 0.5 * math.sin(rad),
        )

    def _hover_target_spec(self, rid: str) -> tuple[float, QColor]:
        """将任意按钮映射到星轨目标轨位 u ∈ [0.04, 0.96] 及对应按钮强调色。"""
        pal = self._pal
        petals = pal["petals"]
        moons = pal["moons"]
        if rid in ("chat", "chat_bar"):
            return 0.04, QColor(pal["hero_c2"])
        if rid == "campus":
            return 0.16, QColor(moons["campus"])
        if rid == "notes":
            return 0.30, QColor(petals["notes"][0])
        if rid == "status":
            return 0.50, QColor(moons["status"])
        if rid == "shot":
            return 0.62, QColor(petals["shot"][0])
        if rid == "desktop":
            return 0.84, QColor(moons["desktop"])
        if rid == "timer":
            return 0.92, QColor(petals["timer"][0])
        if rid == "quit":
            return 0.96, QColor(pal["danger"])
        if rid in ("voice", "lang", "lock", "settings", "hide"):
            return 0.96, QColor(pal["voice_c1"])
        # 空闲静止态：温和停驻在轨道中点轻呼吸
        return 0.50, QColor(pal["hero_c2"])

    def _on_hover_changed(self, new_rid: str):
        if new_rid:
            prev_target = self._comet_target_id
            prev_u, _ = self._hover_target_spec(prev_target)
            tu, tcol = self._hover_target_spec(new_rid)
            self._comet_target_id = new_rid
            self._hover_lost_ts = 0.0
            # 仅在真正切换到新目标轨位（或从空切入 / 切到退出）时荡开聚焦小涟漪，避免边缘微晃重复刷涟漪
            if new_rid != prev_target and (not prev_target or abs(tu - prev_u) > 0.02 or new_rid == "quit"):
                self._arrival_ripples.append([0.0, tu, QColor(tcol)])
                if len(self._arrival_ripples) > 3:
                    self._arrival_ripples = self._arrival_ripples[-3:]
        else:
            # 滑入按钮缝隙时不立刻回中，记录离钮时间并等待缓冲期结束后再轻柔归中
            self._hover_lost_ts = time.monotonic()

    def _on_anim_tick(self):
        if not self.isVisible():
            self._anim_timer.stop()
            return
        now = time.monotonic()
        dt = max(0.008, min(0.05, now - self._last_tick_ts)) if self._last_tick_ts > 0 else 0.033
        self._last_tick_ts = now
        self._anim_elapsed += dt

        # 缝隙缓冲期检查：浮盘内跨缝隙保持 0.65s 不回中；鼠标离开浮盘窗口后 0.35s 轻柔归中
        if not self._hover_id and self._comet_target_id and self._hover_lost_ts > 0.0:
            grace = 0.65 if self._pointer_inside else 0.35
            if (now - self._hover_lost_ts) >= grace:
                self._comet_target_id = ""

        # 弹簧阻尼驱动星光彗点：按钮间直达干脆丝滑，闲置归中则更轻柔舒缓
        step_scale = min(1.6, dt / 0.033)
        tu, tcol = self._hover_target_spec(self._comet_target_id)
        if self._comet_target_id:
            stiffness, damping, color_k = 0.28, 0.48, 0.22
        else:
            stiffness, damping, color_k = 0.10, 0.46, 0.10
        accel = (tu - self._comet_u) * stiffness - self._comet_vel * damping
        self._comet_vel += accel * step_scale
        self._comet_u = max(0.02, min(0.98, self._comet_u + self._comet_vel * step_scale))
        self._comet_color = _lerp_color(self._comet_color, tcol, min(1.0, color_k * step_scale))

        self._comet_trail.insert(0, (self._comet_u, QColor(self._comet_color)))
        if len(self._comet_trail) > 11:
            self._comet_trail = self._comet_trail[:11]

        # 推进悬停聚焦小涟漪生命周期（约 0.48s 消散）
        if self._arrival_ripples:
            alive = []
            for rp in self._arrival_ripples:
                rp[0] += dt / 0.48
                if rp[0] < 1.0:
                    alive.append(rp)
            self._arrival_ripples = alive

        self.update()

    def _entrance_progress(self, delay_sec: float) -> float:
        """展开时的 180ms 错峰顺滑舒展进度（0 -> 1）。"""
        if self._open_ts <= 0.0:
            return 1.0
        elapsed = time.monotonic() - self._open_ts - delay_sec
        if elapsed <= 0.0:
            return 0.0
        k = min(1.0, elapsed / 0.16)
        return 1.0 - (1.0 - k) ** 3

    def _stardust_color(self, slot: str) -> QColor:
        pal = self._pal
        moons = pal["moons"]
        if slot == "hero":
            return QColor(pal["hero_c2"])
        if slot in moons:
            return QColor(moons[slot])
        return QColor(pal["hero_c1"])

    def _card_rect_animated(self, rid: str, rect: QRectF, float_idx: int, float_amp: float, entrance_delay: float) -> tuple[QRectF, float]:
        """计算 F2 反向潮汐浮沉、悬停定格微抬、按压回弹与入场错峰舒展。"""
        ep = self._entrance_progress(entrance_delay)
        slide_dir = -1.0 if self._dock_side == "right" else 1.0
        dx = slide_dir * (1.0 - ep) * 7.0
        if self._press_id == rid:
            dy = 1.0
        elif self._hover_id == rid:
            dy = -1.8  # 悬停即刻定格微抬，点击瞄准零漂移
        else:
            breath_omega = 2.0 * math.pi / 3.2
            dy = math.sin(self._anim_elapsed * breath_omega + float_idx * 1.25) * float_amp
        return rect.translated(dx, dy), ep

    def _offset_for_state(self, rid: str, rect: QRectF) -> QRectF:
        if self._press_id == rid:
            return rect.translated(0, 1.0)
        if self._hover_id == rid:
            return rect.translated(0, -1.8)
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
        elapsed = self._anim_elapsed
        breath_omega = 2.0 * math.pi / 3.2
        idle_breath = 0.5 + 0.5 * math.sin(elapsed * breath_omega)

        # -1. 透明分层窗口边缘命中稳态层（alpha=1 肉眼不可见）：
        # 防止卡片 ±1.7px 呼吸微浮或悬停上抬 -1.8px 时，按钮最上下 1~2px 露出透明像素导致 Windows 反复触发 leave/enter 闪烁
        p.save()
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(0, 0, 0, 1))
        for _hr_id, _hr_rad in (
            ("chat", 29),
            ("notes", 26),
            ("shot", 26),
            ("timer", 26),
            ("campus", 18),
            ("status", 18),
            ("desktop", 18),
        ):
            p.drawRoundedRect(ly[_hr_id], _hr_rad, _hr_rad)
        p.restore()

        # 0. F2 外缘碎星尘微光缓缓上浮 + 2 颗缓慢旋转四角星芒 ✦
        for sx, sy, ph, sz, slot, is_sparkle in self._stardust_seeds:
            u_s = (elapsed / 4.4 + ph) % 1.0
            base_x = self._mx(sx, 0.0)
            yy = sy - u_s * 26.0
            xx = base_x + math.sin(u_s * math.pi * 2.0) * 4.5
            al = int(math.sin(u_s * math.pi) * (215 if is_dark else 195))
            if al > 8:
                scol = self._stardust_color(slot)
                p.save()
                p.setPen(Qt.PenStyle.NoPen)
                rg_sd = QRadialGradient(QPointF(xx, yy), sz * 2.8)
                rg_sd.setColorAt(0.0, QColor(scol.red(), scol.green(), scol.blue(), al))
                rg_sd.setColorAt(1.0, QColor(scol.red(), scol.green(), scol.blue(), 0))
                p.setBrush(rg_sd)
                p.drawEllipse(QPointF(xx, yy), sz * 2.8, sz * 2.8)
                if is_sparkle:
                    _draw_four_point_star(
                        p,
                        QPointF(xx, yy),
                        sz * 2.25,
                        QColor(255, 255, 255, min(255, al + 35)),
                        rot_deg=u_s * 50.0,
                    )
                else:
                    p.setBrush(QColor(255, 255, 255, min(255, al + 45)))
                    p.drawEllipse(QPointF(xx, yy), sz * 0.58, sz * 0.58)
                p.restore()

        # 0.5 F2 待机中央极淡星环扩散涟漪（4.2s 节律，柔和不抢眼）
        pu = (elapsed % 4.2) / 4.2
        if pu < 0.54:
            k_p = pu / 0.54
            ease_p = 1.0 - (1.0 - k_p) ** 2.2
            rc = self._arc_point(0.5)
            rad_p = 18.0 + ease_p * 136.0
            rcol = pal["rail_c2"]
            al_p = int((1.0 - k_p) * (92 if is_dark else 74))
            p.save()
            p.setPen(QPen(QColor(rcol.red(), rcol.green(), rcol.blue(), al_p), 1.9 - k_p * 1.0))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(rc, rad_p, rad_p)
            p.restore()

        # 1. 柔和发光星轨弧线
        p.save()
        arc_r: QRectF = ly["arc_rect"]
        a0 = self._arc_point(0.0)
        a1 = self._arc_point(1.0)
        rg = QLinearGradient(a0, a1)
        rg.setColorAt(0.0, pal["rail_c1"])
        rg.setColorAt(0.5, pal["rail_c2"])
        rg.setColorAt(1.0, pal["rail_c3"])
        p.setPen(QPen(rg, 1.85, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawArc(arc_r, ly["arc_start"], ly["arc_span"])
        p.restore()

        # 1.5 F2 鼠标指向星光彗点 + 单路径渐变液态光带 + 抵达聚焦小涟漪
        speed = abs(self._comet_vel)
        comet_head = self._arc_point(self._comet_u)
        ccol = self._comet_color

        if speed > 0.0020 and len(self._comet_trail) >= 2:
            pts = [self._arc_point(tu) for tu, _ in reversed(self._comet_trail)]
            if (pts[-1] - pts[0]).manhattanLength() > 1.5:
                tail_path = QPainterPath(pts[0])
                for pt in pts[1:]:
                    tail_path.lineTo(pt)
                boost = min(1.0, speed * 26.0)
                p.save()
                p.setBrush(Qt.BrushStyle.NoBrush)
                g_out = QLinearGradient(pts[0], pts[-1])
                g_out.setColorAt(0.0, QColor(ccol.red(), ccol.green(), ccol.blue(), 0))
                g_out.setColorAt(0.45, QColor(ccol.red(), ccol.green(), ccol.blue(), int(45 + 95 * boost)))
                g_out.setColorAt(1.0, QColor(ccol.red(), ccol.green(), ccol.blue(), int(115 + 115 * boost)))
                p.setPen(
                    QPen(g_out, 6.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
                )
                p.drawPath(tail_path)

                g_in = QLinearGradient(pts[0], pts[-1])
                g_in.setColorAt(0.0, QColor(255, 255, 255, 0))
                g_in.setColorAt(0.55, QColor(255, 255, 255, int(65 + 110 * boost)))
                g_in.setColorAt(1.0, QColor(255, 255, 255, int(165 + 85 * boost)))
                p.setPen(
                    QPen(g_in, 2.3, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
                )
                p.drawPath(tail_path)
                p.restore()

        active_boost = 1.0 if self._comet_target_id else 0.0
        halo_r = 10.0 + idle_breath * 3.5 + active_boost * 5.0
        p.save()
        p.setPen(Qt.PenStyle.NoPen)
        rg_h = QRadialGradient(comet_head, halo_r)
        rg_h.setColorAt(0.0, QColor(255, 255, 255, 248))
        rg_h.setColorAt(0.34, QColor(ccol.red(), ccol.green(), ccol.blue(), int(168 + active_boost * 70)))
        rg_h.setColorAt(1.0, QColor(ccol.red(), ccol.green(), ccol.blue(), 0))
        p.setBrush(rg_h)
        p.drawEllipse(comet_head, halo_r, halo_r)
        p.setBrush(QColor("#FFFFFF"))
        p.drawEllipse(comet_head, 2.9 + active_boost * 0.8, 2.9 + active_boost * 0.8)
        p.restore()

        for arr_age, arr_u, arr_col in self._arrival_ripples:
            ease_a = 1.0 - (1.0 - arr_age) ** 2.3
            apt = self._arc_point(arr_u)
            arad = 6.0 + ease_a * 28.0
            aal = int((1.0 - arr_age) * (205 if is_dark else 182))
            p.save()
            p.setPen(QPen(QColor(arr_col.red(), arr_col.green(), arr_col.blue(), aal), 2.1 - arr_age * 1.1))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(apt, arad, arad)
            p.restore()

        # 2. 外轨主花瓣 #1：连续对话 + 内嵌「输入条 ↗」
        fk = self._font_key
        sk = self._scale_key
        r_chat, ep_chat = self._card_rect_animated("chat", ly["chat"], 0, 1.7, 0.0)
        p.save()
        p.setOpacity(ep_chat)
        self._draw_soft_shadow(p, r_chat, 29, alpha=42 if is_dark else 24, dy=6.5, spread=9)
        if self._hover_id in ("chat", "chat_bar"):
            hc = QColor(pal["hero_c2"])
            hc.setAlpha(60 if is_dark else 44)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(hc)
            p.drawRoundedRect(r_chat.adjusted(-3.0, -3.0, 3.0, 3.0), 32, 32)
        hg = QLinearGradient(r_chat.left(), r_chat.top(), r_chat.right(), r_chat.bottom())
        c1 = QColor(pal["hero_c1"])
        c2 = QColor(pal["hero_c2"])
        if self._hover_id == "chat":
            c1 = c1.lighter(107)
            c2 = c2.lighter(107)
        hg.setColorAt(0.0, c1)
        hg.setColorAt(1.0, c2)
        p.setBrush(hg)
        p.setPen(QPen(QColor(255, 255, 255, 72), 1.1) if (is_dark or self._hover_id == "chat") else Qt.PenStyle.NoPen)
        p.drawRoundedRect(r_chat, 29, 29)

        # 柔和星光斜扫反光（每 4.5s 轻柔掠过一次）
        sheen_u = (elapsed % 4.5) / 4.5
        if sheen_u < 0.30:
            s_k = sheen_u / 0.30
            sx_s = r_chat.left() - 60.0 + s_k * (r_chat.width() + 140.0)
            p.save()
            clip = QPainterPath()
            clip.addRoundedRect(r_chat, 29, 29)
            p.setClipPath(clip)
            sg = QLinearGradient(sx_s - 38.0, r_chat.top(), sx_s + 38.0, r_chat.bottom())
            sg.setColorAt(0.0, QColor(255, 255, 255, 0))
            sg.setColorAt(0.5, QColor(255, 255, 255, 50))
            sg.setColorAt(1.0, QColor(255, 255, 255, 0))
            p.setBrush(sg)
            p.setPen(Qt.PenStyle.NoPen)
            p.drawRect(r_chat)
            p.restore()

        # 左侧微光自转星芒圆点
        star_c = QPointF(r_chat.left() + 28, r_chat.center().y())
        p.setPen(Qt.PenStyle.NoPen)
        rg_s = QRadialGradient(star_c, 15.0 + idle_breath * 4.5)
        rg_s.setColorAt(0.0, QColor(255, 255, 255, int(62 + idle_breath * 54)))
        rg_s.setColorAt(1.0, QColor(255, 255, 255, 0))
        p.setBrush(rg_s)
        p.drawEllipse(star_c, 15.0 + idle_breath * 4.5, 15.0 + idle_breath * 4.5)
        p.setBrush(QColor(255, 255, 255, 46))
        p.drawEllipse(star_c, 13, 13)
        p.save()
        p.translate(star_c)
        p.rotate((elapsed * 22.0) % 360.0)
        sc = 0.92 + 0.16 * idle_breath
        p.scale(sc, sc)
        p.setFont(_ui_font(9.6, QFont.Weight.Bold, "Segoe UI"))
        p.setPen(QColor("#FFFFFF"))
        p.drawText(QRectF(-13, -13, 26, 26), Qt.AlignmentFlag.AlignCenter, "✦")
        p.restore()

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
        p.restore()

        # 3. 外轨 3 片柔和纤薄花瓣（记事日程 / 框选截图 / 专注计时 —— 潮汐微浮 + 悬停定格亮边）
        notes_badge = f"待办 {self._pending_todos:02d}" if (self._pending_todos or 0) > 0 else "待办"
        timer_badge = self._timer_badge or "番茄"
        secondary_specs = [
            ("notes", "记事日程", notes_badge),
            ("shot", "框选截图", "贴图"),
            ("timer", "专注计时", timer_badge),
        ]
        for idx, (rid, title, badge) in enumerate(secondary_specs):
            acc, pc1, pc2, pbd = pal["petals"][rid]
            is_hov = (self._hover_id == rid)
            r, ep_p = self._card_rect_animated(rid, ly[rid], idx + 1, 1.7, 0.022 * (idx + 1))
            p.save()
            p.setOpacity(ep_p)
            self._draw_soft_shadow(p, r, 26, alpha=40 if is_dark else (22 if is_hov else 16), dy=6.2 if is_hov else 5.2, spread=8)
            if is_hov:
                c_acc = QColor(acc)
                c_acc.setAlpha(58 if is_dark else 42)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(c_acc)
                p.drawRoundedRect(r.adjusted(-3.0, -3.0, 3.0, 3.0), 29, 29)
            g = QLinearGradient(r.left(), r.top(), r.right(), r.bottom())
            qc1, qc2 = QColor(pc1), QColor(pc2)
            if is_hov:
                qc1 = qc1.lighter(112) if is_dark else qc1
                qc2 = qc2.lighter(116) if is_dark else qc2.darker(102)
            g.setColorAt(0.0, qc1)
            g.setColorAt(1.0, qc2)
            p.setBrush(g)
            p.setPen(QPen(QColor(acc) if is_hov else QColor(pbd), 1.6 if is_hov else 1.15))
            p.drawRoundedRect(r, 26, 26)

            # 左侧纤细竖向色条（悬停泛起色晕）
            if is_hov:
                glow = QColor(acc)
                glow.setAlpha(78)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(glow)
                p.drawRoundedRect(QRectF(r.left() + 16.0, r.center().y() - 12.5, 10.2, 25), 5.1, 5.1)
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
            bg_t.setAlpha((62 if is_hov else 46) if is_dark else (44 if is_hov else 30))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(bg_t)
            p.drawRoundedRect(br, 13.5, 13.5)
            p.setPen(QColor(acc))
            p.drawText(br, Qt.AlignmentFlag.AlignCenter, badge)
            p.restore()

        # 4. 内轨 3 颗卫星胶囊（反向潮汐微浮 + 节点随星光近距点亮）
        moon_u_targets = (0.16, 0.50, 0.84)
        moon_specs = [
            ("campus", "校园网", "SNNU", ly["dots"][0]),
            ("status", "电脑状态", "SYSTEM", ly["dots"][1]),
            ("desktop", "显示桌面", "WIN + D", ly["dots"][2]),
        ]
        moon_accents = pal.get("moons", {})
        for idx, (rid, label, sub_tag, dot_pt) in enumerate(moon_specs):
            m_acc = moon_accents.get(rid, "#5B7CFA")
            is_hov = (self._hover_id == rid)
            dist = abs(self._comet_u - moon_u_targets[idx])
            hit = max(0.0, 1.0 - dist / 0.16)
            if not self._comet_target_id and idx == 1:
                hit = max(hit * 0.45, 0.25 + 0.35 * idle_breath)

            if hit > 0.05:
                ring_r = 4.8 + hit * 8.0
                glow_c = QColor(m_acc)
                glow_c.setAlpha(int(hit * (160 if is_hov else 112)))
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(glow_c)
                p.drawEllipse(dot_pt, ring_r, ring_r)

            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(m_acc) if (is_hov or hit > 0.5) else pal["node"])
            p.drawEllipse(dot_pt, 3.6 + hit * 1.2, 3.6 + hit * 1.2)

            mr, ep_m = self._card_rect_animated(rid, ly[rid], idx + 2, -1.7, 0.028 + 0.024 * idx)
            p.save()
            p.setOpacity(ep_m)
            self._draw_soft_shadow(p, mr, 18, alpha=34 if is_dark else (20 if is_hov else 15), dy=5.4 if is_hov else 4.5, spread=6.5)
            if is_hov:
                mc_h = QColor(m_acc)
                mc_h.setAlpha(56 if is_dark else 40)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(mc_h)
                p.drawRoundedRect(mr.adjusted(-2.8, -2.8, 2.8, 2.8), 20.5, 20.5)
            p.setBrush(pal["pill_bg_hover"] if is_hov else pal["pill_bg"])
            bd_col = QColor(m_acc)
            bd_col.setAlpha(210 if is_hov else int(58 + hit * 62))
            p.setPen(QPen(bd_col if (is_hov or hit > 0.35) else pal["pill_border"], 1.55 if is_hov else 1.05))
            p.drawRoundedRect(mr, 18, 18)

            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(m_acc))
            p.drawRoundedRect(QRectF(mr.left() + 12, mr.center().y() - 10, 3.8, 20), 1.9, 1.9)

            p.setFont(_ui_font(11.2, QFont.Weight.Bold, ls=1.2, font_key=fk, scale_key=sk))
            p.setPen(QColor(pal["text"]))
            p.drawText(QPointF(mr.left() + 23, mr.top() + 23.0), label)

            sub_col = QColor(m_acc)
            sub_col.setAlpha(232 if is_dark else 222)
            p.setFont(_ui_font(8.8, QFont.Weight.Bold, "Segoe UI", ls=1.0, scale_key=sk))
            p.setPen(sub_col)
            p.drawText(QPointF(mr.left() + 23, mr.top() + 40.0), sub_tag)
            p.restore()

        # 5. 底部双拼底座 · 左胶囊：语音开关 + 语种切换（底座稳固零位移，便于点击）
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
            dot_c = QPointF(vr.left() + 14, vr.center().y())
            p.setBrush(QColor(254, 243, 199, int(55 + idle_breath * 105)))
            p.drawEllipse(dot_c, 4.2 + idle_breath * 2.8, 4.2 + idle_breath * 2.8)
            p.setBrush(QColor("#FEF3C7"))
            p.drawEllipse(dot_c, 3.4, 3.4)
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
            dot_c = QPointF(vr.left() + 16, vr.center().y())
            p.setBrush(QColor(167, 243, 208, int(58 + idle_breath * 102)))
            p.drawEllipse(dot_c, 4.4 + idle_breath * 3.0, 4.4 + idle_breath * 3.0)
            p.setBrush(QColor("#A7F3D0"))
            p.drawEllipse(dot_c, 3.5, 3.5)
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
    # 鼠标悬停 / 提示气泡 / 点击 / 键盘交互
    # ------------------------------------------------------------------
    def event(self, event):
        if event.type() == QEvent.Type.ToolTip:
            # 交由 Qt 原生悬停静止延迟触发，并绑定按钮矩形区域，彻底杜绝边缘经过时小灰条反复闪烁
            rid, rect, tip = self._hit_test_full(QPointF(event.pos()))
            if rid and tip and rect is not None:
                QToolTip.showText(event.globalPos(), tip, self, rect.toRect())
            else:
                QToolTip.hideText()
                event.ignore()
            return True
        return super().event(event)

    def mouseMoveEvent(self, event):
        self._pointer_inside = True
        pos = event.position()
        rid, _tip = self._hit_test(pos)
        if rid != self._hover_id:
            self._hover_id = rid
            self._on_hover_changed(rid)
            self.setCursor(Qt.CursorShape.PointingHandCursor if rid else Qt.CursorShape.ArrowCursor)
            if not rid:
                QToolTip.hideText()
            self.update()
        super().mouseMoveEvent(event)

    def leaveEvent(self, event):
        self._pointer_inside = False
        if self._hover_id or self._press_id:
            self._hover_id = ""
            self._press_id = ""
            self.setCursor(Qt.CursorShape.ArrowCursor)
            self.update()
        if self._comet_target_id:
            self._hover_lost_ts = time.monotonic()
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
            self._anchor_offset = target - anchor_rect.topLeft()
        else:
            virtual_anchor = QRect(global_pos.x() - 2, global_pos.y() - 2, 4, 4)
            target = compute_non_overlapping_menu_pos(virtual_anchor, self.size(), screen_rect, gap=0)
            self._dock_side = "left"
            self._anchor_offset = None

        if self._pet_window is not None:
            try:
                self._pet_offset = target - self._pet_window.pos()
            except RuntimeError:
                self._pet_window = None
                self._pet_offset = None
        else:
            self._pet_offset = None

        now = time.monotonic()
        self._open_ts = now
        self._last_tick_ts = now
        self._comet_u = 0.50
        self._comet_vel = 0.0
        self._comet_target_id = ""
        self._pointer_inside = False
        self._hover_lost_ts = 0.0
        self._comet_color = QColor(self._pal["hero_c2"])
        self._comet_trail = [(0.50, QColor(self._comet_color))]
        self._arrival_ripples.clear()

        self._rebuild_geometry()
        self.move(target)
        self.update()
        self.show()
        self.raise_()
        self.activateWindow()
        if not self._anim_timer.isActive():
            self._anim_timer.start()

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
