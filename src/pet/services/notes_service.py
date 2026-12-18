"""日历、便签与待办持久化服务 —— 支持中文自然语言时间、重复提醒、推迟、置顶、标签与 AI/设置中心同步。"""
import calendar
import datetime
import json
from pathlib import Path
import re
import threading
from typing import Optional
import uuid

from pet.core.event_bus import bus, EVENT_NOTES_UPDATED
from pet.core.logging import log_swallowed
from pet.paths import NOTES_FILE


_CN_DIGITS = {
    "零": 0,
    "〇": 0,
    "一": 1,
    "二": 2,
    "两": 2,
    "三": 3,
    "四": 4,
    "五": 5,
    "六": 6,
    "七": 7,
    "八": 8,
    "九": 9,
}

_WEEKDAY_MAP = {
    "一": 0,
    "二": 1,
    "三": 2,
    "四": 3,
    "五": 4,
    "六": 5,
    "日": 6,
    "天": 6,
}

_STATIC_REPEATS = {"once", "daily", "weekdays", "weekends", "weekly", "biweekly", "monthly", "yearly"}
_CUSTOM_REPEAT_RE = re.compile(r"^every:(\d{1,3}):([hdw])$")


def normalize_repeat(rep: str) -> str:
    s = str(rep or "once").strip().lower()
    if s in _STATIC_REPEATS:
        return s
    m = _CUSTOM_REPEAT_RE.fullmatch(s)
    if m:
        n = max(1, min(365, int(m.group(1))))
        return f"every:{n}:{m.group(2)}"
    return "once"


def format_repeat_label(rep: str) -> str:
    norm = normalize_repeat(rep)
    mapping = {
        "once": "单次",
        "daily": "每天",
        "weekdays": "工作日",
        "weekends": "周末",
        "weekly": "每周",
        "biweekly": "每两周",
        "monthly": "每月",
        "yearly": "每年",
    }
    if norm in mapping:
        return mapping[norm]
    m = _CUSTOM_REPEAT_RE.fullmatch(norm)
    if m:
        unit = {"h": "小时", "d": "天", "w": "周"}[m.group(2)]
        return f"每{int(m.group(1))}{unit}"
    return "单次"


def _add_months(dt: datetime.datetime, months: int) -> datetime.datetime:
    total_m = (dt.year * 12 + (dt.month - 1)) + months
    ny, nm0 = divmod(total_m, 12)
    nm = nm0 + 1
    max_d = calendar.monthrange(ny, nm)[1]
    return dt.replace(year=ny, month=nm, day=min(dt.day, max_d))


def _next_repeat_dt(dt: datetime.datetime, rep: str) -> Optional[datetime.datetime]:
    norm = normalize_repeat(rep)
    if norm == "once":
        return None
    if norm == "daily":
        return dt + datetime.timedelta(days=1)
    if norm == "weekdays":
        nxt = dt + datetime.timedelta(days=1)
        while nxt.weekday() >= 5:
            nxt += datetime.timedelta(days=1)
        return nxt
    if norm == "weekends":
        nxt = dt + datetime.timedelta(days=1)
        while nxt.weekday() < 5:
            nxt += datetime.timedelta(days=1)
        return nxt
    if norm == "weekly":
        return dt + datetime.timedelta(days=7)
    if norm == "biweekly":
        return dt + datetime.timedelta(days=14)
    if norm == "monthly":
        return _add_months(dt, 1)
    if norm == "yearly":
        return _add_months(dt, 12)
    m = _CUSTOM_REPEAT_RE.fullmatch(norm)
    if m:
        n = max(1, int(m.group(1)))
        u = m.group(2)
        if u == "h":
            return dt + datetime.timedelta(hours=n)
        if u == "d":
            return dt + datetime.timedelta(days=n)
        if u == "w":
            return dt + datetime.timedelta(weeks=n)
    return None


def _cn_num_to_int(token: str) -> Optional[int]:
    s = str(token or "").strip()
    if not s:
        return None
    if s.isdigit():
        return int(s)
    if not any(c in _CN_DIGITS or c in ("十", "百") for c in s):
        return None
    if "十" not in s and "百" not in s:
        digits = []
        for c in s:
            if c not in _CN_DIGITS:
                return None
            digits.append(str(_CN_DIGITS[c]))
        return int("".join(digits)) if digits else None
    n = 0
    total = 0
    for c in s:
        if c == "百":
            total += (n or 1) * 100
            n = 0
        elif c == "十":
            total += (n or 1) * 10
            n = 0
        elif c in _CN_DIGITS:
            n = _CN_DIGITS[c]
        else:
            return None
    return total + n


