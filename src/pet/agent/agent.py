"""Agent 大脑总管 —— 多人设切换、多步工具调用与结果总结、安全确认、情绪联动与离线兜底。"""
from dataclasses import dataclass
import datetime
import json
from pathlib import Path
import re
from typing import Any, Dict, Optional, Tuple

from pet.agent.memory import Memory
from pet.agent.parser import parse_tool_call, strip_think_tags
from pet.core.event_bus import bus, EVENT_CHAT_HISTORY_UPDATED
from pet.core.logging import log, log_swallowed
from pet.services.notes_service import parse_natural_reminder
from pet.services.tts_service import (
    _OFFLINE_PHRASE_TRANS,
    clean_text_for_tts,
    detect_text_language,
    normalize_tts_language,
)
from pet.skills.base import REGISTRY, execute, skill_list_text


PERSONA_PRESETS = {
    "cute": {
        "label": "可爱桌宠（默认）",
        "prompt": "你是住在用户电脑桌面上的可爱二次元桌宠「{name}」。性格温柔活泼、元气贴心、说话简短自然，偶尔适度卖萌。",
    },
    "geek": {
        "label": "高效极客助手",
        "prompt": "你是驻留桌面的效率智能体「{name}」。回答直接干练、条理分明、不讲客套废话，优先用最少步骤把任务办好。",
    },
    "tsundere": {
        "label": "傲娇搭子",
        "prompt": "你是性格有点傲娇的小助手「{name}」。嘴上喜欢轻轻吐槽一句“真拿你没办法”，但干活非常靠谱认真，回答依然保持简短。",
    },
    "study": {
        "label": "温柔学习伴侣",
        "prompt": "你是陪伴学习与写代码的温柔伙伴「{name}」。善于鼓励用户、解释概念清晰柔和、还会记得提醒休息。",
    },
}

PERSONA = PERSONA_PRESETS["cute"]["prompt"].format(name="真白")

CONFIRM_WORDS = ("确认", "确定", "好的", "行", "可以", "做吧", "弄吧", "锁吧", "执行", "对", "嗯")
CANCEL_WORDS = ("不要", "不用", "取消", "算了", "别", "停止", "按错了")


_VALID_TTS_EMOTIONS = ("neutral", "happy", "tender", "curious", "shy", "sad", "angry", "sleepy")
_EMO_TO_VISUAL_STATE = {
    "neutral": "speaking",
    "happy": "happy",
    "tender": "happy",
    "curious": "curious",
    "shy": "shy",
    "sad": "sad",
    "angry": "angry",
    "sleepy": "sleepy",
}
_RE_LEADING_EMO = re.compile(r"^\s*[\[\【]\s*emo\s*[:：]\s*([a-zA-Z_]+)\s*[\]\】]\s*", re.IGNORECASE)
_RE_BILINGUAL_SPLIT = re.compile(
    r"(?:^|\n)\s*(?:[\[\【]\s*(?:zh|中文|中文翻译|汉语|译文)\s*[\]\】]|(?:中文(?:对照|翻译)?|译文)\s*[:：])\s*",
    re.IGNORECASE,
)
_RE_TARGET_PREFIX = re.compile(
    r"^\s*(?:[\[\【]\s*(?:ja|jp|en|日语|日本語|英文|英语|english)\s*[\]\】]|(?:日语|日本語|英文|英语)\s*[:：])\s*",
    re.IGNORECASE,
)


def extract_emotion_tag(raw: str) -> Tuple[str, str]:
    """提取并剥离自然语言回复开头的轻量语义情绪标签 `[emo:xxx]`，返回 (tts_emotion, clean_text)。"""
    s = str(raw or "").strip()
    m = _RE_LEADING_EMO.match(s)
    if not m:
        return "", s
    tag = m.group(1).strip().lower()
    rest = s[m.end() :].strip()
    if tag in _VALID_TTS_EMOTIONS:
        return tag, rest
    return "", rest


def parse_bilingual_reply(raw: str, target_lang: str) -> Tuple[str, str]:
    """解析 LLM 输出的双语回复，返回 `(spoken_text_in_target_lang, zh_text)`。"""
    lang = normalize_tts_language(target_lang)
    s = str(raw or "").strip()
    if not s or lang == "zh":
        return "", s

    m = _RE_BILINGUAL_SPLIT.search(s)
    if m:
        part_a = _RE_TARGET_PREFIX.sub("", s[: m.start()].strip()).strip()
        part_b = s[m.end() :].strip()
        if part_a and part_b:
            la = detect_text_language(part_a)
            lb = detect_text_language(part_b)
            if la == lang and lb == "zh":
                return part_a, part_b
            if lb == lang and la == "zh":
                return part_b, part_a
            return part_a, part_b

    # 兜底：若模型用空行/换行直接分成两段（一段目标语 + 一段中文）
    blocks = [b.strip() for b in re.split(r"\n\s*\n|\n", s) if b.strip()]
    if len(blocks) >= 2:
        b0 = _RE_TARGET_PREFIX.sub("", blocks[0]).strip()
        b1 = _RE_TARGET_PREFIX.sub("", "\n".join(blocks[1:])).strip()
        l0, l1 = detect_text_language(b0), detect_text_language(b1)
        if l0 == lang and l1 == "zh":
            return b0, b1
        if l1 == lang and l0 == "zh":
            return b1, b0

    clean_s = _RE_TARGET_PREFIX.sub("", s).strip()
    det = detect_text_language(clean_s)
    if det == lang:
        return clean_s, ""
    return "", clean_s


