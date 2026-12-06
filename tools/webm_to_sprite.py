"""一键把 assets/raw/*.webm 透明视频，转成网格精灵图（*_sheet.png）+ animations.json。"""
import argparse
import json
import math
import shutil
import subprocess
from pathlib import Path

from PIL import Image


# 按动画状态定好默认配置：循环吗？播完一次后切回谁？
DEFAULT_ANIM_META = {
    "idle": {"loop": True, "next": None},     # 待机：一直循环
    "happy": {"loop": False, "next": "idle"}, # 开心：播完一遍自动回到 idle
    "drag": {"loop": True, "next": None},     # 拖拽：一直循环
    "sleep": {"loop": True, "next": None},    # 睡觉：一直循环
}


def detect_video_codec(video_path: Path) -> str:
    """用 ffprobe 查看视频是用什么编码压缩的（比如 vp9 或 vp8）。"""
    cmd = [
        "ffprobe",
        "-v", "error",
        "-select_streams", "v:0",
        "-show_entries", "stream=codec_name",
        "-of", "default=noprint_wrappers=1:nokey=1",
        str(video_path),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, check=True)
    return res.stdout.strip().lower()


def extract_rgba_frames(video_path: Path, out_dir: Path, fps: int) -> list[Path]:
    """用 FFmpeg 把透明 WebM 按指定帧率拆成一张张带 Alpha 通道的 PNG。"""
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    codec = detect_video_codec(video_path)
    # 关键避坑：vp9 必须用 libvpx-vp9，vp8 必须用 libvpx，否则透明通道会变成黑底！
    decoder_args = []
    if codec == "vp9":
        decoder_args = ["-c:v", "libvpx-vp9"]
    elif codec == "vp8":
        decoder_args = ["-c:v", "libvpx"]

    pattern = str(out_dir / "frame_%04d.png")
    cmd = [
        "ffmpeg",
        "-y",
        "-v", "error",
        *decoder_args,
        "-i", str(video_path),
        "-vf", f"fps={fps}",
        "-pix_fmt", "rgba",
        pattern,
    ]
    subprocess.run(cmd, check=True)
    return sorted(out_dir.glob("frame_*.png"))


def crop_center_square(img: Image.Image) -> Image.Image:
    """把 1280x720 这类宽屏素材从正中间裁成 720x720 正方形，去掉左右多余的透明空气。"""
    w, h = img.size
    if w > h:
        left = (w - h) // 2
        return img.crop((left, 0, left + h, h))
    return img


def fit_to_square_canvas(img: Image.Image, target_size: int, center_square: bool = True) -> Image.Image:
    """把任意宽高比的图片等比缩放到格子内，并居中贴到透明正方形画布上（不压扁不变形）。"""
    rgba = img.convert("RGBA")
    if center_square:
        rgba = crop_center_square(rgba)
    rgba.thumbnail((target_size, target_size), Image.Resampling.LANCZOS)

    canvas = Image.new("RGBA", (target_size, target_size), (0, 0, 0, 0))
    offset_x = (target_size - rgba.width) // 2
    offset_y = (target_size - rgba.height) // 2
    canvas.paste(rgba, (offset_x, offset_y), rgba)
    return canvas


def pack_grid_sheet(
    frame_paths: list[Path],
    sheet_path: Path,
    frame_size: int,
    max_columns: int,
    center_square: bool = True,
) -> tuple[int, int]:
    """把一串单独的帧图按网格拼成一张精灵大图，返回 (实际列数, 总帧数)。"""
    count = len(frame_paths)
    if count == 0:
        raise ValueError("没有抽到任何有效帧，请检查输入视频是否损坏。")

    columns = min(max_columns, count)
    rows = math.ceil(count / columns)

    sheet = Image.new("RGBA", (columns * frame_size, rows * frame_size), (0, 0, 0, 0))
    for idx, frame_file in enumerate(frame_paths):
        with Image.open(frame_file) as raw_im:
            cell = fit_to_square_canvas(raw_im, frame_size, center_square=center_square)
        col = idx % columns
        row = idx // columns
        sheet.paste(cell, (col * frame_size, row * frame_size))

    sheet_path.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(sheet_path, format="PNG")
    return columns, count


def main():
    parser = argparse.ArgumentParser(description="将透明 WebM 批量转换为网格精灵图与 animations.json")
    parser.add_argument("--raw-dir", default="assets/raw", help="原始 .webm 存放目录")
    parser.add_argument("--fps", type=int, default=24, help="抽帧帧率（原片为 24fps，保持原帧率更丝滑）")
    parser.add_argument("--size", type=int, default=360, help="桌宠每一格动画的边长像素（默认 360）")
    parser.add_argument("--cols", type=int, default=12, help="精灵图每行最多放几帧（防止图片过宽）")
    parser.add_argument("--no-crop-square", action="store_true", help="关闭宽屏居中裁方（保留整张 16:9 画布）")
    parser.add_argument("--keep-frames", action="store_true", help="是否保留 assets/frames/ 里的散图用于排查")
    args = parser.parse_args()

    root = Path(__file__).resolve().parents[1]
    raw_dir = Path(args.raw_dir)
    if not raw_dir.is_absolute():
        raw_dir = root / raw_dir

    frames_root = root / "assets" / "frames"
    sprites_dir = root / "assets" / "sprites"
    manifest_path = root / "assets" / "animations.json"

    webm_files = sorted(raw_dir.glob("*.webm"))
    if not webm_files:
        print(f"没有在 {raw_dir} 找到任何 .webm 文件，请先把透明视频放进去。")
        return

    manifest = {}
    for video in webm_files:
        state_name = video.stem.lower()
        print(f"[处理中] {video.name} -> 状态名 '{state_name}' ...")

        temp_frames_dir = frames_root / state_name
        frame_paths = extract_rgba_frames(video, temp_frames_dir, args.fps)

        sheet_filename = f"{state_name}_sheet.png"
        sheet_path = sprites_dir / sheet_filename
        cols, count = pack_grid_sheet(
            frame_paths,
            sheet_path,
            args.size,
            args.cols,
            center_square=not args.no_crop_square,
        )

        meta = DEFAULT_ANIM_META.get(state_name, {"loop": True, "next": None})
        manifest[state_name] = {
            "sheet": sheet_filename,
            "frame_width": args.size,
            "frame_height": args.size,
            "columns": cols,
            "count": count,
            "fps": args.fps,
            "loop": meta["loop"],
            "next": meta["next"],
        }
        print(f"  ✅ 已生成精灵图: assets/sprites/{sheet_filename} ({count} 帧, {cols} 列)")

        if not args.keep_frames and temp_frames_dir.exists():
            shutil.rmtree(temp_frames_dir)

    manifest_path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\n🎉 全部完成！动画说明书已写入: {manifest_path}")


if __name__ == "__main__":
    main()