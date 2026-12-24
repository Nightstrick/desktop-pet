"""真白圆形头像加载与自定义 Q 版头像读写工具（设置中心与连续对话窗口共用）。"""
from pathlib import Path
from typing import Optional

from PySide6.QtCore import Qt
from PySide6.QtGui import QImage, QPixmap

from pet.core.logging import log_swallowed
from pet.paths import CUSTOM_AVATAR, SPRITES, THUMBS, UI_ASSETS


def custom_avatar_path() -> Optional[Path]:
    """返回生效中的自定义 Q 版头像路径（优先用户目录 mashiro_avatar.png，其次打包资源 assets/ui/mashiro_avatar.png）。"""
    for cand in (CUSTOM_AVATAR, UI_ASSETS / "mashiro_avatar.png"):
        if cand.exists() and cand.is_file():
            return cand
    return None


def has_custom_avatar() -> bool:
    return custom_avatar_path() is not None


def _square_cover_pixmap(img: QImage, size: int, dpr: float = 2.0) -> Optional[QPixmap]:
    if img.isNull():
        return None
    w, h = img.width(), img.height()
    side = min(w, h)
    if side <= 0:
        return None
    x0 = (w - side) // 2
    y0 = (h - side) // 2
    cropped = img.copy(x0, y0, side, side)
    px = max(16, int(round(size * max(1.0, float(dpr)))))
    scaled = cropped.scaled(
        px,
        px,
        Qt.AspectRatioMode.KeepAspectRatioByExpanding,
        Qt.TransformationMode.SmoothTransformation,
    )
    pm = QPixmap.fromImage(scaled)
    pm.setDevicePixelRatio(max(1.0, float(dpr)))
    return pm


def load_mashiro_avatar(
    asset_manager=None,
    *,
    size: int = 72,
    dpr: float = 2.0,
    emotion: str = "idle",
    prefer_custom: bool = True,
) -> Optional[QPixmap]:
    """加载高分屏锐利的真白头像：优先自定义 Q 版头像，未设置时对 idle 立绘做面部居中特写裁切。"""
    if prefer_custom:
        cp = custom_avatar_path()
        if cp is not None:
            im = QImage(str(cp))
            pm = _square_cover_pixmap(im, size=size, dpr=dpr)
            if pm is not None:
                return pm

    # 情绪非 idle 且未启用自定义头像时，优先使用对应动作缩略图
    if emotion and emotion != "idle" and asset_manager is not None:
        pm = asset_manager.get_preview_pixmap(emotion, size=size, dpr=dpr)
        if pm is not None and not pm.isNull():
            return pm

    # 默认待机头像：从 540x540 idle 雪碧图首帧做面部居中裁切，避免全身缩小留白过多
    try:
        sheet_p = SPRITES / "idle_sheet.png"
        if sheet_p.exists():
            im = QImage(str(sheet_p))
            if not im.isNull() and im.width() >= 540 and im.height() >= 540:
                face = im.copy(int(540 * 0.23), int(540 * 0.10), int(540 * 0.54), int(540 * 0.54))
                pm = _square_cover_pixmap(face, size=size, dpr=dpr)
                if pm is not None:
                    return pm
        thumb_p = THUMBS / "idle.png"
        if thumb_p.exists():
            im = QImage(str(thumb_p))
            if not im.isNull():
                sw, sh = im.width(), im.height()
                face = im.copy(int(sw * 0.20), int(sh * 0.08), int(sw * 0.60), int(sh * 0.60))
                pm = _square_cover_pixmap(face, size=size, dpr=dpr)
                if pm is not None:
                    return pm
    except Exception as exc:
        log_swallowed("avatar_utils.load_default", exc)

    if asset_manager is not None:
        return asset_manager.get_preview_pixmap(emotion or "idle", size=size, dpr=dpr)
    return None


def save_custom_avatar(src_path: str | Path, dest: Path | None = None) -> Path:
    """将用户选择的图片居中裁方并缩放到不超过 512×512 PNG 保存为自定义真白头像。"""
    src = Path(src_path)
    im = QImage(str(src))
    if im.isNull():
        raise ValueError(f"无法读取图片文件：{src}")
    w, h = im.width(), im.height()
    side = min(w, h)
    sq = im.copy((w - side) // 2, (h - side) // 2, side, side)
    if side > 512:
        sq = sq.scaled(
            512,
            512,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
    target = dest or CUSTOM_AVATAR
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(".tmp.png")
    if not sq.save(str(tmp), "PNG"):
        raise OSError(f"保存头像失败：{target}")
    tmp.replace(target)
    return target


def reset_custom_avatar(dest: Path | None = None) -> bool:
    """移除用户自定义的本地头像文件，恢复默认真白头像。"""
    target = dest or CUSTOM_AVATAR
    if target.exists():
        target.unlink()
        return True
    return False
