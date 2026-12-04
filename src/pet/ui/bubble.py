"""桌面悬浮气泡 —— 在桌宠旁边显示一句话，也能弹带"确认/取消"按钮的框。"""
from PySide6.QtCore import QRect, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPainterPath
from PySide6.QtWidgets import QPushButton, QWidget

from pet.core.logging import log, log_swallowed

DEFAULT_MS = 3500  # 气泡默认显示多久自动消失（3500 毫秒 = 3.5 秒）


def _create_bubble_path(w: int, h: int, radius: int = 10) -> QPainterPath:
    """画出圆角矩形的轮廓；四周往里缩 2 像素，免得圆角边缘被窗口边界切毛糙。"""
    path = QPainterPath()
    path.addRoundedRect(2, 2, w - 4, h - 4, radius, radius)
    return path


class Bubble(QWidget):
    """纯文字小气泡，说完话过几秒自己消失。"""

    def __init__(self, parent=None):
        super().__init__(parent)

        # 1. 窗口三大设定：去掉标题栏和边框 + 永远置顶 + 不在任务栏多出一个图标
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        # 2. 透明与防打扰设置：圆角外面全透明 + 弹出时绝对不抢走你打字的光标
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)

        self._text = ""
        self._font = QFont("Microsoft YaHei", 10)
        self.setFont(self._font)

        # 3. 定时隐藏闹钟（SingleShot=True 表示只响一次就停）
        self._hide_timer = QTimer(self)
        self._hide_timer.setSingleShot(True)
        self._hide_timer.timeout.connect(self.hide)

    def show_text(self, text: str, ms: int = DEFAULT_MS):
        """显示一句话，并根据文字自动换行后的真实宽高把气泡撑到合适大小。"""
        text = str(text or "").strip()
        if not text:
            return

        self._text = text

        # 用实际显示的字体测量自动换行（最多 320px 宽）后的真实矩形大小
        fm = QFontMetrics(self._font)
        flags = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop | Qt.TextFlag.TextWordWrap
        text_rect = fm.boundingRect(QRect(0, 0, 320, 10000), flags, self._text)

        calculated_w = text_rect.width() + 34
        calculated_h = text_rect.height() + 24

        self.resize(max(90, calculated_w), max(38, calculated_h))

        # 重置自动隐藏倒计时，显示窗口并提到最前面重画
        self._hide_timer.start(ms)
        self.show()
        self.raise_()
        self.update()

    def paintEvent(self, event):
        """Qt 重绘窗口时调用：画出半透明白色圆角底板和文字。"""
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)  # 开启抗锯齿，让圆角更丝滑

        # 1. 画半透明白底板（透明度 238/255，透出一点点桌面背景更好看）
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(255, 255, 255, 238))
        p.drawPath(_create_bubble_path(self.width(), self.height()))

        # 2. 画深灰色文字（开启 TextWordWrap，字多时自动换行不会裁断）
        p.setPen(QColor(60, 60, 60))
        p.setFont(self._font)
        p.drawText(
            self.rect().adjusted(14, 10, -14, -10),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter | Qt.TextFlag.TextWordWrap,
            self._text,
        )


class ConfirmBubble(QWidget):
    """带"确认 / 取消"两个按钮的询问气泡 —— 专门拦住锁屏这类危险操作。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)

        self._text = ""
        self._font = QFont("Microsoft YaHei", 10)
        self.setFont(self._font)
        self._callback = None  # 记住"用户点完按钮后要通知谁"

        # 创建确认和取消两个按钮，放进当前气泡窗口里
        self.btn_ok = QPushButton("确认", self)
        self.btn_cancel = QPushButton("取消", self)
        for b in (self.btn_ok, self.btn_cancel):
            b.setCursor(Qt.CursorShape.PointingHandCursor)  # 鼠标移上去变成小手
            b.setFixedHeight(26)

        self.btn_ok.clicked.connect(lambda: self._handle_click(True))
        self.btn_cancel.clicked.connect(lambda: self._handle_click(False))

    def ask(self, text: str, on_answer: callable):
        """弹出来问一句，等用户点按钮后，把结果(True/False)传给 on_answer 函数。"""
        self._text = str(text or "").strip()
        self._callback = on_answer

        fm = QFontMetrics(self._font)
        flags = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop | Qt.TextFlag.TextWordWrap
        text_rect = fm.boundingRect(QRect(0, 0, 300, 10000), flags, self._text)

        w = max(230, text_rect.width() + 34)
        h = max(96, text_rect.height() + 66)
        self.resize(w, h)

        # 按动态算出的高度，把两个按钮贴到底部右下角
        y = h - 38
        self.btn_ok.setGeometry(w - 150, y, 62, 26)
        self.btn_cancel.setGeometry(w - 78, y, 62, 26)

        self.show()
        self.raise_()
        self.update()

    def _handle_click(self, user_confirmed: bool):
        """用户点了按钮：先藏起气泡，再把选择结果告诉回调函数。"""
        # 先把回调函数取出来，并把 self._callback 清空，防止手快连点两下触发两次
        cb, self._callback = self._callback, None
        self.hide()
        if callable(cb):
            try:
                cb(user_confirmed)
            except Exception as exc:
                log_swallowed("confirm_bubble.callback_dispatch", exc)

    def paintEvent(self, event):
        """画淡黄色的提醒底板，和普通白色气泡区分开。"""
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)

        # 淡黄色底板，一眼看出"这是在问你要不要确认"
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(255, 250, 235, 245))
        p.drawPath(_create_bubble_path(self.width(), self.height()))

        p.setPen(QColor(60, 60, 60))
        p.setFont(self._font)
        # 文字画在上半区（自动换行），底下 -44 像素的位置留给那两个按钮
        p.drawText(
            self.rect().adjusted(14, 12, -14, -44),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop | Qt.TextFlag.TextWordWrap,
            self._text,
        )