"""统一的路径解析 —— 源码运行、PyInstaller 6 --onedir 和 --onefile 全兼容。"""
import sys
from pathlib import Path


def app_root() -> Path:
    """放可写文件的地方（如 pet_config.json、便签、日志）：打包后就在 .exe 旁边。"""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    return Path(__file__).resolve().parents[2]


def resource_root() -> Path:
    """放只读素材的地方（如 assets/）：PyInstaller 6 打包后会进 sys._MEIPASS（即 _internal）。"""
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
    return Path(__file__).resolve().parents[2]


ROOT = app_root()
RES_ROOT = resource_root()

ASSETS = RES_ROOT / "assets"
FONTS = ASSETS / "fonts"
SPRITES = ASSETS / "sprites"
THUMBS = ASSETS / "thumbs"
UI_ASSETS = ASSETS / "ui"
AUDIO = ASSETS / "audio"
VOICE_REFS = ASSETS / "voice_refs"
MANIFEST = ASSETS / "animations.json"
CONFIG = ROOT / "pet_config.json"
NOTES_FILE = ROOT / "pet_notes.json"
HISTORY_FILE = ROOT / "pet_history.json"
TTS_CACHE_DIR = ROOT / "tts_cache"
CUSTOM_AVATAR = ROOT / "mashiro_avatar.png"
