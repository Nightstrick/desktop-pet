"""陕西师范大学（SNNU）校园网自动连接与网页 Portal 认证服务 —— 纯标准库、绕过系统代理、离线可用。"""
from html.parser import HTMLParser
import http.cookiejar
import os
import re
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

from pet.core.logging import log, log_swallowed


CAMPUS_CARRIERS: list[tuple[str, str]] = [
    ("unicom", "中国联通 (@unicom)"),
    ("mobile", "中国移动 (@mobile)"),
    ("telecom", "中国电信 (@telecom)"),
    ("", "校园网（默认无后缀）"),
]

DEFAULT_PORTAL_URL = "http://202.117.144.205:8605/snnuportal/login.jsp"
_FALLBACK_PORTAL_URL = "http://202.117.144.205:8602/snnuportal/login.jsp"


def _no_window_flags() -> int:
    return int(getattr(subprocess, "CREATE_NO_WINDOW", 0))


def _decode_bytes(raw: bytes) -> str:
    for enc in ("gb18030", "gbk", "utf-8"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def normalize_portal_url(url: str) -> str:
    """将用户常填的根目录 http://202.117.144.205:8605/ 规范为真实 login.jsp 入口。"""
    s = str(url or "").strip() or DEFAULT_PORTAL_URL
    if not s.lower().startswith(("http://", "https://")):
        s = "http://" + s
    parsed = urllib.parse.urlsplit(s)
    if parsed.path in ("", "/"):
        return urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, "/snnuportal/login.jsp", "", ""))
    return s


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """不自动跟随重定向，便于捕获校园网强制门户（Captive Portal）302 跳转地址。"""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _extract_captive_redirect(body: str) -> str:
    m_js = re.search(r"location(?:\.href)?\s*=\s*['\"](https?://[^'\"]+)['\"]", body, flags=re.IGNORECASE)
    if m_js:
        return m_js.group(1).strip()
    m_meta = re.search(r'http-equiv=["\']refresh["\'][^>]*url\s*=\s*([^"\'\s>]+)', body, flags=re.IGNORECASE)
    if m_meta and m_meta.group(1).lower().startswith(("http://", "https://")):
        return m_meta.group(1).strip()
    return ""


def check_internet_online(timeout: float = 2.5) -> tuple[bool, str]:
    """真实外网连通性探测：只有外网可通才算在线，避免把失效缓存/陈旧会话误判为已登录。"""
    opener = urllib.request.build_opener(
        urllib.request.ProxyHandler({}),
        _NoRedirectHandler(),
    )
    headers = {
        "User-Agent": "Mozilla/5.0",
        "Cache-Control": "no-cache",
        "Pragma": "no-cache",
    }
    probes = (
        ("http://connect.rom.miui.com/generate_204", "204"),
        ("http://www.msftconnecttest.com/connecttest.txt", "msft"),
    )
    captive_url = ""
    for url, mode in probes:
        try:
            req = urllib.request.Request(url, headers=headers, method="GET")
            with opener.open(req, timeout=timeout) as resp:
                status = getattr(resp, "status", 200)
                body = _decode_bytes(resp.read(2048))
                if mode == "204" and status == 204:
                    return True, ""
                if mode == "msft" and status == 200 and body.strip() == "Microsoft Connect Test":
                    return True, ""
                redir = _extract_captive_redirect(body)
                if redir and not captive_url:
                    captive_url = redir
        except urllib.error.HTTPError as http_exc:
            loc = http_exc.headers.get("Location", "") if http_exc.headers else ""
            if http_exc.code in (301, 302, 303, 307, 308) and loc and not captive_url:
                captive_url = loc.strip()
        except Exception:
            continue
    return False, captive_url


