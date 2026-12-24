"""克制极简设计系统（Linear / macOS Sequoia / Raycast 灵感）：四套配色、全局字体与字号引擎、v6 高对比舒展控件。"""
import tempfile
from pathlib import Path

from PySide6.QtCore import Property, QEasingCurve, QPointF, QPropertyAnimation, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontDatabase, QImage, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QApplication, QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget


THEMES: dict[str, dict] = {
    "snow_blue": {
        "name": "素瓷浅色",
        "desc": "柔和浅灰底板 · 雾蓝点缀",
        "bg": "#F7F8FA",
        "sidebar": "#F0F2F6",
        "card": "#FFFFFF",
        "card_alt": "#F1F3F6",
        "border": "#E3E6EC",
        "accent": "#4F6DF5",
        "accent_hover": "#3E5CE0",
        "accent_soft": "#EEF2FF",
        "text": "#181C26",
        "text_muted": "#525B6B",
        "switch_off": "#CBD5E1",
        "warn_bg": "#FFFDF5",
        "warn_border": "#D97706",
        "warn_text": "#92400E",
        "warn_soft": "#FEF3C7",
        "danger": "#DC2626",
        "success": "#059669",
        "bubble_rgba": (255, 255, 255, 248),
        "bubble_border_rgba": (219, 224, 232, 240),
        "confirm_rgba": (255, 253, 245, 250),
        "is_dark": False,
    },
    "midnight": {
        "name": "曜石深色",
        "desc": "沉稳深炭面板 · 夜间护眼",
        "bg": "#111318",
        "sidebar": "#161920",
        "card": "#1B1F27",
        "card_alt": "#232833",
        "border": "#2E3543",
        "accent": "#6B8AFF",
        "accent_hover": "#5374F5",
        "accent_soft": "#1F2942",
        "text": "#F1F3F7",
        "text_muted": "#A4AEBE",
        "switch_off": "#3D4556",
        "warn_bg": "#211B11",
        "warn_border": "#D97706",
        "warn_text": "#FBBF24",
        "warn_soft": "#362B16",
        "danger": "#F87171",
        "success": "#34D399",
        "bubble_rgba": (24, 28, 36, 246),
        "bubble_border_rgba": (54, 62, 78, 235),
        "confirm_rgba": (34, 28, 18, 248),
        "is_dark": True,
    },
    "sakura": {
        "name": "和纸樱霞",
        "desc": "温润和纸白 · 低饱和豆沙",
        "bg": "#FBF8F9",
        "sidebar": "#F5EEF0",
        "card": "#FFFFFF",
        "card_alt": "#F6EDF0",
        "border": "#E9D9DF",
        "accent": "#C85A82",
        "accent_hover": "#B14970",
        "accent_soft": "#FDF1F5",
        "text": "#2A1C22",
        "text_muted": "#644D56",
        "switch_off": "#DBC5CE",
        "warn_bg": "#FFFDF5",
        "warn_border": "#D97706",
        "warn_text": "#92400E",
        "warn_soft": "#FEF3C7",
        "danger": "#BE123C",
        "success": "#059669",
        "bubble_rgba": (255, 252, 253, 248),
        "bubble_border_rgba": (235, 218, 224, 240),
        "confirm_rgba": (255, 253, 245, 250),
        "is_dark": False,
    },
    "starlight": {
        "name": "星穹夜语",
        "desc": "深邃星夜侧栏 · 温润米白纸感",
        "bg": "#FAF7F2",
        "sidebar": "#242942",
        "card": "#FFFFFF",
        "card_alt": "#F1ECE6",
        "border": "#E4DCD4",
        "accent": "#5B7CFA",
        "accent_hover": "#4667E8",
        "accent_soft": "#EDF2FF",
        "text": "#211D2B",
        "text_muted": "#50485E",
        "switch_off": "#CFC6BD",
        "warn_bg": "#FFFDF5",
        "warn_border": "#D97706",
        "warn_text": "#92400E",
        "warn_soft": "#FEF3C7",
        "danger": "#DC2626",
        "success": "#059669",
        "bubble_rgba": (255, 252, 247, 248),
        "bubble_border_rgba": (222, 212, 204, 242),
        "confirm_rgba": (255, 252, 242, 250),
        "sidebar_text": "#F8F4EC",
        "sidebar_muted": "#C8D0E8",
        "sidebar_active_bg": "#36416B",
        "sidebar_hover_bg": "#2E3659",
        "sidebar_active_text": "#FFF4DE",
        "header_grad": ("#232A45", "#3C4C78"),
        "is_dark": False,
    },
}


