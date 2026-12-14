"""陕西师范大学（SNNU）校园网自动连接与网页 Portal 认证服务 —— 纯标准库、绕过系统代理、离线可用。"""
from html.parser import HTMLParser
import http.cookiejar
import re
import subprocess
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


def connect_campus_network(config=None) -> tuple[bool, str, bool]:
    """一键连接 SNNU Wi-Fi 并执行网页 Portal 自动认证（纯离线/无大模型可用）。"""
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

    wifi_ok, wifi_msg = connect_wifi_ssid(ssid)
    if not wifi_ok:
        return False, wifi_msg, False

    net_ok, captive_url = check_internet_online()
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

    return ok, portal_msg, already_online
