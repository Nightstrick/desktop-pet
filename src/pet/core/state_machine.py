from enum import Enum

from pet.core.event_bus import bus, EVENT_STATE_CHANGED
from pet.core.logging import log


class PetState(Enum):  # 继承Enum类；Enum的独特作用：1.只读 2.校验，根据值拿到变量名 3.便于遍历状态 4.有了自己的类型名
    IDLE = "idle"      # 待机
    HAPPY = "happy"    # 被点击后的开心
    DRAG = "drag"      # 正在被拖
    SLEEP = "sleep"    # 长时间无操作
#  把状态设置成内部变量，有效防止状态多时打错字

# 允许的转换表：{当前状态: 能去哪些状态}
ALLOWED = {
    PetState.IDLE:  {PetState.HAPPY, PetState.DRAG, PetState.SLEEP},
    PetState.HAPPY: {PetState.IDLE, PetState.DRAG},
    PetState.DRAG:  {PetState.IDLE},
    PetState.SLEEP: {PetState.IDLE, PetState.DRAG},
}


class StateMachine:
    def __init__(self, initial=PetState.IDLE):
        self._state = initial

    @property   #把函数伪装成变量 .state只读状态，to函数里改_state才能修改
    def state(self) -> PetState:
        return self._state

    def can(self, target: PetState) -> bool:
        return target in ALLOWED.get(self._state, set())

    def to(self, target: PetState) -> bool:
        """切换状态；不允许的转换直接拒绝(返回 False)。"""
        if target == self._state:
            return True
        if not self.can(target):
            log.warning("状态机拒绝: %s -> %s", self._state.value, target.value)
            return False
        old = self._state
        self._state = target
        log.info("状态: %s -> %s", old.value, target.value)
        bus.emit(EVENT_STATE_CHANGED, old=old.value, new=target.value, state=target)
        return True