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
    "ui_font": "wenkai",            # wenkai / marker / neoxihei / chillround
    "ui_font_scale": "normal",      # compact / normal / large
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
    # 语音合成（TTS 双后端：本地 GPT-SoVITS 流式 + 云端 Gemini / OpenAI 兼容 API）
    "tts_enabled": False,
    "tts_provider": "gpt_sovits",     # gpt_sovits / gemini / openai
    "tts_language": "zh",             # zh / ja / en（中 / 日 / 英三语切换）
    "tts_auto_translate": True,       # 切到日语/英语时自动将中文回复意译为目标语言朗读
    "tts_bilingual_text": True,       # 语音选日文/英文时，气泡与对话窗同时显示双语对照文字
    "tts_volume": 85,                 # 0 - 100
    "tts_speed": 1.0,                 # 0.7 - 1.5
    "tts_auto_speak_reply": True,     # 自动朗读真白的对话回复
    "tts_auto_speak_bubble": False,   # 状态切换被动气泡是否朗读
    "tts_auto_speak_reminder": True,  # 待办/日程提醒与计时结束自动朗读
    "tts_emotion_mapping": True,      # 按真白当前情绪/动作自动匹配参考语音
    "tts_emotion_style": "balanced",  # balanced(稳重自然) / expressive(丰富表现) / neutral_only(恒定温柔)
    "tts_cache_enabled": True,        # 短句本地 WAV 缓存（命中秒播）
    "tts_gsv_url": "http://127.0.0.1:9880",
    "tts_gsv_root": r"D:\GPT-SoVITS\GPT-SoVITS-v2pro-20261006nvidia50x0",
    "tts_gsv_gpt_weights": "GPT_weights_v5turbo/mashiro-e15.ckpt",
    "tts_gsv_sovits_weights": "SoVITS_weights_v5turbo/mashiro_e4_s3212_l32.pth",
    "tts_gsv_streaming_mode": 1,      # 1=高音质按句流式(~1.1s首包) / 2=块流式 / 0=非流式
    "tts_gsv_auto_start": False,      # 启动桌宠时是否自动后台拉起本地 GPT-SoVITS
    "tts_gsv_on_demand_wake": False,  # 默认仅打开语音键时拉起；开启后模型意外离线时说话会自动重拉
    "tts_gsv_idle_unload_minutes": 30,# 本地 GPT-SoVITS 空闲多少分钟后自动关闭语音并释放内存与显存（0=不关闭）
    "tts_gsv_mem_guard_percent": 95,  # 系统物理内存或提交内存持续超过该百分比时自动关闭语音与模型（0=关闭）
    "tts_gsv_ref_audio": "",          # 手动覆写参考音频（留空则使用情绪语音库）
    "tts_gsv_ref_text": "",
    "tts_gsv_ref_lang": "ja",
    "tts_gemini_api_key": "",
    "tts_gemini_model": "gemini-2.5-flash-preview-tts",
    "tts_gemini_voice": "Aoede",
    "tts_gemini_base_url": "https://generativelanguage.googleapis.com",
    "tts_openai_base_url": "",
    "tts_openai_api_key": "",
    "tts_openai_model": "tts-1",
    "tts_openai_voice": "nova",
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
