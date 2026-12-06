"""后台倒计时服务 —— 负责真正一秒一秒往下数，到点后往事件总线上发通知。"""
from PySide6.QtCore import QObject, QThread, QTimer, Signal

from pet.core.event_bus import bus, EVENT_TIMER_DONE, EVENT_TIMER_TICK
from pet.core.logging import log


class TimerService(QObject):
    """专门管倒计时的后台小管家。继承 QObject 是为了让 Qt 定时器有个"家"可以依托。"""

    _start_requested = Signal(int)
    _cancel_requested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._total_seconds = 0
        self._remaining_seconds = 0

        # 造一个每秒响一次的 Qt 闹钟；传入 self 表示"认 TimerService 当爹"，主服务销毁时它也自动跟着销毁
        self._tick_timer = QTimer(self)
        self._tick_timer.setInterval(1000)  # 1000 毫秒 = 每 1 秒跳一次
        self._tick_timer.timeout.connect(self._handle_tick)

        # 允许后台 QThread 通过信号安全地把启动/取消闹钟的指令投递回主线程
        self._start_requested.connect(self._start_in_owner_thread)
        self._cancel_requested.connect(self._cancel_in_owner_thread)

    # ---------------- 给外面查状态用的只读属性（加了 @property，像普通变量一样直接点出来看） ----------------
    @property
    def running(self) -> bool:
        """查看现在是不是正在倒计时。"""
        return self._tick_timer.isActive()

    @property
    def remaining(self) -> int:
        """查看现在还剩几秒。"""
        return self._remaining_seconds

    @property
    def total(self) -> int:
        """查看这次倒计时总共设了几秒。"""
        return self._total_seconds

    # ---------------- 给外面控制倒计时的按钮 ----------------
    def start(self, seconds: int):
        """开始一个新倒计时（支持从主线程或 AgentWorker 子线程安全调用）。"""
        secs = max(1, int(seconds))
        if QThread.currentThread() is self.thread():
            self._start_in_owner_thread(secs)
        else:
            self._start_requested.emit(secs)

    def _start_in_owner_thread(self, seconds: int):
        self._total_seconds = max(1, int(seconds))
        self._remaining_seconds = self._total_seconds
        # 启动每秒滴滴答答的闹钟
        self._tick_timer.start()
        log.info("【倒计时服务】已成功启动: 总计 %s 秒", self._total_seconds)

    def cancel(self):
        """中途取消倒计时，把剩下的秒数清零。"""
        if QThread.currentThread() is self.thread():
            self._cancel_in_owner_thread()
        else:
            self._cancel_requested.emit()

    def _cancel_in_owner_thread(self):
        if self._tick_timer.isActive():
            self._tick_timer.stop()
            self._remaining_seconds = 0
            log.info("【倒计时服务】任务已被主动取消")

    # ---------------- 内部方法：闹钟每响一次就减 1 秒 ----------------
    def _handle_tick(self):
        """每过 1 秒，Qt 会自动跑一次这个函数。"""
        self._remaining_seconds -= 1

        # 广播"走了一秒"（以后想在界面显示"还剩 xx 秒"就直接监听这个事件）
        bus.emit(EVENT_TIMER_TICK, left=self._remaining_seconds, total=self._total_seconds)

        # 数到 0 秒就停表，大喊一声"时间到啦！"
        if self._remaining_seconds <= 0:
            self._tick_timer.stop()
            log.info("【倒计时服务】计时结束: 触发完成事件 (%s 秒)", self._total_seconds)
            bus.emit(EVENT_TIMER_DONE, seconds=self._total_seconds)