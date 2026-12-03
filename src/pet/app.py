from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication
from pet.core.config import Config
from pet.core import constants as C
from pet.core.event_bus import (
    bus, EVENT_CLICKED, EVENT_STATE_CHANGED,
    EVENT_TOGGLE_VISIBLE, EVENT_REQUEST_QUIT,
    EVENT_TIMER_DONE,EVENT_SKILL_RESULT,
)
from pet.core.logging import log, setup_logging
from pet.core.state_machine import StateMachine, PetState
from pet.paths import SPRITES,CONFIG
from pet.services.timer_service import TimerService
import pet.skills.builtin
from pet.ui.bubble import Bubble, ConfirmBubble
from pet.skills.base import execute as run_skill
from pet.ui.pet_window import PetWindow
from pet.ui.tray import Tray
from pet.ui.chat_input import ChatInputDialog
from pet.agent.agent import Agent                         # ← 新增 Agent 大脑
from pet.agent.llm import OllamaLLM                       # ← 新增本地 Ollama 客户端

class PetApp:
    def __init__(self):
        setup_logging()
        log.info("启动桌宠")

                # 1. 地基零件：读写本地配置文件 + 状态机
        self.config = Config(CONFIG)
        self.state = StateMachine(PetState.IDLE)

        # 2. 桌面窗口零件：小人主窗口 + 文字气泡 + 危险确认气泡
        self.window = PetWindow(fps=C.DEFAULT_FPS)
        self.bubble = Bubble()
        self.confirm_bubble = ConfirmBubble()

        # 3. 后台服务：倒计时小管家（绑定给小人窗口当父对象）
        self.timer_service = TimerService(self.window)

        # 4. 技能要用的"工具箱" ctx（传给 execute，让技能能摸到定时器、总线和配置，但摸不到整个 app）
        self.skill_ctx = {
            "timer": self.timer_service,
            "bus": bus,
            "config": self.config,
        }

        # 5. 装上 Agent 大脑
        self.llm = OllamaLLM()
        if not self.llm.is_available():
            log.warning("检测到本地 Ollama 暂未就绪，Agent 将自动改用 L0 关键词规则兜底")
        self.agent = Agent(llm=self.llm, ctx=self.skill_ctx)

        # 6. 右下角系统托盘图标
        self.tray = Tray(
            self.window,
            on_toggle_visible=self.toggle_window,
            on_quit=self.quit,
            on_chat=self.open_chat_dialog,  # ← 接入点菜单后的弹窗动作
        )

        # 7. 接好各个事件频道的电线，恢复上次关闭时的窗口位置
        self._wire_events()
        self._restore_position()

    def _wire_events(self):
        """把事件总线上的各种信号，接到对应的处理函数上。"""
        bus.on(EVENT_STATE_CHANGED, self._on_state_changed)
        bus.on(EVENT_CLICKED, self._on_clicked)
        bus.on(EVENT_TOGGLE_VISIBLE, lambda **kw: self.toggle_window())
        bus.on(EVENT_REQUEST_QUIT, lambda **kw: self.quit())

        # 监听倒计时到点事件 + 技能结果广播事件
        bus.on(EVENT_TIMER_DONE, self._on_timer_done)
        bus.on(EVENT_SKILL_RESULT, lambda text="", **kw: self.show_bubble(text))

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

     # ---------------- 动画状态与点击响应 ----------------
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
            self._save_position()
            self.window.hide()
            self.bubble.hide()
            self.confirm_bubble.hide()
            log.info("隐藏")
        else:
            self._restore_position()
            self.window.show()
            self.window.raise_()
            log.info("显示")
    
    # ---------------- 执行技能并把结果弹成气泡 ----------------
    def run_skill_and_show(self, name: str, args: dict = None, confirmed: bool = False):
        """跑一遍指定技能，把结果用气泡显示出来；遇到危险技能先弹确认框。"""
        res = run_skill(name, args or {}, ctx=self.skill_ctx, confirmed=confirmed)

        # 如果被门卫拦下来了（比如锁屏还没确认），就弹带按钮的气泡问主人
        if res.need_confirm:
            # 确认框摆在小人头顶正上方
            self.confirm_bubble.move(self.window.x(), max(20, self.window.y() - 110))
            self.confirm_bubble.ask(
                res.message,
                # 主人点"确认"后，带着 confirmed=True 再重新走一遍当前函数即可通过门卫
                lambda ok: self.run_skill_and_show(name, args, confirmed=True)
                if ok else self.show_bubble("好哒，已为你取消该敏感操作~"),
            )
            return

        # 正常结果：直接弹普通文字气泡
        self.show_bubble(res.message)

    def show_bubble(self, text: str, ms: int = 3500):
        """在桌宠旁边弹一个气泡；如果靠屏幕太边上，会自动换边避免跑出屏幕。"""
        if not text:
            return

        bw = max(90, self.bubble.width())
        # ① 默认放小人右边
        x = self.window.x() + self.window.width() + 10
        y = self.window.y()

        # 拿到除掉下方任务栏之后的可视屏幕范围
        screen = self.window.screen().availableGeometry()

        # ② 如果右边放不下（跑出屏幕右边界），改放到小人左边
        if x + bw > screen.right():
            x = self.window.x() - bw - 10
            # ③ 如果左边也放不下，就紧贴屏幕最左边
            if x < screen.left():
                x = screen.left() + 10

        # ④ 如果太靠屏幕底部，往上挪一挪，别被任务栏挡住
        if y + 120 > screen.bottom():
            y = screen.bottom() - 130

        self.bubble.move(x, y)
        self.bubble.show_text(text, ms)
    def _on_timer_done(self, seconds: int, **kw):
        """倒计时数到 0 了：头顶弹气泡 + 右下角系统通知双提醒。"""
        m, s = divmod(int(seconds), 60)
        time_text = f"{m} 分 {s} 秒" if m > 0 else f"{s} 秒"

        # 1. 小人头顶弹气泡
        self.show_bubble(f"⏰ 叮叮当！你的 {time_text} 倒计时结束啦！", ms=6000)
        # 2. Windows 右下角弹系统通知
        self.tray.notify("桌宠闹钟提醒", f"主人，你预定的 {time_text} 倒计时已经到点咯！")

    def open_chat_dialog(self):
        """弹出简洁输入条，把你输入的话交给 Agent 处理并回气泡。"""
        user_msg = ChatInputDialog.get_message(self.window)
        if not user_msg:
            return
        # 1. 先弹"正在思考"提示（因为本地大模型第一次加载可能要几秒，免得用户以为卡死了）
        self.show_bubble("大脑正在飞速运转中…💭", ms=8000)

        # 2. 交给 Agent 大脑思考并执行对应技能
        reply = self.agent.handle(user_msg)

        # 3. 拿到最终结果后，立刻用回答把气泡替换掉
        self.show_bubble(reply, ms=4500)

    # ---- 生命周期 ----
    def start(self):
        self.window.show()
        self.window.raise_()
        self.window.activateWindow()
        self.tray.show()

    def quit(self):
        log.info("退出")
        self._save_position()
        self.timer_service.cancel()       # ← 加：停掉计时
        self.tray.hide()
        self.bubble.close()               # ← 加：关气泡
        self.confirm_bubble.close()       # ← 加：关确认气泡
        self.window.close()
        QApplication.quit()