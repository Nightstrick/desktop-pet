"""测试 v2.0 全面升级：24 动作状态机、LRU 素材、多倒计时、便签、新技能、多步 Agent 与 Qt UI。"""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QApplication

import pet.skills.builtin  # noqa: F401
from pet.agent.agent import Agent, AgentResponse, build_system_prompt
from pet.agent.llm import OllamaLLM, create_llm
from pet.agent.parser import parse_tool_call
from pet.core.asset_manager import AnimationClip, AssetManager
from pet.core.behavior import BehaviorManager, _AMBIENT_ACTIONS
from pet.core.config import Config
from pet.core.event_bus import bus, EVENT_SKILL_RESULT
from pet.core.state_machine import PetState, STATE_META, StateMachine
from pet.paths import MANIFEST
from pet.services.hotkey_service import parse_hotkey_spec
from pet.services.notes_service import NotesService, parse_remind_time
from pet.services.timer_service import TimerService
from pet.skills.base import REGISTRY, execute, skill_list_text
from pet.skills.builtin.files import _search_in_roots
from pet.skills.builtin.system import _find_shortcut_match
from pet.ui.bubble import Bubble, ConfirmBubble
from pet.ui.chat_input import ChatHistoryPopup, ChatInputBar
from pet.ui.path_links import make_path_token, open_path_in_explorer, render_rich_html, strip_path_links
from pet.ui.pet_window import PetWindow
from pet.ui.settings_dialog import SettingsDialog


_QAPP = None


def _ensure_qapp():
    global _QAPP
    app = QApplication.instance()
    if app is None:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        app = QApplication([])
    _QAPP = app
    app.setQuitOnLastWindowClosed(False)
    return app


class TestAnimationsAndLRU(unittest.TestCase):
    def test_all_26_states_in_manifest_and_meta(self):
        manifest = json.loads(Path(MANIFEST).read_text(encoding="utf-8"))
        self.assertEqual(len(PetState), 26)
        for st in PetState:
            self.assertIn(st, STATE_META)
            self.assertIn(st.value, manifest, f"animations.json 缺少状态 {st.value}")

    def test_state_machine_sleepy_and_theater_force(self):
        sm = StateMachine(PetState.IDLE)
        self.assertTrue(sm.to(PetState.SLEEPY))
        self.assertTrue(sm.to(PetState.SLEEP))
        self.assertFalse(sm.to(PetState.HAPPY))
        self.assertTrue(sm.to(PetState.THINKING_PONDER))
        self.assertTrue(sm.to(PetState.THINKING_MUSE))
        self.assertTrue(sm.force_to(PetState.CODING))
        self.assertEqual(sm.state, PetState.CODING)

    def test_asset_manager_lru_keeps_idle_and_previews(self):
        _ensure_qapp()
        am = AssetManager(max_cached_clips=3)
        am.preload(["idle", "wave", "happy", "eat"])
        self.assertIn("idle", am._cache)
        self.assertLessEqual(len(am._cache), 3)

        for st_name in ("wave", "thinking_ponder", "thinking_muse"):
            thumb = am.get_preview_pixmap(st_name, size=48)
            self.assertIsNotNone(thumb)
            self.assertFalse(thumb.isNull())
            self.assertEqual(thumb.devicePixelRatio(), 2.0)
            self.assertLessEqual(thumb.width() / thumb.devicePixelRatio(), 48)


