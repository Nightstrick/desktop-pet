import ctypes

from pet.skills.base import skill


# Windows 标准多媒体虚拟按键码（任何音乐软件、浏览器视频都能认）
MEDIA_KEY_MAP = {
    "mute": 0xAD,        # 静音 / 取消静音
    "volume_down": 0xAE, # 音量减小一格
    "volume_up": 0xAF,   # 音量增大一格
    "next": 0xB0,        # 下一首
    "prev": 0xB1,        # 上一首
    "play_pause": 0xB3,  # 播放 / 暂停
}

KEYEVENTF_KEYUP = 0x0002

ACTION_TEXT = {
    "mute": "帮你切换静音状态啦",
    "volume_down": "音量调小一点咯",
    "volume_up": "音量调大一点咯",
    "next": "切到下一首啦",
    "prev": "切回上一首啦",
    "play_pause": "已切换播放/暂停状态",
}


def _press_virtual_key(vk_code: int, times: int = 1):
    """模拟按下一枚系统按键再松开（times 控制连按几格，比如音量调大几格）。"""
    user32 = ctypes.windll.user32
    for _ in range(times):
        user32.keybd_event(vk_code, 0, 0, 0)               # 按下
        user32.keybd_event(vk_code, 0, KEYEVENTF_KEYUP, 0) # 松开


@skill(
    name="media_control",
    description="控制系统音量（增大/减小/静音）或控制音乐视频播放（暂停/播放/上一首/下一首）",
    parameters={
        "type": "object",
        "properties": {
            "action": {
                "type": "string",
                "enum": ["mute", "volume_up", "volume_down", "play_pause", "next", "prev"],
                "description": "具体动作：mute静音、volume_up增大音量、volume_down减小音量、play_pause播放暂停、next下一首、prev上一首",
            },
            "steps": {
                "type": "integer",
                "description": "音量调节幅度（按下几次，默认 3 格，最多 15 格）",
            },
        },
        "required": ["action"],
    },
    category="娱乐",
)
def media_control(action: str = "play_pause", steps: int = 3, ctx=None) -> str:
    """执行媒体按键控制。"""
    key_name = (action or "").strip().lower()
    if key_name not in MEDIA_KEY_MAP:
        return f"还不支持「{action}」这个控制动作哦，可以说静音、调大音量、暂停或下一首~"

    vk = MEDIA_KEY_MAP[key_name]
    repeat = 1
    if key_name in ("volume_up", "volume_down"):
        # 安全限幅：一次最多连按 15 格，防止 AI 抽风把音量一口气拉爆
        repeat = max(1, min(15, int(steps)))

    _press_virtual_key(vk, times=repeat)
    return ACTION_TEXT[key_name]