from PySide6.QtCore import Qt
from PySide6.QtGui import QAction, QColor, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import QMenu, QSystemTrayIcon

from pet.core.logging import log, log_swallowed

def make_icon(size=64):
    """画一个橙圆当托盘图标（以后换成真素材）。"""
    pm = QPixmap(size, size)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(255, 140, 0))
    p.drawEllipse(4, 4, size - 8, size - 8)
    p.end()
    return QIcon(pm)

class Tray:
    def __init__(self, parent_window, on_toggle_visible=None, on_quit=None):
        self._on_toggle = on_toggle_visible
        self._on_quit = on_quit

        self.icon = QSystemTrayIcon(make_icon(), parent_window)
        self.icon.setToolTip("桌宠")

        menu = QMenu(parent_window)
        act_show = QAction("显示 / 隐藏", parent_window) #菜单里的行为
        act_show.triggered.connect(self._toggle) #被按时触发函数 
        act_quit = QAction("退出", parent_window)
        act_quit.triggered.connect(self._quit)
        menu.addAction(act_show)
        menu.addSeparator()  #加分割线
        menu.addAction(act_quit)
        self.menu = menu
        self.icon.setContextMenu(menu)  #菜单绑定托盘
        self.icon.activated.connect(self._on_activated) #在托盘上做任何操作是发出信号

    def _on_activated(self, reason):
        """单击托盘图标 = 显示/隐藏"""
        if reason == QSystemTrayIcon.ActivationReason.Trigger: #信号是左键单击
            self._toggle()

    def _toggle(self):
        try:
            if callable(self._on_toggle):  #判断是否能调用
                self._on_toggle()
        except Exception as exc:
            log_swallowed("tray.toggle", exc)

    def _quit(self):
        try:
            if callable(self._on_quit):
                self._on_quit()
        except Exception as exc:
            log_swallowed("tray.quit", exc)

    def show(self):
        if not QSystemTrayIcon.isSystemTrayAvailable():
            log.warning("系统托盘不可用，跳过")
            return False
        self.icon.show()
        return True

    def notify(self, title: str, message: str, ms: int = 5000):
        """在 Windows 屏幕右下角弹出一条系统自带的提醒通知。"""
        try:
            from PySide6.QtWidgets import QSystemTrayIcon
            self.icon.showMessage(
                title,
                message,
                QSystemTrayIcon.MessageIcon.Information,
                ms,
            )
        except Exception as exc:
            log_swallowed("tray.notify_toast", exc)

    def hide(self):
        self.icon.hide()