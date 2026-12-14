"""主动陪伴与自主行为引擎 —— 负责场景与打字感知联动、权重轮换生态、桌面巡逻、连戳彩蛋与久坐提醒。"""
import ctypes
from ctypes import wintypes
import datetime
import random
import time

from PySide6.QtCore import QObject, QTimer

from pet.core.event_bus import bus, EVENT_MOVED, EVENT_SKILL_RESULT
from pet.core.logging import log, log_swallowed
from pet.core.state_machine import PetState, STATE_META, StateMachine


class _LASTINPUTINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD)]


_USER32 = None
try:
    _USER32 = ctypes.windll.user32
    _USER32.GetLastInputInfo.argtypes = [ctypes.POINTER(_LASTINPUTINFO)]
    _USER32.GetLastInputInfo.restype = wintypes.BOOL
    _USER32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
    _USER32.GetCursorPos.restype = wintypes.BOOL
    _USER32.GetForegroundWindow.argtypes = []
    _USER32.GetForegroundWindow.restype = wintypes.HWND
    _USER32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    _USER32.GetWindowTextW.restype = ctypes.c_int
    _USER32.GetAsyncKeyState.argtypes = [ctypes.c_int]
    _USER32.GetAsyncKeyState.restype = ctypes.c_short
except Exception as exc:
    log_swallowed("behavior.init_user32", exc)
    _USER32 = None

# 仅检测真实打字按键是否有发生，严禁记录或判断具体按了哪个键；明确排除鼠标按键/滚轮/导航键
_TYPING_VK_CODES = (
    0x08,  # Backspace
    0x0D,  # Enter
    0x20,  # Space
    *range(0x30, 0x3A),  # 0-9
    *range(0x41, 0x5B),  # A-Z
    *range(0x60, 0x6A),  # Numpad 0-9
    *range(0xBA, 0xC1),  # ; = , - . / `
    *range(0xDB, 0xE0),  # [ \ ] '
)


def _has_typing_key_activity() -> bool:
    """只返回自上次轮询以来是否存在打字键按下（布尔值），绝不采集或记录具体按键。"""
    if _USER32 is None:
        return False
    try:
        for vk in _TYPING_VK_CODES:
            if _USER32.GetAsyncKeyState(vk) & 0x8001:
                return True
    except Exception:
        return False
    return False


def _get_last_input_tick() -> int | None:
    """只读取系统最后一次键鼠输入的时间戳（毫秒），绝不记录任何按键内容。"""
    if _USER32 is None:
        return None
    try:
        info = _LASTINPUTINFO()
        info.cbSize = ctypes.sizeof(_LASTINPUTINFO)
        if _USER32.GetLastInputInfo(ctypes.byref(info)):
            return int(info.dwTime)
    except Exception:
        return None
    return None


def _get_cursor_pos() -> tuple[int, int] | None:
    if _USER32 is None:
        return None
    try:
        pt = wintypes.POINT()
        if _USER32.GetCursorPos(ctypes.byref(pt)):
            return int(pt.x), int(pt.y)
    except Exception:
        return None
    return None


def _get_foreground_title() -> str:
    if _USER32 is None:
        return ""
    try:
        hwnd = _USER32.GetForegroundWindow()
        if not hwnd:
            return ""
        buf = ctypes.create_unicode_buffer(256)
        n = _USER32.GetWindowTextW(hwnd, buf, 256)
        return buf.value[:n] if n > 0 else ""
    except Exception:
        return ""


_CODE_APP_HINTS = (
    "visual studio",
    "vscode",
    "code",
    "pycharm",
    "intellij",
    "idea",
    "cursor",
    "antigravity",
    "powershell",
    "terminal",
    "cmd.exe",
    "git",
    "sublime",
    "neovim",
    "notepad++",
    "eclipse",
    "clion",
    "webstorm",
    "android studio",
)
_MUSIC_APP_HINTS = (
    "网易云",
    "qq音乐",
    "酷狗",
    "spotify",
    "music",
    "foobar",
    "bilibili",
    "哔哩哔哩",
    "youtube",
)
_READ_APP_HINTS = (
    "pdf",
    "obsidian",
    "typora",
    "notion",
    "word",
    "wps",
    "知乎",
    "文档",
    "reader",
    "kindle",
    "edge",
    "chrome",
    "firefox",
)


def _classify_window_title(title: str) -> str:
    low = (title or "").lower()
    if not low:
        return "other"
    if any(k in low for k in _CODE_APP_HINTS):
        return "code"
    if any(k in low for k in _MUSIC_APP_HINTS):
        return "music"
    if any(k in low for k in _READ_APP_HINTS):
        return "read"
    return "other"


