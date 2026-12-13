"""动画素材管家 —— 毫秒级预生成缩略图、LRU 内存缓存、后台 QThread 异步解码与防竞态切换。"""
from collections import OrderedDict
from dataclasses import dataclass
import json
from pathlib import Path
from typing import Callable, Optional

from PySide6.QtCore import QObject, QRect, QThread, Qt, Signal
from PySide6.QtGui import QImage, QImageReader, QPixmap

from pet.core import constants as C
from pet.core.logging import log, log_swallowed
from pet.paths import MANIFEST, SPRITES, THUMBS


@dataclass
class AnimationClip:
    """一段可直接播放的动画剪辑。"""

    name: str
    frames: list[QPixmap]
    fps: int = C.DEFAULT_FPS
    loop: bool = True
    next_state: Optional[str] = None


def _slice_qimages_from_manifest(manifest: dict, sprites_dir: Path, state_name: str):
    """线程安全解码：仅使用 QImage 在工作线程切帧，绝不触碰非线程安全的 QPixmap。"""
    entry = manifest.get(state_name)
    if not isinstance(entry, dict):
        return None
    sheet_name = entry.get("sheet", "")
    sheet_path = sprites_dir / sheet_name
    if not sheet_name or not sheet_path.exists():
        return None

    sheet_img = QImage(str(sheet_path))
    if sheet_img.isNull():
        return None

    w = int(entry.get("frame_width", 360))
    h = int(entry.get("frame_height", 360))
    cols = max(1, int(entry.get("columns", 1)))
    count = max(1, int(entry.get("count", 1)))
    fps = max(1, int(entry.get("fps", C.DEFAULT_FPS)))
    loop = bool(entry.get("loop", True))
    next_state = entry.get("next")

    images: list[QImage] = []
    for idx in range(count):
        col = idx % cols
        row = idx // cols
        sub = sheet_img.copy(col * w, row * h, w, h)
        if not sub.isNull():
            images.append(sub)
    if not images:
        return None
    return images, fps, loop, next_state


class _ClipDecodeWorker(QThread):
    """按需后台解码单套动画帧序列。"""

    decoded = Signal(str, list, int, bool, object, int)

    def __init__(self, manifest: dict, sprites_dir: Path, state_name: str, token: int, parent=None):
        super().__init__(parent)
        self._manifest = manifest
        self._sprites_dir = sprites_dir
        self._state_name = state_name
        self._token = token

    def run(self):
        try:
            res = _slice_qimages_from_manifest(self._manifest, self._sprites_dir, self._state_name)
            if res is None:
                self.decoded.emit(self._state_name, [], C.DEFAULT_FPS, True, None, self._token)
                return
            images, fps, loop, next_state = res
            self.decoded.emit(self._state_name, images, fps, loop, next_state, self._token)
        except Exception as exc:
            log_swallowed(f"asset_manager.async_decode({self._state_name})", exc)
            self.decoded.emit(self._state_name, [], C.DEFAULT_FPS, True, None, self._token)


class _BgPreloadWorker(QThread):
    """开机后在后台低优先级顺序预热常用动画，避免阻塞首屏与首次交互。"""

    clip_decoded = Signal(str, list, int, bool, object)

    def __init__(self, manifest: dict, sprites_dir: Path, state_names: list[str], parent=None):
        super().__init__(parent)
        self._manifest = manifest
        self._sprites_dir = sprites_dir
        self._state_names = state_names

    def run(self):
        for name in self._state_names:
            if self.isInterruptionRequested():
                break
            try:
                res = _slice_qimages_from_manifest(self._manifest, self._sprites_dir, name)
                if res is not None:
                    images, fps, loop, next_state = res
                    self.clip_decoded.emit(name, images, fps, loop, next_state)
            except Exception as exc:
                log_swallowed(f"asset_manager.bg_preload({name})", exc)


