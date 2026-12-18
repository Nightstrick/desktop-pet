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


def _ensure_qapp():
    app = QApplication.instance()
    if app is None:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        app = QApplication([])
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
            for idx in range(5):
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

            dlg = SettingsDialog(config=cfg, asset_manager=am, notes_service=ns, timer_service=ts, initial_tab=4)
            self.assertEqual(dlg.stack.currentIndex(), 4)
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
        self.assertLess(qm.sizeHint().height(), 380)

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


if __name__ == "__main__":
    unittest.main()
