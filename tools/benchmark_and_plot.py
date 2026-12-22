"""实测 DesktopPet 素材资源开销与指令响应耗时，并用 PySide6 QPainter 绘制双子图统计图。

用法示例（在项目根目录运行）：
    # 1. 对当前仓库（或指定 v1.0 源码目录）重新实测并绘图：
    python tools/benchmark_and_plot.py --project-root "F:\\42512213张伦\\源代码" --out benchmark_chart.png

    # 2. 不启动 Ollama，仅测试本地素材与离线/本机技能：
    python tools/benchmark_and_plot.py --project-root "F:\\42512213张伦\\源代码" --skip-ollama

    # 3. 直接读取已有 JSON 实测数据重新出图（方便调字号、配色或布局）：
    python tools/benchmark_and_plot.py --from-json v1_bench.json --out benchmark_chart.png
"""
from __future__ import annotations

import argparse
import json
import math
import statistics
import sys
import time
from pathlib import Path

from PIL import Image
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QFont, QImage, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QApplication


# ========================= 1. 数据实测模块 =========================


def collect_asset_stats(project_root: Path, runs: int = 5) -> list[dict]:
    """统计 4 套动作素材的文件体积、有效像素占比与 AssetManager 预加载切帧耗时。"""
    from pet.core.asset_manager import AssetManager

    manifest_path = project_root / "assets" / "animations.json"
    sprites_dir = project_root / "assets" / "sprites"
    raw_dir = project_root / "assets" / "raw"

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    states = [s for s in ("idle", "happy", "drag", "sleep") if s in manifest]

    # 先预热一次 Qt PNG 解码插件，避免第一个动作计入插件冷启动时间
    first_sheet = sprites_dir / manifest[states[0]]["sheet"]
    _ = QPixmap(str(first_sheet))

    results: list[dict] = []
    for state in states:
        meta = manifest[state]
        raw_path = raw_dir / f"{state}.webm"
        sheet_path = sprites_dir / meta["sheet"]

        im = Image.open(sheet_path)
        w, h = im.size
        fw = int(meta["frame_width"])
        fh = int(meta["frame_height"])
        cnt = int(meta["count"])
        fps = int(meta.get("fps", 24))

        # 统计 Alpha >= 20（OPAQUE_ALPHA_THRESHOLD）的非透明像素占比
        hist = im.getchannel("A").histogram()
        opaque_pct = sum(hist[20:]) / (w * h) * 100.0

        # 多轮测 AssetManager 从磁盘读取并切帧到内存的平均耗时
        load_times: list[float] = []
        for _ in range(runs):
            am = AssetManager(manifest_path=manifest_path, sprites_dir=sprites_dir)
            t0 = time.perf_counter()
            _ = am.get(state)
            t1 = time.perf_counter()
            load_times.append((t1 - t0) * 1000.0)

        results.append(
            {
                "state": state,
                "count": cnt,
                "duration_s": round(cnt / max(1, fps), 2),
                "sheet_res": f"{w}x{h}",
                "raw_mb": round(raw_path.stat().st_size / (1024 * 1024), 2) if raw_path.exists() else 0.0,
                "sheet_mb": round(sheet_path.stat().st_size / (1024 * 1024), 2),
                "mem_mb": round((fw * fh * 4 * cnt) / (1024 * 1024), 2),
                "opaque_pct": round(opaque_pct, 1),
                "load_ms": round(statistics.mean(load_times), 1),
            }
        )
    return results


def _bench_callable(fn, runs: int = 5) -> tuple[float, float, float, str]:
    """重复调用 fn 多次，返回 (均值ms, 最小值ms, 最大值ms, 示例输出)。"""
    vals: list[float] = []
    out = ""
    for _ in range(runs):
        t0 = time.perf_counter()
        out = fn()
        t1 = time.perf_counter()
        vals.append((t1 - t0) * 1000.0)
    return (
        round(statistics.mean(vals), 2),
        round(min(vals), 2),
        round(max(vals), 2),
        str(out)[:90],
    )


