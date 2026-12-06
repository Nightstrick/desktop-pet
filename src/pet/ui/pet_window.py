"""透明桌宠主窗口 —— 负责贴帧画面、像素级点击穿透过滤、鼠标拖拽和右键菜单。"""
from pathlib import Path

from PySide6.QtCore import Qt, QPoint, QTimer
from PySide6.QtGui import QColor, QPainter, QPixmap
from PySide6.QtWidgets import QApplication, QMenu, QWidget

from pet.core import constants as C
from pet.core.asset_manager import AnimationClip
from pet.core.event_bus import (
    bus,
    EVENT_ANIM_FINISHED,
    EVENT_CLICKED,
    EVENT_DRAG_END,
    EVENT_DRAG_START,
    EVENT_MOVED,
    EVENT_OPEN_CHAT,
    EVENT_REQUEST_QUIT,
    EVENT_TOGGLE_CHAT,
    EVENT_TOGGLE_VISIBLE,
)


class PetWindow(QWidget):
    """永远置顶、没有边框、透明背景的桌宠主窗口。"""

    def __init__(self, fps: int = C.DEFAULT_FPS):
        super().__init__()
        self._drag_offset: QPoint | None = None
        self._press_pos = QPoint()
        self._dragged = False

        self.setWindowTitle("桌宠")
        self.resize(360, 360)
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)

        self.frames: list[QPixmap] = []
        self._idx = 0
        self._fps = fps
        self._loop = True
        self._next_state: str | None = None
        self._finished_emitted = False

        self.timer = QTimer(self)
        self.timer.setTimerType(Qt.TimerType.PreciseTimer)
        self.timer.timeout.connect(self._next_frame)
        self.timer.start(max(1, round(1000 / max(1, fps))))

    def play_clip(self, clip: AnimationClip):
        """换上一套新动画剪辑：更新帧列表、帧率和循环规则。"""
        self.frames = clip.frames
        self._idx = 0
        self._fps = max(1, clip.fps)
        self._loop = clip.loop
        self._next_state = clip.next_state
        self._finished_emitted = False

        # 根据不同动画自身的 fps 动态调整定时器快慢
        self.timer.setInterval(max(1, round(1000 / self._fps)))

        if self.frames:
            self.resize(self.frames[0].size())
        else:
            self.resize(200, 200)
        self.update()

    def load_animation(self, folder: str | Path):
        """兼容老接口：如果还有地方传文件夹路径过来，也能正常播。"""
        frames: list[QPixmap] = []
        p_dir = Path(folder)
        if p_dir.exists():
            for p in sorted(p_dir.glob("*.png")):
                pm = QPixmap(str(p))
                if not pm.isNull():
                    frames.append(pm)
        if frames:
            self.play_clip(AnimationClip(name=p_dir.name, frames=frames, fps=self._fps))

    def _next_frame(self):
        """切到下一帧；如果是单次动作，播完最后一张就通知外界切回待机。"""
        if not self.frames:
            return

        if self._loop:
            self._idx = (self._idx + 1) % len(self.frames)
        else:
            if self._idx < len(self.frames) - 1:
                self._idx += 1
            elif not self._finished_emitted:
                self._finished_emitted = True
                bus.emit(EVENT_ANIM_FINISHED, next_state=self._next_state or C.ANIM_IDLE)
        self.update()

    def _is_on_character(self, local_pos: QPoint) -> bool:
        """检查鼠标点中的位置是不是人物实心像素（透明空气点下去不算数）。"""
        if not self.frames:
            # 没图片退回橙色圆占位图时，整块区域都算点中
            return True
        pm = self.frames[self._idx]
        x, y = local_pos.x(), local_pos.y()
        if x < 0 or y < 0 or x >= pm.width() or y >= pm.height():
            return False
        # 把当前帧转成 QImage 查看这一像素的 Alpha 透明度（0 全透明 ~ 255 不透明）
        alpha = pm.toImage().pixelColor(x, y).alpha()
        return alpha >= C.OPAQUE_ALPHA_THRESHOLD

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        if self.frames:
            painter.drawPixmap(0, 0, self.frames[self._idx])
        else:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(255, 140, 0))
            painter.drawEllipse(self.rect().adjusted(16, 16, -16, -16))
            painter.setBrush(QColor(255, 255, 255))
            painter.drawEllipse(64, 78, 24, 24)
            painter.drawEllipse(112, 78, 24, 24)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton and self._is_on_character(event.position().toPoint()):
            self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            self._press_pos = event.globalPosition().toPoint()
            self._dragged = False
            event.accept()

    def mouseMoveEvent(self, event):
        if self._drag_offset is not None and (event.buttons() & Qt.LeftButton):
            now = event.globalPosition().toPoint()
            if not self._dragged and (now - self._press_pos).manhattanLength() >= QApplication.startDragDistance():
                self._dragged = True
                bus.emit(EVENT_DRAG_START)
            self.move(now - self._drag_offset)
            bus.emit(EVENT_MOVED)  # 保留拖动跟随：让气泡、确认框和输入胶囊一起跟着挪
            event.accept()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton and self._drag_offset is not None:
            was_dragged = self._dragged
            self._drag_offset = None
            if was_dragged:
                bus.emit(EVENT_DRAG_END)
            else:
                bus.emit(EVENT_CLICKED)
            event.accept()

    def contextMenuEvent(self, event):
        """右键点小人弹出菜单（直接也能发起聊天，不用绕去托盘）。"""
        menu = QMenu(self)
        act_chat = menu.addAction("💬 和桌宠说话")
        act_chat.triggered.connect(lambda: bus.emit(EVENT_OPEN_CHAT))

        act_toggle = menu.addAction("显示 / 隐藏")
        act_toggle.triggered.connect(lambda: bus.emit(EVENT_TOGGLE_VISIBLE))

        menu.addSeparator()
        act_quit = menu.addAction("退出")
        act_quit.triggered.connect(lambda: bus.emit(EVENT_REQUEST_QUIT))

        menu.exec(event.globalPos())
        event.accept()

    def mouseDoubleClickEvent(self, event):
        """双击小人 = 打开/关闭对话输入框。"""
        if event.button() == Qt.LeftButton and self._is_on_character(event.position().toPoint()):
            bus.emit(EVENT_TOGGLE_CHAT)
            event.accept()