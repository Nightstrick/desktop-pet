from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication
from pet.core.config import Config
from pet.core import constants as C
from PySide6.QtGui import QIcon
from pet.core.asset_manager import AssetManager
from pet.core.event_bus import (
    bus, EVENT_CLICKED, EVENT_STATE_CHANGED,
    EVENT_TOGGLE_VISIBLE, EVENT_REQUEST_QUIT,
    EVENT_TIMER_DONE, EVENT_SKILL_RESULT,
    EVENT_OPEN_CHAT, EVENT_TOGGLE_CHAT, EVENT_MOVED,
    EVENT_DRAG_START, EVENT_DRAG_END, EVENT_ANIM_FINISHED,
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
from pet.ui.chat_input import ChatInputBar
from pet.agent.agent import Agent                         # ← 新增 Agent 大脑
from pet.agent.llm import create_llm                       # ← 按配置创建本地 Ollama 或外接 API 客户端
from pet.agent.worker import AgentWorker                  # ← 后台异步思考线程
from pet.core.behavior import BehaviorManager             # ← 主动陪伴管家（打瞌睡/喝水提醒）

class PetApp:
    def __init__(self):
        setup_logging()
        log.info("启动桌宠")

                # 1. 地基零件：读写本地配置文件 + 状态机
        self.config = Config(CONFIG)
        self.state = StateMachine(PetState.IDLE)

        # 2. 桌面窗口零件：小人主窗口 + 文字气泡 + 危险确认气泡 + 悬浮输入条
        self.window = PetWindow(fps=C.DEFAULT_FPS)
        # 紧接在 self.window = PetWindow(...) 之后：加载素材管家、提前预切所有动画并播待机动作
        self.assets = AssetManager()
        self.assets.preload()
        self.window.play_clip(self.assets.get(PetState.IDLE.value))
        self.bubble = Bubble()
        self.confirm_bubble = ConfirmBubble()
        self.chat_bar = ChatInputBar()
        self.chat_bar.submitted.connect(self._on_chat_submitted)

        # 3. 后台服务：倒计时小管家（绑定给小人窗口当父对象）
        self.timer_service = TimerService(self.window)

        # 4. 技能要用的"工具箱" ctx（传给 execute，让技能能摸到定时器、总线和配置，但摸不到整个 app）
        self.skill_ctx = {
            "timer": self.timer_service,
            "bus": bus,
            "config": self.config,
        }

        # 5. 装上 Agent 大脑
        self.llm = create_llm(self.config)
        if not self.llm.is_available():
            log.warning("检测到当前大模型客户端暂未就绪，Agent 将自动改用 L0 关键词规则兜底")
        self.agent = Agent(llm=self.llm, ctx=self.skill_ctx)

        # 5.5 异步思考工人控制变量（必须存成 self._worker，防止子线程半路被回收崩溃）
        self._worker: AgentWorker | None = None
        self._is_thinking = False

        # 5.6 主动陪伴管家（默认 45 分钟提醒喝水，可在 pet_config.json 改）
        break_mins = int(self.config.get("break_minutes", 45))
        self.behavior = BehaviorManager(self.state, break_minutes=break_mins, parent=self.window)

        # 6. 右下角系统托盘图标
        self.tray = Tray(
            self.window,
            on_toggle_visible=self.toggle_window,
            on_quit=self.quit,
            on_chat=self.open_chat_dialog,  # ← 接入点菜单后的弹窗动作
        )
        # 紧接在 self.tray = Tray(...) 之后：如果素材里有真人物图，顺便把托盘图标也换成小人头像
        icon_pm = self.assets.get_icon_pixmap()
        if icon_pm is not None:
            self.tray.icon.setIcon(QIcon(icon_pm))

        # 7. 接好各个事件频道的电线，恢复上次关闭时的窗口位置
        self._wire_events()
        self._restore_position()

    def _wire_events(self):
        """把事件总线上的各种信号，接到对应的处理函数上。"""
        bus.on(EVENT_STATE_CHANGED, self._on_state_changed)
        bus.on(EVENT_CLICKED, self._on_clicked)
        bus.on(EVENT_TOGGLE_VISIBLE, lambda **kw: self.toggle_window())
        bus.on(EVENT_REQUEST_QUIT, lambda **kw: self.quit())

        # 监听倒计时到点事件 + 技能结果广播事件 + 右键打开聊天 + 窗口拖动跟随
        bus.on(EVENT_TIMER_DONE, self._on_timer_done)
        bus.on(EVENT_SKILL_RESULT, lambda text="", **kw: self.show_bubble(text))
        bus.on(EVENT_OPEN_CHAT, lambda **kw: self.open_chat_dialog())
        bus.on(EVENT_TOGGLE_CHAT, lambda **kw: self.toggle_chat_dialog())
        bus.on(EVENT_MOVED, lambda **kw: self._sync_popup_positions())
        bus.on(EVENT_DRAG_START, lambda **kw: (self.behavior.notify_activity(), self.state.to(PetState.DRAG)))
        bus.on(EVENT_DRAG_END, lambda **kw: (self.state.to(PetState.IDLE), self._save_position()))
        bus.on(EVENT_ANIM_FINISHED, self._on_anim_finished)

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
    def _on_state_changed(self, new, **kw):
        """状态切换时，让素材管家拿对应动作剪辑播出来。"""
        self.window.play_clip(self.assets.get(new))

    def _on_anim_finished(self, next_state: str = "idle", **kw):
        """单次动作（比如 happy）播到最后一帧了，自动切回待机。"""
        target = PetState(next_state) if next_state in [s.value for s in PetState] else PetState.IDLE
        self.state.to(target)

    def _on_clicked(self, **kw):
        """被点击 → 先唤醒活跃状态，再切到 happy；播完自然回 idle。"""
        self.behavior.notify_activity()
        clip = self.assets.get(PetState.HAPPY.value)
        if self.state.to(PetState.HAPPY) and clip.loop:
            QTimer.singleShot(
                C.HAPPY_DURATION_MS,
                lambda: self.state.to(PetState.IDLE),
            )
    # ---------- 显示 / 隐藏 ----------
    def toggle_window(self):
        if self.window.isVisible():
            self._save_position()
            self.window.hide()
            self.bubble.hide()
            self.confirm_bubble.hide()
            self.chat_bar.hide()
            log.info("隐藏")
        else:
            self._restore_position()
            self.window.show()
            self.window.raise_()
            self._sync_popup_positions()
            log.info("显示")
    
    # ---------------- 执行技能并把结果弹成气泡 ----------------
    def run_skill_and_show(self, name: str, args: dict = None, confirmed: bool = False):
        """跑一遍指定技能，把结果用气泡显示出来；遇到危险技能先弹确认框。"""
        res = run_skill(name, args or {}, ctx=self.skill_ctx, confirmed=confirmed)

        # 如果被门卫拦下来了（比如锁屏还没确认），就弹带按钮的气泡问主人
        if res.need_confirm:
            self.confirm_bubble.ask(
                res.message,
                # 主人点"确认"后，带着 confirmed=True 再重新走一遍当前函数即可通过门卫
                lambda ok: self.run_skill_and_show(name, args, confirmed=True)
                if ok else self.show_bubble("好哒，已为你取消该敏感操作~"),
            )
            self._position_confirm_bubble()
            return

        # 正常结果：直接弹普通文字气泡
        self.show_bubble(res.message)

    def _position_bubble(self):
        """根据当前桌宠位置，把回复气泡贴近小人身体旁边且不出屏幕。"""
        bw = max(90, self.bubble.width())
        bh = max(38, self.bubble.height())
        # ① 默认贴着小人右侧（往里收 60px 抵消图片四周透明空白）
        x = self.window.x() + self.window.width() - 60
        y = self.window.y() + 45

        # 拿到除掉下方任务栏之后的可视屏幕范围
        screen = self.window.screen().availableGeometry()

        # ② 如果右边放不下（跑出屏幕右边界），改放到小人左侧
        if x + bw > screen.right():
            x = self.window.x() - bw + 60
            # ③ 如果左边也放不下，就紧贴屏幕最左边
            if x < screen.left():
                x = screen.left() + 10

        # ④ 如果太靠屏幕底部，往上挪一挪，别被任务栏挡住
        if y + bh + 12 > screen.bottom():
            y = screen.bottom() - bh - 12

        self.bubble.move(x, y)

    def _position_confirm_bubble(self):
        """把高危确认气泡贴近小人头顶居中（太靠顶边时自动翻到脚下）。"""
        cb_w = max(230, self.confirm_bubble.width())
        cb_h = max(96, self.confirm_bubble.height())
        screen = self.window.screen().availableGeometry()

        x = self.window.x() + (self.window.width() - cb_w) // 2
        x = max(screen.left() + 8, min(x, screen.right() - cb_w - 8))

        y = self.window.y() - cb_h + 32
        if y < screen.top() + 8:
            y = self.window.y() + self.window.height() - 32
        self.confirm_bubble.move(x, y)

    def _position_chat_bar(self):
        """把悬浮输入条贴近小人脚下（靠近任务栏时自动翻到头顶）。"""
        bar_w = self.chat_bar.width()
        bar_h = self.chat_bar.height()
        screen = self.window.screen().availableGeometry()

        x = self.window.x() + (self.window.width() - bar_w) // 2
        x = max(screen.left() + 8, min(x, screen.right() - bar_w - 8))

        y = self.window.y() + self.window.height() - 32
        if y + bar_h > screen.bottom() - 8:
            y = self.window.y() - bar_h + 32
        self.chat_bar.move(x, y)

    def _sync_popup_positions(self):
        """拖动桌宠移动时，让正在显示的气泡、确认框、输入条一起跟着走。"""
        if self.bubble.isVisible():
            self._position_bubble()
        if self.confirm_bubble.isVisible():
            self._position_confirm_bubble()
        if self.chat_bar.isVisible():
            self._position_chat_bar()

    def show_bubble(self, text: str, ms: int = 3500):
        """在桌宠旁边弹一个气泡；如果靠屏幕太边上，会自动换边避免跑出屏幕。"""
        if not text:
            return
        self.bubble.show_text(text, ms)
        self._position_bubble()

    def _on_timer_done(self, seconds: int, **kw):
        """倒计时数到 0 了：头顶弹气泡 + 右下角系统通知双提醒。"""
        m, s = divmod(int(seconds), 60)
        time_text = f"{m} 分 {s} 秒" if m > 0 else f"{s} 秒"

        # 1. 小人头顶弹气泡
        self.show_bubble(f"⏰ 叮叮当！你的 {time_text} 倒计时结束啦！", ms=6000)
        # 2. Windows 右下角弹系统通知
        self.tray.notify("桌宠闹钟提醒", f"主人，你预定的 {time_text} 倒计时已经到点咯！")

    def open_chat_dialog(self):
        """在桌宠身边弹出悬浮圆角输入条。"""
        self.behavior.notify_activity()
        if self._is_thinking:
            self.show_bubble("等一下下嘛，我还在想刚才那个问题呢…💭", ms=2500)
            return
        self._position_chat_bar()
        self.chat_bar.open_bar()

    def toggle_chat_dialog(self):
        """双击开关输入框：开着就藏起来，藏着就弹出来。"""
        self.behavior.notify_activity()
        if self.chat_bar.isVisible():
            self.chat_bar.hide()
        else:
            self.open_chat_dialog()

    def _on_chat_submitted(self, user_msg: str):
        """用户点击发送或回车后，派给后台线程思考，主线程动画完全不卡顿。"""
        self.behavior.notify_activity()
        if self._is_thinking:
            self.show_bubble("等一下下嘛，我还在想刚才那个问题呢…💭", ms=2500)
            return

        self._is_thinking = True
        self.show_bubble("大脑正在飞速运转中…💭", ms=15000)

        worker = AgentWorker(self.agent, user_msg, parent=self.window)
        worker.reply_ready.connect(self._on_agent_reply)
        worker.failed.connect(self._on_agent_reply)
        worker.finished.connect(self._on_worker_finished)
        self._worker = worker
        worker.start()

    def _on_agent_reply(self, reply: str):
        """后台线程算完答案后，安全回到主线程把结果气泡弹出来。"""
        if reply:
            self.show_bubble(reply, ms=5000)

    def _on_worker_finished(self):
        """工人下班了，解除思考锁并清理引用。"""
        self._is_thinking = False
        if self._worker is not None:
            self._worker.deleteLater()
            self._worker = None

    # ---- 生命周期 ----
    def start(self):
        self.window.show()
        self.window.raise_()
        self.window.activateWindow()
        self.tray.show()
        self.behavior.start()

    def quit(self):
        log.info("退出")
        self._save_position()
        self.behavior.stop()
        if self._worker is not None and self._worker.isRunning():
            self._worker.wait(1500)
        self.timer_service.cancel()       # ← 加：停掉计时
        self.tray.hide()
        self.bubble.close()               # ← 加：关气泡
        self.confirm_bubble.close()       # ← 加：关确认气泡
        self.chat_bar.close()             # ← 加：关悬浮输入条
        self.window.close()
        QApplication.quit()