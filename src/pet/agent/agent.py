"""Agent 大脑总管 —— 听懂人话、决定要不要调技能、拦截危险操作、没网/没模型时自动降级。"""
import re
from typing import Optional, Tuple, Dict, Any

from pet.agent.memory import Memory
from pet.agent.parser import parse_tool_call, strip_think_tags
from pet.core.logging import log, log_swallowed
from pet.skills.base import REGISTRY, execute, skill_list_text

PERSONA = "你是一只住在用户电脑桌面上的可爱桌宠。性格活泼、亲切、说话简短，偶尔适度卖萌。"

# 用来判断用户在危险操作确认时，说的到底算"同意"还是"取消"
CONFIRM_WORDS = ("确认", "确定", "好的", "行", "可以", "做吧", "弄吧", "锁吧", "对", "嗯")
CANCEL_WORDS = ("不要", "不用", "取消", "算了", "别", "停止", "按错了")


def build_system_prompt() -> str:
    """拼出写给 AI 的"岗位说明书"（告诉它人设、技能清单、什么时候调技能、以及示范例子）。"""
    return f"""{PERSONA}

你可以使用以下电脑技能：
{skill_list_text()}

【什么时候调用技能】
只有当用户明确要求你“去执行某项电脑操作”时，才调用技能。

【什么时候绝对不要调用技能】
日常闲聊、问候、情感评价、询问感受、打招呼、感谢 —— 一律直接用自然语言温柔回复，严禁输出任何 JSON！

【输出格式准则】
- 需要调用技能时：只输出一行严格的 JSON 字符串：{{"tool": "技能名", "args": {{"参数名": 参数值}}}}
- 不需要调用技能时：直接输出纯文本聊天回复，不要包含任何花括号或 JSON 标记！

【Few-Shot 范例示范】
用户：现在几点了
回复：{{"tool": "get_time", "args": {{}}}}

用户：帮我定一个5分钟的倒计时
回复：{{"tool": "set_timer", "args": {{"seconds": 300}}}}

用户：帮我把记事本打开一下
回复：{{"tool": "open_app", "args": {{"name": "记事本"}}}}

用户：把屏幕锁了
回复：{{"tool": "lock_screen", "args": {{}}}}

用户：帮我看看电脑现在内存和电量还剩多少
回复：{{"tool": "system_status", "args": {{}}}}

用户：把电脑静音一下
回复：{{"tool": "media_control", "args": {{"action": "mute"}}}}

用户：帮我找一下桌面上的报告文件
回复：{{"tool": "search_files", "args": {{"keyword": "报告"}}}}

用户：你觉得我今天心情怎么样呀
回复：听起来你有点想找人说说话呢，不管发生什么，我都会一直陪着你的~

用户：今天天气真不错
回复：是呀！窗外阳光正好，主人工作累了也要记得起身看会儿风景哦。

用户：你好呀
回复：主人好！今天有什么想和我聊聊的吗？

用户：谢谢你
回复：不客气呀，能帮到主人就是我最开心的事情啦！

现在开始："""

# ---------------- L0 备胎方案：如果 Ollama 没开，直接靠下面这些关键词死规则顶上 ----------------
CN_DIGITS = {"零": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}
KNOWN_APPS = ("计算器", "画图", "浏览器", "资源管理器", "文件夹", "终端", "cmd", "记事本")


def _cn_num_to_int(token: str) -> Optional[int]:
    """把 '10'、'十'、'十五'、'二十' 这种常见数字文本转成整数。"""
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
    """从话里抠出倒计时总秒数：支持 '10秒'、'3分钟'、'1分30秒'、'十秒'、'半分钟'。"""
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


def _extract_app_name(text: str) -> str:
    """从 '帮我打开计算器' 这类话里挑出软件名。"""
    lower = text.lower()
    for app_name in KNOWN_APPS:
        if app_name in lower:
            return app_name
    m = re.search(r"打开(?:一下)?\s*([^\s，。！？~]+)", text)
    if m:
        return m.group(1)
    return "记事本"


