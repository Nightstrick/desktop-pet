"""共享常量 —— 改一处全生效。"""

# 动画
DEFAULT_FPS = 12
ANIM_IDLE = "idle"
ANIM_HAPPY = "happy"
ANIM_SLEEP = "sleep"

# 行为
IDLE_TO_SLEEP_SECONDS = 60      # 多久没操作就睡觉
HAPPY_DURATION_MS = 1000        # 开心状态持续多久

# 窗口
OPAQUE_ALPHA_THRESHOLD = 10     # 判定"点在角色上"的 alpha 阈值

# 配置文件
CONFIG_FILE_NAME = "pet_config.json"