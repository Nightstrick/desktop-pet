"""本地大模型对话客户端 —— 只用 Python 自带的 urllib 发网络请求，不用额外安装任何第三方库。"""
import json
import urllib.error
import urllib.request
from typing import List, Dict, Optional

from pet.core.logging import log, log_swallowed


class OllamaLLM:
    """专门连接电脑本地 Ollama 服务的客户端，支持多轮聊天。"""

    def __init__(self, model: str = "qwen2.5:3b", host: str = "http://127.0.0.1:11434", timeout: int = 60):
        self.model = model
        self.host = host.rstrip("/")
        self.timeout = timeout

    def is_available(self) -> bool:
        """开机敲门测试：看看本地 Ollama 到底开没开、需要的模型下好了没有。"""
        try:
            # 最多只等 3 秒，免得用户没开 Ollama 时桌宠卡死 1 分钟才启动
            req_url = f"{self.host}/api/tags"
            with urllib.request.urlopen(req_url, timeout=3) as response:
                data = json.loads(response.read().decode("utf-8"))

            available_names = [m.get("name", "") for m in data.get("models", [])]
            base_model_name = self.model.split(":")[0]

            # 只要全名匹配、或者带版本号前缀匹配、或者主名字一致就算找到了
            is_found = any(
                n == self.model
                or n.startswith(f"{self.model}:")
                or n.split(":")[0] == base_model_name
                for n in available_names
            )
            return is_found
        except Exception as exc:
            # 没开 Ollama 是很正常的情况：记个日志然后返回 False，让上层改走规则兜底
            log_swallowed("llm.probe_available", exc)
            return False

    def chat(self, messages: List[Dict[str, str]], temperature: float = 0.0) -> Optional[str]:
        """把聊天记录发给大模型拿回一条回复；如果网络不通或超时就返回 None。"""
        payload = {
            "model": self.model,
            "messages": messages,
            "stream": False,  # 关闭逐字打字机流式返回，一次性拿到整段文本，方便后面提取 JSON
            "options": {
                "temperature": temperature,  # 温度设为 0.0：让 AI 老老实实按最稳妥的方式回答，别乱发挥创意
            },
        }

        try:
            request_data = json.dumps(payload).encode("utf-8")
            req = urllib.request.Request(
                f"{self.host}/api/chat",
                data=request_data,
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=self.timeout) as response:
                resp_json = json.loads(response.read().decode("utf-8"))

            content = (resp_json.get("message") or {}).get("content", "")
            return content
        except Exception as exc:
            log_swallowed("llm.chat_request", exc)
            return None