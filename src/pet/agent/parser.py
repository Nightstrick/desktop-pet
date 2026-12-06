"""超耐摔的 JSON 解析器 —— 专门用来收拾 3B 小模型各种不按套路出牌的输出。"""
import json
import re
from typing import Tuple, Optional, Dict, Any, List


def strip_think_tags(text: str) -> str:
    """剥掉推理模型（如 Qwen3 / Qwen3.5 / Qwen4 / DeepSeek-R1）输出的 <think>...</think> 思考过程。"""
    if not text or not isinstance(text, str):
        return ""
    cleaned = re.sub(r"<think>.*?(?:</think>|$)", "", text, flags=re.IGNORECASE | re.DOTALL)
    return cleaned.strip()


def _strip_markdown_fence(s: str) -> str:
    """剥掉 AI 喜欢在 JSON 外面套的 Markdown 代码框（```json ... ```）。"""
    s = s.strip()
    s = re.sub(r"^```(?:json|JSON)?\s*", "", s)
    s = re.sub(r"\s*```$", "", s)
    return s.strip()


def _extract_first_json_object(s: str) -> Optional[str]:
    """用"数括号"的办法（有限状态机 FSM），从前后一堆废话里精准抠出第一个完整的 {...}。

    碰到引号里面的假括号（比如 {"msg": "这里有个 } 符号"}）会自动跳过，不会算错。
    """
    start_pos = s.find("{")
    while start_pos != -1:
        depth = 0          # 记录当前钻进了第几层花括号
        in_string = False  # 现在是不是正处在双引号 "..." 里面
        is_escaped = False # 前一个字符是不是反斜杠 \ （用来跳过 \" 这种转义引号）

        for i in range(start_pos, len(s)):
            ch = s[i]
            if in_string:
                if is_escaped:
                    is_escaped = False
                elif ch == "\\":
                    is_escaped = True
                elif ch == '"':
                    in_string = False
            else:
                if ch == '"':
                    in_string = True
                elif ch == "{":
                    depth += 1
                elif ch == "}":
                    depth -= 1
                    if depth == 0:
                        # 括号数刚好清零，说明第一整块 {...} 找齐了！
                        return s[start_pos : i + 1]

        # 这一个 { 没能顺利闭合，挪到下一个 { 重新试
        start_pos = s.find("{", start_pos + 1)

    return None


def parse_tool_call(reply: str, registry_names: List[str] = None) -> Tuple[Optional[str], Dict[str, Any]]:
    """尽全力从 AI 回复的文字里，抠出合法的 (技能名, 参数字典)。

    返回值：
    - (技能名, 参数字典)：成功抠出了想调用的技能
    - (None, {})：这只是一句纯聊天，或者没认出任何有效技能

    不管 AI 输出多离谱，这个函数绝对不会崩溃报错！
    """
    if not reply or not isinstance(reply, str):
        return None, {}

    registry_names = registry_names or []
    cleaned_str = _strip_markdown_fence(strip_think_tags(reply))

    # ---------------- 第 1 层：直接当标准 JSON 硬解（最理想情况） ----------------
    obj = None
    try:
        obj = json.loads(cleaned_str)
    except json.JSONDecodeError:
        pass

    # ---------------- 第 2 层：前后有废话，先数括号抠出 {...} 再解 ----------------
    if obj is None:
        extracted_frag = _extract_first_json_object(cleaned_str)
        if extracted_frag:
            try:
                obj = json.loads(extracted_frag)
            except json.JSONDecodeError:
                # ---------------- 第 3 层：修一修小模型最爱犯的 3 种坏格式 ----------------
                # 1. 把 Python 风格的单引号换成 JSON 要求的双引号
                fixed_frag = extracted_frag.replace("'", '"')
                # 2. 砍掉结尾多余的逗号（如 {"a": 1,} -> {"a": 1}）
                fixed_frag = re.sub(r",\s*([}\]])", r"\1", fixed_frag)
                # 3. 修掉末尾莫名其妙多出来的 ,{} 尾巴
                fixed_frag = re.sub(r"\{\s*\}\s*$", "}", fixed_frag)
                try:
                    obj = json.loads(fixed_frag)
                except json.JSONDecodeError:
                    obj = None

    # ---------------- 第 4 层：实在不是 JSON，用正则硬抢出 tool 后面的技能名 ----------------
    if obj is None or not isinstance(obj, dict):
        match = re.search(r'"?tool"?\s*[:：]\s*"?([A-Za-z_][\w]*)"?', cleaned_str)
        if match:
            candidate_name = match.group(1)
            # 只认花名册里真正登记过的技能，防止模型瞎编技能名
            if not registry_names or candidate_name in registry_names:
                return candidate_name, {}
        return None, {}

    # ---------------- 第 5 层：把五花八门的参数格式统一整理成标准字典 ----------------
    name = obj.get("tool") or obj.get("name")
    if not isinstance(name, str) or not name:
        return None, {}

    # 有的模型爱叫 args，有的爱叫 arguments 或 parameters，全兼容
    args = obj.get("args")
    if args is None:
        args = obj.get("arguments", obj.get("parameters", {}))

    # 小模型有时候抽风把参数写成数组：{"tool": "set_timer", "args": [300]}
    if isinstance(args, list):
        if not args:
            args = {}
        elif registry_names and name in registry_names:
            # 装进特殊键 __positional__，让第 5 天写的执行器 execute() 用 *positional 解包
            return name, {"__positional__": args}
        else:
            args = {}

    # 有的模型会把整个字典又包成了一层字符串：{"tool": "x", "args": "{\"sec\": 10}"}
    if isinstance(args, str):
        try:
            parsed_args = json.loads(args)
            args = parsed_args if isinstance(parsed_args, dict) else {}
        except json.JSONDecodeError:
            args = {}

    if not isinstance(args, dict):
        args = {}

    return name, args