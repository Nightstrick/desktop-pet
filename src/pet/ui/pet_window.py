from PySide6.QtCore import Qt
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor, QPainter, QPixmap
from pathlib import Path
from PySide6.QtWidgets import QApplication, QWidget
from pet.paths import SPRITES

class PetWindow(QWidget):
    def __init__(self,frames_dir: str | Path | None = None, fps: int = 12):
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
        folder = Path(frames_dir) if frames_dir else SPRITES / "idle"   # ⭐ 用 paths，不写相对路径
        self.frames: list[QPixmap] = []      #这里冒号后是类型注释
        if folder.exists():
            for p in sorted(folder.glob("*.png")):
                pm = QPixmap(str(p))
                if not pm.isNull():          # ← 加载失败返回空图，跳过
                    self.frames.append(pm)   #不为空把folder里的png放进帧列表

        if self.frames:
            self.resize(self.frames[0].size())
        else:
            self.resize(200, 200)            # 没素材就退回占位圆

        self._idx = 0
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._next_frame)  #时间截止自动调用
        self.timer.start(int(1000 / fps))     # fps=12 → 每 83ms 换一帧
    def _next_frame(self):
        """切到下一帧（循环播放）"""
        if not self.frames:
            return
        self._idx = (self._idx + 1) % len(self.frames)   # ← % 实现循环
        self.update()                                     # ← 触发重绘
    def paintEvent(self, event):    #重写默认函数
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if self.frames:
            painter.drawPixmap(0, 0, self.frames[self._idx])
        else:
            #如何序列里没图片，画个圆凑数
            painter.setPen(Qt.PenStyle.NoPen)      #不要边框线
            painter.setBrush(QColor(255, 140, 0))  #填充颜色，加设置透明度
            painter.drawEllipse(self.rect().adjusted(16, 16, -16, -16))
            # 两只白眼睛
            painter.setBrush(QColor(255, 255, 255))
            painter.drawEllipse(80, 100, 28, 28)   #画椭圆
            painter.drawEllipse(148, 100, 28, 28)
