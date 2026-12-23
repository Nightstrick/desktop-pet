"""极简高效偏好设置中心（Linear + macOS Sequoia + Raycast 风格）：极速缩略图、线性图标、分段控件与内嵌分组列表。"""
import copy
import datetime
import os
from pathlib import Path
import sys
from typing import Callable, Optional

from PySide6.QtCore import Qt, QThread, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPalette
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSlider,
    QStackedWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from pet.agent.agent import PERSONA_PRESETS
from pet.agent.llm import API_PRESETS, OllamaLLM, OpenAICompatibleLLM
from pet.core.event_bus import (
    bus,
    EVENT_CONFIG_CHANGED,
    EVENT_NOTES_UPDATED,
    EVENT_OPEN_CHAT_WINDOW,
    EVENT_OPEN_NOTES,
    EVENT_PLAY_ANIMATION,
)
from pet.core.logging import log_swallowed
from pet.core.state_machine import PetState, STATE_META
from pet.paths import CONFIG
from pet.services.campus_net import CAMPUS_CARRIERS, DEFAULT_PORTAL_URL, connect_campus_network
from pet.services.notes_service import parse_quick_capture
from pet.services.tts_service import (
    GEMINI_VOICES,
    SAMPLE_SENTENCES,
    TTS_EMOTION_STYLES,
    TTS_GSV_IDLE_OPTIONS,
    TTS_GSV_MEM_GUARD_OPTIONS,
    TTS_LANGUAGES,
    TTSService,
    get_system_memory_usage,
    normalize_tts_language,
)
from pet.skills.base import REGISTRY
from pet.skills.builtin.system import BROWSER_PRESETS
from pet.ui.icons import make_icon
from pet.ui.note_editor import NoteEditDialog, NoteItemCard, format_friendly_remind
from pet.ui.theme import (
    InsetGroup,
    SegmentedControl,
    THEMES,
    ToggleSwitch,
    build_dialog_qss,
    get_theme,
)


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
    """在 Windows 11 上同步系统标题栏亮/暗色，避免浅色面板配黑标题栏或系统深色串色。"""
    if sys.platform != "win32" or not hwnd:
        return
    try:
        import ctypes

        val = ctypes.c_int(1 if is_dark else 0)
        # 20 = DWMWA_USE_IMMERSIVE_DARK_MODE (Win11 / Win10 20H1+)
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
    """后台连接并认证 SNNU 校园网，避免测试按钮卡住设置界面。"""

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
    """后台测试 TTS 连通性，避免界面卡顿。"""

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
    """后台拉起或停止本地 GPT-SoVITS api_v2 服务并自动加载 v5turbo 权重。"""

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


class _SwatchBadge(QWidget):
    """极简双色小色块（底色圆 + 强调色小点），用于主题卡片视觉预览。"""

    def __init__(self, bg_hex: str, accent_hex: str, border_hex: str, parent=None):
        super().__init__(parent)
        self.setFixedSize(28, 28)
        self._bg = QColor(bg_hex)
        self._accent = QColor(accent_hex)
        self._border = QColor(border_hex)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(self._border)
        p.setBrush(self._bg)
        p.drawEllipse(2, 2, 24, 24)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(self._accent)
        p.drawEllipse(14, 14, 10, 10)


class _ActionCard(QFrame):
    """动作剧场极简立绘卡片：零 Emoji，右上角细小循环标记，点亮选中边框。"""

    clicked = Signal(str)

    def __init__(self, state_val: str, label: str, category: str, loop: bool, preview_pm=None, theme=None, parent=None):
        super().__init__(parent)
        self.state_val = state_val
        self.category = category
        self._selected = False
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedHeight(122)
        self.setObjectName("ActionCard")
        t = theme or get_theme("snow_blue")

        lay = QVBoxLayout(self)
        lay.setContentsMargins(8, 6, 8, 8)
        lay.setSpacing(4)

        top_meta = QHBoxLayout()
        top_meta.setContentsMargins(0, 0, 0, 0)
        top_meta.addStretch(1)
        self._badge = QLabel("循环" if loop else "单次", self)
        self._badge.setFont(QFont("Microsoft YaHei", 8))
        top_meta.addWidget(self._badge)
        lay.addLayout(top_meta)

        thumb = QLabel(self)
        thumb.setAlignment(Qt.AlignmentFlag.AlignCenter)
        thumb.setFixedSize(68, 68)
        if preview_pm is not None and not preview_pm.isNull():
            thumb.setPixmap(preview_pm)
        else:
            thumb.setText(state_val[:4])
        lay.addWidget(thumb, 0, Qt.AlignmentFlag.AlignCenter)

        self._title = QLabel(label, self)
        self._title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._title.setFont(QFont("Microsoft YaHei", 9.5, QFont.Weight.Bold))
        lay.addWidget(self._title)

        self.apply_theme(t)

    def set_selected(self, selected: bool, theme: dict):
        self._selected = bool(selected)
        self.apply_theme(theme)

    def apply_theme(self, t: dict):
        self._badge.setStyleSheet(f"color: {t['text_muted']}; background: transparent;")
        self._title.setStyleSheet(f"color: {t['accent'] if self._selected else t['text']}; background: transparent;")
        if self._selected:
            self.setStyleSheet(
                f"QFrame#ActionCard {{ background-color: {t['accent_soft']}; border: 1.5px solid {t['accent']}; border-radius: 9px; }}"
            )
        else:
            self.setStyleSheet(
                f"QFrame#ActionCard {{ background-color: {t['card']}; border: 1px solid {t['border']}; border-radius: 9px; }}"
                f"QFrame#ActionCard:hover {{ border: 1.2px solid {t['accent']}; background-color: {t['card_alt']}; }}"
            )

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(event.position().toPoint()):
            self.clicked.emit(self.state_val)
            event.accept()
            return
        super().mouseReleaseEvent(event)


