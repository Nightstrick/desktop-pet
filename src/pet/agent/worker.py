"""后台干重活的工人线程 —— 专门负责去等大模型回答，绝不堵住桌宠画画的主线程。"""
from PySide6.QtCore import QThread, Signal

from pet.core.logging import log_swallowed


class AgentWorker(QThread):
    """把 agent.handle(text) 放到后台线程里跑，跑完再通过 Qt 信号把结果送回主线程。"""

    # 声明两个"对讲机频道"（Signal）：跑通了用 reply_ready 喊话，出错了用 failed 喊话
    reply_ready = Signal(str)
    failed = Signal(str)

    def __init__(self, agent, user_text: str, parent=None):
        super().__init__(parent)
        self.agent = agent
        self.user_text = user_text

    def run(self):
        """子线程启动后会自动执行这里的代码（注意：这里面绝不能直接操作任何界面窗口！）。"""
        try:
            reply = self.agent.handle(self.user_text)
            # 用 emit 发信号：Qt 会自动把这句话安全地投递回主线程处理
            self.reply_ready.emit(reply or "")
        except Exception as exc:
            log_swallowed("agent.worker.run", exc)
            self.failed.emit("小脑瓜刚刚走神了一下，主人再说一次好不好~")