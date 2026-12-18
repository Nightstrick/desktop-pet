"""后台多并发倒计时服务 —— 支持同时运行多个命名倒计时并跨线程安全调用。"""
import threading
from typing import Optional

from PySide6.QtCore import QObject, QThread, QTimer, Signal

from pet.core.event_bus import bus, EVENT_TIMER_DONE, EVENT_TIMER_TICK
from pet.core.logging import log


class TimerService(QObject):
    """管理单条或多条并发命名倒计时，支持从 AgentWorker 子线程安全启动与取消。"""

    _add_requested = Signal(str, int, str)
    _cancel_requested = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._lock = threading.RLock()
        self._seq = 0
        self._timers: dict[str, dict] = {}
        self._primary_id: Optional[str] = None

        self._tick_timer = QTimer(self)
        self._tick_timer.setInterval(1000)
        self._tick_timer.timeout.connect(self._handle_tick)

        self._add_requested.connect(self._add_in_owner_thread)
        self._cancel_requested.connect(self._cancel_in_owner_thread)

    @property
    def running(self) -> bool:
        with self._lock:
            return bool(self._timers) and self._tick_timer.isActive()

    @property
    def remaining(self) -> int:
        with self._lock:
            if not self._timers:
                return 0
            if self._primary_id and self._primary_id in self._timers:
                return self._timers[self._primary_id]["left"]
            first = next(iter(self._timers.values()))
            return first["left"]

    @property
    def total(self) -> int:
        with self._lock:
            if not self._timers:
                return 0
            if self._primary_id and self._primary_id in self._timers:
                return self._timers[self._primary_id]["total"]
            first = next(iter(self._timers.values()))
            return first["total"]

    def start(self, seconds: int, label: str = "倒计时"):
        """兼容老接口：启动或重置主倒计时。"""
        secs = max(1, int(seconds))
        with self._lock:
            self._timers["default"] = {
                "id": "default",
                "label": label or "倒计时",
                "total": secs,
                "left": secs,
                "paused": False,
            }
            self._primary_id = "default"
        if QThread.currentThread() is self.thread():
            if not self._tick_timer.isActive():
                self._tick_timer.start()
            log.info("【倒计时服务】已启动: %s (%s 秒)", label, secs)
        else:
            self._add_requested.emit("default", secs, label or "倒计时")

    def add_timer(self, seconds: int, label: str = "倒计时") -> str:
        """新增一条并发命名倒计时，返回 timer_id。"""
        secs = max(1, int(seconds))
        clean_label = (label or "倒计时").strip() or "倒计时"
        with self._lock:
            self._seq += 1
            timer_id = f"t{self._seq}"
            self._timers[timer_id] = {
                "id": timer_id,
                "label": clean_label,
                "total": secs,
                "left": secs,
                "paused": False,
            }
            if self._primary_id is None or self._primary_id not in self._timers:
                self._primary_id = timer_id

        if QThread.currentThread() is self.thread():
            if not self._tick_timer.isActive():
                self._tick_timer.start()
            log.info("【倒计时服务】已新增 %s: %s (%s 秒)", timer_id, clean_label, secs)
        else:
            self._add_requested.emit(timer_id, secs, clean_label)
        return timer_id

    def _add_in_owner_thread(self, timer_id: str, seconds: int, label: str):
        with self._lock:
            if timer_id not in self._timers:
                self._timers[timer_id] = {
                    "id": timer_id,
                    "label": label,
                    "total": max(1, int(seconds)),
                    "left": max(1, int(seconds)),
                    "paused": False,
                }
            if self._primary_id is None:
                self._primary_id = timer_id
        if not self._tick_timer.isActive():
            self._tick_timer.start()
        log.info("【倒计时服务】已启动 %s: %s (%s 秒)", timer_id, label, seconds)

    def list_timers(self) -> list[dict]:
        """返回当前所有运行中的倒计时快照列表。"""
        with self._lock:
            return [dict(item) for item in self._timers.values()]

    def toggle_pause(self, timer_id: Optional[str] = None) -> Optional[bool]:
        """暂停或恢复指定（或主）倒计时，返回新的 paused 状态。"""
        with self._lock:
            tid = timer_id or self._primary_id or next(iter(self._timers), None)
            if not tid or tid not in self._timers:
                return None
            new_val = not bool(self._timers[tid].get("paused", False))
            self._timers[tid]["paused"] = new_val
            return new_val

    def add_seconds(self, timer_id: Optional[str] = None, delta_seconds: int = 300) -> Optional[dict]:
        """为运行中的倒计时快捷续时（例如 +5 分钟）。"""
        with self._lock:
            tid = timer_id or self._primary_id or next(iter(self._timers), None)
            if not tid or tid not in self._timers:
                return None
            delta = max(1, int(delta_seconds))
            self._timers[tid]["left"] += delta
            self._timers[tid]["total"] += delta
            return dict(self._timers[tid])

    def cancel_timer(self, timer_id: Optional[str] = None) -> bool:
        """取消指定 timer_id；传入 None 时取消全部。"""
        with self._lock:
            if not self._timers:
                return False
            if timer_id is None:
                key = "__ALL__"
                self._timers.clear()
                self._primary_id = None
            elif timer_id in self._timers:
                key = timer_id
                self._timers.pop(timer_id, None)
                if self._primary_id == timer_id:
                    self._primary_id = next(iter(self._timers), None)
            else:
                return False

        if QThread.currentThread() is self.thread():
            self._cancel_in_owner_thread(key)
        else:
            self._cancel_requested.emit(key)
        return True

    def cancel(self):
        """兼容老接口：取消所有倒计时。"""
        self.cancel_timer(None)

    def _cancel_in_owner_thread(self, key: str):
        with self._lock:
            if key == "__ALL__":
                self._timers.clear()
                self._primary_id = None
            elif key in self._timers:
                self._timers.pop(key, None)
            should_stop = not self._timers
        if should_stop and self._tick_timer.isActive():
            self._tick_timer.stop()
        log.info("【倒计时服务】已取消计时 (%s)", key)

    def _handle_tick(self):
        done_items: list[dict] = []
        primary_snap: Optional[dict] = None
        with self._lock:
            for tid, item in list(self._timers.items()):
                if item.get("paused"):
                    continue
                item["left"] -= 1
                if item["left"] <= 0:
                    done_items.append(dict(item))
                    self._timers.pop(tid, None)
            if self._primary_id and self._primary_id in self._timers:
                primary_snap = dict(self._timers[self._primary_id])
            elif self._timers:
                first_id = next(iter(self._timers))
                self._primary_id = first_id
                primary_snap = dict(self._timers[first_id])
            else:
                self._primary_id = None
            empty = not self._timers

        if primary_snap is not None:
            bus.emit(
                EVENT_TIMER_TICK,
                left=primary_snap["left"],
                total=primary_snap["total"],
                label=primary_snap["label"],
            )

        if empty and self._tick_timer.isActive():
            self._tick_timer.stop()

        for item in done_items:
            log.info("【倒计时服务】计时结束: %s (%s 秒)", item["label"], item["total"])
            bus.emit(
                EVENT_TIMER_DONE,
                seconds=item["total"],
                label=item["label"],
                timer_id=item["id"],
            )