def _normalize_cn_numbers(text: str) -> str:
    s = str(text or "").strip().replace("：", ":")
    s = re.sub(r"半(?:个)?小时后", "30分钟后", s)
    s = re.sub(r"半分钟后", "1分钟后", s)

    def _repl_before_unit(m: re.Match) -> str:
        val = _cn_num_to_int(m.group(1))
        return f"{val}{m.group(2)}" if val is not None else m.group(0)

    s = re.sub(
        r"([零〇一二两三四五六七八九十百]+)\s*(分钟|小时|天后|天|点|时|分|:)",
        _repl_before_unit,
        s,
    )

    def _repl_after_hour(m: re.Match) -> str:
        val = _cn_num_to_int(m.group(2))
        return f"{m.group(1)}{val}" if val is not None else m.group(0)

    s = re.sub(r"([点时:])([零〇一二两三四五六七八九十百]+)", _repl_after_hour, s)
    return s


def _adjust_hour_period(hour: int, period: str) -> int:
    p = str(period or "").strip()
    if p in ("下午", "晚上", "傍晚") and 1 <= hour < 12:
        return hour + 12
    if p == "中午" and 1 <= hour < 11:
        return hour + 12
    if p == "凌晨" and hour == 12:
        return 0
    return hour


def _resolve_date_token(token: str, ref: datetime.datetime, time_hhmm: str) -> Optional[datetime.date]:
    tok = str(token or "").strip()
    if not tok or tok in ("今天", "今日", "每天", "每日"):
        d = ref.date()
        if not tok:
            hh, mm = map(int, time_hhmm.split(":"))
            if ref.replace(hour=hh, minute=mm, second=0, microsecond=0) <= ref:
                d = d + datetime.timedelta(days=1)
        elif tok in ("每天", "每日"):
            hh, mm = map(int, time_hhmm.split(":"))
            if ref.replace(hour=hh, minute=mm, second=0, microsecond=0) <= ref:
                d = d + datetime.timedelta(days=1)
        return d

    if tok in ("明天", "明日"):
        return ref.date() + datetime.timedelta(days=1)
    if tok in ("后天", "後日"):
        return ref.date() + datetime.timedelta(days=2)

    m_iso = re.fullmatch(r"(\d{4})[-/](\d{1,2})[-/](\d{1,2})", tok)
    if m_iso:
        try:
            return datetime.date(*map(int, m_iso.groups()))
        except ValueError:
            return None

    m_md = re.fullmatch(r"(\d{1,2})[-/](\d{1,2})", tok)
    if m_md:
        try:
            return datetime.date(ref.year, int(m_md.group(1)), int(m_md.group(2)))
        except ValueError:
            return None

    m_wd = re.fullmatch(r"(每|下|本)?(?:周|星期)([一二三四五六日天])", tok)
    if m_wd:
        prefix, wd_ch = m_wd.groups()
        target_wd = _WEEKDAY_MAP.get(wd_ch)
        if target_wd is None:
            return None
        today_wd = ref.weekday()
        if prefix == "下":
            next_monday = ref.date() - datetime.timedelta(days=today_wd) + datetime.timedelta(days=7)
            return next_monday + datetime.timedelta(days=target_wd)
        offset = target_wd - today_wd
        if prefix == "本":
            return ref.date() + datetime.timedelta(days=offset)
        hh, mm = map(int, time_hhmm.split(":"))
        cand_dt = datetime.datetime.combine(ref.date() + datetime.timedelta(days=offset), datetime.time(hh, mm))
        if cand_dt <= ref:
            offset += 7
        return ref.date() + datetime.timedelta(days=offset)

    return None


