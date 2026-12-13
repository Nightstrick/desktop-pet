import ctypes

from pet.skills.base import skill


MEDIA_KEY_MAP = {
    "mute": 0xAD,
    "volume_down": 0xAE,
    "volume_up": 0xAF,
    "next": 0xB0,
    "prev": 0xB1,
    "play_pause": 0xB3,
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
    user32 = ctypes.windll.user32
    for _ in range(times):
        user32.keybd_event(vk_code, 0, 0, 0)
        user32.keybd_event(vk_code, 0, KEYEVENTF_KEYUP, 0)


@skill(
    name="media_control",
    description="控制系统音量（增大/减小/静音）或控制音乐视频播放（暂停/播放/上一首/下一首）",
    parameters={
        "action": {
            "type": "string",
            "enum": ["mute", "volume_up", "volume_down", "play_pause", "next", "prev"],
            "description": "mute静音、volume_up增大音量、volume_down减小音量、play_pause播放暂停、next下一首、prev上一首",
        },
        "steps": {
            "type": "integer",
            "description": "音量调节幅度（按下几次，默认 3 格，最多 15 格）",
        },
    },
    category="娱乐",
    emotion="music",
)
def media_control(action: str = "play_pause", steps: int = 3, ctx=None) -> str:
    key_name = (action or "").strip().lower()
    if key_name not in MEDIA_KEY_MAP:
        return "我只支持：静音(mute)、增大音量(volume_up)、减小音量(volume_down)、播放暂停(play_pause)、下一首(next)、上一首(prev)哦。"

    repeat = 1
    if key_name in ("volume_up", "volume_down"):
        try:
            repeat = max(1, min(15, int(steps)))
        except (TypeError, ValueError):
            repeat = 3

    _press_virtual_key(MEDIA_KEY_MAP[key_name], repeat)
    return ACTION_TEXT[key_name]