_AMBIENT_ACTIONS: list[tuple[PetState, str]] = [
    (PetState.CURIOUS, ""),
    (PetState.STRETCH, "伸个大懒腰，骨头嘎吱响~ 🙆"),
    (PetState.EAT, "偷吃一块小饼干 🍪"),
    (PetState.DRINK_TEA, "捧杯热茶歇口气 🍵"),
    (PetState.READ_BOOK, ""),
    (PetState.CODING, ""),
    (PetState.MUSIC, ""),
    (PetState.PEEKABOO, ""),
    (PetState.THINKING_MUSE, ""),
    (PetState.SMUG, ""),
    (PetState.EXCITED, ""),
    (PetState.WAVE, ""),
    (PetState.SHY, ""),
    (PetState.HAPPY, ""),
]

_POKE_REACTIONS: list[tuple[PetState, str]] = [
    (PetState.HAPPY, "嘿嘿~ 主人叫我有事嘛？"),
    (PetState.SHY, "呀…突然戳过来我会害羞的啦 😳"),
    (PetState.PEEKABOO, "捂住眼睛…找不到我~ 🙈"),
    (PetState.EXCITED, "元气满满！随时帮主人干活 ✨"),
    (PetState.WAVE, "嗨嗨~ 我一直都在桌面上陪着你哦 👋"),
    (PetState.CURIOUS, "歪头…主人是在叫真白吗？👀"),
    (PetState.SMUG, "哼哼，真白可是很靠谱的哦！"),
    (PetState.SURPRISED, "哇！吓了真白一跳呢~"),
]

_DAILY_COMPANION_STATES = {
    PetState.EAT,
    PetState.DRINK_TEA,
    PetState.READ_BOOK,
    PetState.MUSIC,
    PetState.STRETCH,
    PetState.PEEKABOO,
    PetState.CURIOUS,
}

_INTERRUPTIBLE_FOR_CODING = {
    PetState.IDLE,
    PetState.CURIOUS,
    PetState.READ_BOOK,
    PetState.MUSIC,
    PetState.THINKING_MUSE,
    PetState.EAT,
    PetState.DRINK_TEA,
    PetState.STRETCH,
    PetState.PEEKABOO,
}

_AMBIENT_INTERVALS = {
    "off": (999999, 999999),
    "low": (40, 70),
    "medium": (14, 26),
    "high": (7, 14),
}


