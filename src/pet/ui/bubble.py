"""桌面悬浮气泡 —— 在桌宠旁边显示一句话，也能弹带"确认/取消"按钮的框。"""
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath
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

        # 3. 定时隐藏闹钟（SingleShot=True 表示只响一次就停）
        self._hide_timer = QTimer(self)
        self._hide_timer.setSingleShot(True)
        self._hide_timer.timeout.connect(self.hide)

    def show_text(self, text: str, ms: int = DEFAULT_MS):
        """显示一句话，并根据字有多宽、有几行，自动把气泡撑到合适的大小。"""
        text = str(text or "").strip()
        if not text:
            return

        self._text = text

        # 拿"字体尺子"(fontMetrics) 量一量这句话到底占多少像素宽
        fm = self.fontMetrics()
        lines = self._text.split("\n")
        max_line_width = max(fm.horizontalAdvance(line) for line in lines)

        # 宽：按最长那一行加上左右留白 32px，最宽不超过 360px，最窄不小于 90px
        calculated_w = min(360, max_line_width + 32)
        # 高：一行字的高度 × 行数 + 上下留白 22px，最矮不小于 38px
        calculated_h = fm.height() * len(lines) + 22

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

        # 2. 画深灰色文字（上下左右往里缩，留出内边距，不贴边）
        p.setPen(QColor(60, 60, 60))
        p.setFont(self._font)
        p.drawText(
            self.rect().adjusted(14, 8, -14, -8),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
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

        fm = self.fontMetrics()
        text_w = min(320, max(120, fm.horizontalAdvance(self._text) + 8))
        self.resize(max(text_w + 32, 230), 96)

        # 因为窗口背景是自己画的（没用布局管理器），直接手算两个按钮在右下角的位置
        y = 58
        self.btn_ok.setGeometry(self.width() - 150, y, 62, 26)
        self.btn_cancel.setGeometry(self.width() - 78, y, 62, 26)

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
        # 文字画在上半区，底下 -42 像素的位置留给那两个按钮
        p.drawText(
            self.rect().adjusted(14, 12, -14, -42),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop,
            self._text,
        )