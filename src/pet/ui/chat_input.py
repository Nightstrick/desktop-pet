"""悬浮圆角输入胶囊 —— 贴在桌宠身边、无系统丑边框、随角色拖动一起移动。"""
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QHBoxLayout, QLineEdit, QPushButton, QWidget


class ChatInputBar(QWidget):
    """手绘半透明圆角胶囊输入框，发出 submitted(str) 信号把内容送出去。"""

    submitted = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setFixedSize(300, 46)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(14, 7, 8, 7)
        layout.setSpacing(6)

        self.edit = QLineEdit(self)
        self.edit.setPlaceholderText("和桌宠说点什么…")
        self.edit.setFont(QFont("Microsoft YaHei", 10))
        self.edit.setStyleSheet(
            "QLineEdit {"
            "  background: transparent;"
            "  border: none;"
            "  color: #333333;"
            "  selection-background-color: #5B9BFF;"
            "}"
        )

        self.btn_send = QPushButton("发送", self)
        self.btn_send.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_send.setFixedSize(52, 28)
        self.btn_send.setFont(QFont("Microsoft YaHei", 9, QFont.Weight.Bold))
        self.btn_send.setStyleSheet(
            "QPushButton {"
            "  background-color: #5B9BFF;"
            "  color: #FFFFFF;"
            "  border: none;"
            "  border-radius: 14px;"
            "}"
            "QPushButton:hover { background-color: #4185F4; }"
            "QPushButton:pressed { background-color: #2F72E0; }"
        )

        self.btn_close = QPushButton("×", self)
        self.btn_close.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_close.setFixedSize(22, 22)
        self.btn_close.setFont(QFont("Microsoft YaHei", 10))
        self.btn_close.setStyleSheet(
            "QPushButton {"
            "  background: transparent;"
            "  color: #8A94A6;"
            "  border: none;"
            "  border-radius: 11px;"
            "}"
            "QPushButton:hover { background-color: #EEF2F7; color: #4A5568; }"
        )

        self.btn_send.clicked.connect(self._send)
        self.edit.returnPressed.connect(self._send)
        self.btn_close.clicked.connect(self.hide)

        layout.addWidget(self.edit, 1)
        layout.addWidget(self.btn_send)
        layout.addWidget(self.btn_close)

    def _send(self):
        text = self.edit.text().strip()
        if not text:
            return
        self.edit.clear()
        self.hide()
        self.submitted.emit(text)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self.hide()
            event.accept()
            return
        super().keyPressEvent(event)

    def open_bar(self):
        """显示输入条并让光标直接落进输入框。"""
        self.show()
        self.raise_()
        self.activateWindow()
        self.edit.setFocus()

    def paintEvent(self, event):
        """手绘圆角半透明白底 + 淡蓝灰细边框。"""
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)

        path = QPainterPath()
        path.addRoundedRect(2, 2, self.width() - 4, self.height() - 4, 18, 18)

        p.setPen(QPen(QColor(208, 220, 236, 230), 1.2))
        p.setBrush(QColor(255, 255, 255, 244))
        p.drawPath(path)
