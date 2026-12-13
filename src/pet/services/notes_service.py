"""快捷便签与待办事项持久化服务 —— 支持倒序/正序排列、单条定时提醒与 AI/设置中心同步。"""
import datetime
import json
from pathlib import Path
import re
import threading
from typing import Optional
import uuid

from pet.core.logging import log_swallowed
from pet.paths import NOTES_FILE


def parse_remind_time(raw: str, now: Optional[datetime.datetime] = None) -> str:
    """将用户输入的时间表达式规范化为 'YYYY-MM-DD HH:MM'，无法解析或为空返回 ''。

    支持格式：
    - 相对时间：+15m / +30m / +1h / 15分钟后 / 2小时后
    - 时分：18:30（若今天已过则顺延至明天）
    - 月日时分：12-15 09:00
    - 完整时间：2026-12-15 09:00
    """
    s = str(raw or "").strip()
    if not s:
        return ""
    ref = now or datetime.datetime.now()

    m_rel = re.fullmatch(r"\+?\s*(\d+)\s*(?:m|min|mins|分钟(?:后)?)", s, flags=re.IGNORECASE)
    if m_rel:
        mins = max(1, int(m_rel.group(1)))
        return (ref + datetime.timedelta(minutes=mins)).strftime("%Y-%m-%d %H:%M")

    m_hr = re.fullmatch(r"\+?\s*(\d+)\s*(?:h|hr|hrs|小时(?:后)?)", s, flags=re.IGNORECASE)
    if m_hr:
        hrs = max(1, int(m_hr.group(1)))
        return (ref + datetime.timedelta(hours=hrs)).strftime("%Y-%m-%d %H:%M")

    m_hm = re.fullmatch(r"(\d{1,2})\s*[:：]\s*(\d{1,2})", s)
    if m_hm:
        hh, mm = int(m_hm.group(1)), int(m_hm.group(2))
        if 0 <= hh <= 23 and 0 <= mm <= 59:
            candidate = ref.replace(hour=hh, minute=mm, second=0, microsecond=0)
            if candidate <= ref:
                candidate += datetime.timedelta(days=1)
            return candidate.strftime("%Y-%m-%d %H:%M")
        return ""

    m_md = re.fullmatch(r"(\d{1,2})[-/](\d{1,2})\s+(\d{1,2})\s*[:：]\s*(\d{1,2})", s)
    if m_md:
        mo, dy, hh, mm = map(int, m_md.groups())
        try:
            return datetime.datetime(ref.year, mo, dy, hh, mm).strftime("%Y-%m-%d %H:%M")
        except ValueError:
            return ""

    m_full = re.fullmatch(r"(\d{4})[-/](\d{1,2})[-/](\d{1,2})\s+(\d{1,2})\s*[:：]\s*(\d{1,2})", s)
    if m_full:
        yr, mo, dy, hh, mm = map(int, m_full.groups())
        try:
            return datetime.datetime(yr, mo, dy, hh, mm).strftime("%Y-%m-%d %H:%M")
        except ValueError:
            return ""

    return ""


class NotesService:
    """把便签与待办存入 pet_notes.json，线程安全读写，支持提醒调度。"""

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

    def add_note(self, content: str, kind: str = "todo", remind_at: str = "") -> dict:
        text = str(content or "").strip()
        if not text:
            raise ValueError("便签内容不能为空")
        now_dt = datetime.datetime.now()
        norm_remind = parse_remind_time(remind_at, now=now_dt)
        item = {
            "id": uuid.uuid4().hex[:8],
            "content": text,
            "kind": "note" if kind == "note" else "todo",
            "done": False,
            "created_at": now_dt.strftime("%m-%d %H:%M"),
            "created_ts": now_dt.timestamp(),
            "remind_at": norm_remind,
            "reminded": False,
        }
        with self._lock:
            self._items.insert(0, item)
            self.save()
            return dict(item)

    def list_notes(self, include_done: bool = True, descending: bool = True) -> list[dict]:
        with self._lock:
            filtered = self._items if include_done else [x for x in self._items if not x.get("done")]
            ordered = filtered if descending else list(reversed(filtered))
            return [dict(x) for x in ordered]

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

    def set_reminder(self, target, remind_at: str) -> Optional[dict]:
        with self._lock:
            idx = self._find_index(target)
            if idx < 0:
                return None
            norm = parse_remind_time(remind_at)
            self._items[idx]["remind_at"] = norm
            self._items[idx]["reminded"] = False
            self.save()
            return dict(self._items[idx])

    def pop_due_reminders(self, now: Optional[datetime.datetime] = None) -> list[dict]:
        """提取所有已到点且未完成、未提醒过的待办并标记为已提醒。"""
        ref = now or datetime.datetime.now()
        due: list[dict] = []
        changed = False
        with self._lock:
            for item in self._items:
                if item.get("done") or item.get("reminded"):
                    continue
                r_str = str(item.get("remind_at") or "").strip()
                if not r_str:
                    continue
                try:
                    due_dt = datetime.datetime.strptime(r_str, "%Y-%m-%d %H:%M")
                except ValueError:
                    continue
                if due_dt <= ref:
                    item["reminded"] = True
                    changed = True
                    due.append(dict(item))
            if changed:
                self.save()
        return due

    def complete_note(self, target) -> Optional[dict]:
        with self._lock:
            idx = self._find_index(target)
            if idx < 0:
                return None
            self._items[idx]["done"] = True
            self.save()
            return dict(self._items[idx])

    def toggle_note(self, note_id: str) -> Optional[dict]:
        with self._lock:
            idx = self._find_index(note_id)
            if idx < 0:
                return None
            self._items[idx]["done"] = not bool(self._items[idx].get("done"))
            self.save()
            return dict(self._items[idx])

    def delete_note(self, target) -> bool:
        with self._lock:
            idx = self._find_index(target)
            if idx < 0:
                return False
            self._items.pop(idx)
            self.save()
            return True

    def clear_done(self) -> int:
        with self._lock:
            before = len(self._items)
            self._items = [x for x in self._items if not x.get("done")]
            removed = before - len(self._items)
            if removed:
                self.save()
            return removed