def collect_latency_stats(skip_ollama: bool = False, ollama_model: str = "qwen2.5:3b") -> list[dict]:
    """实测离线规则、ctypes 硬件查询、目录搜索以及本地 Ollama 的平均响应耗时。"""
    import pet.skills.builtin  # noqa: F401 - 触发 @skill 自动注册
    from pet.agent.agent import Agent
    from pet.agent.llm import OllamaLLM
    from pet.skills.base import execute

    class _DummyTimer:
        def start(self, seconds: int):
            pass

        def cancel(self):
            pass

    ctx = {"timer": _DummyTimer()}
    cases = [
        ("set_timer (离线规则)", lambda: Agent(llm=None, ctx=ctx).handle("定一个10秒倒计时"), 10),
        ("lock_screen (门卫拦截)", lambda: Agent(llm=None, ctx=ctx).handle("帮我锁屏"), 10),
        ("system_status (ctypes)", lambda: execute("system_status", {}, ctx=ctx).message, 10),
        ("get_time (离线规则)", lambda: Agent(llm=None, ctx=ctx).handle("现在几点了"), 10),
        ("search_files (目录搜索)", lambda: execute("search_files", {"keyword": "报告", "scope": "all"}, ctx=ctx).message, 5),
    ]

    results: list[dict] = []
    for label, fn, runs in cases:
        avg, mn, mx, sample = _bench_callable(fn, runs=runs)
        results.append({"item": label, "avg_ms": avg, "min_ms": mn, "max_ms": mx, "sample": sample})

    if not skip_ollama:
        llm = OllamaLLM(model=ollama_model, timeout=30.0)
        if llm.is_available():
            _ = Agent(llm=llm, ctx=ctx).handle("你好")  # 预热模型权重
            avg1, mn1, mx1, s1 = _bench_callable(
                lambda: Agent(llm=llm, ctx=ctx).handle("帮我看看电脑内存和电量"), runs=5
            )
            results.append({"item": f"Ollama工具调用 ({ollama_model})", "avg_ms": avg1, "min_ms": mn1, "max_ms": mx1, "sample": s1})
            avg2, mn2, mx2, s2 = _bench_callable(
                lambda: Agent(llm=llm, ctx=ctx).handle("今天学习有点累，简单鼓励我一句"), runs=5
            )
            results.append({"item": f"Ollama自然闲聊 ({ollama_model})", "avg_ms": avg2, "min_ms": mn2, "max_ms": mx2, "sample": s2})
        else:
            print("[提示] 未检测到运行中的本地 Ollama 服务，已跳过大模型耗时测试。")

    return results


# ========================= 2. QPainter 学术风双子图绘制 =========================


