"""一键把透明 .webm 视频批量转为网格精灵图（*_sheet.png）+ animations.json。"""
import argparse
from concurrent.futures import ProcessPoolExecutor, as_completed
import json
import math
import shutil
import subprocess
from pathlib import Path

from PIL import Image


# 把 Shirone 成品库里的文件名（去扩展名）映射为精简的状态英文名
# 注：同时兼容早期直接用状态名命名的文件（如 idle.webm -> idle）
SHIRONE_FILENAME_MAP = {
    "01_idle_normal_transparent": "idle",
    "02_idle_sleepy_transparent": "sleepy",
    "03_idle_curious_transparent": "curious",
    "04_emotion_shy_transparent": "shy",
    "05_emotion_happy_transparent": "happy",
    "06_talk_speaking_transparent": "speaking",
    "07_move_walk_transparent": "walk",
    "08_action_eat_transparent": "eat",
    "09_emotion_angry_transparent": "angry",
    "10_action_music_transparent": "music",
    "11_action_dragged_transparent": "drag",
    "12_idle_sleep_loop_transparent": "sleep",
    "13_action_coding_transparent": "coding",
    "14_emotion_surprised_transparent": "surprised",
    "15_emotion_sad_transparent": "sad",
    "16_emotion_thinking_transparent": "thinking",
    "17_emotion_smug_transparent": "smug",
    "18_emotion_excited_transparent": "excited",
    # 选用更自然的 v2 挥手版本，跳过旧版 19_action_wave_transparent
    "19_action_wave_v2_transparent": "wave",
    "20_action_stretch_transparent": "stretch",
    "22_action_drink_tea_transparent": "drink_tea",
    "23_action_read_book_transparent": "read_book",
    "24_action_peekaboo_transparent": "peekaboo",
    "25_move_run_transparent": "run",
    "26_emotion_thinking_ponder_transparent": "thinking_ponder",
    "27_emotion_thinking_muse_transparent": "thinking_muse",
}

IGNORED_STEMS = {"19_action_wave_transparent"}

# 24 套动作状态默认播放规则：是否循环 + 单次播完后切回哪个状态
DEFAULT_ANIM_META = {
    "idle": {"loop": True, "next": None},
    "sleepy": {"loop": False, "next": "sleep"},
    "curious": {"loop": False, "next": "idle"},
    "sleep": {"loop": True, "next": None},
    "shy": {"loop": False, "next": "idle"},
    "happy": {"loop": False, "next": "idle"},
    "angry": {"loop": False, "next": "idle"},
    "surprised": {"loop": False, "next": "idle"},
    "sad": {"loop": False, "next": "idle"},
    "thinking": {"loop": True, "next": None},
    "thinking_ponder": {"loop": True, "next": None},
    "thinking_muse": {"loop": True, "next": None},
    "smug": {"loop": False, "next": "idle"},
    "excited": {"loop": False, "next": "idle"},
    "speaking": {"loop": True, "next": None},
    "walk": {"loop": True, "next": None},
    "run": {"loop": True, "next": None},
    "eat": {"loop": False, "next": "idle"},
    "music": {"loop": True, "next": None},
    "drag": {"loop": True, "next": None},
    "coding": {"loop": True, "next": None},
    "wave": {"loop": False, "next": "idle"},
    "stretch": {"loop": False, "next": "idle"},
    "drink_tea": {"loop": False, "next": "idle"},
    "read_book": {"loop": True, "next": None},
    "peekaboo": {"loop": False, "next": "idle"},
}


def resolve_state_name(video: Path) -> str | None:
    stem = video.stem.lower()
    if stem in IGNORED_STEMS:
        return None
    return SHIRONE_FILENAME_MAP.get(stem, stem)