def get_current_wifi_ssid() -> str:
    """读取当前已连接的 Windows WLAN SSID（未连接或无网卡返回空串）。"""
    try:
        res = subprocess.run(
            ["netsh", "wlan", "show", "interfaces"],
            capture_output=True,
            timeout=4,
            creationflags=_no_window_flags(),
        )
        out = _decode_bytes(res.stdout or b"")
        state_connected = False
        ssid = ""
        for line in out.splitlines():
            m_state = re.match(r"^\s*(?:State|状态)\s*:\s*(.+)$", line, flags=re.IGNORECASE)
            if m_state:
                val = m_state.group(1).strip().lower()
                state_connected = val in ("connected", "已连接")
            m_ssid = re.match(r"^\s*SSID\s*:\s*(.+)$", line, flags=re.IGNORECASE)
            if m_ssid:
                ssid = m_ssid.group(1).strip()
        return ssid if state_connected else ""
    except Exception as exc:
        log_swallowed("campus_net.get_ssid", exc)
        return ""


def connect_wifi_ssid(ssid: str, wait_sec: float = 8.0) -> tuple[bool, str]:
    """若当前未连上目标 Wi-Fi，则调用 netsh 自动接入并等待获取地址。"""
    target = str(ssid or "SNNU").strip() or "SNNU"
    cur = get_current_wifi_ssid()
    if cur.lower() == target.lower():
        return True, f"已连接 Wi-Fi「{cur}」"

    try:
        res = subprocess.run(
            ["netsh", "wlan", "connect", f"name={target}"],
            capture_output=True,
            timeout=5,
            creationflags=_no_window_flags(),
        )
        msg = _decode_bytes((res.stdout or b"") + (res.stderr or b"")).strip()
        if res.returncode != 0:
            return False, f"Wi-Fi「{target}」连接命令失败：{msg or '请检查是否在无线覆盖范围内或存在配置文件'}"
    except Exception as exc:
        return False, f"调用 netsh 连接 Wi-Fi 失败：{exc}"

    deadline = time.monotonic() + max(1.0, float(wait_sec))
    while time.monotonic() < deadline:
        time.sleep(0.6)
        if get_current_wifi_ssid().lower() == target.lower():
            time.sleep(0.8)
            return True, f"已成功连接 Wi-Fi「{target}」"

    return False, f"已尝试连接 Wi-Fi「{target}」，但暂未分配好无线连接，请稍后重试。"


class _PortalFormParser(HTMLParser):
    """解析 snnuportal 登录表单的 action 和全部 input 字段（含密码框、隐藏域与验证码探测）。"""

    def __init__(self):
        super().__init__()
        self.in_form = False
        self.form_action = ""
        self.inputs: list[dict[str, str]] = []
        self.has_checkcode = False
        self.has_password = False

    def handle_starttag(self, tag: str, attrs):
        attr_map = {k.lower(): (v or "") for k, v in attrs}
        t = tag.lower()
        if t == "form" and not self.form_action:
            self.in_form = True
            self.form_action = attr_map.get("action", "")
        elif t == "input":
            name = attr_map.get("name", "") or attr_map.get("id", "")
            itype = attr_map.get("type", "text").lower()
            val = attr_map.get("value", "")
            if itype == "password" or "password" in name.lower():
                self.has_password = True
            if name:
                self.inputs.append({"name": name, "type": itype, "value": val})
                if "checkcode" in name.lower():
                    self.has_checkcode = True

    def handle_endtag(self, tag: str):
        if tag.lower() == "form" and self.in_form:
            self.in_form = False


def _is_online_page(final_url: str, html_text: str) -> tuple[bool, str]:
    """仅当确实处于 userstatus 页面、无密码框且能提取出有效登录账号时，才判定 Portal 页面显示在线。"""
    parser = _PortalFormParser()
    parser.feed(html_text)
    if parser.has_password:
        return False, ""

    low_url = (final_url or "").lower()
    is_status = ("userstatus.jsp" in low_url) or ("当前登录账号" in html_text and "登录时间：" in html_text)
    if not is_status:
        return False, ""

    m_acc = re.search(r'id=["\']account["\'][^>]*value=["\']([^"\']*)["\']', html_text, flags=re.IGNORECASE)
    if not m_acc:
        m_acc = re.search(r"当前登录账号[^<]*<[^>]*>([^<]+)<", html_text)
    acc = m_acc.group(1).strip() if m_acc else ""
    if not acc:
        return False, ""
    return True, acc


