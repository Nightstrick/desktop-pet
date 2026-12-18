"""克制极简设计系统（Linear / macOS Sequoia / Raycast 灵感）：三套低饱和高质感配色与原生感控件。"""
from PySide6.QtCore import Property, QEasingCurve, QPropertyAnimation, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter
from PySide6.QtWidgets import QFrame, QHBoxLayout, QPushButton, QVBoxLayout, QWidget


THEMES: dict[str, dict] = {
    "snow_blue": {
        "name": "素瓷浅色",
        "desc": "柔和浅灰底板 · 雾蓝点缀",
        "bg": "#F7F8FA",
        "sidebar": "#F0F2F6",
        "card": "#FFFFFF",
        "card_alt": "#F3F4F6",
        "border": "#E5E7EB",
        "accent": "#4F6DF5",
        "accent_hover": "#3E5CE0",
        "accent_soft": "#EEF2FF",
        "text": "#111827",
        "text_muted": "#6B7280",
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
        "border": "#2A303C",
        "accent": "#6B8AFF",
        "accent_hover": "#5374F5",
        "accent_soft": "#1F2942",
        "text": "#ECEEF2",
        "text_muted": "#8A94A6",
        "switch_off": "#3A4150",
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
        "card_alt": "#F7EFF2",
        "border": "#EBDCE2",
        "accent": "#C85A82",
        "accent_hover": "#B14970",
        "accent_soft": "#FDF1F5",
        "text": "#2D1F25",
        "text_muted": "#7D646E",
        "switch_off": "#DCC8D0",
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
        "card_alt": "#F2ECE6",
        "border": "#E5DDD5",
        "accent": "#5B7CFA",
        "accent_hover": "#4667E8",
        "accent_soft": "#EAEFFF",
        "text": "#2C2836",
        "text_muted": "#746B7A",
        "switch_off": "#D1C8C0",
        "warn_bg": "#FFFDF5",
        "warn_border": "#D97706",
        "warn_text": "#92400E",
        "warn_soft": "#FEF3C7",
        "danger": "#DC2626",
        "success": "#059669",
        "bubble_rgba": (255, 252, 247, 248),
        "bubble_border_rgba": (222, 212, 204, 242),
        "confirm_rgba": (255, 252, 242, 250),
        "sidebar_text": "#F7F2EA",
        "sidebar_muted": "#B9C0D9",
        "sidebar_active_bg": "#363E63",
        "sidebar_hover_bg": "#2E3557",
        "sidebar_active_text": "#FFE7C2",
        "header_grad": ("#232A45", "#3C4C78"),
        "is_dark": False,
    },
}


def get_theme(name: str = "snow_blue") -> dict:
    return THEMES.get(str(name or "").strip(), THEMES["snow_blue"])


class ToggleSwitch(QWidget):
    """iOS / macOS 比例圆角滑动开关（38×22）。"""

    toggled = Signal(bool)

    def __init__(self, checked: bool = False, accent_color: str = "#4F6DF5", off_color: str = "#CBD5E1", parent=None):
        super().__init__(parent)
        self._checked = bool(checked)
        self._accent = QColor(accent_color)
        self._off = QColor(off_color)
        self._offset = 1.0 if self._checked else 0.0
        self.setFixedSize(38, 22)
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
        p.drawRoundedRect(QRectF(0, 0, self.width(), self.height()), 11, 11)

        knob_d = 16.0
        min_x = 3.0
        max_x = self.width() - knob_d - 3.0
        kx = min_x + (max_x - min_x) * self._offset
        p.setBrush(QColor("#FFFFFF"))
        p.drawEllipse(QRectF(kx, 3.0, knob_d, knob_d))


class SegmentedControl(QFrame):
    """macOS / Raycast 风格分段胶囊控制器。"""

    changed = Signal(object)

    def __init__(self, items: list[tuple[str, object]], current=None, theme: dict | None = None, parent=None):
        super().__init__(parent)
        self.setObjectName("SegmentedControl")
        self._items = list(items)
        self._buttons: list[tuple[object, QPushButton]] = []
        self._current = current if current is not None else (items[0][1] if items else None)
        self._theme = theme or get_theme("snow_blue")

        lay = QHBoxLayout(self)
        lay.setContentsMargins(3, 3, 3, 3)
        lay.setSpacing(2)

        for label, value in self._items:
            btn = QPushButton(label, self)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setFont(QFont("Microsoft YaHei", 9.5))
            btn.setFixedHeight(30)
            btn.clicked.connect(lambda _=False, v=value: self._on_click(v))
            lay.addWidget(btn)
            self._buttons.append((value, btn))

        self.apply_theme(self._theme)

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

    def apply_theme(self, t: dict):
        self._theme = t
        self.setStyleSheet(
            f"QFrame#SegmentedControl {{ background-color: {t['card_alt']}; border: 1px solid {t['border']}; border-radius: 8px; }}"
        )
        self._update_styles()

    def _update_styles(self):
        t = self._theme
        for val, btn in self._buttons:
            if val == self._current:
                btn.setStyleSheet(
                    f"QPushButton {{ background-color: {t['card']}; color: {t['text']}; border: 1px solid {t['border']};"
                    f" border-radius: 6px; padding: 0 11px; font-weight: bold; }}"
                )
            else:
                btn.setStyleSheet(
                    f"QPushButton {{ background: transparent; color: {t['text_muted']}; border: none;"
                    f" border-radius: 6px; padding: 0 11px; }}"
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
            f"QFrame#InsetGroup {{ background-color: {t['card']}; border: 1px solid {t['border']}; border-radius: 10px; }}"
        )
        for div in self._dividers:
            div.setStyleSheet(f"background-color: {t['border']}; border: none;")


