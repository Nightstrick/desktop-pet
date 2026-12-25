"""DesktopPet 主程序装配器 —— 串联 24 动作状态机、自主生活、10 类通用技能、AI 大脑、热键、气泡与设置中心。"""
import random
import threading
import time
from PySide6.QtCore import QObject, QThread, QTimer, Signal
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication

import pet.skills.builtin  # noqa: F401
from pet.agent.agent import Agent, AgentResponse
from pet.agent.llm import create_llm
from pet.agent.worker import AgentWorker
from pet.core import constants as C
from pet.core.asset_manager import AssetManager
from pet.core.behavior import BehaviorManager
from pet.core.config import Config
from pet.core.event_bus import (
    bus,
    EVENT_ANIM_FINISHED,
    EVENT_CHAT_HISTORY_UPDATED,
    EVENT_CLICKED,
    EVENT_CONFIG_CHANGED,
    EVENT_DRAG_END,
    EVENT_DRAG_START,
    EVENT_MOVED,
    EVENT_OPEN_CHAT,
    EVENT_OPEN_CHAT_WINDOW,
    EVENT_OPEN_NOTES,
    EVENT_OPEN_SETTINGS,
    EVENT_OPEN_TIMER,
    EVENT_PLAY_ANIMATION,
    EVENT_REQUEST_QUIT,
    EVENT_SKILL_RESULT,
    EVENT_START_SCREENSHOT,
    EVENT_STATE_CHANGED,
    EVENT_TIMER_DONE,
    EVENT_TOGGLE_CHAT,
    EVENT_TOGGLE_VISIBLE,
    EVENT_TTS_STATE,
)
from pet.core.logging import log, setup_logging
from pet.core.state_machine import PetState, STATE_META, StateMachine, parse_pet_state
from pet.paths import CONFIG, HISTORY_FILE
from pet.services.campus_net import (
    SystemWakeNetworkWatcher,
    connect_campus_network,
    is_transient_campus_error,
)
from pet.services.hotkey_service import HotkeyService
from pet.services.notes_service import NotesService
from pet.services.timer_service import TimerService
from pet.services.tts_service import TTSService, normalize_tts_language
from pet.skills.base import execute as run_skill
from pet.ui.bubble import Bubble, ConfirmBubble
from pet.ui.chat_input import ChatHistoryPopup, ChatInputBar
from pet.ui.chat_window import ChatWindow
from pet.ui.notes_window import NotesWindow
from pet.ui.pet_window import PetWindow
from pet.ui.quick_menu import PetQuickMenu
from pet.ui.screenshot_tool import PinnedScreenshotWidget, RegionCaptureOverlay
from pet.ui.settings_dialog import SettingsDialog
from pet.ui.theme import apply_app_typography
from pet.ui.timer_window import TimerWindow
from pet.ui.tray import Tray


class _TTSStateBridge(QObject):
    """跨线程安全桥接：把 TTS 工作线程的阶段变更（synthesizing / playing / idle / auto_off）与启动结果安全投递回 Qt 主线程。"""

    changed = Signal(str, int, str, str, str, str)
    notice = Signal(str)
    gsv_launch_done = Signal(int, bool, str)


class _CampusConnectWorker(QThread):
    """后台执行校园网 Wi-Fi 与 Portal 登录，避免阻塞桌面动画。"""

    done = Signal(bool, str, bool)

    def __init__(self, config, *, auto_mode: bool = False, parent=None):
        super().__init__(parent)
        self.config = dict(getattr(config, "data", config) or {})
        self.auto_mode = bool(auto_mode)

    def run(self):
        ok, msg, already_online = connect_campus_network(self.config, auto_mode=self.auto_mode)
        self.done.emit(ok, msg, already_online)


