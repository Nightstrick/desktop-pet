"""真白偏好设置中心 v6（Linear / macOS Sequoia / Raycast 风格）：
- N1 思源宋体宽字距「真白 · MASHIRO」铭牌 + 绿点状态胶囊 + 纯单列舒展侧栏导航
- 全局字体与字号双热切换（思源黑体 / MiSans / 思源宋体 / 微软雅黑 × 紧凑 / 标准 / 舒适大字）
- Windows DirectWrite 校准字重（Medium 500 基础 + Bold 700 重点，10.6pt 底线零碎字）
- 语音页整宽水平排布 + 状态胶囊、权重路径独占整行零截断、26 项能力显示直观中文名
- 侧栏 Ctrl+F 独立悬浮 Spotlight 全局搜索，直达任意设置项并高亮目标卡片
"""
import copy
import os
from pathlib import Path
import sys
from typing import Callable, Optional

from PySide6.QtCore import QEvent, QPointF, QRectF, Qt, QThread, QTimer, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QIcon,
    QKeySequence,
    QPainter,
    QPainterPath,
    QPalette,
    QPen,
    QPixmap,
    QShortcut,
)
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSlider,
    QStackedWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from pet.agent.llm import API_PRESETS, OllamaLLM, OpenAICompatibleLLM
from pet.core.event_bus import (
    bus,
    EVENT_CONFIG_CHANGED,
    EVENT_NOTES_UPDATED,
    EVENT_OPEN_CHAT_WINDOW,
    EVENT_OPEN_NOTES,
    EVENT_OPEN_TIMER,
    EVENT_PLAY_ANIMATION,
)
from pet.core.logging import log_swallowed
from pet.core.state_machine import PetState, STATE_META
from pet.paths import CONFIG
from pet.services.campus_net import CAMPUS_CARRIERS, DEFAULT_PORTAL_URL, connect_campus_network
from pet.services.tts_service import (
    GEMINI_VOICES,
    SAMPLE_SENTENCES,
    TTS_LANGUAGES,
    TTSService,
    get_system_memory_usage,
    normalize_tts_language,
)
from pet.skills.base import REGISTRY
from pet.skills.builtin.system import BROWSER_PRESETS
from pet.ui.avatar_utils import (
    has_custom_avatar,
    load_mashiro_avatar,
    reset_custom_avatar,
    save_custom_avatar,
)
from pet.ui.icons import make_icon
from pet.ui.note_editor import format_friendly_remind
from pet.ui.theme import (
    CheckChip,
    HintBadge,
    InsetGroup,
    SegmentedControl,
    THEMES,
    ToggleSwitch,
    UI_FONT_PRESETS,
    UI_FONT_SCALES,
    build_dialog_qss,
    get_theme,
    make_ui_font,
    normalize_ui_font_key,
    normalize_ui_font_scale,
    resolve_nameplate_serif_family,
    resolve_ui_font_family,
    ui_font_scale_factor,
)


_CAT_BAR_COLORS: dict[str, str] = {
    "情绪反应": "#5B7CFA",
    "日常陪伴": "#2E9E76",
    "对话与移动": "#D97706",
    "待机与休息": "#8B5CF6",
}

_THEME_SHORT_DESC: dict[str, str] = {
    "snow_blue": "清新雾蓝",
    "midnight": "夜间护眼",
    "sakura": "柔和豆沙",
    "starlight": "星夜米白",
}

_SKILL_CN_NAMES: dict[str, str] = {
    "read_clipboard": "读取剪贴板",
    "write_clipboard": "写入剪贴板",
    "search_files": "搜索本地文件",
    "open_path": "打开文件目录",
    "read_file_preview": "预览文本内容",
    "media_control": "音量与媒体控制",
    "system_status": "查看电脑状态",
    "connect_campus_wifi": "连接校园网",
    "add_note": "添加便签待办",
    "list_notes": "查看便签列表",
    "complete_note": "完成指定待办",
    "delete_note": "删除便签记录",
    "calculate": "快捷数学计算",
    "get_weather": "查询实时天气",
    "run_command": "执行系统命令",
    "get_time": "获取当前时间",
    "open_app": "打开软件应用",
    "open_url": "网页与搜索",
    "take_screenshot": "屏幕截图贴图",
    "lock_screen": "锁定电脑屏幕",
    "system_power": "睡眠关机重启",
    "set_timer": "设置倒计时",
    "manage_timers": "管理运行计时",
    "list_windows": "列出打开窗口",
    "focus_window": "切换置顶窗口",
    "show_desktop": "一键显示桌面",
}

_TTS_EMO_STYLE_CLEAN = [
    ("稳重自然", "balanced"),
    ("丰富戏剧", "expressive"),
    ("恒定温柔", "neutral_only"),
]

_GSV_IDLE_CLEAN = [
    ("关闭", 0),
    ("15 分钟", 15),
    ("30 分钟", 30),
    ("60 分钟", 60),
    ("120 分钟", 120),
]

_GSV_MEM_CLEAN = [
    ("关闭", 0),
    ("88%", 88),
    ("92%", 92),
    ("95%", 95),
    ("97%", 97),
]


def _is_windows_autostart_enabled() -> bool:
    if sys.platform != "win32":
        return False
    try:
        import winreg

        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Run",
            0,
            winreg.KEY_READ,
        ) as key:
            for val_name in ("DesktopPetMashiro", "DesktopPetShirone"):
                try:
                    winreg.QueryValueEx(key, val_name)
                    return True
                except FileNotFoundError:
                    continue
            return False
    except OSError:
        return False


def _set_windows_autostart(enabled: bool) -> bool:
    if sys.platform != "win32":
        return False
    try:
        import winreg

        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Run",
            0,
            winreg.KEY_SET_VALUE,
        ) as key:
            if enabled:
                if getattr(sys, "frozen", False):
                    cmd = f'"{sys.executable}"'
                else:
                    pyw = Path(sys.executable).with_name("pythonw.exe")
                    exe = str(pyw) if pyw.exists() else sys.executable
                    cmd = f'"{exe}" -m pet'
                winreg.SetValueEx(key, "DesktopPetMashiro", 0, winreg.REG_SZ, cmd)
            else:
                for val_name in ("DesktopPetMashiro", "DesktopPetShirone"):
                    try:
                        winreg.DeleteValue(key, val_name)
                    except FileNotFoundError:
                        pass
        return True
    except Exception as exc:
        log_swallowed("settings.autostart", exc)
        return False


def _sync_win_titlebar_theme(hwnd: int, is_dark: bool):
    if sys.platform != "win32" or not hwnd:
        return
    try:
        import ctypes

        val = ctypes.c_int(1 if is_dark else 0)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(
            ctypes.c_void_p(int(hwnd)), 20, ctypes.byref(val), ctypes.sizeof(val)
        )
    except Exception:
        pass


class _ProbeWorker(QThread):
    done = Signal(bool, str, list)

    def __init__(self, provider: str, host_or_url: str, api_key: str, model: str, parent=None):
        super().__init__(parent)
        self.provider = provider
        self.host_or_url = host_or_url
        self.api_key = api_key
        self.model = model

    def run(self):
        try:
            if self.provider == "ollama":
                client = OllamaLLM(model=self.model or "qwen2.5:3b", host=self.host_or_url or "http://127.0.0.1:11434")
                ok, msg, models = client.test_connection()
                self.done.emit(ok, msg, models)
            elif self.provider == "api":
                client = OpenAICompatibleLLM(
                    base_url=self.host_or_url,
                    api_key=self.api_key,
                    model=self.model,
                )
                ok, msg, models = client.test_connection()
                self.done.emit(ok, msg, models)
            else:
                self.done.emit(True, "当前选择了纯离线关键词兜底模式，无需联网。", [])
        except Exception as exc:
            self.done.emit(False, f"连接测试失败：{exc}", [])


class _CampusTestWorker(QThread):
    done = Signal(bool, str)

    def __init__(self, cfg_dict: dict, parent=None):
        super().__init__(parent)
        self.cfg_dict = dict(cfg_dict)

    def run(self):
        try:
            ok, msg, _ = connect_campus_network(self.cfg_dict)
            self.done.emit(ok, msg)
        except Exception as exc:
            self.done.emit(False, f"校园网认证测试异常：{exc}")


class _TTSTestWorker(QThread):
    done = Signal(bool, str)

    def __init__(self, tts_service: TTSService, cfg_override: dict, parent=None):
        super().__init__(parent)
        self.tts_service = tts_service
        self.cfg_override = dict(cfg_override)

    def run(self):
        try:
            ok, msg = self.tts_service.test_connection(override_cfg=self.cfg_override)
            self.done.emit(ok, msg)
        except Exception as exc:
            self.done.emit(False, f"语音连接测试异常：{exc}")


class _GSVActionWorker(QThread):
    done = Signal(bool, str)

    def __init__(self, tts_service: TTSService, action: str, cfg_override: dict, parent=None):
        super().__init__(parent)
        self.tts_service = tts_service
        self.action = action
        self.cfg_override = dict(cfg_override)

    def run(self):
        try:
            if self.action == "stop":
                stopped = self.tts_service.stop_local_gsv(include_external=True)
                msg = (
                    "已停止本地 GPT-SoVITS 服务并释放提交内存与显存（下次点语音键时再拉起）。"
                    if stopped
                    else "当前未检测到运行中的本地 GPT-SoVITS 服务。"
                )
                self.done.emit(True, msg)
            else:
                ok, msg = self.tts_service.gsv_manager.start(
                    gsv_root=str(self.cfg_override.get("tts_gsv_root") or ""),
                    url=str(self.cfg_override.get("tts_gsv_url") or "http://127.0.0.1:9880"),
                    gpt_weights=str(self.cfg_override.get("tts_gsv_gpt_weights") or ""),
                    sovits_weights=str(self.cfg_override.get("tts_gsv_sovits_weights") or ""),
                )
                self.done.emit(ok, msg)
        except Exception as exc:
            self.done.emit(False, f"本地服务操作异常：{exc}")


class _SidebarAvatar(QWidget):
    """纯净无遮挡的圆形侧栏真白头像（点击让真白招手问候）。"""

    clicked = Signal()

    def __init__(self, pixmap: Optional[QPixmap], size: int = 74, parent=None):
        super().__init__(parent)
        self._pm = pixmap
        self._bg = QColor("#EEF3FF")
        self._ring = QColor("#7894FB")
        self.setFixedSize(size, size)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip("点击让真白打个招呼")

    def set_pixmap(self, pm: Optional[QPixmap]):
        self._pm = pm
        self.update()

    def set_colors(self, bg_hex: str, ring_hex: str):
        self._bg = QColor(bg_hex)
        self._ring = QColor(ring_hex)
        self.update()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(event.position().toPoint()):
            self.clicked.emit()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        rect = QRectF(2.0, 2.0, self.width() - 4.0, self.height() - 4.0)

        p.save()
        clip = QPainterPath()
        clip.addEllipse(rect)
        p.setClipPath(clip)
        p.fillRect(rect, self._bg)
        if self._pm is not None and not self._pm.isNull():
            p.drawPixmap(rect.toRect(), self._pm)
        p.restore()

        p.setPen(QPen(self._ring, 2.0))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawEllipse(rect)


class _NavItemButton(QFrame):
    """v6 纯单列舒展侧栏导航项（去掉右侧拥挤副标，46px 高 + 12pt 舒适字号）。"""

    clicked = Signal()

    def __init__(self, icon_name: str, title: str, parent=None):
        super().__init__(parent)
        self.icon_name = icon_name
        self._active = False
        self._hovered = False
        self._theme = get_theme("snow_blue")
        self._font_key = "noto_sans"
        self._scale_key = "normal"
        self.setFixedHeight(46)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setObjectName("NavItem")

        lay = QHBoxLayout(self)
        lay.setContentsMargins(10, 0, 14, 0)
        lay.setSpacing(10)

        self._bar = QFrame(self)
        self._bar.setFixedSize(3.5, 22)

        self._ic = QLabel(self)
        self._ic.setFixedSize(17, 17)
        self._ic.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self._title = QLabel(title, self)

        for w in (self._bar, self._ic, self._title):
            w.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

        lay.addWidget(self._bar)
        lay.addWidget(self._ic)
        lay.addWidget(self._title, 1)

    def set_active(self, active: bool, theme: dict, font_key: str = "noto_sans", scale_key: str = "normal"):
        self._active = bool(active)
        self.apply_theme(theme, font_key=font_key, scale_key=scale_key)

    def apply_theme(self, t: dict, font_key: str | None = None, scale_key: str | None = None):
        self._theme = t
        if font_key is not None:
            self._font_key = normalize_ui_font_key(font_key)
        if scale_key is not None:
            self._scale_key = normalize_ui_font_scale(scale_key)

        sb_text = t.get("sidebar_text", t["text"])
        sb_muted = t.get("sidebar_muted", t["text_muted"])
        sb_active_bg = t.get("sidebar_active_bg", t["accent_soft"])
        sb_hover_bg = t.get("sidebar_hover_bg", t["card_alt"])
        sb_active_text = t.get("sidebar_active_text", t["accent"])

        fam = resolve_ui_font_family(self._font_key)
        fac = ui_font_scale_factor(self._scale_key)
        base_w = 500 if "Noto" in fam else 400
        pt_act = round(11.8 * fac, 2)
        pt_nor = round(11.6 * fac, 2)

        if self._active:
            bg = sb_active_bg
            fg = sb_active_text
            self._bar.setStyleSheet(f"background-color: {sb_active_text}; border-radius: 2px;")
            self._title.setFont(make_ui_font(11.8, bold=True, ls=0.65, font_key=self._font_key, scale_key=self._scale_key))
            self._title.setStyleSheet(
                f"color: {fg}; font-family: '{fam}'; font-size: {pt_act}pt; font-weight: 700; background: transparent;"
            )
        else:
            bg = sb_hover_bg if self._hovered else "transparent"
            fg = sb_text if self._hovered else sb_muted
            self._bar.setStyleSheet("background: transparent;")
            self._title.setFont(make_ui_font(11.6, bold=False, ls=0.55, font_key=self._font_key, scale_key=self._scale_key))
            self._title.setStyleSheet(
                f"color: {fg}; font-family: '{fam}'; font-size: {pt_nor}pt; font-weight: {base_w}; background: transparent;"
            )

        self.setStyleSheet(f"QFrame#NavItem {{ background-color: {bg}; border-radius: 10px; border: none; }}")
        self._ic.setPixmap(make_icon(self.icon_name, fg, 15).pixmap(15, 15))

    def enterEvent(self, event):
        self._hovered = True
        self.apply_theme(self._theme)
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._hovered = False
        self.apply_theme(self._theme)
        super().leaveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(event.position().toPoint()):
            self.clicked.emit()
            event.accept()
            return
        super().mouseReleaseEvent(event)


class _ThemePreviewCard(QFrame):
    """v6 迷你桌面主题预览卡（134px 高，11.4pt Bold 名称 + 10.3pt 清晰副标）。"""

    clicked = Signal(str)

    def __init__(self, theme_key: str, tinfo: dict, parent=None):
        super().__init__(parent)
        self.theme_key = theme_key
        self._info = tinfo
        self._selected = False
        self._host_theme = get_theme("snow_blue")
        self._font_key = "noto_sans"
        self._scale_key = "normal"
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedHeight(134)

    def set_selected(self, selected: bool, host_theme: dict, font_key: str = "noto_sans", scale_key: str = "normal"):
        self._selected = bool(selected)
        self._host_theme = host_theme
        self._font_key = normalize_ui_font_key(font_key)
        self._scale_key = normalize_ui_font_scale(scale_key)
        self.update()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(event.position().toPoint()):
            self.clicked.emit(self.theme_key)
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing)
        ht = self._host_theme
        ti = self._info
        r = QRectF(1.0, 1.0, self.width() - 2.0, self.height() - 2.0)

        p.setBrush(QColor(ht["card"]))
        p.setPen(QPen(QColor(ht["accent"]) if self._selected else QColor(ht["border"]), 2.0 if self._selected else 1.0))
        p.drawRoundedRect(r, 12, 12)

        pv = QRectF(r.left() + 9, r.top() + 9, r.width() - 18, 58)
        p.save()
        pp = QPainterPath()
        pp.addRoundedRect(pv, 7, 7)
        p.setClipPath(pp)
        p.fillRect(pv, QColor(ti["bg"]))
        p.fillRect(QRectF(pv.left(), pv.top(), pv.width() * 0.28, pv.height()), QColor(ti["sidebar"]))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(ti["card"]))
        p.drawRoundedRect(QRectF(pv.left() + pv.width() * 0.34, pv.top() + 9, pv.width() * 0.58, 16), 4, 4)
        p.drawRoundedRect(QRectF(pv.left() + pv.width() * 0.34, pv.top() + 31, pv.width() * 0.58, 18), 4, 4)
        p.setBrush(QColor(ti["accent"]))
        p.drawRoundedRect(QRectF(pv.left() + pv.width() * 0.38, pv.top() + 14, 24, 5.5), 2.7, 2.7)
        p.drawEllipse(QPointF(pv.left() + pv.width() * 0.14, pv.top() + 16), 5.5, 5.5)
        p.restore()

        p.setPen(QPen(QColor(0, 0, 0, 32 if not ht.get("is_dark") else 75), 0.9))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(pv, 7, 7)

        if self._selected:
            ck = QRectF(r.right() - 26, r.top() + 13, 18, 18)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(ht["accent"]))
            p.drawEllipse(ck)
            p.setFont(QFont("Segoe UI", 9.0, QFont.Weight.Bold))
            p.setPen(QColor("#FFFFFF"))
            p.drawText(ck, Qt.AlignmentFlag.AlignCenter, "✓")

        p.setFont(make_ui_font(11.4, bold=True, ls=0.45, font_key=self._font_key, scale_key=self._scale_key))
        p.setPen(QColor(ht["text"]))
        p.drawText(QRectF(r.left() + 12, r.top() + 74, r.width() - 24, 25), Qt.AlignmentFlag.AlignVCenter, ti["name"])

        p.setFont(make_ui_font(10.2, bold=False, ls=0.35, font_key=self._font_key, scale_key=self._scale_key))
        p.setPen(QColor(ht["text_muted"]))
        short_d = _THEME_SHORT_DESC.get(self.theme_key, ti.get("desc", "").split("·")[0].strip())
        p.drawText(QRectF(r.left() + 12, r.top() + 101, r.width() - 24, 22), Qt.AlignmentFlag.AlignVCenter, short_d)


class _ActionCard(QFrame):
    """v6 四列等宽动作点播卡片（48px 高，10.8pt 清晰字号 + 分类色条 + 循环/演出中徽标）。"""

    clicked = Signal(str)

    def __init__(self, state_val: str, label: str, category: str, loop: bool, theme=None, parent=None):
        super().__init__(parent)
        self.state_val = state_val
        self.category = category
        self._loop = bool(loop)
        self._selected = False
        self._theme = theme or get_theme("snow_blue")
        self._font_key = "noto_sans"
        self._scale_key = "normal"
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedHeight(48)
        self.setObjectName("ActionMatrixCell")

        lay = QHBoxLayout(self)
        lay.setContentsMargins(12, 0, 12, 0)
        lay.setSpacing(9)

        self._bar = QFrame(self)
        self._bar.setFixedSize(3.4, 18)

        self._title = QLabel(label, self)
        self._badge = QLabel("循环" if self._loop else "单次", self)

        for w in (self._bar, self._title, self._badge):
            w.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

        lay.addWidget(self._bar)
        lay.addWidget(self._title, 1)
        lay.addWidget(self._badge)

        self.apply_theme(self._theme)

    def set_selected(self, selected: bool, theme: dict, font_key: str = "noto_sans", scale_key: str = "normal"):
        self._selected = bool(selected)
        self.apply_theme(theme, font_key=font_key, scale_key=scale_key)

    def apply_theme(self, t: dict, font_key: str | None = None, scale_key: str | None = None):
        self._theme = t
        if font_key is not None:
            self._font_key = normalize_ui_font_key(font_key)
        if scale_key is not None:
            self._scale_key = normalize_ui_font_scale(scale_key)
        fam = resolve_ui_font_family(self._font_key)
        fac = ui_font_scale_factor(self._scale_key)
        base_w = 500 if "Noto" in fam else 400
        pt_t = round(10.8 * fac, 2)
        pt_b = round(9.6 * fac, 2)

        bar_c = _CAT_BAR_COLORS.get(self.category, t["accent"])
        self._title.setFont(make_ui_font(10.8, bold=self._selected, ls=0.4, font_key=self._font_key, scale_key=self._scale_key))
        self._badge.setFont(make_ui_font(9.6, bold=self._selected, ls=0.25, font_key=self._font_key, scale_key=self._scale_key))
        if self._selected:
            self._badge.setText("演出中")
            self._bar.setStyleSheet("background-color: #FFE5B8; border-radius: 2px;")
            self._title.setStyleSheet(f"color: #FFFFFF; font-family: '{fam}'; font-size: {pt_t}pt; font-weight: 700; background: transparent;")
            self._badge.setStyleSheet(f"color: #DCE5FF; font-family: '{fam}'; font-size: {pt_b}pt; font-weight: 700; background: transparent;")
            self.setStyleSheet(
                f"QFrame#ActionMatrixCell {{ background-color: {t['accent']}; border: 1px solid {t['accent']}; border-radius: 10px; }}"
            )
        else:
            self._badge.setText("循环" if self._loop else "单次")
            self._bar.setStyleSheet(f"background-color: {bar_c}; border-radius: 2px;")
            self._title.setStyleSheet(f"color: {t['text']}; font-family: '{fam}'; font-size: {pt_t}pt; font-weight: {base_w}; background: transparent;")
            self._badge.setStyleSheet(f"color: {t['text_muted']}; font-family: '{fam}'; font-size: {pt_b}pt; font-weight: {base_w}; background: transparent;")
            self.setStyleSheet(
                f"QFrame#ActionMatrixCell {{ background-color: {t['bg']}; border: 1px solid {t['border']}; border-radius: 10px; }}"
                f"QFrame#ActionMatrixCell:hover {{ border: 1.3px solid {t['accent']}; background-color: {t['accent_soft']}; }}"
            )

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(event.position().toPoint()):
            self.clicked.emit(self.state_val)
            event.accept()
            return
        super().mouseReleaseEvent(event)


