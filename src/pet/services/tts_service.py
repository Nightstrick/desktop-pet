"""真白双后端流式语音合成服务（TTSService）。

特性：
- 零额外依赖：使用 Windows 原生 winmm.dll (waveOut) 实时流式推送 PCM 音频，支持 0-100% 独立音量与 <10ms 秒打断。
- 三大后端无缝切换：
  1. 本地 GPT-SoVITS (`api_v2.py` 流式 + 自动管理 v5turbo 服务启停与权重切换，首包 ~1.1s，真白专属原声)
  2. 云端 Gemini Flash TTS（支持 Google AI Pro 赠送额度 / AI Studio Key，带情绪风格提示词）
  3. 通用 OpenAI 兼容 TTS API（`/audio/speech`，兼容 OpenAI / 硅基流动 / Fish Audio / Edge-TTS 代理等）
- 情绪语音库：基于 `assets/voice_refs/manifest.json` 8 种实听精选情绪参考语音，自动随真白状态/台词语气切换。
- 短句本地 WAV 缓存：常用问候、提醒与确认语命中缓存 <20ms 秒播，零重复计算。
"""
from __future__ import annotations

import array
import base64
import ctypes
import ctypes.wintypes as wt
import hashlib
import json
import os
import queue
import re
import socket
import struct
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import wave
from pathlib import Path
from typing import Callable, Iterator, Optional

from pet.core.event_bus import EVENT_TTS_STATE, bus
from pet.core.logging import log, log_swallowed
from pet.paths import TTS_CACHE_DIR, VOICE_REFS


# ---------------------------------------------------------------------------
# 1. 文本清洗、口语读法规范化、智能分句与情绪精准判定
# ---------------------------------------------------------------------------
_RE_EMO_TAG = re.compile(r"^\s*[\[\【]\s*emo\s*[:：]\s*([a-zA-Z_]+)\s*[\]\】]\s*", re.IGNORECASE)
_RE_PETPATH_LABELED = re.compile(r"\[\[petpath:([^|\]]+)\|([^\]]+)\]\]")
_RE_PETPATH = re.compile(r"\[\[petpath:([^\]]+)\]\]")
_RE_CODEBLOCK = re.compile(r"```[\s\S]*?```")
_RE_MD_LINK = re.compile(r"\[([^\]]+)\]\([^)]+\)")
_RE_URL = re.compile(r"https?://\S+", re.IGNORECASE)
_RE_BOLD_MD = re.compile(r"\*\*([^*\n]+)\*\*")
# 单星号包裹的简短舞台动作注释（如 *叹气* / *眨眼* / *sigh*），直接剔除避免被读出
_RE_STAGE_STAR = re.compile(r"\*(?!\s)([^*\n]{1,16}?)(?<!\s)\*")
# 括号内的动作/语气注释（如（叹气）/(轻笑)/(sigh)），直接剔除避免口播“叹气”二字
_RE_STAGE_PAREN = re.compile(
    r"[（(]\s*(?:叹气|轻叹|叹了口气|轻笑|微笑|偷笑|笑|噗嗤|小声|嘀咕|眨眼|歪头|脸红|害羞|揉眼睛|打哈欠|伸懒腰|思考中?|托腮|鼓腮|撇嘴|捂脸|挥手|点头|摇头|拍手|抱臂|sighs?|laughs?|giggles?|smiles?|whispers?|blushes?|yawns?|nods?)\s*[）)]",
    re.IGNORECASE,
)
_RE_INLINE_MD = re.compile(r"[`*_#>]+")
_RE_MULTISPACE = re.compile(r"\s+")
# 仅保留中/日/英、数字与常规口语标点，过滤会干扰 G2P 的 Emoji 与生僻符号
_RE_SPEAKABLE = re.compile(
    r"[^\u4e00-\u9fff\u3040-\u30ff\u3400-\u4dbfA-Za-z0-9，。！？；：、…—\-,.!?;:()'\"“”‘’（）《》～~%％\s]"
)

MAX_TTS_CHARS = 600

# 英文缩写字母朗读映射（避免 g2p_en 把纯辅音缩写胡乱拼读成怪词或吞音）
_ZH_ACRONYM_SPACED: dict[str, str] = {
    "CPU": "C P U",
    "GPU": "G P U",
    "RAM": "内存",
    "SSD": "S S D",
    "USB": "U S B",
    "PDF": "P D F",
    "URL": "U R L",
    "API": "A P I",
    "TTS": "T T S",
    "LLM": "L L M",
    "SNNU": "S N N U",
    "WPS": "W P S",
    "QQ": "Q Q",
    "CMD": "C M D",
    "SQL": "S Q L",
    "HTML": "H T M L",
    "CSS": "C S S",
    "JSON": "J S O N",
    "IDE": "I D E",
    "AI": "A I",
    "UI": "U I",
    "OS": "O S",
    "IP": "I P",
    "PC": "P C",
    "GB": "G",
    "MB": "兆",
    "KB": "K",
}
_RE_ZH_ACRONYM = re.compile(
    r"(?<![A-Za-z])(" + "|".join(sorted(_ZH_ACRONYM_SPACED.keys(), key=len, reverse=True)) + r")(?![A-Za-z])"
)

TTS_EMOTION_STYLES: list[tuple[str, str]] = [
    ("稳重自然 (推荐)", "balanced"),
    ("丰富戏剧", "expressive"),
    ("恒定温柔", "neutral_only"),
]

TTS_GSV_IDLE_OPTIONS: list[tuple[str, int]] = [
    ("不关闭", 0),
    ("15 分钟", 15),
    ("30 分钟 (推荐)", 30),
    ("60 分钟", 60),
    ("120 分钟", 120),
]

TTS_GSV_MEM_GUARD_OPTIONS: list[tuple[str, int]] = [
    ("关闭", 0),
    ("88%", 88),
    ("92%", 92),
    ("95% (推荐)", 95),
    ("97%", 97),
]

# 高稳定核心情绪 vs 强戏剧表现情绪（长段解释或工具回执应避开强戏剧参考音）
_DRAMATIC_EMOTIONS = {"angry", "sad", "sleepy", "shy"}
_SOFTEN_EMOTION_MAP = {
    "angry": "neutral",
    "sad": "tender",
    "sleepy": "tender",
    "shy": "happy",
}

TTS_LANGUAGES: list[tuple[str, str]] = [
    ("中文", "zh"),
    ("日本語", "ja"),
    ("English", "en"),
]

TTS_LANG_BADGES: dict[str, str] = {
    "zh": "中",
    "ja": "日",
    "en": "EN",
}

SAMPLE_SENTENCES: dict[str, str] = {
    "zh": "主人好呀，我是真白，以后我会一直用声音陪在你身边的。",
    "ja": "ご主人様、こんにちは。私、真白だよ。これからもずっとそばでお話しするね。",
    "en": "Hello master, I am Mashiro. I will stay right here on your desktop and keep you company.",
}

GEMINI_VOICES: list[tuple[str, str]] = [
    ("Aoede", "Aoede（柔和自然女声）"),
    ("Leda", "Leda（清甜年轻女声）"),
    ("Kore", "Kore（沉稳清晰女声）"),
    ("Zephyr", "Zephyr（明亮轻快女声）"),
    ("Callirrhoe", "Callirrhoe（温暖亲切女声）"),
    ("Puck", "Puck（活泼中性音色）"),
]

GEMINI_EMOTION_DESC: dict[str, str] = {
    "neutral": "温柔自然的二次元少女语气",
    "happy": "开心雀跃、带笑意的少女语气",
    "shy": "略微害羞腼腆、软糯轻柔的少女语气",
    "angry": "鼓腮嗔怪、可爱小生气的少女语气",
    "sad": "委屈低落、轻声安慰或道歉的少女语气",
    "curious": "好奇惊喜、语调上扬的少女语气",
    "sleepy": "困倦慵懒、轻柔舒缓的晚安少女语气",
    "tender": "温柔关切、贴心提醒的少女语气",
}

# 兼容旧引用
GEMINI_EMOTION_PROMPTS: dict[str, str] = {
    k: f"请用{v}朗读：" for k, v in GEMINI_EMOTION_DESC.items()
}

# 无在线大模型时的常用桌宠短语离线兜底译文（保证切日语/英语离线也能自然开口）
_OFFLINE_PHRASE_TRANS: list[tuple[str, str, str]] = [
    (r"上班陪伴主人|陪伴主人", "はーい、真白だよ。今日もご主人様のそばにいるね。", "Hi master, Mashiro is here to keep you company today!"),
    (r"倒计时结束|闹钟提醒", "ご主人様、タイマーの時間だよ。お疲れ様！", "Master, your timer is up! Good job!"),
    (r"待办提醒|到点提醒", "ご主人様、予定の時間だよ。忘れないでね。", "Master, it is time for your scheduled reminder."),
    (r"已经在桌面上陪着", "真白はもうここでご主人様を待ってるよ。", "Mashiro is already right here on your desktop!"),
    (r"开启语音播报|语音播报已开启", "音声モードをオンにしたよ。いっぱいお話ししようね。", "Voice mode is on! Let's chat together."),
]


def normalize_tts_language(lang: str) -> str:
    s = str(lang or "zh").strip().lower()
    if s in ("ja", "jp", "japanese", "日语", "日本語", "日"):
        return "ja"
    if s in ("en", "eng", "english", "英语", "英文", "英"):
        return "en"
    return "zh"


def detect_text_language(text: str) -> str:
    """快速判断文本主体语言：含平/片假名判为 ja，含汉字判为 zh，否则英文字母判为 en。"""
    s = str(text or "")
    if re.search(r"[\u3040-\u30ff]", s):
        return "ja"
    cjk = len(re.findall(r"[\u4e00-\u9fff]", s))
    latin = len(re.findall(r"[A-Za-z]", s))
    if cjk > 0:
        return "zh"
    if latin > 0:
        return "en"
    return "zh"

# 否定语境掩码：避免“别生气 / 别难过 / 不会出错”等安慰或否定表达反向误触发悲伤/生气参考音
_RE_NEGATED_EMOTION = re.compile(
    r"(?:别|不要|不用|不必|不会|没必要|不用觉得|可别|千万别|不太|并不|不是|没有|不再|绝不|don't|do not|never|not|心配しない|泣かない|怒らない)\s*.{0,5}?"
    r"(?:生气|讨厌|难过|委屈|伤心|抱歉|对不起|失败|出错|哭|坏蛋|不理你|angry|sad|sorry|upset|fail|error)",
    re.IGNORECASE,
)

_TEXT_EMOTION_RULES: list[tuple[str, str]] = [
    ("tender", r"别难过|别生气|别担心|没关系|没事的|提醒|到时间啦|倒计时结束|番茄钟|记得|注意休息|休息一下|辛苦啦|陪着你|加油哦|别太累|大丈夫|お疲れ様|心配しない|take care|don't worry"),
    ("angry", r"(?:^|[，。！？\s])哼[！!~～]|气死我|真的生气|好讨厌|大坏蛋|不理你啦|太过分|欺负真白|ひどいよ|嘘つき"),
    ("shy", r"害羞|脸红|讨厌啦|夸我|夸真白|怪不好意思|笨蛋主人|羞死|恥ずかしい|照れちゃう|blush"),
    ("sad", r"对不起|抱歉|委屈|好难过|呜呜|没找到|失败了|打不开|出错了|可惜了|ごめん|申し訳|すみません|i'm sorry|apologize"),
    ("sleepy", r"好困|困死了|困了|晚安|打哈欠|睡着了|早点睡|去睡觉|揉眼睛|おやすみ|眠い|good night|sleepy"),
    ("happy", r"好耶|太棒|开心|搞定|已经帮你|打开啦|成功|哈哈|嘿嘿|嘻嘻|欢迎回来|やった|嬉しい|楽しみ|awesome|hooray"),
    ("curious", r"咦|诶[？?]|真的吗|好神奇|居然|猜猜看|すごいね|本当[？?]"),
]


def _normalize_spoken_units(s: str, lang: str) -> str:
    """将日期、时间、百分比、温度、单位与缩写规整为 TTS 友好口语形式，降低错读率。"""
    lg = normalize_tts_language(lang) if lang else detect_text_language(s)
    if lg == "zh":
        s = re.sub(r"\b(\d{4})[-/](\d{1,2})[-/](\d{1,2})\b", r"\1年\2月\3日", s)
        s = re.sub(
            r"\b(\d{1,2}):(\d{2})\b",
            lambda m: f"{int(m.group(1))}点整" if m.group(2) == "00" else f"{int(m.group(1))}点{int(m.group(2))}分",
            s,
        )
        s = re.sub(
            r"(\d+(?:\.\d+)?)\s*[%％]",
            lambda m: "百分之" + m.group(1).replace(".", "点"),
            s,
        )
        s = re.sub(
            r"(\d+(?:\.\d+)?)\s*(?:℃|°C)",
            lambda m: m.group(1).replace(".", "点") + "摄氏度",
            s,
            flags=re.IGNORECASE,
        )
        s = re.sub(
            r"(\d+(?:\.\d+)?)\s*[x×](?![A-Za-z])",
            lambda m: m.group(1).replace(".", "点") + "倍",
            s,
            flags=re.IGNORECASE,
        )
        s = re.sub(r"(?i)\bWi-?Fi\b", "WiFi", s)
        s = re.sub(r"(?i)\bVS\s*Code\b", "V S Code", s)
        s = _RE_ZH_ACRONYM.sub(lambda m: _ZH_ACRONYM_SPACED.get(m.group(1), m.group(1)), s)
        # 省略号/破折号/波浪号在 GPT-SoVITS 中极易触发叹气、拉长或停顿，规整为自然口语标点
        s = re.sub(r"[…\.]{2,}|···+", "，", s)
        s = re.sub(r"——+|--+", "，", s)
        s = re.sub(r"[~～]+", "", s)
        s = re.sub(r"([，,、；;：:])\1+", r"\1", s)
        s = re.sub(r"([。！？!?])\1+", r"\1", s)
        s = re.sub(r"[，,、]\s*([。！？!?])", r"\1", s)
        s = re.sub(r"[：:]$", "。", s)
    elif lg == "ja":
        # pyopenjtalk 容易把汉字“真白”误读为 まじろ/しんぱく，合成时统一转为假名 ましろ（展示仍保留“真白”）
        s = s.replace("真白", "ましろ")
        s = re.sub(r"(\d+(?:\.\d+)?)\s*[%％]", r"\1パーセント", s)
        s = re.sub(r"(\d+(?:\.\d+)?)\s*(?:℃|°C)", r"\1度", s, flags=re.IGNORECASE)
        s = re.sub(r"ー{2,}", "ー", s)
        s = re.sub(r"[…\.]{2,}|···+", "、", s)
        s = re.sub(r"——+|--+", "、", s)
        s = re.sub(r"[~～〜]+", "", s)
        s = re.sub(r"([、，,])\1+", r"\1", s)
        s = re.sub(r"([。！？!?])\1+", r"\1", s)
        s = re.sub(r"[：:]$", "。", s)
    else:
        s = re.sub(r"(\d+(?:\.\d+)?)\s*[%％]", r"\1 percent", s)
        s = re.sub(r"(\d+(?:\.\d+)?)\s*(?:℃|°C)", r"\1 degrees Celsius", s, flags=re.IGNORECASE)
        s = s.replace("&", " and ")
        s = re.sub(r"([aeiouAEIOU])\1{2,}", r"\1\1", s)
        s = re.sub(r"[…]{1,}|\.{2,}", ", ", s)
        s = re.sub(r"——+|--+", ", ", s)
        s = re.sub(r"[~～]+", "", s)
        s = re.sub(r"([!?])\1+", r"\1", s)
        s = re.sub(r"[:：]$", ".", s)
    return s


