"""透明桌宠主窗口 —— 真实时钟 24fps 防卡顿播放、像素直拷优化、缩放/透明度/镜像与极简菜单。"""
from pathlib import Path
import time

from PySide6.QtCore import Qt, QPoint, QRect, QTimer, SIGNAL, Signal
from PySide6.QtGui import QColor, QPainter, QPixmap, QRegion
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
    EVENT_OPEN_CHAT_WINDOW,
    EVENT_OPEN_NOTES,
    EVENT_OPEN_SETTINGS,
    EVENT_PLAY_ANIMATION,
    EVENT_REQUEST_QUIT,
    EVENT_SKILL_RESULT,
    EVENT_TOGGLE_CHAT,
    EVENT_TOGGLE_VISIBLE,
)
from pet.core.state_machine import PetState, STATE_META
from pet.ui.theme import build_menu_qss, get_theme


class PetWindow(QWidget):
    """永远置顶、无边框、透明背景、真实时间轴驱动动画的桌宠主窗口。"""

    context_menu_requested = Signal(QPoint)
    escape_pressed = Signal()

    def __init__(self, fps: int = C.DEFAULT_FPS):
        super().__init__()
        self._drag_offset: QPoint | None = None
        self._press_pos = QPoint()
        self._dragged = False

        self._base_w = C.DEFAULT_BASE_SIZE
        self._base_h = C.DEFAULT_BASE_SIZE
        self._scale = 1.0
        self._opacity = 1.0
        self._flipped = False
        self._always_on_top = True
        self._lock_position = False
        self._fps_cap = max(1, int(fps))
        self._theme_name = "snow_blue"

        self.setWindowTitle("真白")
        self.resize(self._base_w, self._base_h)
        self._apply_window_flags()
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)

        self._clip: AnimationClip | None = None
        self.frames: list[QPixmap] = []
        self._idx = 0
        self._fps = max(1, int(fps))
        self._loop = True
        self._next_state: str | None = None
        self._finished_emitted = False
        self._clip_start_ts = time.monotonic()

        self.timer = QTimer(self)
        self.timer.setTimerType(Qt.TimerType.PreciseTimer)
        self.timer.timeout.connect(self._next_frame)
        self.timer.start(max(1, round(1000 / self._fps)))

    def _apply_window_flags(self):
        flags = Qt.WindowType.FramelessWindowHint | Qt.WindowType.Tool
        if self._always_on_top:
            flags |= Qt.WindowType.WindowStaysOnTopHint
        was_visible = self.isVisible()
        self.setWindowFlags(flags)
        if was_visible:
            self.show()
            self.raise_()

    def set_theme(self, theme_name: str):
        self._theme_name = str(theme_name or "snow_blue")

    def set_scale(self, scale: float):
        clamped = max(0.5, min(1.5, float(scale)))
        if abs(clamped - self._scale) < 0.005:
            return
        old_w, old_h = self.width(), self.height()
        self._scale = clamped
        new_w = max(80, int(round(self._base_w * self._scale)))
        new_h = max(80, int(round(self._base_h * self._scale)))
        cx = self.x() + (old_w - new_w) // 2
        cy = self.y() + (old_h - new_h) // 2
        self.resize(new_w, new_h)
        if self.isVisible():
            self.move(cx, cy)
            bus.emit(EVENT_MOVED)
        self.update()

    def set_opacity(self, opacity: float):
        self._opacity = max(0.3, min(1.0, float(opacity)))
        self.setWindowOpacity(self._opacity)

    def set_flipped(self, flipped: bool):
        val = bool(flipped)
        if val != self._flipped:
            self._flipped = val
            self.update()

    def set_always_on_top(self, on_top: bool):
        val = bool(on_top)
        if val != self._always_on_top:
            self._always_on_top = val
            self._apply_window_flags()

    def set_lock_position(self, locked: bool):
        self._lock_position = bool(locked)

    def set_fps_cap(self, fps_cap: int):
        self._fps_cap = max(1, min(60, int(fps_cap)))
        effective_fps = max(1, min(self._fps, self._fps_cap))
        self.timer.setInterval(max(1, round(1000 / effective_fps)))

    def play_clip(self, clip: AnimationClip):
        self._clip = clip
        self.frames = clip.frames
        self._idx = 0
        self._fps = max(1, clip.fps)
        self._loop = clip.loop
        self._next_state = clip.next_state
        self._finished_emitted = False
        self._clip_start_ts = time.monotonic()

        effective_fps = max(1, min(self._fps, self._fps_cap))
        self.timer.setInterval(max(1, round(1000 / effective_fps)))

        # 保持逻辑基准窗口为 360x360，底层用 540x540 超清雪碧图直绘，高分屏下立绘锐利且内存减半
        if clip.frame_count > 0:
            self._base_w = C.DEFAULT_BASE_SIZE
            self._base_h = C.DEFAULT_BASE_SIZE
        else:
            self._base_w = 200
            self._base_h = 200
        target_w = max(80, int(round(self._base_w * self._scale)))
        target_h = max(80, int(round(self._base_h * self._scale)))
        if self.width() != target_w or self.height() != target_h:
            self.resize(target_w, target_h)
        self.update()

    def load_animation(self, folder: str | Path):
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
        """基于真实时钟计算当前应播第几帧：即使系统掉帧或降低刷新上限也保持 1.0x 原速。"""
        n = len(self.frames)
        if n == 0:
            return
        elapsed = max(0.0, time.monotonic() - self._clip_start_ts)
        raw_idx = int(elapsed * self._fps)

        if self._loop:
            target_idx = raw_idx % n
            if target_idx != self._idx:
                self._idx = target_idx
                self.update()
        else:
            if raw_idx >= n - 1:
                if self._idx != n - 1:
                    self._idx = n - 1
                    self.update()
                if not self._finished_emitted:
                    self._finished_emitted = True
                    bus.emit(EVENT_ANIM_FINISHED, next_state=self._next_state or C.ANIM_IDLE)
            elif raw_idx != self._idx:
                self._idx = raw_idx
                self.update()

    def _is_on_character(self, local_pos: QPoint) -> bool:
        if not self.frames:
            return True
        w, h = max(1, self.width()), max(1, self.height())
        lx, ly = local_pos.x(), local_pos.y()
        if lx < 0 or ly < 0 or lx >= w or ly >= h:
            return False
        if self._clip is not None and self._clip.sheet is not None and self._idx < len(self._clip.frame_rects):
            src = self._clip.frame_rects[self._idx]
            fx = min(src.width() - 1, max(0, int(lx * src.width() / w)))
            fy = min(src.height() - 1, max(0, int(ly * src.height() / h)))
            if self._flipped:
                fx = src.width() - 1 - fx
            px_img = self._clip.sheet.copy(src.x() + fx, src.y() + fy, 1, 1).toImage()
            return px_img.pixelColor(0, 0).alpha() >= C.OPAQUE_ALPHA_THRESHOLD
        pm = self.frames[self._idx]
        fx = min(pm.width() - 1, max(0, int(lx * pm.width() / w)))
        fy = min(pm.height() - 1, max(0, int(ly * pm.height() / h)))
        if self._flipped:
            fx = pm.width() - 1 - fx
        alpha = pm.toImage().pixelColor(fx, fy).alpha()
        return alpha >= C.OPAQUE_ALPHA_THRESHOLD

    def character_global_rect(self) -> QRect:
        """返回角色当前可见（非透明）像素在全局屏幕上的紧凑外接矩形，用于防止浮盘/弹窗遮挡人物。"""
        fg = self.frameGeometry()
        if not self.frames:
            return fg
        if self._clip is not None and self._clip.sheet is not None and self._idx < len(self._clip.frame_rects):
            cache_key = (self._clip.sheet.cacheKey(), self._idx, self._flipped, self.width(), self.height())
            if (
                getattr(self, "_char_rect_cache_key", None) == cache_key
                and getattr(self, "_char_rect_local", None) is not None
            ):
                loc = self._char_rect_local
                return QRect(fg.left() + loc.left(), fg.top() + loc.top(), loc.width(), loc.height())
            pm = self._clip.frame_at(self._idx)
        else:
            pm = self.frames[self._idx]
            if pm.isNull():
                return fg
            cache_key = (pm.cacheKey(), self._flipped, self.width(), self.height())
            if (
                getattr(self, "_char_rect_cache_key", None) == cache_key
                and getattr(self, "_char_rect_local", None) is not None
            ):
                loc = self._char_rect_local
                return QRect(fg.left() + loc.left(), fg.top() + loc.top(), loc.width(), loc.height())

        if pm.isNull():
            return fg
        mask_rect = QRegion(pm.mask()).boundingRect()
        if mask_rect.isEmpty():
            return fg
        pw, ph = max(1, pm.width()), max(1, pm.height())
        min_x = mask_rect.left()
        max_x = mask_rect.right()
        if self._flipped:
            min_x, max_x = pw - 1 - max_x, pw - 1 - min_x
        sx = self.width() / pw
        sy = self.height() / ph
        lx = int(min_x * sx)
        ly = int(mask_rect.top() * sy)
        lw = max(24, int((max_x - min_x + 1) * sx))
        lh = max(24, int(mask_rect.height() * sy))
        loc = QRect(lx, ly, lw, lh)
        self._char_rect_cache_key = cache_key
        self._char_rect_local = loc
        return QRect(fg.left() + lx, fg.top() + ly, lw, lh)

    def paintEvent(self, event):
        painter = QPainter(self)
        if self._clip is not None and self._clip.sheet is not None and self._idx < len(self._clip.frame_rects):
            src_rect = self._clip.frame_rects[self._idx]
            if not self._flipped and self.size() == src_rect.size():
                painter.drawPixmap(0, 0, self._clip.sheet, src_rect.x(), src_rect.y(), src_rect.width(), src_rect.height())
                return
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            if self._flipped:
                painter.save()
                painter.translate(self.width(), 0)
                painter.scale(-1.0, 1.0)
                painter.drawPixmap(self.rect(), self._clip.sheet, src_rect)
                painter.restore()
            else:
                painter.drawPixmap(self.rect(), self._clip.sheet, src_rect)
            return
        if self.frames:
            frame = self.frames[self._idx]
            if not self._flipped and self.size() == frame.size():
                # 默认 100% 正面大小下纯像素直拷，避免不必要的双线性采样损耗
                painter.drawPixmap(0, 0, frame)
                return
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            if self._flipped:
                painter.save()
                painter.translate(self.width(), 0)
                painter.scale(-1.0, 1.0)
                painter.drawPixmap(self.rect(), frame)
                painter.restore()
            else:
                painter.drawPixmap(self.rect(), frame)
        else:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(255, 140, 0))
            painter.drawEllipse(self.rect().adjusted(16, 16, -16, -16))
            painter.setBrush(QColor(255, 255, 255))
            painter.drawEllipse(64, 78, 24, 24)
            painter.drawEllipse(112, 78, 24, 24)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self._is_on_character(event.position().toPoint()):
            self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            self._press_pos = event.globalPosition().toPoint()
            self._dragged = False
            event.accept()

    def mouseMoveEvent(self, event):
        if self._drag_offset is not None and (event.buttons() & Qt.MouseButton.LeftButton):
            if self._lock_position:
                event.accept()
                return
            now = event.globalPosition().toPoint()
            if not self._dragged and (now - self._press_pos).manhattanLength() >= QApplication.startDragDistance():
                self._dragged = True
                bus.emit(EVENT_DRAG_START)
            self.move(now - self._drag_offset)
            bus.emit(EVENT_MOVED)
            event.accept()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self._drag_offset is not None:
            was_dragged = self._dragged
            self._drag_offset = None
            if was_dragged:
                bus.emit(EVENT_DRAG_END)
            else:
                bus.emit(EVENT_CLICKED)
            event.accept()

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self._is_on_character(event.position().toPoint()):
            bus.emit(EVENT_TOGGLE_CHAT)
            event.accept()

    def contextMenuEvent(self, event):
        if self.receivers(SIGNAL("context_menu_requested(QPoint)")) > 0:
            self.context_menu_requested.emit(event.globalPos())
            event.accept()
            return

        theme = get_theme(self._theme_name)
        menu = QMenu(self)
        menu.setStyleSheet(build_menu_qss(theme))

        act_chat_win = menu.addAction("连续对话窗口")
        act_chat_win.triggered.connect(lambda: bus.emit(EVENT_OPEN_CHAT_WINDOW))

        act_chat = menu.addAction("快捷输入条")
        act_chat.triggered.connect(lambda: bus.emit(EVENT_OPEN_CHAT))

        act_notes = menu.addAction("日历与便签")
        act_notes.triggered.connect(lambda: bus.emit(EVENT_OPEN_NOTES))

        menu.addSeparator()
        act_lock = menu.addAction("锁定位置")
        act_lock.setCheckable(True)
        act_lock.setChecked(self._lock_position)
        act_lock.triggered.connect(lambda checked: bus.emit(EVENT_SKILL_RESULT, set_lock=checked))

        act_settings = menu.addAction("偏好设置")
        act_settings.triggered.connect(lambda: bus.emit(EVENT_OPEN_SETTINGS))

        act_toggle = menu.addAction("显示 / 隐藏")
        act_toggle.triggered.connect(lambda: bus.emit(EVENT_TOGGLE_VISIBLE))

        menu.addSeparator()
        act_quit = menu.addAction("退出真白")
        act_quit.triggered.connect(lambda: bus.emit(EVENT_REQUEST_QUIT))

        menu.exec(event.globalPos())
        event.accept()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self.escape_pressed.emit()
            event.accept()
            return
        super().keyPressEvent(event)
