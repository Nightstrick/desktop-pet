"""计时类内置技能 —— 设置倒计时。"""
from pet.skills.base import skill


@skill(
    "set_timer",
    "设置一个指定秒数的倒计时，到点后会主动通过气泡和通知提醒你",
    {
        "seconds": {
            "type": "integer",
            "description": "倒计时的时长（单位必须为秒，如 5 分钟换算为 300）",
        }
    },
    category="计时",
)
def set_timer(seconds: int, ctx=None) -> str:
    """检查倒计时秒数是否合法；如果工具箱 ctx 里带了计时器，就真的开始倒数。"""
    try:
        sec = int(seconds)
    except (TypeError, ValueError):
        return "倒计时秒数需要传入纯数字哦"

    if sec <= 0:
        return "倒计时的时长至少要大于 0 秒呀~"

    # ctx 是外部传进来的"工具箱"：里面如果装了计时服务，就喊它真正开始倒数
    if ctx and "timer" in ctx:
        ctx["timer"].start(sec)

    m, s = divmod(sec, 60)
    time_repr = f"{m} 分 {s} 秒" if m > 0 else f"{s} 秒"
    return f"收到！为你开启了 {time_repr} 的倒计时，到时候我会提醒你的~"