"""大模型对话客户端 —— 纯标准库 urllib 实现，同时支持本地 Ollama（兼容 Qwen2.5/3/3.5/4）与 OpenAI 兼容外接 API。"""
import json
import os
import re
import urllib.error
import urllib.request
from typing import Dict, List, Optional, Tuple

from pet.core.logging import log, log_swallowed


def _qwen_version_key(name: str) -> Tuple[float, ...]:
    """从模型名里提取 Qwen 版本号用于排序，如 qwen4:8b -> (4.0,)，qwen3.5:4b -> (3.5,)。"""
    base = name.split(":")[0].strip().lower()
    match = re.match(r"^qwen(\d+(?:\.\d+)?)?", base)
    if not match:
        return (0.0,)
    ver_str = match.group(1)
    if not ver_str:
        return (1.0,)
    try:
        return tuple(float(part) for part in ver_str.split("."))
    except ValueError:
        return (0.0,)


class OllamaLLM:
    """专门连接电脑本地 Ollama 服务的客户端，支持多轮聊天及新版 Qwen 自动匹配。"""

    def __init__(
        self,
        model: str = "qwen2.5:3b",
        host: str = "http://127.0.0.1:11434",
        timeout: int = 60,
        think: bool = False,
    ):
        self.model = model
        self.host = host.rstrip("/")
        self.timeout = timeout
        self.think = think

    def is_available(self) -> bool:
        """开机敲门测试：看看本地 Ollama 到底开没开，并智能匹配已安装的 Qwen 模型。"""
        try:
            req_url = f"{self.host}/api/tags"
            with urllib.request.urlopen(req_url, timeout=3) as response:
                data = json.loads(response.read().decode("utf-8"))

            available_names = [m.get("name", "") for m in data.get("models", []) if m.get("name")]
            base_model_name = self.model.split(":")[0]

            matched: Optional[str] = None
            if self.model in available_names:
                matched = self.model
            else:
                matched = next((n for n in available_names if n.startswith(f"{self.model}:")), None)
                if matched is None:
                    matched = next((n for n in available_names if n.split(":")[0] == base_model_name), None)
                if matched is None and base_model_name.lower().startswith("qwen"):
                    qwen_models = [n for n in available_names if n.split(":")[0].lower().startswith("qwen")]
                    if qwen_models:
                        matched = max(qwen_models, key=_qwen_version_key)

            if matched:
                if matched != self.model:
                    log.info("Ollama 模型自动匹配: %s -> %s", self.model, matched)
                    self.model = matched
                return True
            return False
        except Exception as exc:
            log_swallowed("llm.probe_available", exc)
            return False

    def _post_chat(self, payload: dict) -> dict:
        request_data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            f"{self.host}/api/chat",
            data=request_data,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=self.timeout) as response:
            return json.loads(response.read().decode("utf-8"))

    def chat(self, messages: List[Dict[str, str]], temperature: float = 0.0) -> Optional[str]:
        """把聊天记录发给本地 Ollama 拿回一条回复；如果网络不通或超时就返回 None。"""
        payload = {
            "model": self.model,
            "messages": messages,
            "stream": False,
            "think": self.think,
            "options": {
                "temperature": temperature,
            },
        }

        try:
            try:
                resp_json = self._post_chat(payload)
            except urllib.error.HTTPError as http_exc:
                # 兼容旧版 Ollama 不认识 think 字段返回 400 的情况
                if http_exc.code == 400 and "think" in payload:
                    fallback_payload = dict(payload)
                    fallback_payload.pop("think", None)
                    resp_json = self._post_chat(fallback_payload)
                else:
                    raise

            content = (resp_json.get("message") or {}).get("content", "")
            return content
        except Exception as exc:
            log_swallowed("llm.chat_request", exc)
            return None


class OpenAICompatibleLLM:
    """通用 OpenAI 兼容外接 API 客户端（支持 DeepSeek、通义百炼、Kimi、智谱、硅基流动、OpenAI 等）。"""

    def __init__(self, base_url: str, api_key: str, model: str, timeout: int = 60):
        self.base_url = (base_url or "").strip().rstrip("/")
        self.api_key = (api_key or "").strip()
        self.model = (model or "").strip()
        self.timeout = timeout
        if self.base_url.endswith("/chat/completions"):
            self.endpoint = self.base_url
        else:
            self.endpoint = f"{self.base_url}/chat/completions"

    def is_available(self) -> bool:
        """检查外接 API 所需的基础地址、密钥和模型名是否已配置齐全。"""
        return bool(self.base_url and self.api_key and self.model)

    def chat(self, messages: List[Dict[str, str]], temperature: float = 0.0) -> Optional[str]:
        """向 OpenAI 兼容接口发送聊天补全请求；任何异常均记录日志并返回 None。"""
        if not self.is_available():
            return None

        payload = {
            "model": self.model,
            "messages": messages,
            "temperature": temperature,
            "stream": False,
        }

        try:
            request_data = json.dumps(payload).encode("utf-8")
            req = urllib.request.Request(
                self.endpoint,
                data=request_data,
                headers={
                    "Content-Type": "application/json",
                    "Authorization": f"Bearer {self.api_key}",
                },
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=self.timeout) as response:
                resp_json = json.loads(response.read().decode("utf-8"))

            choices = resp_json.get("choices")
            if not isinstance(choices, list) or not choices:
                return None
            first_msg = (choices[0] or {}).get("message")
            if not isinstance(first_msg, dict) or "content" not in first_msg:
                return None
            return str(first_msg.get("content") or "")
        except Exception as exc:
            log_swallowed("llm.openai_chat_request", exc)
            return None


def create_llm(config):
    """按环境变量（优先）或本地配置工厂创建对应的 LLM 客户端实例。"""
    provider = (os.getenv("PET_LLM_PROVIDER") or config.get("llm_provider", "ollama") or "ollama").strip().lower()
    model = (os.getenv("PET_LLM_MODEL") or config.get("llm_model", "qwen2.5:3b") or "qwen2.5:3b").strip()

    if provider in ("api", "openai", "openai_compatible"):
        base_url = (os.getenv("PET_API_BASE_URL") or config.get("llm_base_url", "") or "").strip()
        api_key = (os.getenv("PET_API_KEY") or config.get("llm_api_key", "") or "").strip()
        if base_url and api_key and model:
            return OpenAICompatibleLLM(base_url=base_url, api_key=api_key, model=model)
        log.warning("外接 API 配置不完整（需 base_url / api_key / model），自动回退到本地 Ollama")

    host = (os.getenv("PET_OLLAMA_HOST") or config.get("ollama_host", "http://127.0.0.1:11434") or "http://127.0.0.1:11434").strip()
    think = bool(config.get("llm_think", False))
    return OllamaLLM(model=model, host=host, think=think)