def parse_remind_time(raw: str, now: Optional[datetime.datetime] = None) -> str:
    """将用户输入的时间表达式规范化为 'YYYY-MM-DD HH:MM'，无法解析或为空返回 ''。

    支持格式：
    - 相对时间：+15m / +30m / +1h / 15分钟后 / 2小时后 / 半小时后 / 2天后
    - 时分：18:30 / 08:00（若今天已过则顺延至明天）
    - 中文口语：今天下午3点 / 明天上午九点半 / 后天晚上8点15分 / 每周五下午2点 / 下周三 10:00
    - 月日/完整时间：12-15 09:00 / 2026-12-15 09:00
    """
    s = str(raw or "").strip()
    if not s:
        return ""
    ref = now or datetime.datetime.now()
    norm = _normalize_cn_numbers(s)

    m_rel = re.fullmatch(r"\+?\s*(\d+)\s*(?:m|min|mins|分钟(?:后)?)", norm, flags=re.IGNORECASE)
    if m_rel:
        mins = max(1, int(m_rel.group(1)))
        return (ref + datetime.timedelta(minutes=mins)).strftime("%Y-%m-%d %H:%M")

    m_hr = re.fullmatch(r"\+?\s*(\d+)\s*(?:h|hr|hrs|小时(?:后)?)", norm, flags=re.IGNORECASE)
    if m_hr:
        hrs = max(1, int(m_hr.group(1)))
        return (ref + datetime.timedelta(hours=hrs)).strftime("%Y-%m-%d %H:%M")

    m_day = re.fullmatch(r"\+?\s*(\d+)\s*天后?", norm, flags=re.IGNORECASE)
    if m_day:
        days = max(1, int(m_day.group(1)))
        return (ref + datetime.timedelta(days=days)).strftime("%Y-%m-%d %H:%M")

    m_hm = re.fullmatch(r"(\d{1,2})\s*:\s*(\d{1,2})", norm)
    if m_hm:
        hh, mm = int(m_hm.group(1)), int(m_hm.group(2))
        if 0 <= hh <= 23 and 0 <= mm <= 59:
            candidate = ref.replace(hour=hh, minute=mm, second=0, microsecond=0)
            if candidate <= ref:
                candidate += datetime.timedelta(days=1)
            return candidate.strftime("%Y-%m-%d %H:%M")
        return ""

    m_md = re.fullmatch(r"(\d{1,2})[-/](\d{1,2})\s+(\d{1,2})\s*:\s*(\d{1,2})", norm)
    if m_md:
        mo, dy, hh, mm = map(int, m_md.groups())
        try:
            return datetime.datetime(ref.year, mo, dy, hh, mm).strftime("%Y-%m-%d %H:%M")
        except ValueError:
            return ""

    m_full = re.fullmatch(r"(\d{4})[-/](\d{1,2})[-/](\d{1,2})\s+(\d{1,2})\s*:\s*(\d{1,2})", norm)
    if m_full:
        yr, mo, dy, hh, mm = map(int, m_full.groups())
        try:
            return datetime.datetime(yr, mo, dy, hh, mm).strftime("%Y-%m-%d %H:%M")
        except ValueError:
            return ""

    m_cn = re.fullmatch(
        r"(今天|今日|明天|明日|后天|後日|每天|每日|(?:每|下|本)?(?:周|星期)[一二三四五六日天]|\d{4}[-/]\d{1,2}[-/]\d{1,2}|\d{1,2}[-/]\d{1,2})?\s*"
        r"(凌晨|早上|上午|中午|下午|傍晚|晚上)?\s*"
        r"(\d{1,2})\s*(?::|点|时)\s*(\d{1,2}|半)?\s*分?",
        norm,
    )
    if m_cn:
        date_tok, period, hh_s, mm_s = m_cn.groups()
        hh = _adjust_hour_period(int(hh_s), period or "")
        mm = 30 if mm_s == "半" else int(mm_s or 0)
        if 0 <= hh <= 23 and 0 <= mm <= 59:
            time_str = f"{hh:02d}:{mm:02d}"
            target_date = _resolve_date_token(date_tok or "", ref, time_str)
            if target_date is not None:
                return f"{target_date.strftime('%Y-%m-%d')} {time_str}"

    return ""


