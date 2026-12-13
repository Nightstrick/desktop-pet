"""便签与待办技能 —— 记灵感、设提醒、列待办（支持正/倒序）、勾选完成，与设置面板实时同步。"""
from pet.services.notes_service import NotesService
from pet.skills.base import skill


def _get_notes_svc(ctx) -> NotesService:
    if isinstance(ctx, dict) and ctx.get("notes") is not None:
        return ctx["notes"]
    return NotesService()


@skill(
    name="add_note",
    description="记一条新的待办事项或备忘录便签（可选设置到点弹窗提醒时间）",
    parameters={
        "content": {
            "type": "string",
            "description": "便签或待办的具体内容，例如：明天交实验报告、买牛奶",
        },
        "kind": {
            "type": "string",
            "description": "类型：todo（待办）或 note（随手便签），默认 todo",
        },
        "remind_at": {
            "type": "string",
            "description": "可选提醒时间，例如 +30m、18:30、12-15 09:00 或留空",
        },
    },
    category="实用",
    emotion="happy",
)
def add_note(content: str, kind: str = "todo", remind_at: str = "", ctx=None) -> str:
    text = (content or "").strip()
    if not text:
        return "想让我帮你记什么呀？告诉我具体内容就行~"
    svc = _get_notes_svc(ctx)
    item = svc.add_note(text, kind=kind, remind_at=remind_at)
    tag = "待办" if item["kind"] == "todo" else "便签"
    if item.get("remind_at"):
        return f"记在小本本上啦！（{tag}：{item['content']}，将在 {item['remind_at']} 提醒你）"
    return f"记在小本本上啦！（{tag}：{item['content']}）"


@skill(
    name="list_notes",
    description="查看当前记住的待办事项和便签列表（支持最新优先或最早优先）",
    parameters={
        "include_done": {
            "type": "boolean",
            "description": "是否包含已经完成勾掉的记录，默认 false 只看未完成的",
        },
        "order": {
            "type": "string",
            "description": "排列顺序：desc（最新在前倒序）或 asc（最早在前正序），不填则跟随后台设置",
        },
    },
    category="实用",
    emotion="speaking",
)
def list_notes(include_done: bool = False, order: str = "", ctx=None) -> str:
    svc = _get_notes_svc(ctx)
    cfg = ctx.get("config") if isinstance(ctx, dict) else None
    default_desc = bool(cfg.get("notes_sort_desc", True)) if cfg and hasattr(cfg, "get") else True
    ord_low = (order or "").strip().lower()
    if ord_low in ("asc", "正序", "oldest"):
        desc = False
    elif ord_low in ("desc", "倒序", "newest"):
        desc = True
    else:
        desc = default_desc

    items = svc.list_notes(include_done=bool(include_done), descending=desc)
    if not items:
        return "小本本目前空空的哦~ 想记事情随时跟真白说「帮我记一下…」！"
    lines = [f"一共帮你记着 {len(items)} 条内容（{'最新在前' if desc else '最早在前'}）："]
    for idx, it in enumerate(items[:8], 1):
        mark = "✅" if it.get("done") else "⬜"
        rem = f" ⏰{it['remind_at']}" if it.get("remind_at") and not it.get("done") else ""
        lines.append(f"{idx}. {mark} {it['content']} ({it.get('created_at', '')}){rem}")
    if len(items) > 8:
        lines.append(f"…还有 {len(items) - 8} 条可以在【设置 → 便签与计时】里查看")
    return "\n".join(lines)


@skill(
    name="complete_note",
    description="把某条待办标记为已完成（可传列表序号如 1，或待办里的关键词）",
    parameters={
        "target": {
            "type": "string",
            "description": "待办序号（如 1）或包含的关键词（如 实验报告）",
        }
    },
    category="实用",
    emotion="smug",
)
def complete_note(target: str, ctx=None) -> str:
    svc = _get_notes_svc(ctx)
    item = svc.complete_note(target)
    if item is None:
        return f"没有找到和「{target}」匹配的待办哦，先让我列出待办确认一下编号吧~"
    return f"搞定！已帮你划掉待办：「{item['content']}」✅"
