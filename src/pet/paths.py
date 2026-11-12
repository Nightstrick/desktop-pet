"""统一的路径解析 —— 源码运行和打包运行都能用"""
import sys
from pathlib import Path


def project_root() -> Path:
    """不管源码运行还是 PyInstaller 打包，都能拿到项目根目录"""
    if getattr(sys, "frozen", False):
        # 打包后：素材在 exe 旁边
        return Path(sys.executable).parent
    # 源码运行：从 src/pet/paths.py 往上三级 → 项目根
    return Path(__file__).resolve().parents[2]


ROOT = project_root()
ASSETS = ROOT / "assets"
SPRITES = ASSETS / "sprites"
AUDIO = ASSETS / "audio"
MANIFEST = ASSETS / "animations.json"
CONFIG = ROOT / "pet_config.json"