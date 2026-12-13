"""Windows 全局快捷键服务 —— 按下 Alt+Space 等热键即可从任意界面唤起桌宠输入条。"""
import ctypes
from ctypes import wintypes
import sys
from typing import Callable, Optional, Tuple

from PySide6.QtCore import QAbstractNativeEventFilter, QObject
from PySide6.QtWidgets import QApplication

from pet.core.logging import log, log_swallowed

WM_HOTKEY = 0x0312
MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008
MOD_NOREPEAT = 0x4000

_VK_MAP = {
    "SPACE": 0x20,
    "RETURN": 0x0D,
    "ENTER": 0x0D,
    "TAB": 0x09,
    "ESCAPE": 0x1B,
    "ESC": 0x1B,
    "F1": 0x70, "F2": 0x71, "F3": 0x72, "F4": 0x73,
    "F5": 0x74, "F6": 0x75, "F7": 0x76, "F8": 0x77,
    "F9": 0x78, "F10": 0x79, "F11": 0x7A, "F12": 0x7B,
}


def parse_hotkey_spec(spec: str) -> Optional[Tuple[int, int]]:
    """把 'Alt+Space' / 'Ctrl+Alt+P' 解析为 Win32 (modifiers, vk)。"""
    raw = str(spec or "").strip()
    if not raw or raw in ("关闭", "无", "none", "None", "off"):
        return None

    parts = [p.strip() for p in raw.split("+") if p.strip()]
    if not parts:
        return None

    mods = MOD_NOREPEAT
    vk = 0
    for token in parts:
        up = token.upper()
        if up in ("ALT", "MENU"):
            mods |= MOD_ALT
        elif up in ("CTRL", "CONTROL"):
            mods |= MOD_CONTROL
        elif up == "SHIFT":
            mods |= MOD_SHIFT
        elif up in ("WIN", "SUPER"):
            mods |= MOD_WIN
        elif up in _VK_MAP:
            vk = _VK_MAP[up]
        elif len(up) == 1 and ("A" <= up <= "Z" or "0" <= up <= "9"):
            vk = ord(up)

    if vk == 0 or mods == MOD_NOREPEAT:
        return None
    return mods, vk


class _WinHotkeyFilter(QAbstractNativeEventFilter):
    def __init__(self, hotkey_id: int, callback: Callable[[], None]):
        super().__init__()
        self.hotkey_id = hotkey_id
        self.callback = callback

    def nativeEventFilter(self, eventType, message):
        try:
            if eventType in (b"windows_generic_MSG", "windows_generic_MSG") and message is not None:
                msg = ctypes.cast(int(message), ctypes.POINTER(wintypes.MSG)).contents
                if msg.message == WM_HOTKEY and msg.wParam == self.hotkey_id:
                    self.callback()
                    return True, 0
        except Exception as exc:
            log_swallowed("hotkey.native_filter", exc)
        return False, 0


class HotkeyService(QObject):
    """封装全局快捷键注册、注销与热更换，非 Windows 或离屏环境自动静默降级。"""

    def __init__(self, on_triggered: Callable[[], None], parent=None):
        super().__init__(parent)
        self._on_triggered = on_triggered
        self._hotkey_id = 0x5045  # 'PE'
        self._registered = False
        self._current_spec = ""
        self._filter: Optional[_WinHotkeyFilter] = None

        if sys.platform == "win32":
            try:
                user32 = ctypes.windll.user32
                user32.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT]
                user32.RegisterHotKey.restype = wintypes.BOOL
                user32.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]
                user32.UnregisterHotKey.restype = wintypes.BOOL
            except Exception as exc:
                log_swallowed("hotkey.init_win32", exc)

    def register(self, spec: str) -> bool:
        """注册新的全局快捷键（先自动注销旧的）。"""
        self.unregister()
        parsed = parse_hotkey_spec(spec)
        if parsed is None:
            self._current_spec = ""
            return True

        if sys.platform != "win32":
            return False

        app = QApplication.instance()
        if app is None:
            return False

        mods, vk = parsed
        try:
            ok = bool(ctypes.windll.user32.RegisterHotKey(None, self._hotkey_id, mods, vk))
            if not ok:
                log.warning("全局快捷键 %s 注册失败（可能已被系统或其它软件占用）", spec)
                return False
            self._filter = _WinHotkeyFilter(self._hotkey_id, self._trigger_safe)
            app.installNativeEventFilter(self._filter)
            self._registered = True
            self._current_spec = spec
            log.info("已注册全局快捷键: %s", spec)
            return True
        except Exception as exc:
            log_swallowed("hotkey.register", exc)
            return False

    def _trigger_safe(self):
        try:
            if callable(self._on_triggered):
                self._on_triggered()
        except Exception as exc:
            log_swallowed("hotkey.callback", exc)

    def unregister(self):
        if sys.platform == "win32" and self._registered:
            try:
                ctypes.windll.user32.UnregisterHotKey(None, self._hotkey_id)
            except Exception as exc:
                log_swallowed("hotkey.unregister", exc)
        if self._filter is not None:
            app = QApplication.instance()
            if app is not None:
                try:
                    app.removeNativeEventFilter(self._filter)
                except Exception:
                    pass
            self._filter = None
        self._registered = False