# =====================================================================
# 全局字体与字号引擎（自动检测本机字体并优雅回退，校准 Windows DirectWrite 字重）
# =====================================================================
UI_FONT_PRESETS: list[tuple[str, str, tuple[str, ...]]] = [
    ("noto_sans", "思源黑体", ("Noto Sans SC", "Microsoft YaHei UI", "Microsoft YaHei")),
    ("misans", "MiSans", ("MiSans", "Noto Sans SC", "Microsoft YaHei UI", "Microsoft YaHei")),
    ("noto_serif", "思源宋体", ("Noto Serif SC", "Microsoft YaHei UI", "Microsoft YaHei")),
    ("yahei", "微软雅黑", ("Microsoft YaHei UI", "Microsoft YaHei")),
]

UI_FONT_SCALES: list[tuple[str, str, float]] = [
    ("compact", "紧凑", 0.92),
    ("normal", "标准", 1.00),
    ("large", "舒适大字", 1.08),
]

_FONT_FAMILIES_CACHE: set[str] | None = None
_RESOLVED_FONT_CACHE: dict[str, str] = {}
_ACTIVE_UI_FONT_KEY: str = "noto_sans"
_ACTIVE_UI_SCALE_KEY: str = "normal"


def current_ui_typography() -> tuple[str, str]:
    return _ACTIVE_UI_FONT_KEY, _ACTIVE_UI_SCALE_KEY


def _installed_font_families() -> set[str]:
    global _FONT_FAMILIES_CACHE
    if _FONT_FAMILIES_CACHE is None:
        try:
            if QApplication.instance() is not None:
                _FONT_FAMILIES_CACHE = set(QFontDatabase.families())
            else:
                return set()
        except Exception:
            return set()
    return _FONT_FAMILIES_CACHE


def normalize_ui_font_key(font_key: str) -> str:
    k = str(font_key or "noto_sans").strip().lower()
    valid = {item[0] for item in UI_FONT_PRESETS}
    return k if k in valid else "noto_sans"


def normalize_ui_font_scale(scale_key: str) -> str:
    k = str(scale_key or "normal").strip().lower()
    valid = {item[0] for item in UI_FONT_SCALES}
    return k if k in valid else "normal"


def resolve_ui_font_family(font_key: str = "noto_sans") -> str:
    """按预设优先级解析本机已安装的 UI 字体，跨机器无该字体时自动回退至 Microsoft YaHei UI。"""
    k = normalize_ui_font_key(font_key)
    if k in _RESOLVED_FONT_CACHE:
        return _RESOLVED_FONT_CACHE[k]
    installed = _installed_font_families()
    candidates = ("Noto Sans SC", "Microsoft YaHei UI", "Microsoft YaHei")
    for pk, _lbl, cands in UI_FONT_PRESETS:
        if pk == k:
            candidates = cands
            break
    if installed:
        for cand in candidates:
            if cand in installed:
                _RESOLVED_FONT_CACHE[k] = cand
                return cand
    chosen = candidates[0] if not installed else "Microsoft YaHei"
    if installed:
        _RESOLVED_FONT_CACHE[k] = chosen
    return chosen


def resolve_nameplate_serif_family() -> str:
    """N1 侧栏「真白」铭牌专用优雅衬线体（优先 Noto Serif SC，缺失时回退宋体/微软雅黑）。"""
    installed = _installed_font_families()
    for cand in ("Noto Serif SC", "STSong", "SimSun", "Microsoft YaHei UI"):
        if not installed or cand in installed:
            return cand
    return "Microsoft YaHei"


def ui_font_scale_factor(scale_key: str = "normal") -> float:
    k = normalize_ui_font_scale(scale_key)
    for sk, _lbl, fac in UI_FONT_SCALES:
        if sk == k:
            return fac
    return 1.0


def ui_base_weight(font_key: str = "noto_sans") -> QFont.Weight:
    """Windows DirectWrite 字重补偿：Noto Sans/Serif Regular 400 偏细，基础正文用 Medium 500 更清晰扎实。"""
    fam = resolve_ui_font_family(font_key)
    if "Noto" in fam:
        return QFont.Weight.Medium
    return QFont.Weight.Normal