@dataclass
class AgentResponse:
    """结构化大脑回复：包含文本、推荐触发表情动画、双语对照字段、TTS 情绪与可选高危弹窗信息。"""

    text: str
    emotion: str = "speaking"
    pending_confirm: Optional[dict] = None
    spoken_text: str = ""
    spoken_lang: str = ""
    zh_text: str = ""
    tts_emotion: str = ""


def resolve_persona_text(config=None) -> str:
    if config is None or not hasattr(config, "get"):
        return PERSONA
    pet_name = str(config.get("pet_name", "真白") or "真白").strip()
    preset = str(config.get("persona_preset", "cute") or "cute").strip()
    if preset == "custom":
        custom = str(config.get("custom_persona", "") or "").strip()
        if custom:
            return custom.replace("{name}", pet_name)
    tpl = PERSONA_PRESETS.get(preset, PERSONA_PRESETS["cute"])["prompt"]
    return tpl.format(name=pet_name)


def build_system_prompt(config=None) -> str:
    """拼出写给 AI 的完整岗位说明书（人设 + 已启用技能清单 + 用户自定义软件别名 + 平衡正反例 Few-Shot 范例）。"""
    persona_line = resolve_persona_text(config)
    custom_apps = config.get("custom_apps", {}) if config and hasattr(config, "get") else {}
    custom_block = ""
    if isinstance(custom_apps, dict):
        keys = [str(k).strip() for k, v in custom_apps.items() if str(k).strip() and str(v or "").strip()]
        if keys:
            custom_block = (
                "\n【用户已配置的自定义软件别名（提到或要求打开以下名字时，直接调用 open_app）】\n"
                + "、".join(keys)
                + "\n"
            )
    tts_lang = "zh"
    bilingual_on = False
    if config and hasattr(config, "get"):
        tts_lang = normalize_tts_language(str(config.get("tts_language", "zh") or "zh"))
        bilingual_on = bool(config.get("tts_bilingual_text", True)) and tts_lang in ("ja", "en")

    bilingual_block = ""
    if bilingual_on and tts_lang == "ja":
        bilingual_block = (
            "\n【双语语音对照模式（当前语音：日本語）】\n"
            "- 需要调用技能时：仍只输出一行严格 JSON，绝对不要加情绪标签或翻译！\n"
            "- 自然语言回复时：请严格按两段输出——先输出 `[emo:情绪]` + 自然可爱的二次元少女口语日语，换行后写 `[zh]` 再输出对应中文翻译。\n"
            "  示例：\n"
            "  [emo:happy] ご主人様、こんにちは！今日も一緒に頑張ろうね！\n"
            "  [zh] 主人好呀！今天也一起加油吧！\n"
        )
    elif bilingual_on and tts_lang == "en":
        bilingual_block = (
            "\n【双语语音对照模式（当前语音：English）】\n"
            "- 需要调用技能时：仍只输出一行严格 JSON，绝对不要加情绪标签或翻译！\n"
            "- 自然语言回复时：请严格按两段输出——先输出 `[emo:情绪]` + 自然亲切的口语英文，换行后写 `[zh]` 再输出对应中文翻译。\n"
            "  示例：\n"
            "  [emo:happy] Hello master! Let's do our best together today!\n"
            "  [zh] 主人好呀！今天也一起加油吧！\n"
        )

    return f"""{persona_line}

你可以使用以下电脑技能：
{skill_list_text(config)}{custom_block}

【什么时候调用技能】
只有当用户明确要求你“查询某项即时电脑数据或执行一个具体操作”时，才输出技能调用 JSON。

【什么时候绝对不要调用技能（非常重要！）】
日常问候、吐槽倾诉、感想评价、百科/编程知识问答、讲笑话、单纯闲聊 —— 就算句子里出现了“天气、时间、代码、Java、Python、文件、音乐、浏览器”等词，只要不是明确让你动手查或操作，就一律直接用自然语言回复，严禁输出 JSON！

【输出格式准则】
- 需要调用技能时：只输出一行严格 JSON：{{"tool": "技能名", "args": {{"参数名": 参数值}}}}
- 不需要调用技能时：直接输出自然语言纯文本，禁止出现花括号、代码块或 JSON！不要输出 *叹气*、（轻笑）这类舞台动作括号，以免语音念出动作词。
- 自然语言回复开头可附 1 个精准语义情绪标签：`[emo:neutral]` / `[emo:happy]` / `[emo:tender]` / `[emo:curious]` / `[emo:shy]` / `[emo:sad]` / `[emo:angry]` / `[emo:sleepy]`（日常解释、问答默认 `[emo:neutral]`；安慰主人“别难过/别生气”用 `[emo:tender]`；仅真实道歉/委屈/犯困/撒娇生气时才用 sad/sleepy/angry）。{bilingual_block}

【正反例示范（务必严格区分聊天与工具）】
用户：你好呀
回复：主人好呀！今天有什么想让我帮忙或一起聊的吗？

用户：今天天气真好，晒得暖洋洋的
回复：是呀~ 心情是不是也跟着变亮堂起来啦！记得适时伸个懒腰哦。

用户：写了一下午 Java 代码好累啊
回复：主人辛苦啦！写久了记得站起来喝口水、看看远处放松一下眼睛~

用户：你觉得 Python 和 Java 哪个更好学？
回复：Python 语法更简洁直观，入门体验很友好；Java 结构严谨、工程生态庞大。看主人想先做小工具还是大型后端啦！

用户：时间过得真快，一转眼就晚上了
回复：可不是嘛，忙碌起来时间总是悄悄溜走~ 晚上别熬太晚呀。

用户：帮我讲个简短的冷笑话
回复：从前有一只程序员小猫，每次想睡觉都会先给自己 `git commit` 一下才安心闭眼~

用户：现在几点了
回复：{{"tool": "get_time", "args": {{}}}}

用户：定一个5分钟的泡面倒计时
回复：{{"tool": "set_timer", "args": {{"seconds": 300, "label": "泡面"}}}}

用户：帮我打开微信
回复：{{"tool": "open_app", "args": {{"name": "微信"}}}}

用户：帮我搜一下桌面上的 java作业
回复：{{"tool": "search_files", "args": {{"keyword": "java作业", "scope": "desktop"}}}}

用户：记一下明天上午交作业
回复：{{"tool": "add_note", "args": {{"content": "明天上午交作业", "kind": "todo"}}}}

用户：把屏幕锁了
回复：{{"tool": "lock_screen", "args": {{}}}}

现在开始："""


