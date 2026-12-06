import time

from PySide6.QtCore import QObject, QTimer

from pet.core import constants as C
from pet.core.event_bus import bus, EVENT_SKILL_RESULT
from pet.core.logging import log
from pet.core.state_machine import PetState, StateMachine


class BehaviorManager(QObject):
    """用低功耗定时器做主动陪伴，不抢资源。"""

    def __init__(self, state_machine: StateMachine, break_minutes: int = 45, parent=None):
        super().__init__(parent)
        self.state = state_machine
        self.break_seconds = max(0, int(break_minutes)) * 60
        self._last_active_ts = time.monotonic()
        self._last_break_ts = time.monotonic()

        # 每 5 秒醒来瞄一眼时间差（开销几乎为 0）
        self._check_timer = QTimer(self)
        self._check_timer.setInterval(5000)
        self._check_timer.timeout.connect(self._on_check)

    def start(self):
        self._last_active_ts = time.monotonic()
        self._last_break_ts = time.monotonic()
        self._check_timer.start()

    def stop(self):
        if self._check_timer.isActive():
            self._check_timer.stop()

    def notify_activity(self):
        """只要用户点过、拖过、或聊过天，就刷新活跃时间；如果在睡觉就叫醒它。"""
        self._last_active_ts = time.monotonic()
        if self.state.state == PetState.SLEEP:
            self.state.to(PetState.IDLE)

    def _on_check(self):
        now = time.monotonic()

        # 1. 空闲超过阈值且当前正在发呆 → 切去打瞌睡状态
        idle_elapsed = now - self._last_active_ts
        if self.state.state == PetState.IDLE and idle_elapsed >= C.IDLE_TO_SLEEP_SECONDS:
            if self.state.to(PetState.SLEEP):
                log.info("桌宠长时间空闲，进入打瞌睡状态")
                bus.emit(EVENT_SKILL_RESULT, text="zzZ… 主人忙完记得叫醒我呀~")

        # 2. 久坐休息提醒（可通过配置的 break_minutes 控制，设成 0 即关闭）
        if self.break_seconds > 0 and (now - self._last_break_ts) >= self.break_seconds:
            self._last_break_ts = now
            bus.emit(EVENT_SKILL_RESULT, text="☕ 已经坐了好久啦，起来喝口水、活动下脖子吧！")