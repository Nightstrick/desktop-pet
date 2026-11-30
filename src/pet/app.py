from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication
from pet.core.config import Config
from pet.core import constants as C
from pet.core.event_bus import (
    bus, EVENT_CLICKED, EVENT_STATE_CHANGED,
    EVENT_TOGGLE_VISIBLE, EVENT_REQUEST_QUIT,
)
import pet.skills.builtin
from pet.core.logging import log, setup_logging
from pet.core.state_machine import StateMachine, PetState
from pet.paths import SPRITES,CONFIG
from pet.ui.pet_window import PetWindow
from pet.ui.tray import Tray

class PetApp:
    def __init__(self):
        setup_logging()
        log.info("启动桌宠")

        self.window = PetWindow(fps=C.DEFAULT_FPS)
        self.state = StateMachine(PetState.IDLE)
        self.config = Config(CONFIG)
        self.tray = Tray(                                          # 👈 顺便把 tray 也补上！
            self.window,
            on_toggle_visible=self.toggle_window,
            on_quit=self.quit,
        ) 

        # ===== 接线：谁发事件、谁响应 =====
        bus.on(EVENT_CLICKED, self._on_clicked)
        bus.on(EVENT_STATE_CHANGED, self._on_state_changed)
        bus.on(EVENT_TOGGLE_VISIBLE, lambda **kw: self.toggle_window())
        bus.on(EVENT_REQUEST_QUIT, lambda **kw: self.quit())

        # ===== 恢复上次的位置 =====
        self._restore_position()

        # ---------- 配置 ----------
    def _restore_position(self):
        x, y = self.config.get("x"), self.config.get("y")
        if x is not None and y is not None:
            self.window.move(int(x), int(y))
            log.info("恢复位置 (%s, %s)", x, y)

    def _save_position(self):
        self.config.set("x", self.window.x())
        self.config.set("y", self.window.y())
        self.config.save()
        log.info("保存位置 (%s, %s)", self.window.x(), self.window.y())

    # ---- 事件响应 ----
    def _on_clicked(self, **kw):
        """被点击 → 切到 happy，1 秒后回 idle"""
        if self.state.to(PetState.HAPPY):
            QTimer.singleShot(
                C.HAPPY_DURATION_MS,
                lambda: self.state.to(PetState.IDLE),
            )

    def _on_state_changed(self, new, **kw):
        """状态变了 :换对应动画"""
        self.window.load_animation(SPRITES / new)

    # ---------- 显示 / 隐藏 ----------
    def toggle_window(self):
        if self.window.isVisible():
            self.window.hide()
            log.info("隐藏")
        else:
            self.window.show()
            self.window.raise_()
            log.info("显示")

    # ---- 生命周期 ----
    def start(self):
        self.window.show()
        self.window.raise_()
        self.window.activateWindow()
        self.tray.show()

    def quit(self):
        log.info("退出")
        self._save_position()
        self.tray.hide()
        self.window.close()
        QApplication.quit()