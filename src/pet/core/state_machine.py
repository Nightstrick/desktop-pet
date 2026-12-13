"""24 动作状态枚举、元数据描述与有机状态转换状态机。"""
from enum import Enum

from pet.core.event_bus import bus, EVENT_STATE_CHANGED
from pet.core.logging import log


class PetState(Enum):
    """桌宠全部 26 套动作状态（另有 walk/run 水平镜像朝右共 28 种视觉表现）。"""

    # 待机与休息
    IDLE = "idle"
    SLEEPY = "sleepy"
    CURIOUS = "curious"
    SLEEP = "sleep"

    # 情绪与反馈
    SHY = "shy"
    HAPPY = "happy"
    ANGRY = "angry"
    SURPRISED = "surprised"
    SAD = "sad"
    THINKING = "thinking"
    THINKING_PONDER = "thinking_ponder"
    THINKING_MUSE = "thinking_muse"
    SMUG = "smug"
    EXCITED = "excited"

    # 对话与移动
    SPEAKING = "speaking"
    WALK = "walk"
    RUN = "run"

    # 日常陪伴与互动
    EAT = "eat"
    MUSIC = "music"
    DRAG = "drag"
    CODING = "coding"
    WAVE = "wave"
    STRETCH = "stretch"
    DRINK_TEA = "drink_tea"
    READ_BOOK = "read_book"
    PEEKABOO = "peekaboo"


# 动作元数据：供设置界面“动作剧场”、右键菜单、Agent 情绪反馈及自主行为共用
STATE_META: dict[PetState, dict] = {
    PetState.IDLE: {"label": "常态待机", "category": "待机与休息", "emoji": "🌸", "loop": True, "duration_ms": 0},
    PetState.SLEEPY: {"label": "犯困打哈欠", "category": "待机与休息", "emoji": "🥱", "loop": False, "duration_ms": 8000},
    PetState.CURIOUS: {"label": "好奇张望", "category": "待机与休息", "emoji": "👀", "loop": False, "duration_ms": 6000},
    PetState.SLEEP: {"label": "蜷缩深睡", "category": "待机与休息", "emoji": "💤", "loop": True, "duration_ms": 0},

    PetState.HAPPY: {"label": "开心雀跃", "category": "情绪反应", "emoji": "😄", "loop": False, "duration_ms": 6000},
    PetState.SHY: {"label": "脸红害羞", "category": "情绪反应", "emoji": "😳", "loop": False, "duration_ms": 6000},
    PetState.ANGRY: {"label": "鼓腮生气", "category": "情绪反应", "emoji": "😤", "loop": False, "duration_ms": 6000},
    PetState.SURPRISED: {"label": "惊讶一跳", "category": "情绪反应", "emoji": "😲", "loop": False, "duration_ms": 6000},
    PetState.SAD: {"label": "委屈失落", "category": "情绪反应", "emoji": "🥺", "loop": False, "duration_ms": 6000},
    PetState.THINKING: {"label": "托腮思考", "category": "情绪反应", "emoji": "🤔", "loop": True, "duration_ms": 15000},
    PetState.THINKING_PONDER: {"label": "抱臂沉思", "category": "情绪反应", "emoji": "🧐", "loop": True, "duration_ms": 15000},
    PetState.THINKING_MUSE: {"label": "背手望天", "category": "情绪反应", "emoji": "💭", "loop": True, "duration_ms": 15000},
    PetState.SMUG: {"label": "得意叉腰", "category": "情绪反应", "emoji": "😏", "loop": False, "duration_ms": 6000},
    PetState.EXCITED: {"label": "兴奋期待", "category": "情绪反应", "emoji": "✨", "loop": False, "duration_ms": 6000},

    PetState.SPEAKING: {"label": "开口说话", "category": "对话与移动", "emoji": "💬", "loop": True, "duration_ms": 4500},
    PetState.WALK: {"label": "散步走动", "category": "对话与移动", "emoji": "🚶", "loop": True, "duration_ms": 8000},
    PetState.RUN: {"label": "轻快小跑", "category": "对话与移动", "emoji": "🏃", "loop": True, "duration_ms": 6000},

    PetState.WAVE: {"label": "挥手招呼", "category": "日常陪伴", "emoji": "👋", "loop": False, "duration_ms": 6000},
    PetState.STRETCH: {"label": "伸个懒腰", "category": "日常陪伴", "emoji": "🙆", "loop": False, "duration_ms": 6000},
    PetState.EAT: {"label": "吃小饼干", "category": "日常陪伴", "emoji": "🍪", "loop": False, "duration_ms": 6000},
    PetState.DRINK_TEA: {"label": "捧杯喝茶", "category": "日常陪伴", "emoji": "🍵", "loop": False, "duration_ms": 6000},
    PetState.READ_BOOK: {"label": "静心看书", "category": "日常陪伴", "emoji": "📖", "loop": True, "duration_ms": 15000},
    PetState.CODING: {"label": "陪你敲代码", "category": "日常陪伴", "emoji": "💻", "loop": True, "duration_ms": 18000},
    PetState.MUSIC: {"label": "戴耳机听歌", "category": "日常陪伴", "emoji": "🎵", "loop": True, "duration_ms": 16000},
    PetState.PEEKABOO: {"label": "捂脸躲猫猫", "category": "日常陪伴", "emoji": "🙈", "loop": False, "duration_ms": 6000},
    PetState.DRAG: {"label": "提溜浮空", "category": "日常陪伴", "emoji": "🎈", "loop": True, "duration_ms": 0},
}