class _SearchPopover(QFrame):
    """独立悬浮 Spotlight 全局搜索弹层（不挤压正文，支持 ↑↓ 回车直达并高亮目标卡片）。"""

    item_selected = Signal(dict)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("SearchPopover")
        self._theme = get_theme("snow_blue")
        self._font_key = "noto_sans"
        self._scale_key = "normal"
        self._hits: list[dict] = []
        self._rows: list[QPushButton] = []
        self._cur_idx: int = 0
        self.setFixedWidth(480)
        self.hide()

        self._lay = QVBoxLayout(self)
        self._lay.setContentsMargins(12, 12, 12, 12)
        self._lay.setSpacing(5)

        self._lbl_hdr = QLabel("", self)
        self._lay.addWidget(self._lbl_hdr)

        self._list_host = QWidget(self)
        self._list_lay = QVBoxLayout(self._list_host)
        self._list_lay.setContentsMargins(0, 4, 0, 0)
        self._list_lay.setSpacing(4)
        self._lay.addWidget(self._list_host)

    def apply_theme(self, t: dict, font_key: str = "noto_sans", scale_key: str = "normal"):
        self._theme = t
        self._font_key = normalize_ui_font_key(font_key)
        self._scale_key = normalize_ui_font_scale(scale_key)
        fam = resolve_ui_font_family(self._font_key)
        pt_h = round(10.0 * ui_font_scale_factor(self._scale_key), 2)
        self.setStyleSheet(
            f"QFrame#SearchPopover {{ background-color: {t['card']}; border: 1.5px solid {t['accent']}; border-radius: 14px; }}"
        )
        self._lbl_hdr.setStyleSheet(
            f"color: {t['text_muted']}; font-family: '{fam}'; font-size: {pt_h}pt; font-weight: 700; padding: 0 6px; background: transparent;"
        )
        self._refresh_row_styles()

    def set_results(self, query: str, hits: list[dict]):
        self._hits = list(hits[:8])
        self._cur_idx = 0
        while self._list_lay.count():
            it = self._list_lay.takeAt(0)
            w = it.widget()
            if w is not None:
                w.hide()
                w.deleteLater()
        self._rows.clear()

        if not self._hits:
            self._lbl_hdr.setText(f"未找到与「{query}」相关的配置项")
            self.adjustSize()
            return

        self._lbl_hdr.setText(f"搜索「{query}」命中 {len(hits)} 项  ·  ↑↓ 切换  Enter 定位")
        for entry in self._hits:
            btn = QPushButton(self._list_host)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setFixedHeight(40)
            bl = QHBoxLayout(btn)
            bl.setContentsMargins(12, 0, 12, 0)
            bl.setSpacing(10)
            tl = QLabel(entry["title"], btn)
            tl.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
            pl = QLabel(entry["path"], btn)
            pl.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
            bl.addWidget(tl, 1)
            bl.addWidget(pl)
            btn.setProperty("_tl", tl)
            btn.setProperty("_pl", pl)
            btn.clicked.connect(lambda _=False, e=entry: self.item_selected.emit(e))
            self._list_lay.addWidget(btn)
            self._rows.append(btn)

        self._refresh_row_styles()
        self.adjustSize()

    def move_selection(self, delta: int):
        if not self._hits:
            return
        self._cur_idx = (self._cur_idx + delta) % len(self._hits)
        self._refresh_row_styles()

    def confirm_current(self):
        if 0 <= self._cur_idx < len(self._hits):
            self.item_selected.emit(self._hits[self._cur_idx])

    def _refresh_row_styles(self):
        t = self._theme
        fam = resolve_ui_font_family(self._font_key)
        fac = ui_font_scale_factor(self._scale_key)
        pt_t = round(10.8 * fac, 2)
        pt_p = round(9.8 * fac, 2)
        base_w = 500 if "Noto" in fam else 400
        for i, btn in enumerate(self._rows):
            sel = i == self._cur_idx
            tl = btn.property("_tl")
            pl = btn.property("_pl")
            if sel:
                btn.setStyleSheet(
                    f"QPushButton {{ background-color: {t['accent_soft']}; border: none; border-radius: 9px; }}"
                )
                if tl:
                    tl.setStyleSheet(f"color: {t['text']}; font-family: '{fam}'; font-size: {pt_t}pt; font-weight: 700; background: transparent;")
                if pl:
                    pl.setStyleSheet(f"color: {t['accent']}; font-family: '{fam}'; font-size: {pt_p}pt; font-weight: 700; background: transparent;")
            else:
                btn.setStyleSheet(
                    f"QPushButton {{ background: transparent; border: none; border-radius: 9px; }}"
                    f"QPushButton:hover {{ background-color: {t['card_alt']}; }}"
                )
                if tl:
                    tl.setStyleSheet(f"color: {t['text']}; font-family: '{fam}'; font-size: {pt_t}pt; font-weight: {base_w}; background: transparent;")
                if pl:
                    pl.setStyleSheet(f"color: {t['text_muted']}; font-family: '{fam}'; font-size: {pt_p}pt; font-weight: {base_w}; background: transparent;")


