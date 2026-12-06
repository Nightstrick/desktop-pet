from collections import defaultdict   #高级字典，空的时候不会报错

from pet.core.logging import log, log_swallowed
class EventBus:
    def __init__(self):
        self._handlers = defaultdict(list)

    def on(self, event: str, fn):
        """订阅事件"""
        self._handlers[event].append(fn) #一个事件对应多个行动函数
        return fn

    def off(self, event: str, fn):
        """取消订阅"""
        if fn in self._handlers.get(event, []):
            self._handlers[event].remove(fn)

    def emit(self, event: str, **data):
        """发布事件。任何一个监听者出错都不影响其他监听者。"""
        # 防御检查：如果事件名字不是字符串或者是空串，直接不理
        if not isinstance(event, str) or not event:       #isinstance:判断对象是不是对应的数据类型
            return
        for fn in list(self._handlers.get(event, [])):    #用get防止污染字典挤占内存    
            try:
                fn(**data)  #执行函数，括号内传参 #传字典，键匹配参数，键的值传给函数 **：传参时是打包，函数内用于解包
            except Exception as exc:
                log_swallowed(f"event_bus.emit({event})", exc)
        log.debug("事件: %s %s", event, data)

    def clear(self):
        self._handlers.clear()
# 全局唯一的实例 —— 全项目共用这一个
bus = EventBus()

# 事件名集中定义，避免各处手打字符串打错
EVENT_STATE_CHANGED = "pet.state_changed"
EVENT_CLICKED = "pet.clicked"
EVENT_DRAGGED = "pet.dragged"
EVENT_TOGGLE_VISIBLE = "app.toggle_visible"
EVENT_REQUEST_QUIT = "app.quit_requested"
EVENT_TIMER_TICK = "timer.tick"               # 每秒钟报一次时：附带参数 left=还剩几秒, total=总秒数
EVENT_TIMER_DONE = "timer.finished"           # 倒计时结束提醒：附带参数 seconds=总秒数
EVENT_SKILL_RESULT = "skill.result"           # 技能执行结果广播：附带参数 text=要弹出的文字
EVENT_CONFIRM_REQUEST = "skill.confirm_req"   # 遇到危险操作时，发事件请求用户确认
EVENT_OPEN_CHAT = "app.open_chat"             # 打开桌宠对话输入框
EVENT_MOVED = "pet.moved"                     # 桌宠窗口被拖动改变了位置
EVENT_DRAG_START = "pet.drag_start"       # 鼠标开始拖动桌宠
EVENT_DRAG_END = "pet.drag_end"           # 拖动松手结束
EVENT_ANIM_FINISHED = "pet.anim_finished" # 单次动画播放到最后一帧（附带 next_state）
EVENT_TOGGLE_CHAT = "app.toggle_chat"     # 双击小人开关对话输入框
