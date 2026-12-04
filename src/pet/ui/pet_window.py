from pathlib import Path
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor, QPainter, QPixmap
from PySide6.QtWidgets import QApplication, QMenu, QWidget  # QApplication 必须保留（startDragDistance 要用！），新增 QMenu
from pet.core.event_bus import (
    bus, EVENT_CLICKED, EVENT_MOVED, EVENT_OPEN_CHAT,
    EVENT_TOGGLE_VISIBLE, EVENT_REQUEST_QUIT,
)
from pet.paths import SPRITES

class PetWindow(QWidget):
    def __init__(self,frames_dir: str | Path | None = None, fps: int = 12):
        super().__init__()
        self._drag_offset = None
        self.setWindowTitle("桌宠")
        self.resize(256,256)
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            |Qt.WindowType.WindowStaysOnTopHint
        )
        self.setAttribute(
            Qt.WidgetAttribute.WA_TranslucentBackground   # 真 alpha 透明
        )
        folder = Path(frames_dir) if frames_dir else SPRITES / "idle"   # 用 paths，不写相对路径
        self.frames: list[QPixmap] = []      #这里冒号后是类型注释
        if folder.exists():
            for p in sorted(folder.glob("*.png")):
                pm = QPixmap(str(p))
                if not pm.isNull():          # ← 加载失败返回空图，跳过
                    self.frames.append(pm)   #不为空把folder里的png放进帧列表

        if self.frames:
            self.resize(self.frames[0].size()) #size返回图片长宽高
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
    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            # 记录"鼠标点"相对"窗口左上角"的偏移，桌宠跟着画布动，而move是让画布左上角移动到鼠标位置，所以要记录图片到画布左上角的距离
            self._drag_offset = (
                event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            )
            self._press_pos = event.globalPosition().toPoint()   # 记住按下位置
            self._dragged = False                                 # 先假设没拖
            event.accept()  #传数据

    def mouseMoveEvent(self, event):
        if self._drag_offset is not None and (event.buttons() & Qt.LeftButton):
            now = event.globalPosition().toPoint()
            if (now - self._press_pos).manhattanLength() >= QApplication.startDragDistance():
                self._dragged = True
            self.move(now - self._drag_offset)
            bus.emit(EVENT_MOVED)
            event.accept()

    def mouseReleaseEvent(self, event):
        is_click = (self._drag_offset is not None
                    and event.button() == Qt.LeftButton
                    and not self._dragged)
        self._drag_offset = None
        # if is_click:
        #     self.load_animation(SPRITES / "happy")      #切换情绪  
        #     QTimer.singleShot(
        #         1000,                                   # 1000ms 后执行
        #         lambda: self.load_animation(SPRITES / "idle")
        #     )
        if is_click:
            bus.emit(EVENT_CLICKED)      # ← 只广播"我被点了"，不管后面怎么处理
        event.accept()
    def load_animation(self, folder: str):
        """切换当前播放的动画"""
        frames = []
        for p in sorted(Path(folder).glob("*.png")):
            pm = QPixmap(str(p))
            if not pm.isNull():
                frames.append(pm)
        if frames:
            self.frames = frames
            self._idx = 0
            self.resize(frames[0].size())
            self.update()
            
    def contextMenuEvent(self, event):
        """右键菜单"""

        menu = QMenu(self)
        act_chat = menu.addAction("💬 和桌宠说话")
        act_chat.triggered.connect(
            lambda: bus.emit(EVENT_OPEN_CHAT))
        act_toggle = menu.addAction("显示 / 隐藏")
        act_toggle.triggered.connect(
            lambda: bus.emit(EVENT_TOGGLE_VISIBLE))
        menu.addSeparator()
        act_quit = menu.addAction("退出")
        act_quit.triggered.connect(
            lambda: bus.emit(EVENT_REQUEST_QUIT))

        menu.exec(event.globalPos())
        event.accept()

    def mouseDoubleClickEvent(self, event):
        """双击 = 显示/隐藏"""
        if event.button() == Qt.LeftButton:
            bus.emit(EVENT_TOGGLE_VISIBLE)
            event.accept()