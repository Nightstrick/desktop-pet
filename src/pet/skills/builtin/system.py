"""系统与常用操作技能 —— 查时间、智能启动软件/开始菜单扫描、打开网页搜索、截图、锁屏与电源控制。"""
from collections import deque
import ctypes
import datetime
import os
from pathlib import Path
import shutil
import subprocess
import time
import urllib.parse
import webbrowser
try:
    import winreg
except ImportError:  # pragma: no cover
    winreg = None

from pet.core.event_bus import EVENT_START_SCREENSHOT
from pet.skills.base import skill
from pet.ui.path_links import make_path_token


BROWSER_PRESETS: dict[str, tuple[str, tuple[str, ...], tuple[str, ...]]] = {
    "system": ("跟随系统默认浏览器", (), ()),
    "edge": (
        "Microsoft Edge",
        ("msedge.exe",),
        (
            r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
            r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        ),
    ),
    "chrome": (
        "Google Chrome",
        ("chrome.exe",),
        (
            r"C:\Program Files\Google\Chrome\Application\chrome.exe",
            r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
            str(Path.home() / "AppData" / "Local" / "Google" / "Chrome" / "Application" / "chrome.exe"),
        ),
    ),
    "firefox": (
        "Mozilla Firefox",
        ("firefox.exe",),
        (
            r"C:\Program Files\Mozilla Firefox\firefox.exe",
            r"C:\Program Files (x86)\Mozilla Firefox\firefox.exe",
        ),
    ),
    "quark": (
        "夸克浏览器 Quark",
        ("quark.exe",),
        (
            str(Path.home() / "AppData" / "Local" / "Programs" / "Quark" / "quark.exe"),
            r"C:\Program Files\Quark\quark.exe",
            r"C:\Program Files (x86)\Quark\quark.exe",
        ),
    ),
    "brave": (
        "Brave",
        ("brave.exe",),
        (
            r"C:\Program Files\BraveSoftware\Brave-Browser\Application\brave.exe",
            str(Path.home() / "AppData" / "Local" / "BraveSoftware" / "Brave-Browser" / "Application" / "brave.exe"),
        ),
    ),
    "360": (
        "360 安全/极速浏览器",
        ("360se.exe", "360chrome.exe"),
        (
            str(Path.home() / "AppData" / "Roaming" / "360se6" / "Application" / "360se.exe"),
            str(Path.home() / "AppData" / "Local" / "360Chrome" / "Chrome" / "Application" / "360chrome.exe"),
        ),
    ),
    "custom": ("自定义浏览器程序", (), ()),
}


def _find_browser_executable(preset: str, custom_path: str = "") -> str | None:
    """按预设或自定义路径查找浏览器可执行文件。"""
    key = (preset or "system").strip().lower()
    if key == "system":
        return None
    if key == "custom":
        cp = (custom_path or "").strip().strip('"')
        return cp if cp and Path(cp).is_file() else None

    entry = BROWSER_PRESETS.get(key)
    if not entry:
        return None
    _, exes, fallbacks = entry

    for exe in exes:
        found = shutil.which(exe)
        if found:
            return found

    for fb in fallbacks:
        if Path(fb).is_file():
            return fb

    if winreg is not None:
        for exe in exes:
            subkey = rf"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\{exe}"
            for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
                try:
                    with winreg.OpenKey(hive, subkey) as k:
                        val, _ = winreg.QueryValueEx(k, None)
                        p = str(val or "").strip().strip('"')
                        if p and Path(p).is_file():
                            return p
                except OSError:
                    continue
    return None


def open_url_in_browser(url: str, config=None) -> str:
    """根据设置偏好选用指定浏览器（或系统默认）打开 URL，返回实际使用的浏览器名称。"""
    preset = "system"
    custom_path = ""
    if config and hasattr(config, "get"):
        preset = str(config.get("preferred_browser", "system") or "system").strip().lower()
        custom_path = str(config.get("custom_browser_path", "") or "").strip()

    exe = _find_browser_executable(preset, custom_path)
    if exe:
        try:
            subprocess.Popen([exe, url])
            if preset == "custom":
                return Path(exe).stem
            return BROWSER_PRESETS.get(preset, (Path(exe).stem,))[0]
        except OSError:
            pass

    webbrowser.open(url)
    return "默认浏览器"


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

_APP_EXE_FALLBACKS: dict[str, tuple[str, ...]] = {
    "code": (
        str(Path.home() / "AppData" / "Local" / "Programs" / "Microsoft VS Code" / "Code.exe"),
        r"C:\Program Files\Microsoft VS Code\Code.exe",
        r"C:\Program Files (x86)\Microsoft VS Code\Code.exe",
    ),
    "vscode": (
        str(Path.home() / "AppData" / "Local" / "Programs" / "Microsoft VS Code" / "Code.exe"),
        r"C:\Program Files\Microsoft VS Code\Code.exe",
        r"C:\Program Files (x86)\Microsoft VS Code\Code.exe",
    ),
    "vs code": (
        str(Path.home() / "AppData" / "Local" / "Programs" / "Microsoft VS Code" / "Code.exe"),
        r"C:\Program Files\Microsoft VS Code\Code.exe",
        r"C:\Program Files (x86)\Microsoft VS Code\Code.exe",
    ),
}

