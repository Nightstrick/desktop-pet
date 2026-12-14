"""右下角系统托盘图标与菜单 —— 极简文字菜单、主题同步与真白命名。"""
from PySide6.QtCore import Qt
from PySide6.QtGui import QAction, QColor, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import QMenu, QSystemTrayIcon

from pet.core.logging import log, log_swallowed
from pet.ui.theme import build_menu_qss, get_theme


def make_icon(size=64):
    pm = QPixmap(size, size)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(79, 109, 245))
    p.drawEllipse(4, 4, size - 8, size - 8)
    p.end()
    return QIcon(pm)


class Tray:
    def __init__(
        self,
        parent_window,
        on_toggle_visible=None,
        on_quit=None,
        on_chat=None,
        on_settings=None,
        on_random_anim=None,
        on_campus_connect=None,
    ):
        self._on_toggle = on_toggle_visible
        self._on_quit = on_quit
        self._on_chat = on_chat
        self._on_settings = on_settings
        self._on_random_anim = on_random_anim
        self._on_campus_connect = on_campus_connect

        self.icon = QSystemTrayIcon(make_icon(), parent_window)
        self.icon.setToolTip("真白 · DesktopPet")

        menu = QMenu(parent_window)
        act_show = QAction("显示 / 隐藏", parent_window)
        act_show.triggered.connect(self._toggle)

        act_chat = QAction("和真白对话", parent_window)
        act_chat.triggered.connect(self._chat)

        act_rand = QAction("随机演一个动作", parent_window)
        act_rand.triggered.connect(self._random_anim)

        act_campus = QAction("连接校园网 (SNNU)", parent_window)
        act_campus.triggered.connect(self._campus_connect)

        act_settings = QAction("偏好设置", parent_window)
        act_settings.triggered.connect(self._settings)

        act_quit = QAction("退出真白", parent_window)
        act_quit.triggered.connect(self._quit)

        menu.addAction(act_show)
        menu.addAction(act_chat)
        menu.addAction(act_rand)
        menu.addAction(act_campus)
        menu.addSeparator()
        menu.addAction(act_settings)
        menu.addSeparator()
        menu.addAction(act_quit)

        self.menu = menu
        self.set_theme("snow_blue")
        self.icon.setContextMenu(menu)
        self.icon.activated.connect(self._on_activated)

    def set_theme(self, theme_name: str):
        self.menu.setStyleSheet(build_menu_qss(get_theme(theme_name)))

    def _on_activated(self, reason):
        if reason == QSystemTrayIcon.ActivationReason.Trigger:
            self._toggle()

    def _toggle(self):
        try:
            if callable(self._on_toggle):
                self._on_toggle()
        except Exception as exc:
            log_swallowed("tray.toggle", exc)

    def _quit(self):
        try:
            if callable(self._on_quit):
                self._on_quit()
        except Exception as exc:
            log_swallowed("tray.quit", exc)

    def _chat(self):
        try:
            if callable(self._on_chat):
                self._on_chat()
        except Exception as exc:
            log_swallowed("tray.trigger_chat", exc)

    def _settings(self):
        try:
            if callable(self._on_settings):
                self._on_settings()
        except Exception as exc:
            log_swallowed("tray.settings", exc)

    def _random_anim(self):
        try:
            if callable(self._on_random_anim):
                self._on_random_anim()
        except Exception as exc:
            log_swallowed("tray.random_anim", exc)

    def _campus_connect(self):
        try:
            if callable(self._on_campus_connect):
                self._on_campus_connect()
        except Exception as exc:
            log_swallowed("tray.campus_connect", exc)

    def show(self):
        if not QSystemTrayIcon.isSystemTrayAvailable():
            log.warning("系统托盘不可用，跳过")
            return False
        self.icon.show()
        return True

    def notify(self, title: str, message: str, ms: int = 5000):
        try:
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