class SettingsDialog(QDialog):
    """v6 真白偏好设置中心：N1 思源宋体铭牌 + 全局字体/字号双切换 + 饱满高对比 6 页排版。"""

    def __init__(
        self,
        config,
        asset_manager=None,
        notes_service=None,
        timer_service=None,
        agent=None,
        tts_service=None,
        on_live_preview: Optional[Callable[[dict], None]] = None,
        on_applied: Optional[Callable[[], None]] = None,
        on_open_chat: Optional[Callable[[], None]] = None,
        on_open_notes_window: Optional[Callable[[], None]] = None,
        on_open_timer_window: Optional[Callable[[], None]] = None,
        on_avatar_changed: Optional[Callable[[], None]] = None,
        initial_tab: int = 0,
        parent=None,
    ):
        super().__init__(parent)
        self.config = config
        self.assets = asset_manager
        self.notes = notes_service
        self.timers = timer_service
        self.agent = agent
        self.tts = tts_service
        self._owns_tts = False
        if self.tts is None:
            self.tts = TTSService(config=config)
            self._owns_tts = True
        self._on_live_preview = on_live_preview
        self._on_applied = on_applied
        self._on_open_chat = on_open_chat
        self._on_open_notes_window = on_open_notes_window
        self._on_open_timer_window = on_open_timer_window
        self._on_avatar_changed = on_avatar_changed

        self._initial_snapshot = copy.deepcopy(getattr(config, "data", {}))
        self._theme_name = str(config.get("theme", "snow_blue") or "snow_blue")
        self._font_key = normalize_ui_font_key(str(config.get("ui_font", "noto_sans") or "noto_sans"))
        self._scale_key = normalize_ui_font_scale(str(config.get("ui_font_scale", "normal") or "normal"))
        self._provider = str(config.get("llm_provider", "ollama") or "ollama").lower()
        self._tts_provider = str(config.get("tts_provider", "gpt_sovits") or "gpt_sovits").lower()
        self._saved_committed = False
        self._probe_worker: Optional[_ProbeWorker] = None
        self._campus_worker: Optional[_CampusTestWorker] = None
        self._tts_test_worker: Optional[_TTSTestWorker] = None
        self._gsv_worker: Optional[_GSVActionWorker] = None

        self._switches: list[ToggleSwitch] = []
        self._chips: list[CheckChip] = []
        self._hints: list[HintBadge] = []
        self._inset_groups: list[InsetGroup] = []
        self._segments: list[SegmentedControl] = []
        self._cards: list[QFrame] = []
        self._scroll_areas: list[QScrollArea] = []
        self._action_cards: list[_ActionCard] = []
        self._emo_ref_cards: list[tuple[QFrame, QPushButton, QLabel, QLabel]] = []
        self._skill_switches: dict[str, CheckChip] = {}
        self._scale_presets: list[tuple[int, QPushButton]] = []
        self._bold_labels: list[tuple[QLabel, float]] = []
        self._field_labels: list[QLabel] = []
        self._search_index: list[dict] = []
        self._selected_action: str = ""
        self._active_category: str = "情绪反应"

        self.setWindowTitle("真白 · 偏好设置")
        self.resize(1080, 764)
        self.setMinimumSize(940, 620)
        if self.assets is not None:
            ic = self.assets.get_icon_pixmap()
            if ic is not None:
                self.setWindowIcon(QIcon(ic))

        self._build_ui()
        self._build_search_index()
        self._load_values()
        self._apply_theme(self._theme_name)
        self.switch_tab(max(0, min(5, int(initial_tab))))

        self._shortcut_find = QShortcut(QKeySequence("Ctrl+F"), self)
        self._shortcut_find.activated.connect(self._focus_search)

        self._notes_bus_handler = lambda **kw: self._refresh_notes_ui()
        bus.on(EVENT_NOTES_UPDATED, self._notes_bus_handler)

        self._timer_refresh = QTimer(self)
        self._timer_refresh.setInterval(1000)
        self._timer_refresh.timeout.connect(self._refresh_timers_ui)
        self._timer_refresh.start()

    # ---------------- 排版构造小助手 ----------------
    def _reg_bold(self, lbl: QLabel, pt: float = 11.4) -> QLabel:
        self._bold_labels.append((lbl, pt))
        return lbl

    def _wrap_scroll(self, inner: QWidget) -> QScrollArea:
        inner.setObjectName("ScrollPage")
        inner.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        sa = QScrollArea(self)
        sa.setWidgetResizable(True)
        sa.setFrameShape(QFrame.Shape.NoFrame)
        sa.viewport().setObjectName("ScrollViewport")
        sa.viewport().setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        sa.setWidget(inner)
        self._scroll_areas.append(sa)
        return sa

    def _make_card(self, parent=None) -> QFrame:
        card = QFrame(parent or self)
        card.setObjectName("V3Card")
        self._cards.append(card)
        return card

    def _add_group_title(self, lay: QVBoxLayout, title: str, tooltip: str = ""):
        row = QHBoxLayout()
        row.setContentsMargins(0, 2, 0, 0)
        row.setSpacing(7)
        lbl = QLabel(title, self)
        lbl.setProperty("class", "GroupTitle")
        row.addWidget(lbl)
        if tooltip:
            hb = HintBadge(tooltip, get_theme(self._theme_name), self)
            self._hints.append(hb)
            row.addWidget(hb)
        row.addStretch(1)
        lay.addLayout(row)

    def _make_inset_group(self) -> InsetGroup:
        grp = InsetGroup(get_theme(self._theme_name), self)
        self._inset_groups.append(grp)
        return grp

    def _make_row_widget(self, pad_v: int = 12) -> tuple[QWidget, QHBoxLayout]:
        w = QWidget(self)
        rl = QHBoxLayout(w)
        rl.setContentsMargins(20, pad_v, 20, pad_v)
        rl.setSpacing(14)
        return w, rl

    def _make_compact_toggle_card(self, title: str, tooltip: str = "", parent=None) -> tuple[QFrame, ToggleSwitch]:
        """v6 零灰字单行开关卡片（54px 高 + 11.4pt Bold 标题 + 「?」提示 + 42×24 开关）。"""
        card = self._make_card(parent)
        card.setFixedHeight(54)
        rl = QHBoxLayout(card)
        rl.setContentsMargins(18, 0, 16, 0)
        rl.setSpacing(8)
        lbl = self._reg_bold(QLabel(title, card), 11.3)
        rl.addWidget(lbl)
        if tooltip:
            hb = HintBadge(tooltip, get_theme(self._theme_name), card)
            self._hints.append(hb)
            rl.addWidget(hb)
        rl.addStretch(1)
        t = get_theme(self._theme_name)
        sw = ToggleSwitch(False, accent_color=t["accent"], off_color=t["switch_off"], parent=card)
        self._switches.append(sw)
        rl.addWidget(sw, 0, Qt.AlignmentFlag.AlignVCenter)
        return card, sw

    def _make_chip(self, label: str, tooltip: str = "", badge: str = "", sub_text: str = "", parent=None) -> CheckChip:
        chip = CheckChip(
            label,
            checked=False,
            tooltip=tooltip,
            badge=badge,
            sub_text=sub_text,
            theme=get_theme(self._theme_name),
            font_key=self._font_key,
            scale_key=self._scale_key,
            parent=parent,
        )
        self._chips.append(chip)
        return chip

    def _make_inline_slider(
        self,
        title: str,
        lo: int,
        hi: int,
        fmt_fn: Callable[[int], str],
        parent=None,
    ) -> tuple[QWidget, QSlider, QLabel]:
        box = QWidget(parent or self)
        vl = QVBoxLayout(box)
        vl.setContentsMargins(0, 0, 0, 0)
        vl.setSpacing(8)
        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        lbl = self._reg_bold(QLabel(title, box), 11.4)
        val_lbl = QLabel(fmt_fn(lo), box)
        val_lbl.setProperty("class", "ValBadge")
        val_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        val_lbl.setMinimumWidth(68)
        top.addWidget(lbl)
        top.addStretch(1)
        top.addWidget(val_lbl)
        sld = QSlider(Qt.Orientation.Horizontal, box)
        sld.setRange(lo, hi)
        sld.valueChanged.connect(lambda v: val_lbl.setText(fmt_fn(v)))
        vl.addLayout(top)
        vl.addWidget(sld)
        return box, sld, val_lbl

    def _make_field_col(self, label: str, widget: QWidget, tooltip: str = "", parent=None) -> QWidget:
        box = QWidget(parent or self)
        vl = QVBoxLayout(box)
        vl.setContentsMargins(0, 0, 0, 0)
        vl.setSpacing(6)
        hr = QHBoxLayout()
        hr.setContentsMargins(0, 0, 0, 0)
        hr.setSpacing(6)
        lbl = QLabel(label, box)
        lbl.setProperty("class", "Muted")
        self._field_labels.append(lbl)
        hr.addWidget(lbl)
        if tooltip:
            hb = HintBadge(tooltip, get_theme(self._theme_name), box)
            self._hints.append(hb)
            hr.addWidget(hb)
        hr.addStretch(1)
        vl.addLayout(hr)
        vl.addWidget(widget)
        return box

    def _add_control_row(self, grp: InsetGroup, title: str, control: QWidget, tooltip: str = "", label_w: int = 160):
        w, rl = self._make_row_widget(pad_v=11)
        left = QWidget(w)
        left.setFixedWidth(label_w)
        ll = QHBoxLayout(left)
        ll.setContentsMargins(0, 0, 0, 0)
        ll.setSpacing(6)
        lbl = self._reg_bold(QLabel(title, left), 11.4)
        ll.addWidget(lbl)
        if tooltip:
            hb = HintBadge(tooltip, get_theme(self._theme_name), left)
            self._hints.append(hb)
            ll.addWidget(hb)
        ll.addStretch(1)
        rl.addWidget(left)
        rl.addWidget(control, 1)
        grp.add_row(w)

    # ---------------- 主框架构建 ----------------
    def _build_ui(self):
        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # -------- 左侧极简导航栏（238px + N1 思源宋体铭牌 + 纯单列 12pt 导航）--------
        sidebar = QWidget(self)
        sidebar.setObjectName("Sidebar")
        sidebar.setFixedWidth(238)
        sb_lay = QVBoxLayout(sidebar)
        sb_lay.setContentsMargins(15, 22, 15, 16)
        sb_lay.setSpacing(4)

        av_pm = load_mashiro_avatar(self.assets, size=74, dpr=2.0, emotion="idle")
        self._avatar_widget = _SidebarAvatar(av_pm, size=74, parent=sidebar)
        self._avatar_widget.clicked.connect(lambda: bus.emit(EVENT_PLAY_ANIMATION, state="wave"))

        # N1 铭牌：思源宋体宽字距「真 白」+ MASHIRO + 绿点状态胶囊
        self.lbl_sidebar_name = QLabel("真白", sidebar)
        self.lbl_sidebar_name.setObjectName("SidebarNameplate")
        self.lbl_sidebar_name.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self.lbl_sidebar_en = QLabel("MASHIRO", sidebar)
        self.lbl_sidebar_en.setObjectName("SidebarEnTag")
        self.lbl_sidebar_en.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self._status_pill = QFrame(sidebar)
        self._status_pill.setObjectName("SidebarStatusPill")
        self._status_pill.setFixedHeight(28)
        sp_lay = QHBoxLayout(self._status_pill)
        sp_lay.setContentsMargins(12, 0, 13, 0)
        sp_lay.setSpacing(7)
        self._status_dot = QFrame(self._status_pill)
        self._status_dot.setFixedSize(7, 7)
        self._status_dot.setStyleSheet("background-color: #34D399; border-radius: 3px;")
        self.lbl_sidebar_status = QLabel("桌面智能助手", self._status_pill)
        self.lbl_sidebar_status.setObjectName("SidebarStatusText")
        sp_lay.addWidget(self._status_dot, 0, Qt.AlignmentFlag.AlignVCenter)
        sp_lay.addWidget(self.lbl_sidebar_status, 0, Qt.AlignmentFlag.AlignVCenter)

        sb_lay.addWidget(self._avatar_widget, 0, Qt.AlignmentFlag.AlignCenter)
        sb_lay.addSpacing(8)
        sb_lay.addWidget(self.lbl_sidebar_name)
        sb_lay.addWidget(self.lbl_sidebar_en)
        sb_lay.addSpacing(6)
        sb_lay.addWidget(self._status_pill, 0, Qt.AlignmentFlag.AlignCenter)
        sb_lay.addSpacing(14)

        # Ctrl+F 全局搜索框（40px 舒展高）
        self.ed_search = QLineEdit(sidebar)
        self.ed_search.setObjectName("SidebarSearch")
        self.ed_search.setFixedHeight(40)
        self.ed_search.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        self.ed_search.setPlaceholderText("搜索设置…  Ctrl+F")
        self.ed_search.setClearButtonEnabled(True)
        self.ed_search.textChanged.connect(self._on_search_text_changed)
        self.ed_search.installEventFilter(self)
        sb_lay.addWidget(self.ed_search)
        sb_lay.addSpacing(12)

        self._nav_defs = [
            ("sliders", "外观与窗口", 0),
            ("sparkles", "动作与陪伴", 1),
            ("cpu", "AI 与人设", 2),
            ("volume", "语音与播报", 3),
            ("grid", "连接与技能", 4),
            ("calendar", "效率与数据", 5),
        ]
        self._nav_buttons: list[_NavItemButton] = []
        for icon_name, text, idx in self._nav_defs:
            btn = _NavItemButton(icon_name, text, parent=sidebar)
            btn.clicked.connect(lambda i=idx: self.switch_tab(i))
            sb_lay.addWidget(btn)
            self._nav_buttons.append(btn)

        sb_lay.addStretch(1)
        self.btn_open_chat = QPushButton("  打开连续对话窗口 ↗", sidebar)
        self.btn_open_chat.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_open_chat.setFixedHeight(40)
        self.btn_open_chat.clicked.connect(self._trigger_open_chat_window)
        sb_lay.addWidget(self.btn_open_chat)
        sb_lay.addSpacing(6)
        self._ver_lbl = QLabel("Mashiro · v2.12", sidebar)
        self._ver_lbl.setProperty("class", "Muted")
        self._ver_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        sb_lay.addWidget(self._ver_lbl)
        root.addWidget(sidebar)

        # -------- 右侧内容 + 底栏 --------
        right_col = QVBoxLayout()
        right_col.setContentsMargins(0, 0, 0, 0)
        right_col.setSpacing(0)

        self.stack = QStackedWidget(self)
        self.stack.addWidget(self._build_appearance_tab())
        self.stack.addWidget(self._build_theater_tab())
        self.stack.addWidget(self._build_ai_tab())
        self.stack.addWidget(self._build_tts_tab())
        self.stack.addWidget(self._build_skills_tab())
        self.stack.addWidget(self._build_notes_tab())
        right_col.addWidget(self.stack, 1)

        footer = QFrame(self)
        footer.setObjectName("FooterBar")
        ft_lay = QHBoxLayout(footer)
        ft_lay.setContentsMargins(28, 12, 28, 12)
        ft_lay.setSpacing(12)
        self.lbl_footer_status = QLabel("悬停任意「?」查看详细说明 · 点「保存并应用」写入配置。", footer)
        self.lbl_footer_status.setProperty("class", "Muted")

        self.btn_cancel = QPushButton("关闭", footer)
        self.btn_cancel.setProperty("class", "SoftBtn")
        self.btn_cancel.setMinimumHeight(38)
        self.btn_cancel.setMinimumWidth(82)
        self.btn_cancel.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_cancel.clicked.connect(self.reject)

        self.btn_save = QPushButton("保存并应用", footer)
        self.btn_save.setProperty("class", "PrimaryBtn")
        self.btn_save.setMinimumHeight(38)
        self.btn_save.setMinimumWidth(114)
        self.btn_save.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_save.clicked.connect(self._on_save_clicked)

        ft_lay.addWidget(self.lbl_footer_status, 1)
        ft_lay.addWidget(self.btn_cancel)
        ft_lay.addWidget(self.btn_save)
        right_col.addWidget(footer)

        root.addLayout(right_col, 1)

        self._search_popover = _SearchPopover(self)
        self._search_popover.item_selected.connect(self._jump_to_search_entry)

    def switch_tab(self, index: int, sub_index: int | None = None):
        idx = max(0, min(5, int(index)))
        self.stack.setCurrentIndex(idx)
        t = get_theme(self._theme_name)
        for i, btn in enumerate(self._nav_buttons):
            btn.set_active(i == idx, t, font_key=self._font_key, scale_key=self._scale_key)
        if idx == 3:
            if sub_index is not None:
                self._switch_tts_subtab(int(sub_index))
            self._refresh_tts_cache_label()
            self._refresh_gsv_mem_label()
            self._refresh_tts_pill_state()
        elif idx == 4 and sub_index is not None:
            self._switch_skills_subtab(int(sub_index))
        elif idx == 5:
            self._refresh_notes_ui()
            self._refresh_timers_ui()
            self._refresh_tts_cache_label()

    def _trigger_open_chat_window(self):
        if callable(self._on_open_chat):
            self._on_open_chat()
        else:
            bus.emit(EVENT_OPEN_CHAT_WINDOW)

    def _trigger_open_notes_window(self):
        if callable(self._on_open_notes_window):
            self._on_open_notes_window()
        else:
            bus.emit(EVENT_OPEN_NOTES)

    def _trigger_open_timer_window(self):
        if callable(self._on_open_timer_window):
            self._on_open_timer_window()
        else:
            bus.emit(EVENT_OPEN_TIMER)

    # ---------------- Spotlight 全局搜索 ----------------
    def _focus_search(self):
        self.ed_search.setFocus()
        self.ed_search.selectAll()

    def _build_search_index(self):
        entries = [
            {"title": "界面主题配色（素瓷 / 曜石 / 樱霞 / 星穹夜语）", "path": "外观与窗口", "tab": 0, "sub": None, "widget": self._card_themes, "kw": "主题 配色 深色 浅色 樱花 星穹 颜色 theme"},
            {"title": "界面字体与字体大小切换（思源黑体 / MiSans / 思源宋体）", "path": "外观与窗口", "tab": 0, "sub": None, "widget": self._card_display, "kw": "字体 字号 大小 思源黑体 misans 宋体 微软雅黑 font"},
            {"title": "更换自定义 Q 版真白头像", "path": "外观与窗口", "tab": 0, "sub": None, "widget": self.btn_pick_avatar, "kw": "头像 q版 换头像 图片 avatar"},
            {"title": "角色缩放比例 / 不透明度 / 帧率上限", "path": "外观与窗口", "tab": 0, "sub": None, "widget": self._card_display, "kw": "缩放 大小 透明 帧率 fps 性能"},
            {"title": "窗口置顶 / 锁定位置 / 启动问候 / 开机自启", "path": "外观与窗口", "tab": 0, "sub": None, "widget": self._card_win_toggles, "kw": "置顶 锁定 开机 自启 问候 窗口"},
            {"title": "26 套动作点播矩阵", "path": "动作与陪伴", "tab": 1, "sub": None, "widget": self._card_theater_matrix, "kw": "动作 剧场 动画 点播 敲代码 跳舞 随机"},
            {"title": "自主散步 / 敲键盘感知 / 切状态弹气泡 / 入睡与久坐", "path": "动作与陪伴", "tab": 1, "sub": None, "widget": self._card_behavior, "kw": "散步 键盘 感知 气泡 入睡 久坐 陪伴 节律"},
            {"title": "AI 模型引擎（Ollama / DeepSeek / 外接 API / 离线）", "path": "AI 与人设", "tab": 2, "sub": None, "widget": self._card_llm_conn, "kw": "ai 大模型 ollama api key deepseek kimi qwen think 记忆"},
            {"title": "桌宠称呼与性格人设", "path": "AI 与人设", "tab": 2, "sub": None, "widget": self._card_persona, "kw": "人设 性格 名字 称呼 真白 提示词"},
            {"title": "语音总开关 / 播报语言（中/日/英）/ 双语对照 / 音量语速", "path": "语音与播报 › 播报体验", "tab": 3, "sub": 0, "widget": self._card_tts_exp, "kw": "语音 tts 日语 英语 中文 双语 翻译 音量 语速 试听"},
            {"title": "播报场景与双语开关", "path": "语音与播报 › 播报体验", "tab": 3, "sub": 0, "widget": self._card_tts_triggers, "kw": "朗读 气泡 提醒 情绪 缓存"},
            {"title": "本地 GPT-SoVITS / 内存守卫 / 空闲自动关闭", "path": "语音与播报 › 本地引擎与守卫", "tab": 3, "sub": 1, "widget": self.panel_tts_gsv, "kw": "gpt sovits 权重 内存 显存 守卫 空闲 关闭 自动 拉起 gemini openai"},
            {"title": "8 种真白情绪参考原声试听", "path": "语音与播报 › 情绪原声库", "tab": 3, "sub": 2, "widget": self._card_emo_refs, "kw": "情绪 原声 参考 音频 试听"},
            {"title": "全局唤起热键 / 默认浏览器 / 搜索引擎 / PowerShell 权限", "path": "连接与技能 › 常用连接", "tab": 4, "sub": 0, "widget": self._card_hotkeys, "kw": "热键 快捷键 浏览器 edge chrome 搜索 必应 百度 powershell"},
            {"title": "SNNU 校园网离线认证与开盖自动重连", "path": "连接与技能 › 常用连接", "tab": 4, "sub": 0, "widget": self._card_campus, "kw": "校园网 snnu wifi 合盖 开盖 唤醒 重连 账号 密码 联通"},
            {"title": "自定义软件别名与额外搜索目录", "path": "连接与技能 › 别名与目录", "tab": 4, "sub": 1, "widget": self._card_aliases, "kw": "别名 软件 打开 vscode 反重力 搜索 目录 文件夹"},
            {"title": "全部内置技能开关（含高危确认标记）", "path": "连接与技能 › 能力开关", "tab": 4, "sub": 2, "widget": self._card_skills_grid, "kw": "技能 开关 权限 工具"},
            {"title": "日历与便签 / 专注计时浮窗入口", "path": "效率与数据", "tab": 5, "sub": None, "widget": self._card_bento, "kw": "日历 便签 待办 番茄钟 计时器"},
            {"title": "待办排序与未完成汇总提醒", "path": "效率与数据", "tab": 5, "sub": None, "widget": self._card_note_prefs, "kw": "排序 倒序 汇总 提醒 清理 已完成"},
            {"title": "本地数据目录 / 清理语音缓存 / 清空对话记忆", "path": "效率与数据", "tab": 5, "sub": None, "widget": self._card_local_data, "kw": "数据 目录 配置 缓存 清空 记忆"},
        ]
        for sk in REGISTRY.values():
            cn = _SKILL_CN_NAMES.get(sk.name, sk.name)
            entries.append(
                {
                    "title": f"{cn}（{sk.name}）",
                    "path": "连接与技能 › 能力开关",
                    "tab": 4,
                    "sub": 2,
                    "widget": self._skill_switches.get(sk.name),
                    "kw": f"{cn} {sk.name} {sk.description} {sk.category}",
                }
            )
        self._search_index = entries

    def _on_search_text_changed(self, text: str):
        q = text.strip().lower()
        if not q:
            self._search_popover.hide()
            return
        hits = [e for e in self._search_index if q in f"{e['title']} {e['path']} {e['kw']}".lower()]
        self._search_popover.set_results(text.strip(), hits)
        pos_x = 238 + 14
        pos_y = max(18, self.ed_search.y() - 4)
        self._search_popover.move(pos_x, pos_y)
        self._search_popover.raise_()
        self._search_popover.show()

    def _jump_to_search_entry(self, entry: dict):
        self._search_popover.hide()
        self.ed_search.blockSignals(True)
        self.ed_search.clear()
        self.ed_search.blockSignals(False)

        tab_idx = int(entry.get("tab", 0))
        sub_idx = entry.get("sub")
        self.switch_tab(tab_idx, sub_index=sub_idx)
        target = entry.get("widget")
        if target is not None:
            sa = self._scroll_areas[tab_idx] if tab_idx < len(self._scroll_areas) else None
            if sa is not None:
                QTimer.singleShot(30, lambda s=sa, w=target: s.ensureWidgetVisible(w, 24, 36))
            self._pulse_highlight(target)

    def _pulse_highlight(self, widget: QWidget):
        if not isinstance(widget, QWidget):
            return
        orig_ss = widget.styleSheet()
        t = get_theme(self._theme_name)
        obj = widget.objectName()
        if obj:
            widget.setStyleSheet(
                orig_ss + f"\n#{obj} {{ border: 2px solid {t['accent']}; background-color: {t['accent_soft']}; }}"
            )
            QTimer.singleShot(1350, lambda w=widget, s=orig_ss: self._restore_highlight(w, s))

    def _restore_highlight(self, widget: QWidget, orig_ss: str):
        try:
            widget.setStyleSheet(orig_ss)
        except RuntimeError:
            pass

    def eventFilter(self, obj, event):
        if obj is self.ed_search and event.type() == QEvent.Type.KeyPress:
            k = event.key()
            if self._search_popover.isVisible():
                if k == Qt.Key.Key_Down:
                    self._search_popover.move_selection(1)
                    return True
                if k == Qt.Key.Key_Up:
                    self._search_popover.move_selection(-1)
                    return True
                if k in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                    self._search_popover.confirm_current()
                    return True
                if k == Qt.Key.Key_Escape:
                    self._search_popover.hide()
                    self.ed_search.clear()
                    return True
        return super().eventFilter(obj, event)

    def mousePressEvent(self, event):
        if self._search_popover.isVisible():
            pt = event.position().toPoint()
            if not self._search_popover.geometry().contains(pt) and not self.ed_search.geometry().contains(pt):
                self._search_popover.hide()
        super().mousePressEvent(event)

    # ================================================================
    # Tab 0: 外观与窗口（主题卡 + 界面字体/字体大小双切换 + 缩放/透明/帧率 + 2×2 窗口开关）
    # ================================================================
    def _build_appearance_tab(self) -> QScrollArea:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(30, 24, 30, 24)
        lay.setSpacing(15)

        hdr = QHBoxLayout()
        hdr.setSpacing(10)
        t_lbl = QLabel("外观与窗口", page)
        t_lbl.setProperty("class", "PageTitle")
        hdr.addWidget(t_lbl)
        hdr.addStretch(1)

        self.btn_reset_avatar = QPushButton("恢复默认头像", page)
        self.btn_reset_avatar.setProperty("class", "ChipBtn")
        self.btn_reset_avatar.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_reset_avatar.clicked.connect(self._on_reset_avatar)
        self.btn_reset_avatar.setVisible(has_custom_avatar())

        self.btn_pick_avatar = QPushButton("更换 Q 版头像…", page)
        self.btn_pick_avatar.setProperty("class", "SoftBtn")
        self.btn_pick_avatar.setMinimumHeight(36)
        self.btn_pick_avatar.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_pick_avatar.setToolTip("选择本地 PNG/JPG 图片替换真白头像（同步设置窗与连续对话窗）")
        self.btn_pick_avatar.clicked.connect(self._on_pick_avatar)

        hdr.addWidget(self.btn_reset_avatar)
        hdr.addWidget(self.btn_pick_avatar)
        lay.addLayout(hdr)

        # 4 张迷你桌面主题预览卡
        self._add_group_title(lay, "界面主题")
        self._card_themes = QWidget(page)
        theme_row = QHBoxLayout(self._card_themes)
        theme_row.setContentsMargins(0, 0, 0, 0)
        theme_row.setSpacing(12)
        self._theme_cards: dict[str, _ThemePreviewCard] = {}
        for key, tinfo in THEMES.items():
            card = _ThemePreviewCard(key, tinfo, parent=self._card_themes)
            card.clicked.connect(self._select_theme)
            theme_row.addWidget(card, 1)
            self._theme_cards[key] = card
        lay.addWidget(self._card_themes)

        # 字体与显示
        self._add_group_title(lay, "字体与显示")
        grp_disp = self._make_inset_group()
        self._card_display = grp_disp

        self.seg_ui_font = SegmentedControl(
            [(lbl, key) for key, lbl, _ in UI_FONT_PRESETS],
            self._font_key,
            font_key=self._font_key,
            scale_key=self._scale_key,
            parent=self,
        )
        self.seg_ui_font.changed.connect(lambda v: self._select_ui_font(str(v)))
        self._segments.append(self.seg_ui_font)
        self._add_control_row(grp_disp, "界面字体", self.seg_ui_font, label_w=148)

        self.seg_ui_font_scale = SegmentedControl(
            [(lbl, key) for key, lbl, _ in UI_FONT_SCALES],
            self._scale_key,
            font_key=self._font_key,
            scale_key=self._scale_key,
            parent=self,
        )
        self.seg_ui_font_scale.changed.connect(lambda v: self._select_ui_font_scale(str(v)))
        self._segments.append(self.seg_ui_font_scale)
        self._add_control_row(grp_disp, "字体大小", self.seg_ui_font_scale, label_w=148)

        # 角色缩放比例 + 快捷档位
        w_sc, l_sc = self._make_row_widget(pad_v=11)
        lbl_sc = self._reg_bold(QLabel("角色缩放比例", w_sc), 11.4)
        lbl_sc.setFixedWidth(148)
        self.sld_scale = QSlider(Qt.Orientation.Horizontal, w_sc)
        self.sld_scale.setRange(50, 150)
        self.lbl_scale_val = QLabel("100%", w_sc)
        self.lbl_scale_val.setProperty("class", "ValBadge")
        self.lbl_scale_val.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_scale_val.setFixedWidth(60)
        self.sld_scale.valueChanged.connect(self._on_scale_changed)
        l_sc.addWidget(lbl_sc)
        l_sc.addWidget(self.sld_scale, 1)
        l_sc.addWidget(self.lbl_scale_val)
        for pct in (80, 100, 120):
            pb = QPushButton(f"{pct}%", w_sc)
            pb.setCursor(Qt.CursorShape.PointingHandCursor)
            pb.setFixedSize(56, 30)
            pb.clicked.connect(lambda _=False, v=pct: self.sld_scale.setValue(v))
            l_sc.addWidget(pb)
            self._scale_presets.append((pct, pb))
        grp_disp.add_row(w_sc)

        # 窗口不透明度
        w_op, l_op = self._make_row_widget(pad_v=11)
        lbl_op = self._reg_bold(QLabel("窗口不透明度", w_op), 11.4)
        lbl_op.setFixedWidth(148)
        self.sld_opacity = QSlider(Qt.Orientation.Horizontal, w_op)
        self.sld_opacity.setRange(35, 100)
        self.lbl_opacity_val = QLabel("100%", w_op)
        self.lbl_opacity_val.setProperty("class", "ValBadge")
        self.lbl_opacity_val.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_opacity_val.setFixedWidth(60)
        self.sld_opacity.valueChanged.connect(self._on_opacity_changed)
        l_op.addWidget(lbl_op)
        l_op.addWidget(self.sld_opacity, 1)
        l_op.addWidget(self.lbl_opacity_val)
        grp_disp.add_row(w_op)

        # 刷新帧率上限
        self.seg_fps = SegmentedControl(
            [("24 FPS 原画", 24), ("16 FPS 均衡", 16), ("12 FPS 省电", 12)],
            24,
            font_key=self._font_key,
            scale_key=self._scale_key,
            parent=self,
        )
        self._segments.append(self.seg_fps)
        self._add_control_row(grp_disp, "刷新帧率上限", self.seg_fps, label_w=148)
        lay.addWidget(grp_disp)

        # 窗口与启动（2×2 零灰字舒展卡）
        self._add_group_title(lay, "窗口与启动")
        self._card_win_toggles = QWidget(page)
        wg = QGridLayout(self._card_win_toggles)
        wg.setContentsMargins(0, 0, 0, 0)
        wg.setHorizontalSpacing(12)
        wg.setVerticalSpacing(12)

        c_top, self.sw_top = self._make_compact_toggle_card("始终置于窗口最前", "关闭后普通应用窗口可覆盖桌宠", self._card_win_toggles)
        c_lock, self.sw_lock = self._make_compact_toggle_card("锁定桌面位置", "开启后不可拖动也不主动走动，仍可点击与对话", self._card_win_toggles)
        c_greet, self.sw_greeting = self._make_compact_toggle_card("启动时挥手问候", "打开真白时播放招手动画并显示欢迎语", self._card_win_toggles)
        c_auto, self.sw_autostart = self._make_compact_toggle_card("开机自动启动", "写入当前用户的 Windows 登录启动项", self._card_win_toggles)

        wg.addWidget(c_top, 0, 0)
        wg.addWidget(c_lock, 0, 1)
        wg.addWidget(c_greet, 1, 0)
        wg.addWidget(c_auto, 1, 1)
        lay.addWidget(self._card_win_toggles)
        lay.addStretch(1)
        return self._wrap_scroll(page)

    def _on_pick_avatar(self):
        path, _ = QFileDialog.getOpenFileName(
            self,
            "选择真白 Q 版头像图片",
            "",
            "图片文件 (*.png *.jpg *.jpeg *.webp *.bmp);;所有文件 (*)",
        )
        if not path:
            return
        try:
            save_custom_avatar(path)
            self.refresh_avatar()
            if callable(self._on_avatar_changed):
                self._on_avatar_changed()
            self.lbl_footer_status.setText("已更新自定义 Q 版头像，设置窗与连续对话窗已同步生效。")
        except Exception as exc:
            self.lbl_footer_status.setText(f"头像更新失败：{exc}")

    def _on_reset_avatar(self):
        reset_custom_avatar()
        self.refresh_avatar()
        if callable(self._on_avatar_changed):
            self._on_avatar_changed()
        self.lbl_footer_status.setText("已恢复默认真白头像。")

    def refresh_avatar(self):
        pm = load_mashiro_avatar(self.assets, size=74, dpr=2.0, emotion="idle")
        self._avatar_widget.set_pixmap(pm)
        if hasattr(self, "btn_reset_avatar"):
            self.btn_reset_avatar.setVisible(has_custom_avatar())

    # ================================================================
    # Tab 1: 动作与陪伴（按钮移至页头 + 整宽分类条 + 48px 四列矩阵 + 2 列舒展芯片）
    # ================================================================
    def _build_theater_tab(self) -> QScrollArea:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(30, 24, 30, 24)
        lay.setSpacing(15)

        hdr = QHBoxLayout()
        hdr.setSpacing(10)
        t_lbl = QLabel("动作与陪伴", page)
        t_lbl.setProperty("class", "PageTitle")
        hdr.addWidget(t_lbl)
        hdr.addStretch(1)

        self.btn_rand_anim = QPushButton(" 随机演出", page)
        self.btn_rand_anim.setProperty("class", "SoftBtn")
        self.btn_rand_anim.setMinimumHeight(36)
        self.btn_rand_anim.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_rand_anim.clicked.connect(self._play_random_theater)

        self.btn_idle_anim = QPushButton(" 回到待机", page)
        self.btn_idle_anim.setProperty("class", "SoftBtn")
        self.btn_idle_anim.setMinimumHeight(36)
        self.btn_idle_anim.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_idle_anim.clicked.connect(lambda: self._play_theater_card("idle"))

        hdr.addWidget(self.btn_rand_anim)
        hdr.addWidget(self.btn_idle_anim)
        lay.addLayout(hdr)

        cat_counts: dict[str, int] = {}
        for st in PetState:
            c = STATE_META[st]["category"]
            cat_counts[c] = cat_counts.get(c, 0) + 1

        self.seg_cat = SegmentedControl(
            [
                (f"情绪  {cat_counts.get('情绪反应', 0)}", "情绪反应"),
                (f"日常  {cat_counts.get('日常陪伴', 0)}", "日常陪伴"),
                (f"移动  {cat_counts.get('对话与移动', 0)}", "对话与移动"),
                (f"待机  {cat_counts.get('待机与休息', 0)}", "待机与休息"),
                (f"全部  {len(PetState)}", "全部"),
            ],
            "情绪反应",
            font_key=self._font_key,
            scale_key=self._scale_key,
            parent=self,
        )
        self.seg_cat.changed.connect(self._filter_theater_cards)
        self._segments.append(self.seg_cat)
        lay.addWidget(self.seg_cat)

        self._card_theater_matrix = self._make_card(page)
        m_lay = QVBoxLayout(self._card_theater_matrix)
        m_lay.setContentsMargins(16, 16, 16, 16)
        self._theater_grid_host = QWidget(self._card_theater_matrix)
        self._theater_grid = QGridLayout(self._theater_grid_host)
        self._theater_grid.setContentsMargins(0, 0, 0, 0)
        self._theater_grid.setHorizontalSpacing(11)
        self._theater_grid.setVerticalSpacing(11)
        for col_i in range(4):
            self._theater_grid.setColumnStretch(col_i, 1)

        for st in PetState:
            meta = STATE_META[st]
            card = _ActionCard(
                st.value,
                meta["label"],
                meta["category"],
                bool(meta["loop"]),
                theme=get_theme(self._theme_name),
                parent=self._theater_grid_host,
            )
            card.clicked.connect(self._play_theater_card)
            self._action_cards.append(card)
        self._reflow_theater_grid()
        m_lay.addWidget(self._theater_grid_host)
        lay.addWidget(self._card_theater_matrix)

        # 自主陪伴与生活节律（舒展 2 列芯片，彻底告别 3 列挤成一排）
        self._add_group_title(lay, "自主陪伴与生活节律")
        grp_beh = self._make_inset_group()
        self._card_behavior = grp_beh

        w_chips = QWidget(page)
        cg = QGridLayout(w_chips)
        cg.setContentsMargins(20, 16, 20, 16)
        cg.setHorizontalSpacing(14)
        cg.setVerticalSpacing(12)
        cg.setColumnStretch(0, 1)
        cg.setColumnStretch(1, 1)
        self.sw_wander = self._make_chip("桌面自主散步巡逻", "空闲时沿桌面水平漫步或小跑，朝右自动镜像", parent=w_chips)
        self.sw_context_sensing = self._make_chip(
            "敲键盘 / 场景感知陪伴",
            "写代码时自动陪你敲键盘，听歌或看文档时切换对应陪伴动作（绝不记录按键内容）",
            parent=w_chips,
        )
        self.sw_state_bubble = self._make_chip(
            "切换状态时主动弹气泡",
            "关闭后日常动作、戳一戳、犯困和点播仅切换动作不弹气泡（对话与提醒不受影响）",
            parent=w_chips,
        )
        cg.addWidget(self.sw_wander, 0, 0)
        cg.addWidget(self.sw_context_sensing, 0, 1)
        cg.addWidget(self.sw_state_bubble, 1, 0)
        grp_beh.add_row(w_chips)

        self.seg_ambient = SegmentedControl(
            [("关闭", "off"), ("低频", "low"), ("适中", "medium"), ("活泼", "high")],
            "medium",
            font_key=self._font_key,
            scale_key=self._scale_key,
            parent=self,
        )
        self._segments.append(self.seg_ambient)
        self._add_control_row(grp_beh, "自主小动作频率", self.seg_ambient, label_w=160)

        w_sl, l_sl = self._make_row_widget(pad_v=14)
        l_sl.setSpacing(24)
        box_sleep, self.sld_sleep, _ = self._make_inline_slider(
            "无操作自动入睡", 0, 30, lambda v: "不自动" if v == 0 else f"{v} 分钟", parent=w_sl
        )
        box_break, self.sld_break, _ = self._make_inline_slider(
            "久坐休息提醒", 0, 120, lambda v: "关闭" if v == 0 else f"{v} 分钟", parent=w_sl
        )
        l_sl.addWidget(box_sleep, 1)
        l_sl.addWidget(box_break, 1)
        grp_beh.add_row(w_sl)

        lay.addWidget(grp_beh)
        lay.addStretch(1)
        return self._wrap_scroll(page)

    def _filter_theater_cards(self, category: str):
        self._active_category = str(category or "全部")
        self._reflow_theater_grid()

    def _reflow_theater_grid(self):
        while self._theater_grid.count():
            self._theater_grid.takeAt(0)
        visible_cards = []
        for card in self._action_cards:
            show = self._active_category == "全部" or card.category == self._active_category
            card.setVisible(show)
            if show:
                visible_cards.append(card)
        for idx, card in enumerate(visible_cards):
            self._theater_grid.addWidget(card, idx // 4, idx % 4)

    def _play_theater_card(self, state_val: str):
        self._selected_action = state_val
        t = get_theme(self._theme_name)
        for card in self._action_cards:
            card.set_selected(card.state_val == state_val, t, font_key=self._font_key, scale_key=self._scale_key)
        bus.emit(EVENT_PLAY_ANIMATION, state=state_val)

    def _play_random_theater(self):
        bus.emit(EVENT_PLAY_ANIMATION, state="random")

    # ================================================================
    # Tab 2: AI 与人设（38px 舒展输入框 + 思考开关与滑块分行）
    # ================================================================
    def _build_ai_tab(self) -> QScrollArea:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(30, 24, 30, 24)
        lay.setSpacing(15)

        hdr = QHBoxLayout()
        hdr.setSpacing(12)
        t_lbl = QLabel("AI 与人设", page)
        t_lbl.setProperty("class", "PageTitle")
        self.seg_provider = SegmentedControl(
            [("本地 Ollama", "ollama"), ("外接 API", "api"), ("纯离线规则", "offline")],
            "ollama",
            font_key=self._font_key,
            scale_key=self._scale_key,
            parent=self,
        )
        self.seg_provider.changed.connect(self._select_provider)
        self._segments.append(self.seg_provider)
        hdr.addWidget(t_lbl)
        hdr.addStretch(1)
        hdr.addWidget(self.seg_provider)
        lay.addLayout(hdr)

        self._add_group_title(lay, "模型连接与推理参数")
        grp_conn = self._make_inset_group()
        self._card_llm_conn = grp_conn

        preset_w, preset_rl = self._make_row_widget(pad_v=11)
        preset_rl.setSpacing(8)
        preset_lbl = self._reg_bold(QLabel("快捷预设", preset_w), 10.8)
        preset_rl.addWidget(preset_lbl)
        for _, pdata in API_PRESETS.items():
            chip = QPushButton(pdata["label"].split(" ")[0], preset_w)
            chip.setProperty("class", "ChipBtn")
            chip.setMinimumHeight(32)
            chip.setCursor(Qt.CursorShape.PointingHandCursor)
            chip.clicked.connect(lambda _=False, d=pdata: self._apply_api_preset(d))
            preset_rl.addWidget(chip)
        preset_rl.addStretch(1)
        grp_conn.add_row(preset_w)

        form_w = QWidget(page)
        fg = QGridLayout(form_w)
        fg.setContentsMargins(20, 14, 20, 14)
        fg.setHorizontalSpacing(16)
        fg.setVerticalSpacing(14)

        self.ed_ollama_host = QLineEdit(form_w)
        self.ed_ollama_host.setMinimumHeight(38)
        self.ed_ollama_host.setPlaceholderText("http://127.0.0.1:11434")
        self.ed_api_url = QLineEdit(form_w)
        self.ed_api_url.setMinimumHeight(38)
        self.ed_api_url.setPlaceholderText("https://api.deepseek.com/v1")

        key_w = QWidget(form_w)
        key_rl = QHBoxLayout(key_w)
        key_rl.setContentsMargins(0, 0, 0, 0)
        key_rl.setSpacing(8)
        self.ed_api_key = QLineEdit(key_w)
        self.ed_api_key.setMinimumHeight(38)
        self.ed_api_key.setEchoMode(QLineEdit.EchoMode.Password)
        self.ed_api_key.setPlaceholderText("sk-...")
        self.btn_toggle_key = QPushButton("", key_w)
        self.btn_toggle_key.setProperty("class", "SoftBtn")
        self.btn_toggle_key.setFixedSize(38, 38)
        self.btn_toggle_key.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_toggle_key.clicked.connect(self._toggle_api_key_visibility)
        key_rl.addWidget(self.ed_api_key, 1)
        key_rl.addWidget(self.btn_toggle_key)

        mod_w = QWidget(form_w)
        mod_rl = QHBoxLayout(mod_w)
        mod_rl.setContentsMargins(0, 0, 0, 0)
        mod_rl.setSpacing(8)
        self.cmb_model = QComboBox(mod_w)
        self.cmb_model.setMinimumHeight(38)
        self.cmb_model.setEditable(True)
        self.btn_probe = QPushButton(" 测试拉取", mod_w)
        self.btn_probe.setProperty("class", "SoftBtn")
        self.btn_probe.setMinimumHeight(38)
        self.btn_probe.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_probe.clicked.connect(self._probe_llm)
        mod_rl.addWidget(self.cmb_model, 1)
        mod_rl.addWidget(self.btn_probe)

        fg.addWidget(self._make_field_col("Ollama 服务地址", self.ed_ollama_host, parent=form_w), 0, 0)
        fg.addWidget(self._make_field_col("API Base URL", self.ed_api_url, parent=form_w), 0, 1)
        fg.addWidget(self._make_field_col("API Key", key_w, parent=form_w), 1, 0)
        fg.addWidget(self._make_field_col("模型名称", mod_w, parent=form_w), 1, 1)
        grp_conn.add_row(form_w)

        # 思考开关 + 探活结果独占一行，舒展不挤
        w_tk, l_tk = self._make_row_widget(pad_v=11)
        l_tk.setSpacing(14)
        self.sw_think = self._make_chip(
            "开启推理思考 (think)",
            "Qwen3.5 / Qwen4 支持，开启后会多花数秒思考；日常桌宠建议保持关闭",
            parent=w_tk,
        )
        self.sw_think.setMinimumWidth(240)
        self.lbl_probe_result = QLabel("点击「测试拉取」检测接口延迟并读取可用模型。", w_tk)
        self.lbl_probe_result.setProperty("class", "Muted")
        self.lbl_probe_result.setWordWrap(True)
        l_tk.addWidget(self.sw_think, 0, Qt.AlignmentFlag.AlignVCenter)
        l_tk.addWidget(self.lbl_probe_result, 1, Qt.AlignmentFlag.AlignVCenter)
        grp_conn.add_row(w_tk)

        # 双滑块独立一整行
        par_w, par_rl = self._make_row_widget(pad_v=14)
        par_rl.setSpacing(24)
        box_tmp, self.sld_temp, _ = self._make_inline_slider("回复随机度", 0, 10, lambda v: f"{v / 10:.1f}", parent=par_w)
        box_mem, self.sld_mem, _ = self._make_inline_slider("上下文记忆轮数", 4, 30, lambda v: f"{v} 轮", parent=par_w)
        par_rl.addWidget(box_tmp, 1)
        par_rl.addWidget(box_mem, 1)
        grp_conn.add_row(par_w)
        lay.addWidget(grp_conn)

        self._add_group_title(lay, "角色与性格")
        grp_p = self._make_inset_group()
        self._card_persona = grp_p

        w_np, l_np = self._make_row_widget(pad_v=12)
        l_np.setSpacing(16)
        self.ed_pet_name = QLineEdit(w_np)
        self.ed_pet_name.setFixedWidth(150)
        self.ed_pet_name.setMinimumHeight(38)
        self.seg_persona = SegmentedControl(
            [("可爱", "cute"), ("极客", "geek"), ("傲娇", "tsundere"), ("学习", "study"), ("自定义", "custom")],
            "cute",
            font_key=self._font_key,
            scale_key=self._scale_key,
            parent=self,
        )
        self.seg_persona.changed.connect(lambda _v: self._on_persona_changed())
        self._segments.append(self.seg_persona)
        l_np.addWidget(self._make_field_col("桌宠称呼", self.ed_pet_name, parent=w_np))
        l_np.addWidget(self._make_field_col("性格风格", self.seg_persona, parent=w_np), 1)
        grp_p.add_row(w_np)

        cust_w, cust_rl = self._make_row_widget(pad_v=12)
        cust_rl.setSpacing(12)
        self.ed_custom_persona = QTextEdit(cust_w)
        self.ed_custom_persona.setFixedHeight(72)
        self.ed_custom_persona.setPlaceholderText("选择「自定义」时生效，可用 {name} 代表桌宠昵称…")
        self.btn_clear_mem = QPushButton(" 清空记忆", cust_w)
        self.btn_clear_mem.setProperty("class", "SoftBtn")
        self.btn_clear_mem.setMinimumHeight(38)
        self.btn_clear_mem.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_clear_mem.clicked.connect(self._clear_agent_memory)
        cust_rl.addWidget(self.ed_custom_persona, 1)
        cust_rl.addWidget(self.btn_clear_mem, 0, Qt.AlignmentFlag.AlignBottom)
        grp_p.add_row(cust_w)
        lay.addWidget(grp_p)

        lay.addStretch(1)
        return self._wrap_scroll(page)

    # ================================================================
    # Tab 3: 语音与播报 v6（整宽水平行 + 绿点状态胶囊 + 2 列舒展芯片 + 权重路径整行无截断）
    # ================================================================
    def _build_tts_tab(self) -> QScrollArea:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(30, 24, 30, 24)
        lay.setSpacing(14)

        hdr = QHBoxLayout()
        hdr.setSpacing(10)
        t_lbl = QLabel("语音与播报", page)
        t_lbl.setProperty("class", "PageTitle")
        hdr.addWidget(t_lbl)
        hdr.addStretch(1)

        master_pill = self._make_card(page)
        master_pill.setFixedHeight(40)
        mp_lay = QHBoxLayout(master_pill)
        mp_lay.setContentsMargins(16, 0, 12, 0)
        mp_lay.setSpacing(9)
        mp_lbl = self._reg_bold(QLabel("启用语音", master_pill), 11.4)
        mp_hb = HintBadge("关闭后零显存、零网络开销，也可随时从对话窗或右键浮盘一键开关", get_theme(self._theme_name), master_pill)
        self._hints.append(mp_hb)
        t_cur = get_theme(self._theme_name)
        self.sw_tts_enabled = ToggleSwitch(False, accent_color=t_cur["accent"], off_color=t_cur["switch_off"], parent=master_pill)
        self._switches.append(self.sw_tts_enabled)
        mp_lay.addWidget(mp_lbl)
        mp_lay.addWidget(mp_hb)
        mp_lay.addWidget(self.sw_tts_enabled)
        hdr.addWidget(master_pill)
        lay.addLayout(hdr)

        self.seg_tts_subtab = SegmentedControl(
            [
                ("播报与双语体验", 0),
                ("本地引擎与内存守卫", 1),
                ("8 种情绪原声库", 2),
            ],
            0,
            theme=t_cur,
            font_key=self._font_key,
            scale_key=self._scale_key,
            parent=page,
        )
        self.seg_tts_subtab.changed.connect(lambda v: self._switch_tts_subtab(int(v)))
        self._segments.append(self.seg_tts_subtab)
        lay.addWidget(self.seg_tts_subtab)

        self.tts_sub_stack = QStackedWidget(page)
        self.tts_sub_stack.addWidget(self._build_tts_sub_experience())
        self.tts_sub_stack.addWidget(self._build_tts_sub_engine())
        self.tts_sub_stack.addWidget(self._build_tts_sub_emotions())
        lay.addWidget(self.tts_sub_stack, 1)
        return self._wrap_scroll(page)

    def _switch_tts_subtab(self, idx: int):
        i = max(0, min(2, int(idx)))
        self.seg_tts_subtab.setValue(i)
        self.tts_sub_stack.setCurrentIndex(i)
        if i == 0:
            self._refresh_tts_pill_state()
        elif i == 1:
            self._refresh_gsv_mem_label()
        elif i == 2:
            self._refresh_tts_cache_label()

    def _build_tts_sub_experience(self) -> QWidget:
        sub = QWidget()
        lay = QVBoxLayout(sub)
        lay.setContentsMargins(0, 4, 0, 0)
        lay.setSpacing(15)

        # Card 1: 整宽水平排布（与外观页完全一致的清爽秩序！）
        grp_exp = self._make_inset_group()
        self._card_tts_exp = grp_exp

        self.seg_tts_lang = SegmentedControl(
            list(TTS_LANGUAGES),
            "zh",
            theme=get_theme(self._theme_name),
            font_key=self._font_key,
            scale_key=self._scale_key,
            parent=sub,
        )
        self._segments.append(self.seg_tts_lang)
        self._add_control_row(grp_exp, "播报语言", self.seg_tts_lang, label_w=154)

        self.seg_tts_emo_style = SegmentedControl(
            list(_TTS_EMO_STYLE_CLEAN),
            "balanced",
            theme=get_theme(self._theme_name),
            font_key=self._font_key,
            scale_key=self._scale_key,
            parent=sub,
        )
        self._segments.append(self.seg_tts_emo_style)
        self._add_control_row(grp_exp, "情绪表达风格", self.seg_tts_emo_style, label_w=154)

        w_sl, l_sl = self._make_row_widget(pad_v=13)
        l_sl.setSpacing(24)
        box_vol, self.sld_tts_vol, _ = self._make_inline_slider("朗读音量", 0, 100, lambda v: f"{v}%", parent=w_sl)
        self.sld_tts_vol.valueChanged.connect(lambda v: self.tts.player.set_volume(int(v)))
        box_spd, self.sld_tts_speed, _ = self._make_inline_slider("语速倍率", 70, 140, lambda v: f"{v / 100:.2f}x", parent=w_sl)
        l_sl.addWidget(box_vol, 1)
        l_sl.addWidget(box_spd, 1)
        grp_exp.add_row(w_sl)

        w_tt, l_tt = self._make_row_widget(pad_v=11)
        l_tt.setSpacing(10)
        self.btn_tts_sample = QPushButton(" 合成一句试听", w_tt)
        self.btn_tts_sample.setProperty("class", "PrimaryBtn")
        self.btn_tts_sample.setMinimumHeight(38)
        self.btn_tts_sample.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_tts_sample.clicked.connect(self._play_tts_sample)

        self.btn_tts_test = QPushButton(" 测试连接", w_tt)
        self.btn_tts_test.setProperty("class", "SoftBtn")
        self.btn_tts_test.setMinimumHeight(38)
        self.btn_tts_test.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_tts_test.clicked.connect(self._test_tts_connection)

        self.btn_tts_stop = QPushButton("停止播放", w_tt)
        self.btn_tts_stop.setProperty("class", "SoftBtn")
        self.btn_tts_stop.setMinimumHeight(38)
        self.btn_tts_stop.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_tts_stop.clicked.connect(lambda: self.tts.stop())

        self._tts_status_pill = QFrame(w_tt)
        self._tts_status_pill.setObjectName("TTSStatusPill")
        self._tts_status_pill.setFixedHeight(32)
        tsp = QHBoxLayout(self._tts_status_pill)
        tsp.setContentsMargins(13, 0, 14, 0)
        tsp.setSpacing(7)
        self._tts_status_dot = QFrame(self._tts_status_pill)
        self._tts_status_dot.setFixedSize(8, 8)
        self.lbl_tts_status = QLabel("待机中", self._tts_status_pill)
        tsp.addWidget(self._tts_status_dot, 0, Qt.AlignmentFlag.AlignVCenter)
        tsp.addWidget(self.lbl_tts_status, 0, Qt.AlignmentFlag.AlignVCenter)

        l_tt.addWidget(self.btn_tts_sample)
        l_tt.addWidget(self.btn_tts_test)
        l_tt.addWidget(self.btn_tts_stop)
        l_tt.addStretch(1)
        l_tt.addWidget(self._tts_status_pill)
        grp_exp.add_row(w_tt)
        lay.addWidget(grp_exp)

        # Card 2: 统一舒展 2 列芯片矩阵（彻底告别 3 列挤成一排！）
        self._add_group_title(lay, "播报场景与双语开关", "勾选希望真白自动开口朗读的场景与双语增强功能")
        self._card_tts_triggers = self._make_card(sub)
        eg = QGridLayout(self._card_tts_triggers)
        eg.setContentsMargins(18, 15, 18, 15)
        eg.setHorizontalSpacing(14)
        eg.setVerticalSpacing(11)
        eg.setColumnStretch(0, 1)
        eg.setColumnStretch(1, 1)

        self.sw_tts_reply = self._make_chip("对话回复自动朗读", "发消息给真白后边生成边开口，发新消息自动打断旧语音", parent=self._card_tts_triggers)
        self.sw_tts_reminder = self._make_chip("日程与番茄钟提醒", "待办到点或专注计时结束时温柔语音提醒", parent=self._card_tts_triggers)
        self.sw_tts_bubble = self._make_chip("日常状态气泡朗读", "默认关闭，开启后戳真白或自主动作弹气泡时也说话", parent=self._card_tts_triggers)
        self.sw_tts_translate = self._make_chip("跨语言自动意译朗读", "选日语或英语时，自动把技能回执与提醒意译成目标语言朗读", parent=self._card_tts_triggers)
        self.sw_tts_bilingual = self._make_chip("日 / 英语音双语对照", "语音选日本語或 English 时，气泡与对话窗同时展示外语原文与中文翻译", parent=self._card_tts_triggers)
        self.sw_tts_emotion = self._make_chip("按情绪自动匹配语气", "根据回复语义与状态，在 8 种真白情绪参考语音间智能切换", parent=self._card_tts_triggers)
        self.sw_tts_cache = self._make_chip("常用短句本地缓存秒播", "45 字以内短句命中本地 WAV 缓存 <20ms 秒播，无需重复推理", parent=self._card_tts_triggers)

        all_tts_chips = [
            self.sw_tts_reply,
            self.sw_tts_reminder,
            self.sw_tts_bubble,
            self.sw_tts_translate,
            self.sw_tts_bilingual,
            self.sw_tts_emotion,
            self.sw_tts_cache,
        ]
        for idx, ch in enumerate(all_tts_chips):
            eg.addWidget(ch, idx // 2, idx % 2)
        lay.addWidget(self._card_tts_triggers)

        lay.addStretch(1)
        return sub

    def _build_tts_sub_engine(self) -> QWidget:
        sub = QWidget()
        lay = QVBoxLayout(sub)
        lay.setContentsMargins(0, 4, 0, 0)
        lay.setSpacing(12)

        grp_prov = self._make_inset_group()
        self.seg_tts_provider = SegmentedControl(
            [
                ("本地 GPT-SoVITS", "gpt_sovits"),
                ("Gemini Flash TTS", "gemini"),
                ("OpenAI 兼容 API", "openai"),
            ],
            "gpt_sovits",
            theme=get_theme(self._theme_name),
            font_key=self._font_key,
            scale_key=self._scale_key,
            parent=sub,
        )
        self.seg_tts_provider.changed.connect(lambda v: self._select_tts_provider(str(v)))
        self._segments.append(self.seg_tts_provider)
        self._add_control_row(grp_prov, "语音合成引擎", self.seg_tts_provider, label_w=148)
        lay.addWidget(grp_prov)

        # 2A. 本地 GPT-SoVITS 面板（权重路径各自独占整行，零截断！）
        self.panel_tts_gsv = self._make_inset_group()
        w_gf = QWidget(sub)
        gg = QGridLayout(w_gf)
        gg.setContentsMargins(20, 14, 20, 14)
        gg.setHorizontalSpacing(16)
        gg.setVerticalSpacing(11)

        self.ed_gsv_url = QLineEdit(w_gf)
        self.ed_gsv_url.setMinimumHeight(38)
        self.ed_gsv_url.setPlaceholderText("http://127.0.0.1:9880")
        self.seg_gsv_stream = SegmentedControl(
            [("按句流式", 1), ("块流式", 2), ("整段", 0)],
            1,
            theme=get_theme(self._theme_name),
            font_key=self._font_key,
            scale_key=self._scale_key,
            parent=w_gf,
        )
        self._segments.append(self.seg_gsv_stream)

        w_root_in = QWidget(w_gf)
        l_ri = QHBoxLayout(w_root_in)
        l_ri.setContentsMargins(0, 0, 0, 0)
        l_ri.setSpacing(8)
        self.ed_gsv_root = QLineEdit(w_root_in)
        self.ed_gsv_root.setMinimumHeight(38)
        self.ed_gsv_root.setPlaceholderText(r"D:\GPT-SoVITS\GPT-SoVITS-v2pro-20261006nvidia50x0")
        self.btn_browse_gsv = QPushButton(" 浏览", w_root_in)
        self.btn_browse_gsv.setProperty("class", "SoftBtn")
        self.btn_browse_gsv.setMinimumHeight(38)
        self.btn_browse_gsv.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_browse_gsv.clicked.connect(self._browse_gsv_root)
        l_ri.addWidget(self.ed_gsv_root, 1)
        l_ri.addWidget(self.btn_browse_gsv)

        self.ed_gsv_gpt = QLineEdit(w_gf)
        self.ed_gsv_gpt.setMinimumHeight(36)
        self.ed_gsv_gpt.setPlaceholderText("GPT_weights_v5turbo/mashiro-e15.ckpt")
        self.ed_gsv_sovits = QLineEdit(w_gf)
        self.ed_gsv_sovits.setMinimumHeight(36)
        self.ed_gsv_sovits.setPlaceholderText("SoVITS_weights_v5turbo/mashiro_e4_s3212_l32.pth")

        gg.addWidget(self._make_field_col("本地服务地址", self.ed_gsv_url, parent=w_gf), 0, 0)
        gg.addWidget(self._make_field_col("流式推理模式", self.seg_gsv_stream, parent=w_gf), 0, 1)
        gg.addWidget(self._make_field_col("GPT-SoVITS 根目录", w_root_in, parent=w_gf), 1, 0, 1, 2)
        gg.addWidget(self._make_field_col("GPT 权重路径", self.ed_gsv_gpt, parent=w_gf), 2, 0, 1, 2)
        gg.addWidget(self._make_field_col("SoVITS 权重路径", self.ed_gsv_sovits, parent=w_gf), 3, 0, 1, 2)
        self.panel_tts_gsv.add_row(w_gf)

        w_pol, l_pol = self._make_row_widget(pad_v=11)
        l_pol.setSpacing(14)
        self.sw_gsv_autostart = self._make_chip(
            "启动桌宠自动拉起",
            "默认关闭：平时 0 内存占用，点击语音键时才拉起本地模型",
            parent=w_pol,
        )
        self.sw_gsv_on_demand = self._make_chip(
            "离线时说话自动重拉",
            "默认关闭：严格仅在打开语音键时拉起；开启后若模型意外退出则开口时自动重拉",
            parent=w_pol,
        )
        l_pol.addWidget(self.sw_gsv_autostart, 1)
        l_pol.addWidget(self.sw_gsv_on_demand, 1)
        self.panel_tts_gsv.add_row(w_pol)

        self.seg_gsv_idle_unload = SegmentedControl(
            list(_GSV_IDLE_CLEAN),
            30,
            theme=get_theme(self._theme_name),
            font_key=self._font_key,
            scale_key=self._scale_key,
            parent=sub,
        )
        self._segments.append(self.seg_gsv_idle_unload)
        self._add_control_row(
            self.panel_tts_gsv,
            "空闲自动关闭",
            self.seg_gsv_idle_unload,
            tooltip="长时间未语音交互时自动卸载模型并同步关闭语音键，释放提交内存与显存（推荐 30 分钟）",
            label_w=160,
        )

        self.seg_gsv_mem_guard = SegmentedControl(
            list(_GSV_MEM_CLEAN),
            95,
            theme=get_theme(self._theme_name),
            font_key=self._font_key,
            scale_key=self._scale_key,
            parent=sub,
        )
        self._segments.append(self.seg_gsv_mem_guard)
        self._add_control_row(
            self.panel_tts_gsv,
            "高内存自动保护",
            self.seg_gsv_mem_guard,
            tooltip="物理内存或系统提交内存持续超阈值约 45 秒时自动关闭模型与语音键（含 120s 启动缓冲期，推荐 95%）",
            label_w=160,
        )

        w_gsv_act, l_gsv_act = self._make_row_widget(pad_v=11)
        self.btn_gsv_start = QPushButton(" 启动本地服务", w_gsv_act)
        self.btn_gsv_start.setProperty("class", "PrimaryBtn")
        self.btn_gsv_start.setMinimumHeight(38)
        self.btn_gsv_start.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_gsv_start.clicked.connect(lambda: self._run_gsv_action("start"))

        self.btn_gsv_stop = QPushButton("停止并释放内存", w_gsv_act)
        self.btn_gsv_stop.setProperty("class", "SoftBtn")
        self.btn_gsv_stop.setMinimumHeight(38)
        self.btn_gsv_stop.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_gsv_stop.clicked.connect(lambda: self._run_gsv_action("stop"))

        self.lbl_gsv_mem_hint = QLabel("", w_gsv_act)
        self.lbl_gsv_mem_hint.setProperty("class", "Muted")
        self.lbl_gsv_mem_hint.setWordWrap(True)
        l_gsv_act.addWidget(self.btn_gsv_start)
        l_gsv_act.addWidget(self.btn_gsv_stop)
        l_gsv_act.addWidget(self.lbl_gsv_mem_hint, 1)
        self.panel_tts_gsv.add_row(w_gsv_act)
        lay.addWidget(self.panel_tts_gsv)

        # 2B. 云端 Gemini Flash TTS 面板
        self.panel_tts_gemini = self._make_inset_group()
        w_gem = QWidget(sub)
        gem_g = QGridLayout(w_gem)
        gem_g.setContentsMargins(20, 14, 20, 14)
        gem_g.setHorizontalSpacing(16)
        gem_g.setVerticalSpacing(12)

        w_gk = QWidget(w_gem)
        l_gk = QHBoxLayout(w_gk)
        l_gk.setContentsMargins(0, 0, 0, 0)
        l_gk.setSpacing(8)
        self.ed_gem_key = QLineEdit(w_gk)
        self.ed_gem_key.setMinimumHeight(38)
        self.ed_gem_key.setEchoMode(QLineEdit.EchoMode.Password)
        self.ed_gem_key.setPlaceholderText("Google AI Studio Key")
        self.btn_toggle_gem_key = QPushButton("", w_gk)
        self.btn_toggle_gem_key.setProperty("class", "SoftBtn")
        self.btn_toggle_gem_key.setFixedSize(38, 38)
        self.btn_toggle_gem_key.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_toggle_gem_key.clicked.connect(self._toggle_gem_key_visibility)
        l_gk.addWidget(self.ed_gem_key, 1)
        l_gk.addWidget(self.btn_toggle_gem_key)

        self.cmb_gem_voice = QComboBox(w_gem)
        self.cmb_gem_voice.setMinimumHeight(38)
        for v_code, v_label in GEMINI_VOICES:
            self.cmb_gem_voice.addItem(v_label, v_code)
        self.cmb_gem_model = QComboBox(w_gem)
        self.cmb_gem_model.setMinimumHeight(38)
        self.cmb_gem_model.setEditable(True)
        for gm in ("gemini-2.5-flash-preview-tts", "gemini-3.8-flash-tts", "gemini-3.8-flash-lite-tts"):
            self.cmb_gem_model.addItem(gm)
        self.ed_gem_url = QLineEdit(w_gem)
        self.ed_gem_url.setMinimumHeight(38)
        self.ed_gem_url.setPlaceholderText("https://generativelanguage.googleapis.com")

        gem_g.addWidget(self._make_field_col("Gemini API Key", w_gk, parent=w_gem), 0, 0)
        gem_g.addWidget(self._make_field_col("预设人声", self.cmb_gem_voice, parent=w_gem), 0, 1)
        gem_g.addWidget(self._make_field_col("TTS 模型名称", self.cmb_gem_model, parent=w_gem), 1, 0)
        gem_g.addWidget(self._make_field_col("API 地址（支持反代）", self.ed_gem_url, parent=w_gem), 1, 1)
        self.panel_tts_gemini.add_row(w_gem)
        lay.addWidget(self.panel_tts_gemini)

        # 2C. OpenAI 兼容 TTS 面板
        self.panel_tts_openai = self._make_inset_group()
        w_oai = QWidget(sub)
        oai_g = QGridLayout(w_oai)
        oai_g.setContentsMargins(20, 14, 20, 14)
        oai_g.setHorizontalSpacing(16)
        oai_g.setVerticalSpacing(12)

        self.ed_oai_tts_url = QLineEdit(w_oai)
        self.ed_oai_tts_url.setMinimumHeight(38)
        self.ed_oai_tts_url.setPlaceholderText("https://api.siliconflow.cn/v1")
        self.ed_oai_tts_key = QLineEdit(w_oai)
        self.ed_oai_tts_key.setMinimumHeight(38)
        self.ed_oai_tts_key.setEchoMode(QLineEdit.EchoMode.Password)
        self.ed_oai_tts_key.setPlaceholderText("sk-...（本地代理可留空）")
        self.ed_oai_tts_model = QLineEdit(w_oai)
        self.ed_oai_tts_model.setMinimumHeight(38)
        self.ed_oai_tts_model.setPlaceholderText("tts-1")
        self.ed_oai_tts_voice = QLineEdit(w_oai)
        self.ed_oai_tts_voice.setMinimumHeight(38)
        self.ed_oai_tts_voice.setPlaceholderText("nova / alloy")

        oai_g.addWidget(self._make_field_col("兼容接口 Base URL", self.ed_oai_tts_url, parent=w_oai), 0, 0)
        oai_g.addWidget(self._make_field_col("API Key", self.ed_oai_tts_key, parent=w_oai), 0, 1)
        oai_g.addWidget(self._make_field_col("模型名称", self.ed_oai_tts_model, parent=w_oai), 1, 0)
        oai_g.addWidget(self._make_field_col("音色名称", self.ed_oai_tts_voice, parent=w_oai), 1, 1)
        self.panel_tts_openai.add_row(w_oai)
        lay.addWidget(self.panel_tts_openai)

        lay.addStretch(1)
        return sub

    def _build_tts_sub_emotions(self) -> QWidget:
        sub = QWidget()
        lay = QVBoxLayout(sub)
        lay.setContentsMargins(0, 4, 0, 0)
        lay.setSpacing(14)

        self._card_emo_refs = QWidget(sub)
        emo_grid = QGridLayout(self._card_emo_refs)
        emo_grid.setContentsMargins(0, 0, 0, 0)
        emo_grid.setHorizontalSpacing(12)
        emo_grid.setVerticalSpacing(12)
        self._emo_ref_cards = []
        emos = self.tts.ref_bank.list_emotions()
        for idx_e, em in enumerate(emos):
            card = QFrame(self._card_emo_refs)
            card.setObjectName("EmoRefCard")
            cl = QHBoxLayout(card)
            cl.setContentsMargins(16, 12, 14, 12)
            cl.setSpacing(10)
            col = QVBoxLayout()
            col.setSpacing(4)
            t_l = self._reg_bold(QLabel(f"{em['label']}  ·  {em['emotion']}", card), 11.2)
            dur_s = f"{em['duration']:.1f}s" if em.get("exists") else "缺失"
            s_l = QLabel(f"{em['file']}  ({dur_s})", card)
            s_l.setProperty("class", "Muted")
            col.addWidget(t_l)
            col.addWidget(s_l)
            card.setToolTip(f"参考台词（{em.get('lang', 'ja')}）：{em.get('text', '')}")

            btn_aud = QPushButton(" 试听", card)
            btn_aud.setProperty("class", "ChipBtn")
            btn_aud.setMinimumHeight(34)
            btn_aud.setCursor(Qt.CursorShape.PointingHandCursor)
            btn_aud.setEnabled(bool(em.get("exists")))
            btn_aud.clicked.connect(lambda _=False, ek=em["emotion"]: self._audition_emotion_ref(ek))

            cl.addLayout(col, 1)
            cl.addWidget(btn_aud)
            emo_grid.addWidget(card, idx_e // 2, idx_e % 2)
            self._emo_ref_cards.append((card, btn_aud, t_l, s_l))
        lay.addWidget(self._card_emo_refs)

        grp_cache = self._make_inset_group()
        w_cc, l_cc = self._make_row_widget(pad_v=12)
        self.lbl_tts_cache_info = QLabel("短句本地缓存：0 条 · 0 KB", w_cc)
        self.lbl_tts_cache_info.setProperty("class", "Muted")
        self.btn_clear_tts_cache = QPushButton(" 清空语音缓存", w_cc)
        self.btn_clear_tts_cache.setProperty("class", "SoftBtn")
        self.btn_clear_tts_cache.setMinimumHeight(36)
        self.btn_clear_tts_cache.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_clear_tts_cache.clicked.connect(self._clear_tts_cache)
        l_cc.addWidget(self.lbl_tts_cache_info, 1)
        l_cc.addWidget(self.btn_clear_tts_cache)
        grp_cache.add_row(w_cc)
        lay.addWidget(grp_cache)

        lay.addStretch(1)
        return sub

    def _refresh_tts_pill_state(self, custom_text: str = "", ok: bool | None = None):
        if not hasattr(self, "lbl_tts_status"):
            return
        t = get_theme(self._theme_name)
        is_dark = bool(t.get("is_dark"))
        if custom_text:
            txt = custom_text
            if ok is True:
                bg, fg, dot = ("#0F2E23" if is_dark else "#ECFDF5", "#34D399" if is_dark else "#047857", "#10B981")
            elif ok is False:
                bg, fg, dot = ("#342214" if is_dark else "#FEF3C7", "#FBBF24" if is_dark else "#92400E", "#F59E0B")
            else:
                bg, fg, dot = (t["accent_soft"], t["accent"], t["accent"])
        else:
            if self._tts_provider == "gpt_sovits":
                running = self.tts.is_local_gsv_running()
                if running:
                    txt = "本地 GPT-SoVITS 就绪"
                    bg, fg, dot = ("#0F2E23" if is_dark else "#ECFDF5", "#34D399" if is_dark else "#047857", "#10B981")
                else:
                    txt = "本地语音待机（0 占用）"
                    bg, fg, dot = (t["card_alt"], t["text_muted"], t["switch_off"])
            elif self._tts_provider == "gemini":
                txt = "Gemini Flash TTS"
                bg, fg, dot = (t["accent_soft"], t["accent"], t["accent"])
            else:
                txt = "OpenAI 兼容 TTS"
                bg, fg, dot = (t["accent_soft"], t["accent"], t["accent"])

        fam = resolve_ui_font_family(self._font_key)
        pt = round(10.4 * ui_font_scale_factor(self._scale_key), 2)
        base_w = 500 if "Noto" in fam else 400
        self._tts_status_pill.setStyleSheet(f"QFrame#TTSStatusPill {{ background-color: {bg}; border-radius: 16px; border: none; }}")
        self._tts_status_dot.setStyleSheet(f"background-color: {dot}; border-radius: 4px;")
        self.lbl_tts_status.setText(txt)
        self.lbl_tts_status.setStyleSheet(f"color: {fg}; font-family: '{fam}'; font-size: {pt}pt; font-weight: {base_w}; background: transparent;")

    def _refresh_gsv_mem_label(self):
        if not hasattr(self, "lbl_gsv_mem_hint"):
            return
        ram_p, commit_p, _, _ = get_system_memory_usage()
        if ram_p > 0 or commit_p > 0:
            self.lbl_gsv_mem_hint.setText(f"当前占用：物理内存 {ram_p:.0f}% · 提交内存 {commit_p:.0f}%")
        else:
            self.lbl_gsv_mem_hint.setText("物理/提交内存持续超阈值约 45 秒将自动释放模型")

    # ================================================================
    # Tab 4: 连接与技能（3 列下拉 + 整宽 PowerShell 条 + 26 项直观中文能力开关）
    # ================================================================
    def _build_skills_tab(self) -> QScrollArea:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(30, 24, 30, 24)
        lay.setSpacing(14)

        t_lbl = QLabel("连接与技能", page)
        t_lbl.setProperty("class", "PageTitle")
        lay.addWidget(t_lbl)

        self.seg_skills_subtab = SegmentedControl(
            [
                ("常用连接与校园网", 0),
                ("软件别名与目录", 1),
                (f"{len(REGISTRY)} 项能力开关", 2),
            ],
            0,
            theme=get_theme(self._theme_name),
            font_key=self._font_key,
            scale_key=self._scale_key,
            parent=page,
        )
        self.seg_skills_subtab.changed.connect(lambda v: self._switch_skills_subtab(int(v)))
        self._segments.append(self.seg_skills_subtab)
        lay.addWidget(self.seg_skills_subtab)

        self.skills_sub_stack = QStackedWidget(page)
        self.skills_sub_stack.addWidget(self._build_skills_sub_connections())
        self.skills_sub_stack.addWidget(self._build_skills_sub_aliases())
        self.skills_sub_stack.addWidget(self._build_skills_sub_matrix())
        lay.addWidget(self.skills_sub_stack, 1)
        return self._wrap_scroll(page)

    def _switch_skills_subtab(self, idx: int):
        i = max(0, min(2, int(idx)))
        self.seg_skills_subtab.setValue(i)
        self.skills_sub_stack.setCurrentIndex(i)

    def _build_skills_sub_connections(self) -> QWidget:
        sub = QWidget()
        lay = QVBoxLayout(sub)
        lay.setContentsMargins(0, 4, 0, 0)
        lay.setSpacing(14)

        self._add_group_title(lay, "热键与网页浏览")
        grp_hk = self._make_inset_group()
        self._card_hotkeys = grp_hk

        w_f1 = QWidget(sub)
        g1 = QGridLayout(w_f1)
        g1.setContentsMargins(20, 14, 20, 14)
        g1.setHorizontalSpacing(14)
        g1.setVerticalSpacing(10)

        self.cmb_hotkey = QComboBox(w_f1)
        self.cmb_hotkey.setMinimumHeight(38)
        for hk in ("Alt+Space", "Ctrl+Alt+P", "Ctrl+Alt+S", "Ctrl+Shift+Space", "关闭"):
            self.cmb_hotkey.addItem(hk, hk)

        self.cmb_browser = QComboBox(w_f1)
        self.cmb_browser.setMinimumHeight(38)
        for b_key, b_info in BROWSER_PRESETS.items():
            self.cmb_browser.addItem(b_info[0], b_key)
        self.cmb_browser.currentIndexChanged.connect(lambda _i: self._on_browser_changed())

        self.cmb_search_engine = QComboBox(w_f1)
        self.cmb_search_engine.setMinimumHeight(38)
        for se_label, se_key in (
            ("必应 Bing", "bing"),
            ("百度", "baidu"),
            ("Google", "google"),
            ("哔哩哔哩 B站", "bilibili"),
            ("GitHub", "github"),
            ("知乎", "zhihu"),
        ):
            self.cmb_search_engine.addItem(se_label, se_key)

        g1.addWidget(self._make_field_col("全局唤起热键", self.cmb_hotkey, parent=w_f1), 0, 0)
        g1.addWidget(self._make_field_col("默认浏览器", self.cmb_browser, parent=w_f1), 0, 1)
        g1.addWidget(self._make_field_col("默认搜索引擎", self.cmb_search_engine, parent=w_f1), 0, 2)
        grp_hk.add_row(w_f1)

        self._row_custom_browser, l_bpath = self._make_row_widget(pad_v=10)
        lbl_bpath = self._reg_bold(QLabel("自定义浏览器", self._row_custom_browser), 11.0)
        lbl_bpath.setFixedWidth(120)
        self.ed_custom_browser = QLineEdit(self._row_custom_browser)
        self.ed_custom_browser.setMinimumHeight(36)
        self.ed_custom_browser.setPlaceholderText("选择或填入浏览器 .exe 绝对路径")
        self.btn_browse_browser = QPushButton(" 浏览…", self._row_custom_browser)
        self.btn_browse_browser.setProperty("class", "SoftBtn")
        self.btn_browse_browser.setMinimumHeight(36)
        self.btn_browse_browser.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_browse_browser.clicked.connect(self._browse_custom_browser)
        l_bpath.addWidget(lbl_bpath)
        l_bpath.addWidget(self.ed_custom_browser, 1)
        l_bpath.addWidget(self.btn_browse_browser)
        grp_hk.add_row(self._row_custom_browser)

        # PowerShell 整宽呼吸行（不再挤在半宽里！）
        w_sh, l_sh = self._make_row_widget(pad_v=12)
        self.sw_shell = self._make_chip(
            "允许请求 PowerShell 系统命令（每次执行前仍弹窗二次确认）",
            "即便开启，每次执行系统命令前仍会弹出二次确认窗口，拒绝后绝不执行",
            badge="高危确认",
            parent=w_sh,
        )
        l_sh.addWidget(self.sw_shell, 1)
        grp_hk.add_row(w_sh)
        lay.addWidget(grp_hk)

        # Card 2: SNNU 校园网离线认证
        self._add_group_title(lay, "SNNU 校园网离线认证", "纯本地直连网关认证，不依赖大模型，支持开盖/解锁/网卡恢复多阶段自动重连")
        grp_campus = self._make_inset_group()
        self._card_campus = grp_campus

        w_cf = QWidget(sub)
        cg = QGridLayout(w_cf)
        cg.setContentsMargins(20, 14, 20, 14)
        cg.setHorizontalSpacing(16)
        cg.setVerticalSpacing(12)

        self.ed_campus_ssid = QLineEdit(w_cf)
        self.ed_campus_ssid.setMinimumHeight(38)
        self.ed_campus_ssid.setPlaceholderText("SNNU")
        self.cmb_campus_carrier = QComboBox(w_cf)
        self.cmb_campus_carrier.setMinimumHeight(38)
        for c_val, c_label in CAMPUS_CARRIERS:
            self.cmb_campus_carrier.addItem(c_label, c_val)

        self.ed_campus_account = QLineEdit(w_cf)
        self.ed_campus_account.setMinimumHeight(38)
        self.ed_campus_account.setPlaceholderText("输入学号（仅本地保存）")

        w_cpwd = QWidget(w_cf)
        l_cpwd = QHBoxLayout(w_cpwd)
        l_cpwd.setContentsMargins(0, 0, 0, 0)
        l_cpwd.setSpacing(8)
        self.ed_campus_password = QLineEdit(w_cpwd)
        self.ed_campus_password.setMinimumHeight(38)
        self.ed_campus_password.setEchoMode(QLineEdit.EchoMode.Password)
        self.ed_campus_password.setPlaceholderText("本地保存在 pet_config.json")
        self.btn_toggle_campus_pwd = QPushButton("", w_cpwd)
        self.btn_toggle_campus_pwd.setProperty("class", "SoftBtn")
        self.btn_toggle_campus_pwd.setFixedSize(38, 38)
        self.btn_toggle_campus_pwd.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_toggle_campus_pwd.clicked.connect(self._toggle_campus_pwd_visibility)
        l_cpwd.addWidget(self.ed_campus_password, 1)
        l_cpwd.addWidget(self.btn_toggle_campus_pwd)

        self.ed_campus_url = QLineEdit(w_cf)
        self.ed_campus_url.setMinimumHeight(38)
        self.ed_campus_url.setPlaceholderText(DEFAULT_PORTAL_URL)

        cg.addWidget(self._make_field_col("校园网 Wi-Fi 名称", self.ed_campus_ssid, parent=w_cf), 0, 0)
        cg.addWidget(self._make_field_col("网络出口运营商", self.cmb_campus_carrier, parent=w_cf), 0, 1)
        cg.addWidget(self._make_field_col("校园网账号 / 学号", self.ed_campus_account, parent=w_cf), 1, 0)
        cg.addWidget(self._make_field_col("校园网密码", w_cpwd, parent=w_cf), 1, 1)
        cg.addWidget(self._make_field_col("认证登录网址", self.ed_campus_url, parent=w_cf), 2, 0, 1, 2)
        grp_campus.add_row(w_cf)

        w_ct, l_ct = self._make_row_widget(pad_v=12)
        l_ct.setSpacing(12)
        self.sw_campus_auto = self._make_chip(
            "开盖唤醒 / 网卡就绪自动重连",
            "监听系统休眠唤醒、开盖、锁屏解锁及 Windows 网卡 DHCP 就绪事件，自动静默完成 SNNU 校园网认证",
            parent=w_ct,
        )
        self.btn_test_campus = QPushButton("立即测试连接校园网", w_ct)
        self.btn_test_campus.setProperty("class", "PrimaryBtn")
        self.btn_test_campus.setMinimumHeight(40)
        self.btn_test_campus.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_test_campus.clicked.connect(self._test_campus_connect)
        l_ct.addWidget(self.sw_campus_auto, 1)
        l_ct.addWidget(self.btn_test_campus)
        grp_campus.add_row(w_ct)

        w_cs, l_cs = self._make_row_widget(pad_v=10)
        self.lbl_campus_status = QLabel("支持直接对真白说「连接校园网」或在右键星环浮盘一键触发。", w_cs)
        self.lbl_campus_status.setProperty("class", "Muted")
        self.lbl_campus_status.setWordWrap(True)
        l_cs.addWidget(self.lbl_campus_status)
        grp_campus.add_row(w_cs)

        lay.addWidget(grp_campus)
        lay.addStretch(1)
        return sub

    def _build_skills_sub_aliases(self) -> QWidget:
        sub = QWidget()
        lay = QVBoxLayout(sub)
        lay.setContentsMargins(0, 4, 0, 0)
        lay.setSpacing(14)

        grp_ext = self._make_inset_group()
        self._card_aliases = grp_ext

        w_apps, l_apps = self._make_row_widget(pad_v=14)
        col_apps = QVBoxLayout()
        col_apps.setSpacing(8)
        lbl_a = self._reg_bold(QLabel("自定义软件别名（每行格式：别名 = 路径或命令）", w_apps), 11.4)
        self.ed_custom_apps = QTextEdit(w_apps)
        self.ed_custom_apps.setFixedHeight(124)
        self.ed_custom_apps.setPlaceholderText(
            "示例：反重力 = C:\\Users\\123\\Desktop\\Agent\\Antigravity.lnk（每行一条别名映射）"
        )
        col_apps.addWidget(lbl_a)
        col_apps.addWidget(self.ed_custom_apps)
        l_apps.addLayout(col_apps)
        grp_ext.add_row(w_apps)

        w_dirs, l_dirs = self._make_row_widget(pad_v=14)
        col_dirs = QVBoxLayout()
        col_dirs.setSpacing(8)
        dh = QHBoxLayout()
        lbl_d = self._reg_bold(QLabel("额外搜索白名单目录", w_dirs), 11.4)
        hb_d = HintBadge("默认已包含桌面、文档与下载目录，这里可补充自定义文件夹供搜索文件技能查找", get_theme(self._theme_name), w_dirs)
        self._hints.append(hb_d)
        self.btn_add_dir = QPushButton(" 添加目录", w_dirs)
        self.btn_add_dir.setProperty("class", "SoftBtn")
        self.btn_add_dir.setMinimumHeight(36)
        self.btn_add_dir.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_add_dir.clicked.connect(self._browse_extra_dir)
        dh.addWidget(lbl_d)
        dh.addWidget(hb_d)
        dh.addStretch(1)
        dh.addWidget(self.btn_add_dir)
        col_dirs.addLayout(dh)
        self.ed_extra_dirs = QTextEdit(w_dirs)
        self.ed_extra_dirs.setFixedHeight(106)
        self.ed_extra_dirs.setPlaceholderText("每行一个文件夹绝对路径")
        col_dirs.addWidget(self.ed_extra_dirs)
        l_dirs.addLayout(col_dirs)
        grp_ext.add_row(w_dirs)

        lay.addWidget(grp_ext)
        lay.addStretch(1)
        return sub

    def _build_skills_sub_matrix(self) -> QWidget:
        sub = QWidget()
        lay = QVBoxLayout(sub)
        lay.setContentsMargins(0, 4, 0, 0)
        lay.setSpacing(14)
        self._card_skills_grid = sub

        by_cat: dict[str, list] = {}
        for sk in REGISTRY.values():
            by_cat.setdefault(sk.category, []).append(sk)

        for cat_name, items in by_cat.items():
            self._add_group_title(lay, f"{cat_name}  ({len(items)})")
            card = self._make_card(sub)
            cg = QGridLayout(card)
            cg.setContentsMargins(16, 14, 16, 14)
            cg.setHorizontalSpacing(14)
            cg.setVerticalSpacing(11)
            cg.setColumnStretch(0, 1)
            cg.setColumnStretch(1, 1)
            for idx, sk in enumerate(items):
                cn = _SKILL_CN_NAMES.get(sk.name, sk.name)
                chip = self._make_chip(
                    cn,
                    tooltip=f"[{sk.name}] {sk.description}",
                    badge="需确认" if sk.dangerous else "",
                    sub_text=sk.name if cn != sk.name else "",
                    parent=card,
                )
                self._skill_switches[sk.name] = chip
                cg.addWidget(chip, idx // 2, idx % 2)
            if len(items) == 1:
                spacer = QWidget(card)
                spacer.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
                cg.addWidget(spacer, 0, 1)
            lay.addWidget(card)

        lay.addStretch(1)
        return sub

    # ================================================================
    # Tab 5: 效率与数据 v6（142px 双卡入口 + 58px 舒展偏好行 + 本地数据管理）
    # ================================================================
    def _build_notes_tab(self) -> QScrollArea:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(30, 24, 30, 24)
        lay.setSpacing(16)

        hdr = QVBoxLayout()
        hdr.setSpacing(4)
        t_lbl = QLabel("效率与数据", page)
        t_lbl.setProperty("class", "PageTitle")
        s_lbl = QLabel("日常记事与专注计时请直接使用独立悬浮窗口，这里专注管理提醒偏好与本地数据。", page)
        s_lbl.setProperty("class", "Muted")
        hdr.addWidget(t_lbl)
        hdr.addWidget(s_lbl)
        lay.addLayout(hdr)

        self._card_bento = QWidget(page)
        bento_row = QHBoxLayout(self._card_bento)
        bento_row.setContentsMargins(0, 0, 0, 0)
        bento_row.setSpacing(14)

        c_notes = self._make_card(self._card_bento)
        c_notes.setMinimumHeight(144)
        nl = QVBoxLayout(c_notes)
        nl.setContentsMargins(20, 18, 20, 18)
        nl.setSpacing(8)
        bar_n = QFrame(c_notes)
        bar_n.setFixedSize(26, 4)
        bar_n.setStyleSheet("background-color: #E89242; border-radius: 2px;")
        lbl_nt = self._reg_bold(QLabel("日历与便签", c_notes), 12.6)
        self.lbl_next_reminder = QLabel("当前记事本轻松清空~", c_notes)
        self.lbl_next_reminder.setProperty("class", "Muted")
        self.lbl_next_reminder.setWordWrap(True)
        nl.addWidget(bar_n)
        nl.addWidget(lbl_nt)
        nl.addWidget(self.lbl_next_reminder)
        nl.addStretch(1)
        n_btns = QHBoxLayout()
        n_btns.setSpacing(10)
        self.btn_open_notes_win = QPushButton(" 打开记事窗口 ↗", c_notes)
        self.btn_open_notes_win.setProperty("class", "PrimaryBtn")
        self.btn_open_notes_win.setMinimumHeight(36)
        self.btn_open_notes_win.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_open_notes_win.clicked.connect(self._trigger_open_notes_window)
        n_btns.addWidget(self.btn_open_notes_win)
        n_btns.addStretch(1)
        nl.addLayout(n_btns)

        c_timer = self._make_card(self._card_bento)
        c_timer.setMinimumHeight(144)
        tl = QVBoxLayout(c_timer)
        tl.setContentsMargins(20, 18, 20, 18)
        tl.setSpacing(8)
        bar_t = QFrame(c_timer)
        bar_t.setFixedSize(26, 4)
        bar_t.setStyleSheet("background-color: #2E9E76; border-radius: 2px;")
        lbl_tt = self._reg_bold(QLabel("专注计时浮窗", c_timer), 12.6)
        self.lbl_timer_summary = QLabel("当前无运行中倒计时 · 支持多并发番茄钟", c_timer)
        self.lbl_timer_summary.setProperty("class", "Muted")
        self.lbl_timer_summary.setWordWrap(True)
        tl.addWidget(bar_t)
        tl.addWidget(lbl_tt)
        tl.addWidget(self.lbl_timer_summary)
        tl.addStretch(1)
        t_btns = QHBoxLayout()
        t_btns.setSpacing(9)
        self.btn_open_timer_win = QPushButton("打开计时浮窗 ↗", c_timer)
        self.btn_open_timer_win.setProperty("class", "SoftBtn")
        self.btn_open_timer_win.setMinimumHeight(36)
        self.btn_open_timer_win.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_open_timer_win.clicked.connect(self._trigger_open_timer_window)

        self.btn_quick_25m = QPushButton("+25m 番茄", c_timer)
        self.btn_quick_25m.setProperty("class", "ChipBtn")
        self.btn_quick_25m.setMinimumHeight(36)
        self.btn_quick_25m.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_quick_25m.clicked.connect(lambda: self._quick_start_timer(1500, "番茄钟"))

        self.btn_cancel_timers = QPushButton("取消全部", c_timer)
        self.btn_cancel_timers.setProperty("class", "ChipBtn")
        self.btn_cancel_timers.setMinimumHeight(36)
        self.btn_cancel_timers.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_cancel_timers.clicked.connect(self._cancel_all_timers)
        self.btn_cancel_timers.setVisible(False)

        t_btns.addWidget(self.btn_open_timer_win)
        t_btns.addWidget(self.btn_quick_25m)
        t_btns.addWidget(self.btn_cancel_timers)
        t_btns.addStretch(1)
        tl.addLayout(t_btns)

        bento_row.addWidget(c_notes, 1)
        bento_row.addWidget(c_timer, 1)
        lay.addWidget(self._card_bento)

        self._add_group_title(lay, "提醒与列表偏好")
        grp_pref = self._make_inset_group()
        self._card_note_prefs = grp_pref

        self.seg_notes_order = SegmentedControl(
            [("最新在前", True), ("最早在前", False)],
            True,
            font_key=self._font_key,
            scale_key=self._scale_key,
            parent=self,
        )
        self._segments.append(self.seg_notes_order)
        self._add_control_row(grp_pref, "待办默认排序", self.seg_notes_order, label_w=172)

        self.cmb_todo_remind = SegmentedControl(
            [("仅按单条", 0), ("30 分钟", 30), ("60 分钟", 60), ("120 分钟", 120)],
            0,
            font_key=self._font_key,
            scale_key=self._scale_key,
            parent=self,
        )
        self._segments.append(self.cmb_todo_remind)
        self._add_control_row(
            grp_pref,
            "未完成汇总提醒",
            self.cmb_todo_remind,
            tooltip="开启后真白会按设定间隔温和汇总提示当前仍未完成的待办数量",
            label_w=172,
        )

        w_cd, l_cd = self._make_row_widget(pad_v=12)
        lbl_cd = self._reg_bold(QLabel("已完成事项维护", w_cd), 11.4)
        self.btn_clear_done = QPushButton("清理已完成待办", w_cd)
        self.btn_clear_done.setProperty("class", "SoftBtn")
        self.btn_clear_done.setMinimumHeight(36)
        self.btn_clear_done.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_clear_done.clicked.connect(self._clear_done_notes)
        l_cd.addWidget(lbl_cd)
        l_cd.addStretch(1)
        l_cd.addWidget(self.btn_clear_done)
        grp_pref.add_row(w_cd)
        lay.addWidget(grp_pref)

        self._add_group_title(lay, "本地数据与缓存")
        grp_data = self._make_inset_group()
        self._card_local_data = grp_data

        w_df = QWidget(page)
        dfl = QVBoxLayout(w_df)
        dfl.setContentsMargins(20, 16, 20, 16)
        dfl.setSpacing(10)
        lbl_dt = self._reg_bold(QLabel("配置、待办与聊天记录均仅保存在本机目录", w_df), 11.4)
        self._lbl_data_path = QLabel(str(CONFIG.parent), w_df)
        self._lbl_data_path.setProperty("class", "Muted")
        self._lbl_data_path.setWordWrap(True)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(10)
        self.btn_open_dir = QPushButton(" 打开数据目录", w_df)
        self.btn_open_dir.setProperty("class", "SoftBtn")
        self.btn_open_dir.setMinimumHeight(36)
        self.btn_open_dir.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_open_dir.clicked.connect(lambda: os.startfile(str(CONFIG.parent)))

        self.btn_clear_cache_data = QPushButton("清空语音缓存", w_df)
        self.btn_clear_cache_data.setProperty("class", "SoftBtn")
        self.btn_clear_cache_data.setMinimumHeight(36)
        self.btn_clear_cache_data.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_clear_cache_data.clicked.connect(self._clear_tts_cache)

        self.btn_clear_mem_data = QPushButton("清空对话记忆", w_df)
        self.btn_clear_mem_data.setObjectName("DangerSoftBtn")
        self.btn_clear_mem_data.setMinimumHeight(36)
        self.btn_clear_mem_data.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_clear_mem_data.clicked.connect(self._clear_agent_memory)

        btn_row.addWidget(self.btn_open_dir)
        btn_row.addWidget(self.btn_clear_cache_data)
        btn_row.addWidget(self.btn_clear_mem_data)
        btn_row.addStretch(1)

        dfl.addWidget(lbl_dt)
        dfl.addWidget(self._lbl_data_path)
        dfl.addLayout(btn_row)
        grp_data.add_row(w_df)
        lay.addWidget(grp_data)

        lay.addStretch(1)
        return self._wrap_scroll(page)

    # ================================================================
    # 数据加载、主题与字体热切、测速与保存
    # ================================================================
    def _load_values(self):
        c = self.config
        self._font_key = normalize_ui_font_key(str(c.get("ui_font", "noto_sans") or "noto_sans"))
        self._scale_key = normalize_ui_font_scale(str(c.get("ui_font_scale", "normal") or "normal"))
        self.seg_ui_font.setValue(self._font_key)
        self.seg_ui_font_scale.setValue(self._scale_key)

        sc_pct = int(round(float(c.get("scale", 1.0)) * 100))
        self.sld_scale.setValue(sc_pct)
        self.lbl_scale_val.setText(f"{sc_pct}%")
        op_pct = int(round(float(c.get("opacity", 1.0)) * 100))
        self.sld_opacity.setValue(op_pct)
        self.lbl_opacity_val.setText(f"{op_pct}%")

        fps = int(c.get("fps", 24) or 24)
        self.seg_fps.setValue(fps if fps in (24, 16, 12) else 24)

        self.sw_top.setChecked(bool(c.get("always_on_top", True)))
        self.sw_lock.setChecked(bool(c.get("lock_position", False)))
        self.sw_greeting.setChecked(bool(c.get("startup_greeting", True)))
        self.sw_autostart.setChecked(_is_windows_autostart_enabled())

        self.sw_wander.setChecked(bool(c.get("auto_wander", True)))
        self.sw_context_sensing.setChecked(bool(c.get("context_sensing", True)))
        self.sw_state_bubble.setChecked(bool(c.get("state_change_bubble", True)))
        amb = str(c.get("ambient_level", "medium") or "medium")
        self.seg_ambient.setValue(amb if amb in ("off", "low", "medium", "high") else "medium")

        sleep_mins = int(round(int(c.get("idle_to_sleep_seconds", 180)) / 60))
        self.sld_sleep.setValue(max(0, min(30, sleep_mins)))
        self.sld_break.setValue(max(0, min(120, int(c.get("break_minutes", 45)))))

        prov = str(c.get("llm_provider", "ollama") or "ollama").lower()
        self.seg_provider.setValue(prov if prov in ("ollama", "api", "offline") else "ollama")
        self._select_provider(self.seg_provider.value())

        self.ed_ollama_host.setText(str(c.get("ollama_host", "http://127.0.0.1:11434")))
        self.ed_api_url.setText(str(c.get("llm_base_url", "")))
        self.ed_api_key.setText(str(c.get("llm_api_key", "")))
        cur_model = str(c.get("llm_model", "qwen2.5:3b") or "qwen2.5:3b")
        if self.cmb_model.findText(cur_model) < 0:
            self.cmb_model.addItem(cur_model)
        self.cmb_model.setCurrentText(cur_model)

        self.sw_think.setChecked(bool(c.get("llm_think", False)))
        self.sld_temp.setValue(max(0, min(10, int(round(float(c.get("llm_temperature", 0.3)) * 10)))))
        self.sld_mem.setValue(max(4, min(30, int(c.get("memory_turns", 12) or 12))))

        pet_name = str(c.get("pet_name", "真白") or "真白")
        self.ed_pet_name.setText(pet_name)
        self.lbl_sidebar_name.setText(pet_name)

        p_key = str(c.get("persona_preset", "cute") or "cute")
        self.seg_persona.setValue(p_key if p_key in ("cute", "geek", "tsundere", "study", "custom") else "cute")
        self.ed_custom_persona.setPlainText(str(c.get("custom_persona", "")))
        self._on_persona_changed()

        hk = str(c.get("global_hotkey", "Alt+Space") or "Alt+Space")
        idx_hk = self.cmb_hotkey.findData(hk)
        self.cmb_hotkey.setCurrentIndex(idx_hk if idx_hk >= 0 else 0)
        self.sw_shell.setChecked(bool(c.get("allow_shell_skill", True)))

        b_key = str(c.get("preferred_browser", "system") or "system").lower()
        idx_br = self.cmb_browser.findData(b_key)
        self.cmb_browser.setCurrentIndex(idx_br if idx_br >= 0 else 0)
        self.ed_custom_browser.setText(str(c.get("custom_browser_path", "") or ""))
        self._on_browser_changed()

        se_key = str(c.get("default_search_engine", "bing") or "bing").lower()
        idx_se = self.cmb_search_engine.findData(se_key)
        self.cmb_search_engine.setCurrentIndex(idx_se if idx_se >= 0 else 0)

        self.ed_campus_ssid.setText(str(c.get("campus_ssid", "SNNU") or "SNNU"))
        self.ed_campus_url.setText(str(c.get("campus_portal_url", DEFAULT_PORTAL_URL) or DEFAULT_PORTAL_URL))
        self.ed_campus_account.setText(str(c.get("campus_account", "") or ""))
        self.ed_campus_password.setText(str(c.get("campus_password", "") or ""))
        c_carrier = str(c.get("campus_carrier", "unicom") or "")
        idx_cc = self.cmb_campus_carrier.findData(c_carrier)
        self.cmb_campus_carrier.setCurrentIndex(idx_cc if idx_cc >= 0 else 0)
        self.sw_campus_auto.setChecked(bool(c.get("campus_auto_reconnect", True)))

        disabled = set(c.get("disabled_skills", []) or [])
        for name, sw in self._skill_switches.items():
            sw.setChecked(name not in disabled)

        apps = c.get("custom_apps", {}) or {}
        if isinstance(apps, dict):
            self.ed_custom_apps.setPlainText("\n".join(f"{k} = {v}" for k, v in apps.items()))
        dirs = c.get("extra_search_dirs", []) or []
        if isinstance(dirs, list):
            self.ed_extra_dirs.setPlainText("\n".join(str(x) for x in dirs))

        self.seg_notes_order.setValue(bool(c.get("notes_sort_desc", True)))
        todo_mins = int(c.get("todo_remind_minutes", 0) or 0)
        idx_tr = self.cmb_todo_remind.findData(todo_mins)
        self.cmb_todo_remind.setCurrentIndex(idx_tr if idx_tr >= 0 else 0)

        self.sw_tts_enabled.setChecked(bool(c.get("tts_enabled", False)))
        tprov = str(c.get("tts_provider", "gpt_sovits") or "gpt_sovits").lower()
        if tprov not in ("gpt_sovits", "gemini", "openai"):
            tprov = "gpt_sovits"
        self.seg_tts_provider.setValue(tprov)
        self._select_tts_provider(tprov)
        self.seg_tts_lang.setValue(normalize_tts_language(str(c.get("tts_language", "zh") or "zh")))
        self.sw_tts_translate.setChecked(bool(c.get("tts_auto_translate", True)))
        self.sw_tts_bilingual.setChecked(bool(c.get("tts_bilingual_text", True)))
        self.sld_tts_vol.setValue(max(0, min(100, int(c.get("tts_volume", 85) if c.get("tts_volume") is not None else 85))))
        self.sld_tts_speed.setValue(max(70, min(140, int(round(float(c.get("tts_speed", 1.0) or 1.0) * 100)))))
        self.sw_tts_reply.setChecked(bool(c.get("tts_auto_speak_reply", True)))
        self.sw_tts_reminder.setChecked(bool(c.get("tts_auto_speak_reminder", True)))
        self.sw_tts_bubble.setChecked(bool(c.get("tts_auto_speak_bubble", False)))
        self.sw_tts_emotion.setChecked(bool(c.get("tts_emotion_mapping", True)))
        emo_st = str(c.get("tts_emotion_style", "balanced") or "balanced").lower()
        self.seg_tts_emo_style.setValue(emo_st if emo_st in ("balanced", "expressive", "neutral_only") else "balanced")
        self.sw_tts_cache.setChecked(bool(c.get("tts_cache_enabled", True)))

        self.ed_gsv_url.setText(str(c.get("tts_gsv_url", "http://127.0.0.1:9880") or "http://127.0.0.1:9880"))
        self.ed_gsv_root.setText(str(c.get("tts_gsv_root", "") or ""))
        self.ed_gsv_gpt.setText(str(c.get("tts_gsv_gpt_weights", "") or ""))
        self.ed_gsv_sovits.setText(str(c.get("tts_gsv_sovits_weights", "") or ""))
        sm = int(c.get("tts_gsv_streaming_mode", 1) if c.get("tts_gsv_streaming_mode") is not None else 1)
        self.seg_gsv_stream.setValue(sm if sm in (0, 1, 2) else 1)
        self.sw_gsv_autostart.setChecked(bool(c.get("tts_gsv_auto_start", False)))
        self.sw_gsv_on_demand.setChecked(bool(c.get("tts_gsv_on_demand_wake", False)))
        idle_m = int(c.get("tts_gsv_idle_unload_minutes") if c.get("tts_gsv_idle_unload_minutes") is not None else 30)
        valid_idle = {v for _, v in _GSV_IDLE_CLEAN}
        self.seg_gsv_idle_unload.setValue(idle_m if idle_m in valid_idle else 30)
        mem_g = int(c.get("tts_gsv_mem_guard_percent") if c.get("tts_gsv_mem_guard_percent") is not None else 95)
        valid_mem = {v for _, v in _GSV_MEM_CLEAN}
        self.seg_gsv_mem_guard.setValue(mem_g if mem_g in valid_mem else 95)

        self.ed_gem_key.setText(str(c.get("tts_gemini_api_key", "") or ""))
        self.cmb_gem_model.setCurrentText(str(c.get("tts_gemini_model", "gemini-2.5-flash-preview-tts") or "gemini-2.5-flash-preview-tts"))
        gv = str(c.get("tts_gemini_voice", "Aoede") or "Aoede")
        idx_gv = self.cmb_gem_voice.findData(gv)
        self.cmb_gem_voice.setCurrentIndex(idx_gv if idx_gv >= 0 else 0)
        self.ed_gem_url.setText(str(c.get("tts_gemini_base_url", "https://generativelanguage.googleapis.com") or "https://generativelanguage.googleapis.com"))

        self.ed_oai_tts_url.setText(str(c.get("tts_openai_base_url", "") or ""))
        self.ed_oai_tts_key.setText(str(c.get("tts_openai_api_key", "") or ""))
        self.ed_oai_tts_model.setText(str(c.get("tts_openai_model", "tts-1") or "tts-1"))
        self.ed_oai_tts_voice.setText(str(c.get("tts_openai_voice", "nova") or "nova"))

        self._refresh_tts_cache_label()
        self._refresh_gsv_mem_label()
        self._refresh_tts_pill_state()
        self._refresh_notes_ui()
        self._refresh_timers_ui()

    def _select_theme(self, key: str):
        self._theme_name = key
        self._apply_theme(key)
        if callable(self._on_live_preview):
            self._on_live_preview({"theme": key})

    def _select_ui_font(self, font_key: str):
        self._font_key = normalize_ui_font_key(font_key)
        if hasattr(self, "seg_ui_font") and self.seg_ui_font.value() != self._font_key:
            self.seg_ui_font.setValue(self._font_key)
        self._apply_theme(self._theme_name)
        if callable(self._on_live_preview):
            self._on_live_preview({"ui_font": self._font_key, "ui_font_scale": self._scale_key})

    def _select_ui_font_scale(self, scale_key: str):
        self._scale_key = normalize_ui_font_scale(scale_key)
        if hasattr(self, "seg_ui_font_scale") and self.seg_ui_font_scale.value() != self._scale_key:
            self.seg_ui_font_scale.setValue(self._scale_key)
        self._apply_theme(self._theme_name)
        if callable(self._on_live_preview):
            self._on_live_preview({"ui_font": self._font_key, "ui_font_scale": self._scale_key})

    def _apply_theme(self, key: str):
        t = get_theme(key)
        fk = self._font_key
        sk = self._scale_key
        fam = resolve_ui_font_family(fk)
        fac = ui_font_scale_factor(sk)
        base_w = 500 if "Noto" in fam else 400

        pal = self.palette()
        pal.setColor(QPalette.ColorRole.Window, QColor(t["bg"]))
        pal.setColor(QPalette.ColorRole.Base, QColor(t["card"]))
        pal.setColor(QPalette.ColorRole.AlternateBase, QColor(t["card_alt"]))
        pal.setColor(QPalette.ColorRole.WindowText, QColor(t["text"]))
        pal.setColor(QPalette.ColorRole.Text, QColor(t["text"]))
        pal.setColor(QPalette.ColorRole.ButtonText, QColor(t["text"]))
        self.setPalette(pal)
        self.setAutoFillBackground(True)

        dark_sb = QColor(t["sidebar"]).lightness() < 128
        sb_search_bg = "rgba(255, 255, 255, 0.10)" if dark_sb else t["card"]
        sb_search_bd = "rgba(255, 255, 255, 0.18)" if dark_sb else t["border"]
        sb_pill_bg = "rgba(255, 255, 255, 0.08)" if dark_sb else t["card"]
        sb_pill_bd = "rgba(255, 255, 255, 0.14)" if dark_sb else t["border"]
        sb_text = t.get("sidebar_text", t["text"])
        sb_muted = t.get("sidebar_muted", t["text_muted"])
        danger_bg = "#2A181B" if t.get("is_dark") else "#FEF2F2"
        danger_bd = "#7F1D1D" if t.get("is_dark") else "#FECACA"

        pt_search = round(10.6 * fac, 2)
        pt_danger = round(10.8 * fac, 2)
        pt_pill = round(10.2 * fac, 2)
        pt_name = round(18.5 * fac, 2)
        pt_en = round(9.0 * fac, 2)
        serif_fam = resolve_nameplate_serif_family()

        extra_qss = f"""
        QFrame#V3Card {{
            background-color: {t['card']};
            border: 1px solid {t['border']};
            border-radius: 13px;
        }}
        QFrame#SidebarStatusPill {{
            background-color: {sb_pill_bg};
            border: 1px solid {sb_pill_bd};
            border-radius: 14px;
        }}
        QLabel#SidebarNameplate {{
            color: {"#FFF6E8" if dark_sb else t['text']};
            font-family: "{serif_fam}", "{fam}";
            font-size: {pt_name}pt;
            font-weight: 600;
            background: transparent;
        }}
        QLabel#SidebarEnTag {{
            color: {"#A3B2DE" if dark_sb else t['text_muted']};
            font-family: "Segoe UI", "{fam}";
            font-size: {pt_en}pt;
            font-weight: 600;
            background: transparent;
        }}
        QLabel#SidebarStatusText {{
            color: {sb_text if dark_sb else t['text_muted']};
            font-family: "{fam}", "Microsoft YaHei UI";
            font-size: {pt_pill}pt;
            font-weight: {base_w};
            background: transparent;
        }}
        QLineEdit#SidebarSearch {{
            background-color: {sb_search_bg};
            color: {sb_text};
            border: 1px solid {sb_search_bd};
            border-radius: 10px;
            padding: 5px 12px;
            font-family: "{fam}", "Microsoft YaHei UI";
            font-size: {pt_search}pt;
            font-weight: {base_w};
        }}
        QLineEdit#SidebarSearch:focus {{
            border: 1.5px solid {t['accent']};
        }}
        QPushButton#DangerSoftBtn {{
            background-color: {danger_bg};
            color: {t['danger']};
            border: 1px solid {danger_bd};
            border-radius: 9px;
            padding: 7px 14px;
            font-family: "{fam}", "Microsoft YaHei UI";
            font-size: {pt_danger}pt;
            font-weight: {base_w};
        }}
        QPushButton#DangerSoftBtn:hover {{
            border-color: {t['danger']};
        }}
        """
        self.setStyleSheet(build_dialog_qss(t, font_key=fk, scale_key=sk) + extra_qss)

        # N1 铭牌宽字距设置（通过 QFont 施加 letterSpacing，不受 QSS 压扁）
        self.lbl_sidebar_name.setFont(
            make_ui_font(18.5, weight=QFont.Weight.DemiBold, ls=5.0, font_key=fk, scale_key=sk, family_override=serif_fam)
        )
        self.lbl_sidebar_en.setFont(
            make_ui_font(9.0, weight=QFont.Weight.DemiBold, ls=3.4, font_key=fk, scale_key=sk, family_override="Segoe UI")
        )
        self._lbl_data_path.setFont(QFont("Cascadia Mono", round(10.0 * fac, 2)))

        for lbl, base_pt in self._bold_labels:
            pt_l = round(base_pt * fac, 2)
            lbl.setFont(make_ui_font(base_pt, bold=True, ls=0.45, font_key=fk, scale_key=sk))
            lbl.setStyleSheet(f"color: {t['text']}; font-family: '{fam}'; font-size: {pt_l}pt; font-weight: 700; background: transparent;")

        for fl in self._field_labels:
            pt_f = round(10.4 * fac, 2)
            fl.setFont(make_ui_font(10.4, bold=True, ls=0.35, font_key=fk, scale_key=sk))
            fl.setStyleSheet(f"color: {t['text_muted']}; font-family: '{fam}'; font-size: {pt_f}pt; font-weight: 700; background: transparent;")

        for sa in self._scroll_areas:
            vp = sa.viewport()
            if vp is not None:
                vp.setPalette(pal)
                vp.setStyleSheet(f"QWidget#ScrollViewport {{ background-color: {t['bg']}; }}")
        _sync_win_titlebar_theme(self.winId(), bool(t.get("is_dark")))

        self._avatar_widget.set_colors(t["accent_soft"], t["accent"])
        sb_hover = t.get("sidebar_hover_bg", t["card_alt"])
        sb_active_bg = t.get("sidebar_active_bg", t["accent_soft"])
        sb_active_text = t.get("sidebar_active_text", t["accent"])
        pt_chat = round(10.8 * fac, 2)
        self.btn_open_chat.setIcon(make_icon("chat", sb_active_text, 15))
        self.btn_open_chat.setStyleSheet(
            f"QPushButton {{ text-align: center; padding: 6px 12px; border: 1px solid {sb_search_bd}; border-radius: 10px;"
            f" background-color: {sb_active_bg}; color: {sb_text}; font-family: '{fam}'; font-size: {pt_chat}pt; font-weight: 700; }}"
            f"QPushButton:hover {{ background-color: {sb_hover}; }}"
        )

        for sw in self._switches:
            sw.set_colors(t["accent"], t["switch_off"])
        for chip in self._chips:
            chip.apply_theme(t, font_key=fk, scale_key=sk)
        for hb in self._hints:
            hb.apply_theme(t)
        for grp in self._inset_groups:
            grp.apply_theme(t)
        for seg in self._segments:
            seg.apply_theme(t, font_key=fk, scale_key=sk)
        for card in self._action_cards:
            card.set_selected(card.state_val == self._selected_action, t, font_key=fk, scale_key=sk)
        for tk, card in self._theme_cards.items():
            card.set_selected(tk == key, t, font_key=fk, scale_key=sk)
        self._refresh_scale_presets()
        self._search_popover.apply_theme(t, font_key=fk, scale_key=sk)
        self._refresh_tts_pill_state()

        # 线性按钮图标同步
        self.btn_rand_anim.setIcon(make_icon("shuffle", t["accent"], 15))
        self.btn_idle_anim.setIcon(make_icon("home", t["text"], 15))
        self.btn_toggle_key.setIcon(make_icon("eye", t["text_muted"], 15))
        self.btn_toggle_campus_pwd.setIcon(make_icon("eye", t["text_muted"], 15))
        self.btn_probe.setIcon(make_icon("search", t["text"], 15))
        self.btn_clear_mem.setIcon(make_icon("trash", t["text_muted"], 15))
        self.btn_add_dir.setIcon(make_icon("folder", t["text"], 15))
        self.btn_browse_browser.setIcon(make_icon("folder", t["text"], 15))
        self.btn_open_dir.setIcon(make_icon("folder", t["text"], 15))
        self.btn_open_notes_win.setIcon(make_icon("calendar", "#FFFFFF", 15))
        self.btn_browse_gsv.setIcon(make_icon("folder", t["text"], 15))
        self.btn_toggle_gem_key.setIcon(make_icon("eye", t["text_muted"], 15))
        self.btn_gsv_start.setIcon(make_icon("play", "#FFFFFF", 14))
        self.btn_tts_test.setIcon(make_icon("search", t["text"], 15))
        self.btn_tts_sample.setIcon(make_icon("volume", "#FFFFFF", 15))
        self.btn_clear_tts_cache.setIcon(make_icon("trash", t["text_muted"], 15))
        for card, btn_aud, _tl, _sl in self._emo_ref_cards:
            card.setStyleSheet(
                f"QFrame#EmoRefCard {{ background: {t['card']}; border: 1px solid {t['border']}; border-radius: 12px; }}"
            )
            btn_aud.setIcon(make_icon("play", t["accent"], 13))

        cur_tab = self.stack.currentIndex() if hasattr(self, "stack") else 0
        for i, btn in enumerate(self._nav_buttons):
            btn.set_active(i == cur_tab, t, font_key=fk, scale_key=sk)

    def _refresh_scale_presets(self):
        t = get_theme(self._theme_name)
        pt = round(10.0 * ui_font_scale_factor(self._scale_key), 2)
        cur = self.sld_scale.value() if hasattr(self, "sld_scale") else 100
        for pct, pb in self._scale_presets:
            act = abs(cur - pct) <= 1
            if act:
                pb.setStyleSheet(
                    f"QPushButton {{ background-color: {t['accent_soft']}; color: {t['accent']};"
                    f" border: 1.2px solid {t['accent']}; border-radius: 8px; font-family: 'Segoe UI'; font-weight: 700; font-size: {pt}pt; }}"
                )
            else:
                pb.setStyleSheet(
                    f"QPushButton {{ background-color: {t['card_alt']}; color: {t['text_muted']};"
                    f" border: 1px solid {t['border']}; border-radius: 8px; font-family: 'Segoe UI'; font-weight: 500; font-size: {pt}pt; }}"
                    f"QPushButton:hover {{ border-color: {t['accent']}; color: {t['text']}; }}"
                )

    def _select_provider(self, pkey: str):
        self._provider = pkey if pkey in ("ollama", "api", "offline") else "ollama"
        is_ollama = self._provider == "ollama"
        is_api = self._provider == "api"
        self.ed_ollama_host.setEnabled(is_ollama)
        self.ed_api_url.setEnabled(is_api)
        self.ed_api_key.setEnabled(is_api)
        self.cmb_model.setEnabled(self._provider != "offline")
        self.btn_probe.setEnabled(self._provider != "offline")
        status_text = {"ollama": "本地 Ollama 模式", "api": "外接 API 模式", "offline": "纯离线规则模式"}.get(self._provider, "")
        self.lbl_sidebar_status.setText(status_text)
        dot_color = "#94A3B8" if self._provider == "offline" else "#34D399"
        self._status_dot.setStyleSheet(f"background-color: {dot_color}; border-radius: 3px;")

    def _on_scale_changed(self, val: int):
        self.lbl_scale_val.setText(f"{val}%")
        self._refresh_scale_presets()
        if callable(self._on_live_preview):
            self._on_live_preview({"scale": val / 100.0})

    def _on_opacity_changed(self, val: int):
        self.lbl_opacity_val.setText(f"{val}%")
        if callable(self._on_live_preview):
            self._on_live_preview({"opacity": val / 100.0})

    def _apply_api_preset(self, pdata: dict):
        self.seg_provider.setValue("api")
        self._select_provider("api")
        self.ed_api_url.setText(pdata["base_url"])
        self.cmb_model.setCurrentText(pdata["model"])
        self.lbl_probe_result.setText(f"已填入 {pdata['label']} 地址与模型，填写 API Key 后点「测试拉取」。")

    def _toggle_api_key_visibility(self):
        mode = QLineEdit.EchoMode.Normal if self.ed_api_key.echoMode() == QLineEdit.EchoMode.Password else QLineEdit.EchoMode.Password
        self.ed_api_key.setEchoMode(mode)

    def _toggle_campus_pwd_visibility(self):
        mode = QLineEdit.EchoMode.Normal if self.ed_campus_password.echoMode() == QLineEdit.EchoMode.Password else QLineEdit.EchoMode.Password
        self.ed_campus_password.setEchoMode(mode)

    def _test_campus_connect(self):
        if self._campus_worker is not None and self._campus_worker.isRunning():
            return
        self.btn_test_campus.setEnabled(False)
        self.lbl_campus_status.setText("正在检查 Wi-Fi 与校园网认证状态…")
        payload = {
            "campus_ssid": self.ed_campus_ssid.text().strip() or "SNNU",
            "campus_portal_url": self.ed_campus_url.text().strip() or DEFAULT_PORTAL_URL,
            "campus_account": self.ed_campus_account.text().strip(),
            "campus_password": self.ed_campus_password.text(),
            "campus_carrier": str(self.cmb_campus_carrier.currentData() or ""),
            "preferred_browser": str(self.cmb_browser.currentData() or "system"),
            "custom_browser_path": self.ed_custom_browser.text().strip(),
        }
        w = _CampusTestWorker(payload, parent=self)
        w.done.connect(self._on_campus_test_done)
        w.finished.connect(lambda: setattr(self, "_campus_worker", None))
        self._campus_worker = w
        w.start()

    def _on_campus_test_done(self, ok: bool, msg: str):
        self.btn_test_campus.setEnabled(True)
        self.lbl_campus_status.setText(("[成功] " if ok else "[提示] ") + msg)

    def _probe_llm(self):
        if self._probe_worker is not None and self._probe_worker.isRunning():
            return
        self.btn_probe.setEnabled(False)
        self.lbl_probe_result.setText("正在连接并拉取模型列表…")
        host_or_url = self.ed_ollama_host.text().strip() if self._provider == "ollama" else self.ed_api_url.text().strip()
        w = _ProbeWorker(
            self._provider,
            host_or_url,
            self.ed_api_key.text().strip(),
            self.cmb_model.currentText().strip(),
            parent=self,
        )
        w.done.connect(self._on_probe_done)
        w.finished.connect(lambda: setattr(self, "_probe_worker", None))
        self._probe_worker = w
        w.start()

    def _on_probe_done(self, ok: bool, msg: str, models: list):
        self.btn_probe.setEnabled(self._provider != "offline")
        prefix = "[成功] " if ok else "[失败] "
        self.lbl_probe_result.setText(prefix + msg)
        if models:
            cur = self.cmb_model.currentText().strip()
            self.cmb_model.clear()
            for m in models:
                self.cmb_model.addItem(m)
            if cur and cur in models:
                self.cmb_model.setCurrentText(cur)
            elif cur:
                self.cmb_model.insertItem(0, cur)
                self.cmb_model.setCurrentIndex(0)

    def _on_persona_changed(self):
        is_custom = self.seg_persona.value() == "custom"
        self.ed_custom_persona.setEnabled(is_custom)

    def _on_browser_changed(self):
        is_custom = self.cmb_browser.currentData() == "custom"
        self.ed_custom_browser.setEnabled(is_custom)
        self.btn_browse_browser.setEnabled(is_custom)
        self._row_custom_browser.setVisible(is_custom)

    def _browse_custom_browser(self):
        path, _ = QFileDialog.getOpenFileName(self, "选择浏览器可执行程序", "", "可执行文件 (*.exe);;所有文件 (*)")
        if path:
            self.ed_custom_browser.setText(path)

    def _clear_agent_memory(self):
        if self.agent is not None:
            self.agent.clear_history()
        self.lbl_footer_status.setText("已清空当前对话记忆。")

    def _browse_extra_dir(self):
        folder = QFileDialog.getExistingDirectory(self, "选择授权搜索文件夹")
        if folder:
            cur = [line.strip() for line in self.ed_extra_dirs.toPlainText().splitlines() if line.strip()]
            if folder not in cur:
                cur.append(folder)
                self.ed_extra_dirs.setPlainText("\n".join(cur))

    # ================================================================
    # Tab 3: 语音与播报交互逻辑
    # ================================================================
    def _select_tts_provider(self, provider: str):
        self._tts_provider = str(provider or "gpt_sovits").lower()
        self.panel_tts_gsv.setVisible(self._tts_provider == "gpt_sovits")
        self.panel_tts_gemini.setVisible(self._tts_provider == "gemini")
        self.panel_tts_openai.setVisible(self._tts_provider == "openai")
        self._refresh_tts_pill_state()

    def _browse_gsv_root(self):
        folder = QFileDialog.getExistingDirectory(self, "选择本地 GPT-SoVITS 目录")
        if folder:
            self.ed_gsv_root.setText(folder)

    def _toggle_gem_key_visibility(self):
        mode = QLineEdit.EchoMode.Normal if self.ed_gem_key.echoMode() == QLineEdit.EchoMode.Password else QLineEdit.EchoMode.Password
        self.ed_gem_key.setEchoMode(mode)

    def _collect_tts_dict(self) -> dict:
        return {
            "tts_enabled": self.sw_tts_enabled.isChecked(),
            "tts_provider": self._tts_provider,
            "tts_language": normalize_tts_language(str(self.seg_tts_lang.value() or "zh")),
            "tts_auto_translate": self.sw_tts_translate.isChecked(),
            "tts_bilingual_text": self.sw_tts_bilingual.isChecked(),
            "tts_volume": int(self.sld_tts_vol.value()),
            "tts_speed": round(self.sld_tts_speed.value() / 100.0, 2),
            "tts_auto_speak_reply": self.sw_tts_reply.isChecked(),
            "tts_auto_speak_reminder": self.sw_tts_reminder.isChecked(),
            "tts_auto_speak_bubble": self.sw_tts_bubble.isChecked(),
            "tts_emotion_mapping": self.sw_tts_emotion.isChecked(),
            "tts_emotion_style": str(self.seg_tts_emo_style.value() or "balanced"),
            "tts_cache_enabled": self.sw_tts_cache.isChecked(),
            "tts_gsv_url": self.ed_gsv_url.text().strip() or "http://127.0.0.1:9880",
            "tts_gsv_root": self.ed_gsv_root.text().strip(),
            "tts_gsv_gpt_weights": self.ed_gsv_gpt.text().strip(),
            "tts_gsv_sovits_weights": self.ed_gsv_sovits.text().strip(),
            "tts_gsv_streaming_mode": int(self.seg_gsv_stream.value() if self.seg_gsv_stream.value() is not None else 1),
            "tts_gsv_auto_start": self.sw_gsv_autostart.isChecked(),
            "tts_gsv_on_demand_wake": self.sw_gsv_on_demand.isChecked(),
            "tts_gsv_idle_unload_minutes": int(
                self.seg_gsv_idle_unload.value() if self.seg_gsv_idle_unload.value() is not None else 30
            ),
            "tts_gsv_mem_guard_percent": int(
                self.seg_gsv_mem_guard.value() if self.seg_gsv_mem_guard.value() is not None else 95
            ),
            "tts_gemini_api_key": self.ed_gem_key.text().strip(),
            "tts_gemini_model": self.cmb_gem_model.currentText().strip() or "gemini-2.5-flash-preview-tts",
            "tts_gemini_voice": str(self.cmb_gem_voice.currentData() or "Aoede"),
            "tts_gemini_base_url": self.ed_gem_url.text().strip() or "https://generativelanguage.googleapis.com",
            "tts_openai_base_url": self.ed_oai_tts_url.text().strip(),
            "tts_openai_api_key": self.ed_oai_tts_key.text().strip(),
            "tts_openai_model": self.ed_oai_tts_model.text().strip() or "tts-1",
            "tts_openai_voice": self.ed_oai_tts_voice.text().strip() or "nova",
        }

    def sync_tts_enabled(self, enabled: bool):
        if hasattr(self, "sw_tts_enabled"):
            self.sw_tts_enabled.setChecked(bool(enabled))
        self._refresh_tts_pill_state()

    def _run_gsv_action(self, action: str):
        if self._gsv_worker is not None and self._gsv_worker.isRunning():
            return
        self.btn_gsv_start.setEnabled(False)
        self.btn_gsv_stop.setEnabled(False)
        msg_ing = "正在后台启动本地 GPT-SoVITS（单次直载目标权重）…" if action == "start" else "正在停止本地服务…"
        self._refresh_tts_pill_state("正在启动服务…" if action == "start" else "正在停止服务…")
        self.lbl_footer_status.setText(msg_ing)
        w = _GSVActionWorker(self.tts, action, self._collect_tts_dict(), parent=self)
        w.done.connect(self._on_gsv_action_done)
        w.finished.connect(lambda: setattr(self, "_gsv_worker", None))
        self._gsv_worker = w
        w.start()

    def _on_gsv_action_done(self, ok: bool, msg: str):
        self.btn_gsv_start.setEnabled(True)
        self.btn_gsv_stop.setEnabled(True)
        self.lbl_footer_status.setText(("[就绪] " if ok else "[失败] ") + msg)
        self._refresh_gsv_mem_label()
        self._refresh_tts_pill_state()

    def _test_tts_connection(self):
        if self._tts_test_worker is not None and self._tts_test_worker.isRunning():
            return
        self.btn_tts_test.setEnabled(False)
        self._refresh_tts_pill_state("正在检测连接…")
        self.lbl_footer_status.setText("正在检测语音服务状态…")
        w = _TTSTestWorker(self.tts, self._collect_tts_dict(), parent=self)
        w.done.connect(self._on_tts_test_done)
        w.finished.connect(lambda: setattr(self, "_tts_test_worker", None))
        self._tts_test_worker = w
        w.start()

    def _on_tts_test_done(self, ok: bool, msg: str):
        self.btn_tts_test.setEnabled(True)
        self._refresh_tts_pill_state("连接正常" if ok else "服务未就绪", ok=ok)
        self.lbl_footer_status.setText(("[正常] " if ok else "[提示] ") + msg)

    def _play_tts_sample(self):
        draft = self._collect_tts_dict()
        draft["tts_enabled"] = True
        lang = draft["tts_language"]
        self.tts.apply_config(draft)
        sample = SAMPLE_SENTENCES.get(lang, SAMPLE_SENTENCES["zh"])
        self.tts.speak(sample, emotion="happy", force=True, lang=lang)
        lang_lbl = {"zh": "中文", "ja": "日本語", "en": "English"}.get(lang, lang)
        self._refresh_tts_pill_state(f"正在试听 ({lang_lbl})")
        self.lbl_footer_status.setText(f"正在以「{lang_lbl}」流式合成并播报真白试听句…")
        QTimer.singleShot(3500, self._refresh_tts_cache_label)

    def _audition_emotion_ref(self, emotion: str):
        self.tts.player.set_volume(int(self.sld_tts_vol.value()))
        ok = self.tts.preview_emotion_ref(emotion)
        msg = f"正在试听真白「{emotion}」原声参考音频…" if ok else f"未找到情绪「{emotion}」的参考音频文件。"
        self.lbl_footer_status.setText(msg)

    def _refresh_tts_cache_label(self):
        cnt, kb = self.tts.cache_stats()
        size_s = f"{kb / 1024:.1f} MB" if kb >= 1024 else f"{kb} KB"
        if hasattr(self, "lbl_tts_cache_info"):
            self.lbl_tts_cache_info.setText(f"短句本地缓存：{cnt} 条 · {size_s}（命中即 0.02s 秒播）")
        if hasattr(self, "btn_clear_cache_data"):
            self.btn_clear_cache_data.setText(f"清空语音缓存 ({size_s})")

    def _clear_tts_cache(self):
        n = self.tts.clear_cache()
        self._refresh_tts_cache_label()
        self.lbl_footer_status.setText(f"已清理 {n} 条本地语音缓存。")

    # ================================================================
    # Tab 5 实时刷新（效率与数据）
    # ================================================================
    def refresh_notes(self):
        self._refresh_notes_ui()

    def _refresh_notes_ui(self):
        if self.notes is None:
            return
        counts = self.notes.counts_summary()
        up_list = self.notes.upcoming_reminders(limit=1)
        if up_list:
            nxt = up_list[0]
            friendly, _ = format_friendly_remind(nxt.get("remind_at", ""), nxt.get("repeat", "once"))
            self.lbl_next_reminder.setText(f"当前 {counts['pending']} 条未完成 · 下次提醒：{nxt['content']}（{friendly}）")
        elif counts["pending"] > 0:
            desc = bool(self.seg_notes_order.value()) if hasattr(self, "seg_notes_order") else True
            pending = self.notes.list_notes(include_done=False, descending=desc)
            head = pending[0]["content"][:22] if pending else ""
            self.lbl_next_reminder.setText(f"当前 {counts['pending']} 条未完成 · {head}" if head else f"当前 {counts['pending']} 条未完成")
        else:
            self.lbl_next_reminder.setText("当前记事本轻松清空 · 随时点下方按钮速记")

        done_n = int(counts.get("done", 0) or 0)
        self.btn_clear_done.setText(f"清理已完成待办 ({done_n})" if done_n else "清理已完成待办")
        self.btn_clear_done.setEnabled(done_n > 0)

    def _clear_done_notes(self):
        if self.notes:
            self.notes.clear_done()
            self._refresh_notes_ui()
            self.lbl_footer_status.setText("已清理全部已完成待办。")

    def _quick_start_timer(self, secs: int, label: str):
        if self.timers is not None:
            self.timers.add_timer(secs, label=label)
            self._refresh_timers_ui()
            self.lbl_footer_status.setText(f"已启动 {label} 倒计时。")

    def _cancel_all_timers(self):
        if self.timers is not None:
            self.timers.cancel_timer(None)
            self._refresh_timers_ui()
            self.lbl_footer_status.setText("已取消全部运行中的倒计时。")

    def _refresh_timers_ui(self):
        if not hasattr(self, "lbl_timer_summary"):
            return
        if self.timers is None:
            return
        items = self.timers.list_timers()
        if not items:
            self.lbl_timer_summary.setText("当前无运行中倒计时 · 支持多并发番茄钟")
            self.btn_cancel_timers.setVisible(False)
            return
        first = items[0]
        m, s = divmod(int(first["left"]), 60)
        extra = f" 等 {len(items)} 项" if len(items) > 1 else ""
        self.lbl_timer_summary.setText(f"进行中：{first['label']} 剩余 {m:02d}:{s:02d}{extra}")
        self.btn_cancel_timers.setVisible(True)

    # ================================================================
    # 收集表单并保存
    # ================================================================
    def _collect_settings(self) -> dict:
        custom_apps: dict[str, str] = {}
        for line in self.ed_custom_apps.toPlainText().splitlines():
            s = line.strip()
            if not s or ("=" not in s and "：" not in s):
                continue
            sep = "=" if "=" in s else "："
            k, _, v = s.partition(sep)
            if k.strip() and v.strip():
                custom_apps[k.strip()] = v.strip()

        extra_dirs = [line.strip() for line in self.ed_extra_dirs.toPlainText().splitlines() if line.strip()]
        disabled_skills = [name for name, sw in self._skill_switches.items() if not sw.isChecked()]

        return {
            "theme": self._theme_name,
            "ui_font": self._font_key,
            "ui_font_scale": self._scale_key,
            "scale": round(self.sld_scale.value() / 100.0, 2),
            "opacity": round(self.sld_opacity.value() / 100.0, 2),
            "fps": int(self.seg_fps.value() or 24),
            "always_on_top": self.sw_top.isChecked(),
            "lock_position": self.sw_lock.isChecked(),
            "startup_greeting": self.sw_greeting.isChecked(),
            "auto_wander": self.sw_wander.isChecked(),
            "context_sensing": self.sw_context_sensing.isChecked(),
            "state_change_bubble": self.sw_state_bubble.isChecked(),
            "ambient_level": str(self.seg_ambient.value() or "medium"),
            "idle_to_sleep_seconds": int(self.sld_sleep.value()) * 60,
            "break_minutes": int(self.sld_break.value()),
            "notes_sort_desc": bool(self.seg_notes_order.value()),
            "todo_remind_minutes": int(self.cmb_todo_remind.currentData() or 0),
            "llm_provider": self._provider,
            "ollama_host": self.ed_ollama_host.text().strip() or "http://127.0.0.1:11434",
            "llm_base_url": self.ed_api_url.text().strip(),
            "llm_api_key": self.ed_api_key.text().strip(),
            "llm_model": self.cmb_model.currentText().strip() or "qwen2.5:3b",
            "llm_think": self.sw_think.isChecked(),
            "llm_temperature": round(self.sld_temp.value() / 10.0, 2),
            "memory_turns": int(self.sld_mem.value()),
            "pet_name": self.ed_pet_name.text().strip() or "真白",
            "persona_preset": str(self.seg_persona.value() or "cute"),
            "custom_persona": self.ed_custom_persona.toPlainText().strip(),
            "global_hotkey": str(self.cmb_hotkey.currentData() or "Alt+Space"),
            "allow_shell_skill": self.sw_shell.isChecked(),
            "preferred_browser": str(self.cmb_browser.currentData() or "system"),
            "custom_browser_path": self.ed_custom_browser.text().strip(),
            "default_search_engine": str(self.cmb_search_engine.currentData() or "bing"),
            "campus_ssid": self.ed_campus_ssid.text().strip() or "SNNU",
            "campus_portal_url": self.ed_campus_url.text().strip() or DEFAULT_PORTAL_URL,
            "campus_account": self.ed_campus_account.text().strip(),
            "campus_password": self.ed_campus_password.text(),
            "campus_carrier": str(self.cmb_campus_carrier.currentData() or ""),
            "campus_auto_reconnect": self.sw_campus_auto.isChecked(),
            "disabled_skills": disabled_skills,
            "custom_apps": custom_apps,
            "extra_search_dirs": extra_dirs,
            **self._collect_tts_dict(),
        }

    def _on_save_clicked(self):
        new_data = self._collect_settings()
        self.config.update(new_data)
        self.config.save()
        _set_windows_autostart(self.sw_autostart.isChecked())
        self._saved_committed = True
        self.lbl_footer_status.setText("设置已保存并生效。")
        if callable(self._on_applied):
            self._on_applied()
        else:
            bus.emit(EVENT_CONFIG_CHANGED)
        self.accept()

    def reject(self):
        if not self._saved_committed and callable(self._on_live_preview):
            self._on_live_preview(
                {
                    "theme": self._initial_snapshot.get("theme", "snow_blue"),
                    "ui_font": self._initial_snapshot.get("ui_font", "noto_sans"),
                    "ui_font_scale": self._initial_snapshot.get("ui_font_scale", "normal"),
                    "scale": self._initial_snapshot.get("scale", 1.0),
                    "opacity": self._initial_snapshot.get("opacity", 1.0),
                }
            )
        if not self._saved_committed and not self._owns_tts:
            self.tts.apply_config(self.config)
        super().reject()

    def closeEvent(self, event):
        if hasattr(self, "_notes_bus_handler"):
            bus.off(EVENT_NOTES_UPDATED, self._notes_bus_handler)
        if self._timer_refresh.isActive():
            self._timer_refresh.stop()
        if self._probe_worker is not None and self._probe_worker.isRunning():
            self._probe_worker.wait(500)
        if self._campus_worker is not None and self._campus_worker.isRunning():
            self._campus_worker.wait(500)
        if self._tts_test_worker is not None and self._tts_test_worker.isRunning():
            self._tts_test_worker.wait(500)
        if self._gsv_worker is not None and self._gsv_worker.isRunning():
            self._gsv_worker.wait(500)
        if self._owns_tts:
            self.tts.shutdown()
        super().closeEvent(event)