def _probe_logged_account(opener, url: str, timeout: float = 2.5) -> str:
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"}, method="GET")
        with opener.open(req, timeout=timeout) as resp:
            online, acc = _is_online_page(resp.geturl(), _decode_bytes(resp.read()))
            return acc if online else ""
    except Exception:
        return ""


def login_campus_portal(
    portal_url: str,
    account: str,
    password: str,
    carrier: str = "unicom",
    timeout: float = 8.0,
    already_checked_online: bool | None = None,
    captive_url: str = "",
) -> tuple[bool, str, bool]:
    """向 SNNU 校园网 Portal 发起认证登录。返回 (ok, message, already_online)。"""
    cj = http.cookiejar.CookieJar()
    # 明确绕过本地系统/VPN代理，直连校园网内网网关
    opener = urllib.request.build_opener(
        urllib.request.ProxyHandler({}),
        urllib.request.HTTPCookieProcessor(cj),
    )
    headers = {"User-Agent": "Mozilla/5.0", "Cache-Control": "no-cache"}

    norm_url = normalize_portal_url(portal_url)
    if already_checked_online is None:
        net_ok, detected_captive = check_internet_online()
    else:
        net_ok, detected_captive = already_checked_online, captive_url

    if net_ok:
        logged_acc = _probe_logged_account(opener, norm_url, timeout=min(timeout, 3.0))
        acc_note = f"（{logged_acc}）" if logged_acc else ""
        return True, f"SNNU 校园网已在线{acc_note}，无需重复登录~", True

    candidates: list[str] = []
    if detected_captive:
        candidates.append(normalize_portal_url(detected_captive))
    if norm_url not in candidates:
        candidates.append(norm_url)
    if "202.117.144.205:8605" in norm_url and _FALLBACK_PORTAL_URL not in candidates:
        candidates.append(_FALLBACK_PORTAL_URL)

    last_err = ""
    for entry_url in candidates:
        try:
            req = urllib.request.Request(entry_url, headers=headers, method="GET")
            with opener.open(req, timeout=timeout) as resp:
                final_url = resp.geturl()
                html_text = _decode_bytes(resp.read())
        except Exception as exc:
            last_err = str(exc)
            continue

        parser = _PortalFormParser()
        parser.feed(html_text)
        if parser.has_checkcode:
            return False, f"NEED_CAPTCHA:{final_url}", False

        # 外网已断但网关仍保留陈旧 userstatus 会话时，先主动注销陈旧会话再获取登录表单
        if not parser.has_password:
            stale_online, _ = _is_online_page(final_url, html_text)
            if stale_online:
                try:
                    logoff_url = urllib.parse.urljoin(final_url, "logoff")
                    with opener.open(urllib.request.Request(logoff_url, headers=headers, method="GET"), timeout=timeout):
                        pass
                    with opener.open(urllib.request.Request(entry_url, headers=headers, method="GET"), timeout=timeout) as resp2:
                        final_url = resp2.geturl()
                        html_text = _decode_bytes(resp2.read())
                    parser = _PortalFormParser()
                    parser.feed(html_text)
                    if parser.has_checkcode:
                        return False, f"NEED_CAPTCHA:{final_url}", False
                except Exception as exc:
                    last_err = f"清理陈旧会话失败：{exc}"
                    continue

        acc = str(account or "").strip()
        pwd = str(password or "").strip()
        if not acc or not pwd:
            return False, "检测到当前尚未连通外网，请先在【设置 → 技能与快捷 → 校园网认证】填好学号和密码哦~", False

        post_data: dict[str, str] = {}
        for item in parser.inputs:
            if item["type"] == "hidden" and item["name"]:
                post_data[item["name"]] = item["value"]

        post_data["account"] = acc
        post_data["password"] = pwd
        yys = str(carrier or "").strip()
        if yys and "@" not in acc:
            post_data["yys"] = yys

        action_url = urllib.parse.urljoin(final_url, parser.form_action or "login")
        encoded = urllib.parse.urlencode(post_data, encoding="gbk", errors="replace").encode("ascii")
        post_req = urllib.request.Request(
            action_url,
            data=encoded,
            headers={
                "User-Agent": "Mozilla/5.0",
                "Content-Type": "application/x-www-form-urlencoded",
                "Referer": final_url,
            },
            method="POST",
        )
        try:
            with opener.open(post_req, timeout=timeout) as p_resp:
                p_final = p_resp.geturl()
                p_html = _decode_bytes(p_resp.read())
        except Exception as exc:
            last_err = str(exc)
            continue

        m_alert = re.search(r"alert\(['\"]([^'\"]+)['\"]\)", p_html)
        if m_alert:
            return False, f"校园网认证未通过：{m_alert.group(1)}", False

        m_err = re.search(r'id=["\'](?:msg|error|tip)[^"\']*["\'][^>]*>([^<]+)<', p_html, flags=re.IGNORECASE)
        if m_err and m_err.group(1).strip():
            return False, f"校园网认证未通过：{m_err.group(1).strip()}", False

        online2, logged_acc2 = _is_online_page(p_final, p_html)
        net_after, _ = check_internet_online()
        if not net_after and online2:
            time.sleep(0.8)
            net_after, _ = check_internet_online()

        if net_after:
            acc_note = f"（{logged_acc2 or acc}）"
            log.info("SNNU 校园网 Portal 认证成功且外网已通: %s", logged_acc2 or acc)
            return True, f"已成功连接并登录 SNNU 校园网{acc_note}！", False

        if online2:
            return False, f"已提交校园网认证（{logged_acc2 or acc}），但外网仍暂未连通，请检查代理设置或稍后再试。", False

        last_err = "提交后页面未跳转至在线状态，请确认账号、密码或运营商选项。"

    return False, f"无法连接校园网认证页面：{last_err or '请确认已连上 SNNU 校园网'}", False


