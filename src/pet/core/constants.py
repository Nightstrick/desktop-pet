"""共享常量 —— 改一处全生效。"""

# 动画与窗口默认参数
DEFAULT_FPS = 24
DEFAULT_BASE_SIZE = 360
ANIM_IDLE = "idle"
ANIM_HAPPY = "happy"
ANIM_SLEEP = "sleep"

# 行为节律默认参数
IDLE_TO_SLEEP_SECONDS = 180     # 多久没操作进入犯困 -> 深睡
HAPPY_DURATION_MS = 1000        # 兜底开心状态持续多久
OPAQUE_ALPHA_THRESHOLD = 10     # 判定 "点在角色上" 的 alpha 阈值

# 配置文件
CONFIG_FILE_NAME = "pet_config.json"
