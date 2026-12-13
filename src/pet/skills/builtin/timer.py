"""计时类内置技能 —— 新增命名并发倒计时、查看与取消倒计时。"""
from pet.skills.base import skill


def _fmt_duration(sec: int) -> str:
    m, s = divmod(max(0, int(sec)), 60)
    h, m = divmod(m, 60)
    if h > 0:
        return f"{h} 小时 {m} 分 {s} 秒"
    if m > 0:
        return f"{m} 分 {s} 秒" if s else f"{m} 分钟"
    return f"{s} 秒"


@skill(
    "set_timer",
    "设置一个指定秒数和名称的倒计时，支持同时开多个，到点后主动气泡和通知提醒",
    {
        "seconds": {
            "type": "integer",
            "description": "倒计时的时长（单位为秒，如 5 分钟换算为 300）",
        },
        "label": {
            "type": "string",
            "description": "倒计时用途说明（可选），如：泡面、番茄钟、休息",
        },
    },
    category="计时",
    emotion="excited",
)
def set_timer(seconds: int, label: str = "倒计时", ctx=None) -> str:
    try:
        sec = int(seconds)
    except (TypeError, ValueError):
        return "倒计时秒数需要传入纯数字哦"

    if sec <= 0:
        return "倒计时的时长至少要大于 0 秒呀~"

    clean_label = (label or "倒计时").strip() or "倒计时"
    if ctx and "timer" in ctx and ctx["timer"] is not None:
        timer_svc = ctx["timer"]
        if hasattr(timer_svc, "add_timer"):
            timer_svc.add_timer(sec, label=clean_label)
        else:
            timer_svc.start(sec)

    prefix = f"「{clean_label}」" if clean_label != "倒计时" else ""
    return f"收到！为你开启了 {prefix}{_fmt_duration(sec)} 的倒计时，到时候我会提醒你的~"


@skill(
    "manage_timers",
    "查看当前正在运行的所有倒计时，或者取消全部/指定编号的倒计时",
    {
        "action": {
            "type": "string",
            "enum": ["list", "cancel", "clear"],
            "description": "list 查看当前倒计时；cancel 或 clear 取消倒计时",
        },
        "timer_id": {
            "type": "string",
            "description": "取消指定编号（如 t1）时填写；留空取消全部",
        },
    },
    category="计时",
    emotion="speaking",
)
def manage_timers(action: str = "list", timer_id: str = "", ctx=None) -> str:
    timer_svc = ctx.get("timer") if isinstance(ctx, dict) else None
    if timer_svc is None:
        return "当前计时服务尚未连接。"

    act = (action or "list").strip().lower()
    if act in ("cancel", "clear"):
        tid = (timer_id or "").strip() or None
        ok = timer_svc.cancel_timer(tid) if hasattr(timer_svc, "cancel_timer") else (timer_svc.cancel() or True)
        return "已帮你取消对应的倒计时啦~" if ok else "当前没有正在进行的倒计时哦。"

    items = timer_svc.list_timers() if hasattr(timer_svc, "list_timers") else []
    if not items:
        return "现在没有正在运行的倒计时哦，想定一个直接跟我说~ ⏰"

    lines = [f"当前有 {len(items)} 个进行中的倒计时："]
    for it in items:
        lines.append(f"• [{it['id']}] {it['label']}：还剩 {_fmt_duration(it['left'])}")
    return "\n".join(lines)