def is_transient_campus_error(msg: str) -> bool:
    """判断校园网错误是否属于唤醒后网卡/DHCP 尚未就绪的瞬态错误（值得静默重试）。"""
    s = str(msg or "").strip()
    if not s:
        return True
    if s.startswith(("SKIP_OTHER_WIFI:", "NEED_CAPTCHA:")):
        return False
    if s.startswith("TRANSIENT:"):
        return True
    transient_hints = (
        "无法连接校园网认证页面",
        "暂未分配好无线连接",
        "尚未就绪",
        "分配 IP",
        "连接命令失败",
        "timed out",
    )
    return any(h in s for h in transient_hints)


def _wait_portal_reachable(portal_url: str, captive_url: str = "", wait_sec: float = 3.0) -> bool:
    """短耗时 TCP 探活，避免刚连上 SNNU 但 DHCP 仍在「正在识别网络」时白白触发 HTTP 超时。"""
    targets: list[tuple[str, int]] = []
    for raw in (captive_url, normalize_portal_url(portal_url)):
        s = str(raw or "").strip()
        if not s:
            continue
        p = urllib.parse.urlsplit(s)
        host = p.hostname
        port = p.port or (443 if p.scheme == "https" else 80)
        if host and (host, port) not in targets:
            targets.append((host, port))
    if any(h == "202.117.144.205" and pt == 8605 for h, pt in targets) and ("202.117.144.205", 8602) not in targets:
        targets.append(("202.117.144.205", 8602))
    if not targets:
        return True

    deadline = time.monotonic() + max(0.5, float(wait_sec))
    while True:
        for host, port in targets:
            try:
                with socket.create_connection((host, port), timeout=1.0):
                    return True
            except OSError:
                continue
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.45)