def make_ui_font(
    pt: float,
    *,
    bold: bool = False,
    weight: QFont.Weight | None = None,
    ls: float = 0.4,
    font_key: str | None = None,
    scale_key: str | None = None,
    family_override: str = "",
) -> QFont:
    fk = _ACTIVE_UI_FONT_KEY if not font_key else normalize_ui_font_key(font_key)
    sk = _ACTIVE_UI_SCALE_KEY if not scale_key else normalize_ui_font_scale(scale_key)
    fam = family_override or resolve_ui_font_family(fk)
    fac = ui_font_scale_factor(sk)
    f = QFont(fam)
    f.setPointSizeF(round(float(pt) * fac, 2))
    if weight is not None:
        f.setWeight(weight)
    else:
        f.setWeight(QFont.Weight.Bold if bold else ui_base_weight(fk))
    if ls:
        f.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, float(ls))
    return f


def apply_app_typography(font_key: str = "noto_sans", scale_key: str = "normal"):
    """同步 QApplication 默认字体，让全局气泡、提示框与原生控件统一观感。"""
    global _ACTIVE_UI_FONT_KEY, _ACTIVE_UI_SCALE_KEY
    _ACTIVE_UI_FONT_KEY = normalize_ui_font_key(font_key)
    _ACTIVE_UI_SCALE_KEY = normalize_ui_font_scale(scale_key)
    app = QApplication.instance()
    if app is not None:
        app.setFont(make_ui_font(10.8, bold=False, ls=0.35, font_key=_ACTIVE_UI_FONT_KEY, scale_key=_ACTIVE_UI_SCALE_KEY))


def get_theme(name: str = "snow_blue") -> dict:
    return THEMES.get(str(name or "").strip(), THEMES["snow_blue"])


class ToggleSwitch(QWidget):
    """iOS / macOS 比例圆角滑动开关（42×24）。"""

    toggled = Signal(bool)

    def __init__(self, checked: bool = False, accent_color: str = "#4F6DF5", off_color: str = "#CBD5E1", parent=None):
        super().__init__(parent)
        self._checked = bool(checked)
        self._accent = QColor(accent_color)
        self._off = QColor(off_color)
        self._offset = 1.0 if self._checked else 0.0
        self.setFixedSize(42, 24)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

        self._anim = QPropertyAnimation(self, b"knobOffset", self)
        self._anim.setDuration(135)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)

    def get_knob_offset(self) -> float:
        return self._offset

    def set_knob_offset(self, val: float):
        self._offset = float(val)
        self.update()

    knobOffset = Property(float, get_knob_offset, set_knob_offset)

    def set_colors(self, accent: str, off_color: str = "#CBD5E1"):
        self._accent = QColor(accent)
        self._off = QColor(off_color)
        self.update()

    def set_accent(self, color: str):
        self._accent = QColor(color)
        self.update()

    def isChecked(self) -> bool:
        return self._checked

    def setChecked(self, val: bool, animate: bool = False):
        target = bool(val)
        if target == self._checked:
            self._offset = 1.0 if target else 0.0
            self.update()
            return
        self._checked = target
        if animate:
            self._anim.stop()
            self._anim.setStartValue(self._offset)
            self._anim.setEndValue(1.0 if target else 0.0)
            self._anim.start()
        else:
            self._offset = 1.0 if target else 0.0
            self.update()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(event.position().toPoint()):
            self.setChecked(not self._checked, animate=True)
            self.toggled.emit(self._checked)
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)

        r = int(self._off.red() + (self._accent.red() - self._off.red()) * self._offset)
        g = int(self._off.green() + (self._accent.green() - self._off.green()) * self._offset)
        b = int(self._off.blue() + (self._accent.blue() - self._off.blue()) * self._offset)

        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(r, g, b))
        p.drawRoundedRect(QRectF(0, 0, self.width(), self.height()), 12, 12)

        knob_d = 18.0
        min_x = 3.0
        max_x = self.width() - knob_d - 3.0
        kx = min_x + (max_x - min_x) * self._offset
        p.setBrush(QColor("#FFFFFF"))
        p.drawEllipse(QRectF(kx, 3.0, knob_d, knob_d))


