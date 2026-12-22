import io
import json
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from ayascode_config import Config
from ayascode_context import ConversationManager, SessionManager, build_system_prompt, load_workspace_skills
from ayascode_tui import ChatViewport, GoldTheme, MatrixTheme, NightTheme, SlashRegistry, compute_responsive_card_width, get_theme_palette, normalize_theme_name, render_todo_card
from ayascode_workspace import (
    MAX_WEB_BYTES,
    _TextExtractor,
    _validate_public_url,
    ask_question,
    execute_tool,
    get_tool_definitions,
    read_todos,
    web_fetch,
)


class TestPortedTools(unittest.TestCase):
    def test_tool_schemas_include_ported_tools(self):
        names = {tool["name"] for tool in get_tool_definitions()}
        self.assertTrue({"todo_write", "ask_question", "web_fetch", "web_search"}.issubset(names))

    def test_ask_question_returns_selected_option(self):
        result = execute_tool(
            "ask_question",
            {"question": "Hangi yolu seçelim?", "options": ["Python", {"label": "OpenCode", "description": "TypeScript/Bun"}]},
            mode="plan",
            ask_question_handler=lambda question, options: options[1]["label"],
        )
        self.assertTrue(result["success"])
        self.assertEqual(result["answer"], "OpenCode")

    def test_ask_question_validates_options_and_cancellation(self):
        self.assertFalse(ask_question("Seç?", ["Tek seçenek"], handler=lambda *_: "Tek seçenek")["success"])
        cancelled = ask_question("Seç?", ["A", "B"], handler=lambda *_: None)
        self.assertTrue(cancelled["cancelled"])
        self.assertFalse(ask_question("Seç?", ["A", "B"], handler=lambda *_: "C")["success"])

    def test_theme_setting_is_validated_and_persisted(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "config.json"
            legacy_order = Config("", "", "build", "", {}, path)
            self.assertEqual(legacy_order.config_file, path)
            config = Config(config_file=path)
            self.assertTrue(config.set_theme("cyberpunk"))
            self.assertEqual(config.theme, "night")
            loaded = Config.load(path)
            self.assertEqual(loaded.theme, "night")
            self.assertFalse(loaded.set_theme("unknown"))
            self.assertEqual(loaded.theme, "night")

    def test_theme_aliases_select_distinct_palettes(self):
        self.assertEqual(normalize_theme_name("opencode"), "gold")
        self.assertEqual(normalize_theme_name("cyberpunk"), "night")
        self.assertEqual(normalize_theme_name("minimal"), "matrix")
        self.assertIs(get_theme_palette("night"), NightTheme)
        self.assertIs(get_theme_palette("matrix"), MatrixTheme)
        self.assertEqual(GoldTheme.ACCENT, "\033[38;5;220m")

    def test_chat_viewport_wraps_messages_and_clamps_scroll(self):
        viewport = ChatViewport(theme_name="gold")
        with patch.object(viewport, "_term_size", return_value=(10, 18)):
            viewport.messages = ["12345678901234567890"] * 20
            viewport.scroll_offset = 10_000
            viewport.render = lambda: viewport._clamp_offset(12)
            viewport._rendered_messages = viewport._wrapped_messages(10)
            viewport._clamp_offset(12)
            self.assertEqual(viewport._rendered_messages[0], "1234567890")
            self.assertEqual(viewport.scroll_offset, len(viewport._rendered_messages) - 12)
            viewport.scroll_offset = 0
            viewport.scroll_down()
            self.assertEqual(viewport.scroll_offset, 0)
        viewport.cleanup()

    def test_chat_viewport_keeps_input_card_docked(self):
        viewport = ChatViewport(config=Config(provider="gemini", model="gemini-3.6-flash"), theme_name="gold")
        output = io.StringIO()
        with patch.object(viewport, "_term_size", return_value=(80, 24)):
            with patch("ayascode_tui.sys.stdout", output):
                viewport._render_bottom(80, 24)
        rendered = output.getvalue()
        self.assertIn("[22;1H", rendered)
        self.assertIn("[21;1H", rendered)
        self.assertIn("[24;1H", rendered)
        self.assertEqual(viewport.get_cursor_pos()[0], 21)
        self.assertEqual(viewport.palette, GoldTheme)
        viewport.cleanup()

    def test_theme_and_skill_commands_are_registered(self):
        names = {command.name for command in SlashRegistry().all_commands()}
        self.assertTrue({"/theme", "/skill"}.issubset(names))

    def test_todo_write_works_in_plan_mode_and_persists_atomically(self):
        original_cwd = Path.cwd()
        with tempfile.TemporaryDirectory() as temp_dir:
            try:
                os.chdir(temp_dir)
                target = Path(temp_dir) / ".ayascode" / "todos.json"
                result = execute_tool(
                    "todo_write",
                    {"items": [{"id": "1", "content": "Plan", "status": "in_progress"}]},
                    mode="plan",
                )
                self.assertTrue(result["success"])
                self.assertEqual(json.loads(target.read_text(encoding="utf-8"))["todos"][0]["status"], "in_progress")
            finally:
                os.chdir(original_cwd)

    def test_todo_write_rejects_duplicate_ids(self):
        result = execute_tool("todo_write", {"items": [
            {"id": "same", "content": "A", "status": "pending"},
            {"id": "same", "content": "B", "status": "pending"},
        ]})
        self.assertFalse(result["success"])

    def test_read_todos_and_tui_summary_show_task_status(self):
        original_cwd = Path.cwd()
        with tempfile.TemporaryDirectory() as temp_dir:
            try:
                os.chdir(temp_dir)
                execute_tool("todo_write", {"items": [
                    {"id": "1", "content": "Inspect", "status": "completed"},
                    {"id": "2", "content": "Implement", "status": "in_progress"},
                ]}, mode="plan")
                result = read_todos()
            finally:
                os.chdir(original_cwd)
        self.assertTrue(result["success"])
        self.assertEqual(len(result["todos"]), 2)
        rendered = render_todo_card(result["todos"], width=60)
        self.assertIn("1/2", rendered)
        self.assertIn("Inspect", rendered)
        self.assertIn("Implement", rendered)

    def test_private_web_targets_are_blocked(self):
        with patch("ayascode_workspace.socket.getaddrinfo", return_value=[(None, None, None, None, ("127.0.0.1", 80))]):
            self.assertIn("engellendi", _validate_public_url("http://localhost/"))

    def test_html_extractor_skips_scripts(self):
        parser = _TextExtractor()
        parser.feed("<h1>Başlık</h1><script>secret()</script><p>İçerik</p>")
        self.assertIn("Başlık", "".join(parser.parts))
        self.assertIn("İçerik", "".join(parser.parts))
        self.assertNotIn("secret", "".join(parser.parts))

    def test_web_fetch_limits_decoded_content(self):
        with patch("ayascode_workspace._http_get", return_value=(b"x" * (MAX_WEB_BYTES + 1), None, 200)):
            result = web_fetch("https://example.com")
        self.assertTrue(result["success"])
        self.assertTrue(result["truncated"])
        self.assertLessEqual(len(result["content"].encode("utf-8")), MAX_WEB_BYTES)


class TestSessions(unittest.TestCase):
    def test_session_save_list_rename_and_load(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            manager = SessionManager(temp_dir)
            messages = [{"role": "system", "content": "old"}, {"role": "user", "content": "Merhaba"}]
            session_id = manager.save(messages, "İlk ad")
            self.assertEqual(len(session_id), 12)
            self.assertEqual(manager.list_sessions()[0]["name"], "İlk ad")
            self.assertTrue(manager.rename(session_id, "Yeni ad"))
            loaded = manager.load(session_id)
            self.assertEqual(loaded, messages)
            self.assertEqual(manager.current_name, "Yeni ad")

    def test_session_load_refreshes_system_prompt(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            manager = SessionManager(temp_dir)
            session_id = manager.save([{"role": "user", "content": "Önceki mesaj"}])
            conversation = ConversationManager(Config(provider=""))
            conversation.load_messages(manager.load(session_id))
            self.assertEqual(conversation.messages[1]["content"], "Önceki mesaj")
            self.assertNotEqual(conversation.messages[0]["content"], "old")

    def test_session_rejects_path_traversal_id(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            manager = SessionManager(temp_dir)
            self.assertIsNone(manager.load("..\\outside"))
            self.assertFalse(manager.rename("..\\outside", "bad"))


class TestWorkspaceSkills(unittest.TestCase):
    def test_skill_files_are_loaded_into_system_prompt(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            skill_dir = Path(temp_dir) / ".ayascode" / "skills"
            skill_dir.mkdir(parents=True)
            (skill_dir / "review.md").write_text("# Code Review\nCheck tests before finishing.", encoding="utf-8")
            skills = load_workspace_skills(temp_dir)
            prompt = build_system_prompt(Config(provider=""), cwd=temp_dir)
        self.assertEqual(skills[0]["name"], "Code Review")
        self.assertIn("PROJE BECERİLERİ", prompt)
        self.assertIn("Check tests before finishing.", prompt)

    def test_skill_loader_ignores_symlinks_outside_workspace(self):
        with tempfile.TemporaryDirectory() as temp_dir, tempfile.TemporaryDirectory() as outside:
            workspace = Path(temp_dir)
            skill_dir = workspace / ".ayascode" / "skills"
            skill_dir.mkdir(parents=True)
            external = Path(outside) / "outside.md"
            external.write_text("# Outside", encoding="utf-8")
            try:
                (skill_dir / "outside.md").symlink_to(external)
            except (OSError, NotImplementedError):
                self.skipTest("Symlinks are unavailable in this environment")
            self.assertEqual(load_workspace_skills(workspace), [])


class TestPortedCommands(unittest.TestCase):
    def test_execute_turn_routes_ask_question_through_tui_picker(self):
        from contextlib import redirect_stdout
        from io import StringIO
        from types import SimpleNamespace
        from ayascode import execute_turn
        from ayascode_providers import ToolCall

        cfg = Config(provider="openai", model="gpt-4o")
        conversation = ConversationManager(cfg)
        provider = SimpleNamespace(chat=None)
        first = SimpleNamespace(text="", tool_calls=[ToolCall(
            id="question-1",
            name="ask_question",
            arguments={"question": "Dil?", "options": ["Python", "TypeScript"]},
        )])
        second = SimpleNamespace(text="Seçim kaydedildi.", tool_calls=[])
        chat_calls = []

        def chat(**kwargs):
            chat_calls.append(kwargs)
            return first if len(chat_calls) == 1 else second

        provider.chat = chat

        class InteractiveTUI:
            simple = False

            def __init__(self):
                self.selections = []

            def is_interactive(self):
                return True

            def prompt_select(self, title, options, **kwargs):
                self.selections.append((title, options, kwargs))
                return "0"

            def render_tool_card(self, name, args, result, show_diff=True):
                return "tool result"

            def format_markdown(self, text):
                return text

        tui = InteractiveTUI()

        def run_question_tool(name, args, mode, ask_question_handler):
            return {"success": True, "answer": ask_question_handler(args["question"], [
                {"label": "Python", "description": "Mevcut altyapı"},
                {"label": "TypeScript", "description": "Yeni runtime"},
            ])}

        with patch("ayascode.create_provider", return_value=provider):
            with patch("ayascode.execute_tool", side_effect=run_question_tool):
                with patch("ayascode.can_use_raw_terminal", return_value=False):
                    with redirect_stdout(StringIO()):
                        self.assertTrue(execute_turn("Bir seçim yap", cfg, conversation, [], tui=tui))

        self.assertEqual(tui.selections[0][0], "Dil?")
        tool_message = next(message for message in chat_calls[1]["messages"] if message.get("role") == "tool")
        self.assertIn("Python", tool_message["content"])

    def test_theme_slash_command_updates_saved_config(self):
        from contextlib import nullcontext, redirect_stdout
        from io import StringIO
        from ayascode import repl_loop

        with tempfile.TemporaryDirectory() as temp_dir:
            cfg = Config(config_file=Path(temp_dir) / "config.json")

            class SimpleTUI:
                simple = True

                def __init__(self):
                    self.inputs = iter(["/theme night", "/exit"])

                def is_interactive(self):
                    return False

                def screen_session(self, enabled=True):
                    return nullcontext()

                def get_input(self, **kwargs):
                    return next(self.inputs)

            with patch("ayascode.HistoryManager") as history_type:
                history_type.return_value.load.return_value = []
                with redirect_stdout(StringIO()):
                    repl_loop(cfg, tui=SimpleTUI())
            self.assertEqual(cfg.theme, "night")
            self.assertEqual(Config.load(cfg.config_file).theme, "night")

    def test_diff_slash_command_in_repl(self):
        from contextlib import nullcontext, redirect_stdout
        from io import StringIO
        from ayascode import repl_loop

        with tempfile.TemporaryDirectory() as temp_dir:
            cfg = Config(config_file=Path(temp_dir) / "config.json")

            class SimpleTUI:
                simple = True

                def __init__(self):
                    self.inputs = iter(["/diff", "/exit"])

                def is_interactive(self):
                    return False

                def screen_session(self, enabled=True):
                    return nullcontext()

                def get_input(self, **kwargs):
                    return next(self.inputs)

            with patch("ayascode.HistoryManager") as history_type:
                history_type.return_value.load.return_value = []
                with patch("ayascode.run_command", return_value={"success": True, "stdout": "diff --git a/a b/b\n+hello"}) as mock_run:
                    buf = StringIO()
                    with redirect_stdout(buf):
                        repl_loop(cfg, tui=SimpleTUI())
                    mock_run.assert_called_once()
                    self.assertIn("diff --git", buf.getvalue())

    def test_diff_without_git_repository_shows_short_message(self):
        from contextlib import nullcontext, redirect_stdout
        from io import StringIO
        from ayascode import repl_loop

        with tempfile.TemporaryDirectory() as temp_dir:
            cfg = Config(config_file=Path(temp_dir) / "config.json")

            class SimpleTUI:
                simple = True

                def __init__(self):
                    self.inputs = iter(["/diff", "/exit"])

                def is_interactive(self):
                    return False

                def screen_session(self, enabled=True):
                    return nullcontext()

                def get_input(self, **kwargs):
                    return next(self.inputs)

            failure = {
                "success": False,
                "stderr": "fatal: not a git repository (or any of the parent directories): .git\nusage: git diff [<options>]",
            }
            with patch("ayascode.HistoryManager") as history_type:
                history_type.return_value.load.return_value = []
                with patch("ayascode.run_command", return_value=failure):
                    buf = StringIO()
                    with redirect_stdout(buf):
                        repl_loop(cfg, tui=SimpleTUI())
            output = buf.getvalue()
            self.assertIn("Git deposu bulunamadı", output)
            self.assertNotIn("usage: git diff", output)

    def test_todo_slash_command_in_repl(self):
        from contextlib import nullcontext, redirect_stdout
        from io import StringIO
        from ayascode import repl_loop

        with tempfile.TemporaryDirectory() as temp_dir:
            cfg = Config(config_file=Path(temp_dir) / "config.json")

            class SimpleTUI:
                simple = True

                def __init__(self):
                    self.inputs = iter(["/todo", "/exit"])

                def is_interactive(self):
                    return False

                def screen_session(self, enabled=True):
                    return nullcontext()

                def get_input(self, **kwargs):
                    return next(self.inputs)

            sample_todos = [{"id": "t1", "content": "Test görev", "status": "pending"}]
            with patch("ayascode.HistoryManager") as history_type:
                history_type.return_value.load.return_value = []
                with patch("ayascode.read_todos", return_value={"success": True, "todos": sample_todos}) as mock_read:
                    buf = StringIO()
                    with redirect_stdout(buf):
                        repl_loop(cfg, tui=SimpleTUI())
                    mock_read.assert_called_once()
                    self.assertIn("Test g", buf.getvalue())




class TestDesignerUXAndPortQA(unittest.TestCase):
    def test_designer_todo_card_all_done_highlight(self):
        items = [
            {"id": "1", "content": "Tasarım incelemesi", "status": "completed"},
            {"id": "2", "content": "Kod portu", "status": "completed"},
        ]
        rendered = render_todo_card(items, width=60)
        self.assertIn("2/2 tamamlandı (Tümü bitti!)", rendered)
        self.assertIn("Tasarım incelemesi", rendered)

    def test_designer_help_block_commands_in_single_section(self):
        from contextlib import redirect_stdout
        from io import StringIO
        from ayascode import print_help

        buf = StringIO()
        with redirect_stdout(buf):
            print_help()
        output = buf.getvalue()
        self.assertIn("/theme", output)
        self.assertIn("/skill", output)
        self.assertIn("/todo", output)
        self.assertIn("/clear", output)
        self.assertIn("/exit", output)
        # All three should appear before /exit
        theme_pos = output.find("/theme")
        skill_pos = output.find("/skill")
        todo_pos = output.find("/todo")
        exit_pos = output.find("/exit")
        self.assertTrue(theme_pos < skill_pos < todo_pos < exit_pos)

    def test_designer_sessions_fallback_timestamp_formatting(self):
        from contextlib import nullcontext, redirect_stdout
        from io import StringIO
        from ayascode import repl_loop

        with tempfile.TemporaryDirectory() as temp_dir:
            cfg = Config(config_file=Path(temp_dir) / "config.json")
            sess_dir = Path(temp_dir) / ".ayascode" / "sessions"
            sess_dir.mkdir(parents=True)
            manager = SessionManager(sess_dir)
            manager.save([{"role": "user", "content": "test"}], "Eski Oturum")

            class FallbackTUI:
                simple = True

                def __init__(self):
                    self.inputs = iter(["/sessions", "/exit"])

                def is_interactive(self):
                    return False

                def screen_session(self, enabled=True):
                    return nullcontext()

                def get_input(self, **kwargs):
                    return next(self.inputs)

            buf = StringIO()
            original_cwd = os.getcwd()
            try:
                os.chdir(temp_dir)
                with patch("ayascode.HistoryManager") as history_type:
                    history_type.return_value.load.return_value = []
                    with redirect_stdout(buf):
                        repl_loop(cfg, tui=FallbackTUI())
            finally:
                os.chdir(original_cwd)

            output = buf.getvalue()
            self.assertIn("Kaydedilmiş oturumlar:", output)
            self.assertIn("Eski Oturum", output)
            # Timestamp regex DD.MM HH:MM
            import re
            self.assertTrue(re.search(r"\d{2}\.\d{2}\s+\d{2}:\d{2}", output))

    def test_designer_sessions_load_failure_feedback(self):
        from contextlib import nullcontext, redirect_stdout
        from io import StringIO
        from ayascode import repl_loop

        with tempfile.TemporaryDirectory() as temp_dir:
            cfg = Config(config_file=Path(temp_dir) / "config.json")
            sess_dir = Path(temp_dir) / ".ayascode" / "sessions"
            sess_dir.mkdir(parents=True)
            manager = SessionManager(sess_dir)
            manager.save([{"role": "user", "content": "test"}], "Bozuk Oturum")

            class InteractiveSelectTUI:
                simple = False

                def __init__(self):
                    self.inputs = iter(["/sessions", "/exit"])

                def is_interactive(self):
                    return True

                def screen_session(self, enabled=True):
                    return nullcontext()

                def get_input(self, **kwargs):
                    return next(self.inputs)

                def render_header(self, *args, **kwargs):
                    return ""

                def render_footer(self, *args, **kwargs):
                    return ""

                def prompt_select(self, title, options, **kwargs):
                    return "nonexistent_id"

            buf = StringIO()
            original_cwd = os.getcwd()
            try:
                os.chdir(temp_dir)
                with patch("ayascode.can_use_raw_terminal", return_value=False):
                    with patch("ayascode.HistoryManager") as history_type:
                        history_type.return_value.load.return_value = []
                        with redirect_stdout(buf):
                            repl_loop(cfg, tui=InteractiveSelectTUI())
            finally:
                os.chdir(original_cwd)

            output = buf.getvalue()
            self.assertIn("Oturum yüklenemedi — dosya okunamadı.", output)

    def test_designer_session_new_and_rename_notifications(self):
        from contextlib import nullcontext, redirect_stdout
        from io import StringIO
        from ayascode import repl_loop

        with tempfile.TemporaryDirectory() as temp_dir:
            cfg = Config(config_file=Path(temp_dir) / "config.json")

            class ActionTUI:
                simple = True

                def __init__(self):
                    self.inputs = iter([
                        "/session new ProjeX",
                        "/session rename YenidenAdlandirilan",
                        "/exit"
                    ])

                def is_interactive(self):
                    return False

                def screen_session(self, enabled=True):
                    return nullcontext()

                def get_input(self, **kwargs):
                    return next(self.inputs)

            buf = StringIO()
            original_cwd = os.getcwd()
            try:
                os.chdir(temp_dir)
                with patch("ayascode.HistoryManager") as history_type:
                    history_type.return_value.load.return_value = []
                    with redirect_stdout(buf):
                        repl_loop(cfg, tui=ActionTUI())
            finally:
                os.chdir(original_cwd)

            output = buf.getvalue()
            self.assertIn("Mevcut oturum kaydedildi (", output)
            self.assertIn("Yeni oturum başlatıldı.", output)
            self.assertIn("Oturum adı güncellendi: YenidenAdlandirilan", output)

    def test_designer_skill_truncation_warning(self):
        from contextlib import nullcontext, redirect_stdout
        from io import StringIO
        from ayascode import repl_loop

        with tempfile.TemporaryDirectory() as temp_dir:
            cfg = Config(config_file=Path(temp_dir) / "config.json")
            skills_dir = Path(temp_dir) / ".ayascode" / "skills"
            skills_dir.mkdir(parents=True)
            # Create a large skill > 6000 chars
            (skills_dir / "deep_architecture.md").write_text("# Deep Architecture\n" + ("x" * 6500), encoding="utf-8")

            class SkillTUI:
                simple = True

                def __init__(self):
                    self.inputs = iter(["/skill deep_architecture", "/exit"])

                def is_interactive(self):
                    return False

                def screen_session(self, enabled=True):
                    return nullcontext()

                def get_input(self, **kwargs):
                    return next(self.inputs)

            buf = StringIO()
            original_cwd = os.getcwd()
            try:
                os.chdir(temp_dir)
                with patch("ayascode.HistoryManager") as history_type:
                    history_type.return_value.load.return_value = []
                    with redirect_stdout(buf):
                        repl_loop(cfg, tui=SkillTUI())
            finally:
                os.chdir(original_cwd)

            output = buf.getvalue()
            self.assertIn("karakter daha, dosyayı inceleyin:", output)

    def test_web_search_empty_and_error_handling(self):
        from ayascode_workspace import web_search

        empty = web_search("   ")
        self.assertFalse(empty["success"])
        self.assertEqual(empty["error"], "Arama sorgusu boş olamaz.")

        with patch("ayascode_workspace._http_get", return_value=(None, "Zaman aşımı (timeout)", 408)):
            res = web_search("python asyncio")
            self.assertFalse(res["success"])
            self.assertIn("Zaman aşımı", res["error"])

    def test_web_search_duckduckgo_link_parsing(self):
        from ayascode_workspace import web_search

        fake_html = (
            b'''<!DOCTYPE html><html><body>
            <h2 class="result__title"><a class="result__a" href="/l/?uddg=https%3A%2F%2Fpython.org%2Fdocs">Python Docs</a></h2>
            <div class="result__snippet">Official Python documentation.</div>
            <h2 class="result__title"><a class="result__a" href="https://pypi.org">PyPI</a></h2>
            <div class="result__snippet">The Python Package Index.</div>
            </body></html>'''
        )
        with patch("ayascode_workspace._http_get", return_value=(fake_html, None, 200)):
            res = web_search("python docs", limit=2)
            self.assertTrue(res["success"])
            self.assertEqual(len(res["results"]), 2)
            self.assertEqual(res["results"][0]["url"], "https://python.org/docs")
            self.assertEqual(res["results"][1]["url"], "https://pypi.org")

    def test_render_diff_box_empty_and_stats(self):
        from ayascode_tui import render_diff_box

        empty = render_diff_box("")
        self.assertIn("(Değişiklik yok)", empty)

        diff_sample = """--- a/test.py
+++ b/test.py
@@ -1,2 +1,3 @@
-old line
+new line 1
+new line 2
"""
        rendered = render_diff_box(diff_sample, width=50)
        self.assertIn("+2 / -1", rendered)
        self.assertIn("new line 1", rendered)

    def test_slash_registry_categories_and_search(self):
        registry = SlashRegistry()
        all_names = {c.name for c in registry.all_commands()}
        self.assertTrue({"/commands", "/diff", "/todo", "/theme", "/skill", "/sessions", "/session"}.issubset(all_names))
        filtered = registry.filter_commands("tod")
        self.assertTrue(any(c.name == "/todo" for c in filtered))


class TestDockedViewportAndGoldThemeQA(unittest.TestCase):
    def test_gold_theme_color_constants_and_aliases(self):
        palette = get_theme_palette("gold")
        self.assertIs(palette, GoldTheme)
        self.assertEqual(palette.ACCENT, "\033[38;5;220m")
        self.assertEqual(palette.GOLD, "\033[38;5;220m")
        self.assertEqual(palette.GOLD_LIGHT, "\033[38;5;222m")
        self.assertEqual(normalize_theme_name("opencode"), "gold")
        self.assertEqual(normalize_theme_name("GOLD"), "gold")

    def test_viewport_docked_geometry_and_streaming_indicator(self):
        cfg = Config(provider="gemini", model="gemini-3.6-flash", mode="build")
        viewport = ChatViewport(config=cfg, theme_name="gold")
        try:
            buf = io.StringIO()
            with patch.object(viewport, "_term_size", return_value=(80, 24)), patch("ayascode_tui.sys.stdout", buf):
                viewport.is_streaming = True
                viewport.render()
            output = buf.getvalue()
            # Row 19 is status (24 - 5), 20 is card_top (24 - 4), 21 is input_row (24 - 3), 22 is card_bottom (24 - 2), 24 is footer
            self.assertIn("[19;1H", output)
            self.assertIn("Yanıt üretiliyor...", output)
            self.assertIn("[20;1H", output)
            self.assertIn("[21;1H", output)
            self.assertIn("[22;1H", output)
            self.assertIn("[24;1H", output)
            self.assertEqual(viewport.get_cursor_pos(), (21, (80 - compute_responsive_card_width(80)) // 2 + 3))
        finally:
            viewport.cleanup()

    def test_viewport_sticky_scroll_and_scroll_bounds(self):
        viewport = ChatViewport(theme_name="gold")
        try:
            buf = io.StringIO()
            with patch.object(viewport, "_term_size", return_value=(80, 20)), patch("ayascode_tui.sys.stdout", buf):
                for i in range(30):
                    viewport.add_message(f"Message {i}")
                # Sticky scroll: scroll_offset is reset to 0 upon add_message
                self.assertEqual(viewport.scroll_offset, 0)
                # Scroll up
                viewport.scroll_up()
                # offset should be max(1, 20 - 8) = 12
                self.assertEqual(viewport.scroll_offset, 12)
                # Scroll down
                viewport.scroll_down()
                self.assertEqual(viewport.scroll_offset, 0)
                # Scroll down below 0 clamps to 0
                viewport.scroll_down()
                self.assertEqual(viewport.scroll_offset, 0)
                # Scroll to bottom
                viewport.scroll_offset = 10
                viewport.scroll_to_bottom()
                self.assertEqual(viewport.scroll_offset, 0)
        finally:
            viewport.cleanup()

    def test_msvcrt_page_up_and_page_down_keys(self):
        from ayascode_tui import read_key_event
        # PageUp on Windows: \xe0 then 'I'
        with patch("ayascode_tui.msvcrt") as mock_msvcrt:
            mock_msvcrt.getwch.side_effect = ["\xe0", "I"]
            ev = read_key_event()
            self.assertEqual(ev.name, "page_up")

        # PageDown on Windows: \xe0 then 'Q'
        with patch("ayascode_tui.msvcrt") as mock_msvcrt:
            mock_msvcrt.getwch.side_effect = ["\xe0", "Q"]
            ev = read_key_event()
            self.assertEqual(ev.name, "page_down")

        # PageUp on Windows: \x00 then 'I'
        with patch("ayascode_tui.msvcrt") as mock_msvcrt:
            mock_msvcrt.getwch.side_effect = ["\x00", "I"]
            ev = read_key_event()
            self.assertEqual(ev.name, "page_up")

        # PageDown on Windows: \x00 then 'Q'
        with patch("ayascode_tui.msvcrt") as mock_msvcrt:
            mock_msvcrt.getwch.side_effect = ["\x00", "Q"]
            ev = read_key_event()
            self.assertEqual(ev.name, "page_down")

    def test_turn_display_summary_and_tool_events(self):
        from ayascode import TurnDisplay
        cfg = Config(provider="gemini", model="gemini-3.6-flash", mode="build")
        viewport = ChatViewport(config=cfg, theme_name="gold")
        try:
            buf = io.StringIO()
            with patch("ayascode_tui.sys.stdout", buf):
                display = TurnDisplay(cfg, use_viewport=True)
                self.assertIs(display.vp, viewport)
                display.show_tool_start("search_text", "pattern='test'")
                display.show_tool_end("search_text", "3 eşleşme")
                display.show_turn_summary(1.5)
                self.assertTrue(any("search_text" in m for m in viewport.messages))
                self.assertTrue(any("3 eşleşme" in m for m in viewport.messages))
                self.assertTrue(any("▣" in m and "1.5s" in m for m in viewport.messages))
        finally:
            viewport.cleanup()

    def test_prompt_toolkit_tui_routes_to_viewport_when_active(self):
        from ayascode_tui import PromptToolkitTUI
        mock_pt = MagicMock()
        cfg = Config(provider="gemini", model="gemini-3.6-flash", theme="gold")
        viewport = ChatViewport(config=cfg, theme_name="gold")
        try:
            with patch("ayascode_tui.importlib.import_module", return_value=mock_pt):
                tui = PromptToolkitTUI(interactive=True, simple=False)
            with patch.object(tui, "is_interactive", return_value=True):
                with patch("ayascode_tui.read_line_with_viewport", return_value="user message") as mock_rl:
                    res = tui.get_framed_input(splash=False, config=cfg)
                    self.assertEqual(res, "user message")
                    mock_rl.assert_called_once()
        finally:
            viewport.cleanup()

    def test_stdlib_tui_routes_to_viewport_when_active(self):
        from ayascode_tui import StdlibTUI
        cfg = Config(provider="gemini", model="gemini-3.6-flash", theme="gold")
        viewport = ChatViewport(config=cfg, theme_name="gold")
        try:
            tui = StdlibTUI(interactive=True, simple=False)
            with patch.object(tui, "is_interactive", return_value=True):
                with patch("ayascode_tui.can_use_raw_terminal", return_value=True):
                    with patch("ayascode_tui.read_line_with_viewport", return_value="hello") as mock_rl:
                        res = tui.get_framed_input(splash=False, config=cfg)
                        self.assertEqual(res, "hello")
                        mock_rl.assert_called_once()
        finally:
            viewport.cleanup()


class TestPaletteAndWindowStates(unittest.TestCase):
    """Designer-level geometry and copy states for the palette, tool windows and scroll badge."""

    def test_slash_palette_frames_are_exactly_terminal_width(self):
        from ayascode_tui import SlashPopupNavigator, visible_len

        for cols in (60, 78, 120):
            nav = SlashPopupNavigator(max_visible=5)
            nav.open("/se")
            lines = nav.render(width=cols, card_width=cols, max_rows=12).splitlines()
            self.assertTrue(lines, f"palette rendered empty at {cols} cols")
            self.assertTrue(
                all(visible_len(line) == cols for line in lines),
                [visible_len(line) for line in lines],
            )

    def test_slash_palette_respects_max_rows_and_reports_empty_state(self):
        from ayascode_tui import SlashPopupNavigator, strip_ansi

        nav = SlashPopupNavigator(max_visible=10)
        nav.open("/se")
        self.assertLessEqual(len(nav.render(width=78, card_width=78, max_rows=6).splitlines()), 6)
        self.assertLessEqual(len(nav.render(width=78, card_width=78, max_rows=4).splitlines()), 4)

        nav.open("/zzzznomatch")
        empty = strip_ansi(nav.render(width=78, card_width=78, max_rows=8))
        self.assertIn("eşleşen komut yok", empty)
        self.assertIn("Esc", empty)

    def test_palette_and_tool_windows_never_paint_past_the_screen(self):
        from ayascode_tui import ChatViewport, KeyEvent, read_line_with_viewport

        cols, rows = 78, 24
        events = [KeyEvent("char", c) for c in "/se"] + [KeyEvent("esc"), KeyEvent("enter")]
        stream = iter(events)
        captured = io.StringIO()
        viewport = ChatViewport(theme_name="gold")
        try:
            with patch.object(viewport, "_term_size", return_value=(cols, rows)):
                with patch("ayascode_tui.sys.stdout", captured):
                    with patch("ayascode_tui.read_key_event", side_effect=lambda timeout=None: next(stream, None)):
                        self.assertEqual(read_line_with_viewport(viewport, history=[]), "")
        finally:
            viewport.cleanup()

        painted = {int(m) for m in re.findall(r"\x1b\[(\d+);\d+H", captured.getvalue())}
        self.assertTrue(painted, "input loop painted nothing")
        self.assertLessEqual(max(painted), rows)
        self.assertIn(rows - 3, painted)

    def test_block_tool_window_titles_states_and_overflow(self):
        from ayascode_tui import block_tool_title, primary_arg_value, render_block_tool, strip_ansi

        self.assertEqual(primary_arg_value("path='auth.py', content='x'"), "auth.py")
        self.assertEqual(primary_arg_value("command='pytest -q'"), "pytest -q")
        self.assertEqual(block_tool_title("write_to_file", "path='auth.py'"), "# Yazıldı auth.py")
        self.assertEqual(block_tool_title("run_command", "command='pytest'"), "$ pytest")
        self.assertIn("search_text", block_tool_title("search_text", "pattern='x'"))

        # while running, the leading "# " marker is replaced by the spinner glyph
        running = strip_ansi(render_block_tool("# Yazıldı a.py", [], "running", width=60))
        self.assertIn("Yazıldı a.py", running)
        self.assertNotIn("# Yazıldı", running)

        body = [f"line {i}" for i in range(20)]
        collapsed = strip_ansi(render_block_tool("# Okundu a.py", body, "done", width=60, max_lines=5))
        self.assertIn("+15 satır daha", collapsed)

        failed = strip_ansi(render_block_tool("$ pytest", [], "error", width=60, error="hata: yok"))
        self.assertIn("hata: yok", failed)

    def test_scroll_badge_states(self):
        from ayascode_tui import ChatViewport, strip_ansi

        viewport = ChatViewport(theme_name="gold")
        try:
            with patch.object(viewport, "_term_size", return_value=(80, 20)):
                self.assertEqual(viewport.scroll_badge(), "", "badge must stay hidden when nothing overflows")
                for i in range(40):
                    viewport.add_message(f"message {i}")
                self.assertIn("PageUp", strip_ansi(viewport.scroll_badge()))
                viewport.scroll_up()
                self.assertIn("▲▼", strip_ansi(viewport.scroll_badge()))
                viewport.scroll_offset = 10 ** 6
                viewport._clamp_offset(14)
                self.assertIn("en üst", strip_ansi(viewport.scroll_badge()))
        finally:
            viewport.cleanup()


class TestChatScrollingParity(unittest.TestCase):
    """Wheel/Ctrl scrolling parity with opencode's scrollable session view (AC-F4)."""

    def _drive(self, viewport, events, cols=78, rows=24, history=None, config=None):
        """Feeds KeyEvents into the chat prompt reader and returns (line, painted output)."""
        from ayascode_tui import read_line_with_viewport

        stream = iter(events)
        captured = io.StringIO()
        with patch.object(viewport, "_term_size", return_value=(cols, rows)), patch(
            "ayascode_tui.sys.stdout", captured
        ), patch("ayascode_tui.read_key_event", side_effect=lambda timeout=None: next(stream, None)):
            result = read_line_with_viewport(viewport, history=history or [], config=config)
        return result, captured.getvalue()

    def test_sgr_and_x10_mouse_reports_decode_to_scroll_events(self):
        from ayascode_tui import parse_sgr_mouse, parse_vt_sequence, parse_x10_mouse

        self.assertEqual(parse_sgr_mouse("\x1b[<64;10;5M").name, "scroll_up")
        self.assertEqual(parse_sgr_mouse("\x1b[<65;10;5M").name, "scroll_down")
        # Shift+wheel carries modifier bits but must still scroll.
        self.assertEqual(parse_sgr_mouse("\x1b[<68;1;1M").name, "scroll_up")
        # Clicks are consumed as plain mouse events so their bytes never reach the prompt.
        self.assertEqual(parse_sgr_mouse("\x1b[<0;3;4M").name, "mouse")
        self.assertIsNone(parse_sgr_mouse("\x1b[<64;10M"))

        self.assertEqual(parse_x10_mouse(chr(64 + 32) + "  ").name, "scroll_up")
        self.assertEqual(parse_x10_mouse(chr(65 + 32) + "  ").name, "scroll_down")
        self.assertIsNone(parse_x10_mouse("ab"))

        self.assertEqual(parse_vt_sequence("\x1b[5~").name, "page_up")
        self.assertEqual(parse_vt_sequence("\x1b[<65;1;1M").name, "scroll_down")
        self.assertIsNone(parse_vt_sequence("\x1b[99~"))

    def test_mouse_capture_toggle_writes_sequences_and_honours_env(self):
        from ayascode_tui import (
            MOUSE_CAPTURE_OFF,
            MOUSE_CAPTURE_ON,
            disable_mouse_capture,
            enable_mouse_capture,
            mouse_capture_enabled,
        )

        self.assertTrue(mouse_capture_enabled({}))
        self.assertFalse(mouse_capture_enabled({"AYASCODE_DISABLE_MOUSE": "1"}))
        self.assertFalse(mouse_capture_enabled({"AYASCODE_DISABLE_MOUSE": "TRUE"}))

        buf = io.StringIO()
        with patch("ayascode_tui.can_use_raw_terminal", return_value=True), patch("ayascode_tui.sys.stdout", buf):
            enable_mouse_capture()
            disable_mouse_capture()
        written = buf.getvalue()
        self.assertIn(MOUSE_CAPTURE_ON, written)
        self.assertIn(MOUSE_CAPTURE_OFF, written)

        buf = io.StringIO()
        with patch.dict(os.environ, {"AYASCODE_DISABLE_MOUSE": "1"}), patch(
            "ayascode_tui.can_use_raw_terminal", return_value=True
        ), patch("ayascode_tui.sys.stdout", buf):
            enable_mouse_capture()
        self.assertEqual(buf.getvalue(), "", "disabled mouse must not emit capture sequences")

    def test_windows_console_mouse_and_arrow_sequences(self):
        from ayascode_tui import read_key_event

        mouse = list("\x1b[<64;10;5M")
        with patch("ayascode_tui.msvcrt") as mock_msvcrt:
            mock_msvcrt.kbhit.return_value = True
            mock_msvcrt.getwch.side_effect = mouse
            self.assertEqual(read_key_event().name, "scroll_up")

        with patch("ayascode_tui.msvcrt") as mock_msvcrt:
            mock_msvcrt.kbhit.return_value = True
            mock_msvcrt.getwch.side_effect = list("\x1b[A")
            self.assertEqual(read_key_event().name, "up")

        # A lone Esc still means "close the palette" when nothing follows it.
        with patch("ayascode_tui.msvcrt") as mock_msvcrt:
            mock_msvcrt.kbhit.return_value = False
            mock_msvcrt.getwch.side_effect = ["\x1b"]
            self.assertEqual(read_key_event().name, "esc")

        # Esc followed by a real keystroke must not swallow that keystroke.
        with patch("ayascode_tui.msvcrt") as mock_msvcrt:
            mock_msvcrt.kbhit.return_value = True
            mock_msvcrt.getwch.side_effect = ["\x1b", "a"]
            event = read_key_event()
            self.assertEqual((event.name, event.char), ("char", "a"))

        # Ctrl+U is a control key, not a literal character in the prompt buffer.
        with patch("ayascode_tui.msvcrt") as mock_msvcrt:
            mock_msvcrt.getwch.side_effect = ["\x15"]
            self.assertEqual(read_key_event().name, "ctrl_u")

    def test_wheel_and_ctrl_u_scroll_the_transcript(self):
        from ayascode_tui import KeyEvent, WHEEL_SCROLL_LINES, strip_ansi

        viewport = ChatViewport(theme_name="gold")
        try:
            for i in range(60):
                viewport.add_message(f"satır {i}")
            result, painted = self._drive(
                viewport,
                [KeyEvent("scroll_up"), KeyEvent("scroll_up"), KeyEvent("enter")],
            )
            self.assertEqual(result, "")
            self.assertEqual(viewport.scroll_offset, 2 * WHEEL_SCROLL_LINES)
            self.assertIn("▲▼", strip_ansi(painted), "scroll badge must reflect the wheel position")

            result, _ = self._drive(viewport, [KeyEvent("ctrl_u"), KeyEvent("enter")])
            self.assertEqual(result, "")
            self.assertEqual(viewport.scroll_offset, 2 * WHEEL_SCROLL_LINES + 24 - 8)

            result, _ = self._drive(viewport, [KeyEvent("page_down"), KeyEvent("enter")])
            self.assertEqual(result, "")
            self.assertEqual(viewport.scroll_offset, 2 * WHEEL_SCROLL_LINES + 24 - 8 - (24 - 8))

            result, _ = self._drive(viewport, [KeyEvent("page_down"), KeyEvent("enter")])
            self.assertEqual(result, "")
            self.assertEqual(viewport.scroll_offset, 0, "page down must clamp back to the live tail")
        finally:
            viewport.cleanup()

    def test_wheel_walks_the_open_palette_and_esc_keeps_the_transcript(self):
        from ayascode_tui import KeyEvent, SlashRegistry, strip_ansi

        registry = SlashRegistry()
        second_match = registry.filter_commands("/se")[1].name
        viewport = ChatViewport(theme_name="gold")
        try:
            viewport.add_message("sohbet kaydı korunmalı")
            result, painted = self._drive(
                viewport,
                [
                    KeyEvent("char", "/"),
                    KeyEvent("char", "s"),
                    KeyEvent("char", "e"),
                    KeyEvent("scroll_down"),
                    KeyEvent("tab"),
                    KeyEvent("enter"),
                ],
            )
            self.assertEqual(result.strip(), second_match, "wheel must move the palette selection")

            # Esc clears the draft and palette while restoring the transcript.
            result, painted = self._drive(
                viewport,
                [KeyEvent("char", "x"), KeyEvent("esc"), KeyEvent("enter")],
            )
            self.assertEqual(result, "")
            self.assertEqual(viewport.messages, ["sohbet kaydı korunmalı"])
            self.assertIn("sohbet kaydı korunmalı", strip_ansi(painted))
        finally:
            viewport.cleanup()


class TestOpenCodeWindowAndEscParity(unittest.TestCase):
    def test_format_markdown_renders_framed_code_window_with_syntax(self):
        from ayascode_tui import format_markdown, strip_ansi, BoxChars, GoldTheme, Colors
        old_enabled = Colors._enabled
        Colors._enabled = True
        try:
            snippet = "```python\ndef tokat_merkez():\n    return 'Tokat'\n```"
            formatted = format_markdown(snippet, width=60)
            plain = strip_ansi(formatted)
            b = BoxChars.get()
            self.assertIn(b.tl, plain)
            self.assertIn(b.br, plain)
            self.assertIn("python", plain)
            self.assertIn("tokat_merkez", plain)
            # Verify ANSI colors applied (Gold border/keyword and string)
            self.assertIn(GoldTheme.GOLD, formatted)
            self.assertIn(Colors.GREEN, formatted)
        finally:
            Colors._enabled = old_enabled

    def test_restore_connect_splash_always_renders_viewport_when_active(self):
        from ayascode import _restore_connect_splash
        cfg = Config()
        vp = ChatViewport(config=cfg, theme_name="gold")
        try:
            rendered = [False]
            vp.render = lambda: rendered.__setitem__(0, True)
            _restore_connect_splash(cfg, input_text="")
            self.assertTrue(rendered[0], "Active viewport must be re-rendered when restoring screen")
        finally:
            vp.cleanup()

    def test_repl_loop_turn_failure_preserves_active_viewport(self):
        from contextlib import nullcontext, redirect_stdout
        import io
        import pathlib
        import tempfile
        from ayascode import repl_loop
        from ayascode_providers import ProviderError
        from ayascode_tui import get_active_viewport

        path = pathlib.Path(tempfile.mkdtemp()) / "config.json"
        cfg = Config(provider="gemini", model="gemini-3.6-flash", config_file=path)

        cleanup_called_during_turn = [False]
        class InteractiveTUI:
            simple = False
            def __init__(self):
                self.inputs = iter(["merhaba", "/exit"])
            def is_interactive(self):
                return True
            def screen_session(self, enabled=True):
                return nullcontext()
            def render_header(self, **kwargs):
                return ""
            def render_footer(self, **kwargs):
                return ""
            def get_input(self, **kwargs):
                val = next(self.inputs)
                if val == "/exit":
                    # Check if viewport was destroyed during the failed turn
                    vp = get_active_viewport()
                    cleanup_called_during_turn[0] = (vp is None)
                return val

        provider = MagicMock()
        provider.chat.side_effect = ProviderError("Temporary timeout", status_code=504)
        tui = InteractiveTUI()

        with patch("ayascode.can_use_raw_terminal", return_value=True):
            with patch("ayascode.create_provider", return_value=provider):
                with patch("ayascode.HistoryManager") as history_type:
                    history_type.return_value.load.return_value = []
                    with redirect_stdout(io.StringIO()):
                        repl_loop(cfg, tui=tui)

        # Viewport must NOT have been destroyed during the turn failure
        self.assertFalse(cleanup_called_during_turn[0], "Viewport must survive turn failure")
        self.assertIsNone(get_active_viewport(), "Cleaned up only on REPL exit")

    def test_read_line_with_viewport_immediate_resize_clear(self):
        from ayascode_tui import read_line_with_viewport, KeyEvent
        cfg = Config()
        vp = ChatViewport(config=cfg, theme_name="gold")
        try:
            sizes = [(80, 24), (120, 40)]
            size_idx = [0]
            vp._term_size = lambda: sizes[min(size_idx[0], len(sizes) - 1)]

            keys = [KeyEvent("char", "a"), KeyEvent("enter")]
            key_iter = iter(keys)

            def key_reader(timeout=0.05):
                size_idx[0] += 1
                return next(key_iter)

            buf = io.StringIO()
            with patch("sys.stdout", buf), patch("ayascode_tui.read_key_event", side_effect=key_reader):
                res = read_line_with_viewport(vp)
            painted = buf.getvalue()
            self.assertIn("\033[2J\033[H", painted, "Resize must clear and home screen")
        finally:
            vp.cleanup()


class TestOpenCodePortFullParityQA(unittest.TestCase):
    """QA verification suite testing all OpenCode TUI port criteria (AC-F1 to AC-F6)."""

    def test_resize_preserves_buffer_and_cursor(self):
        """AC-F1: Terminal resize preserves typed input buffer and cursor."""
        from ayascode_tui import read_line_with_viewport, KeyEvent

        cfg = Config(provider="gemini", model="gemini-3.6-flash")
        vp = ChatViewport(config=cfg, theme_name="gold")
        try:
            sizes = [(80, 24), (120, 40)]
            size_idx = [0]
            vp._term_size = lambda: sizes[min(size_idx[0], len(sizes) - 1)]

            keys = [
                KeyEvent("char", "h"),
                KeyEvent("char", "e"),
                KeyEvent("char", "l"),
                KeyEvent("char", "l"),
                KeyEvent("char", "o"),
                KeyEvent("enter"),
            ]
            key_iter = iter(keys)

            def key_reader(timeout=0.05):
                size_idx[0] += 1
                return next(key_iter)

            buf = io.StringIO()
            with patch("sys.stdout", buf), patch("ayascode_tui.read_key_event", side_effect=key_reader):
                res = read_line_with_viewport(vp)
            self.assertEqual(res, "hello")
            self.assertIn("\033[2J\033[H", buf.getvalue(), "Screen must clear on resize")
        finally:
            vp.cleanup()

    def test_slash_palette_bounds_in_compact_terminal(self):
        """AC-F2: Slash palette stays within screen rows even in very small terminal."""
        from ayascode_tui import read_line_with_viewport, KeyEvent

        cfg = Config(provider="gemini", model="gemini-3.6-flash")
        vp = ChatViewport(config=cfg, theme_name="gold")
        try:
            vp._term_size = lambda: (45, 12)
            keys = [KeyEvent("char", "/"), KeyEvent("esc"), KeyEvent("enter")]
            key_iter = iter(keys)

            buf = io.StringIO()
            with patch("sys.stdout", buf), patch(
                "ayascode_tui.read_key_event", side_effect=lambda timeout=0.05: next(key_iter, None)
            ):
                read_line_with_viewport(vp)

            painted = {int(m) for m in re.findall(r"\x1b\[(\d+);\d+H", buf.getvalue())}
            self.assertTrue(painted, "Should have painted input and popup")
            self.assertLessEqual(max(painted), 12, "Must never paint past 12 rows in a 12-row terminal")
        finally:
            vp.cleanup()

    def test_esc_modal_restores_active_chat_viewport(self):
        """AC-F3: Restoring splash when viewport is active preserves chat transcript."""
        from ayascode import _restore_connect_splash

        cfg = Config(provider="gemini", model="gemini-3.6-flash")
        vp = ChatViewport(config=cfg, theme_name="gold")
        try:
            vp.add_message("Kullanıcı sorusu")
            vp.add_message("Asistan cevabı")
            render_called = [False]
            original_render = vp.render

            def track_render():
                render_called[0] = True
                original_render()

            vp.render = track_render
            buf = io.StringIO()
            with patch("sys.stdout", buf):
                _restore_connect_splash(cfg, "")
            self.assertTrue(render_called[0], "Viewport render must be invoked to restore transcript")
            self.assertIn("Kullanıcı sorusu", buf.getvalue())
            self.assertIn("Asistan cevabı", buf.getvalue())
        finally:
            vp.cleanup()

    def test_turndisplay_streaming_markdown_code_block(self):
        """AC-F5: TurnDisplay streams markdown code block into framed syntax window."""
        from ayascode import TurnDisplay
        from ayascode_tui import strip_ansi

        cfg = Config(provider="gemini", model="gemini-3.6-flash")
        vp = ChatViewport(config=cfg, theme_name="gold")
        try:
            td = TurnDisplay(cfg, use_viewport=True)
            td.show_stream("```python\n")
            td.show_stream("def greet():\n    return 'Hello'\n")
            td.show_stream("```\n")
            td.end_stream()
            td.show_turn_summary(0.8)

            content = strip_ansi(" ".join(vp.messages))
            self.assertIn("python", content)
            self.assertIn("greet", content)
            self.assertIn("0.8s", content)
            self.assertFalse(vp.is_streaming)
        finally:
            vp.cleanup()

    def test_mouse_wheel_and_keyboard_scroll_parity(self):
        """AC-F4: SGR mouse wheel and keyboard arrows scroll transcript up and down."""
        from ayascode_tui import read_line_with_viewport, KeyEvent, WHEEL_SCROLL_LINES

        cfg = Config(provider="gemini", model="gemini-3.6-flash")
        vp = ChatViewport(config=cfg, theme_name="gold")
        try:
            for i in range(50):
                vp.add_message(f"satır {i}")

            # 1. Mouse wheel scroll up
            events = [KeyEvent("scroll_up"), KeyEvent("enter")]
            stream = iter(events)
            with patch.object(vp, "_term_size", return_value=(80, 24)), patch("sys.stdout", io.StringIO()), patch(
                "ayascode_tui.read_key_event", side_effect=lambda timeout=None: next(stream, None)
            ):
                read_line_with_viewport(vp, history=[])
            self.assertEqual(vp.scroll_offset, WHEEL_SCROLL_LINES)

            # 2. Empty history arrow UP
            events = [KeyEvent("up"), KeyEvent("enter")]
            stream = iter(events)
            with patch.object(vp, "_term_size", return_value=(80, 24)), patch("sys.stdout", io.StringIO()), patch(
                "ayascode_tui.read_key_event", side_effect=lambda timeout=None: next(stream, None)
            ):
                read_line_with_viewport(vp, history=[])
            self.assertEqual(vp.scroll_offset, 2 * WHEEL_SCROLL_LINES)

            # 3. Empty history arrow DOWN
            events = [KeyEvent("down"), KeyEvent("enter")]
            stream = iter(events)
            with patch.object(vp, "_term_size", return_value=(80, 24)), patch("sys.stdout", io.StringIO()), patch(
                "ayascode_tui.read_key_event", side_effect=lambda timeout=None: next(stream, None)
            ):
                read_line_with_viewport(vp, history=[])
            self.assertEqual(vp.scroll_offset, WHEEL_SCROLL_LINES)
        finally:
            vp.cleanup()


class TestUserFacingStates(unittest.TestCase):
    """Designer audit: loading, empty and error states must always be explicit."""

    def test_tool_window_is_never_a_bare_title(self):
        from ayascode_tui import render_block_tool, strip_ansi

        running = strip_ansi(render_block_tool("# Yazıldı a.py", [], "running", width=60))
        self.assertIn("çalışıyor", running, "a running window must say what is happening")
        self.assertNotIn("# Yazıldı", running)

        done = strip_ansi(render_block_tool("# Okundu a.py", [], "done", width=60))
        self.assertIn("çıktı yok", done, "an empty finished window must say so instead of showing nothing")

    def test_tool_error_state_is_not_colour_only(self):
        from ayascode_tui import is_unicode_supported, render_block_tool, strip_ansi

        failed = strip_ansi(render_block_tool("$ pytest", [], "error", width=60, error="2 test başarısız"))
        mark = "✗" if is_unicode_supported() else "!"
        self.assertIn(f"{mark} 2 test başarısız", failed)
        self.assertIn(f"{mark} 2 test başarısız", failed.rstrip().splitlines()[-1], "the error line must close the window")

    def test_turn_begin_flags_activity_before_the_first_token(self):
        from ayascode import TurnDisplay

        cfg = Config(provider="gemini", model="gemini-3.6-flash", mode="build")
        vp = ChatViewport(config=cfg, theme_name="gold")
        try:
            with patch("ayascode.get_active_viewport", return_value=vp):
                display = TurnDisplay(cfg, use_viewport=True)
            self.assertIs(display.vp, vp)

            buf = io.StringIO()
            with patch.object(vp, "_term_size", return_value=(80, 24)), patch("sys.stdout", buf):
                display.begin()
            self.assertTrue(vp.is_streaming, "the status row must report activity while waiting for the model")
            self.assertIn("Yanıt üretiliyor...", buf.getvalue())

            display.finish()
            self.assertFalse(vp.is_streaming, "the activity flag must not survive the turn")
        finally:
            vp.cleanup()

    def test_tool_end_strips_the_redundant_error_label(self):
        from ayascode import TurnDisplay
        from ayascode_tui import is_unicode_supported, strip_ansi

        cfg = Config(provider="gemini", model="gemini-3.6-flash", mode="build")
        vp = ChatViewport(config=cfg, theme_name="gold")
        try:
            with patch("ayascode.get_active_viewport", return_value=vp):
                display = TurnDisplay(cfg, use_viewport=True)
            with patch.object(vp, "_term_size", return_value=(80, 24)), patch("sys.stdout", io.StringIO()):
                display.show_tool_start("run_command", "command='pytest'")
                display.show_tool_end("run_command", "hata: 2 test başarısız")

            window = strip_ansi(vp.messages[-1])
            mark = "✗" if is_unicode_supported() else "!"
            self.assertIn(f"{mark} 2 test başarısız", window)
            self.assertNotIn("hata:", window, "the window title already marks the failure")
        finally:
            vp.cleanup()


class TestVisualBeautificationParity(unittest.TestCase):
    """Verifies subtle visual improvements: HTML syntax styling and consistent input card borders."""

    def test_html_syntax_highlighting_in_code_window(self):
        from ayascode_tui import highlight_code_syntax, format_markdown, GoldTheme, Colors
        old_enabled = Colors._enabled
        Colors._enabled = True
        try:
            line = '<div class="card"><h1>Test</h1></div>'
            highlighted = highlight_code_syntax(line, lang="html")
            self.assertIn(GoldTheme.GOLD, highlighted, "HTML tags must be styled with gold accent")
            self.assertIn(GoldTheme.GOLD_LIGHT, highlighted, "HTML attributes must be styled with gold light")
            self.assertIn(Colors.GREEN, highlighted, "HTML attribute strings must be styled with green")

            # Check inside full format_markdown
            md = '```html\n<div class="card">\n  <p>Merhaba</p>\n</div>\n```'
            formatted = format_markdown(md, width=60)
            self.assertIn(GoldTheme.GOLD, formatted)
            self.assertIn("html", formatted)
        finally:
            Colors._enabled = old_enabled

    def test_html_comment_highlighting(self):
        from ayascode_tui import highlight_code_syntax, Colors
        old_enabled = Colors._enabled
        Colors._enabled = True
        try:
            line = '<!-- bu bir yorumdur -->'
            highlighted = highlight_code_syntax(line, lang="html")
            self.assertIn(Colors.DIM, highlighted, "HTML comments must be dimmed")
        finally:
            Colors._enabled = old_enabled

    def test_html_declarations_and_unquoted_attributes(self):
        from ayascode_tui import highlight_code_syntax, GoldTheme, Colors, strip_ansi
        old_enabled = Colors._enabled
        Colors._enabled = True
        try:
            line = '<!DOCTYPE html> <svg viewBox=0 0 10 10><use href="#shape" /></svg>'
            highlighted = highlight_code_syntax(line, lang="html")
            self.assertIn(GoldTheme.GOLD, highlighted)
            self.assertIn(GoldTheme.GOLD_LIGHT, highlighted)
            self.assertIn(Colors.GREEN, highlighted)
            self.assertEqual(strip_ansi(highlighted), line)
        finally:
            Colors._enabled = old_enabled

    def test_html_text_quotes_and_urls_are_not_misparsed(self):
        from ayascode_tui import highlight_code_syntax, Colors, strip_ansi
        old_enabled = Colors._enabled
        Colors._enabled = True
        try:
            line = '<a href="https://example.test/a//b">say "hello"</a>'
            highlighted = highlight_code_syntax(line, lang="html")
            self.assertEqual(strip_ansi(highlighted), line)
            self.assertIn(Colors.GREEN, highlighted)
            self.assertNotIn(Colors.DIM, highlighted)
        finally:
            Colors._enabled = old_enabled

    def test_read_line_with_viewport_renders_accented_input_card_borders(self):
        from ayascode_tui import read_line_with_viewport, KeyEvent, BoxChars
        cfg = Config(provider="gemini", model="gemini-3.6-flash")
        vp = ChatViewport(config=cfg, theme_name="gold")
        b = BoxChars.get()
        try:
            keys = [KeyEvent("char", "x"), KeyEvent("enter")]
            key_iter = iter(keys)
            buf = io.StringIO()
            with patch.object(vp, "_term_size", return_value=(80, 24)), patch("sys.stdout", buf), patch(
                "ayascode_tui.read_key_event", side_effect=lambda timeout=0.05: next(key_iter, None)
            ):
                res = read_line_with_viewport(vp)
            self.assertEqual(res, "x")
            output = buf.getvalue()
            self.assertIn(vp.palette.ACCENT, output, "Live input border must match gold theme accent")
            self.assertRegex(output, r"(?:│|\|)")
        finally:
            vp.cleanup()


class TestLightPolishSpinnerAndLabels(unittest.TestCase):
    """Live activity glyph, non-duplicated model labels and no placeholder pills."""

    def test_spinner_frame_cycles_and_respects_ascii_fallback(self):
        from ayascode_tui import SPINNER_ASCII_FRAMES, SPINNER_FRAMES, spinner_frame

        uni_frames = [spinner_frame(tick=i / 20.0, unicode=True) for i in range(20)]
        self.assertTrue(set(uni_frames).issubset(set(SPINNER_FRAMES)))
        self.assertGreater(len(set(uni_frames)), 3, "the glyph must advance over time instead of freezing")

        ascii_frames = [spinner_frame(tick=i / 20.0, unicode=False) for i in range(20)]
        self.assertTrue(set(ascii_frames).issubset(set(SPINNER_ASCII_FRAMES)))
        self.assertTrue(all(frame.isascii() for frame in ascii_frames))

    def test_status_row_activity_glyph_animates_and_keeps_copy(self):
        from ayascode_tui import strip_ansi

        vp = ChatViewport(config=Config(provider="gemini", model="gemini-3.6-flash"), theme_name="gold")
        try:
            glyphs = set()
            frames = iter(["a", "b", "c"])
            with patch("ayascode_tui.spinner_frame", side_effect=lambda *a, **k: next(frames, "z")):
                for _ in range(3):
                    buf = io.StringIO()
                    with patch.object(vp, "_term_size", return_value=(80, 24)), patch("ayascode_tui.sys.stdout", buf):
                        vp.is_streaming = True
                        vp.render()
                    rendered = strip_ansi(buf.getvalue())
                    self.assertIn("Yanıt üretiliyor...", rendered)
                    match = re.search(r"(\S)\s+Yanıt üretiliyor", rendered)
                    self.assertIsNotNone(match, rendered)
                    glyphs.add(match.group(1))
            self.assertEqual(glyphs, {"a", "b", "c"}, "the status row must repaint a new spinner frame")
        finally:
            vp.cleanup()

    def test_running_tool_window_uses_the_live_spinner(self):
        from ayascode_tui import SPINNER_ASCII_FRAMES, SPINNER_FRAMES, render_block_tool, strip_ansi

        marks = set()
        for tick in (0.0, 0.1, 0.2, 0.3):
            with patch("ayascode_tui.time.monotonic", return_value=tick):
                rendered = strip_ansi(render_block_tool("# Yazıldı a.py", [], "running", width=60))
            self.assertIn("çalışıyor", rendered)
            tokens = rendered.splitlines()[0].split()
            marks.add(tokens[1])
        self.assertTrue(marks.issubset(set(SPINNER_FRAMES) | set(SPINNER_ASCII_FRAMES)), marks)
        self.assertGreater(len(marks), 1, "a running window must not show a frozen marker")

    def test_model_label_drops_redundant_provider(self):
        from ayascode_tui import split_provider_model

        self.assertEqual(split_provider_model("gemini", "gemini-3.6-flash"), ("", "gemini-3.6-flash"))
        self.assertEqual(split_provider_model("openai", "gpt-5"), ("openai", "gpt-5"))
        self.assertEqual(split_provider_model("", "gpt-5"), ("", "gpt-5"))
        self.assertEqual(split_provider_model("openai", ""), ("openai", ""))
        self.assertEqual(split_provider_model(None, None), ("", ""))

    def test_status_row_and_turn_summary_never_repeat_the_provider(self):
        from ayascode import TurnDisplay
        from ayascode_tui import strip_ansi

        cfg = Config(provider="gemini", model="gemini-3.6-flash", mode="build")
        vp = ChatViewport(config=cfg, theme_name="gold")
        try:
            buf = io.StringIO()
            with patch.object(vp, "_term_size", return_value=(80, 24)), patch("ayascode_tui.sys.stdout", buf):
                vp.render()
                TurnDisplay(cfg, use_viewport=True).show_turn_summary(0.8)
            rendered = strip_ansi(buf.getvalue()) + strip_ansi(" ".join(vp.messages))
            self.assertIn("gemini-3.6-flash", rendered)
            self.assertNotIn("gemini (gemini-3.6-flash)", rendered)
            self.assertIn("0.8s", rendered)
        finally:
            vp.cleanup()

    def test_disconnected_cards_have_no_placeholder_speed_pill(self):
        from ayascode_tui import render_hero_input_card, render_unified_input_card, strip_ansi

        for card in (
            render_hero_input_card(connected=False, color=False, width=80),
            render_unified_input_card(connected=False, color=False, width=80),
        ):
            rendered = strip_ansi("\n".join(card))
            self.assertIn("Bağlantı yok", rendered)
            self.assertNotIn("· —", rendered, "the disconnected card must not dangle an empty speed pill")
            self.assertNotIn("xhigh", rendered)

        connected = strip_ansi(
            "\n".join(
                render_hero_input_card(
                    provider="gemini", model="gemini-3.6-flash", connected=True, color=False, width=80
                )
            )
        )
        self.assertIn("gemini-3.6-flash", connected)
        self.assertNotIn("(gemini)", connected)
        self.assertIn("xhigh", connected)


class TestDeveloperLightPolishParity(unittest.TestCase):
    def test_css_syntax_highlighting(self):
        from ayascode_tui import highlight_code_syntax, GoldTheme, Colors, strip_ansi
        old_enabled = Colors._enabled
        Colors._enabled = True
        try:
            line_comment = "/* responsive container */"
            hl_comment = highlight_code_syntax(line_comment, lang="css")
            self.assertIn(Colors.DIM, hl_comment)
            self.assertEqual(strip_ansi(hl_comment), line_comment)

            line_prop = "    background-color: #ffcc00; display: flex;"
            hl_prop = highlight_code_syntax(line_prop, lang="css")
            self.assertIn(GoldTheme.GOLD_LIGHT, hl_prop)
            self.assertIn(Colors.CYAN, hl_prop)
            self.assertIn(GoldTheme.ACCENT, hl_prop)
            self.assertEqual(strip_ansi(hl_prop), line_prop)

            line_sel = ".card:hover { border: 1px solid #333; }"
            hl_sel = highlight_code_syntax(line_sel, lang="css")
            self.assertIn(GoldTheme.GOLD, hl_sel)
            self.assertIn(GoldTheme.ACCENT, hl_sel)
            self.assertEqual(strip_ansi(hl_sel), line_sel)
        finally:
            Colors._enabled = old_enabled

    def test_json_syntax_highlighting(self):
        from ayascode_tui import highlight_code_syntax, GoldTheme, Colors, strip_ansi
        old_enabled = Colors._enabled
        Colors._enabled = True
        try:
            line_json = '  "model": "gemini-3.6-flash", "count": 42, "active": true'
            hl_json = highlight_code_syntax(line_json, lang="json")
            self.assertIn(GoldTheme.GOLD_LIGHT, hl_json)
            self.assertIn(Colors.GREEN, hl_json)
            self.assertIn(Colors.CYAN, hl_json)
            self.assertIn(GoldTheme.ACCENT, hl_json)
            self.assertEqual(strip_ansi(hl_json), line_json)
        finally:
            Colors._enabled = old_enabled

    def test_code_window_tab_expansion(self):
        from ayascode_tui import format_markdown, strip_ansi, BoxChars, Colors
        old_enabled = Colors._enabled
        Colors._enabled = True
        try:
            snippet = "```python\ndef test():\n\treturn True\n```"
            rendered = format_markdown(snippet, width=60)
            plain = strip_ansi(rendered)
            b = BoxChars.get()
            self.assertIn(b.tl, plain)
            self.assertIn(b.br, plain)
            self.assertIn("return True", plain)
            # Verify rows are uniform width and don't spill
            for r in plain.splitlines():
                self.assertEqual(len(r), 60)
        finally:
            Colors._enabled = old_enabled

    def test_markdown_alert_badges_and_links(self):
        from ayascode_tui import format_markdown, GoldTheme, Colors
        old_enabled = Colors._enabled
        Colors._enabled = True
        try:
            note_md = "> [!NOTE] Bu bir sistem bilgilendirmesidir."
            formatted_note = format_markdown(note_md, width=60)
            self.assertIn("[Bilgi]", formatted_note)
            self.assertIn(GoldTheme.BORDER, formatted_note)

            tip_md = "> [!TIP] Performans ipucu"
            formatted_tip = format_markdown(tip_md, width=60)
            self.assertIn("[İpucu]", formatted_tip)

            link_md = "Daha fazla bilgi için [AyasCode](https://ayascode.dev) adresini ziyaret edin."
            formatted_link = format_markdown(link_md, width=70)
            self.assertIn(GoldTheme.ACCENT, formatted_link)
            self.assertIn("https://ayascode.dev", formatted_link)
        finally:
            Colors._enabled = old_enabled

    def test_render_diff_box_gold_theme_styling(self):
        from ayascode_tui import render_diff_box, GoldTheme, Colors
        old_enabled = Colors._enabled
        Colors._enabled = True
        try:
            diff_sample = "--- a/test.py\n+++ b/test.py\n@@ -1,1 +1,2 @@\n-old\n+new\n"
            rendered = render_diff_box(diff_sample, width=60)
            self.assertIn(GoldTheme.ACCENT, rendered)
            self.assertIn(GoldTheme.BORDER, rendered)
            self.assertIn("+1 / -1", rendered)
        finally:
            Colors._enabled = old_enabled


class TestLightPolishAndHtmlQA(unittest.TestCase):
    """QA verification: HTML file output integrity and subtle gold UI beautification."""

    def test_html_file_workspace_write_and_read_integrity(self):
        """Verifies workspace tool operations write pristine HTML without ANSI or TUI artifacts."""
        import tempfile
        from pathlib import Path
        from ayascode_workspace import write_file, read_file

        html_sample = (
            "<!DOCTYPE html>\n"
            "<html lang=\"tr\">\n"
            "<head>\n"
            "  <meta charset=\"UTF-8\">\n"
            "  <title>AyasCode Test Çıktısı</title>\n"
            "  <style>\n"
            "    body { background: #000; color: #ffd700; font-family: sans-serif; }\n"
            "  </style>\n"
            "</head>\n"
            "<body>\n"
            "  <h1>Başarılı</h1>\n"
            "  <p>Türkçe karakter testi: ığüşöç İĞÜŞÖÇ</p>\n"
            "</body>\n"
            "</html>\n"
        )
        with tempfile.TemporaryDirectory() as tmpdir:
            target = Path(tmpdir) / "output.html"
            res = write_file(str(target), html_sample)
            self.assertTrue(res.get("success"), f"write_file failed: {res}")

            # Read raw bytes to verify zero ANSI escape sequences
            raw_bytes = target.read_bytes()
            self.assertNotIn(b"\x1b[", raw_bytes, "HTML file on disk must not contain ANSI escape codes")

            # Read raw text from disk to verify byte-for-byte exactness
            disk_text = target.read_text(encoding="utf-8")
            self.assertEqual(disk_text, html_sample, "HTML file content on disk must be preserved byte-for-byte")

            # Workspace read_file tool returns numbered lines for LLM context
            read_res = read_file(str(target))
            self.assertTrue(read_res.get("success"), f"read_file failed: {read_res}")
            self.assertIn("1: <!DOCTYPE html>", read_res.get("content", ""))

    def test_syntax_highlighting_preserves_plain_text_identity(self):
        """Ensures all syntax highlighters never alter or corrupt the underlying characters."""
        from ayascode_tui import highlight_code_syntax, strip_ansi, Colors
        old_enabled = Colors._enabled
        Colors._enabled = True
        try:
            samples = {
                "html": [
                    "<!DOCTYPE html>",
                    "<div class=\"container\" id=\"app\" data-value=100>",
                    "  <!-- Birinci yorum satırı: Türkçe karakterler ığüşöç -->",
                    "  <span>Metin &amp; 'etiketler'</span>",
                    "</div>",
                ],
                "css": [
                    "/* Tema stili */",
                    ":root { --gold-primary: #ffcc00; }",
                    ".header > h1.title { font-size: 24px; color: #fff !important; }",
                    "#main-content { display: flex; flex-direction: column; }",
                ],
                "json": [
                    "{\n  \"model\": \"gemini-3.6-flash\",\n  \"active\": true,\n  \"ports\": [8080, 443]\n}",
                ],
                "python": [
                    "def selamla(isim: str = 'Dünya') -> str:",
                    "    # Türkçe açıklama",
                    "    return f'Merhaba, {isim}!'",
                ],
            }
            for lang, lines in samples.items():
                for line in lines:
                    highlighted = highlight_code_syntax(line, lang=lang)
                    self.assertEqual(
                        strip_ansi(highlighted),
                        line,
                        f"Syntax highlighting for {lang} corrupted text content: {line!r}",
                    )
        finally:
            Colors._enabled = old_enabled

    def test_code_window_formatting_exact_box_geometry(self):
        """Verifies code windows keep exact rectangular bounds without horizontal overflow."""
        from ayascode_tui import format_markdown, strip_ansi, BoxChars, Colors
        old_enabled = Colors._enabled
        Colors._enabled = True
        try:
            b = BoxChars.get()
            snippet = (
                "```html\n"
                "<!DOCTYPE html>\n"
                "<html>\n"
                "\t<head><title>Tab Test</title></head>\n"
                "\t<body>\n"
                "\t\t<p>Genişlik sınır testi</p>\n"
                "\t</body>\n"
                "</html>\n"
                "```"
            )
            for test_width in (50, 70, 90):
                formatted = format_markdown(snippet, width=test_width)
                lines = [strip_ansi(l) for l in formatted.splitlines() if l.strip()]
                self.assertGreater(len(lines), 3)
                # First line is top border with language badge
                self.assertTrue(lines[0].startswith(b.tl), f"Top line must start with {b.tl}")
                self.assertTrue(lines[0].endswith(b.tr), f"Top line must end with {b.tr}")
                self.assertEqual(len(lines[0]), test_width)
                # Last line is bottom border
                self.assertTrue(lines[-1].startswith(b.bl), f"Bottom line must start with {b.bl}")
                self.assertTrue(lines[-1].endswith(b.br), f"Bottom line must end with {b.br}")
                self.assertEqual(len(lines[-1]), test_width)
                # Body lines must all be exact width
                for line in lines[1:-1]:
                    self.assertEqual(
                        len(line),
                        test_width,
                        f"Line '{line}' has width {len(line)} != expected {test_width}",
                    )
        finally:
            Colors._enabled = old_enabled

    def test_split_provider_model_matrix(self):
        """Verifies split_provider_model handles various provider/model naming formats."""
        from ayascode_tui import split_provider_model

        test_cases = [
            ("gemini", "gemini-3.6-flash", ("", "gemini-3.6-flash")),
            ("Gemini", "gemini-2.5", ("", "gemini-2.5")),
            ("deepseek", "deepseek-coder-v2", ("", "deepseek-coder-v2")),
            ("anthropic", "claude-3-7-sonnet", ("anthropic", "claude-3-7-sonnet")),
            ("openai", "gpt-4o", ("openai", "gpt-4o")),
            ("groq", "llama-3.3-70b-versatile", ("groq", "llama-3.3-70b-versatile")),
            ("", "test-model", ("", "test-model")),
            ("custom", "", ("custom", "")),
            (None, "gpt-4", ("", "gpt-4")),
            ("openai", None, ("openai", "")),
        ]
        for prov, model, expected in test_cases:
            result = split_provider_model(prov, model)
            self.assertEqual(
                result,
                expected,
                f"split_provider_model({prov!r}, {model!r}) produced {result!r}, expected {expected!r}",
            )

    def test_status_bar_narrow_and_wide_terminals(self):
        """Verifies ChatViewport status line renders without crashing across terminal dimensions."""
        from ayascode_tui import strip_ansi

        cfg = Config(provider="gemini", model="gemini-3.6-flash", mode="build")
        vp = ChatViewport(config=cfg, theme_name="gold")
        try:
            for width in (40, 60, 80, 120):
                buf = io.StringIO()
                with patch.object(vp, "_term_size", return_value=(width, 24)), patch("ayascode_tui.sys.stdout", buf):
                    vp.is_streaming = True
                    vp.render()
                    vp.is_streaming = False
                    vp.render()
                rendered = strip_ansi(buf.getvalue())
                self.assertIn("gemini-3.6-flash", rendered)
        finally:
            vp.cleanup()

    def test_diff_box_empty_and_valid_formatting(self):
        """Verifies diff box handles empty diffs and populated diffs with gold styling."""
        from ayascode_tui import render_diff_box, GoldTheme, Colors

        old_enabled = Colors._enabled
        Colors._enabled = True
        try:
            empty_box = render_diff_box("", width=60)
            self.assertIn("Değişiklik yok", empty_box)
            self.assertIn(GoldTheme.BORDER, empty_box)

            diff_content = (
                "--- a/index.html\n"
                "+++ b/index.html\n"
                "@@ -1,2 +1,3 @@\n"
                "-<div class=\"old\">\n"
                "+<div class=\"new\">\n"
                "+<span>Eklenen satır</span>\n"
            )
            filled_box = render_diff_box(diff_content, width=70)
            self.assertIn("+2 / -1", filled_box)
            self.assertIn(GoldTheme.BORDER, filled_box)
            self.assertIn(GoldTheme.ACCENT, filled_box)
        finally:
            Colors._enabled = old_enabled


class TestVisualAuditRegressions(unittest.TestCase):
    """Defects from the user's screenshot: /model echoed into chat, duplicated
    footer on row H-1, version clipped to '1.0.', status row off the card and a
    failed turn leaving no trace in the transcript."""

    def _interactive_tui(self, inputs, seen, splash_states=None):
        from contextlib import nullcontext
        from ayascode_tui import get_active_viewport

        class InteractiveTUI:
            simple = False

            def __init__(self):
                self.inputs = iter(inputs)

            def is_interactive(self):
                return True

            def screen_session(self, enabled=True):
                return nullcontext()

            def render_header(self, **kwargs):
                return ""

            def render_footer(self, **kwargs):
                return ""

            def prompt_select(self, *args, **kwargs):
                return None

            def get_input(self, **kwargs):
                if splash_states is not None:
                    splash_states.append(kwargs.get("splash"))
                val = next(self.inputs)
                if val == "/exit":
                    vp = get_active_viewport()
                    seen.append(list(vp.messages) if vp else None)
                return val

        return InteractiveTUI()

    def test_bottom_bar_never_writes_last_column(self):
        from ayascode_base import VERSION
        from ayascode_tui import render_bottom_bar, strip_ansi

        for cols in (50, 80, 191):
            bar = strip_ansi(render_bottom_bar(cwd="C:\\Windows\\System32", width=cols, branch=""))
            self.assertEqual(len(bar), cols - 1)
            self.assertTrue(bar.endswith(VERSION))

    def test_viewport_clears_spacer_row_and_aligns_status_with_card(self):
        from ayascode_base import VERSION
        from ayascode_tui import strip_ansi

        cfg = Config(provider="gemini", model="gemini-3.6-flash")
        vp = ChatViewport(config=cfg, theme_name="gold")
        try:
            vp._term_size = lambda: (100, 30)
            buf = io.StringIO()
            with patch("sys.stdout", buf):
                vp.render()
            out = buf.getvalue()
            self.assertIn("\033[29;1H\033[2K", out, "row H-1 must be cleared")
            status_seg = out.split("\033[25;1H\033[2K", 1)[1].split("\033[26;1H", 1)[0]
            status = strip_ansi(status_seg)
            card_pad = max(1, (100 - compute_responsive_card_width(100)) // 2)
            self.assertTrue(status.startswith(" " * (card_pad + 1) + "["), repr(status))
            footer = strip_ansi(out.split("\033[30;1H\033[2K", 1)[1])
            self.assertIn(VERSION, footer)
        finally:
            vp.cleanup()

    def test_cancelled_slash_command_preserves_splash(self):
        from contextlib import redirect_stdout
        from ayascode import repl_loop

        splash_states = []
        tui = self._interactive_tui(["/commands", "/exit"], [], splash_states)
        cfg = Config(provider="gemini", model="gemini-3.6-flash")
        with patch("ayascode.can_use_raw_terminal", return_value=False), \
                patch("ayascode.HistoryManager") as history_type:
            history_type.return_value.load.return_value = []
            with redirect_stdout(io.StringIO()):
                repl_loop(cfg, tui=tui)

        self.assertEqual(splash_states, [True, True])

    def test_tui_visual_and_interaction_regressions(self):
        from ayascode_tui import KeyEvent, OPENCODE_LOGO_RIGHT, strip_ansi

        self.assertEqual(OPENCODE_LOGO_RIGHT[0], " " * 19)
        cfg = Config(provider="gemini", model="gemini-3.6-flash")
        viewport = ChatViewport(config=cfg, theme_name="gold")
        try:
            viewport._term_size = lambda: (42, 18)
            self.assertEqual(viewport._term_size(), (42, 18))
            viewport.add_message("\033[38;5;220m" + ("gold " * 12) + "\033[0m")
            viewport.add_message("sohbet kaydı")
            wrapped = viewport._wrapped_messages(12)
            self.assertTrue(any("\033[38;5;220m" in line for line in wrapped))
            self.assertTrue(all(len(strip_ansi(line)) <= 12 for line in wrapped))

            result, painted = TestChatScrollingParity()._drive(
                viewport,
                [KeyEvent("char", "/"), KeyEvent("esc"), KeyEvent("char", "x"), KeyEvent("esc"), KeyEvent("enter")],
                cols=42,
                rows=18,
            )
            self.assertEqual(result, "")
            self.assertIn("sohbet kaydı", strip_ansi(painted))

            cfg.mode = "build"
            _, painted = TestChatScrollingParity()._drive(
                viewport,
                [KeyEvent("tab"), KeyEvent("enter")],
                cols=42,
                rows=18,
                config=cfg,
            )
            self.assertEqual(cfg.mode, "plan")
            self.assertIn("PLAN", strip_ansi(painted))
        finally:
            viewport.cleanup()

    def test_unexpected_errors_leave_transcript_trace(self):
        from ayascode import execute_turn
        from ayascode_context import ConversationManager

        class InteractiveTUI:
            simple = False

            def is_interactive(self):
                return True

        cfg = Config(provider="gemini", model="gemini-3.6-flash")
        conversation = ConversationManager(cfg)
        provider = MagicMock()
        provider.chat.side_effect = RuntimeError("unexpected failure")
        viewport = ChatViewport(config=cfg, theme_name="gold")
        try:
            with patch("ayascode.create_provider", return_value=provider), \
                    patch("ayascode.can_use_raw_terminal", return_value=False), \
                    patch("ayascode._restore_connect_splash"), \
                    patch("sys.stdout", io.StringIO()):
                self.assertFalse(execute_turn("hello", cfg, conversation, [], tui=InteractiveTUI()))
            self.assertTrue(any("Beklenmeyen Hata" in message for message in viewport.messages))
        finally:
            viewport.cleanup()

    def test_slash_commands_are_not_echoed_into_transcript(self):
        from ayascode import repl_loop
        from ayascode_providers import ProviderError

        seen: list = []
        from contextlib import redirect_stdout

        cfg = Config(provider="gemini", model="gemini-3.6-flash")
        provider = MagicMock()
        provider.chat.side_effect = ProviderError("Unauthorized", status_code=401)
        tui = self._interactive_tui(["/model", "selam", "/model", "/exit"], seen)
        with patch("ayascode.can_use_raw_terminal", return_value=True), \
                patch.object(Config, "is_connected", return_value=True), \
                patch.object(Config, "has_api_key", return_value=True, create=True), \
                patch("ayascode.create_provider", return_value=provider), \
                patch("ayascode.show_notice_centered"), \
                patch("ayascode._model_picker_options", return_value=([], [])), \
                patch("ayascode.HistoryManager") as history_type:
            history_type.return_value.load.return_value = []
            with redirect_stdout(io.StringIO()):
                try:
                    repl_loop(cfg, tui=tui)
                except StopIteration:
                    pass
        self.assertTrue(seen and seen[0] is not None)
        plain = [re.sub(r"\x1b\[[0-9;]*m", "", m) for m in seen[0]]
        self.assertFalse(any("/model" in m for m in plain), plain)
        self.assertTrue(any("selam" in m for m in plain))
        self.assertTrue(any(m.startswith("\u2717 ") for m in plain), f"failed turn must leave a trace: {plain}")

    def test_wrapped_messages_does_not_emit_phantom_line_on_trailing_ansi_reset(self):
        from ayascode_tui import ChatViewport, visible_len

        viewport = ChatViewport(theme_name="gold")
        try:
            # 10 visible characters wrapped in SGR + RESET at exact width=10
            viewport.messages = ["\033[36m1234567890\033[0m"]
            wrapped = viewport._wrapped_messages(10)
            self.assertEqual(len(wrapped), 1, wrapped)
            self.assertEqual(visible_len(wrapped[0]), 10)
        finally:
            viewport.cleanup()

    def test_narrow_terminal_splash_and_unified_card_stay_within_bounds(self):
        from ayascode_tui import render_opencode_splash, render_unified_input_card, visible_len

        cfg = Config(provider="gemini", model="gemini-3.6-flash", mode="build")
        for cols in (34, 42):
            card_lines = render_unified_input_card(
                prompt_text="uzun bir girdi metni dar terminalde",
                mode="build",
                provider="gemini",
                model="gemini-3.6-flash",
                width=cols,
                connected=True,
                color=True,
            )
            self.assertTrue(all(visible_len(line) <= cols for line in card_lines), [visible_len(l) for l in card_lines])
            splash_lines = render_opencode_splash(config=cfg, width=cols, height=18, color=True).splitlines()
            self.assertTrue(all(visible_len(line) <= cols for line in splash_lines), [visible_len(l) for l in splash_lines])

    def test_viewport_ctrl_p_toggles_and_enter_on_args_hint_closes_palette(self):
        from ayascode_tui import ChatViewport, KeyEvent, strip_ansi

        viewport = ChatViewport(theme_name="gold")
        try:
            for idx in range(6):
                viewport.add_message(f"satır {idx}: sohbet geçmişi")
            # 1. Enter on /mode (has args_hint) completes '/mode ' and closes the palette, restoring transcript
            result, painted = TestChatScrollingParity()._drive(
                viewport,
                [
                    KeyEvent("char", "/"),
                    KeyEvent("char", "m"),
                    KeyEvent("char", "o"),
                    KeyEvent("char", "d"),
                    KeyEvent("char", "e"),
                    KeyEvent("enter"),
                    KeyEvent("char", "p"),
                    KeyEvent("char", "l"),
                    KeyEvent("char", "a"),
                    KeyEvent("char", "n"),
                    KeyEvent("enter"),
                ],
                cols=78,
                rows=22,
            )
            self.assertEqual(result, "/mode plan")
            self.assertIn("sohbet geçmişi", strip_ansi(painted))

            # 2. Ctrl+P opens and second Ctrl+P closes the palette and restores transcript
            result2, painted2 = TestChatScrollingParity()._drive(
                viewport,
                [
                    KeyEvent("ctrl_p"),
                    KeyEvent("ctrl_p"),
                    KeyEvent("esc"),
                    KeyEvent("enter"),
                ],
                cols=78,
                rows=22,
            )
            self.assertEqual(result2, "")
            self.assertIn("sohbet geçmişi", strip_ansi(painted2))
        finally:
            viewport.cleanup()

    def test_workspace_tool_names_render_localized_block_titles(self):
        from ayascode import TurnDisplay
        from ayascode_tui import block_tool_title, render_block_tool, strip_ansi

        write_block = strip_ansi(
            render_block_tool(title=block_tool_title("write_file", "path='src/app.py'"), status="done")
        )
        replace_block = strip_ansi(
            render_block_tool(title=block_tool_title("replace_text", "path='src/app.py'"), status="done")
        )
        self.assertIn("# Yazıldı src/app.py", write_block)
        self.assertIn("← Düzenlendi src/app.py", replace_block)

        cfg = Config(provider="gemini", model="gemini-3.6-flash", mode="build")
        viewport = ChatViewport(config=cfg, theme_name="gold")
        try:
            with patch("ayascode_tui.sys.stdout", io.StringIO()):
                display = TurnDisplay(cfg, use_viewport=True)
                display.show_tool_start("write_file", "path='src/app.py'")
                display.show_tool_end("write_file", "src/app.py yazıldı")
                display.show_tool_start("replace_text", "path='src/app.py'")
                display.show_tool_end("replace_text", "src/app.py güncellendi")
            plain_msgs = [strip_ansi(m) for m in viewport.messages]
            self.assertTrue(any("# Yazıldı src/app.py" in m for m in plain_msgs), plain_msgs)
            self.assertTrue(any("← Düzenlendi src/app.py" in m for m in plain_msgs), plain_msgs)
        finally:
            viewport.cleanup()


if __name__ == "__main__":
    unittest.main()