def parse_natural_reminder(text: str, now: Optional[datetime.datetime] = None) -> Optional[dict]:
    """从自然语言句子提取日程提醒信息，返回 {'content', 'remind_at', 'repeat'} 或 None。"""
    raw = str(text or "").strip()
    if not raw:
        return None
    ref = now or datetime.datetime.now()
    cleaned = re.sub(r"^(?:请帮我|麻烦帮我|帮我|请)?(?:记住|记一下|记个|添加日程|新建日程|安排一下|定个提醒|设个提醒)?\s*", "", raw)
    cleaned = re.sub(r"^(?:请帮我|请|帮我)?提醒我\s*", "", cleaned).strip()
    norm = _normalize_cn_numbers(cleaned)

    # 1) 相对时间开头：如 "30分钟后提醒我收衣服" / "2小时后开会"
    m_rel = re.match(
        r"^(?:请在|在)?\s*(\d{1,4})\s*(分钟|小时|天)后\s*(?:请|叫我|提醒我|提醒|叫)?\s*[,，：:]?\s*(.+)$",
        norm,
    )
    if m_rel:
        num, unit, content = m_rel.groups()
        delta = (
            datetime.timedelta(days=int(num))
            if unit == "天"
            else datetime.timedelta(hours=int(num))
            if unit == "小时"
            else datetime.timedelta(minutes=int(num))
        )
        content_clean = re.sub(r"^(?:去|要|记得)\s*", "", content.strip(" ，。！？~")).strip()
        if content_clean and not re.search(r"倒计时|计时|闹钟|番茄", content_clean):
            return {
                "content": content_clean,
                "remind_at": (ref + delta).strftime("%Y-%m-%d %H:%M"),
                "repeat": "once",
            }

    # 1.5 自定义/扩展周期提醒：如 "每个工作日8点半打卡" / "每3天18:00浇花" / "每月15号10点交房租" / "每2小时喝水"
    m_ext = re.match(
        r"^(?:请在|在|帮我安排)?\s*"
        r"(每个?工作日|工作日|每周末|每两周|每隔一周|每月(?:\d{1,2}[日号])?|每年|每\d{1,3}\s*(?:小时|天|周))\s*"
        r"(凌晨|早上|上午|中午|下午|傍晚|晚上)?\s*"
        r"(?:(\d{1,2})\s*(?::|点|时)\s*(\d{1,2}|半)?\s*分?)?\s*"
        r"(?:提醒我|提醒|叫我|记得)?\s*[,，：:]?\s*(.+)$",
        norm,
    )
    if m_ext:
        cycle_tok, period, hh_s, mm_s, content = m_ext.groups()
        content_clean = re.sub(r"^(?:提醒我|叫我|去|要)\s*", "", content.strip(" ，。！？~")).strip()
        if content_clean and not re.search(r"倒计时|计时|闹钟|番茄", content_clean):
            if hh_s is not None:
                hh = _adjust_hour_period(int(hh_s), period or "")
                mm = 30 if mm_s == "半" else int(mm_s or 0)
            else:
                hh, mm = ref.hour, ref.minute
            if 0 <= hh <= 23 and 0 <= mm <= 59:
                rep_code = "daily"
                cand = ref.replace(hour=hh, minute=mm, second=0, microsecond=0)
                if "工作日" in cycle_tok:
                    rep_code = "weekdays"
                    while cand <= ref or cand.weekday() >= 5:
                        cand += datetime.timedelta(days=1)
                elif "周末" in cycle_tok:
                    rep_code = "weekends"
                    while cand <= ref or cand.weekday() < 5:
                        cand += datetime.timedelta(days=1)
                elif cycle_tok in ("每两周", "每隔一周"):
                    rep_code = "biweekly"
                    if cand <= ref:
                        cand += datetime.timedelta(days=1)
                elif cycle_tok.startswith("每月"):
                    rep_code = "monthly"
                    m_dom = re.search(r"(\d{1,2})", cycle_tok)
                    if m_dom:
                        want_d = max(1, min(31, int(m_dom.group(1))))
                        max_d = calendar.monthrange(ref.year, ref.month)[1]
                        cand = cand.replace(day=min(want_d, max_d))
                    if cand <= ref:
                        cand = _add_months(cand, 1)
                elif cycle_tok == "每年":
                    rep_code = "yearly"
                    if cand <= ref:
                        cand = _add_months(cand, 12)
                else:
                    m_cu = re.fullmatch(r"每(\d{1,3})\s*(小时|天|周)", cycle_tok)
                    if m_cu:
                        num_c = max(1, int(m_cu.group(1)))
                        u_code = {"小时": "h", "天": "d", "周": "w"}[m_cu.group(2)]
                        rep_code = f"every:{num_c}:{u_code}"
                        if u_code == "h" and hh_s is None:
                            cand = (ref + datetime.timedelta(hours=num_c)).replace(second=0, microsecond=0)
                        elif cand <= ref:
                            cand = _next_repeat_dt(cand, rep_code) or (cand + datetime.timedelta(days=1))
                return {
                    "content": content_clean,
                    "remind_at": cand.strftime("%Y-%m-%d %H:%M"),
                    "repeat": rep_code,
                }

    # 2) 日期/周期/具体时刻开头：如 "明天上午9点半提醒我交实验报告" / "每天8点半背单词" / "每周五下午2点开组会"
    m_abs = re.match(
        r"^(?:请在|在|帮我安排)?\s*"
        r"(今天|今日|明天|明日|后天|後日|每天|每日|(?:每|下|本)?(?:周|星期)[一二三四五六日天]|\d{4}[-/]\d{1,2}[-/]\d{1,2}|\d{1,2}[-/]\d{1,2})?\s*"
        r"(凌晨|早上|上午|中午|下午|傍晚|晚上)?\s*"
        r"(\d{1,2})\s*(?::|点|时)\s*(\d{1,2}|半)?\s*分?\s*"
        r"(?:提醒我|提醒|叫我|记得)?\s*[,，：:]?\s*(.+)$",
        norm,
    )
    if m_abs:
        date_tok, period, hh_s, mm_s, content = m_abs.groups()
        # 避免把纯闲聊（无日期、无“提醒”字样、纯“几点了”之类）误识别成日程
        has_explicit_anchor = bool(date_tok or period or "提醒" in raw or "每天" in raw or "每周" in raw)
        if not has_explicit_anchor:
            return None
        hh = _adjust_hour_period(int(hh_s), period or "")
        mm = 30 if mm_s == "半" else int(mm_s or 0)
        if not (0 <= hh <= 23 and 0 <= mm <= 59):
            return None
        time_str = f"{hh:02d}:{mm:02d}"
        target_date = _resolve_date_token(date_tok or "", ref, time_str)
        if target_date is None:
            return None
        content_clean = re.sub(r"^(?:提醒我|叫我|去|要)\s*", "", content.strip(" ，。！？~")).strip()
        if not content_clean or content_clean in ("了", "吗", "呢", "嘛", "呀"):
            return None
        repeat = "once"
        if date_tok in ("每天", "每日"):
            repeat = "daily"
        elif date_tok and date_tok.startswith("每"):
            repeat = "weekly"
        return {
            "content": content_clean,
            "remind_at": f"{target_date.strftime('%Y-%m-%d')} {time_str}",
            "repeat": repeat,
        }

    return None


