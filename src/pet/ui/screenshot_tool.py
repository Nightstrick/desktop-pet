"""交互式区域框选截图与桌面贴图置顶工具（借鉴 Snipaste：拖拽框选、一键复制/保存、贴图置顶滚轮缩放）。"""
import datetime
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QPoint, QRect, Qt, Signal
from PySide6.QtGui import QColor, QFont, QGuiApplication, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QMenu,
    QPushButton,
    QWidget,
)

from pet.ui.icons import make_icon
from pet.ui.path_links import make_path_token
from pet.ui.theme import build_menu_qss, get_theme


def save_pixmap_to_screenshots(pm: QPixmap) -> Path:
    out_dir = Path.home() / "Pictures" / "DesktopPet_Screenshots"
    out_dir.mkdir(parents=True, exist_ok=True)
    fname = datetime.datetime.now().strftime("shot_%Y%m%d_%H%M%S.png")
    out_path = out_dir / fname
    pm.save(str(out_path), "PNG")
    return out_path


class PinnedScreenshotWidget(QWidget):
    """桌面悬浮贴图窗口：始终置顶、自由拖动（可越屏边）、滚轮缩放、右键复制/保存/调透明度、双击关闭。"""

    closed_with_ref = Signal(object)

    def __init__(self, pixmap: QPixmap, theme_name: str = "snow_blue", parent=None):
        super().__init__(parent)
        self._source_pm = QPixmap(pixmap)
        self._theme_name = str(theme_name or "snow_blue")
        self._theme = get_theme(self._theme_name)
        self._scale = 1.0
        self._hovered = False
        self._drag_offset: Optional[QPoint] = None

        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setCursor(Qt.CursorShape.OpenHandCursor)

        dpr = self._source_pm.devicePixelRatio() or 1.0
        self._base_w = max(40, int(round(self._source_pm.width() / dpr)))
        self._base_h = max(40, int(round(self._source_pm.height() / dpr)))
        self.resize(self._base_w + 6, self._base_h + 6)
        self.setToolTip("拖动移动 · 滚轮缩放 · 右键菜单 · 双击关闭贴图")

    def set_theme(self, theme_name: str):
        self._theme_name = str(theme_name or "snow_blue")
        self._theme = get_theme(self._theme_name)
        self.update()

    def _apply_scale(self, new_scale: float):
        clamped = max(0.3, min(3.0, float(new_scale)))
        if abs(clamped - self._scale) < 0.01:
            return
        old_w, old_h = self.width(), self.height()
        self._scale = clamped
        nw = max(48, int(round(self._base_w * self._scale)) + 6)
        nh = max(48, int(round(self._base_h * self._scale)) + 6)
        cx = self.x() + (old_w - nw) // 2
        cy = self.y() + (old_h - nh) // 2
        self.resize(nw, nh)
        self.move(cx, cy)
        self.update()

    def _copy_to_clipboard(self):
        cb = QApplication.clipboard()
        if cb is not None:
            cb.setPixmap(self._source_pm)

    def _save_file(self) -> Path:
        return save_pixmap_to_screenshots(self._source_pm)

    def enterEvent(self, event):
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._hovered = False
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._drag_offset is not None and (event.buttons() & Qt.MouseButton.LeftButton):
            self.move(event.globalPosition().toPoint() - self._drag_offset)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self._drag_offset is not None:
            self._drag_offset = None
            self.setCursor(Qt.CursorShape.OpenHandCursor)
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.close()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def wheelEvent(self, event):
        delta = event.angleDelta().y()
        if delta > 0:
            self._apply_scale(self._scale * 1.1)
        elif delta < 0:
            self._apply_scale(self._scale / 1.1)
        event.accept()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self.close()
            event.accept()
            return
        super().keyPressEvent(event)

    def contextMenuEvent(self, event):
        menu = QMenu(self)
        menu.setStyleSheet(build_menu_qss(self._theme))
        act_cp = menu.addAction("复制到剪贴板")
        act_cp.triggered.connect(self._copy_to_clipboard)
        act_sv = menu.addAction("保存到截图目录")
        act_sv.triggered.connect(lambda: self._save_file())
        act_rst = menu.addAction("还原 100% 大小")
        act_rst.triggered.connect(lambda: self._apply_scale(1.0))

        op_menu = menu.addMenu("透明度")
        for lbl, op in (("100% 不透明", 1.0), ("80% 轻微透视", 0.8), ("55% 半透明对照", 0.55)):
            oa = op_menu.addAction(lbl)
            oa.triggered.connect(lambda _=False, v=op: self.setWindowOpacity(v))

        menu.addSeparator()
        act_cl = menu.addAction("关闭贴图 (双击 / Esc)")
        act_cl.triggered.connect(self.close)
        menu.exec(event.globalPos())
        event.accept()

    def closeEvent(self, event):
        self.closed_with_ref.emit(self)
        super().closeEvent(event)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)

        img_rect = QRect(3, 3, self.width() - 6, self.height() - 6)
        p.drawPixmap(img_rect, self._source_pm)

        border_color = QColor(self._theme["accent"]) if self._hovered else QColor(self._theme["border"])
        p.setPen(QPen(border_color, 2.0 if self._hovered else 1.2))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(2, 2, self.width() - 4, self.height() - 4, 4, 4)


