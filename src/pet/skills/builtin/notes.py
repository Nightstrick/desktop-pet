"""日历日程、便签与待办技能 —— 记灵感、设单次/周期提醒、标签归类、列待办与删除，与设置面板实时同步。"""
from pet.services.notes_service import (
    NotesService,
    format_repeat_label,
    normalize_repeat,
    parse_natural_reminder,
)
from pet.skills.base import skill


def _get_notes_svc(ctx) -> NotesService:
    if isinstance(ctx, dict) and ctx.get("notes") is not None:
        return ctx["notes"]
    return NotesService()


@skill(
    name="add_note",
    description="记一条新的待办事项、日程提醒或随手便签（支持单次/每天/每周提醒与标签）",
    parameters={
        "content": {
            "type": "string",
            "description": "便签或日程的具体内容，例如：明天上午9点半交实验报告、买牛奶",
        },
        "kind": {
            "type": "string",
            "description": "类型：todo（待办）、note（随手便签）或 schedule（日程），默认 todo",
        },
        "remind_at": {
            "type": "string",
            "description": "可选提醒时间，例如 +30m、18:30、明天上午9点半、12-15 09:00 或留空",
        },
        "repeat": {
            "type": "string",
            "description": "重复周期：once / daily / weekdays / weekends / weekly / biweekly / monthly / yearly / every:N:d(h/w)",
        },
        "tag": {
            "type": "string",
            "description": "可选简短分类标签，例如 学习、工作、生活",
        },
    },
    category="实用",
    emotion="happy",
)
def add_note(
    content: str,
    kind: str = "todo",
    remind_at: str = "",
    repeat: str = "once",
    tag: str = "",
    ctx=None,
) -> str:
    text = (content or "").strip()
    if not text:
        return "想让我帮你记什么呀？告诉我具体内容就行~"

    rem_raw = (remind_at or "").strip()
    rep_val = (repeat or "once").strip().lower()
    kind_val = (kind or "todo").strip().lower()

    if not rem_raw:
        parsed = parse_natural_reminder(text)
        if parsed:
            text = parsed["content"] or text
            rem_raw = parsed["remind_at"]
            if rep_val == "once" and normalize_repeat(parsed.get("repeat", "once")) != "once":
                rep_val = parsed["repeat"]
            if kind_val == "todo":
                kind_val = "schedule"

    svc = _get_notes_svc(ctx)
    item = svc.add_note(text, kind=kind_val, remind_at=rem_raw, repeat=rep_val, tag=tag)
    tag_name = {"todo": "待办", "note": "便签", "schedule": "日程"}.get(item["kind"], "待办")
    norm_rep = normalize_repeat(item.get("repeat", "once"))
    rep_label = f"（{format_repeat_label(norm_rep)}）" if norm_rep != "once" else ""
    cat_label = f" #{item['tag']}" if item.get("tag") else ""
    if item.get("remind_at"):
        return f"记在小本本上啦！（{tag_name}{cat_label}：{item['content']}，将在 {item['remind_at']} 提醒你{rep_label}）"
    return f"记在小本本上啦！（{tag_name}{cat_label}：{item['content']}）"


@skill(
    name="list_notes",
    description="查看当前记住的日程、待办事项和便签列表（支持最新优先或最早优先、按类型筛选）",
    parameters={
        "include_done": {
            "type": "boolean",
            "description": "是否包含已经完成勾掉的记录，默认 false 只看未完成的",
        },
        "order": {
            "type": "string",
            "description": "排列顺序：desc（最新在前倒序）或 asc（最早在前正序），不填则跟随后台设置",
        },
        "kind": {
            "type": "string",
            "description": "可选按类型筛选：todo / note / schedule，留空查看全部",
        },
    },
    category="实用",
    emotion="speaking",
)
def list_notes(include_done: bool = False, order: str = "", kind: str = "", ctx=None) -> str:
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

    kind_f = (kind or "").strip().lower() or None
    items = svc.list_notes(include_done=bool(include_done), descending=desc, kind=kind_f)
    if not items:
        return "小本本目前空空的哦~ 想记事情随时跟真白说「帮我记一下…」！"
    lines = [f"一共帮你记着 {len(items)} 条内容（{'最新在前' if desc else '最早在前'}）："]
    for idx, it in enumerate(items[:8], 1):
        mark = "✅" if it.get("done") else ("📌" if it.get("pinned") else "⬜")
        kind_badge = {"schedule": "[日程]", "note": "[便签]"}.get(it.get("kind", "todo"), "")
        tag_str = f"#{it['tag']} " if it.get("tag") else ""
        norm_r = normalize_repeat(it.get("repeat", "once"))
        rep_str = f"·{format_repeat_label(norm_r)}" if norm_r != "once" else ""
        rem = f" ⏰{it['remind_at']}{rep_str}" if it.get("remind_at") and not it.get("done") else ""
        lines.append(f"{idx}. {mark} {kind_badge}{tag_str}{it['content']} ({it.get('created_at', '')}){rem}")
    if len(items) > 8:
        lines.append(f"…还有 {len(items) - 8} 条可以在【设置 → 日历与便签】里查看")
    return "\n".join(lines)


@skill(
    name="complete_note",
    description="把某条待办或日程标记为已完成（可传列表序号如 1，或待办里的关键词）",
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
    return f"搞定！已帮你划掉：「{item['content']}」✅"


@skill(
    name="delete_note",
    description="删除某条不再需要的待办、便签或日程（可传序号如 1，或内容关键词）",
    parameters={
        "target": {
            "type": "string",
            "description": "要删除的记录序号或包含的关键词",
        }
    },
    category="实用",
    emotion="speaking",
)
def delete_note(target: str, ctx=None) -> str:
    svc = _get_notes_svc(ctx)
    ok = svc.delete_note(target)
    if not ok:
        return f"没有找到和「{target}」匹配的记录哦~"
    return f"已帮你从小本本里移除「{target}」啦~"