def parse_quick_capture(
    text: str,
    now: Optional[datetime.datetime] = None,
    default_day: str = "",
) -> dict:
    """面向极简速记栏的一行智能解析：提取 #标签、自然语言提醒时间、重复周期与类型。"""
    raw = str(text or "").strip()
    if not raw:
        return {"content": "", "kind": "todo", "remind_at": "", "repeat": "once", "tag": ""}

    tag = ""
    m_tag = re.search(r"(?:^|\s)#([^\s#，。！？,.;；]{1,20})", raw)
    if m_tag:
        tag = m_tag.group(1).strip()
        body = (raw[: m_tag.start()] + " " + raw[m_tag.end() :]).strip()
        body = re.sub(r"\s{2,}", " ", body)
    else:
        body = raw

    kind = "todo"
    m_note_prefix = re.match(r"^(?:便签|灵感|随记)\s*[:：]\s*(.+)$", body)
    if m_note_prefix:
        kind = "note"
        body = m_note_prefix.group(1).strip()

    parsed = parse_natural_reminder(body, now=now) if kind != "note" else None
    if parsed is not None:
        return {
            "content": parsed["content"],
            "kind": "schedule",
            "remind_at": parsed["remind_at"],
            "repeat": parsed["repeat"],
            "tag": tag,
        }

    rem_at = ""
    day_clean = str(default_day or "").strip()
    if day_clean and kind != "note" and re.fullmatch(r"\d{4}-\d{2}-\d{2}", day_clean):
        rem_at = f"{day_clean} 09:00"
        kind = "schedule"

    return {
        "content": body or raw,
        "kind": kind,
        "remind_at": rem_at,
        "repeat": "once",
        "tag": tag,
    }


def _item_created_date(item: dict) -> str:
    cd = str(item.get("created_date") or "").strip()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", cd):
        return cd
    ts = item.get("created_ts")
    if isinstance(ts, (int, float)) and ts > 0:
        try:
            return datetime.datetime.fromtimestamp(ts).strftime("%Y-%m-%d")
        except (OSError, OverflowError, ValueError):
            pass
    return ""


def _parse_dt(val: str) -> Optional[datetime.datetime]:
    s = str(val or "").strip()
    if not s:
        return None
    try:
        return datetime.datetime.strptime(s, "%Y-%m-%d %H:%M")
    except ValueError:
        return None


def _item_occurs_on_day(item: dict, day_str: str) -> bool:
    rem = str(item.get("remind_at") or "").strip()
    if rem:
        if rem.startswith(day_str):
            return True
        rep = normalize_repeat(item.get("repeat") or "once")
        rem_dt = _parse_dt(rem)
        try:
            target_d = datetime.date.fromisoformat(day_str)
        except ValueError:
            target_d = None
        if rem_dt is not None and target_d is not None and target_d >= rem_dt.date():
            base_d = rem_dt.date()
            if rep == "daily":
                return True
            if rep == "weekdays":
                return target_d.weekday() < 5
            if rep == "weekends":
                return target_d.weekday() >= 5
            if rep == "weekly":
                return target_d.weekday() == base_d.weekday()
            if rep == "biweekly":
                return ((target_d - base_d).days % 14) == 0
            if rep == "monthly":
                max_d = calendar.monthrange(target_d.year, target_d.month)[1]
                return target_d.day == min(base_d.day, max_d)
            if rep == "yearly":
                if target_d.month != base_d.month:
                    return False
                max_d = calendar.monthrange(target_d.year, target_d.month)[1]
                return target_d.day == min(base_d.day, max_d)
            m = _CUSTOM_REPEAT_RE.fullmatch(rep)
            if m:
                n = max(1, int(m.group(1)))
                u = m.group(2)
                if u == "h":
                    return True
                if u == "d":
                    return ((target_d - base_d).days % n) == 0
                if u == "w":
                    return ((target_d - base_d).days % (n * 7)) == 0
        return False
    return _item_created_date(item) == day_str