def build_menu_qss(theme: dict) -> str:
    return f"""
    QMenu {{
        background-color: {theme['card']};
        color: {theme['text']};
        border: 1px solid {theme['border']};
        border-radius: 10px;
        padding: 5px;
        font-family: "Microsoft YaHei";
        font-size: 10pt;
    }}
    QMenu::item {{
        padding: 6px 22px 6px 12px;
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


def build_dialog_qss(t: dict) -> str:
    sb_text = t.get("sidebar_text", t["text"])
    sb_muted = t.get("sidebar_muted", t["text_muted"])
    sb_active_bg = t.get("sidebar_active_bg", t["accent_soft"])
    sb_hover_bg = t.get("sidebar_hover_bg", t["card_alt"])
    sb_active_text = t.get("sidebar_active_text", t["accent"])
    return f"""
    QDialog, QWidget#SettingsRoot, QStackedWidget, QScrollArea, QScrollArea > QWidget > QWidget, QWidget#ScrollPage {{
        background-color: {t['bg']};
        color: {t['text']};
        font-family: "Microsoft YaHei";
        font-size: 10pt;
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
        background-color: {t['bg']};
        border-top: 1px solid {t['border']};
    }}
    QFrame.SettingCard {{
        background-color: {t['card']};
        border: 1px solid {t['border']};
        border-radius: 10px;
    }}
    QLabel {{
        color: {t['text']};
        background: transparent;
        font-size: 10pt;
    }}
    QLabel.Muted {{
        color: {t['text_muted']};
        font-size: 9.5pt;
    }}
    QLabel.PageTitle {{
        font-size: 16pt;
        font-weight: bold;
        color: {t['text']};
    }}
    QLabel.GroupTitle {{
        font-size: 10pt;
        font-weight: bold;
        color: {t['text_muted']};
        padding-left: 2px;
    }}
    QLabel.ValBadge {{
        background-color: {t['card_alt']};
        color: {t['text']};
        border: 1px solid {t['border']};
        border-radius: 5px;
        padding: 2px 6px;
        font-family: "Consolas", "Microsoft YaHei";
        font-size: 9.5pt;
    }}
    QPushButton.NavBtn {{
        text-align: left;
        padding: 9px 12px;
        border: none;
        border-radius: 7px;
        background: transparent;
        color: {sb_muted};
        font-size: 10.5pt;
    }}
    QPushButton.NavBtn:hover {{
        background-color: {sb_hover_bg};
        color: {sb_text};
    }}
    QPushButton.NavBtn[active="true"] {{
        background-color: {sb_active_bg};
        color: {sb_active_text};
        font-weight: bold;
    }}
    QPushButton.PrimaryBtn {{
        background-color: {t['accent']};
        color: #FFFFFF;
        border: none;
        border-radius: 7px;
        padding: 7px 16px;
        font-size: 10pt;
        font-weight: bold;
    }}
    QPushButton.PrimaryBtn:hover {{
        background-color: {t['accent_hover']};
    }}
    QPushButton.SoftBtn {{
        background-color: {t['card']};
        color: {t['text']};
        border: 1px solid {t['border']};
        border-radius: 7px;
        padding: 6px 12px;
        font-size: 10pt;
    }}
    QPushButton.SoftBtn:hover {{
        border-color: {t['accent']};
        background-color: {t['card_alt']};
    }}
    QPushButton.ChipBtn {{
        background-color: {t['card_alt']};
        color: {t['text']};
        border: 1px solid {t['border']};
        border-radius: 6px;
        padding: 4px 10px;
        font-size: 9.5pt;
    }}
    QPushButton.ChipBtn:hover {{
        border-color: {t['accent']};
        color: {t['accent']};
    }}
    QLineEdit, QComboBox, QTextEdit, QDateEdit, QTimeEdit, QSpinBox {{
        background-color: {t['bg']};
        color: {t['text']};
        border: 1px solid {t['border']};
        border-radius: 8px;
        padding: 6px 10px;
        font-size: 10pt;
        selection-background-color: {t['accent']};
    }}
    QLineEdit:focus, QComboBox:focus, QTextEdit:focus, QDateEdit:focus, QTimeEdit:focus, QSpinBox:focus {{
        border: 1.5px solid {t['accent']};
    }}
    QComboBox {{
        padding-right: 26px;
    }}
    QComboBox::drop-down, QDateEdit::drop-down {{
        subcontrol-origin: padding;
        subcontrol-position: top right;
        width: 24px;
        border: none;
        background: transparent;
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
        border-radius: 8px;
        padding: 4px;
        selection-background-color: {t['accent_soft']};
        selection-color: {t['text']};
        outline: none;
    }}
    QSlider::groove:horizontal {{
        height: 4px;
        background: {t['border']};
        border-radius: 2px;
    }}
    QSlider::sub-page:horizontal {{
        background: {t['accent']};
        border-radius: 2px;
    }}
    QSlider::handle:horizontal {{
        width: 14px;
        height: 14px;
        margin: -5px 0;
        border-radius: 7px;
        background: #FFFFFF;
        border: 2px solid {t['accent']};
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
        min-height: 24px;
    }}
    QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
        height: 0px;
    }}
    """
