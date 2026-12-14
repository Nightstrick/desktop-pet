"""配置管理器 —— 记住窗口位置、外观主题、AI 与人设、行为节奏与技能开关。"""
import copy
import json
from pathlib import Path

from pet.core.logging import log, log_swallowed

# 所有配置项的默认值 —— 配置文件里缺哪项就用这里的
DEFAULTS = {
    # 外观与窗口
    "x": None,
    "y": None,
    "fps": 24,
    "scale": 1.0,
    "opacity": 1.0,
    "always_on_top": True,
    "lock_position": False,
    "theme": "snow_blue",
    "startup_greeting": True,
    # 行为与主动陪伴
    "auto_wander": True,
    "ambient_level": "medium",      # off / low / medium / high
    "context_sensing": True,        # 敲键盘陪写代码 / 前台场景联动
    "state_change_bubble": True,    # 切换日常/互动状态时是否主动弹气泡
    "idle_to_sleep_seconds": 180,
    "break_minutes": 45,
    "notes_sort_desc": True,        # 待办默认最新在前（倒序）
    "todo_remind_minutes": 0,       # 周期汇总提醒未完成待办间隔（0=仅按单条提醒时间）
    # AI 大脑与人设
    "llm_provider": "ollama",       # ollama / api / offline
    "llm_model": "qwen2.5:3b",
    "ollama_host": "http://127.0.0.1:11434",
    "llm_base_url": "",
    "llm_api_key": "",
    "llm_think": False,
    "llm_temperature": 0.3,
    "memory_turns": 12,
    "persona_preset": "cute",       # cute / geek / tsundere / study / custom
    "custom_persona": "",
    "pet_name": "真白",
    # 技能与快捷
    "disabled_skills": [],
    "allow_shell_skill": True,
    "preferred_browser": "system",
    "custom_browser_path": "",
    "default_search_engine": "bing",
    "campus_ssid": "SNNU",
    "campus_portal_url": "http://202.117.144.205:8605/snnuportal/login.jsp",
    "campus_account": "",
    "campus_password": "",
    "campus_carrier": "unicom",
    "campus_auto_reconnect": True,
    "custom_apps": {},
    "extra_search_dirs": [],
    "global_hotkey": "Alt+Space",
}


class Config:
    def __init__(self, path):
        self.path = Path(path)
        self.data = copy.deepcopy(DEFAULTS)
        self.load()

    def load(self):
        if not self.path.exists():
            log.info("配置文件不存在，用默认值")
            return
        try:
            loaded = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                self.data.update(loaded)
        except Exception as exc:
            log_swallowed("config.load", exc)

    def save(self):
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(
                json.dumps(self.data, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        except Exception as exc:
            log_swallowed("config.save", exc)

    def get(self, key, default=None):
        if key in self.data:
            return self.data[key]
        if key in DEFAULTS:
            val = DEFAULTS[key]
            return copy.deepcopy(val) if isinstance(val, (dict, list)) else val
        return default

    def set(self, key, value):
        self.data[key] = value

    def update(self, mapping: dict):
        if isinstance(mapping, dict):
            self.data.update(mapping)