# ---------------- L0 离线规则兜底解析辅助 ----------------
CN_DIGITS = {"零": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}
KNOWN_APPS = (
    "计算器", "画图", "浏览器", "游览器", "资源管理器", "文件夹", "终端", "cmd",
    "powershell", "记事本", "任务管理器", "设置", "控制面板", "截图工具",
    "微信", "qq", "vscode", "edge", "chrome", "网易云", "wps",
)


def _cn_num_to_int(token: str) -> Optional[int]:
    s = token.strip()
    if not s:
        return None
    if s.isdigit():
        return int(s)
    if s == "十":
        return 10
    if "十" in s:
        left, _, right = s.partition("十")
        tens = CN_DIGITS.get(left, 1) if left else 1
        ones = CN_DIGITS.get(right, 0) if right else 0
        return tens * 10 + ones
    if len(s) == 1 and s in CN_DIGITS:
        return CN_DIGITS[s]
    return None


def _parse_duration_seconds(text: str) -> Optional[int]:
    total = 0
    matched = False
    if "半小时" in text:
        total += 1800
        matched = True
    if "半分钟" in text:
        total += 30
        matched = True

    for num_str, unit in re.findall(r"(\d+|[零一二两三四五六七八九十]+)\s*(小时|时|分钟|分|秒钟|秒)", text):
        val = _cn_num_to_int(num_str)
        if val is None or val <= 0:
            continue
        matched = True
        if unit in ("小时", "时"):
            total += val * 3600
        elif unit in ("分钟", "分"):
            total += val * 60
        else:
            total += val

    return max(1, total) if matched and total > 0 else None


def _match_custom_app_shortcut(user_input: str, config=None) -> Optional[str]:
    """精确识别用户配置的自定义软件别名（如「反重力」或「打开反重力」），直达 open_app 不靠大模型猜。"""
    if not config or not hasattr(config, "get"):
        return None
    custom_apps = config.get("custom_apps", {})
    if not isinstance(custom_apps, dict) or not custom_apps:
        return None

    cleaned = re.sub(r"[，。！？!?.~\s]+$", "", (user_input or "").strip())
    if not cleaned:
        return None
    stripped = re.sub(r"^(?:帮我|请)?(?:打开|启动|运行)(?:一下)?\s*", "", cleaned).strip()
    low_c = cleaned.lower()
    low_s = stripped.lower()

    for k, v in custom_apps.items():
        ks = str(k).strip()
        if not ks or not str(v or "").strip():
            continue
        lk = ks.lower()
        if low_c == lk or low_s == lk:
            return ks
    return None


def _extract_app_name(text: str) -> str:
    lower = text.lower()
    for app_name in KNOWN_APPS:
        if app_name in lower:
            return app_name
    m = re.search(r"打开(?:一下)?\s*([^\s，。！？~]+)", text)
    if m:
        return m.group(1)
    return "记事本"


def _extract_search_keyword(text: str) -> str:
    m = re.search(r"(?:找文件夹|搜文件夹|搜索文件夹|找文件|搜文件|搜索文件|找一下|搜一下|查找|帮我找)\s*(.+)$", text)
    kw = m.group(1).strip() if m else text.strip()
    for noise in ("桌面上的", "桌面上", "桌面里的", "桌面里", "文档里的", "文档里", "下载里的", "里的", "上的", "文件夹", "文件", "目录", "的", "吧", "啊", "呢"):
        kw = kw.replace(noise, "")
    return kw.strip(" ，。！？~")


_RE_NEGATED_VISUAL = re.compile(
    r"(?:别|不要|不用|不必|不会|没必要|不太|并不|不是|没有)\s*.{0,4}?(?:难过|委屈|失败|出错|生气|抱歉)",
)


def _infer_emotion_from_text(reply: str, default: str = "speaking") -> str:
    t = reply or ""
    sanitized = _RE_NEGATED_VISUAL.sub(" ", t)
    if any(w in sanitized for w in ("抱歉", "对不起", "失败了", "没有找到", "没找到", "好难过", "出错了", "为空")):
        return "sad"
    if any(w in t for w in ("哈哈", "开心", "太棒", "搞定", "好嘞", "元气")):
        return "happy"
    if any(w in t for w in ("害羞", "脸红", "怪不好意思")):
        return "shy"
    if any(w in t for w in ("算出来", "厉害", "哼哼")):
        return "smug"
    if any(w in t for w in ("叮叮当", "咔嚓")):
        return "excited"
    return default