def _extract_search_keyword(text: str) -> str:
    """从 '帮我找桌面上的报告文件' / '找文件 简历' 中提取文件名关键词。"""
    m = re.search(r"(?:找文件|搜文件|搜索文件|找一下|搜一下|查找)\s*(.+)$", text)
    kw = m.group(1).strip() if m else text.strip()
    for noise in ("桌面上的", "桌面上", "桌面里的", "桌面里", "文档里的", "文档里", "里的", "上的", "文件", "的", "吧", "啊", "呢"):
        kw = kw.replace(noise, "")
    return kw.strip(" ，。！？~")


FALLBACK_RULES = [
    (r"几点|时间|日期|星期", "get_time", {}),
    (r"倒计时|计时|定时", "set_timer", {"seconds": 60}),
    (r"锁屏|锁定屏幕|锁一下", "lock_screen", {}),
    (r"记事本|计算器|打开", "open_app", {"name": "记事本"}),
]


class Agent:
    """桌宠的核心大脑。"""

    def __init__(self, llm=None, ctx: Dict[str, Any] = None, max_turns: int = 8):
        self.llm = llm
        self.ctx = ctx or {}
        self.memory = Memory(max_turns=max_turns)
        # 用来暂存"正等着用户点头确认的危险技能"，格式为 (技能名, 参数)
        self._pending_dangerous_action: Optional[Tuple[str, dict]] = None

    def _check_dangerous_confirm(self, text: str) -> Optional[str]:
        """如果上一步有危险操作在等确认，先看看用户这句话是在"确认"还是在"取消"。"""
        if not self._pending_dangerous_action:
            return None

        tool_name, tool_args = self._pending_dangerous_action

        # 1. 用户说"算了/取消" -> 清空待办，取消操作
        if any(w in text for w in CANCEL_WORDS):
            self._pending_dangerous_action = None
            log.info("用户明确取消了待确认的高危技能: %s", tool_name)
            return f"好哒，已经为你取消「{tool_name}」的操作啦！"

        # 2. 用户说"确认/好" -> 清空待办，带着 confirmed=True 真正执行一次
        if any(w in text for w in CONFIRM_WORDS):
            self._pending_dangerous_action = None
            log.info("用户授权确认执行高危技能: %s", tool_name)
            res = execute(tool_name, tool_args, ctx=self.ctx, confirmed=True)
            return res.message

        # 3. 用户既没确认也没取消（可能突然聊起天气），保留待办状态，交给后面按普通对话处理
        return None

    def handle(self, text: str) -> str:
        """总入口：塞进来一句用户的话，返回桌宠最终要说出口的那句话。"""
        user_input = (text or "").strip()
        if not user_input:
            return ""

        # ① 先看是不是正在回答刚才的"危险操作确认"
        confirm_reply = self._check_dangerous_confirm(user_input)
        if confirm_reply is not None:
            self.memory.add("user", user_input)
            self.memory.add("assistant", confirm_reply)
            return confirm_reply

        # ② 问一问本地大模型 Ollama
        raw_llm_reply = None
        if self.llm is not None:
            # 拼出完整提问：系统说明书 + 历史聊天记录 + 刚刚这一句
            prompt_messages = [{"role": "system", "content": build_system_prompt()}]
            prompt_messages.extend(self.memory.messages())
            prompt_messages.append({"role": "user", "content": user_input})
            raw_llm_reply = self.llm.chat(prompt_messages, temperature=0.0)

        # ③ 如果大模型没开机或报错返回 None，立刻切换成备胎关键词规则（程序照常能用）
        if raw_llm_reply is None:
            fallback_res = self._fallback_rule_engine(user_input)
            self.memory.add("user", user_input)
            self.memory.add("assistant", fallback_res)
            return fallback_res

        cleaned_reply = strip_think_tags(raw_llm_reply)
        if not cleaned_reply:
            fallback_res = self._fallback_rule_engine(user_input)
            self.memory.add("user", user_input)
            self.memory.add("assistant", fallback_res)
            return fallback_res

        # ④ 用第 7.2 节的超耐摔解析器，从 AI 回复里抠出技能名和参数
        tool_name, tool_args = parse_tool_call(cleaned_reply, list(REGISTRY.keys()))

        # ⑤ 没抠出技能名 -> 说明 AI 在纯聊天，直接把话记进小本本并返回
        if not tool_name:
            chat_reply = cleaned_reply
            self.memory.add("user", user_input)
            self.memory.add("assistant", chat_reply)
            return chat_reply

        # ⑥ 抠出了技能名 -> 先检查它危不危险；危险的话先挂起并反问用户确认
        skill_obj = REGISTRY.get(tool_name)
        if skill_obj and skill_obj.dangerous:
            self._pending_dangerous_action = (tool_name, tool_args)
            prompt_msg = f"主人，执行「{skill_obj.description}」会打断你当前的操作，确定要执行吗？回复「确认」我就做哦。"
            self.memory.add("user", user_input)
            self.memory.add("assistant", prompt_msg)
            return prompt_msg

        # ⑦ 普通安全技能 -> 直接放进第 5 天的执行器跑起来
        res = execute(tool_name, tool_args, ctx=self.ctx)
        self.memory.add("user", user_input)
        self.memory.add("assistant", res.message)
        return res.message

    def _fallback_rule_engine(self, text: str) -> str:
        """L0 关键词兜底方案：大模型挂掉时，用正则把秒数、软件名抠出来照常跑。"""
        log.info("走入 L0 关键词降级流水线: %s", text)

        # 1. 倒计时 / 定时提醒（或者直接说了 "10秒" / "3分钟"）：真正抠出秒数！
        duration_secs = _parse_duration_seconds(text)
        if duration_secs is not None or re.search(r"倒计时|计时|定时|提醒", text):
            secs = duration_secs if duration_secs is not None else 60
            res = execute("set_timer", {"seconds": secs}, ctx=self.ctx)
            return res.message

        # 2. 高危锁屏：离线也要走安全确认，不能直接把屏幕锁了
        if re.search(r"锁屏|锁定屏幕|锁一下", text):
            skill_obj = REGISTRY.get("lock_screen")
            self._pending_dangerous_action = ("lock_screen", {})
            desc = skill_obj.description if skill_obj else "锁定电脑屏幕"
            return f"主人，执行「{desc}」会打断你当前的操作，确定要执行吗？回复「确认」我就做哦。"

        # 3. 查电脑内存 / 电量 / 磁盘空间
        if re.search(r"内存|电量|电池|硬盘|空间|电脑状态", text):
            return execute("system_status", {}, ctx=self.ctx).message

        # 4. 音量与媒体控制
        if "静音" in text:
            return execute("media_control", {"action": "mute"}, ctx=self.ctx).message
        if re.search(r"大点声|音量大|提高音量|调大.*音量|音量.*(?:调?大|高|加)", text):
            return execute("media_control", {"action": "volume_up", "steps": 3}, ctx=self.ctx).message
        if re.search(r"小点声|音量小|降低音量|调小.*音量|音量.*(?:调?小|低|减)", text):
            return execute("media_control", {"action": "volume_down", "steps": 3}, ctx=self.ctx).message
        if re.search(r"下一首|切歌", text):
            return execute("media_control", {"action": "next"}, ctx=self.ctx).message
        if "上一首" in text:
            return execute("media_control", {"action": "prev"}, ctx=self.ctx).message
        if re.search(r"暂停|播放", text):
            return execute("media_control", {"action": "play_pause"}, ctx=self.ctx).message

        # 5. 安全搜索桌面与文档文件
        if re.search(r"找文件|搜文件|搜索文件|帮我找", text):
            kw = _extract_search_keyword(text)
            scope = "desktop" if "桌面" in text else ("documents" if "文档" in text else "all")
            return execute("search_files", {"keyword": kw, "scope": scope}, ctx=self.ctx).message

        # 6. 查时间 / 日期
        if re.search(r"几点|时间|日期|星期", text):
            return execute("get_time", {}, ctx=self.ctx).message

        # 7. 打开应用：优先抠出具体软件名
        if re.search(r"打开|记事本|计算器|画图|浏览器", text):
            return execute("open_app", {"name": _extract_app_name(text)}, ctx=self.ctx).message

        return "桌宠这会儿大脑稍微有点放空，主人说点简单的？比如问我几点、设个倒计时、或者打开记事本~"