class BehaviorManager(QObject):
    """用低功耗定时器管理桌宠自主生活节律、场景/打字感知与趣味交互。"""

    def __init__(
        self,
        state_machine: StateMachine,
        break_minutes: int = 45,
        idle_to_sleep_seconds: int = 180,
        auto_wander: bool = True,
        ambient_level: str = "medium",
        lock_position: bool = False,
        context_sensing: bool = True,
        state_change_bubble: bool = True,
        window=None,
        parent=None,
    ):
        super().__init__(parent)
        self.state = state_machine
        self.window = window
        self.break_seconds = max(0, int(break_minutes)) * 60
        self.idle_to_sleep_seconds = max(0, int(idle_to_sleep_seconds))
        self.auto_wander = bool(auto_wander)
        self.ambient_level = ambient_level if ambient_level in _AMBIENT_INTERVALS else "medium"
        self.lock_position = bool(lock_position)
        self.context_sensing = bool(context_sensing)
        self.state_change_bubble = bool(state_change_bubble)

        now = time.monotonic()
        self._last_active_ts = now
        self._last_break_ts = now
        self._next_ambient_ts = now + self._pick_ambient_delay()
        self._loop_action_until = 0.0
        self._ambient_loop_state: PetState | None = None
        self._last_ambient_state: PetState | None = None
        self._last_played_at: dict[PetState, float] = {}
        self._click_times: list[float] = []
        self._poke_idx = 0

        # 打字与场景感知状态（纯时间戳+键鼠活动布尔状态，零键盘内容记录）
        self._prev_input_tick: int | None = _get_last_input_tick()
        self._prev_cursor_pos: tuple[int, int] | None = _get_cursor_pos()
        _has_typing_key_activity()
        self._typing_streak = 0
        self._last_typing_ts = 0.0
        self._coding_active = False
        self._coding_started_at = 0.0
        self._coding_cooldown_until = 0.0
        self._coding_idle_break_sec = 3.0

        # 巡逻控制变量
        self._wandering = False
        self._wander_target_x = 0
        self._wander_speed = 2.5

        self._check_timer = QTimer(self)
        self._check_timer.setInterval(2000)
        self._check_timer.timeout.connect(self._on_check)

        self._sense_timer = QTimer(self)
        self._sense_timer.setInterval(400)
        self._sense_timer.timeout.connect(self._on_sense_tick)

        self._wander_timer = QTimer(self)
        self._wander_timer.setInterval(33)
        self._wander_timer.timeout.connect(self._step_wander)

    def _pick_ambient_delay(self) -> float:
        lo, hi = _AMBIENT_INTERVALS.get(self.ambient_level, (14, 26))
        return random.uniform(lo, hi)

    def apply_config(self, config):
        """热更新配置参数。"""
        self.break_seconds = max(0, int(config.get("break_minutes", 45))) * 60
        self.idle_to_sleep_seconds = max(0, int(config.get("idle_to_sleep_seconds", 180)))
        self.auto_wander = bool(config.get("auto_wander", True))
        lvl = str(config.get("ambient_level", "medium") or "medium").lower()
        self.ambient_level = lvl if lvl in _AMBIENT_INTERVALS else "medium"
        self.lock_position = bool(config.get("lock_position", False))
        self.context_sensing = bool(config.get("context_sensing", True))
        self.state_change_bubble = bool(config.get("state_change_bubble", True))
        if not self.auto_wander or self.lock_position:
            self.stop_wander(restore_idle=False)
        self._next_ambient_ts = time.monotonic() + self._pick_ambient_delay()

    def start(self):
        now = time.monotonic()
        self._last_active_ts = now
        self._last_break_ts = now
        if self.ambient_level == "off":
            self._next_ambient_ts = now + self._pick_ambient_delay()
        else:
            self._next_ambient_ts = now + random.uniform(7.0, 14.0)
        self._prev_input_tick = _get_last_input_tick()
        self._prev_cursor_pos = _get_cursor_pos()
        _has_typing_key_activity()
        self._check_timer.start()
        self._sense_timer.start()

    def stop(self):
        self.stop_wander(restore_idle=False)
        if self._check_timer.isActive():
            self._check_timer.stop()
        if self._sense_timer.isActive():
            self._sense_timer.stop()

    def notify_activity(self):
        """用户发生任意主动交互（点击、拖动、聊天、点播）时刷新活跃计时并停下巡逻。"""
        now = time.monotonic()
        self._last_active_ts = now
        self._loop_action_until = 0.0
        self._ambient_loop_state = None
        self._coding_active = False
        self._typing_streak = 0
        self._next_ambient_ts = now + self._pick_ambient_delay()
        if self._wandering:
            self.stop_wander(restore_idle=False)
        if self.state.state == PetState.SLEEP:
            if not self.state.to(PetState.STRETCH):
                self.state.to(PetState.IDLE)
        elif self.state.state == PetState.SLEEPY:
            self.state.to(PetState.IDLE)

    def handle_poke(self) -> tuple[PetState, str]:
        """处理左键戳一下桌宠：轮换俏皮动作；3 秒内连戳 >= 5 次触发鼓腮生气彩蛋。"""
        self.notify_activity()
        now = time.monotonic()
        self._click_times = [t for t in self._click_times if now - t <= 3.0]
        self._click_times.append(now)

        if len(self._click_times) >= 5:
            self._click_times.clear()
            self.state.to(PetState.ANGRY)
            return PetState.ANGRY, "哼！一直戳我干嘛呀，鼓起腮帮子生气啦！( `^´ )"

        st, line = _POKE_REACTIONS[self._poke_idx % len(_POKE_REACTIONS)]
        self._poke_idx += 1
        self.state.to(st)
        return st, line

    def stop_wander(self, restore_idle: bool = True):
        """立刻停止桌面巡逻并恢复正面朝向。"""
        if self._wander_timer.isActive():
            self._wander_timer.stop()
        was_wandering = self._wandering
        self._wandering = False
        if self.window is not None and hasattr(self.window, "set_flipped"):
            self.window.set_flipped(False)
        if restore_idle and was_wandering and self.state.state in (PetState.WALK, PetState.RUN):
            self.state.to(PetState.IDLE)

    def _start_wander(self) -> bool:
        """在当前屏幕可用宽度内选一个目标点，散步走过去。"""
        if self.window is None or not self.window.isVisible():
            return False
        if not self.auto_wander or self.lock_position:
            return False
        screen = self.window.screen().availableGeometry()
        win_w = self.window.width()
        min_x = screen.left() + 10
        max_x = max(min_x, screen.right() - win_w - 10)
        if max_x - min_x < 140:
            return False

        cur_x = self.window.x()
        candidates = [random.randint(min_x, max_x) for _ in range(5)]
        target_x = max(candidates, key=lambda cx: abs(cx - cur_x))
        if abs(target_x - cur_x) < 110:
            return False

        use_run = abs(target_x - cur_x) > 360 and random.random() < 0.35
        move_state = PetState.RUN if use_run else PetState.WALK
        if not self.state.to(move_state):
            return False

        self._wandering = True
        self._wander_target_x = target_x
        self._wander_speed = 4.6 if use_run else 2.3
        going_right = target_x > cur_x
        if hasattr(self.window, "set_flipped"):
            self.window.set_flipped(going_right)
        self._wander_timer.start()
        log.info("开始桌面巡逻: %s -> x=%s (flipped=%s)", move_state.value, target_x, going_right)
        return True

    def _step_wander(self):
        if not self._wandering or self.window is None or not self.window.isVisible():
            self.stop_wander(restore_idle=True)
            return
        if self.lock_position or not self.auto_wander or self.state.state not in (PetState.WALK, PetState.RUN):
            self.stop_wander(restore_idle=False)
            return

        cur_x = self.window.x()
        cur_y = self.window.y()
        diff = self._wander_target_x - cur_x
        if abs(diff) <= self._wander_speed:
            self.window.move(self._wander_target_x, cur_y)
            bus.emit(EVENT_MOVED)
            self.stop_wander(restore_idle=True)
            self._next_ambient_ts = time.monotonic() + self._pick_ambient_delay()
            return

        step = self._wander_speed if diff > 0 else -self._wander_speed
        self.window.move(int(round(cur_x + step)), cur_y)
        bus.emit(EVENT_MOVED)

    def _on_sense_tick(self):
        """400ms 级隐私安全打字感知：仅对真实打字按键触发 coding，彻底屏蔽鼠标滚轮/点击/晃动误判。"""
        if not self.context_sensing or self.ambient_level == "off":
            return

        now = time.monotonic()
        cur_tick = _get_last_input_tick()
        cur_pos = _get_cursor_pos()

        tick_changed = (
            cur_tick is not None
            and self._prev_input_tick is not None
            and cur_tick != self._prev_input_tick
        )
        self._prev_input_tick = cur_tick
        self._prev_cursor_pos = cur_pos

        has_typing_keys = _has_typing_key_activity()
        typing_detected = tick_changed and has_typing_keys

        if typing_detected:
            self._last_typing_ts = now
            self._typing_streak = min(10, self._typing_streak + 1)
            self._last_active_ts = now
        else:
            self._typing_streak = max(0, self._typing_streak - 1)

        if (
            self._typing_streak >= 2
            and not self._coding_active
            and self.state.state in _INTERRUPTIBLE_FOR_CODING
            and now >= self._coding_cooldown_until
            and not self._wandering
        ):
            if self.state.to(PetState.CODING):
                self._coding_active = True
                self._coding_started_at = now
                self._ambient_loop_state = None
                self._loop_action_until = 0.0
                self._last_ambient_state = PetState.CODING
                self._last_played_at[PetState.CODING] = now
                log.info("感知到连续键盘输入，真白切换至陪写代码（coding）")
                return

        if self._coding_active:
            if self.state.state != PetState.CODING:
                self._coding_active = False
            elif now - self._last_typing_ts >= self._coding_idle_break_sec:
                self._coding_active = False
                self._typing_streak = 0
                self._coding_cooldown_until = now + 3.0
                if now - self._coding_started_at >= 25.0 and random.random() < 0.35:
                    if not self.state.to(PetState.STRETCH):
                        self.state.to(PetState.IDLE)
                else:
                    self.state.to(PetState.IDLE)
                self._next_ambient_ts = now + self._pick_ambient_delay()
                log.info("键盘停顿超过 %.1f 秒，及时退出 coding 返回待机", self._coding_idle_break_sec)
            elif now - self._coding_started_at >= 60.0:
                self._coding_active = False
                self._typing_streak = 0
                self._coding_cooldown_until = now + 10.0
                if not self.state.to(PetState.STRETCH):
                    self.state.to(PetState.IDLE)

    def _pick_weighted_ambient(self, now: float, app_kind: str = "other") -> tuple[PetState, str]:
        """基于久未播放时间、昼夜时段和当前前台窗口，均衡抽取下一步陪伴动作。"""
        pool = [
            item
            for item in _AMBIENT_ACTIONS
            if item[0] != self._last_ambient_state
            and not (self.context_sensing and item[0] == PetState.CODING)
        ]
        if not pool:
            pool = list(_AMBIENT_ACTIONS)

        hour = datetime.datetime.now().hour
        weights: list[float] = []
        for st, _ in pool:
            last_t = self._last_played_at.get(st)
            if last_t is None:
                w = 2.6
            else:
                age = now - last_t
                w = 2.1 if age >= 180.0 else (1.3 if age >= 60.0 else 0.35)

            if st in _DAILY_COMPANION_STATES:
                w *= 1.6
            elif st == PetState.CODING:
                w *= 0.15
            elif st == PetState.THINKING_MUSE:
                w *= 0.65
            else:
                w *= 0.85

            if 7 <= hour <= 10 and st in (PetState.WAVE, PetState.STRETCH, PetState.DRINK_TEA):
                w *= 1.5
            elif 11 <= hour <= 13 and st in (PetState.EAT, PetState.DRINK_TEA):
                w *= 1.6
            elif 14 <= hour <= 18 and st in (PetState.READ_BOOK, PetState.STRETCH, PetState.CURIOUS):
                w *= 1.4
            elif 19 <= hour <= 22 and st in (PetState.MUSIC, PetState.EAT, PetState.PEEKABOO, PetState.SMUG, PetState.EXCITED):
                w *= 1.4
            elif (hour >= 23 or hour <= 4) and st in (PetState.DRINK_TEA, PetState.STRETCH, PetState.READ_BOOK):
                w *= 1.5

            if self.context_sensing:
                if app_kind == "music" and st == PetState.MUSIC:
                    w *= 3.0
                elif app_kind == "read" and st in (PetState.READ_BOOK, PetState.DRINK_TEA):
                    w *= 2.4
                elif app_kind == "code" and st == PetState.CURIOUS:
                    w *= 1.8

            weights.append(max(0.05, w))

        return random.choices(pool, weights=weights, k=1)[0]

    def _on_check(self):
        now = time.monotonic()

        # 1. 循环类日常动作超时自动回归 IDLE（只结束我们发起的日常循环态，不打断 AI 思考或拖拽）
        if self._loop_action_until > 0 and now >= self._loop_action_until:
            expected_loop = self._ambient_loop_state
            self._loop_action_until = 0.0
            self._ambient_loop_state = None
            if expected_loop is not None and self.state.state == expected_loop:
                self.state.to(PetState.IDLE)
                self._next_ambient_ts = now + self._pick_ambient_delay()

        # 2. 空闲太久 -> 先打哈欠犯困 (sleepy)，播完 8 秒自动进深睡 (sleep)
        idle_elapsed = now - self._last_active_ts
        if (
            self.idle_to_sleep_seconds > 0
            and self.state.state == PetState.IDLE
            and idle_elapsed >= self.idle_to_sleep_seconds
        ):
            if self.state.to(PetState.SLEEPY):
                log.info("桌宠空闲超时，先犯困打哈欠后进入深睡")
                if self.state_change_bubble:
                    bus.emit(EVENT_SKILL_RESULT, text="🥱 有点困啦，主人忙完记得叫醒我哦~")
                return

        # 3. 空闲日常生态：随机巡逻走动或按权重轮换做一个陪伴小动作
        if (
            self.ambient_level != "off"
            and self.state.state == PetState.IDLE
            and now >= self._next_ambient_ts
            and not self._wandering
        ):
            self._next_ambient_ts = now + self._pick_ambient_delay()
            if self.auto_wander and not self.lock_position and random.random() < 0.22:
                if self._start_wander():
                    return

            app_kind = _classify_window_title(_get_foreground_title()) if self.context_sensing else "other"
            st, text = self._pick_weighted_ambient(now, app_kind=app_kind)
            if self.state.to(st):
                self._last_ambient_state = st
                self._last_played_at[st] = now
                meta = STATE_META.get(st, {})
                if meta.get("loop"):
                    self._ambient_loop_state = st
                    self._loop_action_until = now + random.uniform(10.0, 15.0)
                else:
                    self._ambient_loop_state = None
                if self.state_change_bubble and text and random.random() < 0.45:
                    bus.emit(EVENT_SKILL_RESULT, text=text)

        # 4. 久坐休息提醒（break_minutes 设为 0 可关闭）
        if self.break_seconds > 0 and (now - self._last_break_ts) >= self.break_seconds:
            self._last_break_ts = now
            if self.state.state == PetState.IDLE:
                self.state.to(PetState.STRETCH)
            bus.emit(EVENT_SKILL_RESULT, text="☕ 已经坐了好久啦，起来喝口水、活动下肩膀吧！")