class RegionCaptureOverlay(QWidget):
    """全屏拖拽区域截图遮罩：框选后弹出悬浮操作条（复制 / 保存 / 贴图置顶 / 全屏 / 重选）。"""

    completed = Signal(str)
    pin_requested = Signal(QPixmap, QPoint)
    cancelled = Signal()

    def __init__(self, screenshot_pm: QPixmap, screen_geo: QRect, theme_name: str = "snow_blue", parent=None):
        super().__init__(parent)
        self._full_pm = QPixmap(screenshot_pm)
        self._screen_geo = QRect(screen_geo)
        self._theme_name = str(theme_name or "snow_blue")
        self._theme = get_theme(self._theme_name)
        self._dragging = False
        self._start_pt = QPoint()
        self._cur_pt = QPoint()
        self._selection = QRect()

        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setGeometry(self._screen_geo)
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.setMouseTracking(True)

        # 选区下方悬浮操作条
        self.toolbar = QFrame(self)
        self.toolbar.setObjectName("ShotToolbar")
        self.toolbar.setCursor(Qt.CursorShape.ArrowCursor)
        tl = QHBoxLayout(self.toolbar)
        tl.setContentsMargins(8, 5, 8, 5)
        tl.setSpacing(5)

        t = self._theme
        self.toolbar.setStyleSheet(
            f"QFrame#ShotToolbar {{ background: {t['card']}; border: 1px solid {t['border']}; border-radius: 10px; }}"
        )
        btn_qss = (
            f"QPushButton {{ background: transparent; color: {t['text']}; border: none; border-radius: 7px;"
            f" padding: 4px 9px; font-family: 'Microsoft YaHei'; font-size: 9pt; }}"
            f"QPushButton:hover {{ background: {t['accent_soft']}; color: {t['accent']}; }}"
        )
        pri_qss = (
            f"QPushButton {{ background: {t['accent']}; color: #FFFFFF; border: none; border-radius: 7px;"
            f" padding: 4px 11px; font-family: 'Microsoft YaHei'; font-size: 9pt; font-weight: bold; }}"
            f"QPushButton:hover {{ background: {t['accent_hover']}; }}"
        )

        self.btn_copy = QPushButton(" 复制", self.toolbar)
        self.btn_copy.setIcon(make_icon("copy", "#FFFFFF", 13))
        self.btn_copy.setStyleSheet(pri_qss)
        self.btn_copy.clicked.connect(self._do_copy)

        self.btn_pin = QPushButton(" 贴图", self.toolbar)
        self.btn_pin.setIcon(make_icon("pin", t["accent"], 13))
        self.btn_pin.setStyleSheet(btn_qss)
        self.btn_pin.clicked.connect(self._do_pin)

        self.btn_save = QPushButton(" 保存", self.toolbar)
        self.btn_save.setIcon(make_icon("folder", t["text"], 13))
        self.btn_save.setStyleSheet(btn_qss)
        self.btn_save.clicked.connect(self._do_save)

        self.btn_full = QPushButton("全屏", self.toolbar)
        self.btn_full.setStyleSheet(btn_qss)
        self.btn_full.clicked.connect(self._select_full)

        self.btn_cancel = QPushButton("", self.toolbar)
        self.btn_cancel.setFixedSize(26, 26)
        self.btn_cancel.setIcon(make_icon("close", t["text_muted"], 13))
        self.btn_cancel.setStyleSheet(btn_qss)
        self.btn_cancel.clicked.connect(self._do_cancel)

        for b in (self.btn_copy, self.btn_pin, self.btn_save, self.btn_full, self.btn_cancel):
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            tl.addWidget(b)
        self.toolbar.adjustSize()
        self.toolbar.hide()

    @classmethod
    def capture_primary_screen(cls, theme_name: str = "snow_blue") -> Optional["RegionCaptureOverlay"]:
        screen = QGuiApplication.primaryScreen()
        if screen is None:
            return None
        pm = screen.grabWindow(0)
        if pm.isNull():
            return None
        return cls(pm, screen.geometry(), theme_name=theme_name)

    def _cropped_selection(self) -> QPixmap:
        sel = self._selection.normalized()
        if sel.width() < 2 or sel.height() < 2:
            return QPixmap(self._full_pm)
        dpr = self._full_pm.devicePixelRatio() or 1.0
        phys = QRect(
            max(0, int(round(sel.x() * dpr))),
            max(0, int(round(sel.y() * dpr))),
            max(1, int(round(sel.width() * dpr))),
            max(1, int(round(sel.height() * dpr))),
        )
        cropped = self._full_pm.copy(phys)
        cropped.setDevicePixelRatio(dpr)
        return cropped

    def _position_toolbar(self):
        sel = self._selection.normalized()
        if sel.width() < 4 or sel.height() < 4:
            self.toolbar.hide()
            return
        self.toolbar.adjustSize()
        tw, th = self.toolbar.width(), self.toolbar.height()
        x = max(8, min(sel.right() - tw + 1, self.width() - tw - 8))
        y = sel.bottom() + 8
        if y + th > self.height() - 8:
            y = max(8, sel.top() - th - 8)
        self.toolbar.move(x, y)
        self.toolbar.show()
        self.toolbar.raise_()

    def _select_full(self):
        self._selection = QRect(0, 0, self.width(), self.height())
        self._position_toolbar()
        self.update()

    def _do_copy(self):
        pm = self._cropped_selection()
        cb = QApplication.clipboard()
        if cb is not None:
            cb.setPixmap(pm)
        self.close()
        self.completed.emit("✂️ 截图已复制到剪贴板，直接 Ctrl+V 粘贴即可~")

    def _do_save(self):
        pm = self._cropped_selection()
        cb = QApplication.clipboard()
        if cb is not None:
            cb.setPixmap(pm)
        out_path = save_pixmap_to_screenshots(pm)
        self.close()
        tok = make_path_token(out_path, f"Pictures/DesktopPet_Screenshots/{out_path.name}")
        self.completed.emit(f"📸 已截图并复制到剪贴板，保存至 {tok}")

    def _do_pin(self):
        pm = self._cropped_selection()
        sel = self._selection.normalized()
        top_left = self.mapToGlobal(sel.topLeft()) - QPoint(3, 3)
        self.close()
        self.pin_requested.emit(pm, top_left)

    def _do_cancel(self):
        self.close()
        self.cancelled.emit()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.RightButton:
            if self._selection.isValid():
                self._selection = QRect()
                self.toolbar.hide()
                self.update()
            else:
                self._do_cancel()
            event.accept()
            return
        if event.button() == Qt.MouseButton.LeftButton:
            self._dragging = True
            self._start_pt = event.position().toPoint()
            self._cur_pt = self._start_pt
            self._selection = QRect(self._start_pt, self._cur_pt)
            self.toolbar.hide()
            self.update()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._dragging:
            self._cur_pt = event.position().toPoint()
            self._selection = QRect(self._start_pt, self._cur_pt).normalized()
            self.update()
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self._dragging:
            self._dragging = False
            self._cur_pt = event.position().toPoint()
            self._selection = QRect(self._start_pt, self._cur_pt).normalized()
            if self._selection.width() < 6 or self._selection.height() < 6:
                self._selection = QRect()
                self.toolbar.hide()
            else:
                self._position_toolbar()
            self.update()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self._selection.normalized().width() >= 6:
            self._do_copy()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self._do_cancel()
            event.accept()
            return
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and self._selection.normalized().width() >= 6:
            self._do_copy()
            event.accept()
            return
        super().keyPressEvent(event)

    def paintEvent(self, event):
        p = QPainter(self)
        p.drawPixmap(0, 0, self._full_pm)

        sel = self._selection.normalized()
        mask = QColor(14, 18, 28, 128)
        if sel.width() >= 2 and sel.height() >= 2:
            # 镂空选区外部遮罩，选区内保持原图 100% 亮度
            path = QPainterPath()
            path.addRect(0, 0, self.width(), self.height())
            inner = QPainterPath()
            inner.addRect(sel.x(), sel.y(), sel.width(), sel.height())
            p.fillPath(path.subtracted(inner), mask)

            accent = QColor(self._theme["accent"])
            p.setPen(QPen(accent, 2.0))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRect(sel)

            # 顶部尺寸胶囊提示
            badge = f"{sel.width()} × {sel.height()}  ·  双击复制"
            p.setFont(QFont("Microsoft YaHei", 8.8))
            fm = p.fontMetrics()
            bw = fm.horizontalAdvance(badge) + 16
            bh = 24
            bx = max(8, min(sel.left(), self.width() - bw - 8))
            by = sel.top() - bh - 6 if sel.top() - bh - 6 >= 8 else sel.top() + 6
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(22, 26, 38, 218))
            p.drawRoundedRect(bx, by, bw, bh, 6, 6)
            p.setPen(QColor("#F8FAFC"))
            p.drawText(bx, by, bw, bh, Qt.AlignmentFlag.AlignCenter, badge)
        else:
            p.fillRect(self.rect(), mask)
            tip = "拖拽鼠标框选截图区域 · 右键或 Esc 取消"
            p.setFont(QFont("Microsoft YaHei", 10))
            fm = p.fontMetrics()
            tw = fm.horizontalAdvance(tip) + 28
            th = 34
            tx = (self.width() - tw) // 2
            ty = 28
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(22, 26, 38, 215))
            p.drawRoundedRect(tx, ty, tw, th, 17, 17)
            p.setPen(QColor("#F8FAFC"))
            p.drawText(tx, ty, tw, th, Qt.AlignmentFlag.AlignCenter, tip)
