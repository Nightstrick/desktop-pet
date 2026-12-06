from dataclasses import dataclass
import json
from pathlib import Path
from typing import Optional

from PySide6.QtGui import QPixmap

from pet.core import constants as C
from pet.core.logging import log, log_swallowed
from pet.paths import MANIFEST, SPRITES


@dataclass
class AnimationClip:
    """一段可直接播放的动画成品（包装盒）。"""

    name: str
    frames: list[QPixmap]
    fps: int = C.DEFAULT_FPS
    loop: bool = True
    next_state: Optional[str] = None


class AssetManager:
    """统一管理所有动作动画：优先读精灵图清单，没有时自动降级兼容老散图。"""

    def __init__(self, manifest_path: Path = MANIFEST, sprites_dir: Path = SPRITES):
        self.manifest_path = Path(manifest_path)
        self.sprites_dir = Path(sprites_dir)
        self._manifest: dict = {}
        self._cache: dict[str, AnimationClip] = {}
        self._reload_manifest()

    def _reload_manifest(self):
        """读入 animations.json 清单文件；找不到或写坏了就安全退回空字典。"""
        if not self.manifest_path.exists():
            log.info("未发现动画清单 %s，将使用文件夹散图兼容模式", self.manifest_path)
            self._manifest = {}
            return
        try:
            data = json.loads(self.manifest_path.read_text(encoding="utf-8"))
            self._manifest = data if isinstance(data, dict) else {}
        except Exception as exc:
            log_swallowed("asset_manager.load_manifest", exc)
            self._manifest = {}

    def _slice_from_manifest(self, state_name: str) -> Optional[AnimationClip]:
        """按照 animations.json 的格子说明，把一整张精灵大图裁剪成每一帧。"""
        entry = self._manifest.get(state_name)
        if not isinstance(entry, dict):
            return None

        sheet_name = entry.get("sheet", "")
        sheet_path = self.sprites_dir / sheet_name
        if not sheet_name or not sheet_path.exists():
            log.warning("精灵图文件不存在: %s", sheet_path)
            return None

        sheet = QPixmap(str(sheet_path))
        if sheet.isNull():
            log.warning("精灵图加载失败（可能格式损坏）: %s", sheet_path)
            return None

        w = int(entry.get("frame_width", 256))
        h = int(entry.get("frame_height", 256))
        cols = max(1, int(entry.get("columns", 1)))
        count = max(1, int(entry.get("count", 1)))
        fps = max(1, int(entry.get("fps", C.DEFAULT_FPS)))
        loop = bool(entry.get("loop", True))
        next_state = entry.get("next")

        frames: list[QPixmap] = []
        for idx in range(count):
            col = idx % cols
            row = idx // cols
            # QPixmap.copy(x, y, width, height) 从大图里直接抠出一小格，不读写硬盘，速度极快
            frame = sheet.copy(col * w, row * h, w, h)
            if not frame.isNull():
                frames.append(frame)

        if not frames:
            return None

        return AnimationClip(
            name=state_name,
            frames=frames,
            fps=fps,
            loop=loop,
            next_state=next_state,
        )

    def _load_legacy_folder(self, state_name: str) -> Optional[AnimationClip]:
        """兼容模式：去 assets/sprites/<状态名>/ 下面读 Day 2 那种一张张的 PNG。"""
        folder = self.sprites_dir / state_name
        if not folder.exists():
            return None

        frames: list[QPixmap] = []
        for p in sorted(folder.glob("*.png")):
            pm = QPixmap(str(p))
            if not pm.isNull():
                frames.append(pm)

        if not frames:
            return None

        # 如果没有清单说明书，约定 happy 动作默认不循环且播完回 idle
        is_one_shot = state_name == C.ANIM_HAPPY
        return AnimationClip(
            name=state_name,
            frames=frames,
            fps=C.DEFAULT_FPS,
            loop=not is_one_shot,
            next_state=C.ANIM_IDLE if is_one_shot else None,
        )

    def get(self, state_name: str) -> AnimationClip:
        """拿到指定状态的动画剪辑；内存缓存过直接给，缺失时自动回退到 idle。"""
        key = str(state_name or C.ANIM_IDLE).lower()
        if key in self._cache:
            return self._cache[key]

        # 1. 先按新方案切精灵图，2. 没有的话尝试 Day 2 散图目录
        clip = self._slice_from_manifest(key) or self._load_legacy_folder(key)

        # 3. 如果这个状态（比如 drag / sleep）用户还没做视频素材，自动借用 idle 顶上
        if clip is None and key != C.ANIM_IDLE:
            log.info("状态 '%s' 暂无专属素材，自动借用 '%s' 动画兜底", key, C.ANIM_IDLE)
            clip = self.get(C.ANIM_IDLE)
            return clip

        # 4. 连 idle 都没有，给一个空帧盒子（PetWindow 会退回画橙色圆）
        if clip is None:
            clip = AnimationClip(name=key, frames=[], fps=C.DEFAULT_FPS, loop=True, next_state=None)

        self._cache[key] = clip
        return clip

    def preload(self, state_names: list[str] | None = None):
        """提前把所有动作精灵图切好放进内存缓存，首次点击或拖动切换零卡顿。"""
        names = state_names if state_names is not None else list(self._manifest.keys())
        for name in names:
            self.get(name)

    def get_icon_pixmap(self) -> Optional[QPixmap]:
        """顺手把待机动画第 1 帧借出来，可以拿去当右下角系统托盘图标！"""
        idle_clip = self.get(C.ANIM_IDLE)
        if idle_clip.frames:
            return idle_clip.frames[0]
        return None