"""安全文件搜索技能 —— 只在用户的桌面和文档目录里找文件，绝不乱翻系统目录。"""
import os
from pathlib import Path

from pet.skills.base import skill


# 白名单安全区：只允许搜索这两个日常工作目录，绝不碰 C:\Windows 或系统敏感文件
SAFE_DIRS = {
    "desktop": Path.home() / "Desktop",
    "documents": Path.home() / "Documents",
}

MAX_RESULTS = 8
MAX_SCAN_ITEMS = 1500  # 每次最多扫 1500 个条目，防止深层目录卡死电脑


@skill(
    name="search_files",
    description="按文件名关键词，在桌面或我的文档里安全搜索文件（只读不改）",
    parameters={
        "type": "object",
        "properties": {
            "keyword": {
                "type": "string",
                "description": "文件名里包含的关键词，比如：报告、作业、resume",
            },
            "scope": {
                "type": "string",
                "description": "搜索范围：desktop（桌面）、documents（文档），不填默认两个都找",
            },
        },
        "required": ["keyword"],
    },
    category="文件",
)
def search_files(keyword: str, scope: str = "all", ctx=None) -> str:
    """在白名单目录下按文件名模糊查找，有严格的数量和扫描上限保护。"""
    kw = (keyword or "").strip().lower()
    if not kw:
        return "主人想找什么文件名呀？告诉我关键词我帮你翻一翻~"

    # 防路径穿越攻击：不允许关键词里夹带 .. 或斜杠试图跳出白名单
    if ".." in kw or "/" in kw or "\\" in kw:
        return "为了电脑安全，文件名关键词里不能包含路径符号哦。"

    scope_key = (scope or "all").strip().lower()
    if scope_key in SAFE_DIRS:
        roots = [SAFE_DIRS[scope_key]]
    else:
        roots = [SAFE_DIRS["desktop"], SAFE_DIRS["documents"]]

    hits: list[Path] = []
    scanned = 0

    for root in roots:
        if not root.exists():
            continue
        for current_dir, dir_names, file_names in os.walk(root):
            # 跳过隐藏文件夹（如 .git）和大型缓存目录，加快速度
            dir_names[:] = [d for d in dir_names if not d.startswith(".") and d != "node_modules"]
            for fname in file_names:
                scanned += 1
                if kw in fname.lower():
                    hits.append(Path(current_dir) / fname)
                    if len(hits) >= MAX_RESULTS:
                        break
                if scanned >= MAX_SCAN_ITEMS:
                    break
            if len(hits) >= MAX_RESULTS or scanned >= MAX_SCAN_ITEMS:
                break

    if not hits:
        return f"在桌面和文档里翻了 {scanned} 个文件，没找到名字带「{keyword}」的文件哦。"

    lines = [f"找到 {len(hits)} 个和「{keyword}」有关的文件："]
    for p in hits[:5]:
        lines.append(f"• {p.name}（{p.parent.name}）")
    if len(hits) > 5:
        lines.append(f"…还有 {len(hits) - 5} 个结果未展开")
    return "\n".join(lines)