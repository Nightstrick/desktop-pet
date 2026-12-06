"""测试核心地基：状态机合法拦截、事件总线异常隔离、PyInstaller 6 路径分离。"""
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from pet import paths
from pet.core.event_bus import EventBus
from pet.core.state_machine import PetState, StateMachine


class TestStateMachine(unittest.TestCase):
    def test_valid_and_invalid_transitions(self):
        sm = StateMachine(PetState.IDLE)
        self.assertEqual(sm.state, PetState.IDLE)

        # IDLE -> HAPPY 合法，应该返回 True
        self.assertTrue(sm.to(PetState.HAPPY))
        self.assertEqual(sm.state, PetState.HAPPY)

        # HAPPY 不能跳过回 IDLE 直接睡着（HAPPY -> SLEEP 非法）
        self.assertFalse(sm.to(PetState.SLEEP))
        self.assertEqual(sm.state, PetState.HAPPY)

        # 回 IDLE 再进 SLEEP 才合法
        self.assertTrue(sm.to(PetState.IDLE))
        self.assertTrue(sm.to(PetState.SLEEP))

    def test_state_property_is_readonly(self):
        sm = StateMachine(PetState.IDLE)
        with self.assertRaises(AttributeError):
            sm.state = PetState.HAPPY  # type: ignore[misc]


class TestEventBus(unittest.TestCase):
    def test_broken_listener_does_not_crash_others(self):
        test_bus = EventBus()
        called = []

        def bad_handler(**kw):
            raise RuntimeError("故意模拟一个监听器写崩了")

        def good_handler(val=0, **kw):
            called.append(val)

        test_bus.on("demo.evt", bad_handler)
        test_bus.on("demo.evt", good_handler)

        # 发事件时坏监听器崩溃会被吞掉记日志，但好监听器必须正常收到参数
        test_bus.emit("demo.evt", val=42)
        self.assertEqual(called, [42])


class TestPaths(unittest.TestCase):
    def test_source_mode_paths_share_project_root(self):
        expected_root = Path(paths.__file__).resolve().parents[2]
        self.assertEqual(paths.app_root(), expected_root)
        self.assertEqual(paths.resource_root(), expected_root)
        self.assertTrue(paths.ASSETS.exists())

    def test_frozen_pyinstaller6_paths_separate_writable_and_internal(self):
        fake_exe = r"C:\Apps\DesktopPet\DesktopPet.exe"
        fake_meipass = r"C:\Apps\DesktopPet\_internal"
        with (
            patch.object(sys, "frozen", True, create=True),
            patch.object(sys, "_MEIPASS", fake_meipass, create=True),
            patch.object(sys, "executable", fake_exe),
        ):
            self.assertEqual(paths.app_root(), Path(r"C:\Apps\DesktopPet"))
            self.assertEqual(paths.resource_root(), Path(r"C:\Apps\DesktopPet\_internal"))


if __name__ == "__main__":
    unittest.main()