def connect_campus_network(config=None, *, auto_mode: bool = False) -> tuple[bool, str, bool]:
    """一键连接 SNNU Wi-Fi 并执行网页 Portal 自动认证（纯离线/无大模型可用）。

    auto_mode=True 用于开盖唤醒/解锁/网络恢复自动重连：
    - 已连外网时直接静默返回，不干扰其他网络；
    - 已连到非校园网 Wi-Fi 时不强行抢切；
    - DHCP/路由尚未就绪时返回 TRANSIENT: 前缀交由退避重试器静默继续。
    """
    ssid = "SNNU"
    portal_url = DEFAULT_PORTAL_URL
    account = ""
    password = ""
    carrier = "unicom"

    if config and hasattr(config, "get"):
        ssid = str(config.get("campus_ssid", "SNNU") or "SNNU").strip()
        portal_url = str(config.get("campus_portal_url", DEFAULT_PORTAL_URL) or DEFAULT_PORTAL_URL).strip()
        account = str(config.get("campus_account", "") or "").strip()
        password = str(config.get("campus_password", "") or "").strip()
        carrier = str(config.get("campus_carrier", "unicom") or "").strip()

    if auto_mode:
        net_ok_pre, captive_pre = check_internet_online(timeout=2.5)
        if net_ok_pre:
            return True, "SNNU 校园网已在线，无需重复登录~", True

        cur_ssid = get_current_wifi_ssid()
        if cur_ssid and cur_ssid.lower() != ssid.lower():
            return False, f"SKIP_OTHER_WIFI:{cur_ssid}", False
        if not cur_ssid:
            wifi_ok, wifi_msg = connect_wifi_ssid(ssid, wait_sec=5.0)
            if not wifi_ok:
                return False, f"TRANSIENT:{wifi_msg}", False
            net_ok, captive_url = check_internet_online(timeout=2.5)
            if net_ok:
                return True, "SNNU 校园网已在线，无需重复登录~", True
        else:
            net_ok, captive_url = False, captive_pre

        if not _wait_portal_reachable(portal_url, captive_url=captive_url, wait_sec=3.0):
            return False, "TRANSIENT:校园网网卡仍在分配 IP / 识别网络中…", False
    else:
        wifi_ok, wifi_msg = connect_wifi_ssid(ssid)
        if not wifi_ok:
            return False, wifi_msg, False

        net_ok, captive_url = check_internet_online()
        if not net_ok:
            _wait_portal_reachable(portal_url, captive_url=captive_url, wait_sec=2.5)

    ok, portal_msg, already_online = login_campus_portal(
        portal_url=portal_url,
        account=account,
        password=password,
        carrier=carrier,
        already_checked_online=net_ok,
        captive_url=captive_url,
    )
    if portal_msg.startswith("NEED_CAPTCHA:"):
        target_url = portal_msg.split(":", 1)[1]
        try:
            from pet.skills.builtin.system import open_url_in_browser

            open_url_in_browser(target_url, config)
        except Exception:
            pass
        return False, "校园网当前要求输入图形验证码，已为你打开认证页面请手动完成登录~", False

    if auto_mode and not ok and is_transient_campus_error(portal_msg):
        return False, f"TRANSIENT:{portal_msg}", False

    return ok, portal_msg, already_online


# ====================================================================
# Windows 系统唤醒 / 开盖 / 解锁 / 网络状态恢复统一监听
# ====================================================================
WM_POWERBROADCAST = 0x0218
PBT_APMRESUMESUSPEND = 0x0007
PBT_APMRESUMEAUTOMATIC = 0x0012
PBT_POWERSETTINGCHANGE = 0x8013
WM_WTSSESSION_CHANGE = 0x02B1
WTS_SESSION_UNLOCK = 0x0008