class SettingsDialog(QDialog):
    """线性精致 5 标签设置中心：外观、动作剧场、AI 模型、技能与快捷、便签与计时。"""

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

        self._initial_snapshot = copy.deepcopy(getattr(config, "data", {}))
        self._theme_name = str(config.get("theme", "snow_blue") or "snow_blue")
        self._provider = str(config.get("llm_provider", "ollama") or "ollama").lower()
        self._tts_provider = str(config.get("tts_provider", "gpt_sovits") or "gpt_sovits").lower()
        self._saved_committed = False
        self._probe_worker: Optional[_ProbeWorker] = None
        self._campus_worker: Optional[_CampusTestWorker] = None
        self._tts_test_worker: Optional[_TTSTestWorker] = None
        self._gsv_worker: Optional[_GSVActionWorker] = None

        self._switches: list[ToggleSwitch] = []
        self._inset_groups: list[InsetGroup] = []
        self._segments: list[SegmentedControl] = []
        self._scroll_areas: list[QScrollArea] = []
        self._action_cards: list[_ActionCard] = []
        self._emo_ref_cards: list[tuple[QFrame, QPushButton]] = []
        self._skill_switches: dict[str, ToggleSwitch] = {}
        self._selected_action: str = ""
        self._active_category: str = "全部"

        self.setWindowTitle("真白 · 偏好设置")
        self.resize(960, 700)
        self.setMinimumSize(860, 600)
        if self.assets is not None:
            ic = self.assets.get_icon_pixmap()
            if ic is not None:
                self.setWindowIcon(QIcon(ic))

        self._build_ui()
        self._load_values()
        self._apply_theme(self._theme_name)
        self.switch_tab(max(0, min(5, int(initial_tab))))

        self._notes_bus_handler = lambda **kw: self._refresh_notes_ui()
        bus.on(EVENT_NOTES_UPDATED, self._notes_bus_handler)

        self._timer_refresh = QTimer(self)
        self._timer_refresh.setInterval(1000)
        self._timer_refresh.timeout.connect(self._refresh_timers_ui)
        self._timer_refresh.start()

    # ---------------- 排版构造小助手 ----------------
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

    def _add_page_header(self, lay: QVBoxLayout, title: str, subtitle: str):
        hdr = QVBoxLayout()
        hdr.setSpacing(2)
        t_lbl = QLabel(title, self)
        t_lbl.setProperty("class", "PageTitle")
        s_lbl = QLabel(subtitle, self)
        s_lbl.setProperty("class", "Muted")
        hdr.addWidget(t_lbl)
        hdr.addWidget(s_lbl)
        lay.addLayout(hdr)

    def _add_group_title(self, lay: QVBoxLayout, title: str):
        lbl = QLabel(title, self)
        lbl.setProperty("class", "GroupTitle")
        lay.addWidget(lbl)

    def _make_inset_group(self) -> InsetGroup:
        grp = InsetGroup(get_theme(self._theme_name), self)
        self._inset_groups.append(grp)
        return grp

    def _make_row_widget(self) -> tuple[QWidget, QHBoxLayout]:
        w = QWidget(self)
        rl = QHBoxLayout(w)
        rl.setContentsMargins(14, 10, 14, 10)
        rl.setSpacing(12)
        return w, rl

    def _add_toggle_row(self, grp: InsetGroup, title: str, desc: str = "", badge: str = "") -> ToggleSwitch:
        w, rl = self._make_row_widget()
        col = QVBoxLayout()
        col.setSpacing(2)

        top_r = QHBoxLayout()
        top_r.setSpacing(6)
        lbl = QLabel(title, w)
        lbl.setFont(QFont("Microsoft YaHei", 10, QFont.Weight.Bold))
        top_r.addWidget(lbl)
        if badge:
            bd = QLabel(badge, w)
            bd.setProperty("class", "DangerTag")
            bd.setStyleSheet("background: #FEF3C7; color: #92400E; border-radius: 4px; padding: 1px 6px; font-size: 8.5pt;")
            top_r.addWidget(bd)
        top_r.addStretch(1)
        col.addLayout(top_r)

        if desc:
            sub = QLabel(desc, w)
            sub.setProperty("class", "Muted")
            sub.setWordWrap(True)
            col.addWidget(sub)

        t = get_theme(self._theme_name)
        sw = ToggleSwitch(False, accent_color=t["accent"], off_color=t["switch_off"], parent=w)
        self._switches.append(sw)
        rl.addLayout(col, 1)
        rl.addWidget(sw, 0, Qt.AlignmentFlag.AlignVCenter)
        grp.add_row(w)
        return sw

    def _add_slider_row(self, grp: InsetGroup, title: str, lo: int, hi: int, fmt_fn: Callable[[int], str]) -> tuple[QSlider, QLabel]:
        w, rl = self._make_row_widget()
        lbl = QLabel(title, w)
        lbl.setFixedWidth(156)
        sld = QSlider(Qt.Orientation.Horizontal, w)
        sld.setRange(lo, hi)
        val_lbl = QLabel(fmt_fn(lo), w)
        val_lbl.setProperty("class", "ValBadge")
        val_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        val_lbl.setFixedWidth(72)
        sld.valueChanged.connect(lambda v: val_lbl.setText(fmt_fn(v)))
        rl.addWidget(lbl)
        rl.addWidget(sld, 1)
        rl.addWidget(val_lbl)
        grp.add_row(w)
        return sld, val_lbl

    def _add_control_row(self, grp: InsetGroup, title: str, control: QWidget):
        w, rl = self._make_row_widget()
        lbl = QLabel(title, w)
        lbl.setFixedWidth(156)
        rl.addWidget(lbl)
        rl.addWidget(control, 1)
        grp.add_row(w)

    # ---------------- 主框架构建 ----------------
    def _build_ui(self):
        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # -------- 左侧极简导航栏 --------
        sidebar = QWidget(self)
        sidebar.setObjectName("Sidebar")
        sidebar.setFixedWidth(226)
        sb_lay = QVBoxLayout(sidebar)
        sb_lay.setContentsMargins(14, 18, 14, 14)
        sb_lay.setSpacing(4)

        avatar_frame = QFrame(sidebar)
        avatar_frame.setObjectName("AvatarRing")
        avatar_frame.setFixedSize(84, 84)
        avatar_frame.setCursor(Qt.CursorShape.PointingHandCursor)
        avatar_frame.setToolTip("点击让真白打个招呼")
        av_lay = QVBoxLayout(avatar_frame)
        av_lay.setContentsMargins(4, 4, 4, 4)
        av_lbl = QLabel(avatar_frame)
        av_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        if self.assets is not None:
            pm = self.assets.get_preview_pixmap("idle", size=68, dpr=2.0)
            if pm is not None:
                av_lbl.setPixmap(pm)
        av_lay.addWidget(av_lbl)
        avatar_frame.mouseReleaseEvent = lambda _ev: bus.emit(EVENT_PLAY_ANIMATION, state="wave")
        self._avatar_frame = avatar_frame

        self.lbl_sidebar_name = QLabel("真白", sidebar)
        self.lbl_sidebar_name.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_sidebar_name.setFont(QFont("Microsoft YaHei", 13, QFont.Weight.Bold))

        self.lbl_sidebar_status = QLabel("桌面智能助手", sidebar)
        self.lbl_sidebar_status.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_sidebar_status.setProperty("class", "Muted")

        sb_lay.addWidget(avatar_frame, 0, Qt.AlignmentFlag.AlignCenter)
        sb_lay.addSpacing(4)
        sb_lay.addWidget(self.lbl_sidebar_name)
        sb_lay.addWidget(self.lbl_sidebar_status)
        sb_lay.addSpacing(14)

        self._nav_defs = [
            ("sliders", "外观与窗口", 0),
            ("sparkles", "动作剧场", 1),
            ("cpu", "AI 模型与人设", 2),
            ("volume", "语音与播报", 3),
            ("grid", "技能与快捷", 4),
            ("calendar", "日历与便签", 5),
        ]
        self._nav_buttons: list[tuple[str, QPushButton]] = []
        for icon_name, text, idx in self._nav_defs:
            btn = QPushButton(f"  {text}", sidebar)
            btn.setProperty("class", "NavBtn")
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _=False, i=idx: self.switch_tab(i))
            sb_lay.addWidget(btn)
            self._nav_buttons.append((icon_name, btn))

        sb_lay.addStretch(1)
        self.btn_open_chat = QPushButton("  打开连续对话", sidebar)
        self.btn_open_chat.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_open_chat.clicked.connect(self._trigger_open_chat_window)
        sb_lay.addWidget(self.btn_open_chat)
        sb_lay.addSpacing(6)
        ver_lbl = QLabel("Mashiro · v2.6", sidebar)
        ver_lbl.setProperty("class", "Muted")
        ver_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        sb_lay.addWidget(ver_lbl)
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
        ft_lay.setContentsMargins(20, 10, 20, 12)
        ft_lay.setSpacing(10)
        self.lbl_footer_status = QLabel("滑块改动即时预览，点「保存并应用」写入配置。", footer)
        self.lbl_footer_status.setProperty("class", "Muted")

        self.btn_cancel = QPushButton("关闭", footer)
        self.btn_cancel.setProperty("class", "SoftBtn")
        self.btn_cancel.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_cancel.clicked.connect(self.reject)

        self.btn_save = QPushButton("保存并应用", footer)
        self.btn_save.setProperty("class", "PrimaryBtn")
        self.btn_save.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_save.clicked.connect(self._on_save_clicked)

        ft_lay.addWidget(self.lbl_footer_status, 1)
        ft_lay.addWidget(self.btn_cancel)
        ft_lay.addWidget(self.btn_save)
        right_col.addWidget(footer)

        root.addLayout(right_col, 1)
        self.switch_tab(0)

    def switch_tab(self, index: int):
        self.stack.setCurrentIndex(index)
        t = get_theme(self._theme_name)
        sb_active = t.get("sidebar_active_text", t["accent"])
        sb_muted = t.get("sidebar_muted", t["text_muted"])
        for i, (icon_name, btn) in enumerate(self._nav_buttons):
            active = i == index
            btn.setProperty("active", "true" if active else "false")
            btn.setIcon(make_icon(icon_name, sb_active if active else sb_muted, 15))
            btn.style().unpolish(btn)
            btn.style().polish(btn)
        if index == 4:
            self._refresh_notes_ui()
            self._refresh_timers_ui()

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

    # ================================================================
    # Tab 1: 外观与窗口
    # ================================================================
    def _build_appearance_tab(self) -> QScrollArea:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(24, 20, 24, 20)
        lay.setSpacing(12)

        self._add_page_header(lay, "外观与窗口", "统一设定界面配色、真白桌面大小、透明度以及窗口行为。")

        self._add_group_title(lay, "主题配色")
        theme_grid = QGridLayout()
        theme_grid.setSpacing(10)
        self._theme_cards: dict[str, QFrame] = {}
        for idx_t, (key, tinfo) in enumerate(THEMES.items()):
            card = QFrame(page)
            card.setObjectName("ThemeCard")
            card.setCursor(Qt.CursorShape.PointingHandCursor)
            card.setFixedHeight(74)
            cl = QHBoxLayout(card)
            cl.setContentsMargins(14, 10, 14, 10)
            cl.setSpacing(10)
            swatch = _SwatchBadge(tinfo["bg"], tinfo["accent"], tinfo["border"], card)
            tcol = QVBoxLayout()
            tcol.setSpacing(2)
            tname = QLabel(tinfo["name"], card)
            tname.setFont(QFont("Microsoft YaHei", 10.5, QFont.Weight.Bold))
            tdesc = QLabel(tinfo["desc"], card)
            tdesc.setProperty("class", "Muted")
            tcol.addWidget(tname)
            tcol.addWidget(tdesc)
            cl.addWidget(swatch)
            cl.addLayout(tcol, 1)
            card.mouseReleaseEvent = lambda ev, k=key: self._select_theme(k) if ev.button() == Qt.MouseButton.LeftButton else None
            theme_grid.addWidget(card, idx_t // 2, idx_t % 2)
            self._theme_cards[key] = card
        lay.addLayout(theme_grid)

        self._add_group_title(lay, "显示与帧率")
        grp_disp = self._make_inset_group()
        self.sld_scale, _ = self._add_slider_row(grp_disp, "角色缩放比例", 50, 150, lambda v: f"{v}%")
        self.sld_scale.valueChanged.connect(self._on_scale_changed)
        self.sld_opacity, _ = self._add_slider_row(grp_disp, "窗口不透明度", 35, 100, lambda v: f"{v}%")
        self.sld_opacity.valueChanged.connect(self._on_opacity_changed)
        self.seg_fps = SegmentedControl([("24 FPS 原画", 24), ("16 FPS 均衡", 16), ("12 FPS 省电", 12)], 24, parent=self)
        self._segments.append(self.seg_fps)
        self._add_control_row(grp_disp, "刷新帧率上限", self.seg_fps)
        lay.addWidget(grp_disp)

        self._add_group_title(lay, "窗口与启动")
        grp_win = self._make_inset_group()
        self.sw_top = self._add_toggle_row(grp_win, "始终置于窗口最前", "关闭后普通应用窗口可覆盖桌宠")
        self.sw_lock = self._add_toggle_row(grp_win, "锁定桌面位置", "开启后不可拖动也不主动走动，仍可点击与对话")
        self.sw_greeting = self._add_toggle_row(grp_win, "启动时挥手问候", "打开时播放招手动画并显示一句欢迎语")
        self.sw_autostart = self._add_toggle_row(grp_win, "开机自动启动", "写入当前用户的 Windows 启动项")
        lay.addWidget(grp_win)
        lay.addStretch(1)
        return self._wrap_scroll(page)

    # ================================================================
    # Tab 2: 动作剧场
    # ================================================================
    def _build_theater_tab(self) -> QScrollArea:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(24, 20, 24, 20)
        lay.setSpacing(12)

        self._add_page_header(lay, "动作剧场与行为", f"全部 {len(PetState)} 套透明动画，点击卡片立即让真白在桌面上演出。")

        # 筛选胶囊 + 快捷控制
        toolbar = QHBoxLayout()
        toolbar.setSpacing(8)
        self.seg_cat = SegmentedControl(
            [
                ("全部", "全部"),
                ("待机", "待机与休息"),
                ("情绪", "情绪反应"),
                ("移动", "对话与移动"),
                ("日常", "日常陪伴"),
            ],
            "全部",
            parent=self,
        )
        self.seg_cat.changed.connect(self._filter_theater_cards)
        self._segments.append(self.seg_cat)

        self.btn_rand_anim = QPushButton(" 随机", page)
        self.btn_rand_anim.setProperty("class", "SoftBtn")
        self.btn_rand_anim.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_rand_anim.clicked.connect(self._play_random_theater)

        self.btn_idle_anim = QPushButton(" 待机", page)
        self.btn_idle_anim.setProperty("class", "SoftBtn")
        self.btn_idle_anim.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_idle_anim.clicked.connect(lambda: self._play_theater_card("idle"))

        toolbar.addWidget(self.seg_cat)
        toolbar.addStretch(1)
        toolbar.addWidget(self.btn_rand_anim)
        toolbar.addWidget(self.btn_idle_anim)
        lay.addLayout(toolbar)

        self._theater_grid_host = QWidget(page)
        self._theater_grid = QGridLayout(self._theater_grid_host)
        self._theater_grid.setContentsMargins(0, 0, 0, 0)
        self._theater_grid.setSpacing(8)

        for st in PetState:
            meta = STATE_META[st]
            pm = self.assets.get_preview_pixmap(st.value, size=68, dpr=2.0) if self.assets else None
            card = _ActionCard(
                st.value,
                meta["label"],
                meta["category"],
                bool(meta["loop"]),
                preview_pm=pm,
                theme=get_theme(self._theme_name),
                parent=self._theater_grid_host,
            )
            card.clicked.connect(self._play_theater_card)
            self._action_cards.append(card)
        self._reflow_theater_grid()
        lay.addWidget(self._theater_grid_host)

        self._add_group_title(lay, "自主生活节律")
        grp_beh = self._make_inset_group()
        self.sw_wander = self._add_toggle_row(grp_beh, "桌面自主散步巡逻", "空闲时沿桌面水平走动或小跑，朝右自动镜像")
        self.sw_context_sensing = self._add_toggle_row(
            grp_beh,
            "场景与打字感知联动",
            "敲键盘时陪你写代码，听歌或看文档时自动切换对应陪伴动作（绝不记录按键内容）",
        )
        self.sw_state_bubble = self._add_toggle_row(
            grp_beh,
            "切换状态时主动弹气泡",
            "关闭后日常动作、戳一戳、犯困和剧场点播只切换动作不弹气泡（主动对话与闹钟/待办提醒不受影响）",
        )
        self.seg_ambient = SegmentedControl(
            [("关闭", "off"), ("低频", "low"), ("适中", "medium"), ("活泼", "high")],
            "medium",
            parent=self,
        )
        self._segments.append(self.seg_ambient)
        self._add_control_row(grp_beh, "自主小动作频率", self.seg_ambient)
        self.sld_sleep, _ = self._add_slider_row(
            grp_beh, "无操作入睡时间", 0, 30, lambda v: "不自动" if v == 0 else f"{v} 分钟"
        )
        self.sld_break, _ = self._add_slider_row(
            grp_beh, "久坐休息提醒", 0, 120, lambda v: "关闭" if v == 0 else f"{v} 分钟"
        )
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
            card.set_selected(card.state_val == state_val, t)
        bus.emit(EVENT_PLAY_ANIMATION, state=state_val)

    def _play_random_theater(self):
        bus.emit(EVENT_PLAY_ANIMATION, state="random")

    # ================================================================
    # Tab 3: AI 模型与人设
    # ================================================================
    def _build_ai_tab(self) -> QScrollArea:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(24, 20, 24, 20)
        lay.setSpacing(12)

        self._add_page_header(lay, "AI 模型与人设", "自由切换本地 Ollama、云端兼容 API 或零延迟纯离线规则模式。")

        self.seg_provider = SegmentedControl(
            [("本地 Ollama", "ollama"), ("外接 API", "api"), ("纯离线规则", "offline")],
            "ollama",
            parent=self,
        )
        self.seg_provider.changed.connect(self._select_provider)
        self._segments.append(self.seg_provider)
        lay.addWidget(self.seg_provider)

        self._add_group_title(lay, "连接与参数")
        grp_conn = self._make_inset_group()

        # 平台快捷预设行
        preset_w, preset_rl = self._make_row_widget()
        preset_rl.setSpacing(6)
        preset_lbl = QLabel("常用平台预设", preset_w)
        preset_lbl.setFixedWidth(104)
        preset_rl.addWidget(preset_lbl)
        for _, pdata in API_PRESETS.items():
            chip = QPushButton(pdata["label"].split(" ")[0], preset_w)
            chip.setProperty("class", "ChipBtn")
            chip.setCursor(Qt.CursorShape.PointingHandCursor)
            chip.clicked.connect(lambda _=False, d=pdata: self._apply_api_preset(d))
            preset_rl.addWidget(chip)
        preset_rl.addStretch(1)
        grp_conn.add_row(preset_w)

        self.ed_ollama_host = QLineEdit(page)
        self.ed_ollama_host.setPlaceholderText("http://127.0.0.1:11434")
        self._add_control_row(grp_conn, "Ollama 服务地址", self.ed_ollama_host)

        self.ed_api_url = QLineEdit(page)
        self.ed_api_url.setPlaceholderText("https://api.deepseek.com/v1")
        self._add_control_row(grp_conn, "API Base URL", self.ed_api_url)

        key_w = QWidget(page)
        key_rl = QHBoxLayout(key_w)
        key_rl.setContentsMargins(0, 0, 0, 0)
        key_rl.setSpacing(6)
        self.ed_api_key = QLineEdit(key_w)
        self.ed_api_key.setEchoMode(QLineEdit.EchoMode.Password)
        self.ed_api_key.setPlaceholderText("sk-...")
        self.btn_toggle_key = QPushButton("", key_w)
        self.btn_toggle_key.setProperty("class", "SoftBtn")
        self.btn_toggle_key.setFixedSize(34, 30)
        self.btn_toggle_key.clicked.connect(self._toggle_api_key_visibility)
        key_rl.addWidget(self.ed_api_key, 1)
        key_rl.addWidget(self.btn_toggle_key)
        self._add_control_row(grp_conn, "API Key", key_w)

        mod_w = QWidget(page)
        mod_rl = QHBoxLayout(mod_w)
        mod_rl.setContentsMargins(0, 0, 0, 0)
        mod_rl.setSpacing(6)
        self.cmb_model = QComboBox(mod_w)
        self.cmb_model.setEditable(True)
        self.btn_probe = QPushButton(" 测试并拉取", mod_w)
        self.btn_probe.setProperty("class", "SoftBtn")
        self.btn_probe.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_probe.clicked.connect(self._probe_llm)
        mod_rl.addWidget(self.cmb_model, 1)
        mod_rl.addWidget(self.btn_probe)
        self._add_control_row(grp_conn, "模型名称", mod_w)

        st_w, st_rl = self._make_row_widget()
        self.lbl_probe_result = QLabel("点击「测试并拉取」可检测接口延迟并自动读取可用模型列表。", st_w)
        self.lbl_probe_result.setProperty("class", "Muted")
        self.lbl_probe_result.setWordWrap(True)
        st_rl.addWidget(self.lbl_probe_result)
        grp_conn.add_row(st_w)

        self.sw_think = self._add_toggle_row(
            grp_conn,
            "开启推理思考模式 (think)",
            "Qwen3.5 / Qwen4 支持，开启后会多花数秒思考；日常助手建议保持关闭",
        )
        self.sld_temp, _ = self._add_slider_row(grp_conn, "回复随机度", 0, 10, lambda v: f"{v / 10:.1f}")
        self.sld_mem, _ = self._add_slider_row(grp_conn, "上下文记忆轮数", 4, 30, lambda v: f"{v} 轮")
        lay.addWidget(grp_conn)

        self._add_group_title(lay, "角色与性格")
        grp_p = self._make_inset_group()
        self.ed_pet_name = QLineEdit(page)
        self._add_control_row(grp_p, "桌宠称呼", self.ed_pet_name)

        self.seg_persona = SegmentedControl(
            [("可爱", "cute"), ("极客", "geek"), ("傲娇", "tsundere"), ("学习", "study"), ("自定义", "custom")],
            "cute",
            parent=self,
        )
        self.seg_persona.changed.connect(lambda _v: self._on_persona_changed())
        self._segments.append(self.seg_persona)
        self._add_control_row(grp_p, "性格风格", self.seg_persona)

        cust_w, cust_rl = self._make_row_widget()
        self.ed_custom_persona = QTextEdit(cust_w)
        self.ed_custom_persona.setFixedHeight(70)
        self.ed_custom_persona.setPlaceholderText("选择「自定义」时生效，可用 {name} 代表桌宠昵称…")
        cust_rl.addWidget(self.ed_custom_persona)
        grp_p.add_row(cust_w)

        clr_w, clr_rl = self._make_row_widget()
        self.btn_clear_mem = QPushButton(" 清空当前对话记忆", clr_w)
        self.btn_clear_mem.setProperty("class", "SoftBtn")
        self.btn_clear_mem.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_clear_mem.clicked.connect(self._clear_agent_memory)
        clr_rl.addWidget(self.btn_clear_mem)
        clr_rl.addStretch(1)
        grp_p.add_row(clr_w)
        lay.addWidget(grp_p)

        lay.addStretch(1)
        return self._wrap_scroll(page)

    # ================================================================
    # Tab 4: 语音与播报（双后端流式 TTS + 真白 8 种情绪语音库）
    # ================================================================
    def _build_tts_tab(self) -> QScrollArea:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(24, 20, 24, 20)
        lay.setSpacing(12)

        self._add_page_header(
            lay,
            "语音与播报",
            "为真白接入本地 GPT-SoVITS 真白原声流式合成，或按需切换云端 Gemini / OpenAI 兼容 TTS。",
        )

        # 1. 基础开关与播报场景
        self._add_group_title(lay, "总开关与语音体验")
        grp_base = self._make_inset_group()
        self.sw_tts_enabled = self._add_toggle_row(
            grp_base,
            "开启真白语音播报",
            "关闭后零显存、零网络开销，可随时从对话窗或右键浮盘一键开关",
        )

        self.seg_tts_provider = SegmentedControl(
            [
                ("本地 GPT-SoVITS", "gpt_sovits"),
                ("Gemini Flash TTS", "gemini"),
                ("OpenAI 兼容 API", "openai"),
            ],
            "gpt_sovits",
            theme=get_theme(self._theme_name),
            parent=page,
        )
        self.seg_tts_provider.changed.connect(lambda v: self._select_tts_provider(str(v)))
        self._segments.append(self.seg_tts_provider)
        self._add_control_row(grp_base, "语音合成引擎", self.seg_tts_provider)

        self.seg_tts_lang = SegmentedControl(
            list(TTS_LANGUAGES),
            "zh",
            theme=get_theme(self._theme_name),
            parent=page,
        )
        self._segments.append(self.seg_tts_lang)
        self._add_control_row(grp_base, "语音播报语言", self.seg_tts_lang)

        self.sw_tts_translate = self._add_toggle_row(
            grp_base,
            "跨语言自动意译朗读",
            "选日语或英语时，自动把技能回执与提醒意译成目标语言朗读",
        )
        self.sw_tts_bilingual = self._add_toggle_row(
            grp_base,
            "日/英语音回复显示双语对照",
            "语音选为日本語或 English 时，气泡与对话窗口同时展示目标语原文与中文翻译，语音仅朗读目标语",
        )

        self.sld_tts_vol, _ = self._add_slider_row(grp_base, "朗读音量", 0, 100, lambda v: f"{v}%")
        self.sld_tts_vol.valueChanged.connect(lambda v: self.tts.player.set_volume(int(v)))

        self.sld_tts_speed, _ = self._add_slider_row(grp_base, "语速倍率", 70, 140, lambda v: f"{v / 100:.2f}x")

        self.sw_tts_reply = self._add_toggle_row(
            grp_base,
            "自动朗读对话回复",
            "发消息给真白后边生成边开口回复，发送新消息自动打断旧语音",
        )
        self.sw_tts_reminder = self._add_toggle_row(
            grp_base,
            "日程提醒与番茄钟播报",
            "待办到点或专注计时结束时，用温柔语气语音提醒你",
        )
        self.sw_tts_bubble = self._add_toggle_row(
            grp_base,
            "日常被动状态气泡也朗读",
            "默认关闭，开启后戳真白或自主切换动作弹气泡时也会开口说话",
        )
        self.sw_tts_emotion = self._add_toggle_row(
            grp_base,
            "按情绪自动切换语气",
            "自动根据真白回复语义与当前状态，在 8 种情绪参考语音间智能切换",
        )
        self.seg_tts_emo_style = SegmentedControl(
            list(TTS_EMOTION_STYLES),
            "balanced",
            theme=get_theme(self._theme_name),
            parent=page,
        )
        self._segments.append(self.seg_tts_emo_style)
        self._add_control_row(grp_base, "情绪表达风格", self.seg_tts_emo_style)
        self.sw_tts_cache = self._add_toggle_row(
            grp_base,
            "常用短句本地 WAV 缓存",
            "45 字以内的问候、提醒与工具回复命中缓存 <20ms 秒播，无需重复推理",
        )
        lay.addWidget(grp_base)

        # 2. 引擎专属配置（三选一动态显隐）
        self._add_group_title(lay, "引擎参数与连通测试")

        # 2A. 本地 GPT-SoVITS 面板
        self.panel_tts_gsv = self._make_inset_group()
        self.ed_gsv_url = QLineEdit(page)
        self.ed_gsv_url.setPlaceholderText("http://127.0.0.1:9880")
        self._add_control_row(self.panel_tts_gsv, "本地服务地址", self.ed_gsv_url)

        w_groot, l_groot = self._make_row_widget()
        lbl_gr = QLabel("GPT-SoVITS 目录", w_groot)
        lbl_gr.setFixedWidth(156)
        self.ed_gsv_root = QLineEdit(w_groot)
        self.ed_gsv_root.setPlaceholderText(r"D:\GPT-SoVITS\GPT-SoVITS-v2pro-20261006nvidia50x0")
        self.btn_browse_gsv = QPushButton(" 浏览", w_groot)
        self.btn_browse_gsv.setProperty("class", "SoftBtn")
        self.btn_browse_gsv.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_browse_gsv.clicked.connect(self._browse_gsv_root)
        l_groot.addWidget(lbl_gr)
        l_groot.addWidget(self.ed_gsv_root, 1)
        l_groot.addWidget(self.btn_browse_gsv)
        self.panel_tts_gsv.add_row(w_groot)

        self.ed_gsv_gpt = QLineEdit(page)
        self.ed_gsv_gpt.setPlaceholderText("GPT_weights_v5turbo/mashiro-e15.ckpt")
        self._add_control_row(self.panel_tts_gsv, "GPT 权重路径", self.ed_gsv_gpt)

        self.ed_gsv_sovits = QLineEdit(page)
        self.ed_gsv_sovits.setPlaceholderText("SoVITS_weights_v5turbo/mashiro_e4_s3212_l32.pth")
        self._add_control_row(self.panel_tts_gsv, "SoVITS 权重路径", self.ed_gsv_sovits)

        self.seg_gsv_stream = SegmentedControl(
            [("按句高音质流式 (推荐)", 1), ("块流式", 2), ("整段非流式", 0)],
            1,
            theme=get_theme(self._theme_name),
            parent=page,
        )
        self._segments.append(self.seg_gsv_stream)
        self._add_control_row(self.panel_tts_gsv, "流式推理模式", self.seg_gsv_stream)

        self.sw_gsv_autostart = self._add_toggle_row(
            self.panel_tts_gsv,
            "启动桌宠时自动拉起本地服务",
            "默认关闭：平时 0 内存占用，点击右键浮盘或对话窗的语音键时才拉起本地模型",
        )
        self.sw_gsv_on_demand = self._add_toggle_row(
            self.panel_tts_gsv,
            "模型意外离线时说话自动重拉",
            "默认关闭：严格仅在打开语音键时拉起模型；开启后若模型意外退出则在开口时自动重拉",
        )
        self.seg_gsv_idle_unload = SegmentedControl(
            list(TTS_GSV_IDLE_OPTIONS),
            30,
            theme=get_theme(self._theme_name),
            parent=page,
        )
        self._segments.append(self.seg_gsv_idle_unload)
        self._add_control_row(self.panel_tts_gsv, "空闲自动关闭（含语音键）", self.seg_gsv_idle_unload)

        self.seg_gsv_mem_guard = SegmentedControl(
            list(TTS_GSV_MEM_GUARD_OPTIONS),
            95,
            theme=get_theme(self._theme_name),
            parent=page,
        )
        self._segments.append(self.seg_gsv_mem_guard)
        self._add_control_row(self.panel_tts_gsv, "内存 / 提交过高自动关闭", self.seg_gsv_mem_guard)

        w_mem_hint, l_mem_hint = self._make_row_widget()
        ram_p, commit_p, _, _ = get_system_memory_usage()
        mem_text = (
            f"当前系统占用：物理内存 {ram_p:.0f}% · 提交内存 {commit_p:.0f}%（持续超过阈值约 45 秒将自动关模型并关语音键）"
            if (ram_p > 0 or commit_p > 0)
            else "当系统物理内存或提交内存持续超过阈值约 45 秒时，自动关闭语音键并释放本地模型。"
        )
        self.lbl_gsv_mem_hint = QLabel(mem_text, w_mem_hint)
        self.lbl_gsv_mem_hint.setProperty("class", "Muted")
        self.lbl_gsv_mem_hint.setWordWrap(True)
        l_mem_hint.addWidget(self.lbl_gsv_mem_hint, 1)
        self.panel_tts_gsv.add_row(w_mem_hint)

        w_gsv_act, l_gsv_act = self._make_row_widget()
        self.btn_gsv_start = QPushButton(" 启动本地服务", w_gsv_act)
        self.btn_gsv_start.setProperty("class", "PrimaryBtn")
        self.btn_gsv_start.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_gsv_start.clicked.connect(lambda: self._run_gsv_action("start"))

        self.btn_gsv_stop = QPushButton("停止并释放内存/显存", w_gsv_act)
        self.btn_gsv_stop.setProperty("class", "SoftBtn")
        self.btn_gsv_stop.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_gsv_stop.clicked.connect(lambda: self._run_gsv_action("stop"))

        l_gsv_act.addWidget(self.btn_gsv_start)
        l_gsv_act.addWidget(self.btn_gsv_stop)
        l_gsv_act.addStretch(1)
        self.panel_tts_gsv.add_row(w_gsv_act)
        lay.addWidget(self.panel_tts_gsv)

        # 2B. 云端 Gemini Flash TTS 面板
        self.panel_tts_gemini = self._make_inset_group()
        w_gk, l_gk = self._make_row_widget()
        lbl_gk = QLabel("Gemini API Key", w_gk)
        lbl_gk.setFixedWidth(156)
        self.ed_gem_key = QLineEdit(w_gk)
        self.ed_gem_key.setEchoMode(QLineEdit.EchoMode.Password)
        self.ed_gem_key.setPlaceholderText("Google AI Studio Key（可用 Pro 每月 $10 额度或免费层）")
        self.btn_toggle_gem_key = QPushButton("", w_gk)
        self.btn_toggle_gem_key.setProperty("class", "SoftBtn")
        self.btn_toggle_gem_key.setFixedSize(36, 32)
        self.btn_toggle_gem_key.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_toggle_gem_key.clicked.connect(self._toggle_gem_key_visibility)
        l_gk.addWidget(lbl_gk)
        l_gk.addWidget(self.ed_gem_key, 1)
        l_gk.addWidget(self.btn_toggle_gem_key)
        self.panel_tts_gemini.add_row(w_gk)

        self.cmb_gem_model = QComboBox(page)
        self.cmb_gem_model.setEditable(True)
        for gm in ("gemini-2.5-flash-preview-tts", "gemini-3.8-flash-tts", "gemini-3.8-flash-lite-tts"):
            self.cmb_gem_model.addItem(gm)
        self._add_control_row(self.panel_tts_gemini, "TTS 模型名称", self.cmb_gem_model)

        self.cmb_gem_voice = QComboBox(page)
        for v_code, v_label in GEMINI_VOICES:
            self.cmb_gem_voice.addItem(v_label, v_code)
        self._add_control_row(self.panel_tts_gemini, "预设人声", self.cmb_gem_voice)

        self.ed_gem_url = QLineEdit(page)
        self.ed_gem_url.setPlaceholderText("https://generativelanguage.googleapis.com")
        self._add_control_row(self.panel_tts_gemini, "API 地址（支持反代）", self.ed_gem_url)
        lay.addWidget(self.panel_tts_gemini)

        # 2C. 通用 OpenAI 兼容 TTS 面板
        self.panel_tts_openai = self._make_inset_group()
        self.ed_oai_tts_url = QLineEdit(page)
        self.ed_oai_tts_url.setPlaceholderText("https://api.siliconflow.cn/v1 或自建 Edge/Fish 兼容代理")
        self._add_control_row(self.panel_tts_openai, "兼容接口 Base URL", self.ed_oai_tts_url)

        self.ed_oai_tts_key = QLineEdit(page)
        self.ed_oai_tts_key.setEchoMode(QLineEdit.EchoMode.Password)
        self.ed_oai_tts_key.setPlaceholderText("sk-...（本地免鉴权代理可留空）")
        self._add_control_row(self.panel_tts_openai, "API Key", self.ed_oai_tts_key)

        self.ed_oai_tts_model = QLineEdit(page)
        self.ed_oai_tts_model.setPlaceholderText("tts-1 / FunAudioLLM/CosyVoice2-0.5B")
        self._add_control_row(self.panel_tts_openai, "模型名称", self.ed_oai_tts_model)

        self.ed_oai_tts_voice = QLineEdit(page)
        self.ed_oai_tts_voice.setPlaceholderText("nova / alloy / 自定义音色 ID")
        self._add_control_row(self.panel_tts_openai, "音色名称", self.ed_oai_tts_voice)
        lay.addWidget(self.panel_tts_openai)

        # 统一连通测试 & 实时合成试听条
        grp_test = self._make_inset_group()
        w_tt, l_tt = self._make_row_widget()
        self.btn_tts_test = QPushButton(" 测试语音连接", w_tt)
        self.btn_tts_test.setProperty("class", "SoftBtn")
        self.btn_tts_test.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_tts_test.clicked.connect(self._test_tts_connection)

        self.btn_tts_sample = QPushButton(" 合成一句试听", w_tt)
        self.btn_tts_sample.setProperty("class", "SoftBtn")
        self.btn_tts_sample.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_tts_sample.clicked.connect(self._play_tts_sample)

        self.btn_tts_stop = QPushButton("停止播放", w_tt)
        self.btn_tts_stop.setProperty("class", "SoftBtn")
        self.btn_tts_stop.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_tts_stop.clicked.connect(lambda: self.tts.stop())

        self.lbl_tts_status = QLabel("提示：先开启开关或测试连接，保存后立即生效。", w_tt)
        self.lbl_tts_status.setProperty("class", "Muted")
        self.lbl_tts_status.setWordWrap(True)

        l_tt.addWidget(self.btn_tts_test)
        l_tt.addWidget(self.btn_tts_sample)
        l_tt.addWidget(self.btn_tts_stop)
        l_tt.addWidget(self.lbl_tts_status, 1)
        grp_test.add_row(w_tt)
        lay.addWidget(grp_test)

        # 3. 真白 8 种情绪参考语音库（一键试听原声 + 缓存管理）
        self._add_group_title(lay, "真白情绪参考语音库（实听精选 · 点击可试听原声）")
        emo_container = QWidget(page)
        emo_grid = QGridLayout(emo_container)
        emo_grid.setContentsMargins(0, 0, 0, 0)
        emo_grid.setHorizontalSpacing(8)
        emo_grid.setVerticalSpacing(8)
        self._emo_ref_cards = []
        emos = self.tts.ref_bank.list_emotions()
        for idx_e, em in enumerate(emos):
            card = QFrame(emo_container)
            card.setObjectName("EmoRefCard")
            cl = QHBoxLayout(card)
            cl.setContentsMargins(10, 8, 8, 8)
            cl.setSpacing(6)
            col = QVBoxLayout()
            col.setSpacing(1)
            t_l = QLabel(f"{em['label']} ({em['emotion']})", card)
            t_l.setFont(QFont("Microsoft YaHei", 9.2, QFont.Weight.Bold))
            dur_s = f"{em['duration']:.1f}s" if em.get("exists") else "缺失"
            s_l = QLabel(f"{em['file']} · {dur_s}", card)
            s_l.setProperty("class", "Muted")
            s_l.setFont(QFont("Microsoft YaHei", 8.0))
            col.addWidget(t_l)
            col.addWidget(s_l)
            card.setToolTip(f"参考台词（{em.get('lang', 'ja')}）：{em.get('text', '')}")

            btn_aud = QPushButton(" 试听", card)
            btn_aud.setProperty("class", "ChipBtn")
            btn_aud.setCursor(Qt.CursorShape.PointingHandCursor)
            btn_aud.setEnabled(bool(em.get("exists")))
            btn_aud.clicked.connect(lambda _=False, ek=em["emotion"]: self._audition_emotion_ref(ek))

            cl.addLayout(col, 1)
            cl.addWidget(btn_aud)
            emo_grid.addWidget(card, idx_e // 2, idx_e % 2)
            self._emo_ref_cards.append((card, btn_aud))
        lay.addWidget(emo_container)

        grp_cache = self._make_inset_group()
        w_cc, l_cc = self._make_row_widget()
        self.lbl_tts_cache_info = QLabel("语音缓存：0 条 · 0 KB", w_cc)
        self.lbl_tts_cache_info.setProperty("class", "Muted")
        self.btn_clear_tts_cache = QPushButton(" 清空语音缓存", w_cc)
        self.btn_clear_tts_cache.setProperty("class", "SoftBtn")
        self.btn_clear_tts_cache.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_clear_tts_cache.clicked.connect(self._clear_tts_cache)
        l_cc.addWidget(self.lbl_tts_cache_info, 1)
        l_cc.addWidget(self.btn_clear_tts_cache)
        grp_cache.add_row(w_cc)
        lay.addWidget(grp_cache)

        lay.addStretch(1)
        return self._wrap_scroll(page)

    # ================================================================
    # Tab 5: 技能与快捷
    # ================================================================
    def _build_skills_tab(self) -> QScrollArea:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(24, 20, 24, 20)
        lay.setSpacing(12)

        self._add_page_header(lay, "技能与快捷", "管理全局唤起热键、高危权限以及内置 24 项电脑技能。")

        self._add_group_title(lay, "热键与权限")
        grp_hk = self._make_inset_group()
        self.cmb_hotkey = QComboBox(page)
        for hk in ("Alt+Space", "Ctrl+Alt+P", "Ctrl+Alt+S", "Ctrl+Shift+Space", "关闭"):
            self.cmb_hotkey.addItem(hk, hk)
        self._add_control_row(grp_hk, "全局唤起热键", self.cmb_hotkey)
        self.sw_shell = self._add_toggle_row(
            grp_hk,
            "允许请求 PowerShell 命令",
            "即便开启，每次执行前仍会弹出二次确认窗口",
            badge="高危",
        )
        lay.addWidget(grp_hk)

        self._add_group_title(lay, "网页与浏览器")
        grp_web = self._make_inset_group()
        self.cmb_browser = QComboBox(page)
        for b_key, b_info in BROWSER_PRESETS.items():
            self.cmb_browser.addItem(b_info[0], b_key)
        self.cmb_browser.currentIndexChanged.connect(lambda _i: self._on_browser_changed())
        self._add_control_row(grp_web, "默认使用浏览器", self.cmb_browser)

        w_bpath, l_bpath = self._make_row_widget()
        lbl_bpath = QLabel("自定义浏览器路径", w_bpath)
        lbl_bpath.setFixedWidth(156)
        self.ed_custom_browser = QLineEdit(w_bpath)
        self.ed_custom_browser.setPlaceholderText("选择「自定义浏览器程序」时填入或浏览 .exe")
        self.btn_browse_browser = QPushButton(" 浏览…", w_bpath)
        self.btn_browse_browser.setProperty("class", "SoftBtn")
        self.btn_browse_browser.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_browse_browser.clicked.connect(self._browse_custom_browser)
        l_bpath.addWidget(lbl_bpath)
        l_bpath.addWidget(self.ed_custom_browser, 1)
        l_bpath.addWidget(self.btn_browse_browser)
        grp_web.add_row(w_bpath)

        self.cmb_search_engine = QComboBox(page)
        for se_label, se_key in (
            ("必应 Bing", "bing"),
            ("百度", "baidu"),
            ("Google", "google"),
            ("哔哩哔哩 B站", "bilibili"),
            ("GitHub", "github"),
            ("知乎", "zhihu"),
        ):
            self.cmb_search_engine.addItem(se_label, se_key)
        self._add_control_row(grp_web, "默认搜索引擎", self.cmb_search_engine)
        lay.addWidget(grp_web)

        self._add_group_title(lay, "校园网认证（SNNU · 离线可用）")
        grp_campus = self._make_inset_group()
        self.ed_campus_ssid = QLineEdit(page)
        self.ed_campus_ssid.setPlaceholderText("SNNU")
        self._add_control_row(grp_campus, "校园网 Wi-Fi 名称", self.ed_campus_ssid)

        self.ed_campus_url = QLineEdit(page)
        self.ed_campus_url.setPlaceholderText(DEFAULT_PORTAL_URL)
        self._add_control_row(grp_campus, "认证登录网址", self.ed_campus_url)

        self.ed_campus_account = QLineEdit(page)
        self.ed_campus_account.setPlaceholderText("输入学号或校园网账号")
        self._add_control_row(grp_campus, "校园网账号", self.ed_campus_account)

        w_cpwd, l_cpwd = self._make_row_widget()
        lbl_cpwd = QLabel("校园网密码", w_cpwd)
        lbl_cpwd.setFixedWidth(156)
        self.ed_campus_password = QLineEdit(w_cpwd)
        self.ed_campus_password.setEchoMode(QLineEdit.EchoMode.Password)
        self.ed_campus_password.setPlaceholderText("本地保存在 pet_config.json，不提交 Git")
        self.btn_toggle_campus_pwd = QPushButton("", w_cpwd)
        self.btn_toggle_campus_pwd.setFixedSize(30, 30)
        self.btn_toggle_campus_pwd.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_toggle_campus_pwd.clicked.connect(self._toggle_campus_pwd_visibility)
        l_cpwd.addWidget(lbl_cpwd)
        l_cpwd.addWidget(self.ed_campus_password, 1)
        l_cpwd.addWidget(self.btn_toggle_campus_pwd)
        grp_campus.add_row(w_cpwd)

        self.cmb_campus_carrier = QComboBox(page)
        for c_val, c_label in CAMPUS_CARRIERS:
            self.cmb_campus_carrier.addItem(c_label, c_val)
        self._add_control_row(grp_campus, "网络出口运营商", self.cmb_campus_carrier)

        self.sw_campus_auto = self._add_toggle_row(
            grp_campus,
            "电脑合盖唤醒后自动重连校园网",
            "填好账号密码后，合盖唤醒自动检测 SNNU 在线状态并静默重连（无需大模型）",
        )

        w_ct, l_ct = self._make_row_widget()
        self.btn_test_campus = QPushButton("立即测试连接校园网", w_ct)
        self.btn_test_campus.setProperty("class", "SoftBtn")
        self.btn_test_campus.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_test_campus.clicked.connect(self._test_campus_connect)
        self.lbl_campus_status = QLabel("支持直接对真白说「连接校园网」或在右键快捷工具触发。", w_ct)
        self.lbl_campus_status.setProperty("class", "Muted")
        self.lbl_campus_status.setWordWrap(True)
        l_ct.addWidget(self.btn_test_campus)
        l_ct.addWidget(self.lbl_campus_status, 1)
        grp_campus.add_row(w_ct)
        lay.addWidget(grp_campus)

        by_cat: dict[str, list] = {}
        for sk in REGISTRY.values():
            by_cat.setdefault(sk.category, []).append(sk)

        for cat_name, items in by_cat.items():
            self._add_group_title(lay, f"技能分类 · {cat_name}")
            grp = self._make_inset_group()
            for sk in items:
                sw = self._add_toggle_row(
                    grp,
                    sk.name,
                    sk.description,
                    badge="需确认" if sk.dangerous else "",
                )
                self._skill_switches[sk.name] = sw
            lay.addWidget(grp)

        self._add_group_title(lay, "自定义软件别名与搜索目录")
        grp_ext = self._make_inset_group()
        w_apps, l_apps = self._make_row_widget()
        col_apps = QVBoxLayout()
        col_apps.setSpacing(4)
        col_apps.addWidget(QLabel("软件别名（每行：别名 = 路径或命令）", w_apps))
        self.ed_custom_apps = QTextEdit(w_apps)
        self.ed_custom_apps.setFixedHeight(78)
        self.ed_custom_apps.setPlaceholderText("示例：\n代码 = code\n音乐 = C:\\Program Files\\CloudMusic\\cloudmusic.exe")
        col_apps.addWidget(self.ed_custom_apps)
        l_apps.addLayout(col_apps)
        grp_ext.add_row(w_apps)

        w_dirs, l_dirs = self._make_row_widget()
        col_dirs = QVBoxLayout()
        col_dirs.setSpacing(6)
        dh = QHBoxLayout()
        dh.addWidget(QLabel("额外搜索白名单目录", w_dirs))
        dh.addStretch(1)
        self.btn_add_dir = QPushButton(" 添加目录", w_dirs)
        self.btn_add_dir.setProperty("class", "SoftBtn")
        self.btn_add_dir.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_add_dir.clicked.connect(self._browse_extra_dir)
        dh.addWidget(self.btn_add_dir)
        col_dirs.addLayout(dh)
        self.ed_extra_dirs = QTextEdit(w_dirs)
        self.ed_extra_dirs.setFixedHeight(64)
        self.ed_extra_dirs.setPlaceholderText("每行一个文件夹路径，默认已含桌面、文档和下载目录")
        col_dirs.addWidget(self.ed_extra_dirs)
        l_dirs.addLayout(col_dirs)
        grp_ext.add_row(w_dirs)

        lay.addWidget(grp_ext)
        lay.addStretch(1)
        return self._wrap_scroll(page)

    # ================================================================
    # Tab 5: 日历便签与计时（极简清爽版 + 一键打开独立记事窗口）
    # ================================================================
    def _build_notes_tab(self) -> QScrollArea:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(24, 20, 24, 20)
        lay.setSpacing(14)

        self._add_page_header(lay, "日历与便签", "管理提醒汇总偏好、速记待办与运行中的倒计时；日常记事推荐使用独立记事窗口。")

        # 顶栏独立记事窗口引导卡片
        self.card_upcoming = QFrame(page)
        self.card_upcoming.setObjectName("UpcomingCard")
        self.card_upcoming.setProperty("class", "SettingCard")
        up_lay = QHBoxLayout(self.card_upcoming)
        up_lay.setContentsMargins(16, 12, 16, 12)
        up_lay.setSpacing(12)
        self.lbl_upcoming_icon = QLabel(self.card_upcoming)
        up_col = QVBoxLayout()
        up_col.setSpacing(3)
        self.lbl_next_reminder = QLabel("暂时没有即将到点的提醒", self.card_upcoming)
        self.lbl_next_reminder.setFont(QFont("Microsoft YaHei", 10.5, QFont.Weight.Bold))
        self.lbl_next_meta = QLabel("独立记事窗口提供一行智能速记、标签分组与大格月历视图。", self.card_upcoming)
        self.lbl_next_meta.setProperty("class", "Muted")
        up_col.addWidget(self.lbl_next_reminder)
        up_col.addWidget(self.lbl_next_meta)
        self.btn_open_notes_win = QPushButton(" 打开记事窗口", self.card_upcoming)
        self.btn_open_notes_win.setProperty("class", "PrimaryBtn")
        self.btn_open_notes_win.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_open_notes_win.clicked.connect(self._trigger_open_notes_window)
        up_lay.addWidget(self.lbl_upcoming_icon)
        up_lay.addLayout(up_col, 1)
        up_lay.addWidget(self.btn_open_notes_win)
        lay.addWidget(self.card_upcoming)

        self._add_group_title(lay, "快速记事与提醒偏好")
        grp_notes = self._make_inset_group()
        w_add, l_add = self._make_row_widget()
        self.ed_new_note = QLineEdit(w_add)
        self.ed_new_note.setPlaceholderText("快速记一条… 支持「明天9点半交报告 #学习」，回车即记")
        self.ed_new_note.returnPressed.connect(self._add_note_from_ui)
        self.btn_add_note = QPushButton(" 添加", w_add)
        self.btn_add_note.setProperty("class", "PrimaryBtn")
        self.btn_add_note.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_add_note.clicked.connect(self._add_note_from_ui)
        self.btn_clear_done = QPushButton("清理已完成", w_add)
        self.btn_clear_done.setProperty("class", "SoftBtn")
        self.btn_clear_done.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_clear_done.clicked.connect(self._clear_done_notes)
        l_add.addWidget(self.ed_new_note, 1)
        l_add.addWidget(self.btn_add_note)
        l_add.addWidget(self.btn_clear_done)
        grp_notes.add_row(w_add)

        w_rem, l_rem = self._make_row_widget()
        lbl_rem_t = QLabel("可选提醒时间", w_rem)
        lbl_rem_t.setFixedWidth(104)
        self.cmb_note_remind = QComboBox(w_rem)
        for rl_txt, rl_val in (
            ("自动识别/不设", ""),
            ("15 分钟后", "+15m"),
            ("30 分钟后", "+30m"),
            ("1 小时后", "+1h"),
            ("自定义时间", "custom"),
        ):
            self.cmb_note_remind.addItem(rl_txt, rl_val)
        self.cmb_note_remind.currentIndexChanged.connect(lambda _i: self._on_note_remind_preset_changed())
        self.ed_note_remind_time = QLineEdit(w_rem)
        self.ed_note_remind_time.setPlaceholderText("如 18:30 或 明天9点半")
        self.ed_note_remind_time.setEnabled(False)
        l_rem.addWidget(lbl_rem_t)
        l_rem.addWidget(self.cmb_note_remind)
        l_rem.addWidget(self.ed_note_remind_time, 1)
        grp_notes.add_row(w_rem)

        w_bar, l_bar = self._make_row_widget()
        l_bar.addWidget(QLabel("默认排序", w_bar))
        self.seg_notes_order = SegmentedControl(
            [("最新在前", True), ("最早在前", False)],
            True,
            parent=self,
        )
        self.seg_notes_order.changed.connect(lambda _v: self._refresh_notes_ui())
        self._segments.append(self.seg_notes_order)
        l_bar.addWidget(self.seg_notes_order)
        l_bar.addStretch(1)
        l_bar.addWidget(QLabel("未完成汇总提醒", w_bar))
        self.cmb_todo_remind = QComboBox(w_bar)
        for tr_txt, tr_mins in (
            ("仅按单条提醒", 0),
            ("每 30 分钟", 30),
            ("每 60 分钟", 60),
            ("每 120 分钟", 120),
        ):
            self.cmb_todo_remind.addItem(tr_txt, tr_mins)
        l_bar.addWidget(self.cmb_todo_remind)
        grp_notes.add_row(w_bar)
        lay.addWidget(grp_notes)

        self._add_group_title(lay, "近期记事预览（双击编辑 · 悬停操作）")
        w_list = QWidget(page)
        self.notes_list_layout = QVBoxLayout(w_list)
        self.notes_list_layout.setContentsMargins(0, 0, 0, 0)
        self.notes_list_layout.setSpacing(8)
        lay.addWidget(w_list)

        self._add_group_title(lay, "运行中的倒计时")
        grp_t = self._make_inset_group()
        w_tb, l_tb = self._make_row_widget()
        btn_5m = QPushButton("+ 5 分钟小憩", w_tb)
        btn_5m.setProperty("class", "SoftBtn")
        btn_5m.clicked.connect(lambda: self._quick_start_timer(300, "5分钟小憩"))
        btn_25m = QPushButton("+ 25 分钟番茄钟", w_tb)
        btn_25m.setProperty("class", "SoftBtn")
        btn_25m.clicked.connect(lambda: self._quick_start_timer(1500, "番茄钟"))
        btn_cancel_all = QPushButton("全部取消", w_tb)
        btn_cancel_all.setProperty("class", "SoftBtn")
        btn_cancel_all.clicked.connect(self._cancel_all_timers)
        l_tb.addWidget(btn_5m)
        l_tb.addWidget(btn_25m)
        l_tb.addStretch(1)
        l_tb.addWidget(btn_cancel_all)
        grp_t.add_row(w_tb)

        w_tl = QWidget(page)
        self.timers_list_layout = QVBoxLayout(w_tl)
        self.timers_list_layout.setContentsMargins(12, 8, 12, 10)
        self.timers_list_layout.setSpacing(6)
        grp_t.add_row(w_tl)
        lay.addWidget(grp_t)

        self._add_group_title(lay, "数据目录")
        grp_f = self._make_inset_group()
        w_f, l_f = self._make_row_widget()
        lbl_cfg = QLabel(str(CONFIG), w_f)
        lbl_cfg.setProperty("class", "Muted")
        lbl_cfg.setWordWrap(True)
        self.btn_open_dir = QPushButton(" 打开目录", w_f)
        self.btn_open_dir.setProperty("class", "SoftBtn")
        self.btn_open_dir.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_open_dir.clicked.connect(lambda: os.startfile(str(CONFIG.parent)))
        l_f.addWidget(lbl_cfg, 1)
        l_f.addWidget(self.btn_open_dir)
        grp_f.add_row(w_f)
        lay.addWidget(grp_f)

        lay.addStretch(1)
        return self._wrap_scroll(page)

    # ================================================================
    # 数据加载、主题切换、测速与保存
    # ================================================================
    def _load_values(self):
        c = self.config
        self.sld_scale.setValue(int(round(float(c.get("scale", 1.0)) * 100)))
        self.sld_opacity.setValue(int(round(float(c.get("opacity", 1.0)) * 100)))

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

        # ---- Tab 4: 语音与播报 ----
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
        valid_idle = {v for _, v in TTS_GSV_IDLE_OPTIONS}
        self.seg_gsv_idle_unload.setValue(idle_m if idle_m in valid_idle else 30)
        mem_g = int(c.get("tts_gsv_mem_guard_percent") if c.get("tts_gsv_mem_guard_percent") is not None else 95)
        valid_mem = {v for _, v in TTS_GSV_MEM_GUARD_OPTIONS}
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

        self._refresh_notes_ui()
        self._refresh_timers_ui()

    def _select_theme(self, key: str):
        self._theme_name = key
        self._apply_theme(key)
        if callable(self._on_live_preview):
            self._on_live_preview({"theme": key})

    def _apply_theme(self, key: str):
        t = get_theme(key)
        # 彻底隔绝 Windows 11 系统深色模式对 QPalette 与 ScrollArea viewport 的默认深黑背景穿透
        pal = self.palette()
        pal.setColor(QPalette.ColorRole.Window, QColor(t["bg"]))
        pal.setColor(QPalette.ColorRole.Base, QColor(t["card"]))
        pal.setColor(QPalette.ColorRole.AlternateBase, QColor(t["card_alt"]))
        pal.setColor(QPalette.ColorRole.WindowText, QColor(t["text"]))
        pal.setColor(QPalette.ColorRole.Text, QColor(t["text"]))
        pal.setColor(QPalette.ColorRole.ButtonText, QColor(t["text"]))
        self.setPalette(pal)
        self.setAutoFillBackground(True)

        self.setStyleSheet(build_dialog_qss(t))
        for sa in self._scroll_areas:
            vp = sa.viewport()
            if vp is not None:
                vp.setPalette(pal)
                vp.setStyleSheet(f"QWidget#ScrollViewport {{ background-color: {t['bg']}; }}")
        _sync_win_titlebar_theme(self.winId(), bool(t.get("is_dark")))

        self._avatar_frame.setStyleSheet(
            f"QFrame#AvatarRing {{ background-color: {t['card']}; border: 1.5px solid {t['border']}; border-radius: 42px; }}"
        )
        sb_hover = t.get("sidebar_hover_bg", t["card_alt"])
        sb_text = t.get("sidebar_text", t["text"])
        sb_active_bg = t.get("sidebar_active_bg", t["accent_soft"])
        sb_active_text = t.get("sidebar_active_text", t["accent"])
        sb_muted = t.get("sidebar_muted", t["text_muted"])
        self.btn_open_chat.setIcon(make_icon("chat", sb_active_text, 14))
        self.btn_open_chat.setStyleSheet(
            f"QPushButton {{ text-align: left; padding: 8px 12px; border: 1px solid {t['border']}; border-radius: 8px;"
            f" background-color: {sb_active_bg}; color: {sb_text}; font-size: 9.8pt; font-weight: bold; }}"
            f"QPushButton:hover {{ background-color: {sb_hover}; }}"
        )
        if hasattr(self, "lbl_upcoming_icon"):
            self.lbl_upcoming_icon.setPixmap(make_icon("calendar", t["accent"], 22).pixmap(22, 22))
        if hasattr(self, "btn_open_notes_win"):
            self.btn_open_notes_win.setIcon(make_icon("expand", "#FFFFFF", 13))

        for sw in self._switches:
            sw.set_colors(t["accent"], t["switch_off"])
        for grp in self._inset_groups:
            grp.apply_theme(t)
        for seg in self._segments:
            seg.apply_theme(t)
        for card in self._action_cards:
            card.set_selected(card.state_val == self._selected_action, t)
        for tk, card in self._theme_cards.items():
            if tk == key:
                card.setStyleSheet(
                    f"QFrame#ThemeCard {{ background: {t['accent_soft']}; border: 1.5px solid {t['accent']}; border-radius: 10px; }}"
                )
            else:
                card.setStyleSheet(
                    f"QFrame#ThemeCard {{ background: {t['card']}; border: 1px solid {t['border']}; border-radius: 10px; }}"
                    f"QFrame#ThemeCard:hover {{ border-color: {t['accent']}; }}"
                )

        # 线性按钮图标同步主题颜色
        self.btn_rand_anim.setIcon(make_icon("shuffle", t["text"], 14))
        self.btn_idle_anim.setIcon(make_icon("home", t["text"], 14))
        self.btn_toggle_key.setIcon(make_icon("eye", t["text_muted"], 14))
        self.btn_toggle_campus_pwd.setIcon(make_icon("eye", t["text_muted"], 14))
        self.btn_probe.setIcon(make_icon("search", t["text"], 14))
        self.btn_clear_mem.setIcon(make_icon("trash", t["text_muted"], 14))
        self.btn_add_dir.setIcon(make_icon("folder", t["text"], 14))
        self.btn_browse_browser.setIcon(make_icon("folder", t["text"], 14))
        self.btn_add_note.setIcon(make_icon("plus", "#FFFFFF", 14))
        self.btn_open_dir.setIcon(make_icon("folder", t["text"], 14))
        if hasattr(self, "btn_browse_gsv"):
            self.btn_browse_gsv.setIcon(make_icon("folder", t["text"], 14))
            self.btn_toggle_gem_key.setIcon(make_icon("eye", t["text_muted"], 14))
            self.btn_gsv_start.setIcon(make_icon("play", "#FFFFFF", 13))
            self.btn_tts_test.setIcon(make_icon("search", t["text"], 14))
            self.btn_tts_sample.setIcon(make_icon("volume", t["accent"], 14))
            self.btn_clear_tts_cache.setIcon(make_icon("trash", t["text_muted"], 14))
            for card, btn_aud in self._emo_ref_cards:
                card.setStyleSheet(
                    f"QFrame#EmoRefCard {{ background: {t['card']}; border: 1px solid {t['border']}; border-radius: 9px; }}"
                )
                btn_aud.setIcon(make_icon("play", t["accent"], 12))

        cur_tab = self.stack.currentIndex() if hasattr(self, "stack") else 0
        for i, (icon_name, btn) in enumerate(self._nav_buttons):
            active = i == cur_tab
            btn.setIcon(make_icon(icon_name, sb_active_text if active else sb_muted, 15))
        if hasattr(self, "notes_list_layout") and cur_tab == 4:
            self._refresh_notes_ui()
            self._refresh_timers_ui()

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

    def _on_scale_changed(self, val: int):
        if callable(self._on_live_preview):
            self._on_live_preview({"scale": val / 100.0})

    def _on_opacity_changed(self, val: int):
        if callable(self._on_live_preview):
            self._on_live_preview({"opacity": val / 100.0})

    def _apply_api_preset(self, pdata: dict):
        self.seg_provider.setValue("api")
        self._select_provider("api")
        self.ed_api_url.setText(pdata["base_url"])
        self.cmb_model.setCurrentText(pdata["model"])
        self.lbl_probe_result.setText(f"已填入 {pdata['label']} 地址与模型，请填写 API Key 后点「测试并拉取」。")

    def _toggle_api_key_visibility(self):
        if self.ed_api_key.echoMode() == QLineEdit.EchoMode.Password:
            self.ed_api_key.setEchoMode(QLineEdit.EchoMode.Normal)
        else:
            self.ed_api_key.setEchoMode(QLineEdit.EchoMode.Password)

    def _toggle_campus_pwd_visibility(self):
        if self.ed_campus_password.echoMode() == QLineEdit.EchoMode.Password:
            self.ed_campus_password.setEchoMode(QLineEdit.EchoMode.Normal)
        else:
            self.ed_campus_password.setEchoMode(QLineEdit.EchoMode.Password)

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
    # Tab 4: 语音与播报交互逻辑
    # ================================================================
    def _select_tts_provider(self, provider: str):
        self._tts_provider = str(provider or "gpt_sovits").lower()
        self.panel_tts_gsv.setVisible(self._tts_provider == "gpt_sovits")
        self.panel_tts_gemini.setVisible(self._tts_provider == "gemini")
        self.panel_tts_openai.setVisible(self._tts_provider == "openai")

    def _browse_gsv_root(self):
        folder = QFileDialog.getExistingDirectory(self, "选择本地 GPT-SoVITS 目录")
        if folder:
            self.ed_gsv_root.setText(folder)

    def _toggle_gem_key_visibility(self):
        if self.ed_gem_key.echoMode() == QLineEdit.EchoMode.Password:
            self.ed_gem_key.setEchoMode(QLineEdit.EchoMode.Normal)
        else:
            self.ed_gem_key.setEchoMode(QLineEdit.EchoMode.Password)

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
        """外部自动关闭或快捷键切换语音状态时，实时同步设置面板中的开关显示。"""
        if hasattr(self, "sw_tts_enabled"):
            self.sw_tts_enabled.setChecked(bool(enabled))

    def _run_gsv_action(self, action: str):
        if self._gsv_worker is not None and self._gsv_worker.isRunning():
            return
        self.btn_gsv_start.setEnabled(False)
        self.btn_gsv_stop.setEnabled(False)
        self.lbl_tts_status.setText("正在后台启动本地 GPT-SoVITS（单次直载目标权重）…" if action == "start" else "正在停止本地服务…")
        w = _GSVActionWorker(self.tts, action, self._collect_tts_dict(), parent=self)
        w.done.connect(self._on_gsv_action_done)
        w.finished.connect(lambda: setattr(self, "_gsv_worker", None))
        self._gsv_worker = w
        w.start()

    def _on_gsv_action_done(self, ok: bool, msg: str):
        self.btn_gsv_start.setEnabled(True)
        self.btn_gsv_stop.setEnabled(True)
        self.lbl_tts_status.setText(("[就绪] " if ok else "[失败] ") + msg)

    def _test_tts_connection(self):
        if self._tts_test_worker is not None and self._tts_test_worker.isRunning():
            return
        self.btn_tts_test.setEnabled(False)
        self.lbl_tts_status.setText("正在检测语音服务状态…")
        w = _TTSTestWorker(self.tts, self._collect_tts_dict(), parent=self)
        w.done.connect(self._on_tts_test_done)
        w.finished.connect(lambda: setattr(self, "_tts_test_worker", None))
        self._tts_test_worker = w
        w.start()

    def _on_tts_test_done(self, ok: bool, msg: str):
        self.btn_tts_test.setEnabled(True)
        self.lbl_tts_status.setText(("[正常] " if ok else "[提示] ") + msg)

    def _play_tts_sample(self):
        draft = self._collect_tts_dict()
        draft["tts_enabled"] = True
        lang = draft["tts_language"]
        self.tts.apply_config(draft)
        sample = SAMPLE_SENTENCES.get(lang, SAMPLE_SENTENCES["zh"])
        self.tts.speak(sample, emotion="happy", force=True, lang=lang)
        lang_lbl = {"zh": "中文", "ja": "日本語", "en": "English"}.get(lang, lang)
        self.lbl_tts_status.setText(f"正在以「{lang_lbl}」流式合成并播报真白试听句…")
        QTimer.singleShot(3500, self._refresh_tts_cache_label)

    def _audition_emotion_ref(self, emotion: str):
        self.tts.player.set_volume(int(self.sld_tts_vol.value()))
        ok = self.tts.preview_emotion_ref(emotion)
        if ok:
            self.lbl_tts_status.setText(f"正在试听真白「{emotion}」原声参考音频…")
        else:
            self.lbl_tts_status.setText(f"未找到情绪「{emotion}」的参考音频文件。")

    def _refresh_tts_cache_label(self):
        if hasattr(self, "lbl_tts_cache_info"):
            cnt, kb = self.tts.cache_stats()
            self.lbl_tts_cache_info.setText(f"短句本地缓存：{cnt} 条 · {kb} KB（命中即 0.02s 秒播）")

    def _clear_tts_cache(self):
        n = self.tts.clear_cache()
        self._refresh_tts_cache_label()
        self.lbl_tts_status.setText(f"已清理 {n} 条本地语音缓存。")

    # ================================================================
    # Tab 5 实时刷新（便签 + 计时器）
    # ================================================================
    def _clear_layout(self, lay: QVBoxLayout):
        while lay.count():
            item = lay.takeAt(0)
            w = item.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()

    def _on_note_remind_preset_changed(self):
        is_custom = self.cmb_note_remind.currentData() == "custom"
        self.ed_note_remind_time.setEnabled(is_custom)
        if is_custom:
            self.ed_note_remind_time.setFocus()

    def _open_edit_note_dialog(self, item: dict):
        if self.notes is None:
            return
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

    def refresh_notes(self):
        self._refresh_notes_ui()

    def _refresh_notes_ui(self):
        self._clear_layout(self.notes_list_layout)
        if self.notes is None:
            return

        counts = self.notes.counts_summary()
        up_list = self.notes.upcoming_reminders(limit=1)
        if up_list:
            nxt = up_list[0]
            friendly, _ = format_friendly_remind(nxt.get("remind_at", ""), nxt.get("repeat", "once"))
            self.lbl_next_reminder.setText(f"下一项提醒：{nxt['content']}")
            self.lbl_next_meta.setText(f"⏰ {friendly}  ·  当前共有 {counts['pending']} 条未完成事项")
        else:
            self.lbl_next_reminder.setText(
                f"当前共有 {counts['pending']} 条未完成事项" if counts["pending"] else "当前记事本轻松清空~"
            )
            self.lbl_next_meta.setText("点击右侧打开独立记事窗口，体验一行速记、标签分组与月历视图。")

        desc = bool(self.seg_notes_order.value()) if hasattr(self, "seg_notes_order") else True
        items = self.notes.list_notes(include_done=True, descending=desc)
        if not items:
            lbl = QLabel("还没有记录任何待办或便签，可以在上方输入框随手记一条~")
            lbl.setProperty("class", "Muted")
            self.notes_list_layout.addWidget(lbl)
            return

        t = get_theme(self._theme_name)
        for it in items[:18]:
            card = NoteItemCard(it, t, parent=self)
            card.toggled.connect(self._toggle_note)
            card.pinned_toggled.connect(self._toggle_pin_note)
            card.snooze_requested.connect(lambda nid, m: self._snooze_note(nid, m))
            card.reschedule_requested.connect(self._reschedule_note)
            card.edit_requested.connect(self._open_edit_note_dialog)
            card.delete_requested.connect(self._delete_note)
            self.notes_list_layout.addWidget(card)

    def _add_note_from_ui(self):
        txt = self.ed_new_note.text().strip()
        if not txt or self.notes is None:
            return
        parsed = parse_quick_capture(txt)
        preset = str(self.cmb_note_remind.currentData() or "")
        remind_override = self.ed_note_remind_time.text().strip() if preset == "custom" else preset
        remind_final = remind_override or parsed["remind_at"]
        self.notes.add_note(
            parsed["content"],
            kind="schedule" if remind_override and parsed["kind"] == "todo" else parsed["kind"],
            remind_at=remind_final,
            repeat=parsed["repeat"],
            tag=parsed["tag"],
        )
        self.ed_new_note.clear()
        self.cmb_note_remind.setCurrentIndex(0)
        self.ed_note_remind_time.clear()

    def _toggle_pin_note(self, nid: str):
        if self.notes:
            self.notes.toggle_pin(nid)

    def _snooze_note(self, nid: str, mins: int = 10):
        if self.notes:
            self.notes.snooze_note(nid, minutes=mins)

    def _reschedule_note(self, nid: str, expr: str):
        if self.notes:
            self.notes.set_reminder(nid, expr)

    def _toggle_note(self, nid: str):
        if self.notes:
            self.notes.toggle_note(nid)

    def _delete_note(self, nid: str):
        if self.notes:
            self.notes.delete_note(nid)

    def _clear_done_notes(self):
        if self.notes:
            self.notes.clear_done()

    def _quick_start_timer(self, secs: int, label: str):
        if self.timers is not None:
            self.timers.add_timer(secs, label=label)
            self._refresh_timers_ui()

    def _cancel_all_timers(self):
        if self.timers is not None:
            self.timers.cancel_timer(None)
            self._refresh_timers_ui()

    def _refresh_timers_ui(self):
        self._clear_layout(self.timers_list_layout)
        if self.timers is None:
            return
        items = self.timers.list_timers()
        if not items:
            lbl = QLabel("当前没有运行中的倒计时。")
            lbl.setProperty("class", "Muted")
            self.timers_list_layout.addWidget(lbl)
            return

        t = get_theme(self._theme_name)
        for it in items:
            row_f = QFrame(self)
            row_f.setObjectName("TimerRow")
            row_f.setStyleSheet(
                f"QFrame#TimerRow {{ background: {t['card_alt']}; border: 1px solid {t['border']}; border-radius: 7px; }}"
            )
            vl = QVBoxLayout(row_f)
            vl.setContentsMargins(10, 6, 8, 6)
            vl.setSpacing(5)

            rl = QHBoxLayout()
            rl.setSpacing(8)
            ic_lbl = QLabel(row_f)
            ic_lbl.setPixmap(make_icon("clock", t["accent"], 14).pixmap(14, 14))
            m, s = divmod(it["left"], 60)
            lbl = QLabel(f"[{it['id']}] {it['label']}  —  {m:02d}:{s:02d}", row_f)
            btn_stop = QPushButton("取消", row_f)
            btn_stop.setProperty("class", "SoftBtn")
            btn_stop.clicked.connect(
                lambda _=False, tid=it["id"]: (self.timers.cancel_timer(tid), self._refresh_timers_ui())
            )
            rl.addWidget(ic_lbl)
            rl.addWidget(lbl, 1)
            rl.addWidget(btn_stop)
            vl.addLayout(rl)

            total_s = max(1, int(it.get("total", 1) or 1))
            elapsed_s = max(0, min(total_s, total_s - int(it.get("left", 0) or 0)))
            bar = QProgressBar(row_f)
            bar.setTextVisible(False)
            bar.setFixedHeight(4)
            bar.setRange(0, total_s)
            bar.setValue(elapsed_s)
            bar.setStyleSheet(
                f"QProgressBar {{ background: {t['border']}; border: none; border-radius: 2px; }}"
                f"QProgressBar::chunk {{ background: {t['accent']}; border-radius: 2px; }}"
            )
            vl.addWidget(bar)
            self.timers_list_layout.addWidget(row_f)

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
