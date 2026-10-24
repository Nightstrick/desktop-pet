from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QApplication, QWidget

class PetWindow(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("桌宠")
        self.resize(256,256)
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            |Qt.WindowType.WindowStaysOnTopHint
        )
        self.setAttribute(
            Qt.WidgetAttribute.WA_TranslucentBackground   # 真 alpha 透明
        )
    def paintEvent(self, event):    #重写默认函数
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        # 占位角色：一个橙色圆（Day2 有了素材再换成图片）
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(255, 140, 0))
        painter.drawEllipse(self.rect().adjusted(16, 16, -16, -16))

        # 两只白眼睛
        painter.setBrush(QColor(255, 255, 255))
        painter.drawEllipse(80, 100, 28, 28)
        painter.drawEllipse(148, 100, 28, 28)
