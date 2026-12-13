"""系统与常用操作技能 —— 查时间、智能启动软件/开始菜单扫描、打开网页搜索、截图、锁屏与电源控制。"""
import ctypes
import datetime
import os
from pathlib import Path
import shutil
import subprocess
import urllib.parse
import webbrowser

from pet.skills.base import skill


BUILTIN_APP_ALIASES = {
    "记事本": "notepad",
    "notepad": "notepad",
    "计算器": "calc",
    "calc": "calc",
    "画图": "mspaint",
    "写字板": "write",
    "任务管理器": "taskmgr",
    "资源管理器": "explorer",
    "文件夹": "explorer",
    "命令行": "cmd",
    "控制台": "cmd",
    "cmd": "cmd",
    "终端": "wt",
    "powershell": "powershell",
    "系统设置": "ms-settings:",
    "设置": "ms-settings:",
    "控制面板": "control",
    "截图工具": "snippingtool",
    "录音机": "explorer shell:AppsFolder\\Microsoft.WindowsSoundRecorder_8wekyb3d8bbwe!App",
    "浏览器": "https://www.bing.com",
    "游览器": "https://www.bing.com",
    "上网": "https://www.bing.com",
    "网页": "https://www.bing.com",
    "edge": "msedge",
    "chrome": "chrome",
    "vscode": "code",
    "vs code": "code",
    "微信": "WeChat",
    "wechat": "WeChat",
    "qq": "QQ",
    "网易云": "cloudmusic",
    "网易云音乐": "cloudmusic",
    "wps": "wps",
    "word": "winword",
    "excel": "excel",
    "ppt": "powerpnt",
    "powerpoint": "powerpnt",
}


def _find_shortcut_match(query: str) -> str | None:
    """在开始菜单与桌面快捷方式中按关键词模糊查找软件。"""
    q = query.strip().lower()
    if not q:
        return None
    dirs = [
        Path(os.getenv("APPDATA", "")) / "Microsoft" / "Windows" / "Start Menu" / "Programs",
        Path(os.getenv("PROGRAMDATA", r"C:\ProgramData")) / "Microsoft" / "Windows" / "Start Menu" / "Programs",
        Path.home() / "Desktop",
    ]
    for root in dirs:
        if not root.exists():
            continue
        for p in root.rglob("*.lnk"):
            if q in p.stem.lower():
                return str(p)
    return None


@skill("get_time", "获取当前准确的日期与时间", {}, category="系统", emotion="speaking")
def get_time(ctx=None) -> str:
    """查看电脑当前系统时间。"""
    now = datetime.datetime.now()
    weekdays = ["星期一", "星期二", "星期三", "星期四", "星期五", "星期六", "星期日"]
    return f"现在是 {now:%Y年%m月%d日} {weekdays[now.weekday()]} {now:%H:%M:%S}"


@skill(
    "open_app",
    "智能打开电脑上的软件或自定义快捷程序（支持常用软件、系统工具和开始菜单快捷方式）",
    {
        "name": {
            "type": "string",
            "description": "应用程序名或关键词，例如：记事本、计算器、微信、浏览器、VSCode、终端、设置",
        }
    },
    category="系统",
    emotion="happy",
)
def open_app(name: str, ctx=None) -> str:
    """按 自定义别名 -> 内置别名 -> PATH 可执行程序 -> 开始菜单快捷方式 顺序智能启动。"""
    raw_name = (name or "").strip()
    if not raw_name:
        return "主人想打开哪个软件呀？告诉我名字就行~"

    lower_key = raw_name.lower()
    cfg = ctx.get("config") if isinstance(ctx, dict) else None
    custom_apps = cfg.get("custom_apps", {}) if cfg and hasattr(cfg, "get") else {}

    target = None
    if isinstance(custom_apps, dict):
        for k, v in custom_apps.items():
            if str(k).strip().lower() == lower_key and v:
                target = str(v).strip()
                break

    if target is None:
        target = BUILTIN_APP_ALIASES.get(raw_name) or BUILTIN_APP_ALIASES.get(lower_key)

    if target is None:
        which_path = shutil.which(raw_name)
        if which_path:
            target = which_path

    if target is None:
        target = _find_shortcut_match(raw_name) or raw_name

    try:
        if target.startswith(("http://", "https://")):
            webbrowser.open(target)
        else:
            os.startfile(target)
        return f"好嘞，已经为你打开「{raw_name}」啦！"
    except OSError:
        shortcut = _find_shortcut_match(raw_name)
        if shortcut and shortcut != target:
            try:
                os.startfile(shortcut)
                return f"在开始菜单找到并打开了「{Path(shortcut).stem}」！"
            except OSError:
                pass
        return f"小桌宠没能直接找到「{raw_name}」呢，可以在【设置 → 技能与快捷】里给它配个自定义路径~"