class SegmentedControl(QFrame):
    """macOS / Raycast 风格分段胶囊控制器（v6 饱满字重 + 全局字体/字号联动 + QComboBox 兼容接口）。"""

    changed = Signal(object)

    def __init__(
        self,
        items: list[tuple[str, object]],
        current=None,
        theme: dict | None = None,
        font_key: str = "noto_sans",
        scale_key: str = "normal",
        parent=None,
    ):
        super().__init__(parent)
        self.setObjectName("SegmentedControl")
        self._items = list(items)
        self._buttons: list[tuple[object, QPushButton]] = []
        self._current = current if current is not None else (items[0][1] if items else None)
        self._theme = theme or get_theme("snow_blue")
        self._font_key = normalize_ui_font_key(font_key)
        self._scale_key = normalize_ui_font_scale(scale_key)

        lay = QHBoxLayout(self)
        lay.setContentsMargins(3, 3, 3, 3)
        lay.setSpacing(3)

        for label, value in self._items:
            btn = QPushButton(label, self)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setFixedHeight(33)
            btn.clicked.connect(lambda _=False, v=value: self._on_click(v))
            lay.addWidget(btn)
            self._buttons.append((value, btn))

        self.apply_theme(self._theme, font_key=self._font_key, scale_key=self._scale_key)

    def _on_click(self, val):
        if val == self._current:
            return
        self._current = val
        self._update_styles()
        self.changed.emit(val)

    def value(self):
        return self._current

    def setValue(self, val):
        self._current = val
        self._update_styles()

    def findData(self, val) -> int:
        for i, (v, _btn) in enumerate(self._buttons):
            if v == val:
                return i
        return -1

    def setCurrentIndex(self, idx: int):
        if 0 <= idx < len(self._buttons):
            self.setValue(self._buttons[idx][0])

    def currentData(self):
        return self._current

    def apply_theme(self, t: dict, font_key: str | None = None, scale_key: str | None = None):
        self._theme = t
        if font_key is not None:
            self._font_key = normalize_ui_font_key(font_key)
        if scale_key is not None:
            self._scale_key = normalize_ui_font_scale(scale_key)
        self.setStyleSheet(
            f"QFrame#SegmentedControl {{ background-color: {t['card_alt']}; border: 1px solid {t['border']}; border-radius: 10px; }}"
        )
        self._update_styles()

    def _update_styles(self):
        t = self._theme
        fam = resolve_ui_font_family(self._font_key)
        pt = round(11.0 * ui_font_scale_factor(self._scale_key), 2)
        base_w = 500 if "Noto" in fam else 400
        for val, btn in self._buttons:
            if val == self._current:
                btn.setFont(make_ui_font(11.0, bold=True, ls=0.45, font_key=self._font_key, scale_key=self._scale_key))
                btn.setStyleSheet(
                    f"QPushButton {{ background-color: {t['card']}; color: {t['text']}; border: 1px solid {t['border']};"
                    f" border-radius: 7px; padding: 0 12px; font-family: '{fam}'; font-size: {pt}pt; font-weight: 700; }}"
                )
            else:
                btn.setFont(make_ui_font(10.8, bold=False, ls=0.4, font_key=self._font_key, scale_key=self._scale_key))
                btn.setStyleSheet(
                    f"QPushButton {{ background: transparent; color: {t['text_muted']}; border: none;"
                    f" border-radius: 7px; padding: 0 12px; font-family: '{fam}'; font-size: {pt}pt; font-weight: {base_w}; }}"
                    f"QPushButton:hover {{ color: {t['text']}; }}"
                )


class InsetGroup(QFrame):
    """macOS Sequoia / Linear 风格内嵌分组卡片，自动在相邻行之间画 1px 细分割线。"""

    def __init__(self, theme: dict | None = None, parent=None):
        super().__init__(parent)
        self.setObjectName("InsetGroup")
        self._theme = theme or get_theme("snow_blue")
        self._dividers: list[QFrame] = []
        self._lay = QVBoxLayout(self)
        self._lay.setContentsMargins(0, 0, 0, 0)
        self._lay.setSpacing(0)
        self.apply_theme(self._theme)

    def add_row(self, row_widget: QWidget):
        if self._lay.count() > 0:
            div = QFrame(self)
            div.setFixedHeight(1)
            div.setStyleSheet(f"background-color: {self._theme['border']}; border: none;")
            self._lay.addWidget(div)
            self._dividers.append(div)
        row_widget.setParent(self)
        self._lay.addWidget(row_widget)

    def apply_theme(self, t: dict):
        self._theme = t
        self.setStyleSheet(
            f"QFrame#InsetGroup {{ background-color: {t['card']}; border: 1px solid {t['border']}; border-radius: 13px; }}"
        )
        for div in self._dividers:
            div.setStyleSheet(f"background-color: {t['border']}; border: none;")