_SHORTCUT_SEARCH_ALIASES: dict[str, tuple[str, ...]] = {
    "vscode": ("visual studio code", "vscode"),
    "vs code": ("visual studio code", "vscode"),
    "wechat": ("微信", "wechat"),
    "微信": ("微信", "wechat"),
    "网易云": ("网易云音乐", "cloudmusic"),
    "wps": ("wps office", "wps"),
}


def _resolve_app_executable(target: str, raw_key: str) -> str:
    """将内置别名或裸命令进一步解析为真实 .exe / .cmd 路径或注册表 App Paths。"""
    t = str(target or "").strip().strip('"').strip("'")
    if not t:
        return t
    low_t = t.lower()
    if low_t.startswith(("http://", "https://", "ms-settings:", "explorer ")):
        return t
    if Path(t).is_file():
        return t

    for cand_key in (low_t, (raw_key or "").strip().lower()):
        for fb in _APP_EXE_FALLBACKS.get(cand_key, ()):
            if Path(fb).is_file():
                return fb

    which_hit = shutil.which(t)
    if which_hit:
        return which_hit

    if winreg is not None and "\\" not in t and "/" not in t:
        exe_names = (t,) if low_t.endswith(".exe") else (f"{t}.exe", t)
        for exe_name in exe_names:
            subkey = rf"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\{exe_name}"
            for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
                try:
                    with winreg.OpenKey(hive, subkey) as k:
                        val, _ = winreg.QueryValueEx(k, None)
                        p = str(val or "").strip().strip('"')
                        if p and Path(p).is_file():
                            return p
                except OSError:
                    continue

    return t


_SHORTCUT_SKIP_DIRS = {
    "node_modules",
    "__pycache__",
    ".venv",
    "venv",
    ".git",
    "$recycle.bin",
    "system volume information",
}