class AssetManager(QObject):
    """统一管理全部 24 套动作精灵图：快速缩略图 + LRU 缓存 + 后台无卡顿解码。"""

    def __init__(
        self,
        manifest_path: Path = MANIFEST,
        sprites_dir: Path = SPRITES,
        thumbs_dir: Path = THUMBS,
        max_cached_clips: int = 6,
        parent=None,
    ):
        super().__init__(parent)
        self.manifest_path = Path(manifest_path)
        self.sprites_dir = Path(sprites_dir)
        self.thumbs_dir = Path(thumbs_dir)
        self.max_cached_clips = max(2, int(max_cached_clips))
        self._manifest: dict = {}
        self._cache: OrderedDict[str, AnimationClip] = OrderedDict()
        self._preview_cache: dict[tuple[str, int], QPixmap] = {}
        self._request_token = 0
        self._active_workers: set[QThread] = set()
        self._reload_manifest()

    def _reload_manifest(self):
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

    def list_states(self) -> list[str]:
        return list(self._manifest.keys())

    def has_state(self, state_name: str) -> bool:
        key = str(state_name or "").lower()
        return key in self._manifest or (self.sprites_dir / key).exists()

    def _put_cache(self, key: str, clip: AnimationClip):
        if key in self._cache:
            self._cache.move_to_end(key)
            self._cache[key] = clip
            return
        self._cache[key] = clip
        while len(self._cache) > self.max_cached_clips:
            oldest_key, _ = next(iter(self._cache.items()))
            if oldest_key == C.ANIM_IDLE:
                self._cache.move_to_end(oldest_key)
                if len(self._cache) <= 1:
                    break
                oldest_key, _ = next(iter(self._cache.items()))
            self._cache.pop(oldest_key, None)

    def _slice_from_manifest(self, state_name: str) -> Optional[AnimationClip]:
        res = _slice_qimages_from_manifest(self._manifest, self.sprites_dir, state_name)
        if res is None:
            return None
        images, fps, loop, next_state = res
        frames = [QPixmap.fromImage(img) for img in images]
        frames = [f for f in frames if not f.isNull()]
        if not frames:
            return None
        return AnimationClip(name=state_name, frames=frames, fps=fps, loop=loop, next_state=next_state)

    def _load_legacy_folder(self, state_name: str) -> Optional[AnimationClip]:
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

        is_one_shot = state_name == C.ANIM_HAPPY
        return AnimationClip(
            name=state_name,
            frames=frames,
            fps=C.DEFAULT_FPS,
            loop=not is_one_shot,
            next_state=C.ANIM_IDLE if is_one_shot else None,
        )

    def get(self, state_name: str) -> AnimationClip:
        """同步获取动画剪辑（命中 LRU 直接返回，未命中时同步解码或回退 idle）。"""
        key = str(state_name or C.ANIM_IDLE).lower()
        if key in self._cache:
            self._cache.move_to_end(key)
            return self._cache[key]

        clip = self._slice_from_manifest(key) or self._load_legacy_folder(key)

        if clip is None and key != C.ANIM_IDLE:
            log.info("状态 '%s' 暂无专属素材，自动借用 '%s' 动画兜底", key, C.ANIM_IDLE)
            return self.get(C.ANIM_IDLE)

        if clip is None:
            clip = AnimationClip(name=key, frames=[], fps=C.DEFAULT_FPS, loop=True, next_state=None)

        self._put_cache(key, clip)
        return clip

    def get_async(self, state_name: str, on_ready: Callable[[AnimationClip], None]):
        """异步不阻塞主线程地加载动画：命中 LRU 直接回调；未命中走后台线程解码。"""
        key = str(state_name or C.ANIM_IDLE).lower()
        self._request_token += 1
        token = self._request_token

        if key in self._cache:
            self._cache.move_to_end(key)
            on_ready(self._cache[key])
            return

        if key not in self._manifest:
            on_ready(self.get(key))
            return

        worker = _ClipDecodeWorker(dict(self._manifest), self.sprites_dir, key, token, parent=self)
        self._active_workers.add(worker)

        def _on_decoded(st_name: str, images: list, fps: int, loop: bool, next_state, req_token: int):
            if images:
                frames = [QPixmap.fromImage(img) for img in images]
                clip = AnimationClip(name=st_name, frames=frames, fps=fps, loop=loop, next_state=next_state)
                self._put_cache(st_name, clip)
            else:
                clip = self.get(st_name)
            if req_token == self._request_token:
                on_ready(clip)

        worker.decoded.connect(_on_decoded)
        worker.finished.connect(lambda w=worker: self._cleanup_worker(w))
        worker.start()

    def _cleanup_worker(self, worker: QThread):
        self._active_workers.discard(worker)
        worker.deleteLater()

    def preload(self, state_names: list[str] | None = None):
        """只同步预加载指定列表，默认只同步秒加载 idle。"""
        if state_names is not None:
            for name in state_names:
                self.get(name)
        else:
            self.get(C.ANIM_IDLE)

    def preload_background(self, state_names: list[str] | None = None):
        """启动后在后台逐个预热常用动画进 LRU 缓存，彻底消灭主界面冻结。"""
        self.get(C.ANIM_IDLE)
        targets = state_names or ["wave", "happy", "shy", "drag", "thinking", "speaking", "walk", "sleepy"]
        pending = [n for n in targets if n in self._manifest and n not in self._cache]
        if not pending:
            return
        worker = _BgPreloadWorker(dict(self._manifest), self.sprites_dir, pending, parent=self)
        self._active_workers.add(worker)

        def _on_clip(st_name: str, images: list, fps: int, loop: bool, next_state):
            if st_name not in self._cache and images:
                frames = [QPixmap.fromImage(img) for img in images]
                self._put_cache(
                    st_name,
                    AnimationClip(name=st_name, frames=frames, fps=fps, loop=loop, next_state=next_state),
                )

        worker.clip_decoded.connect(_on_clip)
        worker.finished.connect(lambda w=worker: self._cleanup_worker(w))
        worker.start()

    def shutdown(self):
        for w in list(self._active_workers):
            try:
                w.requestInterruption()
                w.wait(800)
            except Exception:
                pass
        self._active_workers.clear()

    def get_preview_pixmap(self, state_name: str, size: int = 68, dpr: float = 2.0) -> Optional[QPixmap]:
        """优先从 assets/thumbs/ 毫秒级直读 256px 高清缩略图并按 2x DPR 渲染，高分屏下依然锐利。"""
        key = str(state_name or C.ANIM_IDLE).lower()
        px_target = max(16, int(round(size * dpr)))
        cache_key = (key, px_target)
        if cache_key in self._preview_cache:
            return self._preview_cache[cache_key]

        pm: Optional[QPixmap] = None
        thumb_file = self.thumbs_dir / f"{key}.png"
        if thumb_file.exists():
            t_pm = QPixmap(str(thumb_file))
            if not t_pm.isNull():
                pm = t_pm

        if pm is None and key in self._cache and self._cache[key].frames:
            pm = self._cache[key].frames[0]

        if pm is None:
            entry = self._manifest.get(key)
            if isinstance(entry, dict) and entry.get("sheet"):
                sheet_path = self.sprites_dir / entry["sheet"]
                if sheet_path.exists():
                    w = int(entry.get("frame_width", 540))
                    h = int(entry.get("frame_height", 540))
                    reader = QImageReader(str(sheet_path))
                    reader.setClipRect(QRect(0, 0, w, h))
                    img = reader.read()
                    if not img.isNull():
                        pm = QPixmap.fromImage(img)

        if pm is None:
            folder = self.sprites_dir / key
            if folder.exists():
                first = next(iter(sorted(folder.glob("*.png"))), None)
                if first:
                    pm = QPixmap(str(first))

        if pm is None or pm.isNull():
            return None

        thumb = pm.scaled(
            px_target,
            px_target,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        thumb.setDevicePixelRatio(dpr)
        self._preview_cache[cache_key] = thumb
        return thumb

    def get_icon_pixmap(self) -> Optional[QPixmap]:
        thumb = self.get_preview_pixmap(C.ANIM_IDLE, size=68, dpr=2.0)
        if thumb is not None and not thumb.isNull():
            return thumb
        idle_clip = self.get(C.ANIM_IDLE)
        if idle_clip.frames:
            return idle_clip.frames[0]
        return None
