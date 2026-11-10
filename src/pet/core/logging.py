import logging

log = logging.getLogger("pet") #领养专职记录员，发‘pet’工牌（打印的日志会盖上pet印章）


def setup_logging(level=logging.INFO):
    """配置一次，全程可用。"""
    if log.handlers:          # 配置过就跳过，防止重复添加 handler（否则日志会打印多次）
        return
    handler = logging.StreamHandler() #负责把日志派发打印到你的控制台黑框屏幕上（标准输出流）
    handler.setFormatter(logging.Formatter( #Formatter 日记排版模具
        "[%(asctime)s] %(levelname)s %(name)s: %(message)s", #发生时间，严重等级，工牌名字，实际说的话
        datefmt="%H:%M:%S", #时间格式
    ))
    log.addHandler(handler)
    log.setLevel(level) #默认warning，不设置就只能记录waring及以上的日志


def log_swallowed(where: str, exc: Exception):
    """记录被吞掉的异常 —— 不影响流程，但要留痕。""" #比如说用 try和expect 打出日志，但不中断程序 
    log.warning("[已忽略] %s: %s: %s", where, type(exc).__name__, exc) #哪个模块，所属类型具体的类型名，今天信息