def clean_text_for_tts(raw: str, max_chars: int = MAX_TTS_CHARS, lang: str = "") -> str:
    """将对话气泡/技能回执清洗并规整为适合口语稳定朗读的纯文本。"""
    s = str(raw or "").strip()
    if not s:
        return ""
    s = _RE_EMO_TAG.sub("", s)
    # 路径卡片只读展示名/文件名，避免念一长串反斜杠目录
    s = _RE_PETPATH_LABELED.sub(lambda m: m.group(2).strip(), s)
    s = _RE_PETPATH.sub(lambda m: Path(m.group(1).strip()).name, s)
    lg_hint = normalize_tts_language(lang) if lang else detect_text_language(s)
    code_word = {"ja": "コード", "en": "code"}.get(lg_hint, "代码内容")
    s = _RE_CODEBLOCK.sub(code_word, s)
    s = _RE_MD_LINK.sub(r"\1", s)
    s = _RE_URL.sub("", s)
    # 先剥离加粗标记保留正文，再剔除单星号/括号舞台动作注释，防止“叹气/眨眼”被直接念出来
    s = _RE_BOLD_MD.sub(r"\1", s)
    s = _RE_STAGE_STAR.sub("", s)
    s = _RE_STAGE_PAREN.sub("", s)
    s = _RE_INLINE_MD.sub("", s)
    s = _normalize_spoken_units(s, lg_hint)
    s = _RE_SPEAKABLE.sub("", s)
    s = _RE_MULTISPACE.sub(" ", s).strip()
    if not s:
        return ""
    if len(s) > max_chars:
        cut = s[:max_chars]
        # 优先截在最后一个完整句末标点
        for sep in ("。", "！", "？", "!", "?", "；", "，", ","):
            pos = cut.rfind(sep)
            if pos >= max_chars // 2:
                cut = cut[: pos + 1]
                break
        s = cut.strip()
    return s


def split_sentences_for_tts(text: str, lang: str = "zh") -> list[str]:
    """按自然完整语义句切分长文本：保持句内逗号连贯不碎切，合并极短尾段，超长句按中点逗号平分。"""
    s = str(text or "").strip()
    if not s:
        return []
    lg = normalize_tts_language(lang) if lang else detect_text_language(s)
    # 仅在句末标点与换行处分句，避免像 cut5 那样按每个逗号强拆导致 0.8s+ 停顿与吞句
    if lg == "en":
        raw_parts = [p.strip() for p in re.split(r"(?<=[.!?。！？])\s+|\n+", s) if p.strip()]
        max_len, min_len = 110, 14
    else:
        raw_parts = [p.strip() for p in re.split(r"(?<=[。！？!?])\s*|\n+", s) if p.strip()]
        max_len, min_len = 26, 8

    # 切分超长单句（仅当单句确实过长时才找靠近中点的逗号断开）
    balanced: list[str] = []
    for part in raw_parts:
        cur = part
        while len(cur) > max_len:
            mid = len(cur) // 2
            best_pos = -1
            best_dist = 10**9
            for m in re.finditer(r"[，,、；;：:]", cur):
                pos = m.end()
                if 6 <= pos <= len(cur) - 5:
                    d = abs(pos - mid)
                    if d < best_dist:
                        best_dist = d
                        best_pos = pos
            if best_pos <= 0:
                break
            balanced.append(cur[:best_pos].strip())
            cur = cur[best_pos:].strip()
        if cur:
            balanced.append(cur)

    # 合并极短片段，防止 GPT-SoVITS 收到 <6 字碎片触发前缀句号叹气或早停漏读
    merge_slack = 36 if lg == "en" else 20
    merged: list[str] = []
    for seg in balanced:
        if not seg or not re.search(r"[\u4e00-\u9fff\u3040-\u30ffA-Za-z0-9]", seg):
            continue
        if merged and (len(seg) < min_len or len(merged[-1]) < min_len):
            joiner = " " if lg == "en" else ""
            if len(merged[-1]) + len(seg) <= max_len + merge_slack:
                merged[-1] = (merged[-1] + joiner + seg).strip()
                continue
        merged.append(seg)
    return merged or [s]


def _prepare_gsv_chunk_text(sent: str, lang: str = "zh") -> str:
    """为送入 GPT-SoVITS cut0 的单句补齐明确句末终止符，避免以逗号/冒号/分号结尾引发尾音拉长。"""
    s = str(sent or "").strip()
    if not s:
        return ""
    lg = normalize_tts_language(lang) if lang and lang != "auto" else detect_text_language(s)
    end_stop = "." if lg == "en" else "。"
    if s[-1] in ("，", ",", "、", "；", ";", "：", ":"):
        s = s[:-1].rstrip() + end_stop
    elif s[-1] not in ("。", "！", "？", ".", "!", "?"):
        s = s + end_stop
    return s


