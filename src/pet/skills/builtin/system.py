"""系统交互类内置技能 —— 查时间、开软件、锁屏幕。"""
import ctypes
import datetime
import os

from pet.skills.base import skill


@skill("get_time", "获取当前准确的日期与时间", {}, category="系统")
def get_time(ctx=None) -> str:
    """查看电脑当前系统时间，拼成一句亲切的中文返回。"""
    now = datetime.datetime.now()
    weekdays = ["星期一", "星期二", "星期三", "星期四", "星期五", "星期六", "星期日"]
    weekday_str = weekdays[now.weekday()]
    return f"现在是 {now:%Y年%m月%d日} {weekday_str} {now:%H:%M:%S}"


@skill(
    "open_app",
    "在电脑上打开一个指定的常用应用程序",
    {
        "name": {
            "type": "string",
            "description": "应用程序中文名或别名，例如：记事本、计算器、画图、写字板",
        }
    },
    category="系统",
)
def open_app(name: str, ctx=None) -> str:
    """根据中文软件名查表翻译成 Windows 命令，然后直接打开软件。"""
    # 中文名字 -> Windows 真正认识的程序名对照表
    alias_table = {
        "记事本": "notepad",
        "计算器": "calc",
        "画图": "mspaint",
        "写字板": "write",
        "任务管理器": "taskmgr",
        "资源管理器": "explorer",
        "命令行": "cmd",
        "控制台": "cmd",
    }
    target = alias_table.get(name.strip(), name.strip())

    try:
        # 让 Windows 资源管理器帮你双击打开这个软件（不会闪出黑框命令行）
        os.startfile(target)
        return f"好嘞，已经为你打开「{name}」啦！"
    except OSError:
        supported = "、".join(list(alias_table.keys())[:4])
        return f"小桌宠没能找到「{name}」，我目前认识这些小伙伴：{supported} 哦~"


@skill("lock_screen", "快速锁定当前 Windows 电脑屏幕", {}, dangerous=True, category="系统")
def lock_screen(ctx=None) -> str:
    """调用 Windows 自带的锁屏功能。因为会打断工作，必须标为 dangerous=True！"""
    # 直接调用 Windows 底层系统库 user32.dll 里的锁屏功能
    ctypes.windll.user32.LockWorkStation()
    return "已为你锁定屏幕，注意休息眼睛哦~"