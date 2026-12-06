"""测试 Agent 大脑：五层鲁棒 JSON 解析、<think> 过滤、记忆、降级、Qwen3.5/4 匹配与外接 API 客户端。"""
import io
import json
import os
import unittest
import urllib.error
from unittest.mock import patch

import pet.skills.builtin  # noqa: F401
from pet.agent.agent import Agent
from pet.agent.llm import OllamaLLM, OpenAICompatibleLLM, create_llm
from pet.agent.memory import Memory
from pet.agent.parser import parse_tool_call, strip_think_tags
from pet.core.config import Config
from pet.skills.base import REGISTRY


class _FakeHTTPResponse:
    def __init__(self, payload: dict):
        self._data = json.dumps(payload).encode("utf-8")

    def read(self) -> bytes:
        return self._data

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


class TestRobustParser(unittest.TestCase):
    NAMES = ["get_time", "set_timer", "open_app", "lock_screen", "system_status"]

    def test_various_dirty_llm_outputs(self):
        cases = [
            ('{"tool": "get_time", "args": {}}', "get_time", {}),
            ('```json\n{"tool": "open_app", "args": {"name": "记事本"}}\n```', "open_app", {"name": "记事本"}),
            ('主人我帮你看：{"tool": "get_time"} 马上好~', "get_time", {}),
            ("{'tool': 'get_time', 'args': {},}", "get_time", {}),
            ('{"tool": "set_timer", "args": ["120"]}', "set_timer", {"__positional__": ["120"]}),
            ("今天天气不错，我喜欢 {微笑} 这个词", None, {}),
            ("{}", None, {}),
            ("tool: system_status", "system_status", {}),
        ]
        for raw, exp_name, exp_args in cases:
            with self.subTest(raw=raw):
                name, args = parse_tool_call(raw, self.NAMES)
                self.assertEqual(name, exp_name)
                self.assertEqual(args, exp_args)

    def test_strip_think_tags_before_parsing(self):
        chat_raw = "<think>用户只是在闲聊，不用调用工具。</think>\n主人今天心情不错呀~"
        self.assertEqual(strip_think_tags(chat_raw), "主人今天心情不错呀~")

        tool_raw = '<think>不要误调 {"tool": "lock_screen"}</think>{"tool": "get_time", "args": {}}'
        name, args = parse_tool_call(tool_raw, self.NAMES)
        self.assertEqual(name, "get_time")
        self.assertEqual(args, {})


class TestMemoryAndAgent(unittest.TestCase):
    def test_memory_sliding_window(self):
        mem = Memory(max_turns=2)
        for i in range(4):
            mem.add("user", f"问{i}")
            mem.add("assistant", f"答{i}")
        self.assertEqual(len(mem), 4)
        self.assertEqual(mem.messages()[0]["content"], "问2")

    def test_offline_fallback_works_without_ollama(self):
        ag = Agent(llm=None, ctx={})
        reply = ag.handle("现在几点了")
        self.assertIn("年", reply)

    def test_two_turn_dangerous_confirm(self):
        original_func = REGISTRY["lock_screen"].func
        REGISTRY["lock_screen"].func = lambda ctx=None: "【模拟】已锁屏"

        class FakeLockLLM:
            def chat(self, messages, temperature=0.0):
                return '{"tool": "lock_screen", "args": {}}'

        try:
            ag = Agent(llm=FakeLockLLM(), ctx={})
            r1 = ag.handle("帮我把屏幕锁了")
            self.assertIn("确认", r1)

            r2 = ag.handle("确认")
            self.assertEqual(r2, "【模拟】已锁屏")
        finally:
            REGISTRY["lock_screen"].func = original_func

    def test_agent_strips_think_tags_in_chat_reply(self):
        class FakeThinkLLM:
            def chat(self, messages, temperature=0.0):
                return "<think>思考一下用户说的你好，直接打招呼。</think>主人好呀！"

        ag = Agent(llm=FakeThinkLLM(), ctx={})
        reply = ag.handle("你好")
        self.assertEqual(reply, "主人好呀！")
        self.assertNotIn("<think>", ag.memory.messages()[-1]["content"])


class TestLLMClients(unittest.TestCase):
    def test_ollama_matches_qwen3_5_and_qwen4(self):
        tags_payload = {"models": [{"name": "qwen3.5:4b"}, {"name": "qwen4:8b"}]}

        with patch("urllib.request.urlopen", side_effect=lambda *a, **kw: _FakeHTTPResponse(tags_payload)):
            default_llm = OllamaLLM()
            self.assertTrue(default_llm.is_available())
            self.assertEqual(default_llm.model, "qwen4:8b")

            q35_llm = OllamaLLM(model="qwen3.5")
            self.assertTrue(q35_llm.is_available())
            self.assertEqual(q35_llm.model, "qwen3.5:4b")

            q4_llm = OllamaLLM(model="qwen4")
            self.assertTrue(q4_llm.is_available())
            self.assertEqual(q4_llm.model, "qwen4:8b")

    def test_openai_compatible_llm_success_and_error_fallback(self):
        captured = {}

        def fake_urlopen(req, timeout=60):
            captured["url"] = req.full_url
            captured["auth"] = req.get_header("Authorization")
            return _FakeHTTPResponse({"choices": [{"message": {"content": "你好主人！"}}]})

        client = OpenAICompatibleLLM(
            base_url="https://api.deepseek.com/v1/",
            api_key="sk-test-123",
            model="deepseek-chat",
        )
        self.assertTrue(client.is_available())

        with patch("urllib.request.urlopen", side_effect=fake_urlopen):
            res = client.chat([{"role": "user", "content": "你好"}])
            self.assertEqual(res, "你好主人！")
            self.assertEqual(captured["url"], "https://api.deepseek.com/v1/chat/completions")
            self.assertEqual(captured["auth"], "Bearer sk-test-123")

        with patch("urllib.request.urlopen", side_effect=urllib.error.URLError("offline")):
            self.assertIsNone(client.chat([{"role": "user", "content": "你好"}]))

    def test_create_llm_factory_from_config_and_env(self):
        cfg = Config(r"C:\non_existent_pet_config_for_test.json")

        # 默认走本地 Ollama
        with patch.dict(os.environ, {}, clear=True):
            c_default = create_llm(cfg)
            self.assertIsInstance(c_default, OllamaLLM)

        # 配置为 api 但缺 key/url 时回退到 Ollama
        cfg.set("llm_provider", "api")
        with patch.dict(os.environ, {}, clear=True):
            c_incomplete = create_llm(cfg)
            self.assertIsInstance(c_incomplete, OllamaLLM)

        # 通过环境变量覆盖走外接 API
        env_vars = {
            "PET_LLM_PROVIDER": "api",
            "PET_API_BASE_URL": "https://api.example.com/v1",
            "PET_API_KEY": "sk-env-override",
            "PET_LLM_MODEL": "qwen-plus",
        }
        with patch.dict(os.environ, env_vars, clear=True):
            c_api = create_llm(cfg)
            self.assertIsInstance(c_api, OpenAICompatibleLLM)
            self.assertEqual(c_api.api_key, "sk-env-override")
            self.assertEqual(c_api.model, "qwen-plus")


if __name__ == "__main__":
    unittest.main()