# GUID_LIDSWITCH_STATE_CHANGE: {BA3E0F4D-B817-4094-A2D1-D56379E6A0F3}
_GUID_LIDSWITCH_BYTES = bytes.fromhex("4d0f3eba17b89440a2d1d56379e6a0f3")
# GUID_CONSOLE_DISPLAY_STATE: {6FE69556-704A-47A0-8F24-C28D936FDA47}
_GUID_DISPLAY_BYTES = bytes.fromhex("5695e66f4a70a0478f24c28d936fda47")


def parse_power_broadcast_event(
    msg_id: int,
    wparam: int,
    *,
    setting_guid_bytes: bytes | None = None,
    setting_val: int | None = None,
    last_lid: int | None = None,
    last_display: int | None = None,
) -> tuple[str | None, int | None, int | None]:
    """解析 Windows 电源 / 开盖 / 亮屏 / 锁屏解锁消息，返回 (reason_or_None, new_lid, new_display)。"""
    if msg_id == WM_POWERBROADCAST:
        wp = int(wparam) & 0xFFFF
        if wp in (PBT_APMRESUMEAUTOMATIC, PBT_APMRESUMESUSPEND):
            return "power_resume", last_lid, last_display
        if wp == PBT_POWERSETTINGCHANGE and setting_guid_bytes is not None and setting_val is not None:
            if setting_guid_bytes == _GUID_LIDSWITCH_BYTES:
                reason = "lid_open" if (last_lid == 0 and setting_val == 1) else None
                return reason, setting_val, last_display
            if setting_guid_bytes == _GUID_DISPLAY_BYTES:
                reason = "display_on" if (last_display == 0 and setting_val == 1) else None
                return reason, last_lid, setting_val
    elif msg_id == WM_WTSSESSION_CHANGE:
        if int(wparam) == WTS_SESSION_UNLOCK:
            return "session_unlock", last_lid, last_display
    return None, last_lid, last_display


try:
    from PySide6.QtCore import QAbstractNativeEventFilter, QObject, QTimer, Signal
    from PySide6.QtWidgets import QApplication
except Exception:  # pragma: no cover
    QAbstractNativeEventFilter = object  # type: ignore
    QObject = object  # type: ignore
    QTimer = None  # type: ignore
    Signal = None  # type: ignore
    QApplication = None  # type: ignore


class _WinWakeEventFilter(QAbstractNativeEventFilter):
    """捕获 Windows 原生 WM_POWERBROADCAST（休眠恢复/开盖/亮屏）与 WM_WTSSESSION_CHANGE（解锁）。"""

    def __init__(self, on_reason):
        super().__init__()
        self._on_reason = on_reason
        self._last_lid: int | None = None
        self._last_display: int | None = None

    def nativeEventFilter(self, eventType, message):
        if sys.platform != "win32":
            return False, 0
        try:
            etype = bytes(eventType)
            if etype not in (b"windows_generic_MSG", b"windows_dispatcher_MSG"):
                return False, 0
            import ctypes
            from ctypes import wintypes

            msg = wintypes.MSG.from_address(int(message))
            msg_id = int(msg.message)
            if msg_id not in (WM_POWERBROADCAST, WM_WTSSESSION_CHANGE):
                return False, 0

            wparam = int(msg.wParam)
            guid_bytes = None
            val = None
            if msg_id == WM_POWERBROADCAST and (wparam & 0xFFFF) == PBT_POWERSETTINGCHANGE and msg.lParam:
                raw = ctypes.string_at(int(msg.lParam), 24)
                guid_bytes = raw[:16]
                data_len = int.from_bytes(raw[16:20], "little")
                if data_len >= 4:
                    val = int.from_bytes(raw[20:24], "little")
                elif data_len >= 1:
                    val = raw[20]

            reason, self._last_lid, self._last_display = parse_power_broadcast_event(
                msg_id,
                wparam,
                setting_guid_bytes=guid_bytes,
                setting_val=val,
                last_lid=self._last_lid,
                last_display=self._last_display,
            )
            if reason:
                self._on_reason(reason)
        except Exception as exc:
            log_swallowed("campus_net.native_event", exc)
        return False, 0