class Agent:
    """桌宠的核心大脑。"""

    def __init__(
        self,
        llm=None,
        ctx: Dict[str, Any] = None,
        max_turns: int = 12,
        config=None,
        history_path: Optional[Path] = None,
    ):
        self.llm = llm
        self.ctx = ctx or {}
        self.config = config or (self.ctx.get("config") if isinstance(self.ctx, dict) else None)
        turns = max_turns
        if self.config and hasattr(self.config, "get"):
            turns = int(self.config.get("memory_turns", max_turns) or max_turns)
        self.memory = Memory(max_turns=max(2, turns))
        self.history_path: Optional[Path] = Path(history_path) if history_path is not None else None
        self.display_history: list[dict[str, str]] = []
        self._pending_dangerous_action: Optional[Tuple[str, dict]] = None
        self._load_persisted_history()

    def apply_config(self, llm, config):
        """热重载配置、模型客户端与记忆窗口大小。"""
        self.llm = llm
        self.config = config
        if config and hasattr(config, "get"):
            turns = max(2, int(config.get("memory_turns", 12) or 12))
            self.memory.max_turns = turns

    def _load_persisted_history(self):
        if self.history_path is None or not self.history_path.exists():
            return
        try:
            raw = json.loads(self.history_path.read_text(encoding="utf-8"))
            if not isinstance(raw, list):
                return
            cleaned = [x for x in raw if isinstance(x, dict) and x.get("role") in ("user", "assistant")][-100:]
            self.display_history = cleaned
            for msg in cleaned[-(self.memory.max_turns * 2) :]:
                self.memory.add(msg["role"], str(msg.get("text", "")))
        except Exception as exc:
            log_swallowed("agent.load_history", exc)

    def _save_persisted_history(self):
        if self.history_path is None:
            return
        try:
            self.history_path.parent.mkdir(parents=True, exist_ok=True)
            self.history_path.write_text(
                json.dumps(self.display_history[-100:], ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        except Exception as exc:
            log_swallowed("agent.save_history", exc)

    def clear_history(self):
        self.memory.clear()
        self.display_history.clear()
        self._pending_dangerous_action = None
        if self.history_path is not None:
            try:
                if self.history_path.exists():
                    self.history_path.write_text("[]", encoding="utf-8")
            except Exception as exc:
                log_swallowed("agent.clear_history", exc)
        bus.emit(EVENT_CHAT_HISTORY_UPDATED)

    def _bilingual_target_lang(self) -> str:
        """若当前语音语言为日文/英文且开启双语对照，返回目标语言码（ja/en），否则返回空串。"""
        if not self.config or not hasattr(self.config, "get"):
            return ""
        if not bool(self.config.get("tts_bilingual_text", True)):
            return ""
        lang = normalize_tts_language(str(self.config.get("tts_language", "zh") or "zh"))
        return lang if lang in ("ja", "en") else ""

    def _translate_for_bilingual(self, text: str, target_lang: str) -> str:
        """把单语回复安全意译为目标对照语（优先离线短语表，其次在线 LLM）。"""
        src = str(text or "").strip()
        if not src:
            return ""
        lg = normalize_tts_language(target_lang)
        if lg in ("ja", "en"):
            for pat, ja_line, en_line in _OFFLINE_PHRASE_TRANS:
                if re.search(pat, src):
                    return ja_line if lg == "ja" else en_line
        if self.llm is None:
            return ""
        spoken_src = clean_text_for_tts(src, max_chars=320) if lg in ("ja", "en") else src
        if not spoken_src:
            return ""
        if lg == "ja":
            sys_prompt = "你是桌宠真白的口语翻译助手。请把用户输入翻译成自然可爱的二次元少女口语日语，仅输出日语译文，不要引号、罗马音或解释。"
        elif lg == "en":
            sys_prompt = "You are Mashiro, a friendly desktop pet translator. Translate the user's message into natural spoken English. Output only the English sentence with no quotes or notes."
        else:
            sys_prompt = "请把用户输入准确翻译成自然口语简体中文，仅输出中文译文，不要引号或解释。"
        try:
            raw = self.llm.chat(
                [
                    {"role": "system", "content": sys_prompt},
                    {"role": "user", "content": spoken_src},
                ],
                temperature=0.2,
            )
            out = strip_think_tags(raw or "").strip().strip("「」\"' ")
            _, out = extract_emotion_tag(out)
            if out and detect_text_language(out) == lg:
                return out
        except Exception as exc:
            log_swallowed("agent.bilingual_translate", exc)
        return ""

    def _finalize_bilingual(self, resp: AgentResponse) -> AgentResponse:
        """当语音选为日文/英文且开启双语模式时，为回复补齐 (spoken_text, spoken_lang, zh_text)。"""
        if resp.pending_confirm or not (resp.text or resp.spoken_text or resp.zh_text):
            return resp
        target_lang = self._bilingual_target_lang()
        if not target_lang:
            return resp

        spoken = str(resp.spoken_text or "").strip()
        zh = str(resp.zh_text or "").strip()
        if not spoken and not zh:
            spoken, zh = parse_bilingual_reply(resp.text, target_lang)

        if spoken and not zh:
            zh = self._translate_for_bilingual(spoken, "zh")
        elif zh and not spoken:
            spoken = self._translate_for_bilingual(zh, target_lang)

        if spoken and zh and spoken != zh:
            resp.spoken_text = spoken
            resp.spoken_lang = target_lang
            resp.zh_text = zh
            resp.text = f"{spoken}\n{zh}"
        elif spoken and not zh:
            resp.spoken_text = spoken
            resp.spoken_lang = target_lang
            resp.text = spoken
        return resp

    def _record_turn(
        self,
        user_text: str,
        assistant_text: str,
        emotion: str = "speaking",
        *,
        spoken_text: str = "",
        spoken_lang: str = "",
        zh_text: str = "",
    ):
        self.memory.add("user", user_text)
        # 记忆上下文优先保存简洁中文/主文本，避免双语重复消耗上下文窗口
        self.memory.add("assistant", zh_text or assistant_text)
        now_str = datetime.datetime.now().strftime("%H:%M")
        self.display_history.append({"role": "user", "text": user_text, "time": now_str})
        entry: dict[str, str] = {
            "role": "assistant",
            "text": assistant_text,
            "time": now_str,
            "emotion": emotion or "speaking",
        }
        if spoken_text and zh_text and spoken_text != zh_text:
            entry["spoken_text"] = spoken_text
            entry["spoken_lang"] = spoken_lang
            entry["zh_text"] = zh_text
        self.display_history.append(entry)
        if len(self.display_history) > 100:
            self.display_history = self.display_history[-100:]
        self._save_persisted_history()

    def _record_response(self, user_text: str, resp: AgentResponse) -> AgentResponse:
        self._record_turn(
            user_text,
            resp.text,
            emotion=resp.emotion,
            spoken_text=resp.spoken_text,
            spoken_lang=resp.spoken_lang,
            zh_text=resp.zh_text,
        )
        return resp

    def _format_confirm_payload(self, tool_name: str, tool_args: dict, desc: str) -> dict:
        arg_preview = ""
        if tool_args:
            arg_preview = ", ".join(f"{k}={v}" for k, v in tool_args.items())
        prompt_msg = f"主人，执行「{desc}」属于敏感操作，确定要执行吗？点击下方按钮或回复「确认」才会继续哦。"
        if tool_name == "run_command" and tool_args.get("command"):
            prompt_msg = f"敏感操作确认：\n即将执行命令：\n{tool_args['command']}\n\n请点击下方按钮或回复「确认」。"
        return {
            "skill": tool_name,
            "args": dict(tool_args),
            "description": desc,
            "arg_preview": arg_preview,
            "prompt": prompt_msg,
        }

    def confirm_pending(self, approved: bool) -> AgentResponse:
        """响应图形确认弹窗按钮（或程序化确认）。"""
        pending = self._pending_dangerous_action
        self._pending_dangerous_action = None
        if not pending:
            return AgentResponse(text="当前没有等待确认的敏感操作哦~", emotion="curious")
        tool_name, tool_args = pending
        if not approved:
            msg = f"好哒，已经为你取消「{tool_name}」的操作啦！"
            resp = self._finalize_bilingual(AgentResponse(text=msg, emotion="shy", tts_emotion="neutral"))
            return self._record_response("（点击取消）", resp)

        res = execute(tool_name, tool_args, ctx=self.ctx, confirmed=True)
        final_text = self._maybe_summarize_result(tool_name, res)
        emo = res.emotion or "happy"
        resp = self._finalize_bilingual(AgentResponse(text=final_text, emotion=emo))
        return self._record_response("（点击确认）", resp)

    def _check_dangerous_confirm(self, text: str) -> Optional[AgentResponse]:
        if not self._pending_dangerous_action:
            return None

        tool_name, tool_args = self._pending_dangerous_action

        if any(w in text for w in CANCEL_WORDS):
            self._pending_dangerous_action = None
            log.info("用户明确取消高危技能: %s", tool_name)
            return AgentResponse(text=f"好哒，已经为你取消「{tool_name}」的操作啦！", emotion="shy", tts_emotion="neutral")

        if any(w in text for w in CONFIRM_WORDS):
            self._pending_dangerous_action = None
            log.info("用户文字授权高危技能: %s", tool_name)
            res = execute(tool_name, tool_args, ctx=self.ctx, confirmed=True)
            final_text = self._maybe_summarize_result(tool_name, res)
            return AgentResponse(text=final_text, emotion=res.emotion or "happy")

        return None

    def _maybe_summarize_result(self, tool_name: str, res, user_input: str = "") -> str:
        """若技能标记 summarize_with_llm=True 且当前模型可用，请大模型自然总结工具输出。"""
        skill_obj = REGISTRY.get(tool_name)
        if not (res.ok and skill_obj and skill_obj.summarize_with_llm and self.llm is not None):
            return res.message

        temp = float(self.config.get("llm_temperature", 0.3)) if self.config and hasattr(self.config, "get") else 0.3
        summary_msgs = [
            {"role": "system", "content": resolve_persona_text(self.config) + "\n请用简短清晰的纯文本回答用户，不要输出 JSON 或 Markdown 代码块。"},
            {
                "role": "user",
                "content": (
                    f"用户原话：{user_input or '请帮我处理并总结'}\n"
                    f"工具 {tool_name} 返回的结果如下：\n{res.message}\n\n"
                    "请直接结合上述结果给主人一个精炼友好的回复（控制在 120 字以内）："
                ),
            },
        ]
        raw = self.llm.chat(summary_msgs, temperature=temp)
        cleaned = strip_think_tags(raw or "")
        _, cleaned = extract_emotion_tag(cleaned)
        return cleaned if cleaned else res.message

    def handle_rich(self, text: str) -> AgentResponse:
        """结构化主入口：返回文本 + 推荐表情 + 双语对照 + 精准语音情绪 + 可选高危确认信息。"""
        user_input = (text or "").strip()
        if not user_input:
            return AgentResponse(text="", emotion="idle")

        confirm_resp = self._check_dangerous_confirm(user_input)
        if confirm_resp is not None:
            return self._record_response(user_input, self._finalize_bilingual(confirm_resp))

        custom_key = _match_custom_app_shortcut(user_input, self.config)
        if custom_key is not None:
            res = execute("open_app", {"name": custom_key}, ctx=self.ctx)
            emo = res.emotion or "happy"
            resp = self._finalize_bilingual(AgentResponse(text=res.message, emotion=emo))
            return self._record_response(user_input, resp)

        raw_llm_reply = None
        if self.llm is not None:
            prompt_messages = [{"role": "system", "content": build_system_prompt(self.config)}]
            prompt_messages.extend(self.memory.messages())
            prompt_messages.append({"role": "user", "content": user_input})
            temp = float(self.config.get("llm_temperature", 0.3)) if self.config and hasattr(self.config, "get") else 0.0
            raw_llm_reply = self.llm.chat(prompt_messages, temperature=temp)

        if raw_llm_reply is None:
            resp = self._finalize_bilingual(self._fallback_rule_engine_rich(user_input))
            return self._record_response(user_input, resp)

        cleaned_reply = strip_think_tags(raw_llm_reply)
        if not cleaned_reply:
            resp = self._finalize_bilingual(self._fallback_rule_engine_rich(user_input))
            return self._record_response(user_input, resp)

        tts_emo_tag, body_reply = extract_emotion_tag(cleaned_reply)
        tool_name, tool_args = parse_tool_call(body_reply, list(REGISTRY.keys()))

        if not tool_name or tool_name not in REGISTRY:
            target_lang = self._bilingual_target_lang()
            spoken, zh = ("", body_reply)
            if target_lang:
                spoken, zh = parse_bilingual_reply(body_reply, target_lang)
            judge_text = zh or body_reply
            visual_emo = _EMO_TO_VISUAL_STATE.get(tts_emo_tag) or _infer_emotion_from_text(judge_text, default="speaking")
            resp = AgentResponse(
                text=body_reply,
                emotion=visual_emo,
                spoken_text=spoken,
                spoken_lang=target_lang if spoken else "",
                zh_text=zh if target_lang else "",
                tts_emotion=tts_emo_tag,
            )
            resp = self._finalize_bilingual(resp)
            return self._record_response(user_input, resp)

        skill_obj = REGISTRY[tool_name]
        if skill_obj and skill_obj.dangerous:
            self._pending_dangerous_action = (tool_name, tool_args)
            payload = self._format_confirm_payload(tool_name, tool_args, skill_obj.description)
            resp = AgentResponse(text=payload["prompt"], emotion="surprised", pending_confirm=payload)
            return self._record_response(user_input, resp)

        res = execute(tool_name, tool_args, ctx=self.ctx)
        final_text = self._maybe_summarize_result(tool_name, res, user_input=user_input)
        emo = res.emotion or "happy"
        resp = self._finalize_bilingual(AgentResponse(text=final_text, emotion=emo))
        return self._record_response(user_input, resp)

    def handle(self, text: str) -> str:
        """兼容老接口：返回纯字符串回复。"""
        return self.handle_rich(text).text

    def _fallback_rule_engine(self, text: str) -> str:
        return self._fallback_rule_engine_rich(text).text

    def _fallback_rule_engine_rich(self, text: str) -> AgentResponse:
        """L0 离线规则兜底引擎 —— 覆盖全部核心与扩展通用技能。"""
        log.info("走入 L0 关键词降级流水线: %s", text)

        # 0. 连接 SNNU 校园网（断网/无大模型离线最优先直达）
        if re.search(r"(?:连|连接|重连|登录|登陆|打开).*(?:校园网|snnu)|校园网(?:登录|认证|重连)?|断网了", text, re.I):
            res = execute("connect_campus_wifi", {}, ctx=self.ctx)
            return AgentResponse(text=res.message, emotion=res.emotion)

        # 1. 查看 / 取消倒计时
        if re.search(r"(?:查看|几个|有哪些|取消|停止|清空).*(?:倒计时|计时|闹钟)", text):
            act = "cancel" if re.search(r"取消|停止|清空|关掉", text) else "list"
            res = execute("manage_timers", {"action": act}, ctx=self.ctx)
            return AgentResponse(text=res.message, emotion=res.emotion)

        # 1.5 自然语言日程提醒（优先级高于倒计时；倒计时/番茄钟词样留给 timer）
        if not re.search(r"倒计时|计时|闹钟|番茄", text):
            rem_info = parse_natural_reminder(text)
            if rem_info is not None:
                res = execute(
                    "add_note",
                    {
                        "content": rem_info["content"],
                        "kind": "schedule",
                        "remind_at": rem_info["remind_at"],
                        "repeat": rem_info["repeat"],
                    },
                    ctx=self.ctx,
                )
                return AgentResponse(text=res.message, emotion=res.emotion)

        # 2. 新建倒计时
        duration_secs = _parse_duration_seconds(text)
        if duration_secs is not None or re.search(r"倒计时|计时|定时|番茄钟|提醒我", text):
            secs = duration_secs if duration_secs is not None else (1500 if "番茄" in text else 60)
            label = "番茄钟" if "番茄" in text else "倒计时"
            res = execute("set_timer", {"seconds": secs, "label": label}, ctx=self.ctx)
            return AgentResponse(text=res.message, emotion=res.emotion)

        # 3. 高危：锁屏
        if re.search(r"锁屏|锁定屏幕|锁一下", text):
            skill_obj = REGISTRY.get("lock_screen")
            self._pending_dangerous_action = ("lock_screen", {})
            desc = skill_obj.description if skill_obj else "锁定电脑屏幕"
            payload = self._format_confirm_payload("lock_screen", {}, desc)
            return AgentResponse(text=payload["prompt"], emotion="surprised", pending_confirm=payload)

        # 4. 高危：电源控制（关机/重启/睡眠/取消关机）
        if re.search(r"取消关机|取消重启", text):
            res = execute("system_power", {"action": "cancel_shutdown"}, ctx=self.ctx, confirmed=True)
            return AgentResponse(text=res.message, emotion="happy")
        if re.search(r"^(?:帮我)?(?:关机|重启电脑|电脑睡眠|休眠)|(?:关机|重启)$", text):
            act = "restart" if "重启" in text else ("sleep" if ("睡眠" in text or "休眠" in text) else "shutdown")
            skill_obj = REGISTRY.get("system_power")
            self._pending_dangerous_action = ("system_power", {"action": act})
            desc = skill_obj.description if skill_obj else f"电源操作 {act}"
            payload = self._format_confirm_payload("system_power", {"action": act}, desc)
            return AgentResponse(text=payload["prompt"], emotion="surprised", pending_confirm=payload)

        # 5. 截屏（区域框选 vs 全屏快捷）
        if re.search(r"区域截|框选截|自由截|贴图截", text):
            res = execute("take_screenshot", {"mode": "region"}, ctx=self.ctx)
            return AgentResponse(text=res.message, emotion=res.emotion)
        if re.search(r"截屏|截图|拍个照", text):
            res = execute("take_screenshot", {}, ctx=self.ctx)
            return AgentResponse(text=res.message, emotion=res.emotion)

        # 6. 剪贴板读写
        if re.search(r"(?:读|看|总结|翻译).*剪贴板|剪贴板(?:里|内容)", text):
            res = execute("read_clipboard", {}, ctx=self.ctx)
            return AgentResponse(text=res.message, emotion=res.emotion)
        m_copy = re.match(r"^(?:帮我)?(?:复制|写入剪贴板)\s*[:：]?\s*(.+)$", text)
        if m_copy:
            res = execute("write_clipboard", {"text": m_copy.group(1)}, ctx=self.ctx)
            return AgentResponse(text=res.message, emotion=res.emotion)

        # 7. 待办与便签
        m_done = re.search(r"(?:完成|划掉|搞定)(?:第)?\s*(\d+)\s*(?:号|条)?(?:待办|便签|日程)|完成(?:待办|日程)\s*(.+)", text)
        if m_done:
            target = m_done.group(1) or m_done.group(2)
            res = execute("complete_note", {"target": target}, ctx=self.ctx)
            return AgentResponse(text=res.message, emotion=res.emotion)
        m_del_note = re.search(r"(?:删除|删掉|移除)(?:第)?\s*(\d+)\s*(?:号|条)?(?:待办|便签|日程)|(?:删除|删掉|移除)(?:待办|便签|日程)\s*[:：]?\s*(.+)", text)
        if m_del_note:
            target = m_del_note.group(1) or m_del_note.group(2)
            res = execute("delete_note", {"target": target}, ctx=self.ctx)
            return AgentResponse(text=res.message, emotion=res.emotion)
        if re.search(r"(?:查看|列出|有哪些|我的).*(?:待办|便签|备忘|日程)", text) or text.strip() in ("待办", "便签", "日程", "今日待办"):
            res = execute("list_notes", {"include_done": False}, ctx=self.ctx)
            return AgentResponse(text=res.message, emotion=res.emotion)
        m_note = re.search(r"(?:记一下|添加待办|记个待办|记便签|添加日程|提醒事项|备忘)\s*[:：]?\s*(.+)$", text)
        if m_note:
            res = execute("add_note", {"content": m_note.group(1)}, ctx=self.ctx)
            return AgentResponse(text=res.message, emotion=res.emotion)

        # 8. 数学计算
        m_calc = re.search(r"(?:算一下|计算|等于多少)\s*[:：]?\s*(.+)$", text)
        if m_calc or re.fullmatch(r"[\d\s+\-*/×÷^().]+=?", text):
            expr = m_calc.group(1) if m_calc else text
            res = execute("calculate", {"expression": expr}, ctx=self.ctx)
            return AgentResponse(text=res.message, emotion=res.emotion)

        # 9. 天气查询
        m_weather = re.search(r"(.{0,8}?)(?:今天|明天)?(?:的)?天气(?:怎么样|如何)?$", text)
        if "天气" in text and m_weather:
            city = m_weather.group(1).replace("查一下", "").replace("看下", "").replace("帮我查", "").strip()
            res = execute("get_weather", {"city": city}, ctx=self.ctx)
            return AgentResponse(text=res.message, emotion=res.emotion)

        # 10. 窗口管理
        if re.search(r"显示桌面|最小化所有", text):
            res = execute("show_desktop", {}, ctx=self.ctx)
            return AgentResponse(text=res.message, emotion=res.emotion)
        if re.search(r"有哪些窗口|打开了哪些窗口|列出窗口", text):
            res = execute("list_windows", {}, ctx=self.ctx)
            return AgentResponse(text=res.message, emotion=res.emotion)
        m_focus = re.search(r"(?:切换到|切到|置顶)\s*([^\s，。！？~]+)\s*窗口?", text)
        if m_focus:
            res = execute("focus_window", {"keyword": m_focus.group(1)}, ctx=self.ctx)
            return AgentResponse(text=res.message, emotion=res.emotion)

        # 11. 查电脑状态
        if re.search(r"内存|电量|电池|硬盘|空间|电脑状态|cpu", text, re.I):
            res = execute("system_status", {}, ctx=self.ctx)
            return AgentResponse(text=res.message, emotion=res.emotion)

        # 12. 音量与媒体控制
        if "静音" in text:
            res = execute("media_control", {"action": "mute"}, ctx=self.ctx)
            return AgentResponse(text=res.message, emotion=res.emotion)
        if re.search(r"大点声|音量大|提高音量|调大.*音量|音量.*(?:调?大|高|加)", text):
            res = execute("media_control", {"action": "volume_up", "steps": 3}, ctx=self.ctx)
            return AgentResponse(text=res.message, emotion=res.emotion)
        if re.search(r"小点声|音量小|降低音量|调小.*音量|音量.*(?:调?小|低|减)", text):
            res = execute("media_control", {"action": "volume_down", "steps": 3}, ctx=self.ctx)
            return AgentResponse(text=res.message, emotion=res.emotion)
        if re.search(r"下一首|切歌", text):
            res = execute("media_control", {"action": "next"}, ctx=self.ctx)
            return AgentResponse(text=res.message, emotion=res.emotion)
        if "上一首" in text:
            res = execute("media_control", {"action": "prev"}, ctx=self.ctx)
            return AgentResponse(text=res.message, emotion=res.emotion)
        if re.search(r"暂停|播放", text):
            res = execute("media_control", {"action": "play_pause"}, ctx=self.ctx)
            return AgentResponse(text=res.message, emotion=res.emotion)

        # 13. 网页 / 搜索引擎
        m_search = re.search(r"(?:百度|必应|bing|b站|bilibili|github|知乎|谷歌)\s*(?:搜一下|搜|查一下)?\s*(.+)$", text, re.I)
        if m_search:
            low = text.lower()
            eng = "bilibili" if ("b站" in low or "bilibili" in low) else (
                "baidu" if "百度" in text else (
                    "github" if "github" in low else (
                        "zhihu" if "知乎" in text else ("google" if "谷歌" in text else "bing")
                    )
                )
            )
            res = execute("open_url", {"target": m_search.group(1), "engine": eng}, ctx=self.ctx)
            return AgentResponse(text=res.message, emotion=res.emotion)
        m_url = re.search(r"(https?://\S+)", text)
        if m_url:
            res = execute("open_url", {"target": m_url.group(1)}, ctx=self.ctx)
            return AgentResponse(text=res.message, emotion=res.emotion)

        # 14. 安全搜索/读取/打开文件或文件夹
        if re.search(r"找文件夹|搜文件夹|搜索文件夹|找文件|搜文件|搜索文件|帮我找", text):
            kw = _extract_search_keyword(text)
            scope = "desktop" if "桌面" in text else ("documents" if "文档" in text else ("downloads" if "下载" in text else "all"))
            res = execute("search_files", {"keyword": kw, "scope": scope}, ctx=self.ctx)
            return AgentResponse(text=res.message, emotion=res.emotion)
        m_read = re.search(r"(?:读一下|预览文件|总结文件)\s*(.+)$", text)
        if m_read:
            res = execute("read_file_preview", {"filename": m_read.group(1)}, ctx=self.ctx)
            return AgentResponse(text=res.message, emotion=res.emotion)

        # 15. 查时间 / 日期
        if re.search(r"几点|时间|日期|星期", text):
            res = execute("get_time", {}, ctx=self.ctx)
            return AgentResponse(text=res.message, emotion=res.emotion)

        # 16. 打开文件夹或常用应用
        if re.search(r"打开(?:我的)?(?:桌面|文档|下载)(?:目录|文件夹)?$", text):
            target = "桌面" if "桌面" in text else ("文档" if "文档" in text else "下载")
            res = execute("open_path", {"target": target}, ctx=self.ctx)
            return AgentResponse(text=res.message, emotion=res.emotion)
        if re.search(r"打开|记事本|计算器|画图|浏览器|游览器", text):
            res = execute("open_app", {"name": _extract_app_name(text)}, ctx=self.ctx)
            return AgentResponse(text=res.message, emotion=res.emotion)

        # 17. 离线友好闲聊回应
        if re.search(r"你好|哈喽|早|晚安|嗨", text):
            return AgentResponse(text="嗨嗨~ 主人找我有事嘛？可以点【设置 → AI 大脑】连上本地或云端模型陪你畅聊哦 👋", emotion="wave")

        return AgentResponse(
            text="当前处于离线规则模式~ 你可以让我查电脑状态、定倒计时、算数学题、记待办、截屏或打开常用软件，也可以在设置里接入大模型哦~",
            emotion="shy",
        )
