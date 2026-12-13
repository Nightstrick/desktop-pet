"""受控终端命令技能 —— 高危二级保护，必须经由 ConfirmBubble 或文字“确认”授权后才可执行。"""
import subprocess

from pet.skills.base import skill


@skill(
    name="run_command",
    description="在 PowerShell 中执行一条电脑命令并返回输出结果（高危操作，必须经过用户二次确认）",
    parameters={
        "command": {
            "type": "string",
            "description": "要执行的 PowerShell 命令文本",
        }
    },
    dangerous=True,
    category="极客",
    summarize_with_llm=True,
    emotion="coding",
)
def run_command(command: str, ctx=None) -> str:
    cmd = (command or "").strip()
    if not cmd:
        return "命令为空，取消执行~"

    cfg = ctx.get("config") if isinstance(ctx, dict) else None
    if cfg and hasattr(cfg, "get") and not bool(cfg.get("allow_shell_skill", True)):
        return "当前已在设置中心禁止执行终端命令，如需启用请前往【设置 → 技能与快捷】打开开关。"

    proc = subprocess.run(
        ["powershell", "-NoProfile", "-Command", cmd],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=20,
    )
    out = (proc.stdout or "").strip()
    err = (proc.stderr or "").strip()
    combined = out if out else err
    if len(combined) > 1500:
        combined = combined[:1500] + "\n…(输出过长已截断)"
    if proc.returncode == 0:
        return f"命令执行成功：\n{combined}" if combined else "命令已执行完毕（无控制台输出）。"
    return f"命令退出码 {proc.returncode}：\n{combined or '无错误详情'}"