def detect_pcm_drone(pcm: bytes, sr: int, *, min_drone_sec: float = 0.55) -> tuple[float, float, list[tuple[float, float]]]:
    """纯 Python 声学拖音检测：识别长时间稳态发声（卡顿元音/蜂鸣长拖音），返回 (最长拖音秒, 累计拖音秒, [(起点秒, 时长秒)])。"""
    n_samples = len(pcm) // 2
    if n_samples < max(640, sr // 5) or sr <= 0:
        return 0.0, 0.0, []
    arr = array.array("h")
    arr.frombytes(pcm[: n_samples * 2])

    win_ms = 40
    win = max(1, int(sr * win_ms / 1000))
    feats: list[tuple[float, float, float]] = []
    peak = 0
    for i in range(0, n_samples - win + 1, win):
        seg = arr[i : i + win]
        sq = 0
        zc = 0
        d1_sq = 0
        prev = seg[0]
        av0 = -prev if prev < 0 else prev
        if av0 > peak:
            peak = av0
        sq += prev * prev
        for v in seg[1:]:
            av = -v if v < 0 else v
            if av > peak:
                peak = av
            sq += v * v
            if (prev >= 0) != (v >= 0):
                zc += 1
            diff = v - prev
            d1_sq += diff * diff
            prev = v
        rms = (sq / win) ** 0.5
        zcr = zc / float(win)
        hf1 = ((d1_sq / max(1, win - 1)) ** 0.5) / (rms + 1e-6)
        feats.append((rms, zcr, hf1))

    if peak <= 30 or not feats:
        return 0.0, 0.0, []
    active = sorted(r for r, _, _ in feats if r > 150.0)
    if not active:
        return 0.0, 0.0, []
    ref_rms = active[int(len(active) * 0.75)]
    thr = max(150.0, ref_rms * 0.08)

    step_s = win_ms / 1000.0
    segs: list[tuple[float, float]] = []
    run_s: Optional[int] = None
    for idx in range(1, len(feats)):
        r0, z0, h0 = feats[idx - 1]
        r1, z1, h1 = feats[idx]
        if r0 >= thr and r1 >= thr:
            dr = abs(r1 - r0) / (max(r0, r1) + 1e-6)
            dz = abs(z1 - z0)
            dh = abs(h1 - h0) / max(h0, h1, 0.12)
            if dr < 0.30 and dz < 0.04 and dh < 0.25:
                if run_s is None:
                    run_s = idx - 1
                continue
        if run_s is not None:
            dur = (idx - run_s) * step_s
            if dur >= min_drone_sec:
                segs.append((round(run_s * step_s, 3), round(dur, 3)))
            run_s = None
    if run_s is not None:
        dur = (len(feats) - run_s) * step_s
        if dur >= min_drone_sec:
            segs.append((round(run_s * step_s, 3), round(dur, 3)))

    max_d = max((d for _, d in segs), default=0.0)
    tot_d = round(sum(d for _, d in segs), 3)
    return max_d, tot_d, segs


def trim_pcm_drones(
    pcm: bytes,
    sr: int,
    *,
    trigger_sec: float = 0.90,
    keep_sec: float = 0.32,
) -> bytes:
    """兜底拖音平滑压缩：若极端情况下仍残余 >=0.90s 的稳态长拖音，平滑交叉淡化收紧到 ~0.32s；正常尾音与语音零改动。"""
    max_d, _, segs = detect_pcm_drone(pcm, sr, min_drone_sec=trigger_sec)
    if not segs or max_d < trigger_sec:
        return pcm
    n_samples = len(pcm) // 2
    arr = array.array("h")
    arr.frombytes(pcm[: n_samples * 2])

    xfade = max(32, int(sr * 0.024))  # 24ms 平滑交叉淡化
    keep_n = max(xfade * 2, int(sr * keep_sec))
    out = array.array("h")
    cursor = 0
    for st_s, dur_s in segs:
        st = max(cursor, min(n_samples, int(round(st_s * sr))))
        ed = max(st, min(n_samples, int(round((st_s + dur_s) * sr))))
        if ed - st <= keep_n + xfade:
            continue
        out.extend(arr[cursor:st])
        # 若该拖音已接近句尾（剩余不足 0.22s），直接保留前段并平滑淡出，干净收尾
        if n_samples - ed <= int(sr * 0.22):
            tail_end = min(ed, st + keep_n)
            tail = array.array("h", arr[st:tail_end])
            fade_n = min(len(tail), max(xfade, int(sr * 0.08)))
            for k in range(fade_n):
                w = 1.0 - (k / float(fade_n))
                idx_t = len(tail) - fade_n + k
                tail[idx_t] = int(tail[idx_t] * w)
            out.extend(tail)
            cursor = n_samples
            break
        # 句中长拖音：保留前后自然过渡并交叉淡化拼接，去掉中间无限重复段
        head_len = keep_n // 2
        tail_len = keep_n - head_len
        left_seg = arr[st : min(ed, st + head_len)]
        right_seg = arr[max(st, ed - tail_len) : ed]
        ov = min(xfade, len(left_seg), len(right_seg))
        if ov > 0:
            out.extend(left_seg[:-ov])
            for k in range(ov):
                w = k / float(ov)
                blended = int(left_seg[len(left_seg) - ov + k] * (1.0 - w) + right_seg[k] * w)
                out.append(max(-32768, min(32767, blended)))
            out.extend(right_seg[ov:])
        else:
            out.extend(left_seg)
            out.extend(right_seg)
        cursor = ed
    if cursor < n_samples:
        out.extend(arr[cursor:n_samples])
    return out.tobytes()


def _measure_pcm_speech(pcm: bytes, sr: int) -> tuple[float, float, int]:
    """统计 16-bit 单声道 PCM 的 (有效发声秒数, 总秒数, 峰值振幅)。"""
    n_samples = len(pcm) // 2
    if n_samples <= 0 or sr <= 0:
        return 0.0, 0.0, 0
    arr = array.array("h")
    arr.frombytes(pcm[: n_samples * 2])
    win = max(1, int(sr * 0.02))  # 20ms 帧
    rms_list: list[float] = []
    peak = 0
    for i in range(0, n_samples, win):
        seg = arr[i : i + win]
        if not seg:
            continue
        sq = 0
        for v in seg:
            av = -v if v < 0 else v
            if av > peak:
                peak = av
            sq += v * v
        rms_list.append((sq / len(seg)) ** 0.5)
    total_sec = n_samples / float(sr)
    if peak <= 5 or not rms_list:
        return total_sec, total_sec, peak
    active_sorted = sorted(r for r in rms_list if r > 120.0)
    ref_rms = active_sorted[int(len(active_sorted) * 0.75)] if active_sorted else max(rms_list)
    thr = max(140.0, ref_rms * 0.065)
    active_frames = sum(1 for r in rms_list if r >= thr)
    return active_frames * (win / float(sr)), total_sec, peak


def compact_pcm_pauses(
    pcm: bytes,
    sr: int,
    *,
    max_lead_ms: int = 55,
    max_trail_ms: int = 220,
    max_pause_ms: int = 320,
    target_pause_ms: int = 180,
) -> bytes:
    """无依赖纯 Python PCM 停顿压紧与首尾静音修剪：使用超柔和尾音阈值保护末尾轻辅音与尾字，只压紧句中异常长卡顿。"""
    n_samples = len(pcm) // 2
    if n_samples < max(320, sr // 10) or sr <= 0:
        return pcm
    arr = array.array("h")
    arr.frombytes(pcm[: n_samples * 2])

    frame_ms = 20
    win = max(1, int(sr * frame_ms / 1000))
    rms_list: list[float] = []
    peak = 0
    for i in range(0, n_samples, win):
        seg = arr[i : i + win]
        if not seg:
            continue
        sq = 0
        for v in seg:
            av = -v if v < 0 else v
            if av > peak:
                peak = av
            sq += v * v
        rms_list.append((sq / len(seg)) ** 0.5)

    # 极低电平测试静音或合成测试短脉冲保持原样
    if peak <= 30 or not rms_list:
        return pcm

    active_sorted = sorted(r for r in rms_list if r > 120.0)
    if not active_sorted:
        return pcm
    ref_rms = active_sorted[int(len(active_sorted) * 0.75)]
    # 首尾边界用更灵敏的低阈值（~-34dB），绝不误切句末轻声尾词或清辅音（如英语 /t/ /s/ /k/）
    bound_thr = max(55.0, ref_rms * 0.020)
    pause_thr = max(140.0, ref_rms * 0.065)
    silent_bound = [r < bound_thr for r in rms_list]
    silent = [r < pause_thr for r in rms_list]

    n_frames = len(silent)
    first_active = next((i for i, s_flag in enumerate(silent_bound) if not s_flag), 0)
    last_active = next((i for i in range(n_frames - 1, -1, -1) if not silent_bound[i]), n_frames - 1)
    if last_active < first_active:
        return pcm

    lead_keep = max(1, max_lead_ms // frame_ms)
    trail_keep = max(2, max_trail_ms // frame_ms)
    start_f = max(0, first_active - lead_keep)
    end_f = min(n_frames - 1, last_active + trail_keep)

    max_pause_f = max(4, max_pause_ms // frame_ms)
    keep_half_f = max(2, (target_pause_ms // 2) // frame_ms)
    xfade = max(16, int(sr * 0.012))  # 12ms 交叉淡化防咔嗒

    out = array.array("h")
    f = start_f
    while f <= end_f:
        if not silent[f]:
            run_end = f
            while run_end <= end_f and not silent[run_end]:
                run_end += 1
            out.extend(arr[f * win : min(n_samples, run_end * win)])
            f = run_end
        else:
            run_end = f
            while run_end <= end_f and silent[run_end]:
                run_end += 1
            run_len = run_end - f
            # 仅对句中超过 max_pause_ms 的异常长静音压紧到 target_pause_ms
            if f > first_active and run_end <= last_active and run_len > max_pause_f:
                left_seg = arr[f * win : min(n_samples, (f + keep_half_f) * win)]
                right_seg = arr[(run_end - keep_half_f) * win : min(n_samples, run_end * win)]
                ov = min(xfade, len(left_seg), len(right_seg))
                if ov > 0:
                    out.extend(left_seg[:-ov])
                    for k in range(ov):
                        w = k / float(ov)
                        blended = int(left_seg[len(left_seg) - ov + k] * (1.0 - w) + right_seg[k] * w)
                        out.append(max(-32768, min(32767, blended)))
                    out.extend(right_seg[ov:])
                else:
                    out.extend(left_seg)
                    out.extend(right_seg)
            else:
                out.extend(arr[f * win : min(n_samples, run_end * win)])
            f = run_end

    # 首尾 8ms 平滑淡入淡出
    fade = min(int(sr * 0.008), len(out) // 4)
    for k in range(fade):
        w = k / float(fade)
        out[k] = int(out[k] * w)
        out[len(out) - 1 - k] = int(out[len(out) - 1 - k] * w)
    return out.tobytes()


def resolve_tts_emotion(emotion: str, text: str = "", style: str = "balanced") -> str:
    """结合情绪风格策略过滤过度戏剧化参考音：稳重模式下仅短情感对话才启用 angry/sad/sleepy/shy。"""
    emo = str(emotion or "neutral").strip().lower() or "neutral"
    st = str(style or "balanced").strip().lower()
    if st == "neutral_only":
        return "neutral"
    if st == "expressive" or emo not in _DRAMATIC_EMOTIONS:
        return emo
    # balanced 稳重自然模式：长段说明/技术回答/带较多数字数据时柔和映射回核心稳定音色
    s = str(text or "").strip()
    is_informational = (
        len(s) > 42
        or len(re.findall(r"\d+", s)) >= 3
        or len(re.findall(r"[。！？!?]", s)) >= 3
    )
    if is_informational:
        return _SOFTEN_EMOTION_MAP.get(emo, "neutral")
    return emo


def infer_emotion(text: str = "", state: str = "", explicit: str = "auto") -> str:
    """结合显式指定、当前桌宠状态与台词文本（带否定语境防护）推断最贴切的情绪键。"""
    exp = str(explicit or "auto").strip().lower()
    st = str(state or "").strip().lower()
    state_direct = {
        "happy": "happy",
        "excited": "happy",
        "smug": "happy",
        "peekaboo": "happy",
        "shy": "shy",
        "angry": "angry",
        "sad": "sad",
        "curious": "curious",
        "surprised": "curious",
        "sleepy": "sleepy",
        "sleep": "sleepy",
        "stretch": "sleepy",
        "reminder": "tender",
        "timer_done": "tender",
        "tender": "tender",
        "neutral": "neutral",
    }
    if exp and exp != "auto":
        return state_direct.get(exp, exp)
    if st in state_direct:
        return state_direct[st]

    # 普通待机/对话态下，先屏蔽否定语境（如“别生气/别难过/不会出错”），再按语义关键词判定语气
    txt = str(text or "")
    sanitized = _RE_NEGATED_EMOTION.sub(" ", txt)
    for emo, pat in _TEXT_EMOTION_RULES:
        target_str = txt if emo == "tender" else sanitized
        if re.search(pat, target_str, re.IGNORECASE):
            return emo
    return "neutral"


# ---------------------------------------------------------------------------
# 2. 情绪参考语音库（加载 assets/voice_refs/manifest.json）
# ---------------------------------------------------------------------------
class EmotionRefBank:
    """管理真白 8 种精选情绪参考音频，自动解析路径与逐字核对参考文本。"""

    def __init__(self, ref_dir: Path | None = None):
        self.ref_dir = Path(ref_dir) if ref_dir is not None else VOICE_REFS
        self._default_emotion = "neutral"
        self._emotions: dict[str, dict] = {}
        self.reload()

    def reload(self):
        self._emotions = {}
        manifest_path = self.ref_dir / "manifest.json"
        if not manifest_path.exists():
            return
        try:
            data = json.loads(manifest_path.read_text(encoding="utf-8"))
            self._default_emotion = str(data.get("default") or "neutral")
            raw_emos = data.get("emotions") or {}
            for key, meta in raw_emos.items():
                if not isinstance(meta, dict):
                    continue
                fname = str(meta.get("file") or "").strip()
                fpath = self.ref_dir / fname if fname else Path("")
                self._emotions[str(key)] = {
                    "emotion": str(key),
                    "label": str(meta.get("label") or key),
                    "file": fname,
                    "path": str(fpath) if fname else "",
                    "exists": bool(fname and fpath.exists()),
                    "lang": str(meta.get("lang") or "ja"),
                    "text": str(meta.get("text") or ""),
                    "duration": float(meta.get("duration") or 0.0),
                    "states": list(meta.get("states") or []),
                }
        except Exception as exc:
            log_swallowed("tts.emotion_bank.reload", exc)

    def list_emotions(self) -> list[dict]:
        return [dict(v) for v in self._emotions.values()]

    def get(self, emotion: str) -> Optional[dict]:
        key = str(emotion or "").strip().lower()
        if key in self._emotions and self._emotions[key].get("exists"):
            return dict(self._emotions[key])
        if self._default_emotion in self._emotions and self._emotions[self._default_emotion].get("exists"):
            return dict(self._emotions[self._default_emotion])
        for v in self._emotions.values():
            if v.get("exists"):
                return dict(v)
        return None


# ---------------------------------------------------------------------------
# 3. 零依赖 Windows 原生流式 PCM 播放器（winmm.dll waveOut）
# ---------------------------------------------------------------------------
if sys.platform == "win32":
    _WAVE_MAPPER = 0xFFFFFFFF
    _WAVE_FORMAT_PCM = 1
    _WHDR_DONE = 0x00000001

    class _WAVEFORMATEX(ctypes.Structure):
        _fields_ = [
            ("wFormatTag", wt.WORD),
            ("nChannels", wt.WORD),
            ("nSamplesPerSec", wt.DWORD),
            ("nAvgBytesPerSec", wt.DWORD),
            ("nBlockAlign", wt.WORD),
            ("wBitsPerSample", wt.WORD),
            ("cbSize", wt.WORD),
        ]

    class _WAVEHDR(ctypes.Structure):
        _fields_ = [
            ("lpData", ctypes.c_void_p),
            ("dwBufferLength", wt.DWORD),
            ("dwBytesRecorded", wt.DWORD),
            ("dwUser", ctypes.c_size_t),
            ("dwFlags", wt.DWORD),
            ("dwLoops", wt.DWORD),
            ("lpNext", ctypes.c_void_p),
            ("reserved", ctypes.c_size_t),
        ]

    _winmm = ctypes.windll.winmm
    _winmm.waveOutOpen.argtypes = [
        ctypes.POINTER(ctypes.c_void_p),
        wt.UINT,
        ctypes.POINTER(_WAVEFORMATEX),
        ctypes.c_size_t,
        ctypes.c_size_t,
        wt.DWORD,
    ]
    _winmm.waveOutOpen.restype = wt.UINT
    _winmm.waveOutPrepareHeader.argtypes = [ctypes.c_void_p, ctypes.POINTER(_WAVEHDR), wt.UINT]
    _winmm.waveOutUnprepareHeader.argtypes = [ctypes.c_void_p, ctypes.POINTER(_WAVEHDR), wt.UINT]
    _winmm.waveOutWrite.argtypes = [ctypes.c_void_p, ctypes.POINTER(_WAVEHDR), wt.UINT]
    _winmm.waveOutReset.argtypes = [ctypes.c_void_p]
    _winmm.waveOutClose.argtypes = [ctypes.c_void_p]
    _winmm.waveOutSetVolume.argtypes = [ctypes.c_void_p, wt.DWORD]


class WinMMStreamPlayer:
    """线程安全的 Windows 原生流式 PCM 音频播放器：边写边播、独立音量、毫秒级打断。"""

    def __init__(self):
        self._lock = threading.Lock()
        self._hwo: Optional[ctypes.c_void_p] = None
        self._inflight: list[tuple[ctypes.Array, "_WAVEHDR"]] = []
        self._volume = 85
        self._sample_rate = 32000
        self._channels = 1
        self._bits = 16
        self._wrote_audio = False

    def set_volume(self, volume: int):
        self._volume = max(0, min(100, int(volume)))
        if sys.platform != "win32":
            return
        with self._lock:
            if self._hwo is not None and self._hwo.value:
                self._apply_volume_locked(self._volume)

    def _apply_volume_locked(self, vol: int):
        v16 = int(round((max(0, min(100, vol)) / 100.0) * 0xFFFF))
        dword = (v16 << 16) | v16
        try:
            _winmm.waveOutSetVolume(self._hwo, dword)
        except Exception:
            pass

    def open(self, sample_rate: int = 32000, channels: int = 1, bits_per_sample: int = 16) -> bool:
        if sys.platform != "win32":
            return False
        self.close(force_reset=True)
        sr = max(8000, int(sample_rate))
        ch = max(1, min(2, int(channels)))
        bits = 16 if bits_per_sample not in (8, 16) else int(bits_per_sample)
        block_align = ch * (bits // 8)
        wfx = _WAVEFORMATEX(
            _WAVE_FORMAT_PCM,
            ch,
            sr,
            sr * block_align,
            block_align,
            bits,
            0,
        )
        hwo = ctypes.c_void_p()
        rc = _winmm.waveOutOpen(ctypes.byref(hwo), _WAVE_MAPPER, ctypes.byref(wfx), 0, 0, 0)
        if rc != 0:
            log.warning("WinMM waveOutOpen 失败 rc=%s (sr=%s)", rc, sr)
            return False
        with self._lock:
            self._hwo = hwo
            self._inflight = []
            self._sample_rate = sr
            self._channels = ch
            self._bits = bits
            self._wrote_audio = False
            self._apply_volume_locked(self._volume)
        return True

    def _reap_done_locked(self):
        if self._hwo is None or not self._hwo.value:
            self._inflight.clear()
            return
        still = []
        for raw_buf, hdr in self._inflight:
            if hdr.dwFlags & _WHDR_DONE:
                _winmm.waveOutUnprepareHeader(self._hwo, ctypes.byref(hdr), ctypes.sizeof(hdr))
            else:
                still.append((raw_buf, hdr))
        self._inflight = still

    def write(self, pcm_bytes: bytes) -> bool:
        if sys.platform != "win32" or not pcm_bytes:
            return False
        # 保证 16-bit 对齐
        if len(pcm_bytes) % 2 == 1:
            pcm_bytes = pcm_bytes[:-1]
        if not pcm_bytes:
            return True
        with self._lock:
            if self._hwo is None or not self._hwo.value:
                return False
            self._reap_done_locked()
            raw_buf = ctypes.create_string_buffer(pcm_bytes, len(pcm_bytes))
            hdr = _WAVEHDR()
            hdr.lpData = ctypes.addressof(raw_buf)
            hdr.dwBufferLength = len(pcm_bytes)
            rc1 = _winmm.waveOutPrepareHeader(self._hwo, ctypes.byref(hdr), ctypes.sizeof(hdr))
            if rc1 != 0:
                return False
            rc2 = _winmm.waveOutWrite(self._hwo, ctypes.byref(hdr), ctypes.sizeof(hdr))
            if rc2 != 0:
                _winmm.waveOutUnprepareHeader(self._hwo, ctypes.byref(hdr), ctypes.sizeof(hdr))
                return False
            self._inflight.append((raw_buf, hdr))
            self._wrote_audio = True
            return True

    def wait_drain(self, cancel_event: Optional[threading.Event] = None, tail_pad_ms: int = 360):
        """等待全部 PCM 播放完毕：额外送入 ~360ms 静音尾垫，确保声卡/蓝牙硬件 FIFO 把最后一个词完整播完不被截断。"""
        if sys.platform != "win32":
            return
        if tail_pad_ms > 0 and (cancel_event is None or not cancel_event.is_set()):
            with self._lock:
                can_pad = self._wrote_audio and self._hwo is not None and bool(self._hwo.value)
                sr, ch, bits = self._sample_rate, self._channels, self._bits
            if can_pad:
                frame_bytes = max(2, ch * (bits // 8))
                pad_frames = max(1, int(sr * (tail_pad_ms / 1000.0)))
                self.write(b"\x00" * (pad_frames * frame_bytes))
        while True:
            if cancel_event is not None and cancel_event.is_set():
                self.stop()
                return
            with self._lock:
                self._reap_done_locked()
                if not self._inflight or self._hwo is None:
                    return
            time.sleep(0.015)

    def stop(self):
        """立即重置音频硬件缓冲，毫秒级静音打断。"""
        if sys.platform != "win32":
            return
        with self._lock:
            if self._hwo is not None and self._hwo.value:
                try:
                    _winmm.waveOutReset(self._hwo)
                except Exception:
                    pass
                for _, hdr in self._inflight:
                    try:
                        _winmm.waveOutUnprepareHeader(self._hwo, ctypes.byref(hdr), ctypes.sizeof(hdr))
                    except Exception:
                        pass
                self._inflight.clear()
            self._wrote_audio = False

    def close(self, force_reset: bool = False):
        """正常播完时不调用 waveOutReset（防止强清声卡尾缓冲吃掉最后一词），仅被打断或残留未播完缓冲时才 reset。"""
        if sys.platform != "win32":
            return
        need_reset = bool(force_reset)
        with self._lock:
            self._reap_done_locked()
            if self._inflight:
                need_reset = True
        if need_reset:
            self.stop()
        with self._lock:
            if self._hwo is not None and self._hwo.value:
                try:
                    _winmm.waveOutClose(self._hwo)
                except Exception:
                    pass
            self._hwo = None
            self._wrote_audio = False


# ---------------------------------------------------------------------------
# 4. 本地 GPT-SoVITS 服务生命周期管理（自动切 v5turbo + 隐藏控制台 + 退出自动释放显存）
# ---------------------------------------------------------------------------
def _parse_host_port(url: str) -> tuple[str, int]:
    u = urllib.parse.urlparse(url if "://" in url else f"http://{url}")
    host = u.hostname or "127.0.0.1"
    port = int(u.port or (443 if u.scheme == "https" else 9880))
    return host, port


def _is_port_open(host: str, port: int, timeout: float = 0.5) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def _query_process_image_path_win32(pid: int) -> str:
    """使用 Windows Kernel32 安全查询指定 PID 的可执行文件完整路径（用于精确识别本地 GPT-SoVITS）。"""
    if sys.platform != "win32" or pid <= 0:
        return ""
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
    k32.OpenProcess.restype = wt.HANDLE
    k32.QueryFullProcessImageNameW.argtypes = [wt.HANDLE, wt.DWORD, wt.LPWSTR, ctypes.POINTER(wt.DWORD)]
    k32.QueryFullProcessImageNameW.restype = wt.BOOL
    k32.CloseHandle.argtypes = [wt.HANDLE]
    k32.CloseHandle.restype = wt.BOOL

    handle = k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
    if not handle:
        return ""
    try:
        buf_len = wt.DWORD(1024)
        buf = ctypes.create_unicode_buffer(buf_len.value)
        if k32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(buf_len)):
            return str(buf.value or "")
        return ""
    except Exception:
        return ""
    finally:
        try:
            k32.CloseHandle(handle)
        except Exception:
            pass


def _find_local_gsv_pids(host: str, port: int, gsv_root: str = "") -> list[int]:
    """查找本机监听指定端口且确实属于 GPT-SoVITS 目录的 python.exe PID，绝不误杀无关进程。"""
    if sys.platform != "win32":
        return []
    h_low = str(host or "").strip().lower()
    if h_low not in ("127.0.0.1", "localhost", "::1", "0.0.0.0"):
        return []
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        cp = subprocess.run(
            ["netstat", "-ano", "-p", "TCP"],
            capture_output=True,
            timeout=3.5,
            creationflags=creationflags,
        )
    except Exception:
        return []
    raw_out = (cp.stdout or b"").decode("mbcs", errors="ignore")
    suffix = f":{int(port)}"
    cand_pids: list[int] = []
    for line in raw_out.splitlines():
        parts = line.split()
        if len(parts) >= 5 and parts[0].upper() == "TCP" and parts[3].upper() == "LISTENING":
            if parts[1].endswith(suffix):
                try:
                    pid = int(parts[4])
                    if pid > 0 and pid not in cand_pids:
                        cand_pids.append(pid)
                except ValueError:
                    pass
    if not cand_pids:
        return []

    root_norm = ""
    if gsv_root:
        try:
            root_norm = str(Path(gsv_root).resolve()).lower()
        except Exception:
            root_norm = str(gsv_root).strip().lower()

    verified: list[int] = []
    for pid in cand_pids:
        img = _query_process_image_path_win32(pid)
        if not img:
            continue
        img_low = img.lower()
        if not img_low.endswith("python.exe"):
            continue
        if root_norm:
            try:
                img_resolved = str(Path(img).resolve()).lower()
            except Exception:
                img_resolved = img_low
            if img_resolved.startswith(root_norm):
                verified.append(pid)
                continue
        if "gpt-sovits" in img_low or "gpt_sovits" in img_low:
            verified.append(pid)
    return verified


class _WinMemoryStatusEx(ctypes.Structure):
    _fields_ = [
        ("dwLength", ctypes.c_uint32),
        ("dwMemoryLoad", ctypes.c_uint32),
        ("ullTotalPhys", ctypes.c_uint64),
        ("ullAvailPhys", ctypes.c_uint64),
        ("ullTotalPageFile", ctypes.c_uint64),
        ("ullAvailPageFile", ctypes.c_uint64),
        ("ullTotalVirtual", ctypes.c_uint64),
        ("ullAvailVirtual", ctypes.c_uint64),
        ("ullAvailExtendedVirtual", ctypes.c_uint64),
    ]


class _WinPerformanceInfo(ctypes.Structure):
    _fields_ = [
        ("cb", ctypes.c_uint32),
        ("CommitTotal", ctypes.c_size_t),
        ("CommitLimit", ctypes.c_size_t),
        ("CommitPeak", ctypes.c_size_t),
        ("PhysicalTotal", ctypes.c_size_t),
        ("PhysicalAvailable", ctypes.c_size_t),
        ("SystemCache", ctypes.c_size_t),
        ("KernelTotal", ctypes.c_size_t),
        ("KernelPaged", ctypes.c_size_t),
        ("KernelNonpaged", ctypes.c_size_t),
        ("PageSize", ctypes.c_size_t),
        ("HandleCount", ctypes.c_uint32),
        ("ProcessCount", ctypes.c_uint32),
        ("ThreadCount", ctypes.c_uint32),
    ]


_PRIVATE_K32 = None


def get_system_memory_usage() -> tuple[float, float, float, float]:
    """零依赖查询 Windows 物理内存与提交内存占用率，返回 (ram_pct, commit_pct, avail_ram_gb, avail_commit_gb)。"""
    if sys.platform != "win32":
        return 0.0, 0.0, 0.0, 0.0
    global _PRIVATE_K32
    try:
        import ctypes.wintypes as wt

        # 使用独立 WinDLL 实例 + c_void_p 参数签名，绝不污染全局 ctypes.windll.kernel32（避免与 monitor.py 冲突）
        if _PRIVATE_K32 is None:
            k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            k32.GlobalMemoryStatusEx.argtypes = [ctypes.c_void_p]
            k32.GlobalMemoryStatusEx.restype = wt.BOOL
            k32.K32GetPerformanceInfo.argtypes = [ctypes.c_void_p, wt.DWORD]
            k32.K32GetPerformanceInfo.restype = wt.BOOL
            _PRIVATE_K32 = k32
        k32 = _PRIVATE_K32

        ms = _WinMemoryStatusEx()
        ms.dwLength = ctypes.sizeof(ms)
        ram_pct = 0.0
        avail_ram_gb = 0.0
        if k32.GlobalMemoryStatusEx(ctypes.byref(ms)):
            ram_pct = float(ms.dwMemoryLoad)
            avail_ram_gb = ms.ullAvailPhys / (1024.0 ** 3)

        pi = _WinPerformanceInfo()
        pi.cb = ctypes.sizeof(pi)
        commit_pct = 0.0
        avail_commit_gb = 0.0
        if k32.K32GetPerformanceInfo(ctypes.byref(pi), pi.cb) and pi.CommitLimit > 0:
            commit_pct = (float(pi.CommitTotal) / float(pi.CommitLimit)) * 100.0
            avail_commit_gb = max(0, int(pi.CommitLimit) - int(pi.CommitTotal)) * int(pi.PageSize) / (1024.0 ** 3)

        return ram_pct, commit_pct, avail_ram_gb, avail_commit_gb
    except Exception:
        return 0.0, 0.0, 0.0, 0.0


def _norm_weight_path(path_str: str) -> str:
    s = str(path_str or "").strip().strip('"').strip("'").replace("\\", "/")
    while s.startswith("./"):
        s = s[2:]
    return s.lower()


def _parse_tts_infer_custom(yaml_path: Path) -> dict[str, str]:
    """轻量读取 tts_infer.yaml 的 custom 段键值（无需第三方 PyYAML）。"""
    out: dict[str, str] = {}
    if not yaml_path.exists():
        return out
    try:
        lines = yaml_path.read_text(encoding="utf-8", errors="ignore").splitlines()
    except OSError:
        return out
    in_custom = False
    for raw in lines:
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if not raw[0].isspace():
            if stripped == "custom:":
                in_custom = True
                continue
            if in_custom:
                break
            continue
        if in_custom and ":" in stripped:
            k, _, v = stripped.partition(":")
            v = v.split("#", 1)[0].strip().strip('"').strip("'")
            out[k.strip()] = v
    return out


def _tts_infer_matches_weights(root_dir: Path, gpt_weights: str, sovits_weights: str) -> bool:
    """判断 tts_infer.yaml 的 custom 段是否已直接指向目标 GPT / SoVITS 权重。"""
    custom = _parse_tts_infer_custom(root_dir / "GPT_SoVITS" / "configs" / "tts_infer.yaml")
    if not custom:
        return False
    want_gpt = _norm_weight_path(gpt_weights)
    want_sv = _norm_weight_path(sovits_weights)
    if want_gpt and _norm_weight_path(custom.get("t2s_weights_path", "")) != want_gpt:
        return False
    if want_sv and _norm_weight_path(custom.get("vits_weights_path", "")) != want_sv:
        return False
    return True


def _prepare_gsv_config_arg(root_dir: Path, gpt_weights: str, sovits_weights: str) -> tuple[str, bool]:
    """为 api_v2.py 准备直载目标权重的 -c 配置路径，避免启动后再调 set_*_weights 重复加载两遍模型。"""
    default_rel = "GPT_SoVITS/configs/tts_infer.yaml"
    yaml_path = root_dir / "GPT_SoVITS" / "configs" / "tts_infer.yaml"
    if not yaml_path.exists():
        return default_rel, False

    if _tts_infer_matches_weights(root_dir, gpt_weights, sovits_weights):
        return default_rel, True

    # 若用户在设置里换了与 tts_infer.yaml 不同的权重，生成一份轻量运行时副本直载一次
    try:
        lines = yaml_path.read_text(encoding="utf-8", errors="ignore").splitlines()
        in_custom = False
        has_custom = False
        new_lines: list[str] = []
        want_gpt = str(gpt_weights or "").strip().replace("\\", "/")
        want_sv = str(sovits_weights or "").strip().replace("\\", "/")
        for raw in lines:
            stripped = raw.strip()
            if stripped and not stripped.startswith("#") and not raw[0].isspace():
                if stripped == "custom:":
                    in_custom = True
                    has_custom = True
                elif in_custom:
                    in_custom = False
            if in_custom and raw and raw[0].isspace() and ":" in stripped:
                indent = raw[: len(raw) - len(raw.lstrip())]
                key = stripped.split(":", 1)[0].strip()
                if key == "t2s_weights_path" and want_gpt:
                    new_lines.append(f"{indent}t2s_weights_path: {want_gpt}")
                    continue
                if key == "vits_weights_path" and want_sv:
                    new_lines.append(f"{indent}vits_weights_path: {want_sv}")
                    continue
            new_lines.append(raw)
        if has_custom:
            runtime_rel = "GPT_SoVITS/configs/_mashiro_runtime.yaml"
            (root_dir / runtime_rel).write_text("\n".join(new_lines) + "\n", encoding="utf-8")
            return runtime_rel, True
    except OSError:
        pass
    return default_rel, False


class GPTSoVITSManager:
    """负责探测、单次直载启动、空闲/高内存自动关闭与优雅终止本地 GPT-SoVITS api_v2 服务。"""

    def __init__(self):
        self._lock = threading.Lock()
        self._proc: Optional[subprocess.Popen] = None
        self._weights_applied_url: str = ""
        self._hibernated: bool = False
        self._starting: bool = False
        self._started_at: float = 0.0
        self._warmed_langs: set[str] = set()
        self._start_done_ev = threading.Event()
        self._start_done_ev.set()

    @property
    def was_hibernated(self) -> bool:
        return self._hibernated

    @property
    def is_starting(self) -> bool:
        with self._lock:
            return self._starting

    @property
    def started_at(self) -> float:
        with self._lock:
            return self._started_at

    def wait_until_ready(
        self,
        url: str,
        timeout: float = 105.0,
        cancel_ev: Optional[threading.Event] = None,
    ) -> bool:
        """若另一个线程正在拉起本地模型，平滑等待其就绪而非重复启动或直接失败。"""
        deadline = time.perf_counter() + max(1.0, float(timeout))
        while time.perf_counter() < deadline:
            if cancel_ev is not None and cancel_ev.is_set():
                return False
            if self._start_done_ev.wait(timeout=0.35):
                return self.is_running(url)
        return self.is_running(url)

    def is_running(self, url: str) -> bool:
        host, port = _parse_host_port(url)
        return _is_port_open(host, port, timeout=0.45)

    def is_managed_alive(self) -> bool:
        with self._lock:
            return self._proc is not None and self._proc.poll() is None

    def apply_weights(self, url: str, gpt_weights: str = "", sovits_weights: str = "") -> tuple[bool, str]:
        base = url.rstrip("/")
        msgs = []
        try:
            if gpt_weights:
                q = urllib.parse.urlencode({"weights_path": gpt_weights})
                with urllib.request.urlopen(f"{base}/set_gpt_weights?{q}", timeout=45) as r:
                    if r.status != 200:
                        return False, f"切换 GPT 权重失败 HTTP {r.status}"
                msgs.append(Path(gpt_weights).name)
            if sovits_weights:
                q = urllib.parse.urlencode({"weights_path": sovits_weights})
                with urllib.request.urlopen(f"{base}/set_sovits_weights?{q}", timeout=45) as r:
                    if r.status != 200:
                        return False, f"切换 SoVITS 权重失败 HTTP {r.status}"
                msgs.append(Path(sovits_weights).name)
            self._weights_applied_url = f"{base}|{gpt_weights}|{sovits_weights}"
            return True, "权重已就绪：" + " + ".join(msgs) if msgs else "连接正常"
        except Exception as exc:
            return False, f"切换权重失败：{exc}"

    def start(
        self,
        gsv_root: str,
        url: str,
        gpt_weights: str = "",
        sovits_weights: str = "",
        timeout: float = 105.0,
        cancel_ev: Optional[threading.Event] = None,
        force_apply_weights: bool = False,
    ) -> tuple[bool, str]:
        host, port = _parse_host_port(url)
        root_dir = Path(str(gsv_root or "").strip())
        sig = f"{url.rstrip('/')}|{_norm_weight_path(gpt_weights)}|{_norm_weight_path(sovits_weights)}"

        # 若已有其他线程正在启动，直接复用到同一启动过程
        with self._lock:
            already_starting = self._starting
        if already_starting:
            ready = self.wait_until_ready(url, timeout=timeout, cancel_ev=cancel_ev)
            if ready:
                return True, f"本地 GPT-SoVITS 已在 {host}:{port} 就绪"
            return False, "等待正在启动的本地语音服务未完成"

        if _is_port_open(host, port, timeout=0.5):
            self._hibernated = False
            with self._lock:
                if self._started_at <= 0.0:
                    self._started_at = time.monotonic()
            # 服务已在跑：仅当确实需要切换不同权重（或显式强制应用）时才调 set_*_weights，避免重复加载
            if not force_apply_weights:
                if self._weights_applied_url == sig:
                    return True, f"本地 GPT-SoVITS 已在 {host}:{port} 运行中"
                if not self._weights_applied_url and _tts_infer_matches_weights(root_dir, gpt_weights, sovits_weights):
                    self._weights_applied_url = sig
                    return True, f"本地 GPT-SoVITS 已在 {host}:{port} 运行中（权重与配置一致）"
            if gpt_weights or sovits_weights:
                ok, msg = self.apply_weights(url, gpt_weights, sovits_weights)
                if ok:
                    self._weights_applied_url = sig
                    return True, f"本地服务已在线，{msg}"
                return True, f"本地服务已在线（{msg}）"
            return True, f"本地 GPT-SoVITS 已在 {host}:{port} 运行中"

        py_exe = root_dir / "runtime" / "python.exe"
        api_py = root_dir / "api_v2.py"
        if not py_exe.exists() or not api_py.exists():
            return False, f"未在指定目录找到 runtime/python.exe 或 api_v2.py：{root_dir}"

        cfg_arg, preconfigured = _prepare_gsv_config_arg(root_dir, gpt_weights, sovits_weights)
        env = dict(os.environ)
        cache_root = root_dir.parent / "_cache"
        if cache_root.exists():
            env.setdefault("MODELSCOPE_CACHE", str(cache_root / "modelscope"))
            env.setdefault("HF_HOME", str(cache_root / "huggingface"))
            env.setdefault("HF_HUB_CACHE", str(cache_root / "huggingface" / "hub"))

        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
        with self._lock:
            self._starting = True
            self._start_done_ev.clear()
            if self._proc is None or self._proc.poll() is not None:
                try:
                    self._proc = subprocess.Popen(
                        [
                            str(py_exe),
                            "api_v2.py",
                            "-a",
                            host,
                            "-p",
                            str(port),
                            "-c",
                            cfg_arg,
                        ],
                        cwd=str(root_dir),
                        env=env,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        creationflags=creationflags,
                    )
                except Exception as exc:
                    self._starting = False
                    self._start_done_ev.set()
                    return False, f"启动 api_v2.py 失败：{exc}"

        try:
            t0 = time.perf_counter()
            while time.perf_counter() - t0 < timeout:
                if cancel_ev is not None and cancel_ev.is_set():
                    # 用户在启动途中关闭语音键：立刻终止正在启动的子进程，防止残留 7GB 进程
                    self.stop(url=url, gsv_root=gsv_root, include_external=False)
                    return False, "启动已取消"
                with self._lock:
                    if self._proc is not None and self._proc.poll() is not None:
                        rc = self._proc.returncode
                        self._proc = None
                        return False, f"api_v2.py 异常退出（退出码 {rc}）"
                if _is_port_open(host, port, timeout=0.5):
                    elapsed = time.perf_counter() - t0
                    self._hibernated = False
                    with self._lock:
                        self._started_at = time.monotonic()
                    if preconfigured and not force_apply_weights:
                        self._weights_applied_url = sig
                        return True, f"本地服务启动成功（{elapsed:.1f}s，已直载目标权重）"
                    if gpt_weights or sovits_weights:
                        ok_w, msg_w = self.apply_weights(url, gpt_weights, sovits_weights)
                        if ok_w:
                            self._weights_applied_url = sig
                            return True, f"本地服务启动成功（{elapsed:.1f}s），{msg_w}"
                        return True, f"本地服务已启动（{elapsed:.1f}s），但{msg_w}"
                    return True, f"本地 GPT-SoVITS 启动成功（{elapsed:.1f}s）"
                time.sleep(0.35)
            return False, f"等待本地 GPT-SoVITS 端口 {port} 超时（>{timeout:.0f}s）"
        finally:
            with self._lock:
                self._starting = False
                self._start_done_ev.set()

    def warmup(
        self,
        url: str,
        ref_audio: str,
        ref_text: str,
        ref_lang: str,
        target_lang: str = "zh",
        cancel_ev: Optional[threading.Event] = None,
    ) -> tuple[bool, float]:
        """发送一条极短静默合成请求，提前触发 t2s_accel CUDA Graph 捕获、参考音缓存与目标语种 G2P 加载。"""
        lg = normalize_tts_language(target_lang)
        if not ref_audio or not Path(ref_audio).exists():
            return False, 0.0
        if lg in self._warmed_langs:
            return True, 0.0
        if cancel_ev is not None and cancel_ev.is_set():
            return False, 0.0
        sample = {"en": "Okay.", "ja": "はい。", "zh": "好。"}.get(lg, "好。")
        payload = {
            "text": sample,
            "text_lang": lg,
            "ref_audio_path": ref_audio,
            "prompt_text": ref_text,
            "prompt_lang": ref_lang or "ja",
            "text_split_method": "cut0",
            "batch_size": 1,
            "media_type": "wav",
            "streaming_mode": 0,
            "speed_factor": 1.0,
            "top_k": 15,
            "top_p": 1.0,
            "temperature": 0.95,
            "repetition_penalty": 1.45,
            "fragment_interval": 0.12,
            "parallel_infer": True,
            "use_cuda_graph": True,
        }
        t0 = time.perf_counter()
        try:
            req = urllib.request.Request(
                f"{url.rstrip('/')}/tts",
                data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=45) as resp:
                while cancel_ev is None or not cancel_ev.is_set():
                    if not resp.read(16384):
                        break
            if cancel_ev is not None and cancel_ev.is_set():
                return False, time.perf_counter() - t0
            self._warmed_langs.add(lg)
            return True, time.perf_counter() - t0
        except Exception as exc:
            log_swallowed("tts.gsv_warmup", exc)
            return False, time.perf_counter() - t0

    def stop(self, *, url: str = "", gsv_root: str = "", include_external: bool = False) -> bool:
        stopped_any = False
        with self._lock:
            proc = self._proc
            self._proc = None
            self._weights_applied_url = ""
            self._started_at = 0.0
            self._warmed_langs.clear()
        if proc is not None and proc.poll() is None:
            stopped_any = True
            try:
                proc.terminate()
                proc.wait(timeout=6)
            except Exception:
                try:
                    proc.kill()
                    proc.wait(timeout=3)
                except Exception:
                    pass

        if include_external and url:
            host, port = _parse_host_port(url)
            pids = _find_local_gsv_pids(host, port, gsv_root=gsv_root)
            creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
            for pid in pids:
                try:
                    subprocess.run(
                        ["taskkill", "/PID", str(pid), "/T", "/F"],
                        capture_output=True,
                        timeout=5,
                        creationflags=creationflags,
                    )
                    stopped_any = True
                except Exception:
                    pass
            if pids:
                for _ in range(10):
                    if not _is_port_open(host, port, timeout=0.25):
                        break
                    time.sleep(0.2)
        return stopped_any


# ---------------------------------------------------------------------------
# 5. WAV 头解析与短句磁盘缓存
# ---------------------------------------------------------------------------
def parse_wav_header(buf: bytes) -> tuple[int, int, int, int]:
    """解析 WAV 头返回 (sample_rate, channels, bits_per_sample, data_offset)。"""
    if len(buf) >= 44 and buf[:4] == b"RIFF" and buf[8:12] == b"WAVE":
        ch = struct.unpack_from("<H", buf, 22)[0] or 1
        sr = struct.unpack_from("<I", buf, 24)[0] or 32000
        bits = struct.unpack_from("<H", buf, 34)[0] or 16
        # 寻找真正的 data chunk 偏移（兼容扩展头）
        idx = buf.find(b"data", 12)
        if 12 <= idx <= len(buf) - 8:
            return sr, ch, bits, idx + 8
        return sr, ch, bits, 44
    return 32000, 1, 16, 0


def parse_pcm_mime_rate(mime_type: str, default: int = 24000) -> int:
    m = re.search(r"rate=(\d+)", str(mime_type or ""), flags=re.IGNORECASE)
    if m:
        return max(8000, int(m.group(1)))
    return default


# ---------------------------------------------------------------------------
# 6. 主服务：TTSService（异步队列 + 流式边播 + 三后端 + 情绪库 + 短句缓存）
# ---------------------------------------------------------------------------
class TTSService:
    """真白统一语音服务：所有接口非阻塞，可在任意线程安全调用。"""

    def __init__(
        self,
        config=None,
        voice_refs_dir: Path | None = None,
        cache_dir: Path | None = None,
        player: WinMMStreamPlayer | None = None,
        translator: Optional[Callable[[str, str], str]] = None,
    ):
        self.ref_bank = EmotionRefBank(voice_refs_dir or VOICE_REFS)
        self.cache_dir = Path(cache_dir) if cache_dir is not None else TTS_CACHE_DIR
        self.player = player or WinMMStreamPlayer()
        self.gsv_manager = GPTSoVITSManager()
        self._translator: Optional[Callable[[str, str], str]] = translator
        self._trans_cache: dict[tuple[str, str], str] = {}

        self._cfg: dict = {}
        self._enabled = False
        self._speaking = False
        self._gen_lock = threading.Lock()
        self._gen_id = 0
        self._req_seq = 0
        self._cancel_event = threading.Event()
        self._queue: queue.Queue = queue.Queue()
        self._shutdown_flag = False
        self._last_gsv_activity_ts: float = time.monotonic()
        self._last_idle_check_ts: float = 0.0
        self._high_mem_streak: int = 0
        self._last_auto_off_reason: str = ""
        self._mem_reader: Callable[[], tuple[float, float, float, float]] = get_system_memory_usage
        self._worker = threading.Thread(target=self._worker_loop, daemon=True, name="MashiroTTSWorker")
        self._worker.start()

        if config is not None:
            self.apply_config(config)

    def set_translator(self, fn: Optional[Callable[[str, str], str]]):
        """注册可选的跨语意译回调 fn(text, target_lang) -> translated_text。"""
        self._translator = fn

    def apply_config(self, config):
        """从 Config 实例或 dict 刷新全部 TTS 参数。"""
        keys = (
            "tts_enabled",
            "tts_provider",
            "tts_language",
            "tts_auto_translate",
            "tts_bilingual_text",
            "tts_volume",
            "tts_speed",
            "tts_auto_speak_reply",
            "tts_auto_speak_bubble",
            "tts_auto_speak_reminder",
            "tts_emotion_mapping",
            "tts_emotion_style",
            "tts_cache_enabled",
            "tts_gsv_url",
            "tts_gsv_root",
            "tts_gsv_gpt_weights",
            "tts_gsv_sovits_weights",
            "tts_gsv_streaming_mode",
            "tts_gsv_auto_start",
            "tts_gsv_on_demand_wake",
            "tts_gsv_idle_unload_minutes",
            "tts_gsv_mem_guard_percent",
            "tts_gsv_ref_audio",
            "tts_gsv_ref_text",
            "tts_gsv_ref_lang",
            "tts_gemini_api_key",
            "tts_gemini_model",
            "tts_gemini_voice",
            "tts_gemini_base_url",
            "tts_openai_base_url",
            "tts_openai_api_key",
            "tts_openai_model",
            "tts_openai_voice",
        )
        new_cfg = {}
        for k in keys:
            new_cfg[k] = config.get(k) if hasattr(config, "get") else None
        self._cfg = new_cfg
        self._enabled = bool(new_cfg.get("tts_enabled", False))
        vol = new_cfg.get("tts_volume")
        self.player.set_volume(85 if vol is None else int(vol))
        if not self._enabled:
            self.stop()

    @property
    def enabled(self) -> bool:
        return self._enabled

    @property
    def language(self) -> str:
        return normalize_tts_language(str(self._cfg.get("tts_language") or "zh"))

    @property
    def is_speaking(self) -> bool:
        return self._speaking

    def should_speak_reply(self) -> bool:
        return self._enabled and bool(self._cfg.get("tts_auto_speak_reply", True))

    def should_speak_bubble(self) -> bool:
        return self._enabled and bool(self._cfg.get("tts_auto_speak_bubble", False))

    def should_speak_reminder(self) -> bool:
        return self._enabled and bool(self._cfg.get("tts_auto_speak_reminder", True))

    def _emit_state(
        self,
        speaking: bool,
        emotion: str = "",
        text: str = "",
        phase: str = "",
        req_id: int = 0,
        completed: bool = False,
        spoken_text: str = "",
        lang: str = "",
    ):
        resolved_phase = phase or ("playing" if speaking else "idle")
        self._speaking = bool(speaking)
        bus.emit(
            EVENT_TTS_STATE,
            speaking=self._speaking,
            phase=resolved_phase,
            req_id=int(req_id),
            completed=bool(completed),
            emotion=emotion,
            text=text,
            spoken_text=spoken_text,
            lang=lang,
        )

    def speak(
        self,
        text: str,
        emotion: str = "auto",
        state: str = "",
        interrupt: bool = True,
        force: bool = False,
        lang: str = "",
    ) -> int:
        """异步排队朗读（默认打断上一句），返回本次请求 req_id（未入队返回 0）。"""
        if not force and not self._enabled:
            return 0
        target_lang = normalize_tts_language(lang or str(self._cfg.get("tts_language") or "zh"))
        cleaned = clean_text_for_tts(text, lang=target_lang if detect_text_language(text) == target_lang else "")
        if not cleaned:
            return 0
        raw_emo = infer_emotion(cleaned, state=state, explicit=emotion)
        style = str(self._cfg.get("tts_emotion_style") or "balanced")
        emo = resolve_tts_emotion(raw_emo, cleaned, style=style)

        with self._gen_lock:
            if interrupt:
                self._gen_id += 1
                self._cancel_event.set()
                self._cancel_event = threading.Event()
                while not self._queue.empty():
                    try:
                        self._queue.get_nowait()
                    except queue.Empty:
                        break
                self.player.stop()
            self._req_seq += 1
            req_id = self._req_seq
            gid = self._gen_id
            cancel_ev = self._cancel_event

        self._queue.put(("speak", gid, req_id, cancel_ev, cleaned, emo, target_lang))
        return req_id

    def preview_emotion_ref(self, emotion: str) -> bool:
        """直接播放本地情绪参考原声（用于设置页一键试听真白原声参考音频）。"""
        meta = self.ref_bank.get(emotion)
        if not meta or not meta.get("path"):
            return False
        wav_path = Path(meta["path"])
        if not wav_path.exists():
            return False
        with self._gen_lock:
            self._gen_id += 1
            self._req_seq += 1
            req_id = self._req_seq
            self._cancel_event.set()
            self._cancel_event = threading.Event()
            while not self._queue.empty():
                try:
                    self._queue.get_nowait()
                except queue.Empty:
                    break
            self.player.stop()
            gid = self._gen_id
            cancel_ev = self._cancel_event
        self._queue.put(("play_wav", gid, req_id, cancel_ev, str(wav_path), meta.get("emotion", emotion), "ja"))
        return True

    def stop(self):
        """立即停止当前朗读并丢弃未播队列。"""
        with self._gen_lock:
            self._gen_id += 1
            self._cancel_event.set()
            self._cancel_event = threading.Event()
            while not self._queue.empty():
                try:
                    self._queue.get_nowait()
                except queue.Empty:
                    break
        self.player.stop()
        if self._speaking:
            self._emit_state(False, "", "", phase="idle", req_id=0, completed=False)

    def shutdown(self):
        self._shutdown_flag = True
        self.stop()
        self._queue.put(("quit", -1, 0, threading.Event(), "", "", "zh"))
        self.player.close()
        self.gsv_manager.stop()

    def warmup_local_gsv(
        self,
        target_lang: str = "",
        cancel_ev: Optional[threading.Event] = None,
    ) -> tuple[bool, float]:
        """对已在线的本地 GPT-SoVITS 执行一次静默 GPU/G2P 预热，消除首次提问文字出完后的卡顿。"""
        cfg = dict(self._cfg)
        if str(cfg.get("tts_provider") or "gpt_sovits").strip().lower() != "gpt_sovits":
            return False, 0.0
        url = str(cfg.get("tts_gsv_url") or "http://127.0.0.1:9880").rstrip("/")
        if not self.gsv_manager.is_running(url):
            return False, 0.0
        ref_audio, ref_text, ref_lang = self._resolve_gsv_ref("neutral", cfg)
        lg = normalize_tts_language(target_lang or str(cfg.get("tts_language") or "zh"))
        ok, dt = self.gsv_manager.warmup(
            url=url,
            ref_audio=ref_audio,
            ref_text=ref_text,
            ref_lang=ref_lang,
            target_lang=lg,
            cancel_ev=cancel_ev,
        )
        if ok:
            self._last_gsv_activity_ts = time.monotonic()
        return ok, dt

    def start_local_gsv(
        self,
        cancel_ev: Optional[threading.Event] = None,
        force_apply_weights: bool = False,
    ) -> tuple[bool, str]:
        ok, msg = self.gsv_manager.start(
            gsv_root=str(self._cfg.get("tts_gsv_root") or ""),
            url=str(self._cfg.get("tts_gsv_url") or "http://127.0.0.1:9880"),
            gpt_weights=str(self._cfg.get("tts_gsv_gpt_weights") or ""),
            sovits_weights=str(self._cfg.get("tts_gsv_sovits_weights") or ""),
            cancel_ev=cancel_ev,
            force_apply_weights=force_apply_weights,
        )
        if ok:
            # 启动成功后顺手完成一次静默 CUDA Graph + 目标语种 G2P 预热，避免首次提问再卡 5–10 秒
            if cancel_ev is None or not cancel_ev.is_set():
                w_ok, w_dt = self.warmup_local_gsv(cancel_ev=cancel_ev)
                if w_ok and w_dt > 0.05:
                    msg = f"{msg} · 预热完成({w_dt:.1f}s)"
            self._last_gsv_activity_ts = time.monotonic()
            self._high_mem_streak = 0
        return ok, msg

    def stop_local_gsv(self, include_external: bool = True) -> bool:
        self.stop()
        stopped = self.gsv_manager.stop(
            url=str(self._cfg.get("tts_gsv_url") or "http://127.0.0.1:9880"),
            gsv_root=str(self._cfg.get("tts_gsv_root") or ""),
            include_external=include_external,
        )
        self._high_mem_streak = 0
        if stopped:
            self.gsv_manager._hibernated = True
        return stopped

    def touch_activity(self):
        """刷新语音活跃时间，防止用户正在打字/思考时被误判为空闲超时。"""
        self._last_gsv_activity_ts = time.monotonic()

    def is_local_gsv_running(self) -> bool:
        return self.gsv_manager.is_running(str(self._cfg.get("tts_gsv_url") or "http://127.0.0.1:9880"))

    def is_local_gsv_starting(self) -> bool:
        return self.gsv_manager.is_starting

    def can_auto_wake_local_gsv(self, cfg: dict | None = None) -> bool:
        """判断是否允许在模型离线时自动按需拉起（默认关闭，严格仅在打开语音键时拉起）。"""
        c = cfg if cfg is not None else self._cfg
        if str(c.get("tts_provider") or "gpt_sovits").strip().lower() != "gpt_sovits":
            return False
        on_demand = bool(c.get("tts_gsv_on_demand_wake", False))
        if not on_demand:
            return False
        root = Path(str(c.get("tts_gsv_root") or "").strip())
        return bool(str(c.get("tts_gsv_root") or "").strip()) and (root / "runtime" / "python.exe").exists() and (root / "api_v2.py").exists()

    def check_idle_unload(self, now: float | None = None) -> bool:
        """巡检本地 GPT-SoVITS：长时间闲置 或 系统物理/提交内存持续过高时，自动停止模型并同步关闭语音开关。"""
        cfg = dict(self._cfg)
        if str(cfg.get("tts_provider") or "gpt_sovits").strip().lower() != "gpt_sovits":
            self._high_mem_streak = 0
            return False
        if self._speaking or not self._queue.empty() or self.gsv_manager.is_starting:
            return False
        url = str(cfg.get("tts_gsv_url") or "http://127.0.0.1:9880")
        if not self.gsv_manager.is_managed_alive() and not self.gsv_manager.is_running(url):
            self._high_mem_streak = 0
            return False

        cur = time.monotonic() if now is None else float(now)
        idle_mins = int(cfg.get("tts_gsv_idle_unload_minutes") if cfg.get("tts_gsv_idle_unload_minutes") is not None else 30)
        mem_limit = int(cfg.get("tts_gsv_mem_guard_percent") if cfg.get("tts_gsv_mem_guard_percent") is not None else 95)

        reason = ""
        notice = ""

        # 触发条件 1：长时间未使用
        if idle_mins > 0 and (cur - self._last_gsv_activity_ts) >= idle_mins * 60.0:
            reason = "idle"
            notice = f"💤 语音已空闲超过 {idle_mins} 分钟，已自动关闭语音开关并释放本地模型内存与显存"

        # 触发条件 2：系统物理内存或提交内存持续过高（含启动 120s 缓冲期 + 连续 3 次确认防误杀）
        if not reason and mem_limit > 0:
            ram_pct, commit_pct, _, _ = self._mem_reader()
            high_now = (ram_pct >= float(mem_limit)) or (commit_pct >= float(mem_limit))
            emergency = (ram_pct >= 98.0) or (commit_pct >= 98.0)
            started_at = self.gsv_manager.started_at
            in_grace = started_at > 0.0 and (cur - started_at) < 120.0
            if high_now and (not in_grace or emergency):
                self._high_mem_streak += 1
            else:
                self._high_mem_streak = 0

            need_streak = 2 if emergency else 3
            if self._high_mem_streak >= need_streak:
                reason = "memory"
                notice = (
                    f"🛡️ 检测到系统内存/提交内存占用过高（物理 {ram_pct:.0f}% · 提交 {commit_pct:.0f}%），"
                    f"已自动关闭语音开关并释放本地模型"
                )

        if not reason:
            return False

        stopped = self.gsv_manager.stop(
            url=url,
            gsv_root=str(cfg.get("tts_gsv_root") or ""),
            include_external=True,
        )
        if stopped:
            self.gsv_manager._hibernated = True
            self._enabled = False
            self._cfg["tts_enabled"] = False
            self._high_mem_streak = 0
            self._last_auto_off_reason = reason
            log.info("本地 GPT-SoVITS 触发自动关闭(%s)：%s", reason, notice)
            self._emit_state(False, reason, notice, phase="auto_off", req_id=0, completed=False)
        return stopped

    def test_connection(self, override_cfg: dict | None = None) -> tuple[bool, str]:
        """测试当前所选 TTS 后端的连通性与配置完整性。"""
        cfg = dict(self._cfg)
        if override_cfg:
            cfg.update(override_cfg)
        provider = str(cfg.get("tts_provider") or "gpt_sovits").strip().lower()

        if provider == "gpt_sovits":
            url = str(cfg.get("tts_gsv_url") or "http://127.0.0.1:9880").strip()
            host, port = _parse_host_port(url)
            if _is_port_open(host, port, timeout=1.0):
                refs = sum(1 for e in self.ref_bank.list_emotions() if e.get("exists"))
                return True, f"本地 GPT-SoVITS 在线（{host}:{port}），已加载 {refs} 种真白情绪参考音"
            root = Path(str(cfg.get("tts_gsv_root") or "").strip())
            if (root / "api_v2.py").exists():
                return False, f"端口 {host}:{port} 未启动（可点击「启动本地服务」一键拉起）"
            return False, f"无法连接 {host}:{port}，且未找到本地 GPT-SoVITS 目录"

        if provider == "gemini":
            key = str(cfg.get("tts_gemini_api_key") or "").strip()
            model = str(cfg.get("tts_gemini_model") or "gemini-2.5-flash-preview-tts").strip()
            base = str(cfg.get("tts_gemini_base_url") or "https://generativelanguage.googleapis.com").rstrip("/")
            if not key:
                return False, "请先填写 Google AI Studio API Key（可用 Pro 每月 $10 额度或免费层）"
            try:
                req = urllib.request.Request(f"{base}/v1beta/models/{urllib.parse.quote(model)}?key={urllib.parse.quote(key)}")
                with urllib.request.urlopen(req, timeout=10) as r:
                    if r.status == 200:
                        return True, f"Gemini TTS 接口连通正常（模型：{model}）"
                    return False, f"HTTP {r.status}"
            except urllib.error.HTTPError as e:
                return False, f"Gemini 接口返回 HTTP {e.code}，请检查 API Key 或模型名称"
            except Exception as exc:
                return False, f"连接 Gemini 失败（请检查代理/网络）：{exc}"

        if provider == "openai":
            base = str(cfg.get("tts_openai_base_url") or "").rstrip("/")
            key = str(cfg.get("tts_openai_api_key") or "").strip()
            if not base:
                return False, "请先填写兼容 TTS 的 Base URL（如 https://api.siliconflow.cn/v1）"
            try:
                headers = {"Authorization": f"Bearer {key}"} if key else {}
                req = urllib.request.Request(f"{base}/models", headers=headers)
                with urllib.request.urlopen(req, timeout=8) as r:
                    return True, f"兼容 TTS 服务连通正常（HTTP {r.status}）"
            except urllib.error.HTTPError as e:
                # 某些纯 TTS 代理无 /models，404/405 但网络通说明地址可达
                if e.code in (401, 403):
                    return False, f"鉴权失败（HTTP {e.code}），请检查 API Key"
                return True, f"服务可达（/models 返回 {e.code}，可直接点击试听验证 /audio/speech）"
            except Exception as exc:
                return False, f"连接失败：{exc}"

        return False, f"未知 TTS 后端：{provider}"

    # ---- 短句本地 WAV 缓存 ----
    def _cache_key(self, text: str, emotion: str, target_lang: str, cfg: dict) -> str:
        provider = str(cfg.get("tts_provider") or "gpt_sovits")
        speed = f"{float(cfg.get('tts_speed') or 1.0):.2f}"
        emo_style = str(cfg.get("tts_emotion_style") or "balanced")
        if provider == "gpt_sovits":
            sig = f"gsv3|{target_lang}|{cfg.get('tts_gsv_sovits_weights')}|{emotion}|{emo_style}|{cfg.get('tts_gsv_ref_audio')}|{speed}|{text}"
        elif provider == "gemini":
            sig = f"gem2|{target_lang}|{cfg.get('tts_gemini_model')}|{cfg.get('tts_gemini_voice')}|{emotion}|{text}"
        else:
            sig = f"oai2|{target_lang}|{cfg.get('tts_openai_model')}|{cfg.get('tts_openai_voice')}|{speed}|{text}"
        return hashlib.sha1(sig.encode("utf-8")).hexdigest()[:20]

    def _prune_cache(self, max_files: int = 80):
        try:
            if not self.cache_dir.exists():
                return
            files = sorted(self.cache_dir.glob("*.wav"), key=lambda p: p.stat().st_mtime, reverse=True)
            for old in files[max_files:]:
                old.unlink(missing_ok=True)
        except Exception:
            pass

    def cache_stats(self) -> tuple[int, int]:
        if not self.cache_dir.exists():
            return 0, 0
        files = list(self.cache_dir.glob("*.wav"))
        total_b = sum(p.stat().st_size for p in files if p.exists())
        return len(files), int(round(total_b / 1024))

    def clear_cache(self) -> int:
        if not self.cache_dir.exists():
            return 0
        removed = 0
        for p in list(self.cache_dir.glob("*.wav")):
            try:
                p.unlink(missing_ok=True)
                removed += 1
            except OSError:
                pass
        return removed

    # ---- 后台工作线程 ----
    def _worker_loop(self):
        while not self._shutdown_flag:
            try:
                task = self._queue.get(timeout=0.5)
            except queue.Empty:
                now = time.monotonic()
                if now - self._last_idle_check_ts >= 15.0:
                    self._last_idle_check_ts = now
                    try:
                        self.check_idle_unload(now)
                    except Exception as exc:
                        log_swallowed("tts.idle_unload", exc)
                continue
            kind, gid, req_id, cancel_ev, payload, emo, target_lang = task
            if kind == "quit":
                break
            if cancel_ev.is_set():
                continue
            try:
                if kind == "play_wav":
                    self._play_wav_file(Path(payload), emo, cancel_ev, req_id=req_id)
                elif kind == "speak":
                    self._execute_speak(payload, emo, cancel_ev, target_lang=target_lang, req_id=req_id)
            except Exception as exc:
                log_swallowed("tts.worker", exc)
                self._emit_state(False, "", "", phase="idle", req_id=req_id, completed=False)

    def _play_wav_file(
        self,
        wav_path: Path,
        emotion: str,
        cancel_ev: threading.Event,
        req_id: int = 0,
        spoken_text: str = "",
        lang: str = "",
    ):
        if not wav_path.exists() or cancel_ev.is_set():
            self._emit_state(False, emotion, "", phase="idle", req_id=req_id, completed=False)
            return
        completed = False
        try:
            with wave.open(str(wav_path), "rb") as wf:
                sr = wf.getframerate()
                ch = wf.getnchannels()
                bits = wf.getsampwidth() * 8
                if not self.player.open(sr, ch, bits):
                    return
                self._emit_state(
                    True,
                    emotion,
                    wav_path.name,
                    phase="playing",
                    req_id=req_id,
                    spoken_text=spoken_text,
                    lang=lang,
                )
                frame_chunk = max(1024, sr // 10)  # 100ms 块
                while not cancel_ev.is_set():
                    data = wf.readframes(frame_chunk)
                    if not data:
                        break
                    self.player.write(data)
            self.player.wait_drain(cancel_ev)
            completed = not cancel_ev.is_set()
        finally:
            self.player.close()
            self._emit_state(False, emotion, "", phase="idle", req_id=req_id, completed=completed)

    def _prepare_spoken_text_and_lang(self, text: str, target_lang: str, cfg: dict) -> tuple[str, str]:
        """根据目标播报语言（zh / ja / en）决定实际送入引擎的文本与 text_lang。"""
        lang = normalize_tts_language(target_lang)
        detected = detect_text_language(text)
        if lang == "zh":
            out_lang = detected if detected in ("ja", "en") else "zh"
            return clean_text_for_tts(text, lang=out_lang) or text, out_lang

        if detected == lang:
            norm = clean_text_for_tts(text, lang=lang) or text
            # 英语模式若仍夹杂汉字，回退 auto 防止纯英文 G2P 直接丢字
            if lang == "en" and re.search(r"[\u4e00-\u9fff\u3040-\u30ff]", norm):
                return norm, "auto"
            return norm, lang

        # 若开启自动意译，优先查缓存 -> 调用在线 LLM 意译 -> 离线常用短语字典 -> 安全回退 auto
        if bool(cfg.get("tts_auto_translate", True)):
            ck = (lang, text)
            if ck in self._trans_cache:
                cached = self._trans_cache[ck]
                return cached, ("auto" if lang == "en" and re.search(r"[\u4e00-\u9fff]", cached) else lang)

            if callable(self._translator):
                try:
                    translated = clean_text_for_tts(self._translator(text, lang) or "", lang=lang)
                    if translated and detect_text_language(translated) == lang:
                        if len(self._trans_cache) > 200:
                            self._trans_cache.clear()
                        self._trans_cache[ck] = translated
                        out_lg = "auto" if lang == "en" and re.search(r"[\u4e00-\u9fff]", translated) else lang
                        return translated, out_lg
                except Exception as exc:
                    log_swallowed("tts.translate", exc)

            for pat, ja_line, en_line in _OFFLINE_PHRASE_TRANS:
                if re.search(pat, text):
                    out = clean_text_for_tts(ja_line if lang == "ja" else en_line, lang=lang)
                    self._trans_cache[ck] = out
                    return out, lang

        # 离线且无法翻译的中文文本送入 GPT-SoVITS 时走 auto，防止强行按日语读汉字乱码
        return text, "auto"

    def _execute_speak(
        self,
        text: str,
        emotion: str,
        cancel_ev: threading.Event,
        target_lang: str = "",
        req_id: int = 0,
    ):
        cfg = dict(self._cfg)
        lang = normalize_tts_language(target_lang or str(cfg.get("tts_language") or "zh"))
        cache_on = bool(cfg.get("tts_cache_enabled", True)) and len(text) <= 45
        cache_path = self.cache_dir / f"{self._cache_key(text, emotion, lang, cfg)}.wav"

        if cache_on and cache_path.exists():
            try:
                os.utime(cache_path, None)
            except OSError:
                pass
            cached_spoken = self._trans_cache.get((lang, text), text if detect_text_language(text) == lang else "")
            self._play_wav_file(
                cache_path,
                emotion,
                cancel_ev,
                req_id=req_id,
                spoken_text=cached_spoken,
                lang=lang,
            )
            return

        provider = str(cfg.get("tts_provider") or "gpt_sovits").strip().lower()
        # 阶段 1：正在合成（尚未出声，让气泡等真实第一包音频到来再同步显现）
        self._emit_state(False, emotion, text, phase="synthesizing", req_id=req_id, lang=lang)
        recorded_pcm = bytearray()
        audio_fmt = [32000, 1, 16]
        opened = False
        completed_cleanly = False
        spoken_text = text

        try:
            if provider == "gpt_sovits":
                self._last_gsv_activity_ts = time.monotonic()
                spoken_text, gsv_lang = self._prepare_spoken_text_and_lang(text, lang, cfg)
                stream = self._stream_gpt_sovits(spoken_text, emotion, gsv_lang, cfg, cancel_ev)
            elif provider == "gemini":
                stream = self._stream_gemini_tts(text, emotion, lang, cfg, cancel_ev)
            elif provider == "openai":
                spoken_text, _ = self._prepare_spoken_text_and_lang(text, lang, cfg)
                stream = self._stream_openai_tts(spoken_text, emotion, cfg, cancel_ev)
            else:
                return

            for sr, ch, bits, pcm_chunk in stream:
                if cancel_ev.is_set():
                    break
                if not opened:
                    audio_fmt = [sr, ch, bits]
                    if not self.player.open(sr, ch, bits):
                        break
                    opened = True
                    # 阶段 2：首包音频已到达扬声器，立刻广播 playing 与桌宠气泡同步！
                    self._emit_state(
                        True,
                        emotion,
                        text,
                        phase="playing",
                        req_id=req_id,
                        spoken_text=spoken_text,
                        lang=lang,
                    )
                self.player.write(pcm_chunk)
                if cache_on and len(recorded_pcm) < 4 * 1024 * 1024:
                    recorded_pcm.extend(pcm_chunk)

            if opened and not cancel_ev.is_set():
                self.player.wait_drain(cancel_ev)
                completed_cleanly = not cancel_ev.is_set()
        finally:
            self.player.close()
            if provider == "gpt_sovits":
                self._last_gsv_activity_ts = time.monotonic()
            self._emit_state(False, emotion, "", phase="idle", req_id=req_id, completed=completed_cleanly, lang=lang)

        if cache_on and completed_cleanly and len(recorded_pcm) > 2048:
            try:
                max_d, _, _ = detect_pcm_drone(bytes(recorded_pcm), audio_fmt[0], min_drone_sec=0.78)
                if max_d < 0.78:
                    self.cache_dir.mkdir(parents=True, exist_ok=True)
                    with wave.open(str(cache_path), "wb") as wf:
                        wf.setnchannels(audio_fmt[1])
                        wf.setsampwidth(audio_fmt[2] // 8)
                        wf.setframerate(audio_fmt[0])
                        wf.writeframes(bytes(recorded_pcm))
                    self._prune_cache()
            except Exception as exc:
                log_swallowed("tts.cache_write", exc)

    # ---- 后端 1：本地 GPT-SoVITS 流式推理（智能分句 + 稳定采样 + 漏句/失控自动重试 + 停顿压紧） ----
    def _resolve_gsv_ref(self, emotion: str, cfg: dict) -> tuple[str, str, str]:
        use_emo = bool(cfg.get("tts_emotion_mapping", True))
        custom_audio = str(cfg.get("tts_gsv_ref_audio") or "").strip()
        custom_text = str(cfg.get("tts_gsv_ref_text") or "").strip()
        custom_lang = str(cfg.get("tts_gsv_ref_lang") or "ja").strip()

        if not use_emo:
            if custom_audio and Path(custom_audio).exists():
                return custom_audio, custom_text, custom_lang
            meta_n = self.ref_bank.get("neutral")
            if meta_n and meta_n.get("exists"):
                return str(meta_n["path"]), str(meta_n["text"]), str(meta_n["lang"] or "ja")
            return "", "", "ja"

        meta = self.ref_bank.get(emotion)
        if meta and meta.get("exists"):
            return str(meta["path"]), str(meta["text"]), str(meta["lang"] or "ja")

        if custom_audio and Path(custom_audio).exists():
            return custom_audio, custom_text, custom_lang
        return "", "", "ja"

    def _fetch_gsv_wav(
        self,
        url: str,
        text: str,
        text_lang: str,
        ref_audio: str,
        ref_text: str,
        ref_lang: str,
        speed: float,
        *,
        split_method: str = "cut0",
        streaming_mode: int = 0,
        top_k: int = 15,
        top_p: float = 1.0,
        temperature: float = 0.95,
        repetition_penalty: float = 1.45,
        fragment_interval: float = 0.12,
        seed: int = -1,
        use_cuda_graph: bool = True,
        cancel_ev: Optional[threading.Event] = None,
    ) -> tuple[int, int, int, bytes]:
        """向本地 GPT-SoVITS 发起单次推理并完整读取 PCM（供整句质量校验与停顿压紧使用）。"""
        payload = {
            "text": text,
            "text_lang": text_lang or "zh",
            "ref_audio_path": ref_audio,
            "prompt_text": ref_text,
            "prompt_lang": ref_lang,
            "text_split_method": split_method,
            "batch_size": 1,
            "media_type": "wav",
            "streaming_mode": streaming_mode,
            "speed_factor": speed,
            "top_k": top_k,
            "top_p": top_p,
            "temperature": temperature,
            "repetition_penalty": repetition_penalty,
            "fragment_interval": fragment_interval,
            "seed": seed,
            "parallel_infer": True,
            "use_cuda_graph": bool(use_cuda_graph),
        }
        req = urllib.request.Request(
            f"{url}/tts",
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        raw = bytearray()
        with urllib.request.urlopen(req, timeout=60) as resp:
            while cancel_ev is None or not cancel_ev.is_set():
                chunk = resp.read(8192)
                if not chunk:
                    break
                raw.extend(chunk)
        if not raw or len(raw) < 44:
            return 32000, 1, 16, b""
        sr, ch, bits, data_off = parse_wav_header(bytes(raw))
        pcm = bytes(raw[data_off:])
        if len(pcm) % 2 == 1:
            pcm = pcm[:-1]
        return sr, ch, bits, pcm

    @staticmethod
    def _expected_speech_bounds(sent: str, lang: str, speed: float) -> tuple[float, float]:
        """估算合理发声时长下限（检出早停漏句）与上限（检出拖音/失控循环）。"""
        lg = normalize_tts_language(lang) if lang != "auto" else detect_text_language(sent)
        spd = max(0.6, float(speed or 1.0))
        if lg == "en":
            words = len(re.findall(r"[A-Za-z0-9']+", sent))
            min_s = max(0.35, min(2.2, words * 0.13)) if words >= 3 else 0.0
            max_s = max(5.2, (words * 0.62 + 2.2) / spd)
            return min_s / spd, max_s
        chars = len(re.findall(r"[\u4e00-\u9fff\u3040-\u30ffA-Za-z0-9]", sent))
        min_s = max(0.35, min(2.0, chars * 0.08)) if chars >= 6 else 0.0
        max_s = max(4.8, (chars * 0.36 + 2.0) / spd)
        return min_s / spd, max_s

    def _stream_gpt_sovits(
        self, text: str, emotion: str, text_lang: str, cfg: dict, cancel_ev: threading.Event
    ) -> Iterator[tuple[int, int, int, bytes]]:
        url = str(cfg.get("tts_gsv_url") or "http://127.0.0.1:9880").rstrip("/")
        ref_audio, ref_text, ref_lang = self._resolve_gsv_ref(emotion, cfg)
        if not ref_audio:
            log.warning("GPT-SoVITS 缺少有效参考音频，跳过本次朗读")
            return

        mode = int(cfg.get("tts_gsv_streaming_mode") if cfg.get("tts_gsv_streaming_mode") is not None else 1)
        speed = max(0.6, min(1.6, float(cfg.get("tts_speed") or 1.0)))

        # 若用户刚点开语音键、模型仍在启动收尾，平滑等待其就绪；仅显式开启按需唤醒时才在离线时主动拉起
        woke_attempted = False
        if self.gsv_manager.is_starting and not self.gsv_manager.is_running(url):
            woke_attempted = True
            if not self.gsv_manager.wait_until_ready(url, cancel_ev=cancel_ev) or cancel_ev.is_set():
                return
            self._last_gsv_activity_ts = time.monotonic()
        elif not self.gsv_manager.is_running(url) and self.can_auto_wake_local_gsv(cfg):
            woke_attempted = True
            log.info("本地 GPT-SoVITS 当前离线且开启了按需唤醒，正在后台拉起…")
            ok_wake, msg_wake = self.gsv_manager.start(
                gsv_root=str(cfg.get("tts_gsv_root") or ""),
                url=url,
                gpt_weights=str(cfg.get("tts_gsv_gpt_weights") or ""),
                sovits_weights=str(cfg.get("tts_gsv_sovits_weights") or ""),
                cancel_ev=cancel_ev,
            )
            if not ok_wake or cancel_ev.is_set():
                log.warning("按需唤醒本地 GPT-SoVITS 未完成：%s", msg_wake)
                return
            self._last_gsv_activity_ts = time.monotonic()

        # 模式 1（默认推荐）：客户端按完整语义句切分 + cut0 防塌缩采样 + 拖音/漏句声学质检与多路重试 + 停顿/残余拖音压紧
        # 实测证明：GPT-SoVITS Accel 中过低 temperature+top_p 会把采样压成近贪心并诱发超长拖音；
        # 保持 top_p=1.0、top_k=15、temperature=0.95、repetition_penalty=1.45 可将拖音率从 ~33% 压至近 0%。
        if mode == 1:
            sentences = split_sentences_for_tts(text, text_lang)
            for idx, raw_sent in enumerate(sentences):
                if cancel_ev.is_set():
                    return
                sent = _prepare_gsv_chunk_text(raw_sent, text_lang)
                if not sent:
                    continue
                min_s, max_s = self._expected_speech_bounds(sent, text_lang, speed)

                def _score_candidate(c_pcm: bytes, c_sr: int):
                    if not c_pcm:
                        return (2, 99.0, 99.0, 99.0), 0.0, 0.0, 0, 0.0, 0.0
                    c_act, c_tot, c_pk = _measure_pcm_speech(c_pcm, c_sr)
                    c_maxd, c_totd, _ = detect_pcm_drone(c_pcm, c_sr) if c_pk > 30 else (0.0, 0.0, [])
                    bad_drone = c_pk > 30 and (c_maxd >= 0.72 or c_totd >= 1.10)
                    bad_bounds = c_pk > 30 and (c_act < min_s or c_tot > max_s)
                    tier = 0 if (not bad_drone and not bad_bounds) else (1 if not bad_drone else 2)
                    excess = max(0.0, c_tot - max_s) + max(0.0, min_s - c_act) * 2.0
                    return (tier, c_totd, c_maxd, excess), c_act, c_tot, c_pk, c_maxd, c_totd

                try:
                    sr, ch, bits, pcm = self._fetch_gsv_wav(
                        url,
                        sent,
                        text_lang,
                        ref_audio,
                        ref_text,
                        ref_lang,
                        speed,
                        split_method="cut0",
                        streaming_mode=0,
                        top_k=15,
                        top_p=1.0,
                        temperature=0.95,
                        repetition_penalty=1.45,
                        fragment_interval=0.12,
                        use_cuda_graph=True,
                        cancel_ev=cancel_ev,
                    )
                except urllib.error.URLError as exc:
                    if not woke_attempted and self.can_auto_wake_local_gsv(cfg) and not cancel_ev.is_set():
                        woke_attempted = True
                        log.info("本地 GPT-SoVITS 未运行，正在按需自动拉起…")
                        ok_wake, _ = self.gsv_manager.start(
                            gsv_root=str(cfg.get("tts_gsv_root") or ""),
                            url=url,
                            gpt_weights=str(cfg.get("tts_gsv_gpt_weights") or ""),
                            sovits_weights=str(cfg.get("tts_gsv_sovits_weights") or ""),
                            cancel_ev=cancel_ev,
                        )
                        if ok_wake and not cancel_ev.is_set():
                            self._last_gsv_activity_ts = time.monotonic()
                            try:
                                sr, ch, bits, pcm = self._fetch_gsv_wav(
                                    url,
                                    sent,
                                    text_lang,
                                    ref_audio,
                                    ref_text,
                                    ref_lang,
                                    speed,
                                    split_method="cut0",
                                    streaming_mode=0,
                                    top_k=15,
                                    top_p=1.0,
                                    temperature=0.95,
                                    repetition_penalty=1.45,
                                    fragment_interval=0.12,
                                    use_cuda_graph=True,
                                    cancel_ev=cancel_ev,
                                )
                            except Exception as exc2:
                                log_swallowed("tts.gpt_sovits.sent_after_wake", exc2)
                                continue
                        else:
                            log_swallowed("tts.gpt_sovits.sent", exc)
                            return
                    else:
                        log_swallowed("tts.gpt_sovits.sent", exc)
                        continue
                except Exception as exc:
                    log_swallowed("tts.gpt_sovits.sent", exc)
                    continue
                if cancel_ev.is_set():
                    return

                best_score, active_sec, total_sec, peak, max_d, tot_d = _score_candidate(pcm, sr)
                if best_score[0] > 0 and not cancel_ev.is_set():
                    log.warning(
                        "GPT-SoVITS 检出异常/拖音(act=%.2fs tot=%.2fs drone=%.2fs/%.2fs range=[%.2f,%.2f])，自动换参重试: %s",
                        active_sec,
                        total_sec,
                        max_d,
                        tot_d,
                        min_s,
                        max_s,
                        sent[:24],
                    )
                    n_ref, n_txt, n_lang = self._resolve_gsv_ref("neutral", cfg)
                    h_ref, h_txt, h_lang = self._resolve_gsv_ref("happy", cfg)
                    retry1_ref = (n_ref, n_txt, n_lang) if (emotion in _DRAMATIC_EMOTIONS and n_ref) else (ref_audio, ref_text, ref_lang)
                    retry2_ref = (h_ref, h_txt, h_lang) if (retry1_ref[0] == n_ref and h_ref) else (n_ref or ref_audio, n_txt or ref_text, n_lang or ref_lang)
                    retry_plans = [
                        (retry1_ref, dict(top_k=18, top_p=1.0, temperature=1.0, repetition_penalty=1.55, use_cuda_graph=True)),
                        (retry2_ref, dict(top_k=15, top_p=1.0, temperature=0.95, repetition_penalty=1.60, use_cuda_graph=False)),
                    ]
                    for (r_ref, r_txt, r_lang), r_opts in retry_plans:
                        if cancel_ev.is_set() or best_score[0] == 0:
                            break
                        try:
                            r_sr, r_ch, r_bits, r_pcm = self._fetch_gsv_wav(
                                url,
                                sent,
                                text_lang,
                                r_ref,
                                r_txt,
                                r_lang,
                                speed,
                                split_method="cut0",
                                streaming_mode=0,
                                fragment_interval=0.12,
                                seed=-1,
                                cancel_ev=cancel_ev,
                                **r_opts,
                            )
                            if r_pcm:
                                cand_score, _, _, c_pk, _, _ = _score_candidate(r_pcm, r_sr)
                                if cand_score < best_score:
                                    sr, ch, bits, pcm = r_sr, r_ch, r_bits, r_pcm
                                    best_score, peak = cand_score, c_pk
                        except Exception as exc:
                            log_swallowed("tts.gpt_sovits.retry", exc)

                if not pcm or cancel_ev.is_set():
                    continue
                if peak > 30:
                    pcm = trim_pcm_drones(pcm, sr)
                    pcm = compact_pcm_pauses(pcm, sr)
                    if idx < len(sentences) - 1:
                        gap_samples = int(sr * 0.12)
                        pcm = pcm + (b"\x00\x00" * gap_samples)

                chunk_target = max(4096, (sr * ch * (bits // 8)) // 12)
                chunk_target -= chunk_target % 2
                for off in range(0, len(pcm), chunk_target):
                    if cancel_ev.is_set():
                        return
                    yield sr, ch, bits, pcm[off : off + chunk_target]
            return

        # 模式 0（整段非流式）或模式 2（服务端块流式）：改用 cut2（凑 50 字切）+ 防拖音采样参数，不再使用碎切 cut5
        payload = {
            "text": text,
            "text_lang": text_lang or "zh",
            "ref_audio_path": ref_audio,
            "prompt_text": ref_text,
            "prompt_lang": ref_lang,
            "text_split_method": "cut2",
            "batch_size": 1,
            "media_type": "wav",
            "streaming_mode": mode,
            "speed_factor": speed,
            "top_k": 15,
            "top_p": 1.0,
            "temperature": 0.95,
            "repetition_penalty": 1.45,
            "fragment_interval": 0.14,
            "parallel_infer": True,
            "use_cuda_graph": True,
        }
        req = urllib.request.Request(
            f"{url}/tts",
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                if mode == 0:
                    raw = resp.read()
                    if len(raw) < 44 or cancel_ev.is_set():
                        return
                    sr, ch, bits, data_off = parse_wav_header(raw)
                    pcm = raw[data_off:]
                    if len(pcm) % 2 == 1:
                        pcm = pcm[:-1]
                    _, _, peak = _measure_pcm_speech(pcm, sr)
                    if peak > 30:
                        pcm = trim_pcm_drones(pcm, sr)
                        pcm = compact_pcm_pauses(pcm, sr)
                    chunk_target = max(4096, (sr * ch * (bits // 8)) // 12)
                    chunk_target -= chunk_target % 2
                    for off in range(0, len(pcm), chunk_target):
                        if cancel_ev.is_set():
                            return
                        yield sr, ch, bits, pcm[off : off + chunk_target]
                    return

                header_buf = bytearray()
                header_parsed = False
                sr, ch, bits = 32000, 1, 16
                pending = bytearray()
                chunk_target = 8192
                while not cancel_ev.is_set():
                    data = resp.read(4096)
                    if not data:
                        break
                    if not header_parsed:
                        header_buf.extend(data)
                        if len(header_buf) < 44:
                            continue
                        sr, ch, bits, data_off = parse_wav_header(bytes(header_buf))
                        header_parsed = True
                        chunk_target = max(4096, (sr * ch * (bits // 8)) // 12)
                        pcm_init = bytes(header_buf[data_off:])
                        if pcm_init:
                            pending.extend(pcm_init)
                    else:
                        pending.extend(data)

                    if header_parsed and len(pending) >= chunk_target:
                        even = len(pending) - (len(pending) % 2)
                        if even > 0:
                            yield sr, ch, bits, bytes(pending[:even])
                            del pending[:even]

                if header_parsed and pending and not cancel_ev.is_set():
                    even = len(pending) - (len(pending) % 2)
                    if even > 0:
                        yield sr, ch, bits, bytes(pending[:even])
        except Exception as exc:
            log_swallowed("tts.gpt_sovits", exc)

    # ---- 后端 2：云端 Gemini Flash TTS（支持 Pro $10 月额度 / AI Studio Key） ----
    def _stream_gemini_tts(
        self, text: str, emotion: str, target_lang: str, cfg: dict, cancel_ev: threading.Event
    ) -> Iterator[tuple[int, int, int, bytes]]:
        api_key = str(cfg.get("tts_gemini_api_key") or "").strip()
        if not api_key or cancel_ev.is_set():
            return
        model = str(cfg.get("tts_gemini_model") or "gemini-2.5-flash-preview-tts").strip()
        voice = str(cfg.get("tts_gemini_voice") or "Aoede").strip()
        base = str(cfg.get("tts_gemini_base_url") or "https://generativelanguage.googleapis.com").rstrip("/")
        use_emo = bool(cfg.get("tts_emotion_mapping", True))
        emo_desc = GEMINI_EMOTION_DESC.get(emotion, "温柔自然的少女语气") if use_emo else "自然清晰的语气"
        lang = normalize_tts_language(target_lang)
        if lang == "ja":
            prompt_text = f"请用{emo_desc}，用自然口语日语朗读以下内容（若原文不是日语请直接意译成自然少女口语日语朗读，不要念原文）：{text}"
        elif lang == "en":
            prompt_text = f"请用{emo_desc}，用自然口语英语朗读以下内容（若原文不是英语请直接意译成自然口语英语朗读，不要念原文）：{text}"
        else:
            prompt_text = f"请用{emo_desc}，用自然中文朗读：{text}"

        body = {
            "contents": [{"parts": [{"text": prompt_text}]}],
            "generationConfig": {
                "responseModalities": ["AUDIO"],
                "speechConfig": {
                    "voiceConfig": {
                        "prebuiltVoiceConfig": {"voiceName": voice},
                    }
                },
            },
        }
        url = f"{base}/v1beta/models/{urllib.parse.quote(model)}:generateContent?key={urllib.parse.quote(api_key)}"
        req = urllib.request.Request(
            url,
            data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=35) as resp:
                raw_json = json.loads(resp.read().decode("utf-8"))
            if cancel_ev.is_set():
                return
            cands = raw_json.get("candidates") or []
            for cand in cands:
                parts = ((cand.get("content") or {}).get("parts")) or []
                for part in parts:
                    inline = part.get("inlineData") or part.get("inline_data")
                    if not inline or not inline.get("data"):
                        continue
                    mime = str(inline.get("mimeType") or inline.get("mime_type") or "")
                    audio_bytes = base64.b64decode(inline["data"])
                    if audio_bytes[:4] == b"RIFF":
                        sr, ch, bits, off = parse_wav_header(audio_bytes)
                        pcm = audio_bytes[off:]
                    else:
                        sr = parse_pcm_mime_rate(mime, default=24000)
                        ch, bits = 1, 16
                        pcm = audio_bytes
                    step = max(4800, (sr * ch * (bits // 8)) // 8)
                    for i in range(0, len(pcm), step):
                        if cancel_ev.is_set():
                            return
                        yield sr, ch, bits, pcm[i : i + step]
                    return
        except Exception as exc:
            log_swallowed("tts.gemini", exc)

    # ---- 后端 3：OpenAI 兼容 /audio/speech（OpenAI / 硅基流动 / Fish / Edge 代理等） ----
    def _stream_openai_tts(
        self, text: str, emotion: str, cfg: dict, cancel_ev: threading.Event
    ) -> Iterator[tuple[int, int, int, bytes]]:
        _ = emotion
        base = str(cfg.get("tts_openai_base_url") or "").rstrip("/")
        if not base or cancel_ev.is_set():
            return
        api_key = str(cfg.get("tts_openai_api_key") or "").strip()
        model = str(cfg.get("tts_openai_model") or "tts-1").strip()
        voice = str(cfg.get("tts_openai_voice") or "nova").strip()
        speed = max(0.5, min(2.0, float(cfg.get("tts_speed") or 1.0)))

        body = {
            "model": model,
            "voice": voice,
            "input": text,
            "speed": speed,
            "response_format": "wav",
        }
        headers = {"Content-Type": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        req = urllib.request.Request(
            f"{base}/audio/speech",
            data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=40) as resp:
                header_buf = bytearray()
                header_parsed = False
                sr, ch, bits = 24000, 1, 16
                pending = bytearray()
                chunk_target = 8192
                while not cancel_ev.is_set():
                    data = resp.read(4096)
                    if not data:
                        break
                    if not header_parsed:
                        header_buf.extend(data)
                        if len(header_buf) < 44:
                            continue
                        sr, ch, bits, off = parse_wav_header(bytes(header_buf))
                        header_parsed = True
                        chunk_target = max(4096, (sr * ch * (bits // 8)) // 12)
                        pending.extend(header_buf[off:])
                    else:
                        pending.extend(data)
                    if header_parsed and len(pending) >= chunk_target:
                        even = len(pending) - (len(pending) % 2)
                        if even > 0:
                            yield sr, ch, bits, bytes(pending[:even])
                            del pending[:even]
                if header_parsed and pending and not cancel_ev.is_set():
                    even = len(pending) - (len(pending) % 2)
                    if even > 0:
                        yield sr, ch, bits, bytes(pending[:even])
        except Exception as exc:
            log_swallowed("tts.openai", exc)
