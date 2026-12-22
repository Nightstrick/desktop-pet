from collections import defaultdict

from pet.core.logging import log, log_swallowed


class EventBus:
    def __init__(self):
        self._handlers = defaultdict(list)

    def on(self, event: str, fn):
        """订阅事件。"""
        self._handlers[event].append(fn)
        return fn

    def off(self, event: str, fn):
        """取消订阅。"""
        if fn in self._handlers.get(event, []):
            self._handlers[event].remove(fn)

    def emit(self, event: str, **data):
        """发布事件。任何一个监听者出错都不影响其他监听者。"""
        if not isinstance(event, str) or not event:
            return
        for fn in list(self._handlers.get(event, [])):
            try:
                fn(**data)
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
EVENT_TIMER_TICK = "timer.tick"               # 每秒钟报一次时：left, total
EVENT_TIMER_DONE = "timer.finished"           # 倒计时结束提醒：seconds, label
EVENT_SKILL_RESULT = "skill.result"           # 技能执行结果广播：text
EVENT_CONFIRM_REQUEST = "skill.confirm_req"   # 遇到危险操作时请求用户确认
EVENT_OPEN_CHAT = "app.open_chat"             # 打开桌宠对话输入框
EVENT_OPEN_CHAT_WINDOW = "app.open_chat_window"  # 打开连续对话窗口
EVENT_OPEN_NOTES = "app.open_notes"           # 打开日历与便签页面
EVENT_OPEN_TIMER = "app.open_timer"           # 打开专注计时浮窗
EVENT_START_SCREENSHOT = "app.start_screenshot"  # 启动区域框选截图遮罩
EVENT_MOVED = "pet.moved"                     # 桌宠窗口被移动
EVENT_DRAG_START = "pet.drag_start"           # 鼠标开始拖动桌宠
EVENT_DRAG_END = "pet.drag_end"               # 拖动松手结束
EVENT_ANIM_FINISHED = "pet.anim_finished"     # 单次动画播放到最后一帧（next_state）
EVENT_TOGGLE_CHAT = "app.toggle_chat"         # 双击小人开关对话输入框
EVENT_OPEN_SETTINGS = "app.open_settings"     # 打开设置界面
EVENT_CONFIG_CHANGED = "app.config_changed"   # 配置更新并保存
EVENT_PLAY_ANIMATION = "pet.play_animation"   # 手动点播某个动作动画
EVENT_CHAT_HISTORY_UPDATED = "agent.history_updated"  # 对话记忆/历史刷新
EVENT_NOTES_UPDATED = "notes.updated"         # 记事/待办/日程发生增删改
EVENT_TTS_STATE = "tts.state"                 # TTS 朗读状态变更：speaking(bool), emotion(str), text(str)
