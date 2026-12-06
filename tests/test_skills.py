"""测试技能系统：花名册注册、门卫拦截高危操作、位置参数解包、安全搜文件与 Schema 兼容。"""
import unittest

import pet.skills.builtin  # noqa: F401
from pet.skills.base import REGISTRY, Skill, as_tool_schemas, execute, skill_list_text


class TestSkillGateway(unittest.TestCase):
    def test_builtin_skills_registered(self):
        expected = {
            "get_time",
            "open_app",
            "lock_screen",
            "set_timer",
            "system_status",
            "media_control",
            "search_files",
        }
        self.assertTrue(expected.issubset(set(REGISTRY.keys())))

    def test_unknown_skill_returns_friendly_error(self):
        res = execute("fly_to_the_moon")
        self.assertFalse(res.ok)
        self.assertIn("没有", res.message)

    def test_dangerous_skill_requires_confirmation(self):
        # 安全替身：测试期间把真实锁屏函数换成假函数，防止运行测试真把电脑锁了
        original_func = REGISTRY["lock_screen"].func
        REGISTRY["lock_screen"].func = lambda ctx=None: "【模拟】已锁屏"
        try:
            first = execute("lock_screen", {})
            self.assertFalse(first.ok)
            self.assertTrue(first.need_confirm)

            second = execute("lock_screen", {}, confirmed=True)
            self.assertTrue(second.ok)
            self.assertEqual(second.message, "【模拟】已锁屏")
        finally:
            REGISTRY["lock_screen"].func = original_func

    def test_positional_unpacking_for_timer(self):
        # 模拟小模型把参数错写成数组 ["30"] 经过 parser 后转出的格式
        res = execute("set_timer", {"__positional__": ["30"]}, ctx={})
        self.assertTrue(res.ok)
        self.assertIn("30", res.message)

    def test_search_files_blocks_path_traversal(self):
        res = execute("search_files", {"keyword": "../Windows/System32"})
        self.assertTrue(res.ok)
        self.assertIn("安全", res.message)

    def test_skill_list_text_and_tool_schemas_handle_flat_and_wrapped(self):
        txt = skill_list_text()
        self.assertNotIn("type: any", txt)
        self.assertIn("system_status(drive: string)", txt)
        self.assertIn("media_control(action: string, steps: integer)", txt)
        self.assertIn("search_files(keyword: string, scope: string)", txt)

        schemas = as_tool_schemas()
        self.assertGreaterEqual(len(schemas), 7)
        for sc in schemas:
            props = sc["inputSchema"]["properties"]
            self.assertNotIn("properties", props)

        wrapped = Skill(
            name="dummy_wrapped",
            description="dummy",
            func=lambda **kw: "ok",
            parameters={
                "type": "object",
                "properties": {"foo": {"type": "string"}},
                "required": ["foo"],
            },
        )
        w_schema = wrapped.schema()
        self.assertEqual(w_schema["inputSchema"]["properties"], {"foo": {"type": "string"}})
        self.assertEqual(w_schema["inputSchema"]["required"], ["foo"])


if __name__ == "__main__":
    unittest.main()
