"""技能系统基座 —— Skill 元数据容器、@skill 装饰器注册表、Schema 导出与安全执行门卫。"""
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

from pet.core.logging import log, log_swallowed


# 全局唯一的技能注册表：技能英文标识名 -> Skill 实例
REGISTRY: dict[str, "Skill"] = {}


@dataclass
class Skill:
    """技能元数据与执行体封装容器。"""

    name: str
    description: str
    func: Callable[..., Any]
    parameters: dict = field(default_factory=dict)
    dangerous: bool = False
    category: str = "杂项"
    summarize_with_llm: bool = False
    emotion: str = ""

    def schema(self) -> dict:
        """导出为标准工具契约（兼容 Anthropic MCP 与 OpenAI Function Calling）。"""
        props = _extract_properties(self.parameters)
        if isinstance(self.parameters, dict) and isinstance(self.parameters.get("properties"), dict):
            required = self.parameters.get("required", list(props.keys()))
        else:
            required = list(props.keys())
        return {
            "name": self.name,
            "description": self.description,
            "inputSchema": {
                "type": "object",
                "properties": props,
                "required": required,
            },
        }


def skill(
    name: str,
    description: str,
    parameters: dict = None,
    dangerous: bool = False,
    category: str = "杂项",
    summarize_with_llm: bool = False,
    emotion: str = "",
):
    """带参数装饰器：把普通 Python 函数无侵入地登记进全局技能花名册。"""

    def decorator(fn: Callable):
        REGISTRY[name] = Skill(
            name=name,
            description=description,
            func=fn,
            parameters=parameters or {},
            dangerous=dangerous,
            category=category,
            summarize_with_llm=summarize_with_llm,
            emotion=emotion,
        )
        log.debug("技能已注册: %s (%s)", name, description)
        return fn

    return decorator


def _extract_properties(params: dict) -> dict:
    """兼容扁平参数字典和已包装的 JSON Schema。"""
    if isinstance(params, dict) and isinstance(params.get("properties"), dict):
        return params["properties"]
    return params or {}


def is_skill_enabled(s: Skill, config=None) -> bool:
    """检查技能是否在当前配置中启用。"""
    if config is None or not hasattr(config, "get"):
        return True
    disabled = config.get("disabled_skills", []) or []
    if s.name in disabled:
        return False
    if s.name == "run_command" and not bool(config.get("allow_shell_skill", True)):
        return False
    return True


def as_tool_schemas(config=None) -> list[dict]:
    """导出全部已启用技能的标准工具契约列表。"""
    return [s.schema() for s in REGISTRY.values() if is_skill_enabled(s, config)]


def skill_list_text(config=None) -> str:
    """生成给 LLM 提示词看的纯文本技能清单。"""
    lines = []
    for s in REGISTRY.values():
        if not is_skill_enabled(s, config):
            continue
        props = _extract_properties(s.parameters)
        param_desc = ", ".join(
            f"{k}: {v.get('type', 'any') if isinstance(v, dict) else 'any'}"
            for k, v in props.items()
        )
        flag = " [高危需确认]" if s.dangerous else ""
        lines.append(f"{s.name}({param_desc}) : {s.description}{flag}")
    return "\n".join(lines)


@dataclass
class SkillResult:
    """一次技能执行完后返回的结果回执。"""

    ok: bool
    message: str
    skill: str = ""
    need_confirm: bool = False
    emotion: str = ""
    args: dict = field(default_factory=dict)


def execute(name: str, args: dict = None, ctx: dict = None, confirmed: bool = False) -> SkillResult:
    """所有技能的统一安全门卫：查表、禁用检查、高危确认、参数整理与异常隔离。"""
    s = REGISTRY.get(name)
    if s is None:
        log.warning("尝试调用未注册的技能: %s", name)
        return SkillResult(ok=False, message=f"桌宠还没有学会技能「{name}」哦", skill=name, emotion="sad")

    cfg = ctx.get("config") if isinstance(ctx, dict) else None
    if not is_skill_enabled(s, cfg):
        return SkillResult(
            ok=False,
            message=f"技能「{s.description}」已在设置中关闭啦，需要的话可以在设置中心打开~",
            skill=name,
            emotion="shy",
        )

    raw_args = dict(args or {})
    if s.dangerous and not confirmed:
        log.info("技能「%s」属于危险操作，触发二次确认拦截", name)
        return SkillResult(
            ok=False,
            message=f"「{s.description}」是一项敏感系统操作，需要你的授权确认~",
            skill=name,
            need_confirm=True,
            emotion="surprised",
            args=raw_args,
        )

    positional = raw_args.pop("__positional__", None)
    try:
        if positional is not None:
            out = s.func(*positional, ctx=ctx)
        else:
            out = s.func(**raw_args, ctx=ctx)
    except (TypeError, ValueError) as exc:
        log_swallowed(f"skill.execute.params_error({name})", exc)
        return SkillResult(ok=False, message=f"参数好像不太对呢：{exc}", skill=name, emotion="sad")
    except Exception as exc:
        log_swallowed(f"skill.execute.internal_bug({name})", exc)
        return SkillResult(ok=False, message=f"执行时出了点小状况：{exc}", skill=name, emotion="sad")

    return SkillResult(
        ok=True,
        message=str(out or "好啦，已经搞定！"),
        skill=name,
        emotion=s.emotion or "happy",
        args=dict(args or {}),
    )
