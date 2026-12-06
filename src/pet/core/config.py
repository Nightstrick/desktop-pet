"""配置 —— 记住窗口位置等，退出后再打开还在原地。"""
import json
from pathlib import Path

from pet.core.logging import log, log_swallowed

# 所有配置项的默认值 —— 配置文件里缺哪项就用这里的
DEFAULTS = {
    "x": None,          # 窗口位置，None = 第一次运行，用默认（屏幕左上）
    "y": None,
    "fps": 12,
    "llm_provider": "ollama",
    "llm_model": "qwen2.5:3b",
    "ollama_host": "http://127.0.0.1:11434",
    "llm_base_url": "",
    "llm_api_key": "",
    "llm_think": False,
}

class Config:
    def __init__(self, path):
        self.path = Path(path)
        self.data = dict(DEFAULTS)
        self.load()

    def load(self):
        # 安检 1：首次运行，文件根本不存在
        if not self.path.exists():
            log.info("配置文件不存在，用默认值")
            return  # 平安落地，不报 FileNotFoundError
        try:
            # 安检 2：用户手欠改坏了格式（比如漏打花括号）
            loaded = json.loads(self.path.read_text(encoding="utf-8"))
            
            # 安检 3：文件虽然是合法 JSON，但用户写成了列表 [1, 2, 3]
            if isinstance(loaded, dict):
                self.data.update(loaded)    # ✅ 只有正规字典，才增量合并进数据
            
        except Exception as exc:
            # 发生任何意外（格式错、编码错），吞掉异常并记日志，继续用默认值跑！
            log_swallowed("config.load", exc)

    def save(self):
        try:
            #自动递归创建上层文件夹
            self.path.parent.mkdir(parents=True, exist_ok=True)
            
            # 格式化写入文件
            self.path.write_text(
                json.dumps(self.data, ensure_ascii=False, indent=2),      #indent：排版缩进
                encoding="utf-8",
            )
        except Exception as exc:
            log_swallowed("config.save", exc)  # 磁盘满了或者没写入权限也不闪退
    def get(self, key, default=None):
        return self.data.get(key, DEFAULTS.get(key, default))

    def set(self, key, value):
        self.data[key] = value