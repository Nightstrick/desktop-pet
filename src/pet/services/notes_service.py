"""快捷便签与待办事项持久化服务 —— 与 AI 技能及设置中心实时同步。"""
import datetime
import json
from pathlib import Path
import threading
from typing import Optional
import uuid

from pet.core.logging import log_swallowed
from pet.paths import NOTES_FILE


class NotesService:
    """把便签与待办存入 pet_notes.json，线程安全读写。"""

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

    def add_note(self, content: str, kind: str = "todo") -> dict:
        text = str(content or "").strip()
        if not text:
            raise ValueError("便签内容不能为空")
        item = {
            "id": uuid.uuid4().hex[:8],
            "content": text,
            "kind": "note" if kind == "note" else "todo",
            "done": False,
            "created_at": datetime.datetime.now().strftime("%m-%d %H:%M"),
        }
        with self._lock:
            self._items.insert(0, item)
            self.save()
            return dict(item)

    def list_notes(self, include_done: bool = True) -> list[dict]:
        with self._lock:
            if include_done:
                return [dict(x) for x in self._items]
            return [dict(x) for x in self._items if not x.get("done")]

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