SEARCH_ENGINES = {
    "bing": "https://www.bing.com/search?q={q}",
    "baidu": "https://www.baidu.com/s?wd={q}",
    "google": "https://www.google.com/search?q={q}",
    "bilibili": "https://search.bilibili.com/all?keyword={q}",
    "github": "https://github.com/search?q={q}",
    "zhihu": "https://www.zhihu.com/search?type=content&q={q}",
}


@skill(
    "open_url",
    "用默认浏览器打开指定网址，或在 Bing/百度/B站/GitHub 上搜索关键词",
    {
        "target": {
            "type": "string",
            "description": "完整网址（如 https://github.com）或要搜索的关键词",
        },
        "engine": {
            "type": "string",
            "description": "当 target 是搜索关键词时使用的平台：bing、baidu、google、bilibili、github、zhihu（默认 bing）",
        },
    },
    category="网络",
    emotion="excited",
)
def open_url(target: str, engine: str = "bing", ctx=None) -> str:
    raw = (target or "").strip()
    if not raw:
        return "要打开什么网址，或者想让我帮你搜点什么呀？"

    low = raw.lower()
    if low.startswith(("javascript:", "file:", "vbscript:")):
        return "为了电脑安全，只支持打开 http/https 网页链接哦。"

    if low.startswith(("http://", "https://")):
        url = raw
        msg = f"已在浏览器为你打开：{raw}"
    elif "." in raw and " " not in raw and not raw.endswith("."):
        url = f"https://{raw}"
        msg = f"已在浏览器为你打开：{url}"
    else:
        eng_key = (engine or "bing").strip().lower()
        tpl = SEARCH_ENGINES.get(eng_key, SEARCH_ENGINES["bing"])
        url = tpl.format(q=urllib.parse.quote(raw))
        msg = f"已在 {eng_key} 为你搜索「{raw}」~"

    webbrowser.open(url)
    return msg


@skill(
    "take_screenshot",
    "截取当前整个桌面屏幕，并保存为图片到系统图片目录",
    {},
    category="实用",
    emotion="happy",
)
def take_screenshot(ctx=None) -> str:
    out_dir = Path.home() / "Pictures" / "DesktopPet_Screenshots"
    out_dir.mkdir(parents=True, exist_ok=True)
    fname = datetime.datetime.now().strftime("shot_%Y%m%d_%H%M%S.png")
    out_path = out_dir / fname

    saved = False
    try:
        from PySide6.QtGui import QGuiApplication

        screen = QGuiApplication.primaryScreen()
        if screen is not None:
            pm = screen.grabWindow(0)
            if not pm.isNull() and pm.save(str(out_path), "PNG"):
                saved = True
    except Exception:
        saved = False

    if not saved:
        from PIL import ImageGrab

        img = ImageGrab.grab()
        img.save(str(out_path), "PNG")

    return f"咔嚓！已截图保存到 Pictures/DesktopPet_Screenshots/{fname}"


@skill("lock_screen", "快速锁定当前 Windows 电脑屏幕", {}, dangerous=True, category="系统", emotion="shy")
def lock_screen(ctx=None) -> str:
    """调用 Windows 自带的锁屏功能（高危操作，必须二次确认）。"""
    ctypes.windll.user32.LockWorkStation()
    return "已为你锁定屏幕，注意休息眼睛哦~"


@skill(
    "system_power",
    "执行电脑睡眠、关机、重启或取消定时关机（高危操作，需要确认）",
    {
        "action": {
            "type": "string",
            "enum": ["sleep", "shutdown", "restart", "cancel_shutdown"],
            "description": "sleep 睡眠、shutdown 30秒后关机、restart 30秒后重启、cancel_shutdown 取消关机/重启",
        }
    },
    dangerous=True,
    category="系统",
    emotion="surprised",
)
def system_power(action: str = "sleep", ctx=None) -> str:
    act = (action or "").strip().lower()
    if act == "sleep":
        ctypes.windll.powrprof.SetSuspendState(0, 1, 0)
        return "晚安啦，电脑即将进入睡眠状态~"
    if act == "shutdown":
        subprocess.run(["shutdown", "/s", "/t", "30"], check=True)
        return "已设定 30 秒后关机（随时可让我帮你「取消关机」）~"
    if act == "restart":
        subprocess.run(["shutdown", "/r", "/t", "30"], check=True)
        return "已设定 30 秒后重启电脑（随时可说「取消关机」撤销）~"
    if act == "cancel_shutdown":
        subprocess.run(["shutdown", "/a"], check=False)
        return "好哒，已经帮你取消待执行的关机/重启计划啦！"
    return "支持的电源操作有：sleep（睡眠）、shutdown（关机）、restart（重启）、cancel_shutdown（取消关机）。"