def detect_video_codec(video_path: Path) -> str:
    """用 ffprobe 查看视频编码（比如 vp9 或 vp8）。"""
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
    """用 FFmpeg 把透明 WebM 按指定帧率拆成带 Alpha 通道的 PNG。"""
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
    """把 1280x720 宽屏帧居中裁成正方形，去掉左右多余透明留白。"""
    w, h = img.size
    if w > h:
        left = (w - h) // 2
        return img.crop((left, 0, left + h, h))
    return img


def fit_to_square_canvas(img: Image.Image, target_size: int, center_square: bool = True) -> Image.Image:
    """等比缩放并居中贴到透明正方形画布上。"""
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
    """把帧序列按网格拼成精灵大图，返回 (实际列数, 总帧数)。"""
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


def save_thumb_from_sheet(sheet_path: Path, thumb_path: Path, w: int, h: int, thumb_size: int = 256):
    """从精灵图第 1 格裁取 256x256 高清缩略图，兼顾 Retina 清晰度与毫秒级加载。"""
    thumb_path.parent.mkdir(parents=True, exist_ok=True)
    with Image.open(sheet_path) as sheet_im:
        first_cell = sheet_im.crop((0, 0, w, h)).convert("RGBA")
    first_cell.thumbnail((thumb_size, thumb_size), Image.Resampling.LANCZOS)
    first_cell.save(thumb_path, format="PNG")


def generate_all_thumbs(manifest_path: Path, sprites_dir: Path, thumbs_dir: Path, thumb_size: int = 256):
    """为 animations.json 中的全部动作生成轻量缩略图。"""
    if not manifest_path.exists():
        print(f"未找到清单文件: {manifest_path}")
        return
    data = json.loads(manifest_path.read_text(encoding="utf-8"))
    count = 0
    for state_name, entry in data.items():
        if not isinstance(entry, dict) or not entry.get("sheet"):
            continue
        sp = sprites_dir / entry["sheet"]
        if not sp.exists():
            continue
        w = int(entry.get("frame_width", 360))
        h = int(entry.get("frame_height", 360))
        tp = thumbs_dir / f"{state_name}.png"
        save_thumb_from_sheet(sp, tp, w, h, thumb_size=thumb_size)
        count += 1
    print(f"已生成 {count} 张轻量缩略图 -> {thumbs_dir}")


def _process_one(task: dict) -> tuple[str, dict]:
    video = Path(task["video"])
    state_name = task["state_name"]
    temp_frames_dir = Path(task["temp_frames_dir"])
    sheet_path = Path(task["sheet_path"])
    sheet_filename = task["sheet_filename"]
    fps = task["fps"]
    size = task["size"]
    cols = task["cols"]
    center_square = task["center_square"]
    keep_frames = task["keep_frames"]

    frame_paths = extract_rgba_frames(video, temp_frames_dir, fps)
    actual_cols, count = pack_grid_sheet(
        frame_paths,
        sheet_path,
        size,
        cols,
        center_square=center_square,
    )
    if not keep_frames and temp_frames_dir.exists():
        shutil.rmtree(temp_frames_dir, ignore_errors=True)

    meta = DEFAULT_ANIM_META.get(state_name, {"loop": True, "next": None})
    entry = {
        "sheet": sheet_filename,
        "frame_width": size,
        "frame_height": size,
        "columns": actual_cols,
        "count": count,
        "fps": fps,
        "loop": meta["loop"],
        "next": meta["next"],
    }
    return state_name, entry


