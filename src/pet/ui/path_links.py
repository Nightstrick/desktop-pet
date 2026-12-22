"""可点击本地路径链接工具 —— 负责路径令牌编解码、富文本渲染与 Windows 资源管理器跳转。"""
import html
import os
from pathlib import Path
import re
import subprocess
from urllib.parse import quote, unquote

from pet.core.logging import log_swallowed

_TOKEN_RE = re.compile(r"\[\[petpath:([^|\]]+)\|(.+?)\]\]")
_RAW_WIN_PATH_RE = re.compile(r"[A-Za-z]:\\[^\s<>\"'()（）\[\]《》，。！？、；;]+")


def make_path_token(path: Path | str, label: str) -> str:
    """将本地绝对路径与展示标题编码为路径令牌。"""
    return f"[[petpath:{Path(path)}|{label}]]"


def strip_path_links(text: str) -> str:
    """将路径令牌还原为纯文本路径描述（用于剪贴板复制与纯文本展示）。"""
    if not text:
        return ""
    return _TOKEN_RE.sub(lambda m: f"{m.group(2)} ({m.group(1)})", text)


def _format_anchor(path_str: str, label: str, accent_color: str) -> str:
    href = f"petpath://{quote(str(path_str), safe='')}"
    return (
        f'<a href="{href}" style="color:{accent_color}; text-decoration:underline;">'
        f"{html.escape(label)}</a>"
    )


def _linkify_raw_paths(segment: str, accent_color: str) -> str:
    parts: list[str] = []
    last_idx = 0
    for m in _RAW_WIN_PATH_RE.finditer(segment):
        raw = m.group(0).rstrip(".:：")
        end_pos = m.start() + len(raw)
        if m.start() > last_idx:
            parts.append(html.escape(segment[last_idx:m.start()]))
        try:
            exists = Path(raw).exists()
        except OSError:
            exists = False
        if exists:
            parts.append(_format_anchor(raw, raw, accent_color))
        else:
            parts.append(html.escape(raw))
        last_idx = end_pos
    if last_idx < len(segment):
        parts.append(html.escape(segment[last_idx:]))
    return "".join(parts)


def render_rich_html(text: str, accent_color: str, text_color: str = "") -> str:
    """将含路径令牌或真实本地路径的文本渲染为 Qt RichText HTML。"""
    if not text:
        return ""
    out: list[str] = []
    last_idx = 0
    for m in _TOKEN_RE.finditer(text):
        if m.start() > last_idx:
            out.append(_linkify_raw_paths(text[last_idx:m.start()], accent_color))
        out.append(_format_anchor(m.group(1), m.group(2), accent_color))
        last_idx = m.end()
    if last_idx < len(text):
        out.append(_linkify_raw_paths(text[last_idx:], accent_color))

    body = "".join(out).replace("\n", "<br/>")
    if text_color:
        return f'<span style="color:{text_color};">{body}</span>'
    return body


def format_bilingual_plain(text: str, spoken_text: str = "", zh_text: str = "") -> str:
    """将普通或双语消息整理为干净纯文本（供复制剪贴板使用）。"""
    sp = strip_path_links(str(spoken_text or "").strip())
    zh = strip_path_links(str(zh_text or "").strip())
    if sp and zh and sp != zh:
        return f"{sp}\n{zh}"
    return strip_path_links(str(text or "").strip())


def render_bilingual_html(
    text: str,
    accent_color: str,
    text_color: str = "",
    *,
    muted_color: str = "#64748B",
    spoken_text: str = "",
    spoken_lang: str = "",
    zh_text: str = "",
) -> str:
    """将单语或双语对照消息渲染为清晰美观的 Qt RichText HTML（保留全部可点击路径链接）。"""
    sp = str(spoken_text or "").strip()
    zh = str(zh_text or "").strip()
    if sp and zh and sp != zh:
        badge = {"ja": "日本語", "en": "EN"}.get(str(spoken_lang or "").strip().lower(), "双语")
        sp_html = render_rich_html(sp, accent_color, text_color)
        zh_html = render_rich_html(zh, accent_color, muted_color or text_color)
        return (
            f'<div><span style="color:{accent_color}; font-weight:bold; font-size:8.5pt;">[{html.escape(badge)}]</span> '
            f'{sp_html}</div>'
            f'<div style="margin-top:5px;"><span style="color:{muted_color}; font-size:8.2pt;">[中]</span> '
            f'{zh_html}</div>'
        )
    return render_rich_html(text, accent_color, text_color)


def open_path_in_explorer(url_or_path: str) -> bool:
    """在 Windows 资源管理器中打开文件夹，或打开所在目录并选中目标文件。"""
    raw = str(url_or_path or "").strip()
    if not raw:
        return False
    if raw.lower().startswith("petpath://"):
        raw = unquote(raw[len("petpath://") :])
    elif raw.lower().startswith("file:///"):
        raw = unquote(raw[len("file:///") :]).lstrip("/")

    try:
        p = Path(raw)
        if not p.exists():
            return False
        if p.is_dir():
            os.startfile(str(p))
        else:
            subprocess.Popen(["explorer", "/select,", str(p)])
        return True
    except Exception as exc:
        log_swallowed("path_links.open_explorer", exc)
        return False