def _find_shortcut_match(
    query: str,
    max_entries: int = 2500,
    max_seconds: float = 1.2,
    roots: list[tuple[Path, int]] | None = None,
) -> str | None:
    """用受限深度的 BFS（带条目数与耗时上限）在开始菜单和桌面快捷方式中按关键词查找软件。"""
    q = query.strip().lower()
    if not q:
        return None

    search_roots = roots if roots is not None else [
        (Path(os.getenv("APPDATA", "")) / "Microsoft" / "Windows" / "Start Menu" / "Programs", 3),
        (Path(os.getenv("PROGRAMDATA", r"C:\ProgramData")) / "Microsoft" / "Windows" / "Start Menu" / "Programs", 3),
        (Path.home() / "Desktop", 2),
    ]

    deadline = time.monotonic() + max_seconds
    scanned = 0
    partial_match: str | None = None

    queue: deque[tuple[Path, int, int]] = deque()
    seen_dirs: set[str] = set()
    for root, max_depth in search_roots:
        try:
            if not root.exists() or not root.is_dir():
                continue
            key = str(root.resolve()).lower()
        except OSError:
            continue
        if key not in seen_dirs:
            seen_dirs.add(key)
            queue.append((root, 0, max_depth))

    while queue:
        if time.monotonic() >= deadline or scanned >= max_entries:
            break
        cur_dir, depth, max_depth = queue.popleft()
        try:
            with os.scandir(cur_dir) as it:
                for entry in it:
                    name = entry.name
                    low_name = name.lower()
                    if name.startswith(".") or low_name in _SHORTCUT_SKIP_DIRS:
                        continue
                    scanned += 1
                    try:
                        is_dir = entry.is_dir(follow_symlinks=False)
                    except OSError:
                        is_dir = False

                    if is_dir:
                        if depth < max_depth:
                            queue.append((Path(entry.path), depth + 1, max_depth))
                    elif low_name.endswith((".lnk", ".url")):
                        stem_low = Path(name).stem.lower()
                        if stem_low == q:
                            return entry.path
                        if partial_match is None and q in stem_low:
                            partial_match = entry.path

                    if scanned >= max_entries or (scanned % 100 == 0 and time.monotonic() >= deadline):
                        return partial_match
        except OSError:
            continue

    return partial_match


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
                target = str(v).strip().strip('"').strip("'")
                break

    if target is None:
        target = BUILTIN_APP_ALIASES.get(raw_name) or BUILTIN_APP_ALIASES.get(lower_key)

    shortcut_searched = False
    if target is None:
        which_path = shutil.which(raw_name)
        if which_path:
            target = which_path

    if target is None:
        shortcut_searched = True
        for q_term in _SHORTCUT_SEARCH_ALIASES.get(lower_key, (raw_name,)):
            hit = _find_shortcut_match(q_term)
            if hit:
                target = hit
                break
        if target is None:
            target = raw_name

    target = _resolve_app_executable(target, lower_key)

    try:
        if target.startswith(("http://", "https://")):
            used_browser = open_url_in_browser(target, cfg)
            return f"好嘞，已通过「{used_browser}」为你打开「{raw_name}」啦！"
        elif target.lower().endswith((".cmd", ".bat")):
            subprocess.Popen(
                ["cmd", "/c", target],
                creationflags=int(getattr(subprocess, "CREATE_NO_WINDOW", 0)),
            )
            return f"好嘞，已经为你打开「{raw_name}」啦！"
        else:
            os.startfile(target)
            return f"好嘞，已经为你打开「{raw_name}」啦！"
    except OSError:
        if not shortcut_searched:
            for q_term in _SHORTCUT_SEARCH_ALIASES.get(lower_key, (raw_name,)):
                shortcut = _find_shortcut_match(q_term)
                if shortcut and shortcut != target:
                    try:
                        os.startfile(shortcut)
                        return f"在开始菜单找到并打开了「{Path(shortcut).stem}」！"
                    except OSError:
                        continue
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
def open_url(target: str, engine: str = "", ctx=None) -> str:
    raw = (target or "").strip()
    if not raw:
        return "要打开什么网址，或者想让我帮你搜点什么呀？"

    low = raw.lower()
    if low.startswith(("javascript:", "file:", "vbscript:")):
        return "为了电脑安全，只支持打开 http/https 网页链接哦。"

    cfg = ctx.get("config") if isinstance(ctx, dict) else None

    if low.startswith(("http://", "https://")):
        url = raw
        used_browser = open_url_in_browser(url, cfg)
        msg = f"已在「{used_browser}」为你打开：{raw}"
    elif "." in raw and " " not in raw and not raw.endswith("."):
        url = f"https://{raw}"
        used_browser = open_url_in_browser(url, cfg)
        msg = f"已在「{used_browser}」为你打开：{url}"
    else:
        default_eng = str(cfg.get("default_search_engine", "bing") or "bing") if cfg and hasattr(cfg, "get") else "bing"
        eng_key = (engine or default_eng).strip().lower()
        if eng_key not in SEARCH_ENGINES:
            eng_key = default_eng if default_eng in SEARCH_ENGINES else "bing"
        tpl = SEARCH_ENGINES.get(eng_key, SEARCH_ENGINES["bing"])
        url = tpl.format(q=urllib.parse.quote(raw))
        used_browser = open_url_in_browser(url, cfg)
        msg = f"已在「{used_browser}」用 {eng_key} 为你搜索「{raw}」~"

    return msg


@skill(
    "take_screenshot",
    "截取屏幕图片（支持全屏保存并复制剪贴板，或传 mode='region' 进入拖拽框选与贴图模式）",
    {
        "mode": {
            "type": "string",
            "enum": ["full", "region"],
            "description": "full 全屏截图（默认）；region 启动交互式框选截图与桌面贴图",
        }
    },
    category="实用",
    emotion="happy",
)
def take_screenshot(mode: str = "full", ctx=None) -> str:
    m = (mode or "full").strip().lower()
    if m == "region" and isinstance(ctx, dict) and ctx.get("bus") is not None:
        ctx["bus"].emit(EVENT_START_SCREENSHOT)
        return "好哒，请用鼠标框选要截取的区域（双击复制，点「贴图」可置顶对照）~"

    out_dir = Path.home() / "Pictures" / "DesktopPet_Screenshots"
    out_dir.mkdir(parents=True, exist_ok=True)
    fname = datetime.datetime.now().strftime("shot_%Y%m%d_%H%M%S.png")
    out_path = out_dir / fname

    saved = False
    copied = False
    try:
        from PySide6.QtGui import QGuiApplication

        screen = QGuiApplication.primaryScreen()
        if screen is not None:
            pm = screen.grabWindow(0)
            if not pm.isNull() and pm.save(str(out_path), "PNG"):
                saved = True
                cb = QGuiApplication.clipboard()
                if cb is not None:
                    cb.setPixmap(pm)
                    copied = True
    except Exception:
        saved = False

    if not saved:
        from PIL import ImageGrab

        img = ImageGrab.grab()
        img.save(str(out_path), "PNG")

    tok = make_path_token(out_path, f"Pictures/DesktopPet_Screenshots/{fname}")
    copy_note = "并已复制到剪贴板，" if copied else "，"
    return f"咔嚓！已全屏截图{copy_note}保存到 {tok}"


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
