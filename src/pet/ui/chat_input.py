"""简洁聊天输入条 —— 只有一个输入栏和一个"发送"按钮（回车也能发，按 Esc 或点 × 关闭）。"""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLineEdit, QPushButton


class ChatInputDialog(QDialog):
    """自定义精简对话输入窗，替代自带"确定/取消"的 QInputDialog。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("和桌宠聊天")
        # 保证输入框也置顶，不会被永远置顶的桌宠小人挡住
        self.setWindowFlags(self.windowFlags() | Qt.WindowType.WindowStaysOnTopHint)
        self.setFixedWidth(320)

        self.result_text = ""

        # QHBoxLayout = 水平自动排版器，把输入框和"发送"按钮横着排成一行
        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(8)

        # QLineEdit = 单行输入框；setPlaceholderText 是框里浅灰色提示字，一打字自动消失
        self.edit = QLineEdit(self)
        self.edit.setPlaceholderText("想让小桌宠做点什么呢？")

        self.btn_send = QPushButton("发送", self)
        self.btn_send.setCursor(Qt.CursorShape.PointingHandCursor)

        # 点"发送"按钮，或者在输入框里直接按回车键，都走同一个发送函数
        self.btn_send.clicked.connect(self._send)
        self.edit.returnPressed.connect(self._send)

        layout.addWidget(self.edit)
        layout.addWidget(self.btn_send)

    def _send(self):
        text = self.edit.text().strip()
        if not text:
            return
        self.result_text = text
        self.accept()  # 关闭窗口，并标记"用户点了发送"

    @classmethod
    def get_message(cls, parent=None) -> str:
        """一行弹出输入框：点了发送返回文字，按 Esc 或点 × 返回空字符串。"""
        dlg = cls(parent)
        dlg.edit.setFocus()
        if dlg.exec() == QDialog.DialogCode.Accepted:
            return dlg.result_text
        return ""