class HintBadge(QLabel):
    """清晰的 19×19 圆形「?」悬停提示角标，用于取代冗余的 30 字灰字说明长条墙。"""

    def __init__(self, tooltip: str, theme: dict | None = None, parent=None):
        super().__init__("?", parent)
        self._theme = theme or get_theme("snow_blue")
        self.setFixedSize(19, 19)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setCursor(Qt.CursorShape.WhatsThisCursor)
        self.setToolTip(tooltip)
        self.setFont(QFont("Segoe UI", 8.8, QFont.Weight.Bold))
        self.apply_theme(self._theme)

    def apply_theme(self, t: dict):
        self._theme = t
        self.setStyleSheet(
            f"QLabel {{ background-color: {t['card_alt']}; color: {t['text_muted']};"
            f" border-radius: 9px; border: 1px solid {t['border']}; }}"
            f"QLabel:hover {{ color: {t['accent']}; border-color: {t['accent']}; }}"
        )


class CheckChip(QFrame):
    """v6 可勾选胶囊芯片（ToggleSwitch 接口兼容），支持中文主名 + 轻量副标 ID + 高危徽标 + 「?」提示。"""

    toggled = Signal(bool)

    def __init__(
        self,
        label: str,
        checked: bool = False,
        tooltip: str = "",
        badge: str = "",
        sub_text: str = "",
        theme: dict | None = None,
        font_key: str = "noto_sans",
        scale_key: str = "normal",
        parent=None,
    ):
        super().__init__(parent)
        self.setObjectName("CheckChip")
        self._checked = bool(checked)
        self._label_text = label
        self._badge_text = badge
        self._theme = theme or get_theme("snow_blue")
        self._font_key = normalize_ui_font_key(font_key)
        self._scale_key = normalize_ui_font_scale(scale_key)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMinimumHeight(46)
        if tooltip:
            self.setToolTip(tooltip)

        lay = QHBoxLayout(self)
        lay.setContentsMargins(14, 7, 12, 7)
        lay.setSpacing(9)

        self._dot = QLabel(self)
        self._dot.setFixedSize(18, 18)
        self._dot.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._dot.setFont(QFont("Segoe UI", 8.6, QFont.Weight.Bold))

        self._lbl = QLabel(label, self)
        self._lbl.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self._dot.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

        lay.addWidget(self._dot, 0, Qt.AlignmentFlag.AlignVCenter)
        lay.addWidget(self._lbl, 0 if sub_text else 1, Qt.AlignmentFlag.AlignVCenter)

        self._sub_lbl: QLabel | None = None
        if sub_text:
            self._sub_lbl = QLabel(sub_text, self)
            self._sub_lbl.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
            lay.addWidget(self._sub_lbl, 1, Qt.AlignmentFlag.AlignVCenter)

        self._badge: QLabel | None = None
        if badge:
            self._badge = QLabel(badge, self)
            self._badge.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
            lay.addWidget(self._badge, 0, Qt.AlignmentFlag.AlignVCenter)

        self._hint: HintBadge | None = None
        if tooltip:
            self._hint = HintBadge(tooltip, self._theme, self)
            lay.addWidget(self._hint, 0, Qt.AlignmentFlag.AlignVCenter)

        self.apply_theme(self._theme, font_key=self._font_key, scale_key=self._scale_key)

    def isChecked(self) -> bool:
        return self._checked

    def setChecked(self, val: bool, animate: bool = False):
        target = bool(val)
        if target == self._checked:
            return
        self._checked = target
        self._refresh_visual()

    def set_colors(self, accent: str, off_color: str = "#CBD5E1"):
        self._refresh_visual()

    def apply_theme(self, t: dict, font_key: str | None = None, scale_key: str | None = None):
        self._theme = t
        if font_key is not None:
            self._font_key = normalize_ui_font_key(font_key)
        if scale_key is not None:
            self._scale_key = normalize_ui_font_scale(scale_key)
        if self._hint is not None:
            self._hint.apply_theme(t)
        self._refresh_visual()

    def _refresh_visual(self):
        t = self._theme
        fam = resolve_ui_font_family(self._font_key)
        pt = round(11.2 * ui_font_scale_factor(self._scale_key), 2)
        base_w = 500 if "Noto" in fam else 400
        self._lbl.setFont(
            make_ui_font(11.2, bold=self._checked, ls=0.45, font_key=self._font_key, scale_key=self._scale_key)
        )
        if self._checked:
            self.setStyleSheet(
                f"QFrame#CheckChip {{ background-color: {t['accent_soft']}; border: 1.3px solid {t['accent']}; border-radius: 11px; }}"
            )
            self._dot.setText("✓")
            self._dot.setStyleSheet(
                f"QLabel {{ background-color: {t['accent']}; color: #FFFFFF; border: none; border-radius: 9px; }}"
            )
            self._lbl.setStyleSheet(
                f"color: {t['text']}; font-family: '{fam}'; font-size: {pt}pt; font-weight: 700; background: transparent;"
            )
        else:
            self.setStyleSheet(
                f"QFrame#CheckChip {{ background-color: {t['bg']}; border: 1px solid {t['border']}; border-radius: 11px; }}"
                f"QFrame#CheckChip:hover {{ border-color: {t['accent']}; background-color: {t['card_alt']}; }}"
            )
            self._dot.setText("")
            self._dot.setStyleSheet(
                f"QLabel {{ background-color: {t['card']}; border: 1.3px solid {t['switch_off']}; border-radius: 9px; }}"
            )
            self._lbl.setStyleSheet(
                f"color: {t['text_muted']}; font-family: '{fam}'; font-size: {pt}pt; font-weight: {base_w}; background: transparent;"
            )
        if self._sub_lbl is not None:
            sub_pt = round(9.6 * ui_font_scale_factor(self._scale_key), 2)
            self._sub_lbl.setFont(QFont("Segoe UI", sub_pt, QFont.Weight.Normal))
            self._sub_lbl.setStyleSheet(f"color: {t['text_muted']}; font-size: {sub_pt}pt; background: transparent;")
        if self._badge is not None:
            bd_pt = round(9.4 * ui_font_scale_factor(self._scale_key), 2)
            self._badge.setFont(make_ui_font(9.4, bold=True, ls=0.25, font_key=self._font_key, scale_key=self._scale_key))
            self._badge.setStyleSheet(
                f"QLabel {{ background-color: {t['warn_soft']}; color: {t['warn_text']};"
                f" border-radius: 5px; padding: 2px 7px; font-size: {bd_pt}pt; font-weight: 700; }}"
            )

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(event.position().toPoint()):
            self._checked = not self._checked
            self._refresh_visual()
            self.toggled.emit(self._checked)
            event.accept()
            return
        super().mouseReleaseEvent(event)


