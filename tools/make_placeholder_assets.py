"""生成占位动画帧：一个会浮动的圆，用来测试动画系统"""
from pathlib import Path
from PIL import Image, ImageDraw
import math

OUT = Path(__file__).parent.parent / "assets" / "sprites" / "happy"#向上两级后找文件夹
OUT.mkdir(parents=True, exist_ok=True)  #按路径创建文件夹

SIZE = 200
N = 8                      


def make_frame(i: int) -> Image.Image:
    img = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))   # ← 全透明背景
    d = ImageDraw.Draw(img)  #画笔

    phase = i / N * 2 * math.pi
    dy = int(math.sin(phase) * 8)                          # 上下浮动 ±8px
 #   color = (255, int(140 + 60 * math.sin(phase)), 0, 230)
    color = (int(80 + 80 * abs(math.sin(phase))), 220, 80, 230) 
    pad = 20
    d.ellipse((pad, pad + dy, SIZE - pad, SIZE - pad + dy), fill=color)#画椭圆

    for ex in (0.36, 0.60):
        cx, cy = int(SIZE * ex), int(SIZE * 0.42) + dy
        d.ellipse((cx, cy, cx + 18, cy + 18), fill=(255, 255, 255, 255))
        d.ellipse((cx + 5, cy + 5, cx + 13, cy + 13), fill=(40, 40, 40, 255))

    return img


if __name__ == "__main__":
    for i in range(N):
        make_frame(i).save(OUT / f"idle_{i:03d}.png")
    print(f"✅ 生成 {N} 帧 → {OUT}")