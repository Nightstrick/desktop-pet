"""右下角系统托盘图标与菜单 —— 极简文字菜单、主题同步与真白命名。"""
from PySide6.QtCore import Qt
from PySide6.QtGui import QAction, QColor, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import QMenu, QSystemTrayIcon

from pet.core.logging import log, log_swallowed
from pet.ui.theme import build_menu_qss, get_theme, make_ui_font, normalize_ui_font_key, normalize_ui_font_scale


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
        on_chat_window=None,
        on_notes=None,
        on_timer=None,
        on_screenshot=None,
        on_settings=None,
        on_random_anim=None,
        on_campus_connect=None,
        on_release_tts=None,
    ):
        self._on_toggle = on_toggle_visible
        self._on_quit = on_quit
        self._on_chat = on_chat
        self._on_chat_window = on_chat_window
        self._on_notes = on_notes
        self._on_timer = on_timer
        self._on_screenshot = on_screenshot
        self._on_settings = on_settings
        self._on_random_anim = on_random_anim
        self._on_campus_connect = on_campus_connect
        self._on_release_tts = on_release_tts

        self.icon = QSystemTrayIcon(make_icon(), parent_window)
        self.icon.setToolTip("真白 · DesktopPet")

        menu = QMenu(parent_window)
        act_show = QAction("显示 / 隐藏", parent_window)
        act_show.triggered.connect(self._toggle)

        act_chat_win = QAction("连续对话窗口", parent_window)
        act_chat_win.triggered.connect(self._chat_window)

        act_chat = QAction("快捷输入条", parent_window)
        act_chat.triggered.connect(self._chat)

        act_notes = QAction("日历与便签", parent_window)
        act_notes.triggered.connect(self._notes)

        act_timer = QAction("专注计时浮窗", parent_window)
        act_timer.triggered.connect(self._timer)

        act_shot = QAction("区域框选截图", parent_window)
        act_shot.triggered.connect(self._screenshot)

        act_rand = QAction("随机演一个动作", parent_window)
        act_rand.triggered.connect(self._random_anim)

        act_campus = QAction("连接校园网 (SNNU)", parent_window)
        act_campus.triggered.connect(self._campus_connect)

        act_release_tts = QAction("释放语音内存 / 显存", parent_window)
        act_release_tts.triggered.connect(self._release_tts)

        act_settings = QAction("偏好设置", parent_window)
        act_settings.triggered.connect(self._settings)

        act_quit = QAction("退出真白", parent_window)
        act_quit.triggered.connect(self._quit)

        menu.addAction(act_show)
        menu.addAction(act_chat_win)
        menu.addAction(act_chat)
        menu.addAction(act_notes)
        menu.addAction(act_timer)
        menu.addAction(act_shot)
        menu.addAction(act_rand)
        menu.addAction(act_campus)
        menu.addSeparator()
        menu.addAction(act_release_tts)
        menu.addAction(act_settings)
        menu.addSeparator()
        menu.addAction(act_quit)

        self.menu = menu
        self._theme_name = "snow_blue"
        self._font_key = "wenkai"
        self._scale_key = "normal"
        self.set_theme("snow_blue")
        self.set_typography(self._font_key, self._scale_key)
        self.icon.setContextMenu(menu)
        self.icon.activated.connect(self._on_activated)

    def set_theme(self, theme_name: str):
        self._theme_name = str(theme_name or "snow_blue")
        self.menu.setStyleSheet(build_menu_qss(get_theme(self._theme_name), font_key=self._font_key, scale_key=self._scale_key))

    def set_typography(self, font_key: str = "wenkai", scale_key: str = "normal"):
        self._font_key = normalize_ui_font_key(font_key)
        self._scale_key = normalize_ui_font_scale(scale_key)
        self.menu.setFont(make_ui_font(10.5, bold=False, ls=0.0, font_key=self._font_key, scale_key=self._scale_key))
        self.menu.setStyleSheet(build_menu_qss(get_theme(self._theme_name), font_key=self._font_key, scale_key=self._scale_key))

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

    def _chat_window(self):
        try:
            if callable(self._on_chat_window):
                self._on_chat_window()
        except Exception as exc:
            log_swallowed("tray.trigger_chat_window", exc)

    def _notes(self):
        try:
            if callable(self._on_notes):
                self._on_notes()
        except Exception as exc:
            log_swallowed("tray.trigger_notes", exc)

    def _timer(self):
        try:
            if callable(self._on_timer):
                self._on_timer()
        except Exception as exc:
            log_swallowed("tray.trigger_timer", exc)

    def _screenshot(self):
        try:
            if callable(self._on_screenshot):
                self._on_screenshot()
        except Exception as exc:
            log_swallowed("tray.trigger_screenshot", exc)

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

    def _release_tts(self):
        try:
            if callable(self._on_release_tts):
                self._on_release_tts()
        except Exception as exc:
            log_swallowed("tray.release_tts", exc)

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