def build_menu_qss(theme: dict, font_key: str | None = None, scale_key: str | None = None) -> str:
    fk = _ACTIVE_UI_FONT_KEY if not font_key else normalize_ui_font_key(font_key)
    sk = _ACTIVE_UI_SCALE_KEY if not scale_key else normalize_ui_font_scale(scale_key)
    fam = resolve_ui_font_family(fk)
    pt = round(10.5 * ui_font_scale_factor(sk), 2)
    return f"""
    QMenu {{
        background-color: {theme['card']};
        color: {theme['text']};
        border: 1px solid {theme['border']};
        border-radius: 10px;
        padding: 5px;
        font-family: "{fam}", "Microsoft YaHei UI";
        font-size: {pt}pt;
    }}
    QMenu::item {{
        padding: 7px 24px 7px 14px;
        border-radius: 6px;
    }}
    QMenu::item:selected {{
        background-color: {theme['accent_soft']};
        color: {theme['text']};
    }}
    QMenu::separator {{
        height: 1px;
        background: {theme['border']};
        margin: 4px 8px;
    }}
    """


_CHEVRON_CACHE: dict[str, str] = {}


def _chevron_icon_url(color_hex: str) -> str:
    """生成高分抗锯齿下拉箭头 PNG 缓存供 QComboBox::down-arrow 使用，兼容源码与打包环境。"""
    key = str(color_hex or "#50485E").strip().lower()
    cached = _CHEVRON_CACHE.get(key)
    if cached and Path(cached).exists():
        return Path(cached).as_posix()
    safe = "".join(ch for ch in key if ch.isalnum()) or "muted"
    out = Path(tempfile.gettempdir()) / f"mashiro_ui_chevron_{safe}.png"
    try:
        img = QImage(24, 24, QImage.Format.Format_ARGB32_Premultiplied)
        img.fill(Qt.GlobalColor.transparent)
        p = QPainter(img)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        pen = QPen(QColor(key), 2.4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
        p.setPen(pen)
        path = QPainterPath()
        path.moveTo(QPointF(5.5, 9.0))
        path.lineTo(QPointF(12.0, 15.5))
        path.lineTo(QPointF(18.5, 9.0))
        p.drawPath(path)
        p.end()
        if img.save(str(out), "PNG"):
            _CHEVRON_CACHE[key] = str(out)
            return out.as_posix()
    except Exception:
        pass
    return ""


def build_dialog_qss(t: dict, font_key: str | None = None, scale_key: str | None = None) -> str:
    fk = _ACTIVE_UI_FONT_KEY if not font_key else normalize_ui_font_key(font_key)
    sk = _ACTIVE_UI_SCALE_KEY if not scale_key else normalize_ui_font_scale(scale_key)
    fam = resolve_ui_font_family(fk)
    fac = ui_font_scale_factor(sk)
    chev_url = _chevron_icon_url(t["text_muted"])
    chev_rule = f'image: url("{chev_url}"); width: 13px; height: 13px;' if chev_url else "width: 0px; height: 0px;"
    base_w = 500 if "Noto" in fam else 400
    pt_body = round(11.0 * fac, 2)
    pt_title = round(19.5 * fac, 2)
    pt_group = round(11.8 * fac, 2)
    pt_muted = round(10.6 * fac, 2)
    pt_btn = round(10.8 * fac, 2)
    pt_chip = round(10.2 * fac, 2)
    pt_val = round(10.6 * fac, 2)

    sb_text = t.get("sidebar_text", t["text"])
    sb_muted = t.get("sidebar_muted", t["text_muted"])
    sb_active_bg = t.get("sidebar_active_bg", t["accent_soft"])
    sb_hover_bg = t.get("sidebar_hover_bg", t["card_alt"])
    sb_active_text = t.get("sidebar_active_text", t["accent"])

    # 关键修复：绝不对裸 QLabel 一刀切写 font-size，避免压扁自定义铭牌和各级标题！
    return f"""
    QDialog, QWidget#SettingsRoot, QStackedWidget, QScrollArea, QScrollArea > QWidget > QWidget, QWidget#ScrollPage {{
        background-color: {t['bg']};
        color: {t['text']};
        font-family: "{fam}", "Microsoft YaHei UI";
        font-size: {pt_body}pt;
        font-weight: {base_w};
        border: none;
    }}
    QWidget#Sidebar {{
        background-color: {t['sidebar']};
        border-right: 1px solid {t['border']};
    }}
    QWidget#Sidebar QLabel {{
        color: {sb_text};
    }}
    QWidget#Sidebar QLabel.Muted {{
        color: {sb_muted};
    }}
    QFrame#FooterBar {{
        background-color: {t['card']};
        border-top: 1px solid {t['border']};
    }}
    QFrame.SettingCard {{
        background-color: {t['card']};
        border: 1px solid {t['border']};
        border-radius: 13px;
    }}
    QLabel {{
        color: {t['text']};
        background: transparent;
    }}
    QLabel.Muted {{
        color: {t['text_muted']};
        font-size: {pt_muted}pt;
        font-weight: {base_w};
    }}
    QLabel.PageTitle {{
        font-size: {pt_title}pt;
        font-weight: 700;
        color: {t['text']};
    }}
    QLabel.GroupTitle {{
        font-size: {pt_group}pt;
        font-weight: 700;
        color: {t['text_muted']};
        padding-left: 2px;
    }}
    QLabel.ValBadge {{
        background-color: {t['accent_soft']};
        color: {t['accent']};
        border: none;
        border-radius: 7px;
        padding: 3px 8px;
        font-family: "Segoe UI", "{fam}";
        font-size: {pt_val}pt;
        font-weight: 700;
    }}
    QPushButton.NavBtn {{
        text-align: left;
        padding: 9px 12px;
        border: none;
        border-radius: 7px;
        background: transparent;
        color: {sb_muted};
        font-size: {pt_body}pt;
    }}
    QPushButton.NavBtn:hover {{
        background-color: {sb_hover_bg};
        color: {sb_text};
    }}
    QPushButton.NavBtn[active="true"] {{
        background-color: {sb_active_bg};
        color: {sb_active_text};
        font-weight: 700;
    }}
    QPushButton.PrimaryBtn {{
        background-color: {t['accent']};
        color: #FFFFFF;
        border: none;
        border-radius: 9px;
        padding: 8px 18px;
        font-family: "{fam}", "Microsoft YaHei UI";
        font-size: {pt_btn}pt;
        font-weight: 700;
    }}
    QPushButton.PrimaryBtn:hover {{
        background-color: {t['accent_hover']};
    }}
    QPushButton.SoftBtn {{
        background-color: {t['card']};
        color: {t['text']};
        border: 1px solid {t['border']};
        border-radius: 9px;
        padding: 7px 14px;
        font-family: "{fam}", "Microsoft YaHei UI";
        font-size: {pt_btn}pt;
        font-weight: {base_w};
    }}
    QPushButton.SoftBtn:hover {{
        border-color: {t['accent']};
        background-color: {t['card_alt']};
    }}
    QPushButton.ChipBtn {{
        background-color: {t['card_alt']};
        color: {t['text']};
        border: 1px solid {t['border']};
        border-radius: 8px;
        padding: 5px 12px;
        font-family: "{fam}", "Microsoft YaHei UI";
        font-size: {pt_chip}pt;
        font-weight: {base_w};
    }}
    QPushButton.ChipBtn:hover {{
        border-color: {t['accent']};
        color: {t['accent']};
    }}
    QLineEdit, QComboBox, QTextEdit, QDateEdit, QTimeEdit, QSpinBox {{
        background-color: {t['bg']};
        color: {t['text']};
        border: 1px solid {t['border']};
        border-radius: 9px;
        padding: 7px 12px;
        font-family: "{fam}", "Microsoft YaHei UI";
        font-size: {pt_body}pt;
        font-weight: {base_w};
        selection-background-color: {t['accent']};
    }}
    QLineEdit:focus, QComboBox:focus, QTextEdit:focus, QDateEdit:focus, QTimeEdit:focus, QSpinBox:focus {{
        border: 1.5px solid {t['accent']};
    }}
    QComboBox {{
        padding-right: 28px;
    }}
    QComboBox::drop-down, QDateEdit::drop-down {{
        subcontrol-origin: padding;
        subcontrol-position: top right;
        width: 28px;
        border: none;
        background: transparent;
    }}
    QComboBox::down-arrow, QDateEdit::down-arrow {{
        {chev_rule}
        margin-right: 6px;
    }}
    QDateEdit::up-button, QDateEdit::down-button, QTimeEdit::up-button, QTimeEdit::down-button, QSpinBox::up-button, QSpinBox::down-button {{
        width: 18px;
        border: none;
        background: transparent;
    }}
    QComboBox QAbstractItemView {{
        background-color: {t['card']};
        color: {t['text']};
        border: 1px solid {t['border']};
        border-radius: 9px;
        padding: 4px;
        font-family: "{fam}", "Microsoft YaHei UI";
        font-size: {pt_body}pt;
        selection-background-color: {t['accent_soft']};
        selection-color: {t['text']};
        outline: none;
    }}
    QSlider::groove:horizontal {{
        height: 5px;
        background: {t['border']};
        border-radius: 2.5px;
    }}
    QSlider::sub-page:horizontal {{
        background: {t['accent']};
        border-radius: 2.5px;
    }}
    QSlider::handle:horizontal {{
        width: 16px;
        height: 16px;
        margin: -5.5px 0;
        border-radius: 8px;
        background: #FFFFFF;
        border: 2.2px solid {t['accent']};
    }}
    QScrollArea {{
        border: none;
        background: transparent;
    }}
    QScrollBar:vertical {{
        width: 6px;
        background: transparent;
    }}
    QScrollBar::handle:vertical {{
        background: {t['border']};
        border-radius: 3px;
        min-height: 28px;
    }}
    QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
        height: 0px;
    }}
    """