class TestServicesV2(unittest.TestCase):
    def test_multi_concurrent_timers(self):
        _ensure_qapp()
        svc = TimerService()
        t1 = svc.add_timer(15, "泡面")
        t2 = svc.add_timer(30, "番茄")
        items = svc.list_timers()
        self.assertEqual(len(items), 2)
        self.assertTrue(svc.cancel_timer(t1))
        self.assertEqual([x["id"] for x in svc.list_timers()], [t2])
        svc.cancel()
        self.assertEqual(svc.list_timers(), [])

    def test_notes_service_crud_and_persistence(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "notes.json"
            ns = NotesService(p)
            a = ns.add_note("买牛奶", kind="todo")
            ns.add_note("准备代码整理", kind="note")
            self.assertEqual(len(ns.list_notes()), 2)

            done_item = ns.complete_note("买牛奶")
            self.assertIsNotNone(done_item)
            self.assertTrue(done_item["done"])
            self.assertEqual(len(ns.list_notes(include_done=False)), 1)

            ns2 = NotesService(p)
            self.assertEqual(len(ns2.list_notes(include_done=True)), 2)
            self.assertTrue(ns2.delete_note(a["id"]))
            self.assertEqual(len(ns2.list_notes(include_done=True)), 1)

    def test_hotkey_parser(self):
        self.assertIsNotNone(parse_hotkey_spec("Alt+Space"))
        self.assertIsNotNone(parse_hotkey_spec("Ctrl+Alt+P"))
        self.assertIsNone(parse_hotkey_spec("关闭"))


class TestExpandedSkills(unittest.TestCase):
    def test_safe_calculator(self):
        r1 = execute("calculate", {"expression": "(12 + 8) * 3"})
        self.assertTrue(r1.ok)
        self.assertIn("60", r1.message)

        r2 = execute("calculate", {"expression": "sqrt(144)"})
        self.assertTrue(r2.ok)
        self.assertIn("12", r2.message)

        r3 = execute("calculate", {"expression": "9 ** 99999"})
        self.assertIn("太大", r3.message)

    def test_open_url_and_custom_app(self):
        with patch("webbrowser.open") as mock_open:
            r = execute("open_url", {"target": "Python 教程", "engine": "bilibili"})
            self.assertTrue(r.ok)
            mock_open.assert_called_once()
            self.assertIn("search.bilibili.com", mock_open.call_args[0][0])

        cfg = Config(r"C:\non_existent_v2_cfg.json")
        cfg.set("custom_apps", {"笔记工具": r"C:\Apps\Obsidian.exe"})
        with patch("os.startfile") as mock_start:
            r_app = execute("open_app", {"name": "笔记工具"}, ctx={"config": cfg})
            self.assertTrue(r_app.ok)
            mock_start.assert_called_once_with(r"C:\Apps\Obsidian.exe")

        with patch("webbrowser.open") as mock_wb:
            r_typo = execute("open_app", {"name": "游览器"}, ctx={"config": cfg})
            self.assertTrue(r_typo.ok)
            mock_wb.assert_called_once_with("https://www.bing.com")

    def test_clipboard_skills_mocked(self):
        with patch("pet.skills.builtin.clipboard._read_clipboard_text", return_value="Hello Shirone"):
            r = execute("read_clipboard", {})
            self.assertTrue(r.ok)
            self.assertIn("Hello Shirone", r.message)

        with patch("pet.skills.builtin.clipboard._write_clipboard_text") as mock_w:
            r2 = execute("write_clipboard", {"text": "测试写入"})
            self.assertTrue(r2.ok)
            mock_w.assert_called_once_with("测试写入")

    def test_shell_and_power_require_confirmation_and_respect_config(self):
        r_power = execute("system_power", {"action": "sleep"})
        self.assertFalse(r_power.ok)
        self.assertTrue(r_power.need_confirm)

        r_sh = execute("run_command", {"command": "echo hi"})
        self.assertFalse(r_sh.ok)
        self.assertTrue(r_sh.need_confirm)

        cfg = Config(r"C:\non_existent_v2_cfg.json")
        cfg.set("allow_shell_skill", False)
        r_blocked = execute("run_command", {"command": "echo hi"}, ctx={"config": cfg}, confirmed=True)
        self.assertFalse(r_blocked.ok)
        self.assertIn("关闭", r_blocked.message)

        cfg.set("disabled_skills", ["calculate"])
        self.assertNotIn("calculate(", skill_list_text(cfg))
        r_dis = execute("calculate", {"expression": "1+1"}, ctx={"config": cfg})
        self.assertFalse(r_dis.ok)


class TestAgentV2(unittest.TestCase):
    def test_offline_provider_and_persona_prompt(self):
        cfg = Config(r"C:\non_existent_v2_cfg.json")
        cfg.set("llm_provider", "offline")
        self.assertIsNone(create_llm(cfg))

        cfg.set("persona_preset", "geek")
        cfg.set("pet_name", "真白Pro")
        sp = build_system_prompt(cfg)
        self.assertIn("真白Pro", sp)
        self.assertIn("calculate(", sp)

    def test_agent_summarize_tool_result_and_confirm_button(self):
        calls = []

        class FakeTwoStepLLM:
            def chat(self, messages, temperature=0.0):
                calls.append(messages[-1]["content"])
                if len(calls) == 1:
                    return '{"tool": "read_clipboard", "args": {}}'
                return "主人剪贴板里是一段 Python 代码报错摘要哦~"

        with patch("pet.skills.builtin.clipboard._read_clipboard_text", return_value="ZeroDivisionError: division by zero"):
            ag = Agent(llm=FakeTwoStepLLM(), ctx={})
            resp = ag.handle_rich("帮我看看剪贴板")
            self.assertIsInstance(resp, AgentResponse)
            self.assertEqual(resp.text, "主人剪贴板里是一段 Python 代码报错摘要哦~")
            self.assertEqual(len(calls), 2)

        class FakeShellLLM:
            def chat(self, messages, temperature=0.0):
                return '{"tool": "run_command", "args": {"command": "Get-Date"}}'

        ag2 = Agent(llm=FakeShellLLM(), ctx={})
        resp2 = ag2.handle_rich("跑一下 Get-Date")
        self.assertIsNotNone(resp2.pending_confirm)
        cancel_resp = ag2.confirm_pending(False)
        self.assertIn("取消", cancel_resp.text)

    def test_offline_rules_extended(self):
        with tempfile.TemporaryDirectory() as td:
            ns = NotesService(Path(td) / "n.json")
            ag = Agent(llm=None, ctx={"notes": ns})
            self.assertIn("42", ag.handle("算一下 6 * 7"))
            self.assertIn("记在小本本", ag.handle("记一下 周五买咖啡"))
            self.assertIn("周五买咖啡", ag.handle("查看我的待办"))
            with patch("webbrowser.open") as mock_wb:
                r_browser = ag.handle("打开游览器")
                self.assertIn("游览器", r_browser)
                mock_wb.assert_called_once_with("https://www.bing.com")


class TestUIOffscreenSmoke(unittest.TestCase):
    def test_widgets_and_settings_dialog_render(self):
        _ensure_qapp()
        cfg = Config(r"C:\non_existent_v2_cfg.json")
        am = AssetManager(max_cached_clips=4)
        am.preload(["idle", "wave"])

        win = PetWindow(fps=24)
        win.play_clip(am.get("idle"))
        self.assertEqual(win.width(), 360)
        self.assertEqual(win.height(), 360)
        win.set_scale(0.8)
        win.set_flipped(True)
        win.set_opacity(0.9)
        win.set_lock_position(True)
        self.assertFalse(win._is_on_character(win.rect().topLeft()))

        # 验证真实时钟帧步进不慢放
        import time
        win._clip_start_ts = time.monotonic() - 0.5
        win._next_frame()
        self.assertGreaterEqual(win._idx, 10)

        bub = Bubble()
        bub.set_theme("midnight")
        bub.show_text("测试多主题气泡显示", 2000)
        cb = ConfirmBubble()
        cb.set_theme("sakura")
        cb.ask("确定执行吗？", lambda ok: None)

        bar = ChatInputBar()
        bar.set_theme("snow_blue")
        bar.set_ai_status("online", "在线")
        hist = ChatHistoryPopup()
        hist.set_history([{"role": "user", "text": "你好", "time": "12:00"}])

        with tempfile.TemporaryDirectory() as td:
            ns = NotesService(Path(td) / "notes.json")
            ns.add_note("测试待办")
            ts = TimerService(win)
            ts.add_timer(60, "测试")
            ag = Agent(llm=None, ctx={"notes": ns, "timer": ts, "config": cfg})

            dlg = SettingsDialog(config=cfg, asset_manager=am, notes_service=ns, timer_service=ts, agent=ag)
            for idx in range(6):
                dlg.switch_tab(idx)
            dlg._filter_theater_cards("情绪反应")
            self.assertEqual(len([c for c in dlg._action_cards if not c.isHidden()]), 10)
            dlg._select_theme("midnight")
            collected = dlg._collect_settings()
            self.assertEqual(collected["theme"], "midnight")
            self.assertEqual(collected["pet_name"], "真白")
            self.assertIn("scale", collected)

            # 验证浅色主题显式覆盖 Viewport 背景，不被系统深色模式污染
            from PySide6.QtGui import QPalette
            dlg._select_theme("snow_blue")
            vp_hex = dlg._scroll_areas[0].viewport().palette().color(QPalette.ColorRole.Window).name().lower()
            self.assertEqual(vp_hex, "#f7f8fa")

            ts.cancel()
            dlg.close()
        bub.close()
        cb.close()
        bar.close()
        hist.close()
        win.close()


class TestV21SearchLinksParserAndSensing(unittest.TestCase):
    def test_bfs_search_finds_nested_folder_past_large_sibling(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            big_sibling = root / "Agent" / "deep"
            big_sibling.mkdir(parents=True)
            for i in range(3000):
                (big_sibling / f"dummy_{i}.txt").write_text("x", encoding="utf-8")

            target_dir = root / "文档" / "java作业"
            target_dir.mkdir(parents=True)

            hits, scanned = _search_in_roots("java作业", [root], include_dirs=True, include_files=True)
            self.assertIn(target_dir, hits)
            self.assertLess(scanned, 4000)

            cfg = Config(r"C:\non_existent_v2_cfg.json")
            cfg.set("extra_search_dirs", [str(root)])
            with patch("pet.skills.builtin.files._get_safe_roots", return_value=[root]):
                res = execute("search_files", {"keyword": "java作业"}, ctx={"config": cfg})
                self.assertTrue(res.ok)
                self.assertIn("[[petpath:", res.message)
                self.assertIn("java作业", res.message)

    def test_path_links_render_strip_and_explorer_dispatch(self):
        _ensure_qapp()
        with tempfile.TemporaryDirectory() as td:
            folder = Path(td) / "java作业"
            folder.mkdir()
            file_p = folder / "Main.java"
            file_p.write_text("class Main {}", encoding="utf-8")

            tok = make_path_token(folder, "[文件夹] java作业")
            msg = f"找到目录：\n• {tok}"
            plain = strip_path_links(msg)
            self.assertNotIn("[[petpath:", plain)
            self.assertIn(str(folder), plain)

            rich = render_rich_html(msg, "#4F6DF5", "#1F2937")
            self.assertIn('href="petpath://', rich)

            with patch("os.startfile") as mock_start:
                self.assertTrue(open_path_in_explorer(f"petpath://{folder}"))
                mock_start.assert_called_once_with(str(folder))

            with patch("subprocess.Popen") as mock_popen:
                self.assertTrue(open_path_in_explorer(str(file_p)))
                mock_popen.assert_called_once_with(["explorer", "/select,", str(file_p)])

            bub = Bubble()
            bub.show_text(msg, 2000)
            self.assertEqual(bub._plain_text, plain)
            self.assertIn("petpath://", bub._label.text())
            bub.close()

    def test_parser_rejects_false_positive_chat_json(self):
        names = list(REGISTRY.keys())
        false_positives = [
            '{"name": "真白", "mood": "开心"}',
            '{"tool": "nonexistent_magic_skill", "args": {}}',
            "如果你好奇怎么配置格式的话，\n通常只需要写像这样一行文本：\n"
            + '{"tool": "open_app", "args": {"name": "微信"}}'
            + "\n这就是标准示范啦~",
            "在刚刚的学习说明里，我们介绍过怎么使用 tool: open_app 来打开软件，" + ("x" * 70),
        ]
        for raw in false_positives:
            with self.subTest(raw=raw):
                t_name, t_args = parse_tool_call(raw, names)
                self.assertIsNone(t_name)
                self.assertEqual(t_args, {})

        sp = build_system_prompt()
        self.assertIn("今天天气真好", sp)
        self.assertIn("Java", sp)

    def test_behavior_typing_triggers_coding_and_ambient_variety(self):
        _ensure_qapp()
        sm = StateMachine(PetState.IDLE)
        beh = BehaviorManager(sm, context_sensing=True, auto_wander=False)

        with patch("pet.core.behavior._get_last_input_tick", side_effect=[1000, 1400, 1800]), \
             patch("pet.core.behavior._get_cursor_pos", return_value=(500, 500)), \
             patch("pet.core.behavior._has_typing_key_activity", return_value=True):
            beh._prev_input_tick = 1000
            beh._prev_cursor_pos = (500, 500)
            beh._on_sense_tick()
            self.assertEqual(sm.state, PetState.IDLE)
            beh._on_sense_tick()
            beh._on_sense_tick()
            self.assertEqual(sm.state, PetState.CODING)

        picked = set()
        now = 10000.0
        for step in range(24):
            st, _ = beh._pick_weighted_ambient(now + step * 35.0, app_kind="other")
            self.assertNotEqual(st, beh._last_ambient_state)
            self.assertNotEqual(st, PetState.CODING)
            beh._last_ambient_state = st
            beh._last_played_at[st] = now + step * 35.0
            picked.add(st)
        self.assertGreaterEqual(len(picked), 7)

    def test_settings_save_keeps_app_alive_and_browser_prefs(self):
        app = _ensure_qapp()
        app.setQuitOnLastWindowClosed(False)
        self.assertFalse(app.quitOnLastWindowClosed())

        with tempfile.TemporaryDirectory() as td:
            cfg = Config(Path(td) / "pet_config.json")
            am = AssetManager(max_cached_clips=2)
            am.preload(["idle"])
            applied_calls = []

            dlg = SettingsDialog(
                config=cfg,
                asset_manager=am,
                on_applied=lambda: applied_calls.append(True),
            )
            idx_baidu = dlg.cmb_search_engine.findData("baidu")
            dlg.cmb_search_engine.setCurrentIndex(idx_baidu)
            idx_custom = dlg.cmb_browser.findData("custom")
            dlg.cmb_browser.setCurrentIndex(idx_custom)
            fake_exe = Path(td) / "my_browser.exe"
            fake_exe.write_text("stub", encoding="utf-8")
            dlg.ed_custom_browser.setText(str(fake_exe))

            collected = dlg._collect_settings()
            self.assertEqual(collected["default_search_engine"], "baidu")
            self.assertEqual(collected["preferred_browser"], "custom")
            self.assertEqual(collected["custom_browser_path"], str(fake_exe))

            dlg._on_save_clicked()
            self.assertEqual(len(applied_calls), 1)

            with patch("subprocess.Popen") as mock_popen:
                r = execute("open_url", {"target": "桌面宠物"}, ctx={"config": cfg})
                self.assertTrue(r.ok)
                self.assertIn("baidu", r.message)
                mock_popen.assert_called_once()
                args = mock_popen.call_args[0][0]
                self.assertEqual(args[0], str(fake_exe))
                self.assertIn("baidu.com/s?wd=", args[1])

            cfg.set("preferred_browser", "edge")
            with patch("pet.skills.builtin.system._find_browser_executable", return_value=r"C:\Edge\msedge.exe"), \
                 patch("subprocess.Popen") as mock_popen2:
                r_app = execute("open_app", {"name": "浏览器"}, ctx={"config": cfg})
                self.assertTrue(r_app.ok)
                self.assertIn("Microsoft Edge", r_app.message)
                mock_popen2.assert_called_once_with([r"C:\Edge\msedge.exe", "https://www.bing.com"])

            dlg.close()

        beh = BehaviorManager(StateMachine(PetState.IDLE), ambient_level="medium")
        for _ in range(10):
            d = beh._pick_ambient_delay()
            self.assertGreaterEqual(d, 14.0)
            self.assertLessEqual(d, 26.0)

    def test_open_app_unknown_does_not_hang_on_deep_desktop_tree(self):
        import time

        with tempfile.TemporaryDirectory() as td:
            desktop = Path(td)
            tool_dir = desktop / "工具"
            tool_dir.mkdir()
            lnk = tool_dir / "MyTool.lnk"
            lnk.write_text("stub", encoding="utf-8")

            deep_dir = desktop / "Agent" / "a" / "b" / "c" / "d"
            deep_dir.mkdir(parents=True)
            for i in range(2000):
                (deep_dir / f"dummy_{i}.txt").write_text("x", encoding="utf-8")

            t0 = time.monotonic()
            found = _find_shortcut_match("mytool", roots=[(desktop, 2)])
            self.assertEqual(found, str(lnk))

            miss = _find_shortcut_match("dsh", roots=[(desktop, 2)])
            elapsed = time.monotonic() - t0
            self.assertIsNone(miss)
            self.assertLess(elapsed, 0.5)

        with patch("pet.skills.builtin.system._find_shortcut_match", return_value=None) as mock_sc, \
             patch("os.startfile", side_effect=FileNotFoundError("not found")):
            res = execute("open_app", {"name": "dsh"})
            self.assertTrue(res.ok)
            self.assertIn("没能直接找到", res.message)
            self.assertEqual(mock_sc.call_count, 1)

    def test_coding_interrupts_promptly_and_idle_frequency_low(self):
        import time

        _ensure_qapp()
        sm = StateMachine(PetState.IDLE)
        beh = BehaviorManager(sm, context_sensing=True, auto_wander=False)
        self.assertEqual(beh._sense_timer.interval(), 400)

        # 仅鼠标滚轮/点击/在编辑器晃动鼠标（无真实打字按键）绝不应触发 coding
        with patch("pet.core.behavior._get_last_input_tick", side_effect=[1100, 1200, 1300]), \
             patch("pet.core.behavior._get_cursor_pos", return_value=(400, 400)), \
             patch("pet.core.behavior._has_typing_key_activity", return_value=False):
            beh._prev_input_tick = 1000
            for _ in range(3):
                beh._on_sense_tick()
            self.assertEqual(sm.state, PetState.IDLE)

        with patch("pet.core.behavior._get_last_input_tick", side_effect=[2000, 2200, 2200]), \
             patch("pet.core.behavior._get_cursor_pos", return_value=(400, 400)), \
             patch("pet.core.behavior._has_typing_key_activity", side_effect=[True, True, False]):
            beh._prev_input_tick = 1800
            beh._prev_cursor_pos = (400, 400)
            beh._on_sense_tick()
            beh._on_sense_tick()
            self.assertEqual(sm.state, PetState.CODING)
            self.assertTrue(beh._coding_active)

            # 模拟键盘停顿 3.1 秒 -> 下一个 400ms 感知 tick 应立即打断回 IDLE
            beh._last_typing_ts = time.monotonic() - 3.1
            beh._on_sense_tick()
            self.assertEqual(sm.state, PetState.IDLE)
            self.assertFalse(beh._coding_active)

        # context_sensing 开启时，待机随机动作完全不再抽中 coding
        for step in range(80):
            beh._last_played_at.clear()
            beh._last_ambient_state = None
            st, _ = beh._pick_weighted_ambient(10000.0 + step, app_kind="code")
            self.assertNotEqual(st, PetState.CODING)

    def test_ambient_thinking_muse_exits_after_loop_timeout(self):
        import time

        _ensure_qapp()
        sm = StateMachine(PetState.IDLE)
        beh = BehaviorManager(sm, auto_wander=False)

        muse_idx = next(i for i, it in enumerate(_AMBIENT_ACTIONS) if it[0] == PetState.THINKING_MUSE)
        with patch("pet.core.behavior._classify_window_title", return_value="other"), \
             patch.object(beh, "_pick_weighted_ambient", return_value=_AMBIENT_ACTIONS[muse_idx]):
            beh._next_ambient_ts = time.monotonic() - 1.0
            beh._on_check()
            self.assertEqual(sm.state, PetState.THINKING_MUSE)
            self.assertEqual(beh._ambient_loop_state, PetState.THINKING_MUSE)

            beh._loop_action_until = time.monotonic() - 0.5
            beh._on_check()
            self.assertEqual(sm.state, PetState.IDLE)
            self.assertIsNone(beh._ambient_loop_state)

        # AI 主动思考态（非日常发起）不应被日常超时逻辑打断
        beh.notify_activity()
        sm.to(PetState.THINKING_MUSE)
        beh._loop_action_until = time.monotonic() - 1.0
        beh._on_check()
        self.assertEqual(sm.state, PetState.THINKING_MUSE)

    def test_notes_sort_order_and_reminders(self):
        import datetime

        ref = datetime.datetime(2026, 12, 14, 10, 0)
        self.assertEqual(parse_remind_time("+30m", now=ref), "2026-12-14 10:30")
        self.assertEqual(parse_remind_time("18:30", now=ref), "2026-12-14 18:30")
        self.assertEqual(parse_remind_time("08:00", now=ref), "2026-12-15 08:00")
        self.assertEqual(parse_remind_time("2026-12-20 09:15", now=ref), "2026-12-20 09:15")

        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "notes.json"
            ns = NotesService(p)
            ns.add_note("第一条待办", remind_at="2026-12-14 09:00")
            ns.add_note("第二条待办", remind_at="2026-12-14 23:00")

            desc_items = ns.list_notes(descending=True)
            asc_items = ns.list_notes(descending=False)
            self.assertEqual([x["content"] for x in desc_items], ["第二条待办", "第一条待办"])
            self.assertEqual([x["content"] for x in asc_items], ["第一条待办", "第二条待办"])

            r_list_asc = execute("list_notes", {"order": "asc"}, ctx={"notes": ns})
            self.assertTrue(r_list_asc.message.index("第一条待办") < r_list_asc.message.index("第二条待办"))

            due = ns.pop_due_reminders(now=datetime.datetime(2026, 12, 14, 12, 0))
            self.assertEqual([x["content"] for x in due], ["第一条待办"])
            # 已提醒后不应重复弹出
            self.assertEqual(ns.pop_due_reminders(now=datetime.datetime(2026, 12, 14, 12, 5)), [])

            _ensure_qapp()
            cfg = Config(Path(td) / "cfg.json")
            am = AssetManager(max_cached_clips=2)
            am.preload(["idle"])
            dlg = SettingsDialog(config=cfg, asset_manager=am, notes_service=ns)
            dlg.seg_notes_order.setValue(False)
            dlg.sw_state_bubble.setChecked(False)
            idx30 = dlg.cmb_todo_remind.findData(30)
            dlg.cmb_todo_remind.setCurrentIndex(idx30)
            collected = dlg._collect_settings()
            self.assertFalse(collected["notes_sort_desc"])
            self.assertFalse(collected["state_change_bubble"])
            self.assertEqual(collected["todo_remind_minutes"], 30)
            dlg.close()

    def test_state_change_bubble_toggle_suppresses_passive_bubbles(self):
        import time

        _ensure_qapp()
        emitted = []
        listener = lambda text="", **kw: emitted.append(text)
        bus.on(EVENT_SKILL_RESULT, listener)
        try:
            sm = StateMachine(PetState.IDLE)
            beh = BehaviorManager(sm, idle_to_sleep_seconds=1, auto_wander=False, state_change_bubble=False)
            beh._last_active_ts = time.monotonic() - 5.0
            beh._on_check()
            self.assertEqual(sm.state, PetState.SLEEPY)
            self.assertEqual(emitted, [])

            beh.state_change_bubble = True
            sm.force_to(PetState.IDLE)
            beh._last_active_ts = time.monotonic() - 5.0
            beh._on_check()
            self.assertEqual(sm.state, PetState.SLEEPY)
            self.assertEqual(len(emitted), 1)
        finally:
            bus.off(EVENT_SKILL_RESULT, listener)

    def test_campus_network_service_skill_offline_and_ui(self):
        from pet.services.campus_net import _is_online_page, login_campus_portal, normalize_portal_url

        self.assertEqual(
            normalize_portal_url("http://202.117.144.205:8605/"),
            "http://202.117.144.205:8605/snnuportal/login.jsp",
        )
        self.assertEqual(
            normalize_portal_url("http://202.117.144.205:8605/snnuportal/login.jsp"),
            "http://202.117.144.205:8605/snnuportal/login.jsp",
        )

        class _FakePortalResp:
            def __init__(self, url: str, body: str):
                self._url = url
                self._raw = body.encode("gbk")

            def geturl(self):
                return self._url

            def read(self):
                return self._raw

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        online_html = '<input type="hidden" id="account" value="42512213@unicom"/>当前登录账号登录时间：'
        login_html = (
            '<form action="login" method="post">'
            '<input type="hidden" name="wlanuserip" value="10.1.2.3"/>'
            '<input type="text" name="account"/><input type="password" name="password"/>'
            '</form>'
        )
        self.assertFalse(_is_online_page("http://202.117.144.205:8605/snnuportal/login.jsp", login_html + "当前登录账号")[0])
        self.assertEqual(_is_online_page("http://202.117.144.205:8605/snnuportal/userstatus.jsp", online_html), (True, "42512213@unicom"))

        # 1) 外网真连通 + Portal 在线状态识别
        fake_opener_online = type(
            "_Op",
            (),
            {"open": staticmethod(lambda req, timeout=8: _FakePortalResp("http://202.117.144.205:8605/snnuportal/userstatus.jsp", online_html))},
        )()
        with patch("pet.services.campus_net.check_internet_online", return_value=(True, "")), \
             patch("urllib.request.build_opener", return_value=fake_opener_online):
            ok, msg, already = login_campus_portal("http://202.117.144.205:8605/", "42512213", "secret")
            self.assertTrue(ok)
            self.assertTrue(already)
            self.assertIn("42512213@unicom", msg)

        # 2) 外网已断开 + 陈旧 userstatus 会话 -> 先 logoff 再重新登录并校验外网恢复
        seen_reqs = []
        logged_off = {"done": False}
        posted = {}

        def _fake_open_stale(req, timeout=8):
            seen_reqs.append(req.full_url)
            if req.get_method() == "GET":
                if "logoff" in req.full_url:
                    logged_off["done"] = True
                    return _FakePortalResp("http://202.117.144.205:8605/snnuportal/login.jsp", login_html)
                if not logged_off["done"]:
                    return _FakePortalResp("http://202.117.144.205:8605/snnuportal/userstatus.jsp", online_html)
                return _FakePortalResp("http://202.117.144.205:8605/snnuportal/login.jsp", login_html)
            posted["url"] = req.full_url
            posted["body"] = req.data.decode("ascii")
            return _FakePortalResp("http://202.117.144.205:8605/snnuportal/userstatus.jsp", online_html)

        fake_opener_stale = type("_Op2", (), {"open": staticmethod(_fake_open_stale)})()
        with patch("pet.services.campus_net.check_internet_online", side_effect=[(False, ""), (True, "")]), \
             patch("urllib.request.build_opener", return_value=fake_opener_stale):
            ok2, msg2, already2 = login_campus_portal("http://202.117.144.205:8605/", "42512213", "pwd123", "unicom")
            self.assertTrue(ok2)
            self.assertFalse(already2)
            self.assertIn("成功", msg2)
            self.assertTrue(any("logoff" in u for u in seen_reqs))
            self.assertEqual(posted["url"], "http://202.117.144.205:8605/snnuportal/login")
            self.assertIn("account=42512213", posted["body"])
            self.assertIn("yys=unicom", posted["body"])

        # 3) 验证码页面绝不绕过，返回 NEED_CAPTCHA
        captcha_html = '<form action="login"><input name="account"/><input name="password"/><input name="checkcode"/></form>'
        fake_opener_cap = type(
            "_Op3",
            (),
            {"open": staticmethod(lambda req, timeout=8: _FakePortalResp("http://202.117.144.205:8605/snnuportal/login.jsp", captcha_html))},
        )()
        with patch("pet.services.campus_net.check_internet_online", return_value=(False, "")), \
             patch("urllib.request.build_opener", return_value=fake_opener_cap):
            ok3, msg3, _ = login_campus_portal("http://202.117.144.205:8605/", "42512213", "pwd123")
            self.assertFalse(ok3)
            self.assertTrue(msg3.startswith("NEED_CAPTCHA:"))

        # 4) 离线规则直达 + SettingsDialog 收集 campus_* 字段
        with patch("pet.skills.builtin.network.connect_campus_network", return_value=(True, "已成功登录 SNNU", False)):
            ag = Agent(llm=None, ctx={})
            self.assertIn("SNNU", ag.handle("连接校园网"))

        _ensure_qapp()
        with tempfile.TemporaryDirectory() as td:
            cfg = Config(Path(td) / "cfg.json")
            am = AssetManager(max_cached_clips=2)
            am.preload(["idle"])
            dlg = SettingsDialog(config=cfg, asset_manager=am)
            dlg.ed_campus_account.setText("42512213")
            dlg.ed_campus_password.setText("secret_pw")
            dlg.sw_campus_auto.setChecked(False)
            collected = dlg._collect_settings()
            self.assertEqual(collected["campus_ssid"], "SNNU")
            self.assertEqual(collected["campus_account"], "42512213")
            self.assertEqual(collected["campus_password"], "secret_pw")
            self.assertFalse(collected["campus_auto_reconnect"])
            dlg.close()

    def test_open_app_vscode_and_quoted_custom_path(self):
        from pet.skills.builtin.system import _APP_EXE_FALLBACKS, _resolve_app_executable

        with tempfile.TemporaryDirectory() as td:
            fake_code = Path(td) / "Code.exe"
            fake_code.write_text("stub", encoding="utf-8")
            with patch.dict(_APP_EXE_FALLBACKS, {"code": (str(fake_code),)}, clear=False), \
                 patch("os.startfile") as mock_start:
                r = execute("open_app", {"name": "vscode"})
                self.assertTrue(r.ok)
                self.assertIn("已", r.message)
                mock_start.assert_called_once_with(str(fake_code))

            # .cmd 脚本用 cmd /c 静默启动而非 os.startfile 报错
            fake_cmd = Path(td) / "code.cmd"
            fake_cmd.write_text("@echo off", encoding="utf-8")
            with patch.dict(_APP_EXE_FALLBACKS, {"code": (), "vscode": (), "vs code": ()}, clear=False), \
                 patch("shutil.which", return_value=str(fake_cmd)), \
                 patch("subprocess.Popen") as mock_popen:
                r2 = execute("open_app", {"name": "vscode"})
                self.assertTrue(r2.ok)
                mock_popen.assert_called_once()
                self.assertEqual(mock_popen.call_args[0][0][:3], ["cmd", "/c", str(fake_cmd)])

        cfg = Config(r"C:\non_existent_v2_cfg.json")
        cfg.set("custom_apps", {"反重力": r'"C:\Apps\Antigravity.lnk"'})
        with patch("os.startfile") as mock_start2:
            r3 = execute("open_app", {"name": "反重力"}, ctx={"config": cfg})
            self.assertTrue(r3.ok)
            mock_start2.assert_called_once_with(r"C:\Apps\Antigravity.lnk")

        self.assertTrue(isinstance(_resolve_app_executable("notepad", "记事本"), str))

    def test_custom_app_prompt_direct_dispatch_and_leading_json_parser(self):
        cfg = Config(r"C:\non_existent_v2_cfg.json")
        cfg.set("custom_apps", {"反重力": r"C:\Apps\Antigravity.lnk"})

        sp = build_system_prompt(cfg)
        self.assertIn("反重力", sp)
        self.assertIn("open_app", sp)

        class _NeverCalledLLM:
            def chat(self, *a, **kw):
                raise AssertionError("自定义软件精确指令不应走 LLM 猜测")

        ag = Agent(llm=_NeverCalledLLM(), ctx={"config": cfg}, config=cfg)
        with patch("os.startfile") as mock_start:
            r1 = ag.handle("反重力")
            r2 = ag.handle("帮我打开反重力")
            self.assertIn("反重力", r1)
            self.assertIn("反重力", r2)
            self.assertEqual(mock_start.call_count, 2)

        # 大模型首行输出 JSON 后又追加自然语言时，必须仍能解析工具而不把 JSON 漏进气泡
        leaked = (
            '{"tool": "search_files", "args": {"keyword": "反重力", "scope": "desktop"}}\n\n'
            '主人，桌面没搜到叫「反重力」的文件或软件呢，文档和下载目录要不要也搜一下？'
        )
        t_name, t_args = parse_tool_call(leaked, list(REGISTRY.keys()))
        self.assertEqual(t_name, "search_files")
        self.assertEqual(t_args, {"keyword": "反重力", "scope": "desktop"})

    def test_notes_natural_language_repeat_snooze_pin_calendar(self):
        import datetime
        from pet.services.notes_service import parse_natural_reminder

        ref = datetime.datetime(2026, 12, 14, 10, 0)  # Monday
        self.assertEqual(parse_remind_time("半小时后", now=ref), "2026-12-14 10:30")
        self.assertEqual(parse_remind_time("明天上午九点半", now=ref), "2026-12-15 09:30")
        self.assertEqual(parse_remind_time("每天8点半", now=ref), "2026-12-15 08:30")
        self.assertEqual(parse_remind_time("每周五下午2点", now=ref), "2026-12-18 14:00")

        r1 = parse_natural_reminder("明天上午九点半提醒我交实验报告", now=ref)
        self.assertEqual(r1, {"content": "交实验报告", "remind_at": "2026-12-15 09:30", "repeat": "once"})
        r2 = parse_natural_reminder("每天8点半背单词", now=ref)
        self.assertEqual(r2, {"content": "背单词", "remind_at": "2026-12-15 08:30", "repeat": "daily"})
        r3 = parse_natural_reminder("每周五下午2点开组会", now=ref)
        self.assertEqual(r3, {"content": "开组会", "remind_at": "2026-12-18 14:00", "repeat": "weekly"})
        r4 = parse_natural_reminder("半小时后提醒我收衣服", now=ref)
        self.assertEqual(r4, {"content": "收衣服", "remind_at": "2026-12-14 10:30", "repeat": "once"})

        with tempfile.TemporaryDirectory() as td:
            ns = NotesService(Path(td) / "notes.json")
            it_daily = ns.add_note("背单词", kind="schedule", remind_at="2026-12-14 08:30", repeat="daily", tag="学习")
            it_pin = ns.add_note("重要汇报", kind="todo", remind_at="2026-12-16 14:00", tag="工作", pinned=True)

            # 置顶排第一
            listed = ns.list_notes()
            self.assertEqual(listed[0]["id"], it_pin["id"])
            # 筛选与搜索
            self.assertEqual(len(ns.list_notes(kind="schedule")), 1)
            self.assertEqual(len(ns.list_notes(query="工作")), 1)
            self.assertEqual(len(ns.list_notes(day="2026-12-18")), 1)  # daily 覆盖后续日期
            self.assertIn("2026-12-18", ns.dates_with_items(2026, 12))

            # daily 提醒触发后自动顺延到下一天且不置 reminded=True
            due = ns.pop_due_reminders(now=datetime.datetime(2026, 12, 14, 9, 0))
            self.assertEqual([x["id"] for x in due], [it_daily["id"]])
            refreshed = ns.list_notes(kind="schedule")[0]
            self.assertEqual(refreshed["remind_at"], "2026-12-15 08:30")
            self.assertFalse(refreshed["reminded"])

            # 推迟 10 分钟 + 编辑 + 删除技能
            snz = ns.snooze_note(it_pin["id"], minutes=10, now=ref)
            self.assertEqual(snz["remind_at"], "2026-12-14 10:10")
            upd = ns.update_note(it_pin["id"], content="重要季度汇报", tag="核心")
            self.assertEqual(upd["content"], "重要季度汇报")
            self.assertEqual(ns.upcoming_reminders(limit=2)[0]["id"], it_pin["id"])

            r_del = execute("delete_note", {"target": "季度汇报"}, ctx={"notes": ns})
            self.assertTrue(r_del.ok)
            self.assertEqual(len(ns.list_notes(kind="todo")), 0)

    def test_agent_history_persistence_and_l0_natural_reminders(self):
        with tempfile.TemporaryDirectory() as td:
            hp = Path(td) / "pet_history.json"
            ns = NotesService(Path(td) / "pet_notes.json")
            ag = Agent(llm=None, ctx={"notes": ns}, history_path=hp)

            resp_rem = ag.handle_rich("明天上午9点半提醒我交实验报告")
            self.assertIn("交实验报告", resp_rem.text)
            self.assertEqual(len(ns.list_notes(kind="schedule")), 1)

            # 倒计时词样仍归 TimerService，不被日程吞掉
            with patch("pet.skills.base.execute") as _:
                pass
            _ensure_qapp()
            ts = TimerService()
            ag_t = Agent(llm=None, ctx={"notes": ns, "timer": ts}, history_path=hp)
            r_timer = ag_t.handle("定一个5分钟倒计时")
            self.assertIn("5", r_timer)
            ts.cancel()

            # 历史记录持久化重载
            ag_reloaded = Agent(llm=None, ctx={"notes": ns}, history_path=hp)
            self.assertGreaterEqual(len(ag_reloaded.display_history), 4)
            self.assertGreaterEqual(len(ag_reloaded.memory), 4)

            ag_reloaded.clear_history()
            self.assertEqual(ag_reloaded.display_history, [])
            self.assertEqual(json.loads(hp.read_text(encoding="utf-8")), [])

    def test_chat_window_themes_and_offscreen_dialog_positioning(self):
        from pet.app import PetApp
        from pet.ui.chat_window import ChatWindow
        from pet.ui.note_editor import MiniCalendarWidget, NoteEditDialog
        from pet.ui.theme import THEMES

        _ensure_qapp()
        self.assertIn("starlight", THEMES)

        am = AssetManager(max_cached_clips=2)
        am.preload(["idle"])

        # 1) ChatWindow 连续对话窗口、4 套主题、草稿互切与内联确认条
        cw = ChatWindow(asset_manager=am)
        for tk in THEMES:
            cw.set_theme(tk)
        cw.set_history(
            [
                {"role": "user", "text": "帮我找文件", "time": "12:00"},
                {"role": "assistant", "text": "找到啦 [[petpath:C:\\Windows\\System32|System32]]", "time": "12:01", "emotion": "happy"},
            ]
        )
        cw.set_busy(True)
        cw.set_busy(False)
        cw.set_draft("继续追问一下")
        self.assertEqual(cw.get_draft(), "继续追问一下")

        compact_drafts = []
        cw.compact_requested.connect(compact_drafts.append)
        cw._request_compact()
        self.assertEqual(compact_drafts, ["继续追问一下"])

        confirm_results = []
        cw.show_confirm("确定锁屏？", on_answer=confirm_results.append)
        self.assertFalse(cw.confirm_bar.isHidden())
        cw.btn_confirm_ok.click()
        self.assertEqual(confirm_results, [True])
        self.assertTrue(cw.confirm_bar.isHidden())
        cw.close()

        # 2) ChatInputBar 展开携带草稿信号
        bar = ChatInputBar()
        expanded = []
        bar.expand_requested.connect(expanded.append)
        bar.edit.setText("草稿带入窗口")
        bar._request_expand()
        self.assertEqual(expanded, ["草稿带入窗口"])
        bar.close()

        # 3) 对话框允许超出屏幕边缘定位（不再硬 clamp 回屏内）
        pw = PetWindow()
        pw.resize(360, 360)
        bb = Bubble()
        cb = ConfirmBubble()
        hp = ChatHistoryPopup()
        bar2 = ChatInputBar()

        class _DummyPosHost:
            window = pw
            bubble = bb
            confirm_bubble = cb
            chat_bar = bar2
            history_popup = hp

            def _position_history_popup(self_inner):
                PetApp._position_history_popup(self_inner)

        host = _DummyPosHost()
        screen = pw.screen().availableGeometry()
        pw.move(screen.left() - 220, screen.top() + 120)
        PetApp._position_chat_bar(host)
        PetApp._position_confirm_bubble(host)
        self.assertLess(bar2.x(), screen.left())
        self.assertLess(cb.x(), screen.left())

        # 人物几乎完全超出底边时气泡不再被硬夹回 screen.bottom()
        pw.move(screen.left() + 80, screen.bottom() - 40)
        bb.resize(220, 90)
        PetApp._position_bubble(host)
        self.assertGreater(bb.y() + bb.height(), screen.bottom())

        pw.close()
        bb.close()
        cb.close()
        hp.close()
        bar2.close()

        # 4) SettingsDialog 日历页 + MiniCalendarWidget + NoteEditDialog + starlight 主题
        with tempfile.TemporaryDirectory() as td:
            cfg = Config(Path(td) / "cfg.json")
            cfg.set("theme", "starlight")
            ns = NotesService(Path(td) / "notes.json")
            ns.add_note("周会", kind="schedule", remind_at="2026-12-20 15:00", repeat="weekly", tag="工作")
            ts = TimerService()
            ts.add_timer(120, "小憩")

            cal = MiniCalendarWidget()
            cal.set_marker_dates({"2026-12-20"})
            cal.select_day("2026-12-20")
            self.assertEqual(cal.selected_day(), "2026-12-20")
            cal.close()

            ndlg = NoteEditDialog(theme_name="starlight", default_day="2026-12-20")
            ndlg.ed_content.setText("写周报")
            payload = ndlg.result_payload()
            self.assertEqual(payload["content"], "写周报")
            ndlg.close()

            dlg = SettingsDialog(config=cfg, asset_manager=am, notes_service=ns, timer_service=ts, initial_tab=5)
            self.assertEqual(dlg.stack.currentIndex(), 5)
            collected = dlg._collect_settings()
            self.assertEqual(collected["theme"], "starlight")
            ts.cancel()
            dlg.close()

    def test_notes_window_quick_capture_views_and_sync(self):
        import datetime
        from pet.core.event_bus import EVENT_NOTES_UPDATED
        from pet.services.notes_service import parse_quick_capture
        from pet.ui.note_editor import NoteItemCard
        from pet.ui.notes_window import NotesWindow
        from pet.ui.theme import THEMES

        ref = datetime.datetime(2026, 12, 18, 16, 0)
        p1 = parse_quick_capture("明天上午九点半交实验报告 #学习", now=ref)
        self.assertEqual(p1["content"], "交实验报告")
        self.assertEqual(p1["remind_at"], "2026-12-19 09:30")
        self.assertEqual(p1["kind"], "schedule")
        self.assertEqual(p1["tag"], "学习")

        p2 = parse_quick_capture("便签：记住检查接口文档 #工作", now=ref)
        self.assertEqual(p2["kind"], "note")
        self.assertEqual(p2["content"], "记住检查接口文档")
        self.assertEqual(p2["tag"], "工作")

        p3 = parse_quick_capture("交材料", now=ref, default_day="2026-12-22")
        self.assertEqual(p3["remind_at"], "2026-12-22 09:00")
        self.assertEqual(p3["kind"], "schedule")

        _ensure_qapp()
        with tempfile.TemporaryDirectory() as td:
            ns = NotesService(Path(td) / "notes.json")
            ts = TimerService()
            updated_hits = []
            handler = lambda **kw: updated_hits.append(1)
            bus.on(EVENT_NOTES_UPDATED, handler)
            try:
                nw = NotesWindow(notes_service=ns, timer_service=ts)
                for tk in THEMES:
                    nw.set_theme(tk)

                # 一行智能速记回车新增
                nw.ed_quick.setText("明天上午9点半交报告 #学习")
                self.assertFalse(nw.lbl_preview_chip.isHidden())
                nw._submit_quick_capture()
                self.assertEqual(nw.ed_quick.text(), "")
                self.assertGreaterEqual(len(updated_hits), 1)
                self.assertEqual(ns.list_tags(), ["学习"])

                # 智能分组与双视图切换
                counts = ns.counts_summary()
                self.assertEqual(counts["pending"], 1)
                self.assertEqual(counts["scheduled"], 1)
                nw._select_bucket("tag:学习")
                nw._switch_view("calendar")
                self.assertEqual(nw.stack.currentIndex(), 1)
                nw._switch_view("list")
                self.assertEqual(nw.stack.currentIndex(), 0)

                # NoteItemCard 默认隐藏悬停操作条
                card = NoteItemCard(ns.list_notes()[0], THEMES["starlight"])
                self.assertTrue(card.action_host.isHidden())
                card.close()
                ts.cancel()
                nw.close()
            finally:
                bus.off(EVENT_NOTES_UPDATED, handler)

    def test_extended_repeat_cycles_quick_menu_timer_and_screenshot(self):
        import datetime
        from PySide6.QtCore import QPoint, QRect
        from pet.core.event_bus import EVENT_START_SCREENSHOT
        from pet.services.notes_service import format_repeat_label, parse_natural_reminder
        from pet.ui.note_editor import NoteEditDialog
        from pet.ui.quick_menu import PetQuickMenu
        from pet.ui.screenshot_tool import PinnedScreenshotWidget, RegionCaptureOverlay
        from pet.ui.theme import THEMES
        from pet.ui.timer_window import TimerWindow

        # 1) 扩展重复周期自然语言解析与到期顺延
        fri = datetime.datetime(2026, 12, 18, 9, 0)  # Friday
        rw = parse_natural_reminder("每个工作日8点半打卡", now=fri)
        self.assertEqual(rw["repeat"], "weekdays")
        self.assertEqual(rw["remind_at"], "2026-12-21 08:30")  # 周五9点后下一个工作日是周一

        r3 = parse_natural_reminder("每3天18:00浇花", now=fri)
        self.assertEqual(r3["repeat"], "every:3:d")
        self.assertEqual(format_repeat_label("every:3:d"), "每3天")
        self.assertEqual(format_repeat_label("weekdays"), "工作日")

        rm = parse_natural_reminder("每月15号10点交房租", now=fri)
        self.assertEqual(rm["repeat"], "monthly")
        self.assertEqual(rm["remind_at"], "2027-01-15 10:00")

        with tempfile.TemporaryDirectory() as td:
            ns = NotesService(Path(td) / "notes.json")
            it_wd = ns.add_note("晨会", kind="schedule", remind_at="2026-12-18 08:30", repeat="weekdays")
            it_mo = ns.add_note("月底复盘", kind="schedule", remind_at="2026-01-31 10:00", repeat="monthly")
            due = ns.pop_due_reminders(now=datetime.datetime(2026, 12, 18, 9, 0))
            self.assertEqual(len(due), 2)
            by_id = {x["id"]: x for x in ns.list_notes()}
            # 周五工作日提醒触发后顺延至下周一（跳过周六周日）
            self.assertEqual(by_id[it_wd["id"]]["remind_at"], "2026-12-21 08:30")
            self.assertFalse(by_id[it_wd["id"]]["reminded"])
            # 月底 1-31 按月顺延后自动贴合月末日期且 > 2026-12-18
            self.assertEqual(by_id[it_mo["id"]]["remind_at"], "2026-12-31 10:00")

        _ensure_qapp()
        # 2) NoteEditDialog 自定义周期选择
        nd = NoteEditDialog(
            item={"id": "x1", "content": "喝水", "remind_at": "2026-12-18 10:00", "repeat": "every:2:h"},
            theme_name="sakura",
        )
        p_init = nd.result_payload()
        self.assertEqual(p_init["repeat"], "every:2:h")
        nd._select_repeat_option("weekdays")
        self.assertEqual(nd.result_payload()["repeat"], "weekdays")
        nd.close()

        # 3) PetQuickMenu 极简重构（无动作演示格）+ 严格防遮挡定位与 PetWindow 右键触发
        from PySide6.QtCore import QPoint, QSize
        from PySide6.QtGui import QContextMenuEvent
        from pet.ui.pet_window import PetWindow
        from pet.ui.quick_menu import compute_non_overlapping_menu_pos

        am = AssetManager(max_cached_clips=2)
        am.preload(["idle"])
        qm = PetQuickMenu(asset_manager=am)
        for tk in THEMES:
            qm.set_theme(tk)
        qm.set_theme("sakura")
        qm.adjustSize()
        self.assertLess(qm.sizeHint().height(), 500)

        fired_timer = []
        qm.open_timer.connect(lambda: fired_timer.append(1))
        qm._emit_timer()
        self.assertEqual(len(fired_timer), 1)

        # 验证 5 种边界位置（居中、靠右、靠左、右下角、半出屏）均严格不与角色重叠
        scr = QRect(0, 0, 1920, 1040)
        msz = qm.size()
        for char_r in (
            QRect(700, 400, 180, 280),
            QRect(1720, 400, 180, 280),
            QRect(10, 400, 180, 280),
            QRect(1720, 740, 180, 280),
            QRect(1840, 400, 180, 280),
        ):
            pt = compute_non_overlapping_menu_pos(char_r, msz, scr, gap=8)
            self.assertFalse(QRect(pt, msz).intersects(char_r), f"浮盘遮挡人物: {char_r} vs {pt}")

        pw = PetWindow()
        pw.play_clip(am.get("idle"))
        pw.move(600, 300)
        char_rect = pw.character_global_rect()
        self.assertLess(char_rect.width(), pw.width())  # 紧凑轮廓应窄于透明大画布
        popped = []
        pw.context_menu_requested.connect(
            lambda pt: (popped.append(pt), qm.popup_at(pt, anchor_rect=pw.character_global_rect()))
        )
        pw.contextMenuEvent(QContextMenuEvent(QContextMenuEvent.Reason.Mouse, QPoint(180, 180), QPoint(780, 480)))
        self.assertEqual(len(popped), 1)
        self.assertTrue(qm.isVisible())
        self.assertFalse(qm.geometry().intersects(char_rect))
        qm.close()
        pw.close()

        # 4) TimerService 暂停/续时 + TimerWindow 双模式与迷你胶囊
        ts = TimerService()
        tid = ts.add_timer(600, "番茄钟")
        self.assertTrue(ts.toggle_pause(tid))
        before_left = ts.list_timers()[0]["left"]
        ts._handle_tick()
        self.assertEqual(ts.list_timers()[0]["left"], before_left)  # 暂停不扣秒
        self.assertFalse(ts.toggle_pause(tid))
        extended = ts.add_seconds(tid, 300)
        self.assertEqual(extended["left"], before_left + 300)

        tw = TimerWindow(timer_service=ts)
        for tk in THEMES:
            tw.set_theme(tk)
        tw._switch_mode("stopwatch")
        self.assertEqual(tw._mode, "stopwatch")
        tw._switch_mode("countdown")
        tw.set_mini_mode(True)
        self.assertTrue(tw._mini_mode)
        tw.set_mini_mode(False)
        tw.close()
        ts.cancel()

        # 5) 区域截图遮罩 + 贴图置顶 + region 技能触发事件
        pm = QPixmap(320, 200)
        pm.fill()
        ov = RegionCaptureOverlay(pm, QRect(0, 0, 320, 200), theme_name="sakura")
        ov._selection = QRect(20, 20, 120, 80)
        cropped = ov._cropped_selection()
        self.assertEqual(cropped.width(), 120)
        self.assertEqual(cropped.height(), 80)
        ov.close()

        pin_w = PinnedScreenshotWidget(cropped, theme_name="starlight")
        pin_w._apply_scale(1.5)
        self.assertGreater(pin_w.width(), 150)
        pin_w.close()

        shot_events = []
        listener = lambda **kw: shot_events.append(1)
        bus.on(EVENT_START_SCREENSHOT, listener)
        try:
            r_reg = execute("take_screenshot", {"mode": "region"}, ctx={"bus": bus})
            self.assertTrue(r_reg.ok)
            self.assertEqual(len(shot_events), 1)
        finally:
            bus.off(EVENT_START_SCREENSHOT, listener)

    def test_tts_service_emotions_backends_cache_and_settings_ui(self):
        import base64
        import io
        import json
        import threading
        import wave
        from unittest.mock import patch
        from PySide6.QtWidgets import QApplication
        from pet.core.asset_manager import AssetManager
        from pet.core.config import Config
        from pet.services.notes_service import NotesService
        from pet.services.timer_service import TimerService
        from pet.services.tts_service import (
            EmotionRefBank,
            TTSService,
            clean_text_for_tts,
            infer_emotion,
        )
        from pet.ui.chat_window import ChatWindow
        from pet.ui.quick_menu import PetQuickMenu
        from pet.ui.settings_dialog import SettingsDialog

        app = QApplication.instance() or QApplication([])

        # 1) 文本清洗与情绪推断
        cleaned = clean_text_for_tts("帮你找到啦 [[petpath:C:\\Users\\123\\Desktop\\report.pdf]] 请查收 https://example.com **好耶** `ok`")
        self.assertIn("report.pdf", cleaned)
        self.assertNotIn("petpath", cleaned)
        self.assertNotIn("https://", cleaned)
        self.assertNotIn("**", cleaned)

        self.assertEqual(infer_emotion("随便一句话", state="shy"), "shy")
        self.assertEqual(infer_emotion("随便一句话", state="sleepy"), "sleepy")
        self.assertEqual(infer_emotion("哼！你个大坏蛋", state="idle"), "angry")
        self.assertEqual(infer_emotion("对不起，没找到这个文件", state="idle"), "sad")
        self.assertEqual(infer_emotion("好耶，已经帮你打开啦！", state="idle"), "happy")
        self.assertEqual(infer_emotion("明天提醒我交作业", state="reminder"), "tender")

        # 2) 真白 8 种实听精选情绪参考语音库完整性校验
        bank = EmotionRefBank()
        emos = bank.list_emotions()
        self.assertEqual(len(emos), 8)
        for key in ("neutral", "happy", "shy", "angry", "sad", "curious", "sleepy", "tender"):
            meta = bank.get(key)
            self.assertIsNotNone(meta)
            self.assertTrue(meta["exists"], f"缺少情绪参考音: {key}")
            self.assertTrue(meta["text"])
            self.assertGreaterEqual(meta["duration"], 3.5)
            self.assertLessEqual(meta["duration"], 9.5)

        # 构造一份合法的测试 WAV 与 FakePlayer
        wav_buf = io.BytesIO()
        with wave.open(wav_buf, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(32000)
            wf.writeframes(b"\x01\x00" * 3200)
        sample_wav_bytes = wav_buf.getvalue()

        class _FakePlayer:
            def __init__(self):
                self.volume = 85
                self.opened = []
                self.written = bytearray()
                self.stopped = 0

            def set_volume(self, v):
                self.volume = v

            def open(self, sr, ch=1, bits=16):
                self.opened.append((sr, ch, bits))
                return True

            def write(self, data):
                self.written.extend(data)
                return True

            def wait_drain(self, cancel_ev=None):
                return

            def stop(self):
                self.stopped += 1

            def close(self):
                return

        class _FakeHTTPResp:
            def __init__(self, body: bytes):
                self._bio = io.BytesIO(body)
                self.status = 200

            def read(self, n=-1):
                return self._bio.read(n)

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        with tempfile.TemporaryDirectory() as td:
            player = _FakePlayer()
            cfg = Config(Path(td) / "cfg.json")
            cfg.update(
                {
                    "tts_enabled": True,
                    "tts_provider": "gpt_sovits",
                    "tts_cache_enabled": True,
                    "tts_emotion_mapping": True,
                    "tts_gsv_url": "http://127.0.0.1:9880",
                }
            )
            svc = TTSService(config=cfg, cache_dir=Path(td) / "cache", player=player)
            try:
                seen_payloads = []

                def fake_urlopen(req, timeout=30):
                    raw_d = req.data.decode("utf-8") if req.data else "{}"
                    seen_payloads.append((req.full_url, json.loads(raw_d)))
                    if "generativelanguage" in req.full_url:
                        pcm_b64 = base64.b64encode(b"\x02\x00" * 2400).decode("ascii")
                        body = json.dumps(
                            {
                                "candidates": [
                                    {
                                        "content": {
                                            "parts": [
                                                {
                                                    "inlineData": {
                                                        "mimeType": "audio/L16;codec=pcm;rate=24000",
                                                        "data": pcm_b64,
                                                    }
                                                }
                                            ]
                                        }
                                    }
                                ]
                            }
                        ).encode("utf-8")
                        return _FakeHTTPResp(body)
                    return _FakeHTTPResp(sample_wav_bytes)

                with patch("urllib.request.urlopen", side_effect=fake_urlopen):
                    # 3A) GPT-SoVITS 首次合成 + 自动按情绪选用 shy.wav + 写入缓存
                    ev = threading.Event()
                    svc._execute_speak("主人夸得真白都害羞了", "shy", ev)
                    self.assertEqual(len(seen_payloads), 1)
                    self.assertTrue(seen_payloads[0][1]["ref_audio_path"].endswith("shy.wav"))
                    self.assertGreater(len(player.written), 4000)

                    # 3B) 同句二次播放命中本地缓存，零 HTTP 请求
                    prev_written = len(player.written)
                    svc._execute_speak("主人夸得真白都害羞了", "shy", ev)
                    self.assertEqual(len(seen_payloads), 1)
                    self.assertGreater(len(player.written), prev_written)

                    # 3C) 切到 Gemini Flash TTS 后端
                    cfg.update(
                        {
                            "tts_provider": "gemini",
                            "tts_gemini_api_key": "fake-key",
                            "tts_gemini_model": "gemini-3.8-flash-tts",
                            "tts_gemini_voice": "Aoede",
                        }
                    )
                    svc.apply_config(cfg)
                    svc._execute_speak("提醒时间到啦", "tender", ev)
                    self.assertEqual(len(seen_payloads), 2)
                    self.assertIn("gemini-3.8-flash-tts", seen_payloads[1][0])
                    self.assertEqual(player.opened[-1][0], 24000)

                    # 3D) 切到 OpenAI 兼容后端
                    cfg.update(
                        {
                            "tts_provider": "openai",
                            "tts_openai_base_url": "https://api.example.com/v1",
                            "tts_openai_api_key": "sk-test",
                            "tts_openai_model": "tts-1",
                            "tts_openai_voice": "nova",
                        }
                    )
                    svc.apply_config(cfg)
                    svc._execute_speak("测试兼容语音接口", "neutral", ev)
                    self.assertEqual(len(seen_payloads), 3)
                    self.assertTrue(seen_payloads[2][0].endswith("/audio/speech"))

                cnt, _ = svc.cache_stats()
                self.assertGreaterEqual(cnt, 1)
                self.assertEqual(svc.clear_cache(), cnt)

                # 4) SettingsDialog Tab 3 (语音与播报) + QuickMenu/ChatWindow 语音按钮冒烟
                am = AssetManager(max_cached_clips=2)
                ns = NotesService(Path(td) / "notes.json")
                ts = TimerService()
                dlg = SettingsDialog(
                    config=cfg,
                    asset_manager=am,
                    notes_service=ns,
                    timer_service=ts,
                    tts_service=svc,
                    initial_tab=3,
                )
                self.assertEqual(dlg.stack.currentIndex(), 3)
                self.assertEqual(len(dlg._emo_ref_cards), 8)
                dlg._select_tts_provider("gpt_sovits")
                self.assertFalse(dlg.panel_tts_gsv.isHidden())
                self.assertTrue(dlg.panel_tts_gemini.isHidden())
                dlg._select_tts_provider("gemini")
                self.assertFalse(dlg.panel_tts_gemini.isHidden())
                dlg._select_tts_provider("openai")
                self.assertFalse(dlg.panel_tts_openai.isHidden())
                collected = dlg._collect_settings()
                self.assertEqual(collected["tts_provider"], "openai")
                self.assertEqual(collected["tts_gemini_voice"], "Aoede")
                dlg.close()

                cw = ChatWindow(asset_manager=am)
                cw.set_tts_state(True, speaking=True)
                cw.close()

                qm = PetQuickMenu(asset_manager=am)
                toggled = []
                cycled_langs = []
                qm.toggle_tts.connect(toggled.append)
                qm.cycle_tts_language.connect(cycled_langs.append)
                qm._emit_toggle_tts()
                qm._emit_cycle_lang()
                qm._emit_cycle_lang()
                qm._emit_cycle_lang()
                self.assertEqual(toggled, [True])
                self.assertEqual(cycled_langs, ["ja", "en", "zh"])
                qm.close()
                ts.cancel()
            finally:
                svc.shutdown()

    def test_single_instance_guard_voice_bubble_sync_and_3lang_tts(self):
        import io
        import json
        import threading
        import uuid
        import wave
        from unittest.mock import patch
        from PySide6.QtWidgets import QApplication
        from pet.core.config import Config
        from pet.core.event_bus import EVENT_TTS_STATE, bus
        from pet.core.single_instance import SingleInstanceGuard
        from pet.services.tts_service import TTSService, detect_text_language
        from pet.ui.bubble import Bubble

        app = QApplication.instance() or QApplication([])

        # 1) 单实例互斥锁 + IPC 唤醒已有实例验证
        uid = uuid.uuid4().hex[:10]
        g1 = SingleInstanceGuard(mutex_name=f"Local\\TestPetMutex_{uid}", ipc_name=f"TestPetIPC_{uid}")
        g2 = SingleInstanceGuard(mutex_name=f"Local\\TestPetMutex_{uid}", ipc_name=f"TestPetIPC_{uid}")
        activated = []
        g1.set_activate_callback(lambda: activated.append(1))
        try:
            self.assertTrue(g1.acquire())
            self.assertFalse(g2.acquire())
            self.assertTrue(g2.notify_existing(timeout_ms=500))
            for _ in range(15):
                app.processEvents()
                if activated:
                    break
                time.sleep(0.02)
            self.assertEqual(len(activated), 1)
        finally:
            g1.release()
            g2.release()
        # 首个实例释放后，新实例应可重新抢占成功
        g3 = SingleInstanceGuard(mutex_name=f"Local\\TestPetMutex_{uid}", ipc_name=f"TestPetIPC_{uid}")
        try:
            self.assertTrue(g3.acquire())
        finally:
            g3.release()

        # 2) 气泡语音驻留锁定与结束释放
        b = Bubble()
        b.show_text("真白正在开口说话，气泡绝不会提前消失~", ms=0)
        self.assertTrue(b._pinned_for_speech)
        self.assertFalse(b._hide_timer.isActive())
        b.release_speech_pin(grace_ms=1500)
        self.assertFalse(b._pinned_for_speech)
        self.assertTrue(b._hide_timer.isActive())
        b.close()

        # 3) 中/日/英三语切换、跨语自动意译与精确阶段广播（synthesizing -> playing -> idle）
        self.assertEqual(detect_text_language("こんにちは、真白だよ"), "ja")
        self.assertEqual(detect_text_language("Hello master"), "en")
        self.assertEqual(detect_text_language("主人你好呀"), "zh")

        wav_buf = io.BytesIO()
        with wave.open(wav_buf, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(32000)
            wf.writeframes(b"\x01\x00" * 3200)
        wav_bytes = wav_buf.getvalue()

        class _MockPlayer:
            def set_volume(self, v): pass
            def open(self, sr, ch=1, bits=16): return True
            def write(self, data): return True
            def wait_drain(self, cancel_ev=None): pass
            def stop(self): pass
            def close(self): pass

        class _Resp:
            def __init__(self, b: bytes):
                self._bio = io.BytesIO(b)
                self.status = 200
            def read(self, n=-1): return self._bio.read(n)
            def __enter__(self): return self
            def __exit__(self, *a): return False

        phases = []
        listener = lambda phase="", req_id=0, **kw: phases.append((phase, req_id))
        bus.on(EVENT_TTS_STATE, listener)
        try:
            with tempfile.TemporaryDirectory() as td:
                cfg = Config(Path(td) / "cfg.json")
                cfg.update({"tts_enabled": True, "tts_provider": "gpt_sovits", "tts_language": "ja", "tts_auto_translate": True})
                svc = TTSService(
                    config=cfg,
                    cache_dir=Path(td) / "cache",
                    player=_MockPlayer(),
                    translator=lambda txt, lang: "ご主人様、こんにちは！" if lang == "ja" else "Hello master!",
                )
                try:
                    sent = []
                    def fake_open(req, timeout=30):
                        sent.append(json.loads(req.data.decode("utf-8")))
                        return _Resp(wav_bytes)
                    with patch("urllib.request.urlopen", side_effect=fake_open):
                        svc._execute_speak("主人你好呀", "happy", threading.Event(), target_lang="ja", req_id=7)
                        svc._execute_speak("主人你好呀", "happy", threading.Event(), target_lang="en", req_id=8)
                        svc._execute_speak("主人你好呀", "happy", threading.Event(), target_lang="zh", req_id=9)
                    self.assertEqual([s["text_lang"] for s in sent], ["ja", "en", "zh"])
                    self.assertEqual(sent[0]["text"], "ご主人様、こんにちは！")
                    self.assertEqual(sent[1]["text"], "Hello master!")
                    self.assertEqual(sent[2]["text"], "主人你好呀。")
                    req7_phases = [p for p, rid in phases if rid == 7]
                    self.assertEqual(req7_phases, ["synthesizing", "playing", "idle"])
                finally:
                    svc.shutdown()
        finally:
            bus.off(EVENT_TTS_STATE, listener)

    def test_v27_bilingual_tts_stability_bubble_selection_and_chat_scroll(self):
        import array
        import io
        import json
        import math
        import threading
        import time
        import wave
        from unittest.mock import patch
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QApplication
        from pet.agent.agent import Agent, extract_emotion_tag, parse_bilingual_reply
        from pet.core.asset_manager import AssetManager
        from pet.core.config import Config
        from pet.services.tts_service import (
            TTSService,
            clean_text_for_tts,
            compact_pcm_pauses,
            infer_emotion,
            resolve_tts_emotion,
            split_sentences_for_tts,
        )
        from pet.ui.bubble import Bubble
        from pet.ui.chat_window import ChatWindow
        from pet.ui.settings_dialog import SettingsDialog

        app = QApplication.instance() or QApplication([])

        # 1) 情绪否定语境防误触 + 稳重模式柔化 + 口语读法规范化
        self.assertEqual(infer_emotion("主人别生气啦，喝杯热茶消消气"), "tender")
        self.assertEqual(infer_emotion("主人别难过，这样改就不会出错啦"), "tender")
        self.assertEqual(infer_emotion("写代码辛苦啦，记得休息一下哦"), "tender")
        self.assertEqual(infer_emotion("为什么 Python 的缩进语法这么简洁呢"), "neutral")
        self.assertEqual(infer_emotion("好困呀，晚安主人"), "sleepy")
        self.assertEqual(
            resolve_tts_emotion("angry", "这是一段超过五十个字的详细技术解释，用来说明为什么需要把采样温度调低并按完整句子切分语音内容。", "balanced"),
            "neutral",
        )
        self.assertEqual(resolve_tts_emotion("angry", "哼！大坏蛋！", "balanced"), "angry")
        self.assertEqual(resolve_tts_emotion("sad", "对不起", "neutral_only"), "neutral")

        norm_zh = clean_text_for_tts("*叹气* （轻笑）现在 18:30，CPU 占用 45.5%……真白陪着你~", lang="zh")
        self.assertNotIn("叹气", norm_zh)
        self.assertNotIn("轻笑", norm_zh)
        self.assertIn("18点30分", norm_zh)
        self.assertIn("C P U", norm_zh)
        self.assertIn("百分之45点5", norm_zh)
        self.assertNotIn("……", norm_zh)
        self.assertNotIn("~", norm_zh)

        norm_ja = clean_text_for_tts("真白だよ！100%応援してるよ……", lang="ja")
        self.assertIn("ましろ", norm_ja)
        self.assertIn("100パーセント", norm_ja)

        # 智能分句：句内逗号不碎切，超长句按中点切分
        sents = split_sentences_for_tts("主人好呀，今天写代码辛苦啦！记得喝口水，站起来活动一下哦。", lang="zh")
        self.assertEqual(len(sents), 2)
        self.assertIn("，", sents[0])

        # 2) 纯 Python PCM 停顿压紧（1.2s 异常句中静音压紧到 ~0.17s，保留有效语音）
        sr = 16000
        tone = array.array("h", [int(9000 * math.sin(2 * math.pi * 440 * i / sr)) for i in range(int(sr * 0.4))])
        long_gap = array.array("h", [0] * int(sr * 1.2))
        lead_sil = array.array("h", [0] * int(sr * 0.4))
        raw_pcm = (lead_sil + tone + long_gap + tone + lead_sil).tobytes()
        compacted = compact_pcm_pauses(raw_pcm, sr)
        self.assertLess(len(compacted), len(raw_pcm) * 0.62)
        self.assertGreater(len(compacted), len(tone.tobytes()) * 1.8)

        # 3) GPT-SoVITS 早停漏句 & 长拖音自动检测、防塌缩多路重试与兜底压紧
        from pet.services.tts_service import (
            _prepare_gsv_chunk_text,
            detect_pcm_drone,
            parse_wav_header,
            trim_pcm_drones,
        )

        self.assertEqual(_prepare_gsv_chunk_text("它看起来像网页连接，", "zh"), "它看起来像网页连接。")
        self.assertEqual(_prepare_gsv_chunk_text("Opened in Microsoft Edge:", "en"), "Opened in Microsoft Edge.")

        def _make_wav(dur_sec: float, amp: int = 8000, rate: int = 16000, modulated: bool = True) -> bytes:
            n = int(rate * dur_sec)
            if modulated:
                # 模拟正常语音：音高与包络周期性起伏，不应被误判为长拖音
                arr = array.array(
                    "h",
                    [
                        int(
                            amp
                            * (0.35 + 0.65 * abs(math.sin(2 * math.pi * 4.2 * i / rate)))
                            * math.sin(2 * math.pi * (280 + 180 * math.sin(2 * math.pi * 3.1 * i / rate)) * i / rate)
                        )
                        for i in range(n)
                    ],
                )
            else:
                # 模拟卡顿元音/蜂鸣拖音：长时间稳态恒定频谱与恒定幅度
                arr = array.array("h", [int(amp * math.sin(2 * math.pi * 380 * i / rate)) for i in range(n)])
            bio = io.BytesIO()
            with wave.open(bio, "wb") as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(rate)
                wf.writeframes(arr.tobytes())
            return bio.getvalue()

        short_broken_wav = _make_wav(0.12, amp=8000, modulated=True)
        drone_broken_wav = _make_wav(2.4, amp=8000, modulated=False)
        healthy_wav = _make_wav(1.8, amp=8000, modulated=True)

        # 验证纯 Python 拖音检测器：对正常起伏语音零误报，对 2.4s 稳态拖音精准检出，且兜底压缩可收紧尾音
        sr_d, _, _, off_d = parse_wav_header(drone_broken_wav)
        max_d_bad, tot_d_bad, _ = detect_pcm_drone(drone_broken_wav[off_d:], sr_d)
        self.assertGreaterEqual(max_d_bad, 1.8)
        self.assertGreaterEqual(tot_d_bad, 1.8)
        trimmed_pcm = trim_pcm_drones(drone_broken_wav[off_d:], sr_d)
        self.assertLess(len(trimmed_pcm), len(drone_broken_wav[off_d:]) // 2)
        sr_h, _, _, off_h = parse_wav_header(healthy_wav)
        max_d_ok, _, _ = detect_pcm_drone(healthy_wav[off_h:], sr_h)
        self.assertLess(max_d_ok, 0.72)

        class _BufResp:
            def __init__(self, b: bytes):
                self._bio = io.BytesIO(b)
                self.status = 200
            def read(self, n=-1): return self._bio.read(n)
            def __enter__(self): return self
            def __exit__(self, *a): return False

        class _CapPlayer:
            def __init__(self): self.written = bytearray()
            def set_volume(self, v): pass
            def open(self, sr, ch=1, bits=16): return True
            def write(self, data): self.written.extend(data); return True
            def wait_drain(self, cancel_ev=None): pass
            def stop(self): pass
            def close(self): pass

        with tempfile.TemporaryDirectory() as td:
            cfg = Config(Path(td) / "cfg.json")
            cfg.update({"tts_enabled": True, "tts_provider": "gpt_sovits", "tts_gsv_streaming_mode": 1, "tts_cache_enabled": False})
            pl = _CapPlayer()
            svc = TTSService(config=cfg, cache_dir=Path(td) / "cache", player=pl)
            try:
                calls = []
                def fake_retry_open(req, timeout=60):
                    body = json.loads(req.data.decode("utf-8"))
                    calls.append(body)
                    return _BufResp(short_broken_wav if len(calls) == 1 else healthy_wav)
                with patch("urllib.request.urlopen", side_effect=fake_retry_open):
                    svc._execute_speak("这是一句完整测试防漏句重试机制的长句哦！", "angry", threading.Event(), target_lang="zh", req_id=1)
                self.assertEqual(len(calls), 2)
                self.assertEqual(calls[0]["text_split_method"], "cut0")
                self.assertEqual(calls[0]["top_p"], 1.0)
                self.assertGreaterEqual(calls[0]["repetition_penalty"], 1.45)
                self.assertEqual(calls[1]["seed"], -1)
                self.assertGreaterEqual(calls[1]["repetition_penalty"], 1.55)
                self.assertTrue(calls[1]["ref_audio_path"].endswith("neutral.wav"))
                self.assertGreater(len(pl.written), 16000 * 2)

                # 拖音自动检出并重试替换（首包 2.4s 稳态拖音 -> 自动换参重试拿到健康语音）
                drone_calls = []
                pl.written.clear()
                def fake_drone_open(req, timeout=60):
                    body = json.loads(req.data.decode("utf-8"))
                    drone_calls.append(body)
                    return _BufResp(drone_broken_wav if len(drone_calls) == 1 else healthy_wav)
                with patch("urllib.request.urlopen", side_effect=fake_drone_open):
                    svc._execute_speak("Opened in Microsoft Edge:", "neutral", threading.Event(), target_lang="en", req_id=2)
                self.assertEqual(len(drone_calls), 2)
                self.assertTrue(drone_calls[0]["text"].endswith("."))
                max_d_out, _, _ = detect_pcm_drone(bytes(pl.written), 16000)
                self.assertLess(max_d_out, 0.72)
            finally:
                svc.shutdown()

            # 4) Agent 双语对照回复（日语 / 英语）+ 情绪标签提取 + 历史记录存储
            emo_t, stripped_t = extract_emotion_tag("[emo:tender] 别难过啦")
            self.assertEqual((emo_t, stripped_t), ("tender", "别难过啦"))
            sp_ja, zh_ja = parse_bilingual_reply("ご主人様、こんにちは！\n[zh] 主人好呀！", "ja")
            self.assertEqual(sp_ja, "ご主人様、こんにちは！")
            self.assertEqual(zh_ja, "主人好呀！")

            class _FakeBilingualLLM:
                def chat(self, messages, temperature=0.0):
                    return "[emo:happy] ご主人様、今日も一緒に頑張ろうね！\n[zh] 主人，今天也一起加油吧！"

            cfg.update({"tts_language": "ja", "tts_bilingual_text": True})
            ag = Agent(llm=_FakeBilingualLLM(), config=cfg)
            resp = ag.handle_rich("你好真白")
            self.assertEqual(resp.spoken_lang, "ja")
            self.assertEqual(resp.spoken_text, "ご主人様、今日も一緒に頑張ろうね！")
            self.assertEqual(resp.zh_text, "主人，今天也一起加油吧！")
            self.assertEqual(resp.tts_emotion, "happy")
            self.assertEqual(ag.display_history[-1]["spoken_lang"], "ja")
            self.assertEqual(ag.display_history[-1]["zh_text"], "主人，今天也一起加油吧！")

            # 5) Bubble 鼠标文本选中、复制选中文本、双语展示与防误隐藏
            bub = Bubble()
            bub.show_text(
                "ご主人様、こんにちは！\n主人好呀！",
                ms=5000,
                spoken_text="ご主人様、こんにちは！",
                spoken_lang="ja",
                zh_text="主人好呀！",
            )
            flags = bub._label.textInteractionFlags()
            self.assertTrue(bool(flags & Qt.TextInteractionFlag.TextSelectableByMouse))
            self.assertTrue(bool(flags & Qt.TextInteractionFlag.LinksAccessibleByMouse))
            self.assertIn("[日本語]", bub._label.text())
            self.assertIn("[中]", bub._label.text())
            bub._label.setSelection(0, 6)
            self.assertTrue(bub._label.hasSelectedText())
            bub._on_hide_timeout()
            self.assertTrue(bub.isVisible())
            bub._copy_text()
            self.assertEqual(QApplication.clipboard().text(), bub._label.selectedText().strip())
            bub.close()

            # 6) ChatWindow 连续多轮回复 + TTS 状态切换后始终保持滚动条在底部（不再跳到最上方）
            am = AssetManager(max_cached_clips=2)
            cw = ChatWindow(asset_manager=am)
            cw.resize(420, 420)
            cw.show()
            hist = []
            for idx in range(12):
                hist.append({"role": "user", "text": f"第 {idx + 1} 轮提问：聊聊今天的学习计划", "time": "21:00"})
                hist.append(
                    {
                        "role": "assistant",
                        "text": f"Hello master, round {idx + 1}!\n主人好呀，这是第 {idx + 1} 轮比较长的详细回复，用来撑开足够高的聊天列表。",
                        "spoken_text": f"Hello master, round {idx + 1}!",
                        "spoken_lang": "en",
                        "zh_text": f"主人好呀，这是第 {idx + 1} 轮比较长的详细回复，用来撑开足够高的聊天列表。",
                        "time": "21:00",
                        "emotion": "happy",
                    }
                )
            cw.set_history(hist)
            for _ in range(10):
                app.processEvents()
                time.sleep(0.015)

            sb = cw.scroll.verticalScrollBar()
            self.assertGreater(sb.maximum(), 100)
            self.assertGreaterEqual(sb.value(), sb.maximum() - 4)

            # 模拟发送新一轮 -> busy -> 回复落地 -> TTS 状态连续变化（synthesizing / playing / idle）
            cw.set_busy(True)
            app.processEvents()
            hist.append({"role": "user", "text": "最后一轮追问", "time": "21:05"})
            hist.append({"role": "assistant", "text": "收到啦，一直在最底部陪着主人！", "time": "21:05", "emotion": "happy"})
            cw.set_busy(False)
            cw.set_history(hist)
            cw.set_tts_state(True, speaking=True)
            cw.set_tts_state(True, speaking=False)
            for _ in range(12):
                app.processEvents()
                time.sleep(0.015)
            self.assertGreaterEqual(sb.value(), sb.maximum() - 4)
            cw.close()

            # 7) SettingsDialog 双语与情绪风格控件读写校验
            dlg = SettingsDialog(config=cfg, asset_manager=am, initial_tab=3)
            self.assertTrue(dlg.sw_tts_bilingual.isChecked())
            self.assertEqual(dlg.seg_tts_emo_style.value(), "balanced")
            dlg.sw_tts_bilingual.setChecked(False)
            dlg.seg_tts_emo_style.setValue("expressive")
            c_out = dlg._collect_settings()
            self.assertFalse(c_out["tts_bilingual_text"])
            self.assertEqual(c_out["tts_emotion_style"], "expressive")
            dlg.close()

    def test_v28_gsv_idle_hibernate_auto_wake_and_atlas_memory_slim(self):
        import array
        import io
        import math
        import threading
        import time
        import urllib.error
        import wave
        from unittest.mock import patch
        from PySide6.QtCore import QPoint
        from pet.core.asset_manager import AssetManager
        from pet.core.config import Config
        from pet.services.tts_service import TTSService
        from pet.ui.pet_window import PetWindow
        from pet.ui.settings_dialog import SettingsDialog

        _ensure_qapp()

        # 1) 单图集直绘 AssetManager：默认 LRU=2、sheet 非空、frame_at / frames[0] 可用、trim_memory 释放额外动画
        am = AssetManager()
        self.assertEqual(am.max_cached_clips, 2)
        idle_clip = am.get("idle")
        self.assertIsNotNone(idle_clip.sheet)
        self.assertGreater(idle_clip.frame_count, 10)
        self.assertEqual(len(idle_clip.frames), idle_clip.frame_count)
        self.assertFalse(idle_clip.frames[0].isNull())

        am.get("wave")
        am.get("happy")
        self.assertIn("idle", am._cache)
        self.assertLessEqual(len(am._cache), 2)
        am.trim_memory()
        self.assertEqual(list(am._cache.keys()), ["idle"])

        pw = PetWindow()
        pw.play_clip(idle_clip)
        pw.show()
        pm_grab = pw.grab()
        self.assertFalse(pm_grab.isNull())
        rect_c = pw.character_global_rect()
        self.assertGreater(rect_c.width(), 20)
        self.assertIsInstance(pw._is_on_character(QPoint(pw.width() // 2, pw.height() // 2)), bool)
        pw.close()

        # 2) 本地 GPT-SoVITS 空闲自动休眠 + 说话自动按需唤醒
        def _make_speech_wav(dur_sec: float = 1.6, rate: int = 16000) -> bytes:
            n = int(rate * dur_sec)
            arr = array.array(
                "h",
                [
                    int(
                        7000
                        * (0.35 + 0.65 * abs(math.sin(2 * math.pi * 4.0 * i / rate)))
                        * math.sin(2 * math.pi * (300 + 160 * math.sin(2 * math.pi * 3.0 * i / rate)) * i / rate)
                    )
                    for i in range(n)
                ],
            )
            bio = io.BytesIO()
            with wave.open(bio, "wb") as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(rate)
                wf.writeframes(arr.tobytes())
            return bio.getvalue()

        ok_wav = _make_speech_wav()

        class _Resp:
            def __init__(self, b: bytes):
                self._bio = io.BytesIO(b)
                self.status = 200
            def read(self, n=-1): return self._bio.read(n)
            def __enter__(self): return self
            def __exit__(self, *a): return False

        class _Player:
            def __init__(self): self.buf = bytearray()
            def set_volume(self, v): pass
            def open(self, sr, ch=1, bits=16): return True
            def write(self, data): self.buf.extend(data); return True
            def wait_drain(self, cancel_ev=None): pass
            def stop(self): pass
            def close(self): pass

        with tempfile.TemporaryDirectory() as td:
            fake_gsv = Path(td) / "gsv"
            (fake_gsv / "runtime").mkdir(parents=True)
            (fake_gsv / "runtime" / "python.exe").write_bytes(b"")
            (fake_gsv / "api_v2.py").write_text("", encoding="utf-8")

            cfg = Config(Path(td) / "cfg.json")
            cfg.update(
                {
                    "tts_enabled": True,
                    "tts_provider": "gpt_sovits",
                    "tts_gsv_root": str(fake_gsv),
                    "tts_gsv_idle_unload_minutes": 15,
                    "tts_gsv_mem_guard_percent": 95,
                    "tts_gsv_on_demand_wake": True,
                    "tts_cache_enabled": False,
                }
            )
            pl = _Player()
            svc = TTSService(config=cfg, cache_dir=Path(td) / "cache", player=pl)
            svc._mem_reader = lambda: (70.0, 65.0, 4.5, 10.0)
            try:
                self.assertTrue(svc.can_auto_wake_local_gsv())
                # 空闲未到阈值不关闭；超过 15 分钟自动关闭模型并同步把语音开关置为 False
                svc._last_gsv_activity_ts = time.monotonic() - 120.0
                with patch.object(svc.gsv_manager, "is_running", return_value=True), patch.object(
                    svc.gsv_manager, "stop", return_value=True
                ) as mock_stop:
                    self.assertFalse(svc.check_idle_unload())
                    svc._last_gsv_activity_ts = time.monotonic() - 950.0
                    self.assertTrue(svc.check_idle_unload())
                    mock_stop.assert_called_once()
                    self.assertTrue(svc.gsv_manager.was_hibernated)
                    self.assertFalse(svc.enabled)

                # 若用户显式开启了按需唤醒且再次打开语音，离线说话会自动唤醒并成功合成
                cfg.set("tts_enabled", True)
                svc.apply_config(cfg)
                woke_calls = []
                def fake_start(**kw):
                    woke_calls.append(kw)
                    svc.gsv_manager._hibernated = False
                    return True, "ok"

                with patch.object(svc.gsv_manager, "is_running", return_value=False), patch.object(
                    svc.gsv_manager, "start", side_effect=fake_start
                ), patch("urllib.request.urlopen", return_value=_Resp(ok_wav)):
                    svc._execute_speak("真白醒来啦，随时听候主人吩咐！", "happy", threading.Event(), target_lang="zh", req_id=10)
                self.assertEqual(len(woke_calls), 1)
                self.assertFalse(svc.gsv_manager.was_hibernated)
                self.assertGreater(len(pl.buf), 10000)

                # 3) SettingsDialog 空闲关闭、内存守卫与按需重拉配置读写校验
                dlg = SettingsDialog(config=cfg, asset_manager=am, initial_tab=3)
                self.assertTrue(dlg.sw_gsv_on_demand.isChecked())
                self.assertEqual(dlg.seg_gsv_idle_unload.value(), 15)
                self.assertEqual(dlg.seg_gsv_mem_guard.value(), 95)
                dlg.sw_gsv_on_demand.setChecked(False)
                dlg.seg_gsv_idle_unload.setValue(30)
                dlg.seg_gsv_mem_guard.setValue(92)
                dlg.sync_tts_enabled(False)
                self.assertFalse(dlg.sw_tts_enabled.isChecked())
                out_c = dlg._collect_settings()
                self.assertFalse(out_c["tts_gsv_on_demand_wake"])
                self.assertEqual(out_c["tts_gsv_idle_unload_minutes"], 30)
                self.assertEqual(out_c["tts_gsv_mem_guard_percent"], 92)
                dlg.close()
            finally:
                svc.shutdown()

    def test_v29_single_weight_boot_and_memory_pressure_auto_off(self):
        """验证单次直载权重不重复调用 set_*_weights、默认仅开语音键拉起，以及高物理/提交内存自动关闭模型与语音键。"""
        import time
        from pet.core.config import Config
        from pet.core.event_bus import EVENT_TTS_STATE, bus
        from pet.services.tts_service import (
            GPTSoVITSManager,
            TTSService,
            _prepare_gsv_config_arg,
            _tts_infer_matches_weights,
        )
        from pet.ui.chat_window import ChatWindow
        from pet.ui.quick_menu import PetQuickMenu

        with tempfile.TemporaryDirectory() as td:
            fake_gsv = Path(td) / "gsv"
            cfg_dir = fake_gsv / "GPT_SoVITS" / "configs"
            cfg_dir.mkdir(parents=True)
            (fake_gsv / "runtime").mkdir(parents=True)
            (fake_gsv / "runtime" / "python.exe").write_bytes(b"")
            (fake_gsv / "api_v2.py").write_text("", encoding="utf-8")
            (cfg_dir / "tts_infer.yaml").write_text(
                "custom:\n"
                "  device: cuda\n"
                "  is_half: true\n"
                "  t2s_weights_path: GPT_weights_v5turbo/mashiro-e15.ckpt\n"
                "  version: v5turbo\n"
                "  vits_weights_path: SoVITS_weights_v5turbo/mashiro_e4_s3212_l32.pth\n",
                encoding="utf-8",
            )

            # 1) 权重一致时直用 tts_infer.yaml 且不重复调 set_*_weights
            self.assertTrue(
                _tts_infer_matches_weights(
                    fake_gsv,
                    "GPT_weights_v5turbo/mashiro-e15.ckpt",
                    "SoVITS_weights_v5turbo/mashiro_e4_s3212_l32.pth",
                )
            )
            rel_arg, pre = _prepare_gsv_config_arg(
                fake_gsv,
                "GPT_weights_v5turbo/mashiro-e15.ckpt",
                "SoVITS_weights_v5turbo/mashiro_e4_s3212_l32.pth",
            )
            self.assertEqual(rel_arg, "GPT_SoVITS/configs/tts_infer.yaml")
            self.assertTrue(pre)

            # 权重不同时生成运行时副本 _mashiro_runtime.yaml 实现单次加载
            rel_arg2, pre2 = _prepare_gsv_config_arg(
                fake_gsv,
                "GPT_weights_v5turbo/other.ckpt",
                "SoVITS_weights_v5turbo/other.pth",
            )
            self.assertEqual(rel_arg2, "GPT_SoVITS/configs/_mashiro_runtime.yaml")
            self.assertTrue(pre2)
            rt_text = (fake_gsv / rel_arg2).read_text(encoding="utf-8")
            self.assertIn("GPT_weights_v5turbo/other.ckpt", rt_text)
            self.assertIn("SoVITS_weights_v5turbo/other.pth", rt_text)

            # 模拟冷启动：验证 Popen 走 -c 且 apply_weights 调用次数为 0
            mgr = GPTSoVITSManager()

            class _DummyProc:
                def poll(self): return None
                def terminate(self): pass
                def wait(self, timeout=None): pass

            port_states = iter([False, True])
            with patch("pet.services.tts_service._is_port_open", side_effect=lambda *a, **kw: next(port_states, True)), patch(
                "subprocess.Popen", return_value=_DummyProc()
            ) as mock_popen, patch.object(mgr, "apply_weights") as mock_apply:
                ok, msg = mgr.start(
                    gsv_root=str(fake_gsv),
                    url="http://127.0.0.1:9880",
                    gpt_weights="GPT_weights_v5turbo/mashiro-e15.ckpt",
                    sovits_weights="SoVITS_weights_v5turbo/mashiro_e4_s3212_l32.pth",
                )
            self.assertTrue(ok)
            self.assertIn("直载目标权重", msg)
            mock_popen.assert_called_once()
            mock_apply.assert_not_called()

            # 2) 默认关闭按需偷拉 + 高提交/物理内存持续 3 次自动关闭模型并同步关语音开关
            cfg = Config(Path(td) / "cfg2.json")
            self.assertFalse(cfg.get("tts_gsv_on_demand_wake"))
            self.assertEqual(cfg.get("tts_gsv_idle_unload_minutes"), 30)
            self.assertEqual(cfg.get("tts_gsv_mem_guard_percent"), 95)
            cfg.update(
                {
                    "tts_enabled": True,
                    "tts_provider": "gpt_sovits",
                    "tts_gsv_root": str(fake_gsv),
                    "tts_gsv_idle_unload_minutes": 0,
                    "tts_gsv_mem_guard_percent": 95,
                }
            )
            svc = TTSService(config=cfg, cache_dir=Path(td) / "cache2")
            events = []
            handler = lambda **kw: events.append(kw)
            bus.on(EVENT_TTS_STATE, handler)
            try:
                self.assertFalse(svc.can_auto_wake_local_gsv())
                now_ts = time.monotonic()
                # 刚启动 10 秒内（120s 缓冲期）遇到 96% 不误杀
                svc.gsv_manager._started_at = now_ts - 10.0
                svc._mem_reader = lambda: (92.0, 96.0, 1.1, 1.5)
                with patch.object(svc.gsv_manager, "is_running", return_value=True), patch.object(
                    svc.gsv_manager, "stop", return_value=True
                ) as mock_stop:
                    self.assertFalse(svc.check_idle_unload(now_ts))
                    self.assertFalse(svc.check_idle_unload(now_ts + 15.0))
                    self.assertFalse(svc.check_idle_unload(now_ts + 30.0))
                    mock_stop.assert_not_called()

                    # 超过 120s 缓冲期后，连续 3 次 >= 95% 才触发自动关闭模型 + 关闭语音开关
                    t_after = now_ts + 150.0
                    self.assertFalse(svc.check_idle_unload(t_after))
                    self.assertFalse(svc.check_idle_unload(t_after + 15.0))
                    self.assertTrue(svc.check_idle_unload(t_after + 30.0))
                    mock_stop.assert_called_once()
                    self.assertFalse(svc.enabled)
                    self.assertEqual(svc._last_auto_off_reason, "memory")

                auto_off_evs = [e for e in events if e.get("phase") == "auto_off"]
                self.assertEqual(len(auto_off_evs), 1)
                self.assertEqual(auto_off_evs[0].get("emotion"), "memory")
                self.assertIn("提交", auto_off_evs[0].get("text", ""))
            finally:
                bus.off(EVENT_TTS_STATE, handler)
                svc.shutdown()

            # 3) 对话窗与右键浮盘加载态（loading=True）按钮样式无异常
            cw = ChatWindow()
            cw.set_tts_state(True, False, True)
            self.assertIn("拉起", cw.header.btn_tts.toolTip())
            cw.close()

            qm = PetQuickMenu()
            qm.set_tts_state(True, "zh", True)
            self.assertIn("启动中", qm.btn_tts.toolTip())

            # 验证 B2-3 双轨星环浮盘的命中区分（内嵌输入条 vs 连续对话主瓣）与左右自动镜像
            qm._dock_side = "left"
            qm._rebuild_geometry()
            rid_cb, _ = qm._hit_test(qm._layout_cache["chat_bar"].center())
            self.assertEqual(rid_cb, "chat_bar")
            rid_chat, _ = qm._hit_test(qm._layout_cache["chat"].center())
            self.assertEqual(rid_chat, "chat")
            left_campus_x = qm._layout_cache["campus"].x()

            qm._dock_side = "right"
            qm._rebuild_geometry()
            right_campus_x = qm._layout_cache["campus"].x()
            self.assertLess(right_campus_x, left_campus_x)  # 右侧停靠时卫星自动镜像至靠左贴近人物

            fired_bar = []
            qm.open_chat_bar.connect(lambda: fired_bar.append(1))
            qm._dispatch_action("chat_bar")
            self.assertEqual(len(fired_bar), 1)

            # 验证星穹夜语采用温润浅底配色 + 右键点击浮盘本身可立即收起并记录隐藏时间戳
            qm.set_theme("starlight")
            self.assertFalse(qm._pal["is_dark"])
            qm.show()
            from PySide6.QtCore import QEvent, QPointF, Qt
            from PySide6.QtGui import QMouseEvent
            ev_r = QMouseEvent(
                QEvent.Type.MouseButtonPress,
                QPointF(20, 20),
                QPointF(20, 20),
                Qt.MouseButton.RightButton,
                Qt.MouseButton.RightButton,
                Qt.KeyboardModifier.NoModifier,
            )
            qm.mousePressEvent(ev_r)
            self.assertFalse(qm.isVisible())
            self.assertGreater(qm.last_hidden_ts, 0.0)
            qm.close()

            # 回归：多次调用 get_system_memory_usage() 后再调 monitor.system_status() 不得报 LP_MEMORYSTATUSEX TypeError
            from pet.services.tts_service import get_system_memory_usage
            from pet.skills.builtin.monitor import system_status

            get_system_memory_usage()
            get_system_memory_usage()
            status_text = system_status({})
            self.assertIn("内存已用", status_text)

            # 回归：compact_pcm_pauses 必须保留句末轻声清辅音（~4% 振幅），不得切掉最后一个词的尾音
            import array as _arr
            import math as _math
            from pet.services.tts_service import WinMMStreamPlayer, compact_pcm_pauses

            sr_t = 32000
            samples = _arr.array("h")
            # 0.6s 正常大声语音（amp=6000） + 0.08s 极短停顿 + 0.06s 轻声尾辅音（amp=240） + 0.5s 尾静音
            for i in range(int(sr_t * 0.6)):
                samples.append(int(6000 * _math.sin(2 * _math.pi * 280 * i / sr_t)))
            samples.extend([0] * int(sr_t * 0.08))
            for i in range(int(sr_t * 0.06)):
                samples.append(int(240 * _math.sin(2 * _math.pi * 1600 * i / sr_t)))
            samples.extend([0] * int(sr_t * 0.50))
            comp_bytes = compact_pcm_pauses(samples.tobytes(), sr_t)
            comp_sec = len(comp_bytes) / 2 / sr_t
            # 0.6 + 0.08 + 0.06 = 0.74s，加上保留尾音缓冲应 >= 0.88s（绝不会在 0.685s 把轻辅音切掉）
            self.assertGreaterEqual(comp_sec, 0.88)

            # 回归：GPTSoVITSManager.warmup 同语种只预热一次，stop 后清空记录
            ref_wav = Path(td) / "ref.wav"
            ref_wav.write_bytes(b"RIFF" + b"\x00" * 40)
            warm_calls = []

            class _WarmResp:
                def read(self, n=-1):
                    if not hasattr(self, "_done"):
                        self._done = True
                        return b"RIFF"
                    return b""
                def __enter__(self): return self
                def __exit__(self, *a): return False

            with patch("urllib.request.urlopen", side_effect=lambda req, timeout=45: (warm_calls.append(req.data), _WarmResp())[1]):
                ok1, _ = mgr.warmup("http://127.0.0.1:9880", str(ref_wav), "hi", "ja", "en")
                ok2, _ = mgr.warmup("http://127.0.0.1:9880", str(ref_wav), "hi", "ja", "en")
            self.assertTrue(ok1 and ok2)
            self.assertEqual(len(warm_calls), 1)
            mgr.stop()
            self.assertEqual(len(mgr._warmed_langs), 0)

            # 回归：WinMMStreamPlayer 正常播完 close() 不强调 stop()/waveOutReset()，且 wait_drain 会送出静音尾垫
            pl_w = WinMMStreamPlayer()
            written = []
            pl_w._hwo = type("_H", (), {"value": 1234})()
            pl_w._wrote_audio = True
            with patch.object(pl_w, "write", side_effect=lambda b: (written.append(len(b)), True)[1]), patch.object(
                pl_w, "_reap_done_locked"
            ), patch.object(pl_w, "stop") as mock_pl_stop:
                pl_w.wait_drain(tail_pad_ms=360)
                self.assertEqual(len(written), 1)
                self.assertGreaterEqual(written[0], int(32000 * 0.35) * 2)
                pl_w._hwo = None
                pl_w.close()
                mock_pl_stop.assert_not_called()

    def test_v211_campus_wake_listener_and_settings_v3_redesign(self):
        """验证开盖/唤醒/解锁/DHCP瞬态重试机制、v3设置中心搜索跳转与自定义Q版头像读写同步。"""
        from PySide6.QtGui import QImage
        from pet.services.campus_net import (
            PBT_APMRESUMEAUTOMATIC,
            PBT_APMRESUMESUSPEND,
            PBT_POWERSETTINGCHANGE,
            WM_POWERBROADCAST,
            WM_WTSSESSION_CHANGE,
            WTS_SESSION_UNLOCK,
            _GUID_DISPLAY_BYTES,
            _GUID_LIDSWITCH_BYTES,
            connect_campus_network,
            is_transient_campus_error,
            parse_power_broadcast_event,
        )
        from pet.ui.avatar_utils import load_mashiro_avatar, reset_custom_avatar, save_custom_avatar
        from pet.ui.chat_window import ChatWindow
        from pet.ui.theme import THEMES

        # 1) Win32 电源恢复 / 开盖 / 亮屏 / 锁屏解锁消息解析（含初始状态不误触发校验）
        self.assertEqual(parse_power_broadcast_event(WM_POWERBROADCAST, PBT_APMRESUMEAUTOMATIC)[0], "power_resume")
        self.assertEqual(parse_power_broadcast_event(WM_POWERBROADCAST, PBT_APMRESUMESUSPEND)[0], "power_resume")
        self.assertEqual(parse_power_broadcast_event(WM_WTSSESSION_CHANGE, WTS_SESSION_UNLOCK)[0], "session_unlock")

        # 首次收到盖子开启(1)不误触发；从合盖(0)变为开盖(1)才触发 lid_open
        r0, lid0, disp0 = parse_power_broadcast_event(
            WM_POWERBROADCAST, PBT_POWERSETTINGCHANGE, setting_guid_bytes=_GUID_LIDSWITCH_BYTES, setting_val=1
        )
        self.assertIsNone(r0)
        self.assertEqual(lid0, 1)
        r1, lid1, _ = parse_power_broadcast_event(
            WM_POWERBROADCAST, PBT_POWERSETTINGCHANGE, setting_guid_bytes=_GUID_LIDSWITCH_BYTES, setting_val=0, last_lid=lid0
        )
        self.assertIsNone(r1)
        self.assertEqual(lid1, 0)
        r2, lid2, _ = parse_power_broadcast_event(
            WM_POWERBROADCAST, PBT_POWERSETTINGCHANGE, setting_guid_bytes=_GUID_LIDSWITCH_BYTES, setting_val=1, last_lid=lid1
        )
        self.assertEqual(r2, "lid_open")
        self.assertEqual(lid2, 1)

        rd1, _, d1 = parse_power_broadcast_event(
            WM_POWERBROADCAST, PBT_POWERSETTINGCHANGE, setting_guid_bytes=_GUID_DISPLAY_BYTES, setting_val=0, last_display=disp0
        )
        self.assertIsNone(rd1)
        rd2, _, _ = parse_power_broadcast_event(
            WM_POWERBROADCAST, PBT_POWERSETTINGCHANGE, setting_guid_bytes=_GUID_DISPLAY_BYTES, setting_val=1, last_display=d1
        )
        self.assertEqual(rd2, "display_on")

        # 2) auto_mode 下的三种关键保护：已在线直接静默返回 / 连在其他 Wi-Fi 不抢切 / DHCP 未就绪返回 TRANSIENT 供静默重试
        cfg_c = {"campus_ssid": "SNNU", "campus_account": "42512213", "campus_password": "secret"}
        with patch("pet.services.campus_net.check_internet_online", return_value=(True, "")):
            ok_on, _, alr = connect_campus_network(cfg_c, auto_mode=True)
            self.assertTrue(ok_on and alr)

        with patch("pet.services.campus_net.check_internet_online", return_value=(False, "")), patch(
            "pet.services.campus_net.get_current_wifi_ssid", return_value="HomeWiFi_5G"
        ):
            ok_other, msg_other, _ = connect_campus_network(cfg_c, auto_mode=True)
            self.assertFalse(ok_other)
            self.assertTrue(msg_other.startswith("SKIP_OTHER_WIFI:"))
            self.assertFalse(is_transient_campus_error(msg_other))

        with patch("pet.services.campus_net.check_internet_online", return_value=(False, "")), patch(
            "pet.services.campus_net.get_current_wifi_ssid", return_value="SNNU"
        ), patch("pet.services.campus_net._wait_portal_reachable", return_value=False):
            ok_dhcp, msg_dhcp, _ = connect_campus_network(cfg_c, auto_mode=True)
            self.assertFalse(ok_dhcp)
            self.assertTrue(msg_dhcp.startswith("TRANSIENT:"))
            self.assertTrue(is_transient_campus_error(msg_dhcp))

        # 3) 自定义 Q 版头像裁方保存、恢复默认与 SettingsDialog v3 悬浮搜索直达 + 全 4 主题切换
        _ensure_qapp()
        with tempfile.TemporaryDirectory() as td:
            src_img = Path(td) / "sample_q.png"
            im = QImage(300, 200, QImage.Format.Format_ARGB32)
            im.fill(0xFFAABBFF)
            self.assertTrue(im.save(str(src_img), "PNG"))
            dst_av = Path(td) / "mashiro_avatar.png"
            saved = save_custom_avatar(src_img, dest=dst_av)
            self.assertTrue(saved.exists())
            saved_im = QImage(str(saved))
            self.assertEqual(saved_im.width(), saved_im.height())
            self.assertEqual(saved_im.width(), 200)
            self.assertTrue(reset_custom_avatar(dest=dst_av))
            self.assertFalse(dst_av.exists())

            cfg = Config(Path(td) / "cfg_v3.json")
            am = AssetManager(max_cached_clips=2)
            am.preload(["idle"])
            ns = NotesService(Path(td) / "notes_v3.json")
            ts = TimerService()
            dlg = SettingsDialog(config=cfg, asset_manager=am, notes_service=ns, timer_service=ts)
            try:
                dlg.show()
                # 悬浮全局搜索「校园网」可命中并一键跳转至 tab 4 sub 0
                dlg.ed_search.setText("校园网")
                self.assertTrue(dlg._search_popover.isVisible())
                self.assertGreaterEqual(len(dlg._search_popover._hits), 1)
                dlg._search_popover.confirm_current()
                self.assertEqual(dlg.stack.currentIndex(), 4)
                self.assertEqual(dlg.skills_sub_stack.currentIndex(), 0)
                self.assertFalse(dlg._search_popover.isVisible())

                # 搜索「原声」跳至 tab 3 sub 2
                dlg.ed_search.setText("原声")
                dlg._search_popover.confirm_current()
                self.assertEqual(dlg.stack.currentIndex(), 3)
                self.assertEqual(dlg.tts_sub_stack.currentIndex(), 2)

                # CheckChip 芯片读写与四套主题热切无报错
                dlg.sw_tts_reply.setChecked(False)
                self.assertFalse(dlg._collect_settings()["tts_auto_speak_reply"])
                for tk in THEMES:
                    dlg._select_theme(tk)
                cw = ChatWindow(asset_manager=am)
                cw.refresh_avatar()
                cw.close()
                pm_av = load_mashiro_avatar(am, size=72, dpr=2.0)
                self.assertIsNotNone(pm_av)
            finally:
                ts.cancel()
                dlg.close()

    def test_v212_global_typography_and_quick_menu_v6(self):
        """验证 v7 内置屏显字体/整数像素 FreeType 引擎、设置中心取消回滚、技能中文名及浮盘拖动跟随。"""
        from PySide6.QtCore import QPoint, QRect, Qt
        from PySide6.QtGui import QFont
        from pet.ui.chat_window import ChatWindow
        from pet.ui.notes_window import NotesWindow
        from pet.ui.quick_menu import PetQuickMenu
        from pet.ui.settings_dialog import _SKILL_CN_NAMES
        from pet.ui.theme import (
            apply_app_typography,
            current_ui_typography,
            load_bundled_fonts,
            make_ui_font,
            normalize_ui_font_key,
            normalize_ui_font_scale,
            resolve_ui_font_family,
            ui_font_scale_factor,
        )
        from pet.ui.timer_window import TimerWindow

        _ensure_qapp()

        # 1) 内置 4 款静态屏显字体加载、旧键平滑迁移与整数像素抗锯齿配置
        loaded = load_bundled_fonts()
        self.assertGreaterEqual(len(loaded), 4)
        self.assertEqual(normalize_ui_font_key("marker"), "marker")
        self.assertEqual(normalize_ui_font_key("chillround"), "chillround")
        self.assertEqual(normalize_ui_font_key("noto_sans"), "wenkai")
        self.assertEqual(normalize_ui_font_key("unknown_font"), "wenkai")
        self.assertEqual(normalize_ui_font_scale("large"), "large")
        self.assertEqual(normalize_ui_font_scale("huge"), "normal")
        self.assertAlmostEqual(ui_font_scale_factor("compact"), 0.92, places=2)
        self.assertAlmostEqual(ui_font_scale_factor("normal"), 1.00, places=2)
        self.assertAlmostEqual(ui_font_scale_factor("large"), 1.08, places=2)
        for fk in ("wenkai", "marker", "neoxihei", "chillround"):
            self.assertTrue(len(resolve_ui_font_family(fk)) > 0)

        apply_app_typography("marker", "large")
        self.assertEqual(current_ui_typography(), ("marker", "large"))
        f_def = make_ui_font(10.0)
        self.assertEqual(f_def.pixelSize(), 14)
        self.assertEqual(f_def.hintingPreference(), QFont.HintingPreference.PreferNoHinting)
        apply_app_typography("wenkai", "normal")

        # 2) SettingsDialog v7 字体字号实时切换、搜索「字体」直达与取消回滚
        with tempfile.TemporaryDirectory() as td:
            cfg = Config(Path(td) / "cfg_v6.json")
            self.assertEqual(cfg.get("ui_font"), "wenkai")
            self.assertEqual(cfg.get("ui_font_scale"), "normal")
            am = AssetManager(max_cached_clips=2)
            am.preload(["idle"])
            ns = NotesService(Path(td) / "notes_v6.json")
            ts = TimerService()
            previews: list[dict] = []
            dlg = SettingsDialog(
                config=cfg,
                asset_manager=am,
                notes_service=ns,
                timer_service=ts,
                on_live_preview=lambda p: previews.append(dict(p)),
            )
            try:
                dlg.show()
                dlg._select_ui_font("neoxihei")
                dlg._select_ui_font_scale("large")
                collected = dlg._collect_settings()
                self.assertEqual(collected["ui_font"], "neoxihei")
                self.assertEqual(collected["ui_font_scale"], "large")
                self.assertTrue(any(p.get("ui_font") == "neoxihei" for p in previews))
                self.assertTrue(any(p.get("ui_font_scale") == "large" for p in previews))

                # 全部注册技能都拥有中文易读标题映射
                from pet.skills.base import REGISTRY
                self.assertGreaterEqual(len(_SKILL_CN_NAMES), 20)
                self.assertIn("read_file_preview", _SKILL_CN_NAMES)
                self.assertIn("connect_campus_wifi", _SKILL_CN_NAMES)
                for sk_name in REGISTRY:
                    self.assertIn(sk_name, _SKILL_CN_NAMES)

                # 搜索「字体」跳转至外观与窗口页
                dlg.switch_tab(3)
                dlg.ed_search.setText("字体")
                self.assertTrue(dlg._search_popover.isVisible())
                dlg._search_popover.confirm_current()
                self.assertEqual(dlg.stack.currentIndex(), 0)

                # 未保存取消应通过 on_live_preview 回滚字体与字号
                dlg.reject()
                self.assertEqual(previews[-1].get("ui_font"), "wenkai")
                self.assertEqual(previews[-1].get("ui_font_scale"), "normal")
            finally:
                ts.cancel()
                dlg.close()

            # 3) PetQuickMenu v7 使用 Tool 窗口支持无界相对跟随 + F2 星潮涟漪动效 + 隐藏停帧
            pet_win = PetWindow(fps=24)
            pet_win.move(400, 140)
            qm = PetQuickMenu(asset_manager=am, pet_window=pet_win)
            self.assertEqual(qm.width(), 460)
            self.assertEqual(qm.height(), 352)
            self.assertEqual(qm.windowType(), Qt.WindowType.Tool)
            self.assertNotEqual(qm.windowType(), Qt.WindowType.Popup)
            qm.set_theme("starlight")
            qm.set_typography("chillround", "large")
            qm.popup_at(QPoint(520, 260), anchor_rect=QRect(480, 180, 180, 220))
            self.assertTrue(qm._anim_timer.isActive())
            pos_before = qm.pos()
            rel_offset = pos_before - pet_win.pos()

            # 相对位置锁定：上下左右均可自由超出屏幕边缘（负坐标 / 超出右底边界）
            for test_pet_pos in (QPoint(-120, -90), QPoint(1980, 1120), QPoint(560, 220)):
                pet_win.move(test_pet_pos)
                qm.follow_anchor(QRect(test_pet_pos.x() + 80, test_pet_pos.y() + 40, 180, 220), pet_pos=test_pet_pos)
                self.assertEqual(qm.pos(), test_pet_pos + rel_offset)
                self.assertTrue(qm.isVisible())

            # F2 悬停指向流光 + 缝隙粘滞不回中 + 抵达聚焦小涟漪（左右停靠均能正常推演绘制）
            for side in ("left", "right"):
                qm._dock_side = side
                qm._rebuild_geometry()
                qm._pointer_inside = True
                qm._comet_target_id = ""
                qm._hover_id = "timer"
                qm._on_hover_changed("timer")
                self.assertGreaterEqual(len(qm._arrival_ripples), 1)
                for _ in range(10):
                    qm._last_tick_ts = 0.0
                    qm._on_anim_tick()
                self.assertGreater(qm._comet_u, 0.85)
                # 滑过按钮间隙（_hover_id 变空）时，在缓冲期内绝不回中跳动
                u_on_timer = qm._comet_u
                qm._hover_id = ""
                qm._on_hover_changed("")
                for _ in range(4):
                    qm._last_tick_ts = 0.0
                    qm._on_anim_tick()
                self.assertEqual(qm._comet_target_id, "timer")
                self.assertGreater(qm._comet_u, u_on_timer - 0.03)
                # 超过离开缓冲期后，应清空目标并轻柔滑回轨道中点 0.50
                import time as _t
                qm._pointer_inside = False
                qm._hover_lost_ts = _t.monotonic() - 1.0
                for _ in range(18):
                    qm._last_tick_ts = 0.0
                    qm._on_anim_tick()
                self.assertEqual(qm._comet_target_id, "")
                self.assertLess(qm._comet_u, 0.62)
                # 验证原生 ToolTip 事件可正常响应按钮区与空白区且不抛异常
                from PySide6.QtCore import QEvent
                from PySide6.QtGui import QHelpEvent
                t_center = qm._layout_cache["timer"].center().toPoint()
                self.assertTrue(qm.event(QHelpEvent(QEvent.Type.ToolTip, t_center, qm.mapToGlobal(t_center))))
                self.assertTrue(qm.event(QHelpEvent(QEvent.Type.ToolTip, QPoint(2, 2), qm.mapToGlobal(QPoint(2, 2)))))
                qm.grab()  # 真实触发 paintEvent 全路径渲染无异常

            qm.set_theme("midnight")
            qm.set_typography("wenkai", "normal")
            qm.hide()
            self.assertFalse(qm._anim_timer.isActive())  # 隐藏立即停帧，0% CPU
            qm.close()
            pet_win.close()

            bub = Bubble()
            cb = ConfirmBubble()
            bar = ChatInputBar()
            hist = ChatHistoryPopup()
            cw = ChatWindow(asset_manager=am)
            nw = NotesWindow(notes_service=ns, timer_service=ts, config=cfg)
            tw = TimerWindow(timer_service=ts)
            for w in (bub, cb, bar, hist, cw, nw, tw, qm, pet_win):
                if hasattr(w, "set_typography"):
                    w.set_typography("marker", "compact")
                    w.set_typography("wenkai", "normal")
                w.close()
                w.deleteLater()
            QApplication.processEvents()


if __name__ == "__main__":
    unittest.main()
