"""后台干重活的工人线程 —— 支持普通对话、工具总结及高危确认后的异步执行。"""
from PySide6.QtCore import QThread, Signal

from pet.agent.agent import AgentResponse
from pet.core.logging import log_swallowed


class AgentWorker(QThread):
    """把 agent.handle_rich(text) 或 confirm_pending(approved) 放到后台线程运行。"""

    reply_ready = Signal(str)
    response_ready = Signal(object)
    failed = Signal(str)

    def __init__(self, agent, user_text: str = "", confirm_approved: bool | None = None, parent=None):
        super().__init__(parent)
        self.agent = agent
        self.user_text = user_text
        self.confirm_approved = confirm_approved

    def run(self):
        try:
            if self.confirm_approved is not None:
                resp = self.agent.confirm_pending(self.confirm_approved)
            else:
                resp = self.agent.handle_rich(self.user_text)
            if not isinstance(resp, AgentResponse):
                resp = AgentResponse(text=str(resp or ""), emotion="speaking")
            self.response_ready.emit(resp)
            self.reply_ready.emit(resp.text or "")
        except Exception as exc:
            log_swallowed("agent.worker.run", exc)
            msg = "刚刚走神了一下，麻烦主人再说一次~"
            self.response_ready.emit(AgentResponse(text=msg, emotion="sad"))
            self.reply_ready.emit(msg)