class SystemWakeNetworkWatcher(QObject):
    """多源融合唤醒与校园网重连感知器：
    1) Windows 原生电源恢复 / 笔记本开盖 / 亮屏 / 锁屏解锁事件；
    2) Windows NLM（QNetworkInformation）网卡连通与 Captive Portal 状态变化；
    3) 5 秒挂钟跳变兜底（防止极端环境下原生事件丢失）。
    """

    wake_triggered = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._started = False
        self._last_wall_ts = time.time()
        self._wall_timer = QTimer(self)
        self._wall_timer.setInterval(5000)
        self._wall_timer.timeout.connect(self._check_wall_jump)

        self._native_filter: _WinWakeEventFilter | None = None
        self._hwnd: int = 0
        self._power_handles: list[int] = []
        self._wts_registered: bool = False
        self._user32 = None
        self._wtsapi32 = None

        self._net_info = None
        self._last_reachability = None

    def start(self, window=None):
        if self._started:
            return
        self._started = True
        self._last_wall_ts = time.time()
        self._wall_timer.start()
        self._install_win32_hooks(window)
        self._install_network_hooks()

    def stop(self):
        if not self._started:
            return
        self._started = False
        if self._wall_timer.isActive():
            self._wall_timer.stop()
        self._uninstall_network_hooks()
        self._uninstall_win32_hooks()

    def _emit_reason(self, reason: str):
        if self._started:
            self.wake_triggered.emit(reason)

    def _check_wall_jump(self):
        now_wall = time.time()
        gap = now_wall - self._last_wall_ts
        self._last_wall_ts = now_wall
        if gap >= 15.0:
            log.info("挂钟跳变感知系统睡眠唤醒（跨度 %.1f 秒）", gap)
            self._emit_reason("wall_clock_jump")

    def _install_win32_hooks(self, window):
        if sys.platform != "win32":
            return
        if os.environ.get("QT_QPA_PLATFORM", "").lower() == "offscreen":
            return
        qapp = QApplication.instance()
        if qapp is None:
            return
        try:
            self._native_filter = _WinWakeEventFilter(self._emit_reason)
            qapp.installNativeEventFilter(self._native_filter)
        except Exception as exc:
            log_swallowed("campus_net.install_filter", exc)
            self._native_filter = None

        if window is None:
            return
        try:
            import ctypes
            from ctypes import wintypes

            class _GUID(ctypes.Structure):
                _fields_ = [
                    ("Data1", wintypes.DWORD),
                    ("Data2", wintypes.WORD),
                    ("Data3", wintypes.WORD),
                    ("Data4", ctypes.c_ubyte * 8),
                ]

            hwnd = int(window.winId())
            if not hwnd:
                return
            self._hwnd = hwnd

            # 使用私有 WinDLL 实例避免污染进程级 ctypes.windll 全局 argtypes
            user32 = ctypes.WinDLL("user32", use_last_error=True)
            user32.RegisterPowerSettingNotification.argtypes = [wintypes.HANDLE, ctypes.POINTER(_GUID), wintypes.DWORD]
            user32.RegisterPowerSettingNotification.restype = wintypes.HANDLE
            user32.UnregisterPowerSettingNotification.argtypes = [wintypes.HANDLE]
            user32.UnregisterPowerSettingNotification.restype = wintypes.BOOL
            self._user32 = user32

            guid_lid = _GUID(0xBA3E0F4D, 0xB817, 0x4094, (ctypes.c_ubyte * 8)(0xA2, 0xD1, 0xD5, 0x63, 0x79, 0xE6, 0xA0, 0xF3))
            guid_disp = _GUID(0x6FE69556, 0x704A, 0x47A0, (ctypes.c_ubyte * 8)(0x8F, 0x24, 0xC2, 0x8D, 0x93, 0x6F, 0xDA, 0x47))
            for g in (guid_lid, guid_disp):
                h = user32.RegisterPowerSettingNotification(hwnd, ctypes.byref(g), 0)
                if h:
                    self._power_handles.append(int(h))

            wtsapi32 = ctypes.WinDLL("wtsapi32", use_last_error=True)
            wtsapi32.WTSRegisterSessionNotification.argtypes = [wintypes.HWND, wintypes.DWORD]
            wtsapi32.WTSRegisterSessionNotification.restype = wintypes.BOOL
            wtsapi32.WTSUnRegisterSessionNotification.argtypes = [wintypes.HWND]
            wtsapi32.WTSUnRegisterSessionNotification.restype = wintypes.BOOL
            self._wtsapi32 = wtsapi32
            self._wts_registered = bool(wtsapi32.WTSRegisterSessionNotification(hwnd, 0))
        except Exception as exc:
            log_swallowed("campus_net.win32_power_hook", exc)

    def _uninstall_win32_hooks(self):
        try:
            qapp = QApplication.instance()
            if qapp is not None and self._native_filter is not None:
                qapp.removeNativeEventFilter(self._native_filter)
        except Exception:
            pass
        self._native_filter = None

        if self._user32 is not None:
            for h in list(self._power_handles):
                try:
                    self._user32.UnregisterPowerSettingNotification(h)
                except Exception:
                    pass
        self._power_handles.clear()

        if self._wtsapi32 is not None and self._wts_registered and self._hwnd:
            try:
                self._wtsapi32.WTSUnRegisterSessionNotification(self._hwnd)
            except Exception:
                pass
        self._wts_registered = False
        self._hwnd = 0

    def _install_network_hooks(self):
        if os.environ.get("QT_QPA_PLATFORM", "").lower() == "offscreen":
            return
        try:
            from PySide6.QtNetwork import QNetworkInformation

            if QNetworkInformation.instance() is None:
                QNetworkInformation.loadDefaultBackend()
            ni = QNetworkInformation.instance()
            if ni is None:
                return
            self._net_info = ni
            self._last_reachability = ni.reachability()
            ni.reachabilityChanged.connect(self._on_reachability_changed)
            ni.isBehindCaptivePortalChanged.connect(self._on_captive_portal_changed)
        except Exception as exc:
            log_swallowed("campus_net.nlm_hook", exc)

    def _uninstall_network_hooks(self):
        if self._net_info is not None:
            try:
                self._net_info.reachabilityChanged.disconnect(self._on_reachability_changed)
            except Exception:
                pass
            try:
                self._net_info.isBehindCaptivePortalChanged.disconnect(self._on_captive_portal_changed)
            except Exception:
                pass
            self._net_info = None

    def _on_reachability_changed(self, reach):
        try:
            from PySide6.QtNetwork import QNetworkInformation

            prev = self._last_reachability
            self._last_reachability = reach
            R = QNetworkInformation.Reachability
            if reach in (R.Local, R.Site):
                log.info("Windows NLM 检测到局域网已就绪（%s），触发校园网静默认证检查", reach)
                self._emit_reason("network_local")
            elif reach == R.Online and prev in (R.Disconnected, R.Unknown, R.Local, R.Site):
                # 偶发 NLM 切换瞬间可能仍处于 Portal 劫持态，轻探一次确认
                self._emit_reason("network_online_check")
        except Exception as exc:
            log_swallowed("campus_net.reachability", exc)

    def _on_captive_portal_changed(self, behind: bool):
        if behind:
            log.info("Windows NLM 检测到 Captive Portal 门户劫持，触发校园网自动认证")
            self._emit_reason("captive_portal")
