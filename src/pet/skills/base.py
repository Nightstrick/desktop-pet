from dataclasses import dataclass, field
from typing import Callable, Any

from pet.core.logging import log, log_swallowed


# 全局唯一的技能注册表：技能唯一英文标识名 -> Skill 实例对象
REGISTRY: dict[str, "Skill"] = {}


@dataclass
class Skill:
    """技能元数据与执行体封装容器。"""
    name: str                                        # 技能唯一英文标识（如 "get_time"）
    description: str                                 # 中文功能描述（大模型据此理解用途）
    func: Callable[..., Any]                         # 实际被调用的底层 Python 函数
    parameters: dict = field(default_factory=dict)   # 标准 JSON Schema 参数定义
    dangerous: bool = False                          # 是否为高危操作（需要二次拦截确认）
    category: str = "杂项"                           # 技能分类（系统/计时/娱乐等）

    def schema(self) -> dict:
        """导出成标准的工具定义（完全对齐 Anthropic MCP 与 OpenAI Function Calling）。"""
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


def skill(name: str, description: str, parameters: dict = None, dangerous: bool = False, category: str = "杂项"):
    """三层装饰器工厂：把一个普通的 Python 函数无侵入地注册为桌面宠物技能。"""

    def decorator(fn: Callable):
        # 1. 构造 Skill 对象并写入全局单例注册表
        REGISTRY[name] = Skill(
            name=name,
            description=description,
            func=fn,
            parameters=parameters or {},
            dangerous=dangerous,
            category=category,
        )
        log.debug("技能已成功注册: %s (%s)", name, description)
        
        # 2. 关键点：原样返回函数对象本身，保持原函数的独立可调用性
        return fn

    return decorator


def _extract_properties(params: dict) -> dict:
    """兼容扁平参数字典和已包装的 JSON Schema（含 properties 键）。"""
    if isinstance(params, dict) and isinstance(params.get("properties"), dict):
        return params["properties"]
    return params or {}


def as_tool_schemas() -> list[dict]:
    """导出全部已注册技能的标准工具契约列表（供 MCP 或大模型 Function Call 使用）。"""
    return [s.schema() for s in REGISTRY.values()]


def skill_list_text() -> str:
    """生成给 LLM 提示词看的纯文本技能清单（人类与小模型友好格式）。"""
    lines = []
    for s in REGISTRY.values():
        props = _extract_properties(s.parameters)
        param_desc = ", ".join(
            f"{k}: {v.get('type', 'any') if isinstance(v, dict) else 'any'}"
            for k, v in props.items()
        )
        flag = " [高危操作]" if s.dangerous else ""
        lines.append(f"{s.name}({param_desc}) : {s.description}{flag}")
    return "\n".join(lines)

@dataclass
class SkillResult:
    """一次技能执行完后返回的"结果小票"。"""
    ok: bool                         # 这次执行成没成功（True 成功 / False 失败）
    message: str                     # 给用户看的回复文字（之后会弹进桌宠气泡里）
    skill: str = ""                  # 执行的是哪个技能名
    need_confirm: bool = False       # 如果因为太危险被门卫拦下来了，这里就会变成 True


def execute(name: str, args: dict = None, ctx: dict = None, confirmed: bool = False) -> SkillResult:
    """所有技能的"安全门卫"（不直接裸调函数，统一走这里防崩溃）。

    做 4 件事：
    1. 查无此人就温柔提醒，不崩溃。
    2. 危险操作（dangerous=True）没得到用户授权（confirmed=False）前，直接拦住不执行。
    3. 兼容 3B 小模型抽风把参数写成列表的情况（__positional__）。
    4. 把"参数传错"和"代码自身写错"分开抓异常，只记日志、绝不让桌宠闪退。
    """
    # 1. 去花名册查一下有没有这个技能
    s = REGISTRY.get(name)
    if s is None:
        log.warning("尝试调用未注册的技能: %s", name)
        return SkillResult(ok=False, message=f"桌宠还没有学会技能「{name}」哦", skill=name)

    # 2. 如果是危险操作且用户还没确认，先拦下来问用户
    if s.dangerous and not confirmed:
        log.info("技能「%s」属于危险操作，触发二次确认拦截", name)
        return SkillResult(
            ok=False,
            message=f"「{s.description}」是一项敏感系统操作，需要你的授权确认~",
            skill=name,
            need_confirm=True,
        )

    # 3. 整理 AI 传过来的参数（复制一份字典，防止改动原数据）
    args = dict(args or {})
    # 如果解析器遇到小模型乱传列表（比如 [300]），会塞进 __positional__ 这个特殊键里
    positional = args.pop("__positional__", None)

    # 4. 真正动手调用底层的技能函数
    try:
        if positional is not None:
            # 列表参数按顺序传进去：比如 func(300, ctx=ctx)
            out = s.func(*positional, ctx=ctx)
        else:
            # 字典参数按名字传进去：比如 func(seconds=300, ctx=ctx)
            out = s.func(**args, ctx=ctx)
    except (TypeError, ValueError) as exc:
        # 抓到"参数数量不对"或"把文字当数字传"这类传参问题
        log_swallowed(f"skill.execute.params_error({name})", exc)
        return SkillResult(ok=False, message=f"参数好像不太对呢：{exc}", skill=name)
    except Exception as exc:
        # 抓到技能函数自己内部的代码 Bug（记入日志，保住桌宠不闪退）
        log_swallowed(f"skill.execute.internal_bug({name})", exc)
        return SkillResult(ok=False, message=f"执行时出了点小状况：{exc}", skill=name)

    # 5. 执行成功，把函数返回的话打包成小票交出去
    return SkillResult(ok=True, message=str(out or "好啦，已经搞定！"), skill=name)