def render_benchmark_chart(assets: list[dict], latency: list[dict], out_path: Path) -> None:
    """用 PySide6 QPainter 在离屏高清画布上绘制双子图（无需 matplotlib 依赖）。"""
    width, height = 2160, 920
    img = QImage(width, height, QImage.Format.Format_ARGB32)
    img.fill(QColor("#FFFFFF"))

    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setRenderHint(QPainter.RenderHint.TextAntialiasing)

    # ---------- 左子图 (a)：素材体积（双柱状图）+ 预加载耗时（右轴折线） ----------
    ax1, ay1, aw1, ah1 = 108, 118, 760, 620
    p.setPen(QColor("#111827"))
    p.setFont(QFont("Microsoft YaHei", 15, QFont.Weight.Bold))
    p.drawText(QRectF(ax1 - 24, 24, aw1 + 88, 46), Qt.AlignmentFlag.AlignCenter, "(a) 四套动作素材文件体积与切帧预加载耗时对比")

    max_mb = max(18.0, math.ceil(max((a["sheet_mb"] for a in assets), default=15.0) / 3.0) * 3.0)
    max_ms = max(420.0, math.ceil(max((a["load_ms"] for a in assets), default=350.0) / 70.0) * 70.0)

    p.setFont(QFont("Consolas", 12))
    for i in range(0, 7):
        v_mb = max_mb * i / 6
        gy = ay1 + ah1 - (i / 6) * ah1
        if i > 0:
            p.setPen(QPen(QColor("#E5E7EB"), 1.0, Qt.PenStyle.DashLine))
            p.drawLine(QPointF(ax1, gy), QPointF(ax1 + aw1, gy))
        p.setPen(QColor("#374151"))
        p.drawText(QRectF(ax1 - 56, gy - 16, 46, 32), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, f"{v_mb:.0f}")
        v_ms = round(max_ms * i / 6)
        p.setPen(QColor("#B4432C"))
        p.drawText(QRectF(ax1 + aw1 + 10, gy - 16, 62, 32), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, f"{v_ms}")

    p.setPen(QPen(QColor("#1F2937"), 2.0))
    p.drawLine(QPointF(ax1, ay1), QPointF(ax1, ay1 + ah1))
    p.drawLine(QPointF(ax1, ay1 + ah1), QPointF(ax1 + aw1, ay1 + ah1))
    p.setPen(QPen(QColor("#B4432C"), 1.8))
    p.drawLine(QPointF(ax1 + aw1, ay1), QPointF(ax1 + aw1, ay1 + ah1))

    p.save()
    p.translate(32, ay1 + ah1 / 2)
    p.rotate(-90)
    p.setPen(QColor("#1F2937"))
    p.setFont(QFont("Microsoft YaHei", 13, QFont.Weight.Bold))
    p.drawText(QRectF(-160, -16, 320, 32), Qt.AlignmentFlag.AlignCenter, "文件体积 (MB)")
    p.restore()

    p.save()
    p.translate(ax1 + aw1 + 88, ay1 + ah1 / 2)
    p.rotate(90)
    p.setPen(QColor("#B4432C"))
    p.setFont(QFont("Microsoft YaHei", 13, QFont.Weight.Bold))
    p.drawText(QRectF(-180, -16, 360, 32), Qt.AlignmentFlag.AlignCenter, "预加载切帧耗时 (ms)")
    p.restore()

    state_labels = {
        "idle": "待机 idle",
        "happy": "开心 happy",
        "drag": "拖拽 drag",
        "sleep": "打瞌睡 sleep",
    }
    col_w = aw1 / max(1, len(assets))
    bar_w = 60
    line_pts: list[tuple[float, float, float]] = []

    for i, a in enumerate(assets):
        cx = ax1 + col_w * (i + 0.5)
        # 原始 WebM 柱
        h_raw = (a["raw_mb"] / max_mb) * ah1
        r_raw = QRectF(cx - bar_w - 4, ay1 + ah1 - h_raw, bar_w, h_raw)
        p.setPen(QPen(QColor("#52657A"), 1.0))
        p.setBrush(QBrush(QColor("#8FA3B8")))
        p.drawRect(r_raw)
        p.setPen(QColor("#334155"))
        p.setFont(QFont("Consolas", 11.5, QFont.Weight.Bold))
        p.drawText(QRectF(r_raw.x() - 12, r_raw.y() - 28, bar_w + 24, 24), Qt.AlignmentFlag.AlignCenter, f"{a['raw_mb']:.2f}")

        # 精灵大图 PNG 柱
        h_sh = (a["sheet_mb"] / max_mb) * ah1
        r_sh = QRectF(cx + 4, ay1 + ah1 - h_sh, bar_w, h_sh)
        p.setPen(QPen(QColor("#1A3A5C"), 1.0))
        p.setBrush(QBrush(QColor("#2B5C8F")))
        p.drawRect(r_sh)
        p.setPen(QColor("#FFFFFF"))
        p.drawText(QRectF(r_sh.x() - 6, r_sh.y() + 10, bar_w + 12, 26), Qt.AlignmentFlag.AlignCenter, f"{a['sheet_mb']:.2f}")

        # X 轴标签
        p.setPen(QColor("#1F2937"))
        p.setFont(QFont("Microsoft YaHei", 12))
        lbl = f"{state_labels.get(a['state'], a['state'])}\n({a['count']}帧)"
        p.drawText(QRectF(cx - 88, ay1 + ah1 + 12, 176, 62), Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop, lbl)

        ly_pt = ay1 + ah1 - (a["load_ms"] / max_ms) * ah1
        line_pts.append((cx, ly_pt, a["load_ms"]))

    # 预加载耗时折线
    p.setPen(QPen(QColor("#C84B31"), 2.8))
    for i in range(len(line_pts) - 1):
        p.drawLine(QPointF(line_pts[i][0], line_pts[i][1]), QPointF(line_pts[i + 1][0], line_pts[i + 1][1]))
    for idx_pt, (cx, ly_pt, val) in enumerate(line_pts):
        p.setPen(QPen(QColor("#FFFFFF"), 2.0))
        p.setBrush(QBrush(QColor("#C84B31")))
        p.drawEllipse(QPointF(cx, ly_pt), 6.5, 6.5)
        p.setPen(QColor("#B4432C"))
        p.setFont(QFont("Consolas", 11.5, QFont.Weight.Bold))
        lx_off = -112 if idx_pt == len(line_pts) - 1 else -60
        ly_off = -14 if idx_pt == len(line_pts) - 1 else -34
        p.drawText(QRectF(cx + lx_off, ly_pt + ly_off, 120, 26), Qt.AlignmentFlag.AlignCenter, f"{val:.1f} ms")

    # 左图图例
    lx, ly_leg = ax1 + 14, ay1 + 8
    p.setPen(QPen(QColor("#CBD5E1"), 1.0))
    p.setBrush(QBrush(QColor(255, 255, 255, 240)))
    p.drawRect(QRectF(lx, ly_leg, 535, 42))
    p.setFont(QFont("Microsoft YaHei", 11.2))
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QBrush(QColor("#8FA3B8")))
    p.drawRect(QRectF(lx + 12, ly_leg + 13, 22, 16))
    p.setPen(QColor("#1F2937"))
    p.drawText(QRectF(lx + 40, ly_leg + 4, 130, 34), Qt.AlignmentFlag.AlignVCenter, "原始 WebM")
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QBrush(QColor("#2B5C8F")))
    p.drawRect(QRectF(lx + 170, ly_leg + 13, 22, 16))
    p.setPen(QColor("#1F2937"))
    p.drawText(QRectF(lx + 198, ly_leg + 4, 145, 34), Qt.AlignmentFlag.AlignVCenter, "精灵大图 PNG")
    p.setPen(QPen(QColor("#C84B31"), 2.6))
    p.drawLine(QPointF(lx + 350, ly_leg + 21), QPointF(lx + 382, ly_leg + 21))
    p.setBrush(QBrush(QColor("#C84B31")))
    p.drawEllipse(QPointF(lx + 366, ly_leg + 21), 5.0, 5.0)
    p.setPen(QColor("#B4432C"))
    p.drawText(QRectF(lx + 390, ly_leg + 4, 140, 34), Qt.AlignmentFlag.AlignVCenter, "预加载耗时")

    # ---------- 右子图 (b)：对数刻度横向条形图 + 41.67ms 单帧预算线 ----------
    bx1, by1, bw1, bh1 = 1320, 118, 790, 620
    p.setPen(QColor("#111827"))
    p.setFont(QFont("Microsoft YaHei", 15, QFont.Weight.Bold))
    p.drawText(QRectF(bx1 - 190, 24, bw1 + 210, 46), Qt.AlignmentFlag.AlignCenter, "(b) 不同技能与对话模式平均响应耗时对比（对数刻度）")

    log_min, log_max = -2.0, 3.45

    def x_of_ms(ms: float) -> float:
        lg = math.log10(max(0.01, ms))
        return bx1 + ((lg - log_min) / (log_max - log_min)) * bw1

    p.setFont(QFont("Consolas", 12))
    for exp, lbl in ((-2, "0.01"), (-1, "0.1"), (0, "1"), (1, "10"), (2, "100"), (3, "1000")):
        gx = x_of_ms(10**exp)
        if exp > -2:
            p.setPen(QPen(QColor("#E5E7EB"), 1.0, Qt.PenStyle.DashLine))
            p.drawLine(QPointF(gx, by1), QPointF(gx, by1 + bh1))
        p.setPen(QColor("#374151"))
        p.drawText(QRectF(gx - 38, by1 + bh1 + 10, 76, 28), Qt.AlignmentFlag.AlignCenter, lbl)

    p.setPen(QColor("#1F2937"))
    p.setFont(QFont("Microsoft YaHei", 13, QFont.Weight.Bold))
    p.drawText(QRectF(bx1, by1 + bh1 + 48, bw1, 34), Qt.AlignmentFlag.AlignCenter, "平均响应耗时 (ms，对数刻度)")

    p.setPen(QPen(QColor("#1F2937"), 2.0))
    p.drawLine(QPointF(bx1, by1), QPointF(bx1, by1 + bh1))
    p.drawLine(QPointF(bx1, by1 + bh1), QPointF(bx1 + bw1, by1 + bh1))

    # 24 fps 单帧时间预算参考线 = 1000 / 24 = 41.67 ms
    x_ref = x_of_ms(41.67)
    p.setPen(QPen(QColor("#C84B31"), 2.2, Qt.PenStyle.DashLine))
    p.drawLine(QPointF(x_ref, by1), QPointF(x_ref, by1 + bh1))
    p.setPen(QColor("#B4432C"))
    p.setFont(QFont("Microsoft YaHei", 11.5, QFont.Weight.Bold))
    p.drawText(QRectF(x_ref - 170, by1 - 34, 340, 28), Qt.AlignmentFlag.AlignCenter, "24fps 单帧预算 (41.67 ms)")

    row_h = bh1 / max(1, len(latency))
    hbar_h = min(46, row_h * 0.56)
    for i, item in enumerate(latency):
        cy = by1 + row_h * (i + 0.5)
        ms = float(item["avg_ms"])
        x_end = x_of_ms(ms)
        over = ms > 41.67
        fill_c = QColor("#C85A3F") if over else QColor("#356A99")
        edge_c = QColor("#9A3B24") if over else QColor("#1F476B")

        p.setPen(QPen(edge_c, 1.0))
        p.setBrush(QBrush(fill_c))
        p.drawRect(QRectF(bx1 + 1, cy - hbar_h / 2, max(6.0, x_end - bx1 - 1), hbar_h))

        label = item["item"].replace("qwen2.5:3b", "3B")
        p.setPen(QColor("#1F2937"))
        p.setFont(QFont("Microsoft YaHei", 11.8))
        p.drawText(QRectF(bx1 - 285, cy - 24, 273, 48), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, label)

        p.setPen(QColor("#9A3B24") if over else QColor("#1F476B"))
        p.setFont(QFont("Consolas", 11.5, QFont.Weight.Bold))
        p.drawText(QRectF(x_end + 10, cy - 16, 145, 32), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, f"{ms:.2f} ms")

    # 右图图例
    p.setPen(QPen(QColor("#CBD5E1"), 1.0))
    p.setBrush(QBrush(QColor(255, 255, 255, 240)))
    p.drawRect(QRectF(bx1 + 410, by1 + 10, 370, 76))
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QBrush(QColor("#356A99")))
    p.drawRect(QRectF(bx1 + 424, by1 + 22, 20, 16))
    p.setPen(QColor("#1F2937"))
    p.setFont(QFont("Microsoft YaHei", 10.8))
    p.drawText(QRectF(bx1 + 452, by1 + 14, 320, 30), Qt.AlignmentFlag.AlignVCenter, "亚毫秒级本机响应 (< 41.67 ms)")
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QBrush(QColor("#C85A3F")))
    p.drawRect(QRectF(bx1 + 424, by1 + 52, 20, 16))
    p.setPen(QColor("#1F2937"))
    p.drawText(QRectF(bx1 + 452, by1 + 44, 320, 30), Qt.AlignmentFlag.AlignVCenter, "超单帧耗时（需 QThread 异步）")

    p.end()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(str(out_path))