_ALL_STATES = set(PetState)
_ACTIVE_TARGETS = _ALL_STATES - {PetState.SLEEP, PetState.SLEEPY}

# 有机状态转换表：
# - 待机 IDLE 可自由进入任何动作
# - 睡眠 SLEEP 只能醒来到 IDLE / STRETCH / SURPRISED / DRAG / THINKING
# - 犯困 SLEEPY 只能进 SLEEP，或被唤醒到 IDLE / DRAG / THINKING / SPEAKING
# - 其余活跃动作之间可平滑切换，但不能跳过 IDLE 直接跳进 SLEEP / SLEEPY
ALLOWED: dict[PetState, set[PetState]] = {}
for _st in _ALL_STATES:
    if _st == PetState.IDLE:
        ALLOWED[_st] = _ALL_STATES - {PetState.IDLE}
    elif _st == PetState.SLEEP:
        ALLOWED[_st] = {
            PetState.IDLE,
            PetState.STRETCH,
            PetState.SURPRISED,
            PetState.DRAG,
            PetState.THINKING,
            PetState.THINKING_PONDER,
            PetState.THINKING_MUSE,
            PetState.SPEAKING,
        }
    elif _st == PetState.SLEEPY:
        ALLOWED[_st] = {
            PetState.SLEEP,
            PetState.IDLE,
            PetState.DRAG,
            PetState.THINKING,
            PetState.THINKING_PONDER,
            PetState.THINKING_MUSE,
            PetState.SPEAKING,
            PetState.STRETCH,
        }
    elif _st == PetState.DRAG:
        ALLOWED[_st] = {
            PetState.IDLE,
            PetState.HAPPY,
            PetState.SURPRISED,
            PetState.ANGRY,
        }
    else:
        ALLOWED[_st] = _ACTIVE_TARGETS - {_st}


def parse_pet_state(name: str, default: PetState = PetState.IDLE) -> PetState:
    """安全把字符串转成 PetState，不认识时回退默认状态。"""
    key = str(name or "").strip().lower()
    for st in PetState:
        if st.value == key:
            return st
    return default


class StateMachine:
    def __init__(self, initial: PetState = PetState.IDLE):
        self._state = initial

    @property
    def state(self) -> PetState:
        return self._state

    def can(self, target: PetState) -> bool:
        return target in ALLOWED.get(self._state, set())

    def to(self, target: PetState) -> bool:
        """受约束切换状态；不允许的转换返回 False。"""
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

    def force_to(self, target: PetState) -> bool:
        """强制切换状态（专供设置界面“动作剧场”手动点播调试）。"""
        old = self._state
        self._state = target
        log.info("状态(剧场点播): %s -> %s", old.value, target.value)
        bus.emit(EVENT_STATE_CHANGED, old=old.value, new=target.value, state=target)
        return True
