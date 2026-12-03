"""对话记忆小本本 —— 只记最近 N 轮对话，防止越聊越长把 3B 小模型的脑容量撑爆。"""
from typing import List, Dict


class Memory:
    """带"自动挤掉旧消息"功能的短期聊天记录本（滑动窗口）。"""

    def __init__(self, max_turns: int = 8):
        self.max_turns = max_turns
        self._messages: List[Dict[str, str]] = []

    def add(self, role: str, content: str):
        """往本子里记一句话。role 填 'user'（主人）或 'assistant'（桌宠）。"""
        content_str = str(content or "").strip()
        if not content_str:
            return

        self._messages.append({"role": role, "content": content_str})

        # 1 轮对话 = 你说一句 + 我答一句（共 2 条消息），所以最多留 max_turns * 2 条
        max_message_count = self.max_turns * 2
        if len(self._messages) > max_message_count:
            # 切片取最后最新的 max_message_count 条，把最前面太老的聊天砍掉
            self._messages = self._messages[-max_message_count:]

    def messages(self) -> List[Dict[str, str]]:
        """复印一份目前的聊天记录列表交给大模型。"""
        return list(self._messages)

    def clear(self):
        """一键清空所有聊天记忆，从零开始。"""
        self._messages.clear()

    def __len__(self) -> int:
        return len(self._messages)