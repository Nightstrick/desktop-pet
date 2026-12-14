"""网络与校园网认证技能 —— 一键连接 SNNU Wi-Fi 并自动完成 Portal 登录（离线可用）。"""
from pet.services.campus_net import connect_campus_network
from pet.skills.base import skill


@skill(
    name="connect_campus_wifi",
    description="连接 SNNU 校园网并自动完成网页 Portal 账号认证（电脑合盖唤醒掉线或断网时无需大模型离线也能用）",
    parameters={},
    category="网络",
    emotion="happy",
)
def connect_campus_wifi(ctx=None) -> str:
    """连接校园网 SSID 并自动提交 Portal 登录。"""
    cfg = ctx.get("config") if isinstance(ctx, dict) else None
    _, msg, _ = connect_campus_network(cfg)
    return msg
