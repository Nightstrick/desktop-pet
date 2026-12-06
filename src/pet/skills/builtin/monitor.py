import ctypes
import shutil
from ctypes import wintypes

from pet.skills.base import skill


class MEMORYSTATUSEX(ctypes.Structure):
    """对应 Windows 底层看内存大小用的 C 语言结构体。"""

    _fields_ = [
        ("dwLength", wintypes.DWORD),
        ("dwMemoryLoad", wintypes.DWORD),
        ("ullTotalPhys", ctypes.c_uint64),
        ("ullAvailPhys", ctypes.c_uint64),
        ("ullTotalPageFile", ctypes.c_uint64),
        ("ullAvailPageFile", ctypes.c_uint64),
        ("ullTotalVirtual", ctypes.c_uint64),
        ("ullAvailVirtual", ctypes.c_uint64),
        ("ullAvailExtendedVirtual", ctypes.c_uint64),
    ]


class SYSTEM_POWER_STATUS(ctypes.Structure):
    """对应 Windows 底层看电池电量用的 C 语言结构体。"""

    _fields_ = [
        ("ACLineStatus", ctypes.c_byte),
        ("BatteryFlag", ctypes.c_byte),
        ("BatteryLifePercent", ctypes.c_byte),
        ("SystemStatusFlag", ctypes.c_byte),
        ("BatteryLifeTime", wintypes.DWORD),
        ("BatteryFullLifeTime", wintypes.DWORD),
    ]


def _read_memory_info() -> str:
    mem = MEMORYSTATUSEX()
    mem.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
    ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(mem))
    gb = 1024 ** 3
    total_gb = mem.ullTotalPhys / gb
    used_gb = (mem.ullTotalPhys - mem.ullAvailPhys) / gb
    return f"内存已用 {mem.dwMemoryLoad}%（{used_gb:.1f}/{total_gb:.1f} GB）"


def _read_battery_info() -> str:
    power = SYSTEM_POWER_STATUS()
    if not ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(power)):
        return "电量未知"
    # BatteryFlag == 128 代表台式机没有电池
    if power.BatteryFlag == 128 or power.BatteryLifePercent == 255:
        return "正在接通电源（无电池）"
    plug = "充电中" if power.ACLineStatus == 1 else "使用电池"
    return f"电量 {power.BatteryLifePercent}%（{plug}）"


@skill(
    name="system_status",
    description="查看当前电脑的内存占用、电池电量和硬盘剩余空间",
    parameters={
        "type": "object",
        "properties": {
            "drive": {
                "type": "string",
                "description": "要检查的盘符，比如 C:\\ 或 D:\\，不填默认检查 C 盘",
            }
        },
    },
    category="系统",
)
def system_status(drive: str = "C:\\", ctx=None) -> str:
    """汇总电脑当前健康状态，用一句简短口语报给主人。"""
    mem_text = _read_memory_info()
    bat_text = _read_battery_info()

    target_drive = (drive or "C:\\").strip()
    if len(target_drive) == 1:
        target_drive = f"{target_drive}:\\"
    elif len(target_drive) == 2 and target_drive[1] == ":":
        target_drive = f"{target_drive}\\"

    try:
        usage = shutil.disk_usage(target_drive)
        free_gb = usage.free / (1024 ** 3)
        disk_text = f"{target_drive[0].upper()}盘还剩 {free_gb:.1f} GB"
    except OSError:
        disk_text = f"{target_drive} 盘读取失败"

    return f"电脑状态来啦：{mem_text}；{bat_text}；{disk_text}。"