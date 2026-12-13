"""安全文件与文件夹操作技能 —— 使用广度优先搜索（BFS），支持文件夹/文件匹配及点击跳转。"""
from collections import deque
import os
from pathlib import Path

from pet.skills.base import skill
from pet.ui.path_links import make_path_token


BASE_SAFE_DIRS = {
    "desktop": Path.home() / "Desktop",
    "documents": Path.home() / "Documents",
    "downloads": Path.home() / "Downloads",
}

MAX_RESULTS = 12
MAX_SCAN_ITEMS = 15000
MAX_DEPTH = 6
SKIP_DIRS = {
    "node_modules",
    "__pycache__",
    ".venv",
    "venv",
    ".git",
    "$recycle.bin",
    "system volume information",
}
READABLE_EXTS = {".txt", ".md", ".py", ".json", ".csv", ".log", ".ini", ".yaml", ".yml", ".toml"}


def _get_safe_roots(scope: str = "all", ctx=None) -> list[Path]:
    scope_key = (scope or "all").strip().lower()
    if scope_key in BASE_SAFE_DIRS:
        return [BASE_SAFE_DIRS[scope_key]]

    roots = [
        BASE_SAFE_DIRS["desktop"],
        BASE_SAFE_DIRS["documents"],
        BASE_SAFE_DIRS["downloads"],
    ]
    cfg = ctx.get("config") if isinstance(ctx, dict) else None
    extra = cfg.get("extra_search_dirs", []) if cfg and hasattr(cfg, "get") else []
    if isinstance(extra, list):
        for item in extra:
            p = Path(str(item)).expanduser()
            if p.exists() and p.is_dir():
                roots.append(p)
    return roots


def _is_within_roots(target: Path, roots: list[Path]) -> bool:
    try:
        resolved = target.resolve()
    except OSError:
        return False
    for root in roots:
        try:
            r_root = root.resolve()
            if resolved == r_root or resolved.is_relative_to(r_root):
                return True
        except OSError:
            continue
    return False


def _search_in_roots(
    kw: str,
    roots: list[Path],
    include_dirs: bool = True,
    include_files: bool = True,
) -> tuple[list[Path], int]:
    """广度优先搜索（BFS）：先浅层后深层扫描文件夹与文件，避免深目录耗尽预算。"""
    candidates: list[tuple[Path, int, bool]] = []
    scanned = 0
    low_kw = kw.lower()

    queue: deque[tuple[Path, int]] = deque()
    seen_roots: set[str] = set()
    for root in roots:
        try:
            resolved = root.resolve()
        except OSError:
            continue
        key = str(resolved).lower()
        if resolved.exists() and resolved.is_dir() and key not in seen_roots:
            seen_roots.add(key)
            queue.append((root, 0))

    stop_depth: int | None = None
    while queue:
        cur, depth = queue.popleft()
        if stop_depth is not None and depth > stop_depth:
            break
        try:
            with os.scandir(cur) as it:
                for entry in it:
                    name = entry.name
                    low_name = name.lower()
                    if name.startswith(".") or low_name in SKIP_DIRS:
                        continue
                    scanned += 1
                    try:
                        is_dir = entry.is_dir(follow_symlinks=False)
                    except OSError:
                        is_dir = False

                    entry_path = Path(entry.path)
                    if is_dir:
                        if include_dirs and low_kw in low_name:
                            candidates.append((entry_path, depth, True))
                        if depth < MAX_DEPTH:
                            queue.append((entry_path, depth + 1))
                    else:
                        if include_files and low_kw in low_name:
                            candidates.append((entry_path, depth, False))

                    if len(candidates) >= MAX_RESULTS * 2 and stop_depth is None:
                        stop_depth = depth
                    if len(candidates) >= MAX_RESULTS * 4 or scanned >= MAX_SCAN_ITEMS:
                        break
        except OSError:
            continue

        if len(candidates) >= MAX_RESULTS * 4 or scanned >= MAX_SCAN_ITEMS:
            break

    candidates.sort(
        key=lambda item: (
            0 if item[0].name.lower() == low_kw else (1 if item[0].name.lower().startswith(low_kw) else 2),
            0 if item[2] else 1,
            item[1],
            len(item[0].name),
        )
    )

    hits: list[Path] = []
    seen_hits: set[str] = set()
    for p, _, _ in candidates:
        k = str(p).lower()
        if k in seen_hits:
            continue
        seen_hits.add(k)
        hits.append(p)
        if len(hits) >= MAX_RESULTS:
            break
    return hits, scanned


