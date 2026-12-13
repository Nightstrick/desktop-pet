"""Windows 窗口管理技能 —— 查看打开的窗口、按关键词切换置前、一键显示桌面。"""
import ctypes
from ctypes import wintypes

from pet.skills.base import skill


_USER32 = ctypes.windll.user32
_WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

_USER32.EnumWindows.argtypes = [_WNDENUMPROC, wintypes.LPARAM]
_USER32.EnumWindows.restype = wintypes.BOOL
_USER32.IsWindowVisible.argtypes = [wintypes.HWND]
_USER32.IsWindowVisible.restype = wintypes.BOOL
_USER32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
_USER32.GetWindowTextLengthW.restype = ctypes.c_int
_USER32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
_USER32.GetWindowTextW.restype = ctypes.c_int
_USER32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
_USER32.ShowWindow.restype = wintypes.BOOL
_USER32.SetForegroundWindow.argtypes = [wintypes.HWND]
_USER32.SetForegroundWindow.restype = wintypes.BOOL
_USER32.IsIconic.argtypes = [wintypes.HWND]
_USER32.IsIconic.restype = wintypes.BOOL


def _enum_visible_windows() -> list[tuple[int, str]]:
    results: list[tuple[int, str]] = []
    skip_titles = {"Program Manager", "Windows Input Experience", "设置", "桌宠"}

    def _cb(hwnd, lparam):
        if not _USER32.IsWindowVisible(hwnd):
            return True
        length = _USER32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return True
        buf = ctypes.create_unicode_buffer(length + 1)
        _USER32.GetWindowTextW(hwnd, buf, length + 1)
        title = buf.value.strip()
        if title and title not in skip_titles:
            results.append((int(hwnd), title))
        return True

    _USER32.EnumWindows(_WNDENUMPROC(_cb), 0)
    return results


@skill(
    name="list_windows",
    description="列出当前桌面上打开的可见窗口标题列表",
    parameters={},
    category="窗口",
    emotion="curious",
)
def list_windows(ctx=None) -> str:
    wins = _enum_visible_windows()
    if not wins:
        return "当前桌面上没有找到其他打开的应用窗口~"
    lines = [f"当前共有 {len(wins)} 个可见窗口："]
    for idx, (_, title) in enumerate(wins[:8], 1):
        short = title[:42] + ("…" if len(title) > 42 else "")
        lines.append(f"{idx}. {short}")
    if len(wins) > 8:
        lines.append(f"…还有 {len(wins) - 8} 个窗口")
    return "\n".join(lines)


@skill(
    name="focus_window",
    description="按标题关键词把某个已经打开的软件窗口切到最前面",
    parameters={
        "keyword": {
            "type": "string",
            "description": "窗口标题关键词，如：Chrome、微信、记事本、VS Code",
        }
    },
    category="窗口",
    emotion="happy",
)
def focus_window(keyword: str, ctx=None) -> str:
    kw = (keyword or "").strip().lower()
    if not kw:
        return "想切回哪个窗口呢？告诉我窗口名称关键词就好~"
    for hwnd, title in _enum_visible_windows():
        if kw in title.lower():
            if _USER32.IsIconic(hwnd):
                _USER32.ShowWindow(hwnd, 9)  # SW_RESTORE
            _USER32.SetForegroundWindow(hwnd)
            short = title[:36] + ("…" if len(title) > 36 else "")
            return f"已经把窗口「{short}」拉到最前面啦~"
    return f"没找到标题里带「{keyword}」的打开窗口哦，是不是还没启动它？"


@skill(
    name="show_desktop",
    description="一键最小化所有窗口显示桌面（再次调用恢复原状）",
    parameters={},
    category="窗口",
    emotion="excited",
)
def show_desktop(ctx=None) -> str:
    VK_LWIN = 0x5B
    VK_D = 0x44
    KEYEVENTF_KEYUP = 0x0002
    _USER32.keybd_event(VK_LWIN, 0, 0, 0)
    _USER32.keybd_event(VK_D, 0, 0, 0)
    _USER32.keybd_event(VK_D, 0, KEYEVENTF_KEYUP, 0)
    _USER32.keybd_event(VK_LWIN, 0, KEYEVENTF_KEYUP, 0)
    return "唰！帮你切换显示桌面啦~"
