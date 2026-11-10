from PySide6.QtCore import QTimer

from pet.core import constants as C
from pet.core.event_bus import bus, EVENT_CLICKED, EVENT_STATE_CHANGED
from pet.core.logging import log, setup_logging
from pet.core.state_machine import StateMachine, PetState
from pet.paths import SPRITES
from pet.ui.pet_window import PetWindow


class PetApp:
    def __init__(self):
        setup_logging()
        log.info("启动桌宠")

        self.window = PetWindow(fps=C.DEFAULT_FPS)
        self.state = StateMachine(PetState.IDLE)

        # ===== 接线：谁发事件、谁响应 =====
        bus.on(EVENT_CLICKED, self._on_clicked)
        bus.on(EVENT_STATE_CHANGED, self._on_state_changed)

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

    # ---- 生命周期 ----
    def start(self):
        self.window.show()

    def quit(self):
        self.window.close()