@skill(
    name="search_files",
    description="按名称关键词，在桌面、我的文档、下载及授权目录里安全搜索文件或文件夹（只读不改）",
    parameters={
        "keyword": {
            "type": "string",
            "description": "文件名或文件夹名里包含的关键词，比如：java作业、报告、resume",
        },
        "scope": {
            "type": "string",
            "description": "搜索范围：desktop（桌面）、documents（文档）、downloads（下载），不填默认全部找",
        },
    },
    category="文件",
    emotion="curious",
)
def search_files(keyword: str, scope: str = "all", ctx=None) -> str:
    """在白名单目录下按名称模糊查找文件与文件夹（结果可点击跳转到资源管理器）。"""
    kw = (keyword or "").strip().lower()
    if not kw:
        return "主人想找什么文件或文件夹呀？告诉我关键词我帮你翻一翻~"

    if ".." in kw or "/" in kw or "\\" in kw:
        return "为了电脑安全，名称关键词里不能包含路径符号哦。"

    roots = _get_safe_roots(scope, ctx=ctx)
    hits, scanned = _search_in_roots(kw, roots, include_dirs=True, include_files=True)

    if not hits:
        return f"在白名单目录里翻了 {scanned} 个项目，没找到名字带「{keyword}」的文件或文件夹哦。"

    lines = [f"找到 {len(hits)} 个和「{keyword}」有关的项目（点击可直接跳转）："]
    for p in hits[:8]:
        tag = "[文件夹]" if p.is_dir() else "[文件]"
        label = f"{tag} {p.name}（{p.parent.name}）"
        lines.append(f"• {make_path_token(p, label)}")
    if len(hits) > 8:
        lines.append(f"…还有 {len(hits) - 8} 个结果未展开")
    return "\n".join(lines)


@skill(
    name="open_path",
    description="打开桌面、文档、下载等安全目录里的文件或文件夹（可传关键词自动定位打开）",
    parameters={
        "target": {
            "type": "string",
            "description": "要打开的文件夹（桌面/文档/下载），或文件名/文件夹关键词",
        }
    },
    category="文件",
    emotion="happy",
)
def open_path(target: str, ctx=None) -> str:
    raw = (target or "").strip()
    if not raw:
        return "主人想打开桌面、文档、下载，还是具体某个文件或文件夹呀？"

    dir_shortcuts = {
        "桌面": BASE_SAFE_DIRS["desktop"],
        "desktop": BASE_SAFE_DIRS["desktop"],
        "文档": BASE_SAFE_DIRS["documents"],
        "我的文档": BASE_SAFE_DIRS["documents"],
        "documents": BASE_SAFE_DIRS["documents"],
        "下载": BASE_SAFE_DIRS["downloads"],
        "下载目录": BASE_SAFE_DIRS["downloads"],
        "downloads": BASE_SAFE_DIRS["downloads"],
    }
    if raw.lower() in dir_shortcuts:
        folder = dir_shortcuts[raw.lower()]
        os.startfile(str(folder))
        return f"已为你打开「{make_path_token(folder, raw)}」目录~"

    roots = _get_safe_roots("all", ctx=ctx)
    candidate = Path(raw).expanduser()
    if candidate.is_absolute() and candidate.exists():
        if not _is_within_roots(candidate, roots):
            return "出于安全考虑，只能打开桌面、文档、下载及设置授权目录下的文件哦。"
        os.startfile(str(candidate))
        return f"已打开：{make_path_token(candidate, candidate.name)}"

    if ".." in raw:
        return "为了安全，路径里不能包含 .. 哦。"

    hits, _ = _search_in_roots(raw, roots, include_dirs=True, include_files=True)
    if not hits:
        return f"没在桌面、文档或下载目录找到和「{raw}」匹配的文件或文件夹。"

    best = hits[0]
    os.startfile(str(best))
    return f"已帮你打开：{make_path_token(best, best.name)}（位于 {best.parent.name}）"


@skill(
    name="read_file_preview",
    description="读取白名单目录内纯文本/代码/Markdown文件的内容片段（便于桌宠帮你阅读或总结）",
    parameters={
        "filename": {
            "type": "string",
            "description": "文件名或关键词（限桌面/文档/下载目录内的文本或代码文件）",
        },
        "max_chars": {
            "type": "integer",
            "description": "最多读取多少字符，默认 1800",
        },
    },
    category="文件",
    summarize_with_llm=True,
    emotion="read_book",
)
def read_file_preview(filename: str, max_chars: int = 1800, ctx=None) -> str:
    kw = (filename or "").strip()
    if not kw:
        return "请告诉我想要读取的文件名~"
    if ".." in kw:
        return "为了安全，文件名不能包含 .. 哦。"

    roots = _get_safe_roots("all", ctx=ctx)
    p = Path(kw).expanduser()
    if p.is_absolute() and p.is_file():
        if not _is_within_roots(p, roots):
            return "出于安全限制，只允许读取桌面、文档、下载及授权目录下的文本文件。"
        target_file = p
    else:
        hits, _ = _search_in_roots(kw, roots, include_dirs=False, include_files=True)
        text_hits = [h for h in hits if h.suffix.lower() in READABLE_EXTS]
        if not text_hits:
            if hits:
                return f"找到了 {hits[0].name}，但它不是纯文本/代码格式（目前支持 {', '.join(sorted(READABLE_EXTS))}）。"
            return f"没找到名字带「{kw}」的可读文本文件。"
        target_file = text_hits[0]

    if target_file.stat().st_size > 512 * 1024:
        return f"文件 {target_file.name} 超过 512KB，为避免卡顿请只挑小文本预览哦。"

    limit = max(200, min(4000, int(max_chars or 1800)))
    for enc in ("utf-8", "gbk", "utf-8-sig"):
        try:
            content = target_file.read_text(encoding=enc)
            snippet = content[:limit]
            more = "\n…(内容已截断)" if len(content) > limit else ""
            return f"【文件 {target_file.name} 内容预览】\n{snippet}{more}"
        except UnicodeDecodeError:
            continue
    return f"文件 {target_file.name} 无法按文本编码读取。"