class PetApp:
    def __init__(self):
        setup_logging()
        log.info("启动桌宠 v2.0")
        qapp = QApplication.instance()
        if qapp is not None:
            qapp.setQuitOnLastWindowClosed(False)

        # 1. 配置与 24 状态机
        self.config = Config(CONFIG)
        self.state = StateMachine(PetState.IDLE)

        # 2. 透明主窗口 + 素材管家（LRU 缓存）+ 悬浮 UI 组
        fps = int(self.config.get("fps", C.DEFAULT_FPS) or C.DEFAULT_FPS)
        self.window = PetWindow(fps=fps)
        self.assets = AssetManager()
        self.assets.preload()
        self.window.play_clip(self.assets.get(PetState.IDLE.value))

        self.bubble = Bubble()
        self.confirm_bubble = ConfirmBubble()
        self.chat_bar = ChatInputBar()
        self.history_popup = ChatHistoryPopup()
        self.chat_window = ChatWindow(asset_manager=self.assets)
        self.chat_bar.submitted.connect(self._on_chat_submitted)
        self.chat_bar.history_toggled.connect(self._toggle_history_popup)
        self.chat_bar.expand_requested.connect(self._on_compact_to_window)
        self.history_popup.quick_command.connect(self._on_quick_chip_clicked)
        self.history_popup.clear_requested.connect(self._on_clear_history)
        self.chat_window.submitted.connect(self._on_chat_submitted)
        self.chat_window.compact_requested.connect(self._on_expand_to_compact)
        self.chat_window.clear_requested.connect(self._on_clear_history)
        self.chat_window.open_notes_requested.connect(self.open_notes_window)
        self.chat_window.open_timer_requested.connect(self.open_timer_window)
        self.chat_window.tts_toggled.connect(self.toggle_tts_enabled)
        self.chat_window.confirm_answered.connect(self._handle_confirm_button)

        # 3. 后台服务（多倒计时、便签待办、语音合成、全局热键）
        self.timer_service = TimerService(self.window)
        self.notes_service = NotesService()
        self.tts = TTSService(config=self.config)
        self._tts_bridge = _TTSStateBridge(self.window)
        self._tts_bridge.changed.connect(self._on_tts_state_ui)
        self._tts_bridge.notice.connect(lambda msg: self.show_bubble(msg, ms=4200))
        self._tts_bridge.gsv_launch_done.connect(self._on_gsv_launch_done)
        self._gsv_launch_seq: int = 0
        self._gsv_launch_cancel: threading.Event | None = None
        self._pending_tts_bubble: dict | None = None
        self._active_speech_req_id: int = 0
        self._tts_bubble_guard = QTimer(self.window)
        self._tts_bubble_guard.setSingleShot(True)
        self._tts_bubble_guard.timeout.connect(self._on_tts_bubble_guard_timeout)
        self.notes_window = NotesWindow(
            notes_service=self.notes_service,
            timer_service=self.timer_service,
            config=self.config,
        )
        self.notes_window.open_settings_requested.connect(lambda: self.open_settings_dialog(tab_index=5))
        self.notes_window.open_timer_requested.connect(self.open_timer_window)

        self.timer_window = TimerWindow(timer_service=self.timer_service)
        self.quick_menu = PetQuickMenu(asset_manager=self.assets, pet_window=self.window)
        self.quick_menu.open_chat_window.connect(self.open_chat_window)
        self.quick_menu.open_chat_bar.connect(self.open_chat_dialog)
        self.quick_menu.open_notes.connect(self.open_notes_window)
        self.quick_menu.open_timer.connect(self.open_timer_window)
        self.quick_menu.start_region_screenshot.connect(self.start_region_screenshot)
        self.quick_menu.run_quick_skill.connect(lambda n, a: self._on_skill_event(run_skill=n, run_args=a))
        self.quick_menu.toggle_tts.connect(self.set_tts_enabled)
        self.quick_menu.cycle_tts_language.connect(self.set_tts_language)
        self.quick_menu.toggle_lock.connect(lambda locked: self._on_skill_event(set_lock=locked))
        self.quick_menu.open_settings.connect(lambda: self.open_settings_dialog())
        self.quick_menu.toggle_visible.connect(self.toggle_window)
        self.quick_menu.request_quit.connect(self.quit)
        self.window.context_menu_requested.connect(self._open_quick_menu)
        self.window.escape_pressed.connect(self.quick_menu.hide)

        self._shot_overlay: RegionCaptureOverlay | None = None
        self._pinned_shots: list[PinnedScreenshotWidget] = []

        self.hotkey_service = HotkeyService(on_triggered=self.open_chat_dialog, parent=self.window)

        # 4. 技能工具箱
        self.skill_ctx = {
            "timer": self.timer_service,
            "notes": self.notes_service,
            "bus": bus,
            "config": self.config,
        }

        # 5. Agent 大脑
        self.llm = create_llm(self.config)
        self.llm_online = self._probe_llm_online()
        self.agent = Agent(llm=self.llm, ctx=self.skill_ctx, config=self.config, history_path=HISTORY_FILE)
        self.chat_window.set_history(self.agent.display_history)
        self.history_popup.set_history(self.agent.display_history)

        self._worker: AgentWorker | None = None
        self._is_thinking = False
        self._last_thinking_state: PetState | None = None
        self._settings_dlg: SettingsDialog | None = None

        # 5.5 表情/点播自动复位定时器
        self._emotion_reset_timer = QTimer(self.window)
        self._emotion_reset_timer.setSingleShot(True)
        self._emotion_reset_timer.timeout.connect(self._return_to_idle_if_temp)

        # 6. 自主生活与主动陪伴管家
        self.behavior = BehaviorManager(
            self.state,
            break_minutes=int(self.config.get("break_minutes", 45)),
            idle_to_sleep_seconds=int(self.config.get("idle_to_sleep_seconds", 180)),
            auto_wander=bool(self.config.get("auto_wander", True)),
            ambient_level=str(self.config.get("ambient_level", "medium")),
            lock_position=bool(self.config.get("lock_position", False)),
            context_sensing=bool(self.config.get("context_sensing", True)),
            state_change_bubble=bool(self.config.get("state_change_bubble", True)),
            window=self.window,
            parent=self.window,
        )

        # 6.5 待办提醒巡检定时器（15 秒精度）& 合盖唤醒检测定时器（5 秒精度）
        self._last_todo_periodic_ts = time.monotonic()
        self._note_reminder_timer = QTimer(self.window)
        self._note_reminder_timer.setInterval(15000)
        self._note_reminder_timer.timeout.connect(self._check_note_reminders)

        self._campus_worker: _CampusConnectWorker | None = None
        self._campus_retry_delays: list[int] = []
        self._campus_last_ok_ts: float = 0.0
        self._campus_retry_timer = QTimer(self.window)
        self._campus_retry_timer.setSingleShot(True)
        self._campus_retry_timer.timeout.connect(self._run_next_campus_auto_attempt)
        self._wake_watcher = SystemWakeNetworkWatcher(parent=self.window)
        self._wake_watcher.wake_triggered.connect(self._on_system_wake_or_network)

        # 7. 右下角系统托盘
        self.tray = Tray(
            self.window,
            on_toggle_visible=self.toggle_window,
            on_quit=self.quit,
            on_chat=self.open_chat_dialog,
            on_chat_window=self.open_chat_window,
            on_notes=self.open_notes_window,
            on_timer=self.open_timer_window,
            on_screenshot=self.start_region_screenshot,
            on_settings=self.open_settings_dialog,
            on_random_anim=lambda: self.play_named_animation("random"),
            on_campus_connect=lambda: self.connect_campus_async(silent_if_online=False),
            on_release_tts=self.release_tts_memory,
        )
        icon_pm = self.assets.get_icon_pixmap()
        if icon_pm is not None:
            self.tray.icon.setIcon(QIcon(icon_pm))

        # 8. 接线、应用外观主题与恢复窗口位置
        self._wire_events()
        self.tts.set_translator(self._translate_text_for_tts)
        self._apply_visual_settings(dict(self.config.data))
        self._update_ai_status_dot()
        self._on_tts_state_ui("idle", 0, "", "", "")
        self.hotkey_service.register(str(self.config.get("global_hotkey", "Alt+Space") or "Alt+Space"))
        self._restore_position()

    def _probe_llm_online(self) -> bool:
        if self.llm is None:
            return False
        ok = bool(self.llm.is_available())
        if not ok:
            log.warning("检测到当前大模型客户端暂未就绪，Agent 将自动改用 L0 关键词规则兜底")
        return ok

    def _update_ai_status_dot(self):
        if self._is_thinking:
            self.chat_bar.set_ai_status("thinking", "正在思考回复中…")
            self.chat_window.set_ai_status("thinking", "正在思考回复中…")
            return
        if self.llm is None:
            msg = "纯离线关键词规则"
            self.chat_bar.set_ai_status("offline", f"当前模式：{msg}")
            self.chat_window.set_ai_status("offline", f"连续对话 · {msg}")
        elif self.llm_online:
            model_name = getattr(self.llm, "model", "")
            self.chat_bar.set_ai_status("online", f"大模型在线：{model_name}")
            self.chat_window.set_ai_status("online", f"连续对话 · {model_name}")
        else:
            self.chat_bar.set_ai_status("offline", "大模型未连接，已自动降级为离线规则")
            self.chat_window.set_ai_status("offline", "连续对话 · 已降级离线规则")

    def _apply_visual_settings(self, partial: dict):
        """即时应用外观、字体字号、透明度、主题与置顶/锁定属性。"""
        if "ui_font" in partial or "ui_font_scale" in partial:
            fk = str(partial.get("ui_font") or self.config.get("ui_font", "wenkai") or "wenkai")
            sk = str(partial.get("ui_font_scale") or self.config.get("ui_font_scale", "normal") or "normal")
            apply_app_typography(fk, sk)
            self.bubble.set_typography(fk, sk)
            self.confirm_bubble.set_typography(fk, sk)
            self.chat_bar.set_typography(fk, sk)
            self.history_popup.set_typography(fk, sk)
            self.chat_window.set_typography(fk, sk)
            self.notes_window.set_typography(fk, sk)
            self.timer_window.set_typography(fk, sk)
            self.quick_menu.set_typography(fk, sk)
            self.tray.set_typography(fk, sk)
        if "theme" in partial:
            tname = str(partial["theme"] or "snow_blue")
            self.window.set_theme(tname)
            self.bubble.set_theme(tname)
            self.confirm_bubble.set_theme(tname)
            self.chat_bar.set_theme(tname)
            self.history_popup.set_theme(tname)
            self.chat_window.set_theme(tname)
            self.notes_window.set_theme(tname)
            self.timer_window.set_theme(tname)
            self.quick_menu.set_theme(tname)
            for ps in list(self._pinned_shots):
                ps.set_theme(tname)
            if hasattr(self, "agent"):
                self.history_popup.set_history(self.agent.display_history)
                self.chat_window.set_history(self.agent.display_history)
            self.tray.set_theme(tname)
        if "pet_name" in partial:
            pname = str(partial["pet_name"] or "真白")
            self.chat_window.set_pet_name(pname)
            self.quick_menu.set_pet_name(pname)
        if "scale" in partial:
            self.window.set_scale(float(partial["scale"]))
            self._sync_popup_positions()
        if "opacity" in partial:
            self.window.set_opacity(float(partial["opacity"]))
        if "fps" in partial:
            self.window.set_fps_cap(int(partial["fps"]))
        if "always_on_top" in partial:
            top = bool(partial["always_on_top"])
            self.window.set_always_on_top(top)
            self.chat_window.set_always_on_top(top)
        if "lock_position" in partial:
            self.window.set_lock_position(bool(partial["lock_position"]))

    def apply_settings(self):
        """设置保存后的全量热重载（零重启生效）。"""
        was_enabled = bool(self.tts.enabled)
        self._apply_visual_settings(dict(self.config.data))
        self.behavior.apply_config(self.config)
        self._last_todo_periodic_ts = time.monotonic()
        self.llm = create_llm(self.config)
        self.llm_online = self._probe_llm_online()
        self.agent.apply_config(self.llm, self.config)
        new_enabled = bool(self.config.get("tts_enabled", False))
        provider = str(self.config.get("tts_provider", "gpt_sovits") or "gpt_sovits").lower()
        self.tts.apply_config(self.config)
        if provider == "gpt_sovits" and was_enabled != new_enabled:
            self.set_tts_enabled(new_enabled)
        else:
            self._sync_tts_buttons()
        self._update_ai_status_dot()
        self.hotkey_service.register(str(self.config.get("global_hotkey", "Alt+Space") or "Alt+Space"))
        log.info("偏好设置已全部热更新生效")

    def _wire_events(self):
        bus.on(EVENT_STATE_CHANGED, self._on_state_changed)
        bus.on(EVENT_CLICKED, self._on_clicked)
        bus.on(EVENT_TOGGLE_VISIBLE, lambda **kw: self.toggle_window())
        bus.on(EVENT_REQUEST_QUIT, lambda **kw: self.quit())
        bus.on(EVENT_TIMER_DONE, self._on_timer_done)
        bus.on(EVENT_SKILL_RESULT, self._on_skill_event)
        bus.on(EVENT_OPEN_CHAT, lambda **kw: self.open_chat_dialog())
        bus.on(EVENT_OPEN_CHAT_WINDOW, lambda **kw: self.open_chat_window())
        bus.on(EVENT_OPEN_NOTES, lambda **kw: self.open_notes_window())
        bus.on(EVENT_OPEN_TIMER, lambda **kw: self.open_timer_window())
        bus.on(EVENT_START_SCREENSHOT, lambda **kw: QTimer.singleShot(120, self.start_region_screenshot))
        bus.on(EVENT_TOGGLE_CHAT, lambda **kw: self.toggle_chat_dialog())
        bus.on(EVENT_OPEN_SETTINGS, lambda **kw: self.open_settings_dialog())
        bus.on(EVENT_PLAY_ANIMATION, lambda state="random", **kw: self.play_named_animation(state))
        bus.on(EVENT_MOVED, lambda **kw: self._sync_popup_positions())
        bus.on(EVENT_DRAG_START, self._on_drag_start)
        bus.on(EVENT_DRAG_END, self._on_drag_end)
        bus.on(EVENT_ANIM_FINISHED, self._on_anim_finished)
        bus.on(EVENT_CHAT_HISTORY_UPDATED, self._on_history_updated)
        bus.on(EVENT_CONFIG_CHANGED, lambda **kw: self.apply_settings())
        bus.on(
            EVENT_TTS_STATE,
            lambda phase="idle", req_id=0, emotion="", spoken_text="", lang="", text="", **kw: self._tts_bridge.changed.emit(
                str(phase or "idle"),
                int(req_id or 0),
                str(emotion or ""),
                str(spoken_text or ""),
                str(lang or ""),
                str(text or ""),
            ),
        )

    def _translate_text_for_tts(self, text: str, target_lang: str) -> str:
        """在线大模型可用时，将中文回复意译成自然少女口语日语/英语供语音播报（气泡保留中文）。"""
        if self.llm is None or not self.llm_online:
            return ""
        lang_desc = "自然可爱的二次元少女口语日语（仅输出日语台词本身，不要解释、不要罗马音或引号）" if target_lang == "ja" else "natural friendly spoken English (output only the spoken sentence, no quotes or notes)"
        try:
            import re as _re
            raw = self.llm.chat(
                [
                    {"role": "system", "content": f"你是桌面宠物真白的语音意译助手。请把用户给的短句翻译成{lang_desc}。"},
                    {"role": "user", "content": text},
                ]
            )
            cleaned = _re.sub(r"<think>[\s\S]*?</think>", "", str(raw or "")).strip().strip("「」\"' ")
            return cleaned
        except Exception:
            return ""

    def speak_and_bubble(
        self,
        bubble_text: str,
        *,
        speak_text: str = "",
        spoken_lang: str = "",
        zh_text: str = "",
        tts_emotion: str = "",
        emotion: str = "",
        state: str = "",
        ms: int = 5500,
        show_bubble: bool = True,
        should_speak: bool = True,
        interrupt: bool = True,
    ):
        """语音与气泡/动作严格同步：开启语音时待首包出声瞬间同步弹泡并常驻至播完后 1.8 秒。"""
        has_bilingual = bool(speak_text and zh_text and speak_text.strip() != zh_text.strip())
        bub_spoken = speak_text if has_bilingual else ""
        bub_lang = spoken_lang if has_bilingual else ""
        bub_zh = zh_text if has_bilingual else ""

        if not should_speak or not self.tts.enabled:
            if emotion:
                self._trigger_emotion(emotion)
            if show_bubble and bubble_text:
                self.show_bubble(bubble_text, ms=ms, spoken_text=bub_spoken, spoken_lang=bub_lang, zh_text=bub_zh)
            return

        # 若本地 GPT-SoVITS 当前尚未就绪：
        # - 若正在由语音键拉起途中，或用户显式开启了按需重拉，则先立刻展示文字气泡不阻塞，再等模型就绪播报
        # - 否则直接展示文字气泡，绝不背着用户偷偷拉起大模型
        provider = str(self.config.get("tts_provider", "gpt_sovits") or "gpt_sovits").lower()
        need_cold_wake = False
        if provider == "gpt_sovits" and not self.tts.is_local_gsv_running():
            if not self.tts.is_local_gsv_starting() and not self.tts.can_auto_wake_local_gsv():
                if emotion:
                    self._trigger_emotion(emotion)
                if show_bubble and bubble_text:
                    self.show_bubble(bubble_text, ms=ms, spoken_text=bub_spoken, spoken_lang=bub_lang, zh_text=bub_zh)
                return
            need_cold_wake = True

        req_id = self.tts.speak(
            speak_text or bubble_text,
            emotion=tts_emotion or "auto",
            state=state or (emotion if emotion and emotion != "speaking" else ""),
            interrupt=interrupt,
        )
        if req_id <= 0 or not show_bubble or not bubble_text:
            if emotion:
                self._trigger_emotion(emotion)
            if show_bubble and bubble_text:
                self.show_bubble(bubble_text, ms=ms, spoken_text=bub_spoken, spoken_lang=bub_lang, zh_text=bub_zh)
            return

        if need_cold_wake:
            if emotion:
                self._trigger_emotion(emotion)
            self.show_bubble(bubble_text, ms=0, spoken_text=bub_spoken, spoken_lang=bub_lang, zh_text=bub_zh)
            self._pending_tts_bubble = {
                "req_id": req_id,
                "text": bubble_text,
                "spoken_text": bub_spoken,
                "spoken_lang": bub_lang,
                "zh_text": bub_zh,
                "ms": ms,
                "emotion": emotion,
                "shown": True,
            }
            return

        self._pending_tts_bubble = {
            "req_id": req_id,
            "text": bubble_text,
            "spoken_text": bub_spoken,
            "spoken_lang": bub_lang,
            "zh_text": bub_zh,
            "ms": ms,
            "emotion": emotion,
            "shown": False,
        }
        # 最长等待 3.6 秒兜底：正常流式 0.9s–1.8s 内就会由 phase='playing' 精准触发
        self._tts_bubble_guard.start(3600)

    def _on_tts_bubble_guard_timeout(self):
        item = self._pending_tts_bubble
        if item is not None and not item.get("shown"):
            item["shown"] = True
            if item.get("emotion"):
                self._trigger_emotion(item["emotion"])
            self.show_bubble(
                item["text"],
                ms=0,
                spoken_text=item.get("spoken_text", ""),
                spoken_lang=item.get("spoken_lang", ""),
                zh_text=item.get("zh_text", ""),
            )

    def _sync_tts_buttons(self, loading_override: bool | None = None):
        """统一同步连续对话窗、右键浮盘与偏好设置中的语音开关及加载态。"""
        enabled = bool(self.tts.enabled)
        speaking = bool(self.tts.is_speaking)
        loading = self.tts.is_local_gsv_starting() if loading_override is None else bool(loading_override)
        self.chat_window.set_tts_state(enabled, speaking, loading)
        if self.quick_menu.isVisible():
            self.quick_menu.set_tts_state(enabled, self.tts.language, loading)
        if self._settings_dlg is not None and self._settings_dlg.isVisible():
            self._settings_dlg.sync_tts_enabled(enabled)

    def _on_tts_state_ui(
        self,
        phase: str,
        req_id: int,
        emotion: str,
        spoken_text: str = "",
        lang: str = "",
        text: str = "",
    ):
        if phase == "auto_off":
            self._tts_bubble_guard.stop()
            self._pending_tts_bubble = None
            self.bubble.release_speech_pin(1200)
            self.config.set("tts_enabled", False)
            self.config.save()
            self.tts.apply_config(self.config)
            self.assets.trim_memory()
            self._sync_tts_buttons(loading_override=False)
            notice = text or "💤 已自动关闭本地语音模型与语音开关，释放内存与显存"
            self.show_bubble(notice, ms=5200)
            if not self.window.isVisible():
                self.tray.notify("真白 · 语音已自动关闭", notice)
            return

        self._sync_tts_buttons()

        if phase == "playing":
            self._active_speech_req_id = req_id
            item = self._pending_tts_bubble
            if item is not None and item.get("req_id") == req_id:
                self._tts_bubble_guard.stop()
                # 若提醒/问候在 TTS 线程内自动意译成日/英语，且用户开启双语对照，则自动在气泡里拼上双语对照
                if (
                    bool(self.config.get("tts_bilingual_text", True))
                    and lang in ("ja", "en")
                    and spoken_text
                    and not item.get("spoken_text")
                    and spoken_text.strip() != str(item.get("text", "")).strip()
                ):
                    item["spoken_text"] = spoken_text.strip()
                    item["spoken_lang"] = lang
                    item["zh_text"] = item["text"]
                if not item.get("shown"):
                    item["shown"] = True
                    if item.get("emotion"):
                        self._trigger_emotion(item["emotion"])
                    # 首包出声瞬间弹出气泡并锁定不提前消失
                    self.show_bubble(
                        item["text"],
                        ms=0,
                        spoken_text=item.get("spoken_text", ""),
                        spoken_lang=item.get("spoken_lang", ""),
                        zh_text=item.get("zh_text", ""),
                    )
                elif item.get("spoken_text") and item.get("zh_text"):
                    # 若兜底超时先展示了单语，出声拿到译文后原地刷新为双语对照
                    self.show_bubble(
                        item["text"],
                        ms=0,
                        spoken_text=item.get("spoken_text", ""),
                        spoken_lang=item.get("spoken_lang", ""),
                        zh_text=item.get("zh_text", ""),
                    )
        elif phase == "idle":
            item = self._pending_tts_bubble
            if item is not None and (req_id == 0 or item.get("req_id") == req_id):
                self._tts_bubble_guard.stop()
                self._pending_tts_bubble = None
                if not item.get("shown"):
                    # 语音合成失败或被提前打断：仍及时展示文字气泡，避免丢消息
                    if item.get("emotion"):
                        self._trigger_emotion(item["emotion"])
                    self.show_bubble(
                        item["text"],
                        ms=item.get("ms", 5000),
                        spoken_text=item.get("spoken_text", ""),
                        spoken_lang=item.get("spoken_lang", ""),
                        zh_text=item.get("zh_text", ""),
                    )
                else:
                    # 声音播报完毕：保持 1.8 秒柔和收尾再隐藏气泡
                    self.bubble.release_speech_pin(1800)
            elif req_id == 0 or req_id == self._active_speech_req_id:
                self.bubble.release_speech_pin(1800)

    def toggle_tts_enabled(self):
        if self.tts.is_speaking:
            self.tts.stop()
            return
        self.set_tts_enabled(not self.tts.enabled)

    def release_tts_memory(self):
        """一键关闭本地 GPT-SoVITS 并同步关闭语音开关，清理桌宠多余动画缓存，立刻释放提交内存与显存。"""
        self._gsv_launch_seq += 1
        my_seq = self._gsv_launch_seq
        if self._gsv_launch_cancel is not None:
            self._gsv_launch_cancel.set()
            self._gsv_launch_cancel = None

        provider = str(self.config.get("tts_provider", "gpt_sovits") or "gpt_sovits").lower()
        if provider == "gpt_sovits" and self.tts.enabled:
            self._tts_bubble_guard.stop()
            self._pending_tts_bubble = None
            self.tts.stop()
            self.bubble.release_speech_pin(1200)
            self.config.set("tts_enabled", False)
            self.config.save()
            self.tts.apply_config(self.config)
        self._sync_tts_buttons(loading_override=False)
        self.assets.trim_memory()

        def _bg():
            if self._gsv_launch_seq != my_seq:
                return
            stopped = self.tts.stop_local_gsv(include_external=True)
            if self._gsv_launch_seq != my_seq:
                return
            msg = (
                "🧹 已关闭本地语音模型与语音开关，释放提交内存与显存（下次点语音键再拉起）"
                if stopped
                else "🧹 已关闭语音开关并清理多余动画缓存（本地语音模型当前未运行）"
            )
            self._tts_bridge.notice.emit(msg)

        threading.Thread(target=_bg, daemon=True, name="ReleaseTTSMemory").start()

    def set_tts_language(self, lang: str):
        code = normalize_tts_language(lang)
        self.config.set("tts_language", code)
        self.config.save()
        self.tts.apply_config(self.config)
        if self.quick_menu.isVisible():
            self.quick_menu.set_tts_state(self.tts.enabled, code, self.tts.is_local_gsv_starting())
        # 若本地语音模型正运行中，后台静默预热新语种 G2P（~1s），消除切语后第一句卡顿
        if (
            self.tts.enabled
            and str(self.config.get("tts_provider", "gpt_sovits") or "gpt_sovits").lower() == "gpt_sovits"
            and self.tts.is_local_gsv_running()
        ):
            threading.Thread(
                target=lambda lg=code: self.tts.warmup_local_gsv(target_lang=lg),
                daemon=True,
                name="WarmupTTSLang",
            ).start()
        labels = {"zh": "中文", "ja": "日本語", "en": "English"}
        extra = "（回复将自动提供双语对照）" if code in ("ja", "en") and bool(self.config.get("tts_bilingual_text", True)) else ""
        self.show_bubble(f"🌐 真白语音语言已切换为「{labels.get(code, code)}」{extra}", ms=2800)

    def _on_gsv_launch_done(self, seq: int, ok: bool, msg: str):
        if seq != self._gsv_launch_seq or not self.tts.enabled:
            # 启动途中已被用户取消/关闭，若刚拉起成功则顺手后台关掉防残留
            if ok and not self.tts.enabled:
                threading.Thread(
                    target=lambda: self.tts.stop_local_gsv(include_external=False),
                    daemon=True,
                    name="CleanupCancelledGSV",
                ).start()
            self._sync_tts_buttons(loading_override=False)
            return

        self._gsv_launch_cancel = None
        if ok:
            self._sync_tts_buttons(loading_override=False)
            self.show_bubble(f"✨ 真白语音已就绪（{msg}）", ms=3200)
        else:
            self.config.set("tts_enabled", False)
            self.config.save()
            self.tts.apply_config(self.config)
            self._sync_tts_buttons(loading_override=False)
            self.show_bubble(f"⚠️ 启动本地语音模型失败：{msg}（已自动关闭语音开关）", ms=5500)

    def set_tts_enabled(self, enabled: bool):
        val = bool(enabled)
        provider = str(self.config.get("tts_provider", "gpt_sovits") or "gpt_sovits").lower()

        self._gsv_launch_seq += 1
        my_seq = self._gsv_launch_seq
        if self._gsv_launch_cancel is not None:
            self._gsv_launch_cancel.set()
            self._gsv_launch_cancel = None

        self.config.set("tts_enabled", val)
        self.config.save()
        self.tts.apply_config(self.config)

        if val:
            if provider == "gpt_sovits":
                if self.tts.is_local_gsv_running():
                    self.tts.touch_activity()
                    threading.Thread(target=self.tts.warmup_local_gsv, daemon=True, name="WarmupExistingGSV").start()
                    self._sync_tts_buttons(loading_override=False)
                    self.show_bubble("🔊 真白语音已开启，本地模型已就绪~", ms=2400)
                else:
                    cancel_ev = threading.Event()
                    self._gsv_launch_cancel = cancel_ev
                    self._sync_tts_buttons(loading_override=True)
                    self.show_bubble("🔊 已开启语音，正在拉起本地真白语音模型…", ms=4800)

                    def _launch():
                        ok, msg = self.tts.start_local_gsv(cancel_ev=cancel_ev)
                        self._tts_bridge.gsv_launch_done.emit(my_seq, ok, msg)

                    threading.Thread(target=_launch, daemon=True, name="ManualStartGSV").start()
            else:
                self._sync_tts_buttons(loading_override=False)
                self.show_bubble("🔊 真白语音播报已开启~", ms=2400)
        else:
            self._tts_bubble_guard.stop()
            self._pending_tts_bubble = None
            self.tts.stop()
            self.bubble.release_speech_pin(1200)
            self._sync_tts_buttons(loading_override=False)
            if provider == "gpt_sovits":
                self.assets.trim_memory()

                def _stop_bg():
                    if self._gsv_launch_seq != my_seq:
                        return
                    stopped = self.tts.stop_local_gsv(include_external=True)
                    if self._gsv_launch_seq != my_seq:
                        return
                    self._tts_bridge.notice.emit(
                        "🔇 已关闭语音并释放本地模型内存与显存" if stopped else "🔇 真白已切回静音模式~"
                    )

                threading.Thread(target=_stop_bg, daemon=True, name="ManualStopGSV").start()
            else:
                self.show_bubble("🔇 真白已切回静音模式~", ms=2200)

    def bring_to_front(self):
        """当用户重复双击启动桌宠时，唤醒并置前当前已在运行的真白。"""
        if not self.window.isVisible():
            self._restore_position()
            self.window.show()
        self.window.raise_()
        self.window.activateWindow()
        self._sync_popup_positions()
        self._trigger_emotion("wave")
        self.show_bubble("真白已经在桌面上陪着主人啦~", ms=2800)

    def _on_drag_start(self, **kw):
        self.behavior.notify_activity()
        self._emotion_reset_timer.stop()
        self.window.set_flipped(False)
        self.state.to(PetState.DRAG)

    def _on_drag_end(self, **kw):
        if random.random() < 0.35:
            landing = random.choice((PetState.SURPRISED, PetState.HAPPY))
            if not self.state.to(landing):
                self.state.to(PetState.IDLE)
        else:
            self.state.to(PetState.IDLE)
        self._save_position()

    def _on_history_updated(self, **kw):
        self.history_popup.set_history(self.agent.display_history)
        self.chat_window.set_history(self.agent.display_history)

    def _on_skill_event(self, text: str = "", **kw):
        if kw.get("run_skill") == "connect_campus_wifi":
            self.connect_campus_async(silent_if_online=False)
            return
        if kw.get("run_skill"):
            self.run_skill_and_show(kw["run_skill"], kw.get("run_args") or {})
            return
        if "set_lock" in kw:
            locked = bool(kw["set_lock"])
            self.config.set("lock_position", locked)
            self.config.save()
            self.window.set_lock_position(locked)
            self.behavior.apply_config(self.config)
            self.show_bubble("📌 已锁定位置（仍可对话和点按互动）" if locked else "🔓 已解锁位置，可以自由拖动啦~")
            return
        if text:
            self.show_bubble(text)

    # ---------- 配置 ----------
    def _restore_position(self):
        x, y = self.config.get("x"), self.config.get("y")
        if x is not None and y is not None:
            screen = self.window.screen().availableGeometry()
            nx = max(screen.left() - 60, min(int(x), screen.right() - 80))
            ny = max(screen.top() - 40, min(int(y), screen.bottom() - 80))
            self.window.move(nx, ny)
            log.info("恢复位置 (%s, %s)", nx, ny)

    def _save_position(self):
        self.config.set("x", self.window.x())
        self.config.set("y", self.window.y())
        self.config.save()

    # ---------- 动画状态与互动 ----------
    def _on_state_changed(self, new, **kw):
        self.assets.get_async(new, lambda clip: self.window.play_clip(clip))

    def _on_anim_finished(self, next_state: str = "idle", **kw):
        target = parse_pet_state(next_state, PetState.IDLE)
        self.state.to(target)

    def _return_to_idle_if_temp(self):
        if self.state.state not in (PetState.IDLE, PetState.DRAG, PetState.SLEEP, PetState.SLEEPY):
            self.window.set_flipped(False)
            self.state.to(PetState.IDLE)

    def _trigger_emotion(self, emotion_name: str):
        if not emotion_name or emotion_name == PetState.IDLE.value:
            return
        st = parse_pet_state(emotion_name, PetState.HAPPY)
        if self.state.to(st):
            meta = STATE_META.get(st, {})
            if meta.get("loop"):
                dur = int(meta.get("duration_ms") or 4500)
                self._emotion_reset_timer.start(dur)

    def play_named_animation(self, state_name: str):
        """来自右键菜单或设置中心“动作剧场”的点播。"""
        self.behavior.notify_activity()
        self._emotion_reset_timer.stop()
        self.window.set_flipped(False)

        if state_name == "random":
            pool = [s for s in PetState if s not in (PetState.IDLE, PetState.DRAG, PetState.SLEEP)]
            st = random.choice(pool)
        else:
            st = parse_pet_state(state_name, PetState.IDLE)

        self.state.force_to(st)
        meta = STATE_META.get(st, {})
        if meta.get("loop") and st not in (PetState.IDLE, PetState.SLEEP):
            self._emotion_reset_timer.start(int(meta.get("duration_ms") or 12000))
        if st != PetState.IDLE and bool(self.config.get("state_change_bubble", True)):
            self.show_bubble(f"正在表演：{meta.get('label', st.value)}", ms=2200)

    def _on_clicked(self, **kw):
        self._emotion_reset_timer.stop()
        st, line = self.behavior.handle_poke()
        if line and bool(self.config.get("state_change_bubble", True)):
            self.speak_and_bubble(
                line,
                state=st.value,
                ms=2600,
                show_bubble=True,
                should_speak=self.tts.should_speak_bubble(),
                interrupt=False,
            )
        if STATE_META.get(st, {}).get("loop") and st != PetState.IDLE:
            self._emotion_reset_timer.start(C.HAPPY_DURATION_MS)

    # ---------- 显示 / 隐藏 ----------
    def toggle_window(self):
        if self.window.isVisible():
            self.behavior.stop_wander(restore_idle=False)
            self._save_position()
            self.window.hide()
            self.bubble.hide()
            self.confirm_bubble.hide()
            self.chat_bar.hide()
            self.history_popup.hide()
            self.chat_window.hide()
            self.notes_window.hide()
            self.timer_window.hide()
            self.quick_menu.hide()
            self.assets.trim_memory()
            log.info("隐藏")
        else:
            self._restore_position()
            self.window.show()
            self.window.raise_()
            self._sync_popup_positions()
            log.info("显示")

    # ---------- 技能直接执行与弹窗 ----------
    def run_skill_and_show(self, name: str, args: dict = None, confirmed: bool = False):
        res = run_skill(name, args or {}, ctx=self.skill_ctx, confirmed=confirmed)
        if res.need_confirm:
            self.confirm_bubble.ask(
                res.message,
                lambda ok: self.run_skill_and_show(name, args, confirmed=True)
                if ok else self.show_bubble("好哒，已为你取消该敏感操作~"),
            )
            self._position_confirm_bubble()
            return
        if res.emotion:
            self._trigger_emotion(res.emotion)
        self.show_bubble(res.message)

    def _position_bubble(self):
        bw = max(130, self.bubble.width())
        margin = max(24, int(self.window.width() * 0.16))
        screen = self.window.screen().availableGeometry()
        pet_cx = self.window.x() + self.window.width() // 2
        if pet_cx > screen.center().x():
            x = self.window.x() - bw + margin
        else:
            x = self.window.x() + self.window.width() - margin
        y = self.window.y() + int(self.window.height() * 0.12)
        # 允许气泡随人物平滑超出屏幕边缘
        self.bubble.move(x, y)

    def _position_confirm_bubble(self):
        cb_w = max(290, self.confirm_bubble.width())
        cb_h = max(124, self.confirm_bubble.height())
        screen = self.window.screen().availableGeometry()

        x = self.window.x() + (self.window.width() - cb_w) // 2
        y = self.window.y() - cb_h + 24
        if y + cb_h <= screen.top():
            y = self.window.y() + self.window.height() - 24
        self.confirm_bubble.move(x, y)

    def _position_chat_bar(self):
        bar_w = self.chat_bar.width()
        bar_h = self.chat_bar.height()
        screen = self.window.screen().availableGeometry()

        # 允许输入条与人物一同越出屏幕边缘，不再硬卡屏边
        x = self.window.x() + (self.window.width() - bar_w) // 2
        y = self.window.y() + self.window.height() - 26
        if y >= screen.bottom():
            y = self.window.y() - bar_h + 26
        self.chat_bar.move(x, y)
        if self.history_popup.isVisible():
            self._position_history_popup()

    def _position_history_popup(self):
        pw = self.history_popup.width()
        ph = self.history_popup.height()
        screen = self.window.screen().availableGeometry()

        x = self.chat_bar.x() + (self.chat_bar.width() - pw) // 2
        y = self.chat_bar.y() - ph - 8
        if y + ph <= screen.top():
            y = self.chat_bar.y() + self.chat_bar.height() + 8
        self.history_popup.move(x, y)

    def _sync_popup_positions(self):
        if self.bubble.isVisible():
            self._position_bubble()
        if self.confirm_bubble.isVisible():
            self._position_confirm_bubble()
        if self.chat_bar.isVisible():
            self._position_chat_bar()
        if self.quick_menu.isVisible():
            self.quick_menu.follow_anchor(
                self.window.character_global_rect(),
                pet_pos=self.window.pos(),
            )

    def show_bubble(
        self,
        text: str,
        ms: int = 4000,
        *,
        spoken_text: str = "",
        spoken_lang: str = "",
        zh_text: str = "",
    ):
        if not text:
            return
        self.bubble.show_text(
            text,
            ms,
            spoken_text=spoken_text,
            spoken_lang=spoken_lang,
            zh_text=zh_text,
        )
        self._position_bubble()

    def _on_timer_done(self, seconds: int, label: str = "倒计时", **kw):
        m, s = divmod(int(seconds), 60)
        time_text = f"{m} 分 {s} 秒" if m > 0 else f"{s} 秒"
        title = f"「{label}」" if label and label != "倒计时" else ""
        self.timer_window.refresh_ui()
        self.tray.notify("桌宠闹钟提醒", f"主人，{title}{time_text} 的倒计时已经到点咯！")
        self.speak_and_bubble(
            f"⏰ 叮叮当！{title}{time_text} 倒计时结束啦！",
            speak_text=f"主人，{title}{time_text}的倒计时结束啦，辛苦咯！",
            emotion="excited",
            state="timer_done",
            ms=6500,
            show_bubble=True,
            should_speak=self.tts.should_speak_reminder(),
        )

    # ---------- 对话输入、历史抽屉与设置中心 ----------
    def open_chat_dialog(self):
        self.behavior.notify_activity()
        if self._is_thinking:
            self.show_bubble("等一下下嘛，我还在想刚才那个问题呢…💭", ms=2500)
            return
        if self.state.state == PetState.IDLE:
            self._trigger_emotion("curious")
        self._position_chat_bar()
        self.chat_bar.open_bar()

    def open_chat_window(self):
        self.behavior.notify_activity()
        self.chat_bar.hide()
        self.history_popup.hide()
        self.chat_window.set_history(self.agent.display_history)
        self._update_ai_status_dot()
        self.chat_window.open_window(self.window.frameGeometry())

    def open_notes_window(self):
        self.behavior.notify_activity()
        self.notes_window.open_window(self.window.frameGeometry())

    def open_timer_window(self):
        self.behavior.notify_activity()
        self.timer_window.open_window(self.window.character_global_rect())

    def _open_quick_menu(self, global_pos):
        self.behavior.notify_activity()
        # 若浮盘当前已展开，或刚因右键外部自动收起（280ms 内），则本次右键仅用于关闭，不再重新弹出
        if self.quick_menu.isVisible():
            self.quick_menu.hide()
            return
        if (time.monotonic() - self.quick_menu.last_hidden_ts) < 0.28:
            return
        pending_todos = 0
        try:
            pending_todos = int(self.notes_service.counts_summary().get("pending", 0) or 0)
        except Exception:
            pending_todos = 0

        timer_badge = ""
        try:
            timers = self.timer_service.list_timers()
            if timers:
                left = max(0, int(timers[0].get("left", 0) or 0))
                if left >= 600:
                    timer_badge = f"{(left + 59) // 60}m"
                elif left > 0:
                    timer_badge = f"{left // 60:02d}:{left % 60:02d}"
        except Exception:
            timer_badge = ""

        self.quick_menu.popup_at(
            global_pos,
            locked=bool(self.config.get("lock_position", False)),
            anchor_rect=self.window.character_global_rect(),
            tts_enabled=self.tts.enabled,
            tts_language=self.tts.language,
            tts_loading=self.tts.is_local_gsv_starting(),
            pending_todos=pending_todos,
            timer_badge=timer_badge,
        )

    def start_region_screenshot(self):
        self.behavior.notify_activity()
        self.quick_menu.hide()
        QTimer.singleShot(140, self._launch_region_overlay)

    def _launch_region_overlay(self):
        if self._shot_overlay is not None:
            self._shot_overlay.close()
            self._shot_overlay = None
        tname = str(self.config.get("theme", "snow_blue") or "snow_blue")
        ov = RegionCaptureOverlay.capture_primary_screen(theme_name=tname)
        if ov is None:
            self.show_bubble("暂时无法获取屏幕画面，请重试~", ms=3000)
            return
        ov.completed.connect(self._on_region_shot_done)
        ov.pin_requested.connect(self._on_pin_screenshot)
        ov.destroyed.connect(lambda _=None: setattr(self, "_shot_overlay", None))
        self._shot_overlay = ov
        ov.show()
        ov.raise_()
        ov.activateWindow()

    def _on_region_shot_done(self, msg: str):
        self._shot_overlay = None
        self._trigger_emotion("happy")
        self.show_bubble(msg, ms=6500)

    def _on_pin_screenshot(self, pm, global_pos):
        self._shot_overlay = None
        tname = str(self.config.get("theme", "snow_blue") or "snow_blue")
        pin_w = PinnedScreenshotWidget(pm, theme_name=tname)
        pin_w.closed_with_ref.connect(
            lambda ref: self._pinned_shots.remove(ref) if ref in self._pinned_shots else None
        )
        pin_w.move(global_pos)
        pin_w.show()
        pin_w.raise_()
        self._pinned_shots.append(pin_w)
        self._trigger_emotion("smug")
        self.show_bubble("📌 已把截图贴在桌面最前啦！（滚轮缩放 · 双击关闭）", ms=3800)

    def _on_compact_to_window(self, draft: str = ""):
        if draft:
            self.chat_window.set_draft(draft)
        self.open_chat_window()

    def _on_expand_to_compact(self, draft: str = ""):
        if draft:
            self.chat_bar.edit.setText(draft)
        self.open_chat_dialog()

    def toggle_chat_dialog(self):
        self.behavior.notify_activity()
        if self.chat_bar.isVisible():
            self.chat_bar.hide()
            self.history_popup.hide()
        else:
            self.open_chat_dialog()

    def _toggle_history_popup(self):
        if self.history_popup.isVisible():
            self.history_popup.hide()
        else:
            self.history_popup.set_history(self.agent.display_history)
            self._position_history_popup()
            self.history_popup.show()
            self.history_popup.raise_()

    def _on_quick_chip_clicked(self, cmd: str):
        self.history_popup.hide()
        self.chat_bar.hide()
        self._on_chat_submitted(cmd)

    def _on_clear_history(self):
        self.agent.clear_history()
        self.show_bubble("🧹 已经清空聊天小本本啦，重新开始聊聊吧~", ms=2500)

    def _start_worker(self, user_msg: str = "", confirm_approved: bool | None = None):
        self._is_thinking = True
        self.chat_window.set_busy(True)
        self._update_ai_status_dot()
        self._emotion_reset_timer.stop()
        think_pool = [PetState.THINKING, PetState.THINKING_PONDER, PetState.THINKING_MUSE]
        candidates = [st for st in think_pool if st != self._last_thinking_state] or think_pool
        think_st = random.choice(candidates)
        self._last_thinking_state = think_st
        self.state.to(think_st)
        if not self.chat_window.isVisible():
            self.show_bubble("正在思考并处理中…💭", ms=18000)

        worker = AgentWorker(
            self.agent,
            user_text=user_msg,
            confirm_approved=confirm_approved,
            parent=self.window,
        )
        worker.response_ready.connect(self._on_agent_response)
        worker.finished.connect(self._on_worker_finished)
        self._worker = worker
        worker.start()

    def _on_chat_submitted(self, user_msg: str):
        self.behavior.notify_activity()
        if self.tts.enabled:
            self.tts.touch_activity()
        self.history_popup.hide()
        self._tts_bubble_guard.stop()
        self._pending_tts_bubble = None
        self.tts.stop()
        if self._is_thinking:
            if not self.chat_window.isVisible():
                self.show_bubble("等一下下嘛，我还在想刚才那个问题呢…💭", ms=2500)
            return
        self._start_worker(user_msg=user_msg)

    def _on_agent_response(self, resp: AgentResponse):
        self.chat_window.set_busy(False)
        self.history_popup.set_history(self.agent.display_history)
        self.chat_window.set_history(self.agent.display_history)
        if self._settings_dlg is not None and self._settings_dlg.isVisible():
            self._settings_dlg.refresh_notes()

        if resp.pending_confirm:
            self._trigger_emotion("surprised")
            self.bubble.hide()
            p = resp.pending_confirm
            title = f"敏感操作确认 · {p.get('skill', '')}"
            if self.chat_window.isVisible():
                self.chat_window.show_confirm(
                    p.get("prompt", resp.text),
                    title=title,
                    on_answer=lambda ok: self._handle_confirm_button(ok),
                )
            else:
                self.confirm_bubble.ask(
                    p.get("prompt", resp.text),
                    lambda ok: self._handle_confirm_button(ok),
                    title=title,
                )
                self._position_confirm_bubble()
            return

        if not resp.emotion:
            self._return_to_idle_if_temp()
        if resp.text:
            self.speak_and_bubble(
                resp.text,
                speak_text=resp.spoken_text or resp.text,
                spoken_lang=resp.spoken_lang,
                zh_text=resp.zh_text,
                tts_emotion=resp.tts_emotion,
                emotion=resp.emotion or "",
                state=resp.tts_emotion or (resp.emotion if resp.emotion and resp.emotion != "speaking" else ""),
                ms=5500,
                show_bubble=not self.chat_window.isVisible(),
                should_speak=self.tts.should_speak_reply(),
            )
        elif resp.emotion:
            self._trigger_emotion(resp.emotion)

    def _handle_confirm_button(self, approved: bool):
        self.chat_window.hide_confirm()
        if not approved:
            resp = self.agent.confirm_pending(False)
            self.history_popup.set_history(self.agent.display_history)
            self.chat_window.set_history(self.agent.display_history)
            self.speak_and_bubble(
                resp.text,
                speak_text=resp.spoken_text or resp.text,
                spoken_lang=resp.spoken_lang,
                zh_text=resp.zh_text,
                tts_emotion=resp.tts_emotion or "neutral",
                emotion=resp.emotion or "",
                state=resp.tts_emotion or "neutral",
                ms=3500,
                show_bubble=not self.chat_window.isVisible(),
                should_speak=self.tts.should_speak_reply(),
            )
            return
        if self._is_thinking:
            return
        self._start_worker(confirm_approved=True)

    def _on_worker_finished(self):
        self._is_thinking = False
        self.chat_window.set_busy(False)
        self._update_ai_status_dot()
        if self._worker is not None:
            self._worker.deleteLater()
            self._worker = None

    def open_settings_dialog(self, tab_index: int | None = None):
        if self._settings_dlg is not None and self._settings_dlg.isVisible():
            if tab_index is not None:
                self._settings_dlg.switch_tab(tab_index)
            self._settings_dlg.raise_()
            self._settings_dlg.activateWindow()
            return
        dlg = SettingsDialog(
            config=self.config,
            asset_manager=self.assets,
            notes_service=self.notes_service,
            timer_service=self.timer_service,
            agent=self.agent,
            tts_service=self.tts,
            on_live_preview=self._apply_visual_settings,
            on_applied=self.apply_settings,
            on_open_chat=self.open_chat_window,
            on_open_notes_window=self.open_notes_window,
            on_open_timer_window=self.open_timer_window,
            on_avatar_changed=self._refresh_avatars,
            initial_tab=tab_index if tab_index is not None else 0,
        )
        dlg.finished.connect(lambda _=0: setattr(self, "_settings_dlg", None))
        self._settings_dlg = dlg
        dlg.show()
        dlg.raise_()
        dlg.activateWindow()

    def _refresh_avatars(self):
        self.chat_window.refresh_avatar()
        if self._settings_dlg is not None and self._settings_dlg.isVisible():
            self._settings_dlg.refresh_avatar()

    def _check_note_reminders(self):
        """检查到点的单条待办提醒，以及可选的未完成待办定时汇总提醒。"""
        due_items = self.notes_service.pop_due_reminders()
        if due_items:
            lines = [f"⏰ 待办提醒：{it['content']}" for it in due_items]
            msg = "\n".join(lines)
            self.tray.notify("真白 · 待办提醒", "；".join(it["content"] for it in due_items))
            self.speak_and_bubble(
                msg,
                speak_text="主人，待办提醒时间到啦：" + "；".join(it["content"] for it in due_items),
                emotion="excited",
                state="reminder",
                ms=9500,
                show_bubble=True,
                should_speak=self.tts.should_speak_reminder(),
            )
            if self._settings_dlg is not None and self._settings_dlg.isVisible():
                self._settings_dlg.refresh_notes()
            if not self.confirm_bubble.isVisible() and self.agent._pending_dangerous_action is None:
                self.confirm_bubble.ask(
                    "；".join(it["content"] for it in due_items),
                    lambda ok, items=list(due_items): self._handle_due_note_action(items, ok),
                    title="待办到点提醒",
                    ok_text="标记完成",
                    cancel_text="10分钟后再提醒",
                )
                self._position_confirm_bubble()

        mins = int(self.config.get("todo_remind_minutes", 0) or 0)
        if mins > 0:
            now = time.monotonic()
            if (now - self._last_todo_periodic_ts) >= mins * 60:
                self._last_todo_periodic_ts = now
                desc = bool(self.config.get("notes_sort_desc", True))
                pending = self.notes_service.list_notes(include_done=False, descending=desc)
                if pending:
                    summary = f"📌 你还有 {len(pending)} 条未完成待办，最近一条：{pending[0]['content']}"
                    self._trigger_emotion("curious")
                    self.show_bubble(summary, ms=7500)
                    self.tray.notify("真白 · 待办汇总", summary)

    def _handle_due_note_action(self, items: list[dict], mark_done: bool):
        for it in items:
            nid = it.get("id")
            if not nid:
                continue
            if mark_done:
                self.notes_service.complete_note(nid)
            else:
                self.notes_service.snooze_note(nid, minutes=10)
        if self._settings_dlg is not None and self._settings_dlg.isVisible():
            self._settings_dlg.refresh_notes()
        if mark_done:
            self._trigger_emotion("happy")
            self.show_bubble("✅ 已为你勾掉到点待办！", ms=2600)
        else:
            self.show_bubble("⏰ 好哒，10 分钟后再叫你一次~", ms=2800)

    def connect_campus_async(self, silent_if_online: bool = False, auto_mode: bool = False):
        """后台发起 SNNU 校园网连接与认证。"""
        if self._campus_worker is not None and self._campus_worker.isRunning():
            if not silent_if_online:
                self.show_bubble("正在连接校园网，请稍等一两秒~", ms=2500)
            return
        if not auto_mode:
            # 手动发起连接时清空残留的后台退避队列
            self._cancel_campus_retries()
        if not silent_if_online:
            self.show_bubble("正在检查并连接 SNNU 校园网…🌐", ms=6000)

        w = _CampusConnectWorker(self.config, auto_mode=auto_mode, parent=self.window)
        w.done.connect(lambda ok, msg, online: self._on_campus_connect_done(ok, msg, online, silent_if_online, auto_mode))
        w.finished.connect(w.deleteLater)
        w.finished.connect(lambda: setattr(self, "_campus_worker", None))
        self._campus_worker = w
        w.start()

    def _cancel_campus_retries(self):
        self._campus_retry_delays.clear()
        if self._campus_retry_timer.isActive():
            self._campus_retry_timer.stop()

    def _schedule_next_campus_retry(self):
        if not self._campus_retry_delays:
            return
        delay_sec = self._campus_retry_delays.pop(0)
        log.info("校园网网卡/DHCP 尚未就绪，将在 %d 秒后静默重试（剩余 %d 次）", delay_sec, len(self._campus_retry_delays))
        self._campus_retry_timer.start(max(1000, int(delay_sec * 1000)))

    def _run_next_campus_auto_attempt(self):
        if not bool(self.config.get("campus_auto_reconnect", True)):
            self._cancel_campus_retries()
            return
        acc = str(self.config.get("campus_account", "") or "").strip()
        pwd = str(self.config.get("campus_password", "") or "").strip()
        if not (acc and pwd):
            self._cancel_campus_retries()
            return
        if self._campus_worker is not None and self._campus_worker.isRunning():
            # 上一次仍在执行，4 秒后再查
            self._campus_retry_timer.start(4000)
            return
        self.connect_campus_async(silent_if_online=True, auto_mode=True)

    def _on_campus_connect_done(
        self,
        ok: bool,
        msg: str,
        already_online: bool,
        silent_if_online: bool,
        auto_mode: bool = False,
    ):
        if ok:
            self._cancel_campus_retries()
            self._campus_last_ok_ts = time.monotonic()
            if silent_if_online and already_online:
                return
            self._trigger_emotion("happy")
            if msg:
                self.show_bubble(msg, ms=6500)
            return

        if str(msg or "").startswith("SKIP_OTHER_WIFI:"):
            self._cancel_campus_retries()
            log.info("当前已连接非校园网 Wi-Fi（%s），跳过自动重连校园网", msg.split(":", 1)[1])
            return

        if auto_mode and is_transient_campus_error(msg):
            if self._campus_retry_delays:
                self._schedule_next_campus_retry()
            else:
                log.info("本轮校园网自动重连窗口结束（末次原因：%s），等待下次网络就绪事件自动接力", msg)
            return

        self._cancel_campus_retries()
        self._trigger_emotion("sad")
        if msg:
            clean_msg = msg[len("TRANSIENT:"):] if msg.startswith("TRANSIENT:") else msg
            self.show_bubble(clean_msg, ms=6500)

    def _on_system_wake_or_network(self, reason: str):
        """统一响应休眠恢复 / 开盖 / 亮屏 / 锁屏解锁 / NLM 局域网就绪与 Captive Portal 事件。"""
        if not bool(self.config.get("campus_auto_reconnect", True)):
            return
        acc = str(self.config.get("campus_account", "") or "").strip()
        pwd = str(self.config.get("campus_password", "") or "").strip()
        if not (acc and pwd):
            return

        now = time.monotonic()
        # NLM 网卡抖动防抖：刚确认在线 8 秒内忽略重复的 network_online_check
        if reason == "network_online_check" and (now - self._campus_last_ok_ts) < 8.0:
            return

        if reason in ("power_resume", "lid_open", "wall_clock_jump", "display_on"):
            # 覆盖笔记本唤醒后 3s ~ 150s 缓慢 DHCP 识别全过程（相邻退避间隔秒数）
            schedule = [3, 6, 10, 14, 18, 25, 30, 35]
            log.info("感知系统唤醒/开盖事件（%s），启动校园网多阶段自动重连", reason)
            # 若本轮唤醒已在执行，不重置短延迟，避免连发事件无限推迟首次探测
            if self._campus_retry_timer.isActive() and self._campus_retry_timer.remainingTime() <= 4000:
                if len(self._campus_retry_delays) < 4:
                    self._campus_retry_delays = [6, 12, 18, 25, 30, 35]
                return
            self._campus_retry_delays = schedule[1:]
            self._campus_retry_timer.start(schedule[0] * 1000)
        elif reason in ("session_unlock", "network_local", "captive_portal", "network_online_check"):
            # 解锁或 Windows NLM 刚完成 DHCP / 检测到 Portal 时，立刻把下一次探测提前到 2 秒内！
            log.info("感知解锁/网络状态就绪事件（%s），2 秒后加速执行校园网静默认证", reason)
            tail = [6, 14, 24] if reason != "network_online_check" else [10]
            if len(self._campus_retry_delays) < len(tail):
                self._campus_retry_delays = list(tail)
            if self._campus_worker is None or not self._campus_worker.isRunning():
                self._campus_retry_timer.start(2000)

    # ---------- 生命周期 ----------
    def start(self):
        self.window.show()
        self.window.raise_()
        self.window.activateWindow()
        self.tray.show()
        self.behavior.start()
        self._note_reminder_timer.start()
        self._wake_watcher.start(self.window)
        self.assets.preload_background()
        provider = str(self.config.get("tts_provider", "gpt_sovits") or "gpt_sovits").lower()
        if provider == "gpt_sovits" and self.tts.enabled:
            if bool(self.config.get("tts_gsv_auto_start", False)):
                self.set_tts_enabled(True)
            elif not self.tts.is_local_gsv_running():
                # 默认仅在点击语音键时拉起本地模型：启动桌宠时若模型未在运行，自动将语音键归位为关闭状态
                self.config.set("tts_enabled", False)
                self.config.save()
                self.tts.apply_config(self.config)
                self._sync_tts_buttons(loading_override=False)
        if bool(self.config.get("startup_greeting", True)):
            pet_name = str(self.config.get("pet_name", "真白") or "真白")
            QTimer.singleShot(350, lambda: self._play_startup_greeting(pet_name))

    def _play_startup_greeting(self, pet_name: str):
        greet = f"嗨嗨~ {pet_name} 上班陪伴主人啦！双击我可以对话或安排任务哦"
        can_speak = self.tts.should_speak_reply() and (
            str(self.config.get("tts_provider", "gpt_sovits")) != "gpt_sovits" or self.tts.is_local_gsv_running()
        )
        self.speak_and_bubble(
            greet,
            speak_text=f"嗨嗨，{pet_name}上班陪伴主人啦！",
            emotion="wave",
            state="happy",
            ms=4500,
            show_bubble=True,
            should_speak=can_speak,
        )

    def quit(self):
        log.info("退出")
        self._save_position()
        self.behavior.stop()
        if self._note_reminder_timer.isActive():
            self._note_reminder_timer.stop()
        self._cancel_campus_retries()
        self._wake_watcher.stop()
        if self._campus_worker is not None and self._campus_worker.isRunning():
            self._campus_worker.wait(1500)
        self.hotkey_service.unregister()
        self.tts.shutdown()
        self.assets.shutdown()
        if self._worker is not None and self._worker.isRunning():
            self._worker.wait(1500)
        self.timer_service.cancel()
        self.tray.hide()
        if self._settings_dlg is not None:
            self._settings_dlg.close()
        self.bubble.close()
        self.confirm_bubble.close()
        self.history_popup.close()
        self.chat_bar.close()
        self.chat_window.close()
        self.notes_window.close()
        self.timer_window.close()
        self.quick_menu.close()
        if self._shot_overlay is not None:
            self._shot_overlay.close()
        for ps in list(self._pinned_shots):
            ps.close()
        self.window.close()
        QApplication.quit()
