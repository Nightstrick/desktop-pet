"""日常效率工具 —— 安全 AST 数学计算器与天气查询。"""
import ast
import json
import math
import operator
import urllib.parse
import urllib.request

from pet.skills.base import skill


_BIN_OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
}

_UNARY_OPS = {
    ast.UAdd: operator.pos,
    ast.USub: operator.neg,
}

_SAFE_FUNCS = {
    "sqrt": math.sqrt,
    "sin": math.sin,
    "cos": math.cos,
    "tan": math.tan,
    "log": math.log,
    "log10": math.log10,
    "abs": abs,
    "round": round,
    "ceil": math.ceil,
    "floor": math.floor,
    "max": max,
    "min": min,
    "pow": pow,
}

_SAFE_CONSTS = {
    "pi": math.pi,
    "e": math.e,
}


def _eval_ast(node: ast.AST) -> float:
    if isinstance(node, ast.Expression):
        return _eval_ast(node.body)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
        return node.value
    if isinstance(node, ast.Name):
        if node.id in _SAFE_CONSTS:
            return _SAFE_CONSTS[node.id]
        raise ValueError(f"不支持的符号: {node.id}")
    if isinstance(node, ast.UnaryOp) and type(node.op) in _UNARY_OPS:
        return _UNARY_OPS[type(node.op)](_eval_ast(node.operand))
    if isinstance(node, ast.BinOp):
        if isinstance(node.op, ast.Pow):
            base = _eval_ast(node.left)
            exp = _eval_ast(node.right)
            if abs(exp) > 1000:
                raise ValueError("指数太大啦，防止算爆内存先拦住咯")
            return base ** exp
        op_fn = _BIN_OPS.get(type(node.op))
        if op_fn is None:
            raise ValueError("不支持该运算符")
        return op_fn(_eval_ast(node.left), _eval_ast(node.right))
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
        fn = _SAFE_FUNCS.get(node.func.id)
        if fn is None or node.keywords:
            raise ValueError(f"不支持调用函数: {node.func.id}")
        args = [_eval_ast(a) for a in node.args]
        return fn(*args)
    raise ValueError("表达式格式不太规范哦")


@skill(
    name="calculate",
    description="计算数学表达式（支持加减乘除、括号、乘方、sqrt/sin/cos/log/pi 等，安全不执行任意代码）",
    parameters={
        "expression": {
            "type": "string",
            "description": "要计算的数学式子，如 (125 + 37) * 4 / 2 或 sqrt(144)",
        }
    },
    category="实用",
    emotion="smug",
)
def calculate(expression: str, ctx=None) -> str:
    raw = (expression or "").strip()
    if not raw:
        return "请给我一个数学式子，我马上心算给你看~"
    norm = raw.replace("×", "*").replace("÷", "/").replace("^", "**").replace("（", "(").replace("）", ")")
    norm = norm.rstrip("=？? ")
    tree = ast.parse(norm, mode="eval")
    val = _eval_ast(tree)
    if isinstance(val, float) and val.is_integer():
        formatted = str(int(val))
    elif isinstance(val, float):
        formatted = f"{val:.6g}"
    else:
        formatted = str(val)
    return f"算出来啦：{raw} = {formatted}"


@skill(
    name="get_weather",
    description="联网查询指定城市（或不填自动定位当前城市）的实时天气情况",
    parameters={
        "city": {
            "type": "string",
            "description": "城市名（支持中文或拼音，如 西安、北京、Shanghai）；留空自动按当前网络定位",
        }
    },
    category="网络",
    emotion="curious",
)
def get_weather(city: str = "", ctx=None) -> str:
    c = (city or "").strip()
    encoded = urllib.parse.quote(c) if c else ""
    url = f"https://wttr.in/{encoded}?format=j1&lang=zh" if encoded else "https://wttr.in/?format=j1&lang=zh"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "DesktopPet/2.0"})
        with urllib.request.urlopen(req, timeout=5) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        cur = (data.get("current_condition") or [{}])[0]
        area = (data.get("nearest_area") or [{}])[0]
        area_name = c or ((area.get("areaName") or [{}])[0].get("value") or "当前城市")
        temp_c = cur.get("temp_C", "?")
        feels = cur.get("FeelsLikeC", "?")
        humidity = cur.get("humidity", "?")
        desc_list = cur.get("lang_zh") or cur.get("weatherDesc") or [{}]
        desc = (desc_list[0] or {}).get("value", "未知")
        return f"🌤️ {area_name}现在：{desc}，气温 {temp_c}℃（体感 {feels}℃），湿度 {humidity}%。"
    except Exception:
        return "现在好像连不上天气接口哦，稍后再试或者让我直接帮你用浏览器搜天气吧~"
