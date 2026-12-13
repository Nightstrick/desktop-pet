"""系统硬件监控技能 —— 直接通过标准库 ctypes 读 Windows CPU 占用率、内存、电量与磁盘空间。"""
import ctypes
from ctypes import wintypes
import shutil
import time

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


class FILETIME(ctypes.Structure):
    _fields_ = [("dwLowDateTime", wintypes.DWORD), ("dwHighDateTime", wintypes.DWORD)]


def _ft_to_int(ft: FILETIME) -> int:
    return (ft.dwHighDateTime << 32) | ft.dwLowDateTime


def _read_cpu_info() -> str:
    try:
        idle1, kern1, user1 = FILETIME(), FILETIME(), FILETIME()
        idle2, kern2, user2 = FILETIME(), FILETIME(), FILETIME()
        k32 = ctypes.windll.kernel32
        if not k32.GetSystemTimes(ctypes.byref(idle1), ctypes.byref(kern1), ctypes.byref(user1)):
            return ""
        time.sleep(0.15)
        if not k32.GetSystemTimes(ctypes.byref(idle2), ctypes.byref(kern2), ctypes.byref(user2)):
            return ""
        idle_delta = _ft_to_int(idle2) - _ft_to_int(idle1)
        total_delta = (_ft_to_int(kern2) - _ft_to_int(kern1)) + (_ft_to_int(user2) - _ft_to_int(user1))
        if total_delta <= 0:
            return ""
        usage = max(0.0, min(100.0, (1.0 - idle_delta / total_delta) * 100.0))
        return f"CPU 占用 {usage:.0f}%"
    except Exception:
        return ""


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
    if power.BatteryFlag == 128 or power.BatteryLifePercent == 255:
        return "正在接通电源（无电池）"
    plug = "充电中" if power.ACLineStatus == 1 else "使用电池"
    return f"电量 {power.BatteryLifePercent}%（{plug}）"


@skill(
    name="system_status",
    description="查看当前电脑的 CPU 占用、内存占用、电池电量和硬盘剩余空间",
    parameters={
        "drive": {
            "type": "string",
            "description": "要检查的盘符，比如 C:\\ 或 D:\\，不填默认检查 C 盘",
        },
    },
    category="系统",
    emotion="speaking",
)
def system_status(drive: str = "C:\\", ctx=None) -> str:
    cpu_text = _read_cpu_info()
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

    parts = [p for p in (cpu_text, mem_text, bat_text, disk_text) if p]
    return "电脑状态来啦：" + "；".join(parts) + "。"