def main():
    parser = argparse.ArgumentParser(description="将透明 WebM 批量转换为网格精灵图与 animations.json")
    parser.add_argument("--raw-dir", default="assets/raw", help="原始 .webm 存放目录")
    parser.add_argument("--fps", type=int, default=24, help="抽帧帧率（默认 24fps）")
    parser.add_argument("--size", type=int, default=540, help="每一格边长像素（默认 540 超清超采）")
    parser.add_argument("--cols", type=int, default=12, help="每行最多放几帧（默认 12）")
    parser.add_argument("--no-crop-square", action="store_true", help="关闭宽屏居中裁方")
    parser.add_argument("--keep-frames", action="store_true", help="保留 assets/frames/ 散图")
    parser.add_argument("--skip-existing", action="store_true", help="跳过已存在精灵图的动作")
    parser.add_argument("--thumbs-only", action="store_true", help="仅从现有精灵图快速生成 256x256 缩略图")
    parser.add_argument("--workers", type=int, default=4, help="并行处理进程数（默认 4）")
    args = parser.parse_args()

    root = Path(__file__).resolve().parents[1]
    raw_dir = Path(args.raw_dir)
    if not raw_dir.is_absolute():
        raw_dir = root / raw_dir

    frames_root = root / "assets" / "frames"
    sprites_dir = root / "assets" / "sprites"
    thumbs_dir = root / "assets" / "thumbs"
    manifest_path = root / "assets" / "animations.json"

    if args.thumbs_only:
        generate_all_thumbs(manifest_path, sprites_dir, thumbs_dir)
        return

    existing_manifest = {}
    if manifest_path.exists():
        try:
            loaded = json.loads(manifest_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                existing_manifest = loaded
        except Exception:
            existing_manifest = {}

    webm_files = sorted(raw_dir.glob("*.webm"))
    if not webm_files:
        print(f"没有在 {raw_dir} 找到任何 .webm 文件。")
        return

    manifest = dict(existing_manifest) if args.skip_existing else {}
    tasks = []
    for video in webm_files:
        state_name = resolve_state_name(video)
        if state_name is None:
            print(f"[跳过归档版本] {video.name}")
            continue
        sheet_filename = f"{state_name}_sheet.png"
        sheet_path = sprites_dir / sheet_filename
        if args.skip_existing and sheet_path.exists() and sheet_path.stat().st_size > 0 and state_name in existing_manifest:
            meta = DEFAULT_ANIM_META.get(state_name)
            if meta:
                manifest[state_name]["loop"] = meta["loop"]
                manifest[state_name]["next"] = meta["next"]
            print(f"[已存在跳过] {video.name} -> '{state_name}'")
            continue

        tasks.append(
            {
                "video": str(video),
                "state_name": state_name,
                "temp_frames_dir": str(frames_root / state_name),
                "sheet_path": str(sheet_path),
                "sheet_filename": sheet_filename,
                "fps": args.fps,
                "size": args.size,
                "cols": args.cols,
                "center_square": not args.no_crop_square,
                "keep_frames": args.keep_frames,
            }
        )

    if tasks:
        worker_count = max(1, min(args.workers, len(tasks)))
        print(f"开始处理 {len(tasks)} 个动作视频（并发 {worker_count}）...")
        if worker_count == 1:
            for t in tasks:
                st, entry = _process_one(t)
                manifest[st] = entry
                print(f"  [OK] {st}: {entry['count']} 帧 -> {entry['sheet']}")
        else:
            with ProcessPoolExecutor(max_workers=worker_count) as pool:
                fut_map = {pool.submit(_process_one, t): t["state_name"] for t in tasks}
                for fut in as_completed(fut_map):
                    st, entry = fut.result()
                    manifest[st] = entry
                    print(f"  [OK] {st}: {entry['count']} 帧 -> {entry['sheet']}")

    if not args.keep_frames and frames_root.exists():
        shutil.rmtree(frames_root, ignore_errors=True)

    # 按状态名顺序整理清单
    ordered_keys = list(DEFAULT_ANIM_META.keys())
    sorted_manifest = {k: manifest[k] for k in ordered_keys if k in manifest}
    for k, v in sorted(manifest.items()):
        if k not in sorted_manifest:
            sorted_manifest[k] = v

    manifest_path.write_text(json.dumps(sorted_manifest, indent=2, ensure_ascii=False), encoding="utf-8")
    generate_all_thumbs(manifest_path, sprites_dir, thumbs_dir)
    print(f"\n全部完成！共 {len(sorted_manifest)} 套动作已写入: {manifest_path}")


if __name__ == "__main__":
    main()
