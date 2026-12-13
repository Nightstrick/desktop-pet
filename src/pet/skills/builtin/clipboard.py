"""系统剪贴板读写技能 —— 用 ctypes 显式声明 64 位指针签名，安全读写 Unicode 文本。"""
import ctypes
from ctypes import wintypes
import time

from pet.skills.base import skill


CF_UNICODETEXT = 13
GMEM_MOVEABLE = 0x0002

_USER32 = ctypes.windll.user32
_KERNEL32 = ctypes.windll.kernel32

# 关键避坑：64 位 Windows 上必须显式指定 HGLOBAL / c_void_p 签名，防止指针被默认 c_int 截断崩溃
_USER32.OpenClipboard.argtypes = [wintypes.HWND]
_USER32.OpenClipboard.restype = wintypes.BOOL
_USER32.CloseClipboard.argtypes = []
_USER32.CloseClipboard.restype = wintypes.BOOL
_USER32.EmptyClipboard.argtypes = []
_USER32.EmptyClipboard.restype = wintypes.BOOL
_USER32.IsClipboardFormatAvailable.argtypes = [wintypes.UINT]
_USER32.IsClipboardFormatAvailable.restype = wintypes.BOOL
_USER32.GetClipboardData.argtypes = [wintypes.UINT]
_USER32.GetClipboardData.restype = ctypes.c_void_p
_USER32.SetClipboardData.argtypes = [wintypes.UINT, ctypes.c_void_p]
_USER32.SetClipboardData.restype = ctypes.c_void_p

_KERNEL32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
_KERNEL32.GlobalAlloc.restype = ctypes.c_void_p
_KERNEL32.GlobalLock.argtypes = [ctypes.c_void_p]
_KERNEL32.GlobalLock.restype = ctypes.c_void_p
_KERNEL32.GlobalUnlock.argtypes = [ctypes.c_void_p]
_KERNEL32.GlobalUnlock.restype = wintypes.BOOL
_KERNEL32.GlobalFree.argtypes = [ctypes.c_void_p]
_KERNEL32.GlobalFree.restype = ctypes.c_void_p


def _open_clipboard_retry(retries: int = 3) -> bool:
    for _ in range(retries):
        if _USER32.OpenClipboard(None):
            return True
        time.sleep(0.03)
    return False


def _read_clipboard_text() -> str:
    if not _USER32.IsClipboardFormatAvailable(CF_UNICODETEXT):
        return ""
    if not _open_clipboard_retry():
        raise RuntimeError("剪贴板正被其他程序占用")
    try:
        handle = _USER32.GetClipboardData(CF_UNICODETEXT)
        if not handle:
            return ""
        ptr = _KERNEL32.GlobalLock(handle)
        if not ptr:
            return ""
        try:
            return ctypes.wstring_at(ptr)
        finally:
            _KERNEL32.GlobalUnlock(handle)
    finally:
        _USER32.CloseClipboard()


def _write_clipboard_text(text: str):
    buf = ctypes.create_unicode_buffer(text)
    byte_len = ctypes.sizeof(buf)
    hmem = _KERNEL32.GlobalAlloc(GMEM_MOVEABLE, byte_len)
    if not hmem:
        raise MemoryError("分配剪贴板内存失败")
    ptr = _KERNEL32.GlobalLock(hmem)
    if not ptr:
        _KERNEL32.GlobalFree(hmem)
        raise MemoryError("锁定剪贴板内存失败")
    ctypes.memmove(ptr, buf, byte_len)
    _KERNEL32.GlobalUnlock(hmem)

    if not _open_clipboard_retry():
        _KERNEL32.GlobalFree(hmem)
        raise RuntimeError("剪贴板正被其他程序占用")
    try:
        _USER32.EmptyClipboard()
        res = _USER32.SetClipboardData(CF_UNICODETEXT, hmem)
        if not res:
            _KERNEL32.GlobalFree(hmem)
            raise RuntimeError("写入剪贴板失败")
    finally:
        _USER32.CloseClipboard()


@skill(
    name="read_clipboard",
    description="读取用户当前剪贴板里复制的文字内容（可用于翻译、总结、解释报错）",
    parameters={
        "max_chars": {
            "type": "integer",
            "description": "最多读取多少个字符，默认 1800",
        }
    },
    category="实用",
    summarize_with_llm=True,
    emotion="thinking",
)
def read_clipboard(max_chars: int = 1800, ctx=None) -> str:
    text = _read_clipboard_text()
    if not text.strip():
        return "剪贴板里现在没有纯文本内容哦（可能为空或者刚复制了图片）。"
    limit = max(100, min(4000, int(max_chars or 1800)))
    snippet = text[:limit]
    more = "\n…(剪贴板后续内容已截断)" if len(text) > limit else ""
    return f"【剪贴板内容】\n{snippet}{more}"


@skill(
    name="write_clipboard",
    description="把指定的文字内容写入 Windows 系统剪贴板，方便用户直接 Ctrl+V 粘贴",
    parameters={
        "text": {
            "type": "string",
            "description": "要写入剪贴板的文字内容",
        }
    },
    category="实用",
    emotion="happy",
)
def write_clipboard(text: str, ctx=None) -> str:
    content = str(text or "")
    if not content:
        return "要复制的内容为空，我就先不动剪贴板啦~"
    _write_clipboard_text(content)
    preview = content[:36] + ("…" if len(content) > 36 else "")
    return f"好啦，已经帮主人复制到剪贴板：{preview}"