class NotesService:
    """把便签、待办与日程存入 pet_notes.json，线程安全读写，支持重复提醒、推迟与置顶。"""

    def __init__(self, path: Path = NOTES_FILE):
        self.path = Path(path)
        self._lock = threading.RLock()
        self._items: list[dict] = []
        self.load()

    def load(self):
        with self._lock:
            if not self.path.exists():
                self._items = []
                return
            try:
                data = json.loads(self.path.read_text(encoding="utf-8"))
                self._items = [x for x in data if isinstance(x, dict)] if isinstance(data, list) else []
            except Exception as exc:
                log_swallowed("notes.load", exc)
                self._items = []

    def save(self):
        with self._lock:
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                self.path.write_text(
                    json.dumps(self._items, ensure_ascii=False, indent=2),
                    encoding="utf-8",
                )
            except Exception as exc:
                log_swallowed("notes.save", exc)

    def add_note(
        self,
        content: str,
        kind: str = "todo",
        remind_at: str = "",
        repeat: str = "once",
        tag: str = "",
        pinned: bool = False,
    ) -> dict:
        text = str(content or "").strip()
        if not text:
            raise ValueError("便签内容不能为空")
        now_dt = datetime.datetime.now()
        norm_remind = parse_remind_time(remind_at, now=now_dt)
        kind_norm = kind if kind in ("todo", "note", "schedule") else "todo"
        rep_norm = normalize_repeat(repeat)
        item = {
            "id": uuid.uuid4().hex[:8],
            "content": text,
            "kind": kind_norm,
            "done": False,
            "created_at": now_dt.strftime("%m-%d %H:%M"),
            "created_date": now_dt.strftime("%Y-%m-%d"),
            "created_ts": now_dt.timestamp(),
            "updated_at": now_dt.strftime("%Y-%m-%d %H:%M"),
            "remind_at": norm_remind,
            "reminded": False,
            "repeat": rep_norm,
            "tag": str(tag or "").strip()[:24],
            "pinned": bool(pinned),
        }
        with self._lock:
            self._items.insert(0, item)
            self.save()
            result = dict(item)
        self._emit_updated()
        return result

    def _emit_updated(self):
        try:
            bus.emit(EVENT_NOTES_UPDATED)
        except Exception as exc:
            log_swallowed("notes.emit_updated", exc)

    def list_notes(
        self,
        include_done: bool = True,
        descending: bool = True,
        kind: Optional[str] = None,
        query: str = "",
        day: str = "",
        tag: str = "",
        scheduled_only: bool = False,
        done_only: bool = False,
    ) -> list[dict]:
        q_low = str(query or "").strip().lower()
        day_s = str(day or "").strip()
        tag_s = str(tag or "").strip().lower()
        kind_f = kind if kind in ("todo", "note", "schedule") else None
        with self._lock:
            filtered = list(self._items)
            if done_only:
                filtered = [x for x in filtered if x.get("done")]
            elif not include_done:
                filtered = [x for x in filtered if not x.get("done")]
            if kind_f:
                filtered = [x for x in filtered if (x.get("kind") or "todo") == kind_f]
            if tag_s:
                filtered = [x for x in filtered if str(x.get("tag", "")).strip().lower() == tag_s]
            if scheduled_only:
                filtered = [x for x in filtered if bool(str(x.get("remind_at") or "").strip())]
            if q_low:
                filtered = [
                    x
                    for x in filtered
                    if q_low in str(x.get("content", "")).lower() or q_low in str(x.get("tag", "")).lower()
                ]
            if day_s:
                filtered = [x for x in filtered if _item_occurs_on_day(x, day_s)]

            ordered = filtered if descending else list(reversed(filtered))
            pinned_items = [x for x in ordered if x.get("pinned")]
            normal_items = [x for x in ordered if not x.get("pinned")]
            return [dict(x) for x in (pinned_items + normal_items)]

    def list_tags(self) -> list[str]:
        """按未完成条目出现频次返回唯一标签列表。"""
        counts: dict[str, int] = {}
        with self._lock:
            for it in self._items:
                if it.get("done"):
                    continue
                tg = str(it.get("tag") or "").strip()
                if tg:
                    counts[tg] = counts.get(tg, 0) + 1
        return [k for k, _ in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))]

    def counts_summary(self, now: Optional[datetime.datetime] = None) -> dict:
        """一次汇总左侧智能分组与标签的实时数量。"""
        ref = now or datetime.datetime.now()
        today_s = ref.strftime("%Y-%m-%d")
        pending = today = scheduled = note = done = 0
        tags: dict[str, int] = {}
        with self._lock:
            for it in self._items:
                if it.get("done"):
                    done += 1
                    continue
                pending += 1
                if _item_occurs_on_day(it, today_s) and str(it.get("remind_at") or "").strip():
                    today += 1
                elif (it.get("kind") or "todo") == "schedule" and _item_occurs_on_day(it, today_s):
                    today += 1
                if str(it.get("remind_at") or "").strip():
                    scheduled += 1
                if (it.get("kind") or "todo") == "note":
                    note += 1
                tg = str(it.get("tag") or "").strip()
                if tg:
                    tags[tg] = tags.get(tg, 0) + 1
        return {
            "pending": pending,
            "today": today,
            "scheduled": scheduled,
            "note": note,
            "done": done,
            "tags": tags,
        }

    def _find_index(self, target) -> int:
        """支持按 1-based 序号、id 或内容关键词匹配一条记录。"""
        if target is None:
            return -1
        s = str(target).strip()
        if s.isdigit():
            idx = int(s) - 1
            if 0 <= idx < len(self._items):
                return idx
        for i, item in enumerate(self._items):
            if item.get("id") == s:
                return i
        low = s.lower()
        for i, item in enumerate(self._items):
            if low and low in str(item.get("content", "")).lower():
                return i
        return -1

    def update_note(
        self,
        target,
        content: Optional[str] = None,
        kind: Optional[str] = None,
        remind_at: Optional[str] = None,
        repeat: Optional[str] = None,
        tag: Optional[str] = None,
        pinned: Optional[bool] = None,
    ) -> Optional[dict]:
        with self._lock:
            idx = self._find_index(target)
            if idx < 0:
                return None
            item = self._items[idx]
            if content is not None:
                c = str(content).strip()
                if not c:
                    raise ValueError("便签内容不能为空")
                item["content"] = c
            if kind is not None and kind in ("todo", "note", "schedule"):
                item["kind"] = kind
            if remind_at is not None:
                norm_rem = parse_remind_time(remind_at) if str(remind_at).strip() else ""
                if norm_rem != str(item.get("remind_at") or ""):
                    item["remind_at"] = norm_rem
                    item["reminded"] = False
            if repeat is not None:
                item["repeat"] = normalize_repeat(repeat)
            if tag is not None:
                item["tag"] = str(tag).strip()[:24]
            if pinned is not None:
                item["pinned"] = bool(pinned)
            item["updated_at"] = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
            self.save()
            result = dict(item)
        self._emit_updated()
        return result

    def toggle_pin(self, target) -> Optional[dict]:
        with self._lock:
            idx = self._find_index(target)
            if idx < 0:
                return None
            self._items[idx]["pinned"] = not bool(self._items[idx].get("pinned"))
            self._items[idx]["updated_at"] = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
            self.save()
            result = dict(self._items[idx])
        self._emit_updated()
        return result

    def snooze_note(self, target, minutes: int = 10, now: Optional[datetime.datetime] = None) -> Optional[dict]:
        """将目标待办推迟指定分钟数后再提醒。"""
        with self._lock:
            idx = self._find_index(target)
            if idx < 0:
                return None
            ref = now or datetime.datetime.now()
            mins = max(1, int(minutes))
            next_dt = (ref + datetime.timedelta(minutes=mins)).replace(second=0, microsecond=0)
            self._items[idx]["remind_at"] = next_dt.strftime("%Y-%m-%d %H:%M")
            self._items[idx]["reminded"] = False
            self._items[idx]["updated_at"] = ref.strftime("%Y-%m-%d %H:%M")
            self.save()
            result = dict(self._items[idx])
        self._emit_updated()
        return result

    def set_reminder(self, target, remind_at: str) -> Optional[dict]:
        with self._lock:
            idx = self._find_index(target)
            if idx < 0:
                return None
            norm = parse_remind_time(remind_at)
            self._items[idx]["remind_at"] = norm
            self._items[idx]["reminded"] = False
            self.save()
            result = dict(self._items[idx])
        self._emit_updated()
        return result

    def upcoming_reminders(self, now: Optional[datetime.datetime] = None, limit: int = 6) -> list[dict]:
        """返回未完成且有待触发提醒的条目（按提醒时间升序）。"""
        ref = now or datetime.datetime.now()
        _ = ref  # 保留参数以便与测试/调用统一
        candidates: list[tuple[datetime.datetime, dict]] = []
        with self._lock:
            for item in self._items:
                if item.get("done") or item.get("reminded"):
                    continue
                dt = _parse_dt(item.get("remind_at", ""))
                if dt is None:
                    continue
                candidates.append((dt, dict(item)))
        candidates.sort(key=lambda pair: pair[0])
        return [it for _, it in candidates[: max(1, int(limit))]]

    def dates_with_items(self, year: int, month: int) -> set[str]:
        """返回指定年月内有未完成提醒或日程的日期集合（YYYY-MM-DD）。"""
        try:
            _, last_day = calendar.monthrange(int(year), int(month))
        except ValueError:
            return set()
        first_d = datetime.date(int(year), int(month), 1)
        last_d = datetime.date(int(year), int(month), last_day)
        days: set[str] = set()
        with self._lock:
            for item in self._items:
                if item.get("done"):
                    continue
                rem_dt = _parse_dt(item.get("remind_at", ""))
                if rem_dt is not None:
                    rep = normalize_repeat(item.get("repeat") or "once")
                    base_d = rem_dt.date()
                    if rep == "once":
                        if first_d <= base_d <= last_d:
                            days.add(base_d.strftime("%Y-%m-%d"))
                    else:
                        cur = max(first_d, base_d)
                        while cur <= last_d:
                            ds = cur.strftime("%Y-%m-%d")
                            if _item_occurs_on_day(item, ds):
                                days.add(ds)
                            cur += datetime.timedelta(days=1)
                elif (item.get("kind") or "todo") == "schedule":
                    cd = _item_created_date(item)
                    if cd:
                        try:
                            d = datetime.date.fromisoformat(cd)
                            if first_d <= d <= last_d:
                                days.add(cd)
                        except ValueError:
                            pass
        return days

    def pop_due_reminders(self, now: Optional[datetime.datetime] = None) -> list[dict]:
        """提取所有已到点且未完成、未提醒过的待办；周期提醒自动顺延下一次时间。"""
        ref = now or datetime.datetime.now()
        due: list[dict] = []
        changed = False
        with self._lock:
            for item in self._items:
                if item.get("done") or item.get("reminded"):
                    continue
                due_dt = _parse_dt(item.get("remind_at", ""))
                if due_dt is None:
                    continue
                if due_dt <= ref:
                    due.append(dict(item))
                    rep = normalize_repeat(item.get("repeat") or "once")
                    if rep in ("monthly", "yearly"):
                        step_m = 1 if rep == "monthly" else 12
                        k = 1
                        nxt = _add_months(due_dt, step_m * k)
                        while nxt <= ref and k < 4000:
                            k += 1
                            nxt = _add_months(due_dt, step_m * k)
                        item["remind_at"] = nxt.strftime("%Y-%m-%d %H:%M")
                        item["reminded"] = False
                    else:
                        nxt = _next_repeat_dt(due_dt, rep)
                        if nxt is not None:
                            guard = 0
                            while nxt <= ref and guard < 4000:
                                nxt = _next_repeat_dt(nxt, rep) or (nxt + datetime.timedelta(days=1))
                                guard += 1
                            item["remind_at"] = nxt.strftime("%Y-%m-%d %H:%M")
                            item["reminded"] = False
                        else:
                            item["reminded"] = True
                    changed = True
            if changed:
                self.save()
        if changed:
            self._emit_updated()
        return due

    def complete_note(self, target) -> Optional[dict]:
        with self._lock:
            idx = self._find_index(target)
            if idx < 0:
                return None
            self._items[idx]["done"] = True
            self.save()
            result = dict(self._items[idx])
        self._emit_updated()
        return result

    def toggle_note(self, note_id: str) -> Optional[dict]:
        with self._lock:
            idx = self._find_index(note_id)
            if idx < 0:
                return None
            self._items[idx]["done"] = not bool(self._items[idx].get("done"))
            self.save()
            result = dict(self._items[idx])
        self._emit_updated()
        return result

    def delete_note(self, target) -> bool:
        with self._lock:
            idx = self._find_index(target)
            if idx < 0:
                return False
            self._items.pop(idx)
            self.save()
        self._emit_updated()
        return True

    def clear_done(self) -> int:
        with self._lock:
            before = len(self._items)
            self._items = [x for x in self._items if not x.get("done")]
            removed = before - len(self._items)
            if removed:
                self.save()
        if removed:
            self._emit_updated()
        return removed