def main() -> None:
    parser = argparse.ArgumentParser(description="实测 DesktopPet 资源与响应性能，并绘制双子图统计图")
    parser.add_argument("--project-root", default=str(Path(__file__).resolve().parents[1]), help="待测项目根目录")
    parser.add_argument("--from-json", default="", help="直接从已有 JSON 实测数据绘图，跳过重新测试")
    parser.add_argument("--save-json", default="", help="将本次实测结果保存为 JSON 文件")
    parser.add_argument("--out", default="benchmark_chart.png", help="输出统计图 PNG 路径")
    parser.add_argument("--skip-ollama", action="store_true", help="跳过本地 Ollama 推理耗时测试")
    parser.add_argument("--ollama-model", default="qwen2.5:3b", help="本地 Ollama 测试模型名")
    args = parser.parse_args()

    # 注意：不要设 QT_QPA_PLATFORM=offscreen，这样 Qt 可调用系统原生中文字体且不弹出窗口
    _app = QApplication([])

    if args.from_json:
        data = json.loads(Path(args.from_json).read_text(encoding="utf-8"))
        assets, latency = data["assets"], data["latency"]
    else:
        project_root = Path(args.project_root).resolve()
        src_dir = project_root / "src"
        if str(src_dir) not in sys.path:
            sys.path.insert(0, str(src_dir))
        assets = collect_asset_stats(project_root)
        latency = collect_latency_stats(skip_ollama=args.skip_ollama, ollama_model=args.ollama_model)
        if args.save_json:
            Path(args.save_json).write_text(
                json.dumps({"assets": assets, "latency": latency}, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )

    out_path = Path(args.out).resolve()
    render_benchmark_chart(assets, latency, out_path)
    print(f"统计图已生成: {out_path}")


if __name__ == "__main__":
    main()
