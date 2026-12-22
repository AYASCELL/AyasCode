import io
import json
import os
import pathlib
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from ayascode_config import PROVIDERS, Config
from ayascode_providers import (
    OpenAICompatibleProvider,
    create_provider,
    fetch_commandcode_models,
)


class TestCommandCodeProviderEntry(unittest.TestCase):
    def test_registered(self):
        self.assertIn("commandcode", PROVIDERS)

    def test_openai_compatible(self):
        info = PROVIDERS["commandcode"]
        self.assertEqual(info["type"], "openai")
        self.assertEqual(info["url"], "https://api.commandcode.ai/provider/v1")
        self.assertEqual(info["env"], "COMMANDCODE_API_KEY")
        self.assertTrue(info["key"])
        self.assertTrue(info["model"])

    def test_default_model_documented(self):
        self.assertEqual(PROVIDERS["commandcode"]["model"], "deepseek/deepseek-v4-flash")


class TestCommandCodeApiKey(unittest.TestCase):
    def setUp(self):
        for var in ("COMMANDCODE_API_KEY", "CMD_API_KEY"):
            os.environ.pop(var, None)
        import tempfile
        import pathlib
        self.tmp = pathlib.Path(tempfile.mkdtemp()) / "config.json"
        self.cfg = Config(provider="commandcode", config_file=self.tmp)

    def test_primary_env(self):
        os.environ["COMMANDCODE_API_KEY"] = "cmd-primary"
        try:
            self.assertEqual(self.cfg.get_api_key("commandcode"), "cmd-primary")
            self.assertTrue(self.cfg.has_api_key("commandcode"))
        finally:
            os.environ.pop("COMMANDCODE_API_KEY", None)

    def test_alias_env(self):
        os.environ["CMD_API_KEY"] = "cmd-alias"
        try:
            self.assertEqual(self.cfg.get_api_key("commandcode"), "cmd-alias")
        finally:
            os.environ.pop("CMD_API_KEY", None)

    def test_saved_key_fallback(self):
        self.cfg.set_api_key("saved-key", "commandcode")
        self.assertEqual(self.cfg.get_api_key("commandcode"), "saved-key")

    def test_primary_env_takes_precedence_over_alias(self):
        os.environ["COMMANDCODE_API_KEY"] = "primary-key"
        os.environ["CMD_API_KEY"] = "alias-key"
        try:
            self.assertEqual(self.cfg.get_api_key("commandcode"), "primary-key")
        finally:
            os.environ.pop("COMMANDCODE_API_KEY", None)
            os.environ.pop("CMD_API_KEY", None)

    def test_alias_env_takes_precedence_over_saved_key(self):
        self.cfg.set_api_key("saved-key", "commandcode")
        os.environ["CMD_API_KEY"] = "alias-key"
        try:
            self.assertEqual(self.cfg.get_api_key("commandcode"), "alias-key")
        finally:
            os.environ.pop("CMD_API_KEY", None)

    def test_has_api_key_true_with_alias_only(self):
        os.environ["CMD_API_KEY"] = "alias-key"
        try:
            self.assertTrue(self.cfg.has_api_key("commandcode"))
        finally:
            os.environ.pop("CMD_API_KEY", None)

    def test_missing_key_error_hint(self):
        provider = OpenAICompatibleProvider(self.cfg)
        with self.assertRaises(Exception) as cm:
            provider.chat([{"role": "user", "content": "hi"}])
        self.assertIn("COMMANDCODE_API_KEY", str(cm.exception))

    def test_set_provider_resets_default_model(self):
        self.cfg.set_provider("commandcode")
        self.assertEqual(self.cfg.provider, "commandcode")
        self.assertEqual(self.cfg.model, PROVIDERS["commandcode"]["model"])


class TestCommandCodeChatRequest(unittest.TestCase):
    def _make_config(self):
        import tempfile
        import pathlib
        tmp = pathlib.Path(tempfile.mkdtemp()) / "config.json"
        cfg = Config(provider="commandcode", config_file=tmp)
        cfg.keys["commandcode"] = "test-key"
        return cfg

    def test_endpoint_and_auth_header(self):
        cfg = self._make_config()
        provider = OpenAICompatibleProvider(cfg)
        sse = (
            'data: {"choices": [{"delta": {"content": "merhaba"}, "finish_reason": null}]}\n\n'
            "data: [DONE]\n\n"
        ).encode("utf-8")

        captured = {}

        class FakeStream:
            def __init__(self, payload):
                self._lines = payload.splitlines(keepends=True)

            def __iter__(self):
                return iter(self._lines)

            def close(self):
                pass

        def fake_urlopen(req, timeout=120):
            captured["url"] = req.full_url
            captured["auth"] = req.get_header("Authorization")
            captured["payload"] = json.loads(req.data.decode("utf-8"))
            return FakeStream(sse)

        with patch("ayascode_providers.urllib.request.urlopen", side_effect=fake_urlopen):
            resp = provider.chat([{"role": "user", "content": "ping"}])

        self.assertEqual(captured["url"], "https://api.commandcode.ai/provider/v1/chat/completions")
        self.assertEqual(captured["auth"], "Bearer test-key")
        self.assertEqual(captured["payload"]["model"], cfg.model)
        self.assertEqual(resp.text, "merhaba")

    def test_factory_returns_openai_compatible(self):
        cfg = self._make_config()
        self.assertIsInstance(create_provider(cfg), OpenAICompatibleProvider)

    def test_test_connection_success(self):
        cfg = self._make_config()
        provider = OpenAICompatibleProvider(cfg)
        with patch.object(
            OpenAICompatibleProvider, "chat",
            return_value=MagicMock(text="ok", tool_calls=[], finish_reason="stop", duration=0.1),
        ):
            ok, msg, latency = provider.test_connection()
        self.assertTrue(ok)
        self.assertIsInstance(latency, float)

    def test_test_connection_failure(self):
        cfg = self._make_config()
        provider = OpenAICompatibleProvider(cfg)
        from ayascode_providers import ProviderError
        with patch.object(
            OpenAICompatibleProvider, "chat",
            side_effect=ProviderError("HTTP 401: Invalid API Key", status_code=401),
        ):
            ok, msg, latency = provider.test_connection()
        self.assertFalse(ok)
        self.assertIn("401", msg)
        self.assertIsInstance(latency, float)

    def test_tool_calling_stream_reconstruction(self):
        cfg = self._make_config()
        provider = OpenAICompatibleProvider(cfg)
        chunk1 = {
            "choices": [{
                "delta": {
                    "tool_calls": [{
                        "index": 0,
                        "id": "call_abc",
                        "function": {"name": "read_file", "arguments": '{"path":'},
                    }]
                },
                "finish_reason": None,
            }]
        }
        chunk2 = {
            "choices": [{
                "delta": {
                    "tool_calls": [{
                        "index": 0,
                        "function": {"arguments": ' "test.txt"}'},
                    }]
                },
                "finish_reason": "tool_calls",
            }]
        }
        sse = f"data: {json.dumps(chunk1)}\n\ndata: {json.dumps(chunk2)}\n\ndata: [DONE]\n\n".encode("utf-8")

        class FakeStream:
            def __init__(self, payload):
                self._lines = payload.splitlines(keepends=True)

            def __iter__(self):
                return iter(self._lines)

            def close(self):
                pass

        with patch("ayascode_providers.urllib.request.urlopen", return_value=FakeStream(sse)):
            resp = provider.chat([{"role": "user", "content": "read test.txt"}])

        self.assertEqual(resp.finish_reason, "tool_calls")
        self.assertEqual(len(resp.tool_calls), 1)
        self.assertEqual(resp.tool_calls[0].name, "read_file")
        self.assertEqual(resp.tool_calls[0].arguments, {"path": "test.txt"})

    def test_gemini_thought_signature_survives_tool_history_round_trip(self):
        from ayascode_context import ConversationManager

        cfg = Config(provider="gemini", config_file=pathlib.Path(tempfile.mkdtemp()) / "config.json")
        cfg.model = "gemini-3.6-flash"
        cfg.keys["gemini"] = "test-key"
        provider = OpenAICompatibleProvider(cfg)
        signature = "opaque-google-signature"
        first_chunk = {
            "choices": [{
                "delta": {
                    "tool_calls": [{
                        "index": 0,
                        "id": "call_gemini",
                        "function": {"name": "read_file", "arguments": '{"path":"a.py"}'},
                        "extra_content": {"google": {"thought_signature": signature}},
                    }]
                },
                "finish_reason": "tool_calls",
            }]
        }
        text_chunk = {"choices": [{"delta": {"content": "Done"}, "finish_reason": "stop"}]}

        class FakeStream:
            def __init__(self, chunks):
                self._lines = b"".join(
                    f"data: {json.dumps(chunk)}\n\n".encode("utf-8") for chunk in chunks
                ) + b"data: [DONE]\n\n"

            def __iter__(self):
                return iter(self._lines.splitlines(keepends=True))

            def close(self):
                pass

        captured_payloads = []

        def fake_urlopen(req, timeout=120):
            captured_payloads.append(json.loads(req.data.decode("utf-8")))
            chunk = first_chunk if len(captured_payloads) == 1 else text_chunk
            return FakeStream([chunk])

        conversation = ConversationManager(cfg)
        conversation.add_user("Read a.py")
        with patch("ayascode_providers.urllib.request.urlopen", side_effect=fake_urlopen):
            response = provider.chat(conversation.get_messages(), tools=[{"name": "read_file"}])
            conversation.add_assistant(response.text, response.tool_calls)
            conversation.add_tool_result("call_gemini", "read_file", {"success": True})
            provider.chat(conversation.get_messages(), tools=[{"name": "read_file"}])

        self.assertEqual(response.tool_calls[0].to_dict()["extra_content"], {
            "google": {"thought_signature": signature}
        })
        assistant_msg = next(
            msg for msg in captured_payloads[1]["messages"]
            if msg.get("role") == "assistant" and msg.get("tool_calls")
        )
        self.assertEqual(
            assistant_msg["tool_calls"][0]["extra_content"]["google"]["thought_signature"],
            signature,
        )

    def test_base_url_override(self):
        cfg = self._make_config()
        cfg.set_base_url("https://my-proxy.internal/v1")
        provider = OpenAICompatibleProvider(cfg)
        captured = {}

        class FakeStream:
            def __iter__(self):
                return iter([b'data: {"choices": [{"delta": {"content": "ok"}}]}\n\n', b"data: [DONE]\n\n"])

            def close(self):
                pass

        def fake_urlopen(req, timeout=120):
            captured["url"] = req.full_url
            return FakeStream()

        with patch("ayascode_providers.urllib.request.urlopen", side_effect=fake_urlopen):
            provider.chat([{"role": "user", "content": "ping"}])

        self.assertEqual(captured["url"], "https://my-proxy.internal/v1/chat/completions")

    def test_http_error_bubbles_as_provider_error(self):
        cfg = self._make_config()
        provider = OpenAICompatibleProvider(cfg)
        import urllib.error
        error_file = io.BytesIO(b'{"error": {"message": "Invalid API key provided"}}')
        http_err = urllib.error.HTTPError("https://api.commandcode.ai/provider/v1/chat/completions", 401, "Unauthorized", {}, error_file)

        from ayascode_providers import ProviderError
        try:
            with patch("ayascode_providers.urllib.request.urlopen", side_effect=http_err):
                with self.assertRaises(ProviderError) as cm:
                    provider.chat([{"role": "user", "content": "hi"}])
            self.assertEqual(cm.exception.status_code, 401)
            self.assertIn("Invalid API key provided", str(cm.exception))
        finally:
            http_err.close()


class TestFetchCommandCodeModels(unittest.TestCase):
    def test_parses_models_list(self):
        body = json.dumps({"data": [{"id": "deepseek/deepseek-v4-flash"}, {"id": "x/y"}]}).encode()

        class FakeResp:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self):
                return body

        with patch("ayascode_providers.urllib.request.urlopen", return_value=FakeResp()):
            models = fetch_commandcode_models(api_key="k")
        self.assertEqual(models, ["deepseek/deepseek-v4-flash", "x/y"])

    def test_failure_returns_empty(self):
        with patch("ayascode_providers.urllib.request.urlopen", side_effect=Exception("down")):
            self.assertEqual(fetch_commandcode_models(api_key="k"), [])

    def test_hits_models_endpoint(self):
        seen = {}

        class FakeResp:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self):
                return b'{"data": []}'

        def fake_urlopen(req, timeout=15):
            seen["url"] = req.full_url
            return FakeResp()

        with patch("ayascode_providers.urllib.request.urlopen", side_effect=fake_urlopen):
            fetch_commandcode_models()
        self.assertEqual(seen["url"], "https://api.commandcode.ai/provider/v1/models")

    def test_passes_auth_header_when_key_given(self):
        seen = {}

        class FakeResp:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self):
                return b'{"data": []}'

        def fake_urlopen(req, timeout=15):
            seen["auth"] = req.get_header("Authorization")
            return FakeResp()

        with patch("ayascode_providers.urllib.request.urlopen", side_effect=fake_urlopen):
            fetch_commandcode_models(api_key="secret-123")
        self.assertEqual(seen["auth"], "Bearer secret-123")

    def test_omits_auth_header_when_key_empty(self):
        seen = {}

        class FakeResp:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self):
                return b'{"data": []}'

        def fake_urlopen(req, timeout=15):
            seen["auth"] = req.get_header("Authorization")
            return FakeResp()

        with patch("ayascode_providers.urllib.request.urlopen", side_effect=fake_urlopen):
            fetch_commandcode_models(api_key="")
        self.assertIsNone(seen["auth"])

    def test_custom_base_url(self):
        seen = {}

        class FakeResp:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self):
                return b'{"data": []}'

        def fake_urlopen(req, timeout=15):
            seen["url"] = req.full_url
            return FakeResp()

        with patch("ayascode_providers.urllib.request.urlopen", side_effect=fake_urlopen):
            fetch_commandcode_models(base_url="https://proxy.example.com/v1")
        self.assertEqual(seen["url"], "https://proxy.example.com/v1/models")

    def test_filters_invalid_items(self):
        payload = json.dumps({"data": [{"id": "model-a"}, "invalid", {"other": 1}, {"id": "model-b"}]}).encode()

        class FakeResp:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self):
                return payload

        with patch("ayascode_providers.urllib.request.urlopen", return_value=FakeResp()):
            models = fetch_commandcode_models(api_key="k")
        self.assertEqual(models, ["model-a", "model-b"])

    def test_malformed_json_returns_empty(self):
        class FakeResp:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self):
                return b"not-valid-json"

        with patch("ayascode_providers.urllib.request.urlopen", return_value=FakeResp()):
            models = fetch_commandcode_models(api_key="k")
        self.assertEqual(models, [])


class TestCommandCodeFlows(unittest.TestCase):
    def test_doctor_lists_commandcode(self):
        import tempfile
        import pathlib
        from ayascode import run_doctor
        tmp = pathlib.Path(tempfile.mkdtemp()) / "config.json"
        cfg = Config(provider="commandcode", config_file=tmp)
        buf = io.StringIO()
        with redirect_stdout(buf):
            run_doctor(cfg)
        out = buf.getvalue()
        self.assertIn("commandcode", out.lower())
        self.assertIn("COMMANDCODE_API_KEY", out)

    def test_cli_accepts_commandcode_provider_flag(self):
        import tempfile
        import pathlib
        from ayascode import main
        tmp = pathlib.Path(tempfile.mkdtemp()) / "config.json"
        cfg = Config(provider="", model="", config_file=tmp)
        with patch("ayascode.Config.load", return_value=cfg):
            with patch("ayascode.repl_loop") as mock_repl:
                buf = io.StringIO()
                with redirect_stdout(buf):
                    rc = main(["--provider", "commandcode", "--model", "deepseek/deepseek-v4-flash",
                               "--doctor"])
        self.assertEqual(rc, 0)
        self.assertEqual(cfg.provider, "commandcode")
        self.assertFalse(mock_repl.called)

    def test_connect_provider_order_places_commandcode_first(self):
        popular = ["commandcode", "openrouter", "openai", "anthropic", "gemini", "groq", "deepseek", "mistral", "xai", "ollama", "custom"]
        sorted_provs = sorted(PROVIDERS.keys(), key=lambda p: (0 if p in popular else 1, popular.index(p) if p in popular else p))
        self.assertEqual(sorted_provs[0], "commandcode")

    def test_connect_wizard_noninteractive_commandcode(self):
        import tempfile
        import pathlib
        from ayascode import run_connect_wizard
        from ayascode_context import ConversationManager
        from ayascode_tui import get_tui

        tmp = pathlib.Path(tempfile.mkdtemp()) / "config.json"
        cfg = Config(provider="openai", config_file=tmp)
        tui = get_tui(force_simple=True)
        conv = ConversationManager(cfg)

        inputs = iter(["commandcode", "my-secret-key", "deepseek/deepseek-v4-flash"])

        with patch("builtins.input", side_effect=lambda *a: next(inputs)):
            with patch("ayascode.fetch_commandcode_models", return_value=["deepseek/deepseek-v4-flash", "custom/fast"]):
                with patch("ayascode.create_provider") as mock_create:
                    mock_prov = MagicMock()
                    mock_prov.test_connection.return_value = (True, "OK", 0.05)
                    mock_create.return_value = mock_prov
                    buf = io.StringIO()
                    with redirect_stdout(buf):
                        run_connect_wizard(cfg, tui, conv)

        self.assertEqual(cfg.provider, "commandcode")
        self.assertEqual(cfg.get_api_key("commandcode"), "my-secret-key")
        self.assertEqual(cfg.model, "deepseek/deepseek-v4-flash")


class TestFreshProfileEmptyState(unittest.TestCase):
    def setUp(self):
        for var in ("COMMANDCODE_API_KEY", "CMD_API_KEY", "OPENAI_API_KEY", "OPENROUTER_API_KEY"):
            os.environ.pop(var, None)
        import tempfile
        import pathlib
        self.tmpdir = pathlib.Path(tempfile.mkdtemp())
        self.tmp = self.tmpdir / "config.json"

    def test_fresh_load_has_empty_provider_and_model(self):
        cfg = Config.load(custom_path=self.tmp)
        self.assertEqual(cfg.provider, "")
        self.assertEqual(cfg.model, "")
        self.assertFalse(cfg.is_connected())

    def test_explicit_empty_stays_empty(self):
        cfg = Config(provider="", model="", config_file=self.tmp)
        self.assertEqual(cfg.provider, "")
        self.assertEqual(cfg.model, "")
        self.assertFalse(cfg.is_connected())

    def test_invalid_provider_falls_back_to_empty(self):
        cfg = Config(provider="nope", config_file=self.tmp)
        self.assertEqual(cfg.provider, "")
        self.assertEqual(cfg.model, "")

    def test_explicit_provider_still_fills_default_model(self):
        cfg = Config(provider="commandcode", config_file=self.tmp)
        self.assertEqual(cfg.provider, "commandcode")
        self.assertEqual(cfg.model, PROVIDERS["commandcode"]["model"])

    def test_splash_shows_undefined_when_disconnected(self):
        from ayascode import DISCONNECTED_MSG
        from ayascode_tui import render_opencode_splash, render_header, strip_ansi
        cfg = Config.load(custom_path=self.tmp)
        is_conn = cfg.is_connected()
        self.assertFalse(is_conn)
        splash = strip_ansi(render_opencode_splash(config=cfg, width=80, height=24, color=False))
        self.assertIn(DISCONNECTED_MSG, splash)
        self.assertNotIn("deepseek/deepseek-v4-flash", splash)
        header = strip_ansi(render_header(
            mode=cfg.mode, provider=cfg.provider if is_conn else "",
            model=cfg.model if is_conn else "", connected=is_conn, width=80,
        ))
        self.assertIn(DISCONNECTED_MSG, header)

    def test_banner_shows_undefined_when_disconnected(self):
        from ayascode import DISCONNECTED_MSG, print_banner
        cfg = Config.load(custom_path=self.tmp)
        buf = io.StringIO()
        with redirect_stdout(buf):
            print_banner(cfg)
        out = buf.getvalue()
        self.assertIn(DISCONNECTED_MSG, out)
        self.assertIn("/connect", out)

    def test_doctor_reports_undefined_active(self):
        from ayascode import DISCONNECTED_MSG, run_doctor
        cfg = Config.load(custom_path=self.tmp)
        buf = io.StringIO()
        with redirect_stdout(buf):
            run_doctor(cfg)
        out = buf.getvalue()
        self.assertIn("Tanımlanmadı", out)
        self.assertIn(DISCONNECTED_MSG, out)

    def test_status_reports_undefined_when_fresh(self):
        cfg = Config.load(custom_path=self.tmp)
        self.assertEqual(cfg.provider or "Tanımlanmadı", "Tanımlanmadı")
        self.assertEqual(cfg.model or "Tanımlanmadı", "Tanımlanmadı")

    def test_status_card_shows_undefined_when_fresh(self):
        from ayascode_tui import render_status_card, strip_ansi
        cfg = Config.load(custom_path=self.tmp)
        card = strip_ansi(render_status_card(cfg, None, width=80))
        self.assertIn("Tanımlanmadı", card)

    def test_env_key_still_connects_without_persisted_provider(self):
        os.environ["COMMANDCODE_API_KEY"] = "live-key"
        try:
            cfg = Config.load(custom_path=self.tmp)
            self.assertEqual(cfg.get_api_key("commandcode"), "live-key")
            self.assertTrue(cfg.has_api_key("commandcode"))
            self.assertFalse(cfg.is_connected())
            cfg.set_provider("commandcode")
            self.assertTrue(cfg.is_connected())
        finally:
            os.environ.pop("COMMANDCODE_API_KEY", None)

    def test_old_config_with_commandcode_but_no_key_stays_disconnected(self):
        import json
        self.tmp.write_text(json.dumps({"provider": "commandcode", "model": "deepseek/deepseek-v4-flash", "mode": "build", "base_url": "", "keys": {}}), encoding="utf-8")
        cfg = Config.load(custom_path=self.tmp)
        self.assertEqual(cfg.provider, "commandcode")
        self.assertFalse(cfg.is_connected())
        self.assertEqual(cfg.get_api_key(), "")

    def test_oneshot_prompt_disconnected_fails_with_exit_code_2(self):
        from ayascode import DISCONNECTED_MSG, main
        cfg = Config.load(custom_path=self.tmp)
        with patch("ayascode.Config.load", return_value=cfg):
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = main(["-p", "test prompt"])
            out = buf.getvalue()
            self.assertEqual(rc, 2)
            self.assertIn(DISCONNECTED_MSG, out)
            self.assertIn("/connect", out)

    def test_oneshot_positional_prompt_disconnected_fails(self):
        from ayascode import DISCONNECTED_MSG, main
        cfg = Config.load(custom_path=self.tmp)
        with patch("ayascode.Config.load", return_value=cfg):
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = main(["test positional prompt"])
            out = buf.getvalue()
            self.assertEqual(rc, 2)
            self.assertIn(DISCONNECTED_MSG, out)

    def test_repl_commands_disconnected_flow(self):
        from ayascode import DISCONNECTED_MSG, repl_loop
        from ayascode_tui import get_tui
        cfg = Config.load(custom_path=self.tmp)
        tui = get_tui(force_simple=True)

        inputs = iter(["/test", "/key", "/model", "/provider", "normal prompt without connect", "/exit"])
        buf = io.StringIO()
        with patch.object(tui, "get_input", side_effect=lambda **kw: next(inputs)):
            with redirect_stdout(buf):
                repl_loop(cfg, tui=tui)
        out = buf.getvalue()

        self.assertIn(DISCONNECTED_MSG, out)
        self.assertIn("Kullanım: /key", out)
        self.assertIn("Önce /connect veya /provider ile sağlayıcı seçin.", out)
        self.assertIn("Mevcut sağlayıcı: Tanımlanmadı", out)

    def test_footer_shows_disconnected_shortcuts(self):
        from ayascode_tui import render_footer, strip_ansi
        footer = strip_ansi(render_footer(connected=False))
        self.assertIn("/connect", footer)
        self.assertIn("API Ayarla", footer)

        connected_footer = strip_ansi(render_footer(width=80, connected=True))
        self.assertIn("Tamamla", connected_footer)
        self.assertIn("/disconnect", connected_footer)

        narrow_footer = strip_ansi(render_footer(width=60, connected=True))
        self.assertNotIn("/disconnect", narrow_footer)
        self.assertLessEqual(len(narrow_footer), 60)

    def test_corrupt_config_falls_back_to_empty(self):
        self.tmp.write_text("{not-valid-json", encoding="utf-8")
        cfg = Config.load(custom_path=self.tmp)
        self.assertEqual(cfg.provider, "")
        self.assertEqual(cfg.model, "")
        self.assertFalse(cfg.is_connected())

        self.tmp.write_text("[\"not\", \"a\", \"dict\"]", encoding="utf-8")
        cfg2 = Config.load(custom_path=self.tmp)
        self.assertEqual(cfg2.provider, "")
        self.assertEqual(cfg2.model, "")
        self.assertFalse(cfg2.is_connected())

    def test_transition_from_fresh_to_configured_and_connected(self):
        from ayascode_tui import render_opencode_splash, strip_ansi
        from ayascode import DISCONNECTED_MSG
        cfg = Config.load(custom_path=self.tmp)
        self.assertFalse(cfg.is_connected())

        splash_fresh = strip_ansi(render_opencode_splash(config=cfg, width=80, height=24, color=False))
        self.assertIn(DISCONNECTED_MSG, splash_fresh)
        self.assertNotIn("deepseek/deepseek-v4-flash", splash_fresh)

        cfg.set_provider("commandcode")
        cfg.set_api_key("test-cmd-key")
        self.assertTrue(cfg.is_connected())

        splash_connected = strip_ansi(render_opencode_splash(config=cfg, width=80, height=24, color=False))
        self.assertNotIn(DISCONNECTED_MSG, splash_connected)
        self.assertIn("deepseek/deepseek-v4-flash", splash_connected)
        self.assertIn("commandcode", splash_connected)

    def test_disconnected_cta_copy_standardized(self):
        from ayascode import DISCONNECTED_MSG
        from ayascode_tui import (
            render_header,
            render_hero_input_card,
            render_status_card,
            render_unified_input_card,
            strip_ansi,
        )
        self.assertEqual(DISCONNECTED_MSG, "Bağlantı yok — /connect ile kurun")
        header = strip_ansi(render_header(mode="build", provider="", model="", connected=False, width=80))
        self.assertIn(DISCONNECTED_MSG, header)
        hero = strip_ansi("\n".join(render_hero_input_card(connected=False, color=False, width=80)))
        self.assertIn(DISCONNECTED_MSG, hero)
        unified = strip_ansi("\n".join(render_unified_input_card(connected=False, color=False, width=80)))
        self.assertIn(DISCONNECTED_MSG, unified)
        cfg = Config.load(custom_path=self.tmp)
        card = strip_ansi(render_status_card(cfg, None, width=80))
        self.assertIn("Tanımlanmadı (/connect)", card)
        self.assertIn("Henüz yok", card)

        class DummyConversation:
            def __init__(self, count: int):
                self.messages = [{"role": "user", "content": "test"}] * count

        card_with_history = strip_ansi(render_status_card(cfg, DummyConversation(3), width=80))
        self.assertIn("3 adet", card_with_history)
        self.assertNotIn("Henüz yok", card_with_history)

    def test_disconnected_speed_badge_hidden(self):
        from ayascode_tui import render_hero_input_card, render_unified_input_card, strip_ansi
        hero = strip_ansi("\n".join(render_hero_input_card(connected=False, color=False, width=80)))
        self.assertNotIn("xhigh", hero)
        unified = strip_ansi("\n".join(render_unified_input_card(connected=False, color=False, width=80)))
        self.assertNotIn("xhigh", unified)
        hero_on = strip_ansi("\n".join(render_hero_input_card(provider="commandcode", model="m", connected=True, color=False, width=80)))
        self.assertIn("xhigh", hero_on)

    def test_turkish_placeholder_and_tips(self):
        from ayascode_tui import OPENCODE_TIPS, get_random_tip, render_hero_input_card, render_unified_input_card
        self.assertFalse(any("Ask anything" in tip for tip in OPENCODE_TIPS))
        self.assertFalse(any(tip.startswith("Run ") for tip in OPENCODE_TIPS))
        card = render_hero_input_card(connected=False, color=False, width=80)
        self.assertTrue(any("Herhangi bir soru sorun" in line for line in card))
        unified = render_unified_input_card(connected=False, color=False, width=80)
        self.assertTrue(any("Herhangi bir soru sorun" in line for line in unified))
        tip_disconnected = get_random_tip(connected=False)
        self.assertIn("/connect", tip_disconnected)
        self.assertNotIn("Run ", tip_disconnected)

    def test_spinner_and_provider_test_wrapper(self):
        import ayascode
        from ayascode import Spinner, run_provider_test
        cfg = Config.load(custom_path=self.tmp)
        cfg.set_provider("commandcode")
        cfg.set_api_key("test-cmd-key", "commandcode")
        buf = io.StringIO()
        with redirect_stdout(buf):
            with patch.object(ayascode, "create_provider") as factory:
                prov = factory.return_value
                prov.test_connection.return_value = (True, "ok", 0.1)
                self.assertEqual(run_provider_test(cfg), (True, "ok", 0.1))
            with Spinner("test spinner"):
                pass
        out = buf.getvalue()
        self.assertIn("Bağlantı test ediliyor...", out)
        self.assertIn("test spinner", out)


class TestSlashPopupRecovery(unittest.TestCase):
    def test_connect_and_baseurl_are_registered_for_suggestions(self):
        from ayascode_tui import SlashRegistry

        registry = SlashRegistry()
        self.assertEqual([command.name for command in registry.filter_commands("/connect")], ["/connect"])
        self.assertEqual([command.name for command in registry.filter_commands("/baseurl")], ["/baseurl"])
        self.assertEqual([command.name for command in registry.filter_commands("/d")], ["/disconnect"])

    def test_escape_clears_slash_buffer_and_restores_splash(self):
        from ayascode_tui import read_line_with_slash_popup, render_opencode_splash

        key_events = iter([*"/connect", "esc", "enter"])
        output = io.StringIO()
        with patch("ayascode_tui.render_opencode_splash", wraps=render_opencode_splash) as render_splash:
            with redirect_stdout(output):
                result = read_line_with_slash_popup(
                    key_reader=key_events,
                    width=80,
                    splash=True,
                )

        self.assertEqual(result, "")
        self.assertEqual(render_splash.call_args.kwargs["input_text"], "")
        self.assertFalse(render_splash.call_args.kwargs["hide_shortcuts"])

    def test_escape_resets_slash_popup_selection(self):
        from ayascode_tui import read_line_with_slash_popup

        key_events = iter(["/", "down", "down", "esc", "/", "enter"])
        with redirect_stdout(io.StringIO()):
            result = read_line_with_slash_popup(
                key_reader=key_events,
                width=80,
                splash=True,
            )

        self.assertEqual(result, "/help")

    def test_cancelled_connect_restores_splash_for_next_input(self):
        from contextlib import nullcontext
        from ayascode import repl_loop

        import pathlib
        import tempfile
        cfg = Config(provider="", model="", config_file=pathlib.Path(tempfile.mkdtemp()) / "config.json")

        class FakeTUI:
            simple = False

            def __init__(self):
                self.splash_states = []
                self.responses = iter(["/connect", "/exit"])

            def is_interactive(self):
                return True

            def screen_session(self, enabled=True):
                return nullcontext()

            def get_input(self, **kwargs):
                self.splash_states.append(kwargs["splash"])
                return next(self.responses)

            def prompt_select(self, *args, **kwargs):
                return None

            def render_header(self, **kwargs):
                return ""

            def render_footer(self, **kwargs):
                return ""

        tui = FakeTUI()
        with patch("ayascode.ConversationManager"):
            with patch("ayascode.get_tool_definitions", return_value=[]):
                with patch("ayascode.HistoryManager") as history_manager:
                    history_manager.return_value.load.return_value = []
                    with patch("ayascode.can_use_raw_terminal", return_value=True):
                        with redirect_stdout(io.StringIO()):
                            repl_loop(cfg, tui)

        self.assertEqual(tui.splash_states, [True, True])

    def test_slash_prefix_filtering_contains_connect_and_baseurl(self):
        from ayascode_tui import SlashRegistry

        reg = SlashRegistry()
        c_matches = [c.name for c in reg.filter_commands("/c")]
        self.assertIn("/connect", c_matches)
        self.assertIn("/clear", c_matches)

        co_matches = [c.name for c in reg.filter_commands("/co")]
        self.assertEqual(co_matches, ["/connect"])

        b_matches = [c.name for c in reg.filter_commands("/b")]
        self.assertEqual(b_matches, ["/baseurl"])

        all_cmds = [c.name for c in reg.filter_commands("/")]
        self.assertIn("/connect", all_cmds)
        self.assertIn("/baseurl", all_cmds)

    def test_prompt_toolkit_completer_yields_connect_and_baseurl(self):
        import types
        from ayascode_tui import SlashRegistry, create_pt_slash_completer

        reg = SlashRegistry()
        class MockCompleter:
            pass
        class MockCompletion:
            def __init__(self, text, start_position=0, display="", display_meta=""):
                self.text = text

        mock_mod = types.ModuleType("prompt_toolkit.completion")
        mock_mod.Completer = MockCompleter
        mock_mod.Completion = MockCompletion

        with patch.dict(sys.modules, {"prompt_toolkit.completion": mock_mod}):
            completer = create_pt_slash_completer(reg)
            self.assertIsNotNone(completer)

            class DummyDocument:
                def __init__(self, text):
                    self.text_before_cursor = text

            doc_c = DummyDocument("/con")
            completions_c = [c.text for c in completer.get_completions(doc_c, None)]
            self.assertIn("/connect", completions_c)

            doc_b = DummyDocument("/b")
            completions_b = [c.text for c in completer.get_completions(doc_b, None)]
            self.assertIn("/baseurl ", completions_b)

    def test_escape_in_framed_box_clears_buffer_and_popup(self):
        from ayascode_tui import read_line_with_slash_popup

        key_events = iter([*"/connect", "esc", "enter"])
        with redirect_stdout(io.StringIO()):
            result = read_line_with_slash_popup(
                key_reader=key_events,
                width=80,
                splash=False,
            )
        self.assertEqual(result, "")

    def test_select_connect_with_enter_from_popup(self):
        from ayascode_tui import read_line_with_slash_popup

        key_events = iter(["/", "c", "enter"])
        with redirect_stdout(io.StringIO()):
            result = read_line_with_slash_popup(
                key_reader=key_events,
                width=80,
                splash=True,
            )
        self.assertEqual(result, "/connect")

    def test_escape_then_regular_typing(self):
        from ayascode_tui import read_line_with_slash_popup

        key_events = iter(["/", "esc", "h", "e", "l", "l", "o", "enter"])
        with redirect_stdout(io.StringIO()):
            result = read_line_with_slash_popup(
                key_reader=key_events,
                width=80,
                splash=True,
            )
        self.assertEqual(result, "hello")


class TestCenteredConnectPicker(unittest.TestCase):
    def test_centered_selection_draws_in_place_and_restores_backdrop(self):
        from ayascode_tui import read_selection

        restore = MagicMock()
        output = io.StringIO()
        with patch("ayascode_tui.shutil.get_terminal_size", return_value=os.terminal_size((80, 24))):
            with redirect_stdout(output):
                selected = read_selection(
                    "Model Selection",
                    [("one", "Model One"), ("two", "Model Two")],
                    key_reader=iter(["down", "enter"]),
                    centered=True,
                    restore_background=restore,
                )

        self.assertEqual(selected, "two")
        self.assertEqual(restore.call_count, 2)
        self.assertIn("\x1b[11;5H", output.getvalue())
        self.assertNotIn("\n", output.getvalue())

    def test_tui_prompt_select_forwards_overlay_options(self):
        from ayascode_tui import StdlibTUI

        tui = StdlibTUI(interactive=False, simple=True)
        restore = MagicMock()
        with patch("ayascode_tui.read_selection", return_value="model") as read_dialog:
            selected = tui.prompt_select(
                "Model Selection",
                [("model", "Model")],
                centered=True,
                restore_background=restore,
                searchable=True,
                search_placeholder="Model ara",
            )

        self.assertEqual(selected, "model")
        self.assertTrue(read_dialog.call_args.kwargs["centered"])
        self.assertIs(read_dialog.call_args.kwargs["restore_background"], restore)
        self.assertTrue(read_dialog.call_args.kwargs["searchable"])
        self.assertEqual(read_dialog.call_args.kwargs["search_placeholder"], "Model ara")

    def test_connect_wizard_uses_centered_model_picker(self):
        import pathlib
        import tempfile
        from ayascode import run_connect_wizard
        from ayascode_context import ConversationManager

        cfg = Config(provider="", model="", config_file=pathlib.Path(tempfile.mkdtemp()) / "config.json")

        class InteractiveTUI:
            simple = False

            def __init__(self):
                self.selections = []

            def is_interactive(self):
                return True

            def prompt_select(self, title, options, current="", **kwargs):
                self.selections.append((title, kwargs))
                return "commandcode" if len(self.selections) == 1 else "deepseek/deepseek-v4-flash"

        tui = InteractiveTUI()
        conversation = ConversationManager(cfg)
        output = io.StringIO()
        with patch("ayascode.can_use_raw_terminal", return_value=True):
            with patch("ayascode.fetch_commandcode_models", return_value=["deepseek/deepseek-v4-flash"]):
                with patch("ayascode.run_provider_test", return_value=(True, "ok", 0.01)):
                    with patch("ayascode.show_notice_centered"):
                        with patch("ayascode.read_text_input_centered", return_value="test-key"):
                            with redirect_stdout(output):
                                run_connect_wizard(cfg, tui, conversation)

        self.assertEqual(len(tui.selections), 2)
        self.assertTrue(tui.selections[0][1]["centered"])
        self.assertTrue(tui.selections[1][1]["centered"])
        self.assertTrue(callable(tui.selections[1][1]["restore_background"]))
        self.assertEqual(cfg.model, "deepseek/deepseek-v4-flash")

    def test_centered_text_input_returns_typed_value(self):
        from ayascode_tui import read_text_input_centered

        restore = MagicMock()
        output = io.StringIO()
        with patch("ayascode_tui.shutil.get_terminal_size", return_value=os.terminal_size((80, 24))):
            with redirect_stdout(output):
                result = read_text_input_centered(
                    title="API Key",
                    prompt="> ",
                    mask=True,
                    key_reader=iter(["t", "e", "s", "t", "enter"]),
                    restore_background=restore,
                )

        self.assertEqual(result, "test")
        self.assertIn("\x1b[", output.getvalue())

    def test_centered_text_input_esc_returns_none(self):
        from ayascode_tui import read_text_input_centered

        output = io.StringIO()
        with patch("ayascode_tui.shutil.get_terminal_size", return_value=os.terminal_size((80, 24))):
            with redirect_stdout(output):
                result = read_text_input_centered(
                    title="API Key",
                    key_reader=iter(["esc"]),
                )

        self.assertIsNone(result)

    def test_centered_text_input_masked_display(self):
        from ayascode_tui import read_text_input_centered

        output = io.StringIO()
        with patch("ayascode_tui.shutil.get_terminal_size", return_value=os.terminal_size((80, 24))):
            with redirect_stdout(output):
                read_text_input_centered(
                    title="API Key",
                    mask=True,
                    key_reader=iter(["a", "b", "c", "enter"]),
                )

        rendered = output.getvalue()
        self.assertIn("•••", rendered)

    def test_wizard_suppresses_prints_in_modal_tui(self):
        import pathlib
        import tempfile
        from ayascode import run_connect_wizard
        from ayascode_context import ConversationManager

        cfg = Config(provider="", model="", config_file=pathlib.Path(tempfile.mkdtemp()) / "config.json")

        class InteractiveTUI:
            simple = False
            def is_interactive(self):
                return True
            def prompt_select(self, title, options, current="", **kwargs):
                return "commandcode"

        tui = InteractiveTUI()
        conversation = ConversationManager(cfg)
        output = io.StringIO()
        with patch("ayascode.can_use_raw_terminal", return_value=True):
            with patch("ayascode.fetch_commandcode_models", return_value=["m1"]):
                with patch("ayascode.run_provider_test", return_value=(True, "ok", 0.01)):
                    with patch("ayascode.show_notice_centered"):
                        with patch("ayascode.read_text_input_centered", return_value="key"):
                            with redirect_stdout(output):
                                run_connect_wizard(cfg, tui, conversation)

        self.assertNotIn("Seçilen Sağlayıcı", output.getvalue())
        self.assertNotIn("API anahtarı kaydedildi", output.getvalue())
        self.assertNotIn("Bağlantı Başarılı", output.getvalue())

    def test_connect_wizard_esc_on_provider_cancels_cleanly(self):
        import pathlib
        import tempfile
        from ayascode import run_connect_wizard
        from ayascode_context import ConversationManager

        cfg = Config(provider="", model="", config_file=pathlib.Path(tempfile.mkdtemp()) / "config.json")

        class InteractiveTUI:
            simple = False
            def is_interactive(self):
                return True
            def prompt_select(self, title, options, current="", **kwargs):
                return None

        tui = InteractiveTUI()
        conversation = ConversationManager(cfg)
        output = io.StringIO()
        with patch("ayascode.can_use_raw_terminal", return_value=True):
            with patch("ayascode.run_provider_test") as mock_test:
                with patch("ayascode.read_text_input_centered") as mock_input:
                    with redirect_stdout(output):
                        run_connect_wizard(cfg, tui, conversation)

        self.assertEqual(cfg.provider, "")
        mock_input.assert_not_called()
        mock_test.assert_not_called()

    def test_connect_wizard_esc_on_api_key_cancels_cleanly(self):
        import pathlib
        import tempfile
        from ayascode import run_connect_wizard
        from ayascode_context import ConversationManager

        cfg = Config(provider="", model="", config_file=pathlib.Path(tempfile.mkdtemp()) / "config.json")
        prompt_calls = []

        class InteractiveTUI:
            simple = False
            def is_interactive(self):
                return True
            def prompt_select(self, title, options, current="", **kwargs):
                prompt_calls.append(title)
                return "commandcode"

        tui = InteractiveTUI()
        conversation = ConversationManager(cfg)
        output = io.StringIO()
        with patch("ayascode.can_use_raw_terminal", return_value=True):
            with patch("ayascode.run_provider_test") as mock_test:
                with patch("ayascode.read_text_input_centered", return_value=None):
                    with redirect_stdout(output):
                        run_connect_wizard(cfg, tui, conversation)

        self.assertEqual(len(prompt_calls), 1)
        self.assertEqual(cfg.get_api_key("commandcode"), "")
        mock_test.assert_not_called()

    def test_connect_wizard_esc_on_model_cancels_cleanly(self):
        import pathlib
        import tempfile
        from ayascode import run_connect_wizard
        from ayascode_context import ConversationManager

        cfg = Config(provider="", model="", config_file=pathlib.Path(tempfile.mkdtemp()) / "config.json")
        prompt_calls = []

        class InteractiveTUI:
            simple = False
            def is_interactive(self):
                return True
            def prompt_select(self, title, options, current="", **kwargs):
                prompt_calls.append(title)
                if len(prompt_calls) == 1:
                    return "commandcode"
                return None

        tui = InteractiveTUI()
        conversation = ConversationManager(cfg)
        output = io.StringIO()
        with patch("ayascode.can_use_raw_terminal", return_value=True):
            with patch("ayascode.fetch_commandcode_models", return_value=["m1"]):
                with patch("ayascode.read_text_input_centered", return_value="my-key"):
                    with patch("ayascode.run_provider_test") as mock_test:
                        with redirect_stdout(output):
                            run_connect_wizard(cfg, tui, conversation)

        self.assertEqual(len(prompt_calls), 2)
        # Provider default is set on set_provider, but model prompt choice was not applied and test was aborted
        self.assertNotEqual(cfg.model, "m1")
        mock_test.assert_not_called()

    def test_connect_wizard_esc_on_custom_model_cancels_cleanly(self):
        import pathlib
        import tempfile
        from ayascode import run_connect_wizard
        from ayascode_context import ConversationManager

        cfg = Config(provider="", model="", config_file=pathlib.Path(tempfile.mkdtemp()) / "config.json")
        prompt_calls = []

        class InteractiveTUI:
            simple = False
            def is_interactive(self):
                return True
            def prompt_select(self, title, options, current="", **kwargs):
                prompt_calls.append(title)
                if len(prompt_calls) == 1:
                    return "commandcode"
                return "__custom__"

        tui = InteractiveTUI()
        conversation = ConversationManager(cfg)
        output = io.StringIO()
        with patch("ayascode.can_use_raw_terminal", return_value=True):
            with patch("ayascode.fetch_commandcode_models", return_value=["m1"]):
                with patch("ayascode.read_text_input_centered", side_effect=["my-key", None]):
                    with patch("ayascode.run_provider_test") as mock_test:
                        with redirect_stdout(output):
                            run_connect_wizard(cfg, tui, conversation)

        self.assertNotEqual(cfg.model, "custom-model-attempt")
        self.assertEqual(cfg.model, "deepseek/deepseek-v4-flash")
        mock_test.assert_not_called()

    def test_connect_wizard_custom_provider_prompts_model_centered(self):
        import pathlib
        import tempfile
        from ayascode import run_connect_wizard
        from ayascode_context import ConversationManager

        cfg = Config(provider="", model="", config_file=pathlib.Path(tempfile.mkdtemp()) / "config.json")

        class InteractiveTUI:
            simple = False
            def is_interactive(self):
                return True
            def prompt_select(self, title, options, current="", **kwargs):
                return "custom"

        tui = InteractiveTUI()
        conversation = ConversationManager(cfg)
        output = io.StringIO()
        with patch("ayascode.can_use_raw_terminal", return_value=True):
                with patch("ayascode.read_text_input_centered", return_value="custom-llm-v1") as mock_input:
                    with patch("ayascode.run_provider_test", return_value=(True, "ok", 0.05)):
                        with patch("ayascode.show_notice_centered"):
                            with redirect_stdout(output):
                                run_connect_wizard(cfg, tui, conversation)

        self.assertEqual(cfg.provider, "custom")
        self.assertEqual(cfg.model, "custom-llm-v1")
        mock_input.assert_called_once()
        self.assertEqual(mock_input.call_args.kwargs["title"], "Model Adı")

    def test_connect_wizard_no_key_provider_skips_key_modal(self):
        import pathlib
        import tempfile
        from ayascode import run_connect_wizard
        from ayascode_context import ConversationManager

        cfg = Config(provider="", model="", config_file=pathlib.Path(tempfile.mkdtemp()) / "config.json")
        prompt_calls = []

        class InteractiveTUI:
            simple = False
            def is_interactive(self):
                return True
            def prompt_select(self, title, options, current="", **kwargs):
                prompt_calls.append(title)
                if len(prompt_calls) == 1:
                    return "ollama"
                return "llama3"

        tui = InteractiveTUI()
        conversation = ConversationManager(cfg)
        output = io.StringIO()
        with patch("ayascode.can_use_raw_terminal", return_value=True):
            with patch("ayascode.read_text_input_centered") as mock_key_input:
                with patch("ayascode.run_provider_test", return_value=(True, "ok", 0.02)):
                    with patch("ayascode.show_notice_centered"):
                        with redirect_stdout(output):
                            run_connect_wizard(cfg, tui, conversation)

        mock_key_input.assert_not_called()
        self.assertEqual(cfg.provider, "ollama")
        self.assertEqual(cfg.model, "llama3")

    def test_base_tui_read_selection_forwards_centered_and_restore_background(self):
        from ayascode_tui import StdlibTUI

        tui = StdlibTUI(interactive=False, simple=True)
        restore = MagicMock()
        with patch("ayascode_tui.read_selection", return_value="opt1") as mock_read:
            res = tui.read_selection(
                "Test Title",
                [("opt1", "Option 1")],
                centered=True,
                restore_background=restore,
                searchable=True,
                search_placeholder="Model ara",
            )

        self.assertEqual(res, "opt1")
        self.assertTrue(mock_read.call_args.kwargs["centered"])
        self.assertIs(mock_read.call_args.kwargs["restore_background"], restore)
        self.assertTrue(mock_read.call_args.kwargs["searchable"])
        self.assertEqual(mock_read.call_args.kwargs["search_placeholder"], "Model ara")

    def test_centered_text_input_cursor_navigation_and_backspace(self):
        from ayascode_tui import read_text_input_centered

        keys = ["h", "e", "x", "backspace", "l", "p", "left", "left", "l", "enter"]
        with patch("ayascode_tui.shutil.get_terminal_size", return_value=os.terminal_size((80, 24))):
            with redirect_stdout(io.StringIO()):
                val = read_text_input_centered(
                    title="Test Input",
                    mask=False,
                    key_reader=iter(keys),
                )

        self.assertEqual(val, "hellp")

    def test_restore_connect_splash_writes_cursor_and_screen_coordinates(self):
        from ayascode import _restore_connect_splash

        cfg = Config(provider="commandcode", model="deepseek/deepseek-v4-flash")
        out = io.StringIO()
        with patch("ayascode.shutil.get_terminal_size", return_value=os.terminal_size((80, 24))):
            with redirect_stdout(out):
                _restore_connect_splash(cfg)

        rendered = out.getvalue()
        self.assertIn("\x1b[H", rendered)
        self.assertIn("AyasCode", rendered)


class TestSearchableModelPicker(unittest.TestCase):
    def _config(self):
        import pathlib
        import tempfile

        cfg = Config(
            provider="commandcode",
            model="deepseek/deepseek-v4-flash",
            config_file=pathlib.Path(tempfile.mkdtemp()) / "config.json",
        )
        cfg.set_api_key("test-key")
        return cfg

    def test_commandcode_model_options_fall_back_when_discovery_fails(self):
        from ayascode import _model_picker_options

        cfg = self._config()
        with patch("ayascode.fetch_commandcode_models", return_value=[]) as fetch:
            model_ids, options = _model_picker_options(cfg)

        fetch.assert_called_once_with(api_key="test-key", base_url=cfg.active_url)
        self.assertEqual(model_ids, ["deepseek/deepseek-v4-flash"])
        self.assertEqual(options[-1][0], "__custom__")
        self.assertTrue(any(option[0] == cfg.model for option in options))

    def test_commandcode_live_list_keeps_current_model_and_adds_custom_entry(self):
        from ayascode import _model_picker_options

        cfg = self._config()
        with patch("ayascode.fetch_commandcode_models", return_value=["cc/fast", "cc/large"]):
            model_ids, options = _model_picker_options(cfg)

        self.assertEqual(model_ids, ["cc/fast", "cc/large", cfg.model])
        self.assertEqual(options[-1], ("__custom__", "Model kimliğini kendin gir..."))

    def test_searchable_centered_picker_filters_and_restores_on_escape(self):
        from ayascode_tui import read_selection

        choices = [
            ("deepseek/v4", "DeepSeek V4"),
            ("openai/gpt-4o", "GPT 4o"),
            ("openai/gpt-4o-mini", "GPT 4o mini"),
        ]
        restore = MagicMock()
        output = io.StringIO()
        with patch("ayascode_tui.shutil.get_terminal_size", return_value=os.terminal_size((80, 24))):
            with redirect_stdout(output):
                selected = read_selection(
                    "Model Seçimi",
                    choices,
                    key_reader=iter(["g", "p", "t", "enter"]),
                    centered=True,
                    restore_background=restore,
                    searchable=True,
                    search_placeholder="Model ara",
                )

        self.assertEqual(selected, "openai/gpt-4o")
        self.assertEqual(restore.call_count, 2)
        self.assertIn("Model ara: gpt", output.getvalue())
        self.assertNotIn("\n", output.getvalue())

    def test_searchable_picker_escape_restores_without_selecting(self):
        from ayascode_tui import read_selection

        restore = MagicMock()
        with patch("ayascode_tui.shutil.get_terminal_size", return_value=os.terminal_size((80, 24))):
            with redirect_stdout(io.StringIO()):
                selected = read_selection(
                    "Model Seçimi",
                    [("only/model", "Only model")],
                    key_reader=iter(["esc"]),
                    centered=True,
                    restore_background=restore,
                    searchable=True,
                )

        self.assertIsNone(selected)
        self.assertEqual(restore.call_count, 2)

    def test_custom_model_text_modal_restores_background_once_on_close(self):
        from ayascode_tui import read_text_input_centered

        output = io.StringIO()
        restore = MagicMock(side_effect=lambda: output.write("BACKGROUND"))
        with patch("ayascode_tui.shutil.get_terminal_size", return_value=os.terminal_size((80, 24))):
            with redirect_stdout(output):
                result = read_text_input_centered(
                    title="Özel Model Adı",
                    key_reader=iter(["m", "1", "esc"]),
                    restore_background=restore,
                )

        self.assertIsNone(result)
        self.assertEqual(restore.call_count, 2)
        self.assertTrue(output.getvalue().endswith("BACKGROUND"))

    def test_model_command_uses_searchable_modal_and_restores_splash_after_escape(self):
        from contextlib import nullcontext
        from ayascode import repl_loop

        cfg = self._config()

        class InteractiveTUI:
            simple = False

            def __init__(self):
                self.inputs = iter(["/model", "/exit"])
                self.input_calls = []
                self.selection = None

            def is_interactive(self):
                return True

            def screen_session(self, enabled=True):
                return nullcontext()

            def render_header(self, **kwargs):
                return ""

            def render_footer(self, **kwargs):
                return ""

            def get_input(self, **kwargs):
                self.input_calls.append(kwargs)
                return next(self.inputs)

            def prompt_select(self, title, options, current="", **kwargs):
                self.selection = (title, options, current, kwargs)
                return None

        tui = InteractiveTUI()
        with patch("ayascode.can_use_raw_terminal", return_value=True):
            with patch("ayascode.fetch_commandcode_models", return_value=[]):
                with patch("ayascode.HistoryManager") as history_type:
                    history_type.return_value.load.return_value = []
                    with redirect_stdout(io.StringIO()):
                        repl_loop(cfg, tui=tui)

        title, options, current, kwargs = tui.selection
        self.assertIn("Model Seçimi", title)
        self.assertEqual(options[-1][0], "__custom__")
        self.assertEqual(current, cfg.model)
        self.assertTrue(kwargs["centered"])
        self.assertTrue(kwargs["searchable"])
        self.assertTrue(callable(kwargs["restore_background"]))
        self.assertTrue(tui.input_calls[1]["splash"])
        self.assertEqual(cfg.model, "deepseek/deepseek-v4-flash")

    def test_opencode_indicator_styles_rendered_in_select_dialog(self):
        from ayascode_tui import render_select_dialog

        opts = [
            ("deepseek/v4", "deepseek/v4 (seçili)"),
            ("openai/gpt-4o", "openai/gpt-4o"),
            ("__custom__", "Model kimliğini kendin gir..."),
        ]
        with patch("ayascode_tui.is_unicode_supported", return_value=True):
            rendered = render_select_dialog(
                title="Model Seçimi",
                options=opts,
                selected_index=0,
                current="deepseek/v4",
                search_query="",
            )
        self.assertIn("●", rendered)
        self.assertIn("○", rendered)
        self.assertIn("+", rendered)
        self.assertIn("[Özel Model]", rendered)
        self.assertIn("▸", rendered)

    def test_search_filter_keeps_custom_option_and_updates_description(self):
        from ayascode_tui import read_selection

        choices = [
            ("deepseek/v4", "DeepSeek V4"),
            ("openai/gpt-4o", "GPT 4o"),
            ("__custom__", "Model kimliğini kendin gir..."),
        ]
        with patch("ayascode_tui.shutil.get_terminal_size", return_value=os.terminal_size((80, 24))):
            with redirect_stdout(io.StringIO()):
                selected = read_selection(
                    "Model Seçimi",
                    choices,
                    key_reader=iter(["x", "y", "z", "enter"]),
                    centered=True,
                    searchable=True,
                )
        self.assertEqual(selected, "__custom__")

    def test_empty_filter_message_mentions_custom_model(self):
        from ayascode_tui import render_select_dialog

        rendered = render_select_dialog(
            title="Model Seçimi",
            options=[],
            search_query="unknown-model",
        )
        self.assertIn("Eşleşme yok", rendered)
        self.assertIn("özel model", rendered)

    def test_model_command_title_indicates_live_list_failure_when_empty(self):
        from ayascode import repl_loop
        from contextlib import nullcontext

        cfg = self._config()

        class InteractiveTUI:
            simple = False
            def __init__(self):
                self.inputs = iter(["/model", "/exit"])
                self.selection = None
            def is_interactive(self):
                return True
            def screen_session(self, enabled=True):
                return nullcontext()
            def render_header(self, **kwargs):
                return ""
            def render_footer(self, **kwargs):
                return ""
            def get_input(self, **kwargs):
                return next(self.inputs)
            def prompt_select(self, title, options, current="", **kwargs):
                self.selection = (title, options, current, kwargs)
                return None

        tui = InteractiveTUI()
        with patch("ayascode.can_use_raw_terminal", return_value=True):
            with patch("ayascode.fetch_commandcode_models", return_value=[]):
                with patch("ayascode.HistoryManager") as history_type:
                    history_type.return_value.load.return_value = []
                    with redirect_stdout(io.StringIO()):
                        repl_loop(cfg, tui=tui)

        title, options, current, kwargs = tui.selection
        self.assertIn("Canlı liste alınamadı", title)

    def test_model_command_title_clean_when_live_discovery_succeeds(self):
        from ayascode import repl_loop
        from contextlib import nullcontext

        cfg = self._config()

        class InteractiveTUI:
            simple = False
            def __init__(self):
                self.inputs = iter(["/model", "/exit"])
                self.selection = None
            def is_interactive(self):
                return True
            def screen_session(self, enabled=True):
                return nullcontext()
            def render_header(self, **kwargs):
                return ""
            def render_footer(self, **kwargs):
                return ""
            def get_input(self, **kwargs):
                return next(self.inputs)
            def prompt_select(self, title, options, current="", **kwargs):
                self.selection = (title, options, current, kwargs)
                return None

        tui = InteractiveTUI()
        with patch("ayascode.can_use_raw_terminal", return_value=True):
            with patch("ayascode.fetch_commandcode_models", return_value=["cc/model-1", "cc/model-2"]):
                with patch("ayascode.HistoryManager") as history_type:
                    history_type.return_value.load.return_value = []
                    with redirect_stdout(io.StringIO()):
                        repl_loop(cfg, tui=tui)

        title, options, current, kwargs = tui.selection
        self.assertNotIn("Canlı liste alınamadı", title)

    def test_model_escape_restores_empty_splash_input_text(self):
        from ayascode import repl_loop
        from contextlib import nullcontext

        cfg = self._config()

        class InteractiveTUI:
            simple = False
            def __init__(self):
                self.inputs = iter(["/model", "/exit"])
                self.selection = None
            def is_interactive(self):
                return True
            def screen_session(self, enabled=True):
                return nullcontext()
            def render_header(self, **kwargs):
                return ""
            def render_footer(self, **kwargs):
                return ""
            def get_input(self, **kwargs):
                return next(self.inputs)
            def prompt_select(self, title, options, current="", **kwargs):
                self.selection = (title, options, current, kwargs)
                return None

        tui = InteractiveTUI()
        with patch("ayascode.can_use_raw_terminal", return_value=True):
            with patch("ayascode.fetch_commandcode_models", return_value=[]):
                with patch("ayascode.HistoryManager") as history_type:
                    history_type.return_value.load.return_value = []
                    with redirect_stdout(io.StringIO()):
                        repl_loop(cfg, tui=tui)

        title, options, current, kwargs = tui.selection
        restore_fn = kwargs["restore_background"]
        with patch("ayascode.render_opencode_splash", return_value="SPLASH") as mock_splash:
            with redirect_stdout(io.StringIO()):
                restore_fn()
        mock_splash.assert_called_once()
        self.assertEqual(mock_splash.call_args[1]["input_text"], "")


class TestCommandCodeGoPlanDiagnosis(unittest.TestCase):
    def _config(self):
        import pathlib
        import tempfile

        cfg = Config(
            provider="commandcode",
            model="deepseek/deepseek-v4-flash",
            config_file=pathlib.Path(tempfile.mkdtemp()) / "config.json",
        )
        cfg.set_api_key("test-key")
        return cfg

    def test_diagnostic_matches_only_commandcode_go_plan_403(self):
        from ayascode import diagnose_provider_error
        from ayascode_providers import ProviderError

        error = ProviderError(
            "HTTP 403: Your Go plan doesn't include API access. Upgrade at https://commandcode.ai/billing",
            status_code=403,
        )
        diagnostic = diagnose_provider_error("commandcode", error)

        self.assertIsNotNone(diagnostic)
        self.assertEqual(diagnostic.title, "Command Code API Plan Kısıtı (Go Plan)")
        self.assertIn("API anahtarınız geçerli", diagnostic.description)
        self.assertIn("https://commandcode.ai/billing", diagnostic.solutions[0])
        self.assertIn("Google Gemini", diagnostic.solutions[1])
        self.assertIsNone(diagnose_provider_error("openai", error))
        self.assertIsNone(diagnose_provider_error("commandcode", "HTTP 403: Forbidden"))
        self.assertIsNone(diagnose_provider_error("commandcode", "Ağ bağlantı hatası: timeout"))
        auth_diagnostic = diagnose_provider_error(
            "commandcode",
            "HTTP 403: Your Go plan doesn't include API access. billing",
            status_code=401,
        )
        self.assertIsNotNone(auth_diagnostic)
        self.assertEqual(auth_diagnostic.title, "Kimlik Do\u011frulama Hatas\u0131 (401)")

    def test_generic_401_and_429_diagnostics(self):
        from ayascode import diagnose_provider_error

        auth = diagnose_provider_error("gemini", "HTTP 401: Invalid API key")
        quota = diagnose_provider_error("gemini", "HTTP 429: quota exceeded")
        self.assertIsNotNone(auth)
        self.assertIn("401", auth.title)
        self.assertIn("/key", " ".join(auth.solutions))
        self.assertIsNotNone(quota)
        self.assertIn("429", quota.title)
        self.assertIn("kota", quota.description)

    def test_gemini_thought_signature_400_has_specific_diagnosis(self):
        from ayascode import diagnose_provider_error
        from ayascode_providers import ProviderError

        error = ProviderError(
            "HTTP 400: Function call is missing a thought_signature in functionCall parts. "
            "Please refer to Google thought-signatures docs.",
            status_code=400,
        )
        diagnostic = diagnose_provider_error("gemini", error)

        self.assertIsNotNone(diagnostic)
        self.assertIn("400", diagnostic.title)
        self.assertIn("reddetti", diagnostic.description)
        self.assertIn("tamamlanmad", diagnostic.description)
        self.assertIn("/clear", diagnostic.solutions[0])
        self.assertTrue(any("/connect" in item for item in diagnostic.solutions))
        self.assertIsNone(diagnose_provider_error("openai", error))
        self.assertIsNone(diagnose_provider_error("gemini", "HTTP 400: Invalid argument"))
        self.assertIsNone(
            diagnose_provider_error(
                "gemini",
                "HTTP 500: Function call is missing a thought_signature",
            )
        )

    def test_notice_modal_centers_message_and_restores_splash_on_close(self):
        from ayascode_tui import show_notice_centered

        output = io.StringIO()
        restore = MagicMock(side_effect=lambda: output.write("SPLASH"))
        with patch("ayascode_tui.shutil.get_terminal_size", return_value=os.terminal_size((80, 24))):
            with redirect_stdout(output):
                show_notice_centered(
                    "Bağlantı Testi",
                    "API plan kısıtı\nhttps://commandcode.ai/billing",
                    restore_background=restore,
                    key_reader=iter(["enter"]),
                )

        rendered = output.getvalue()
        self.assertIn("\x1b[", rendered)
        self.assertIn("API plan kısıtı", rendered)
        self.assertIn("https://commandcode.ai/billing", rendered)
        self.assertTrue(rendered.endswith("SPLASH"))
        self.assertEqual(restore.call_count, 2)

    def test_connect_wizard_shows_go_plan_diagnosis_in_modal(self):
        import pathlib
        import tempfile
        from ayascode import run_connect_wizard
        from ayascode_context import ConversationManager

        cfg = Config(
            provider="",
            model="",
            config_file=pathlib.Path(tempfile.mkdtemp()) / "config.json",
        )

        class InteractiveTUI:
            simple = False

            def __init__(self):
                self.selections = iter(["commandcode", "deepseek/deepseek-v4-flash"])

            def is_interactive(self):
                return True

            def prompt_select(self, title, options, **kwargs):
                return next(self.selections)

        tui = InteractiveTUI()
        error = "HTTP 403: Your Go plan doesn't include API access. Upgrade to Provider at https://commandcode.ai/billing"
        notice = MagicMock()
        with patch("ayascode.can_use_raw_terminal", return_value=True):
            with patch("ayascode.fetch_commandcode_models", return_value=[]):
                with patch("ayascode.read_text_input_centered", return_value="test-key"):
                    with patch("ayascode.run_provider_test", return_value=(False, error, 0.84)):
                        with patch("ayascode.show_notice_centered", notice):
                            with redirect_stdout(io.StringIO()):
                                run_connect_wizard(cfg, tui, ConversationManager(cfg))

        self.assertEqual(notice.call_args.args[0], "Command Code API Plan Kısıtı (Go Plan)")
        self.assertIn("Google Gemini", notice.call_args.args[1])
        self.assertTrue(callable(notice.call_args.kwargs["restore_background"]))
        self.assertEqual(cfg.model, "deepseek/deepseek-v4-flash")

    def test_test_command_shows_go_plan_diagnosis_in_modal(self):
        from contextlib import nullcontext
        from ayascode import repl_loop

        cfg = self._config()

        class InteractiveTUI:
            simple = False

            def __init__(self):
                self.inputs = iter(["/test", "/exit"])

            def is_interactive(self):
                return True

            def screen_session(self, enabled=True):
                return nullcontext()

            def render_header(self, **kwargs):
                return ""

            def render_footer(self, **kwargs):
                return ""

            def get_input(self, **kwargs):
                return next(self.inputs)

        tui = InteractiveTUI()
        error = "HTTP 403: Your Go plan doesn't include API access. Upgrade at https://commandcode.ai/billing"
        notice = MagicMock()
        with patch("ayascode.can_use_raw_terminal", return_value=True):
            with patch("ayascode.run_provider_test", return_value=(False, error, 0.84)):
                with patch("ayascode.show_notice_centered", notice):
                    with patch("ayascode.HistoryManager") as history_type:
                        history_type.return_value.load.return_value = []
                        with redirect_stdout(io.StringIO()):
                            repl_loop(cfg, tui=tui)

        self.assertEqual(notice.call_args.args[0], "Command Code API Plan Kısıtı (Go Plan)")
        self.assertIn("/connect", notice.call_args.args[1])
        self.assertTrue(callable(notice.call_args.kwargs["restore_background"]))

    def test_chat_error_shows_go_plan_diagnosis_without_raw_english(self):
        from ayascode import execute_turn
        from ayascode_context import ConversationManager
        from ayascode_providers import ProviderError

        cfg = self._config()
        conversation = ConversationManager(cfg)

        class NoninteractiveTUI:
            simple = True

            def is_interactive(self):
                return False

        provider = MagicMock()
        provider.chat.side_effect = ProviderError(
            "HTTP 403: Your Go plan doesn't include API access. Upgrade at https://commandcode.ai/billing",
            status_code=403,
        )
        output = io.StringIO()
        with patch("ayascode.create_provider", return_value=provider):
            with redirect_stdout(output):
                execute_turn("ping", cfg, conversation, [], tui=NoninteractiveTUI())

        rendered = output.getvalue()
        self.assertIn("Command Code API Plan Kısıtı (Go Plan)", rendered)
        self.assertIn("API anahtarınız geçerli", rendered)
        self.assertIn("Google Gemini", rendered)
        self.assertNotIn("Your Go plan", rendered)

    def test_gemini_signature_failure_uses_actionable_modal_not_canned_answer(self):
        from ayascode import execute_turn
        from ayascode_context import ConversationManager
        from ayascode_providers import ProviderError

        cfg = Config(
            provider="gemini",
            model="gemini-3.6-flash",
            config_file=self._config().config_file,
        )
        cfg.keys["gemini"] = "test-key"
        conversation = ConversationManager(cfg)

        class InteractiveTUI:
            simple = False

            def is_interactive(self):
                return True

        provider = MagicMock()
        provider.chat.side_effect = ProviderError(
            "HTTP 400: Function call is missing a thought_signature in functionCall parts.",
            status_code=400,
        )
        notice = MagicMock()
        with patch("ayascode.create_provider", return_value=provider):
            with patch("ayascode.can_use_raw_terminal", return_value=True):
                with patch("ayascode.show_notice_centered", notice):
                    with redirect_stdout(io.StringIO()):
                        result = execute_turn("Inspect the project", cfg, conversation, [], tui=InteractiveTUI())

        self.assertFalse(result)
        self.assertIn("Gemini", notice.call_args.args[0])
        self.assertIn("Bu tur tamamlanmad", notice.call_args.args[1])
        self.assertNotIn("Function call is missing", notice.call_args.args[1])
        self.assertTrue(callable(notice.call_args.kwargs["restore_background"]))


    def test_diagnostic_handles_curly_apostrophe_and_uppercase(self):
        from ayascode import diagnose_provider_error

        msg = "HTTP 403: YOUR GO PLAN DOESN’T INCLUDE API ACCESS. BILLING REQUIRED."
        diag = diagnose_provider_error("commandcode", msg)
        self.assertIsNotNone(diag)
        self.assertEqual(diag.title, "Command Code API Plan Kısıtı (Go Plan)")

    def test_notice_modal_dismisses_with_escape(self):
        from ayascode_tui import show_notice_centered

        output = io.StringIO()
        restore = MagicMock()
        with patch("ayascode_tui.shutil.get_terminal_size", return_value=os.terminal_size((80, 24))):
            with redirect_stdout(output):
                show_notice_centered(
                    "Bildirim",
                    "Mesaj içeriği",
                    restore_background=restore,
                    key_reader=iter(["esc"]),
                )
        self.assertEqual(restore.call_count, 2)

    def test_noninteractive_test_command_prints_go_plan_diagnosis(self):
        from contextlib import nullcontext
        from ayascode import repl_loop

        cfg = self._config()

        class SimpleTUI:
            simple = True

            def __init__(self):
                self.inputs = iter(["/test", "/exit"])

            def is_interactive(self):
                return False

            def screen_session(self, enabled=True):
                return nullcontext()

            def render_header(self, **kwargs):
                return ""

            def render_footer(self, **kwargs):
                return ""

            def get_input(self, **kwargs):
                return next(self.inputs)

        tui = SimpleTUI()
        error = "HTTP 403: Your Go plan doesn't include API access. Upgrade at https://commandcode.ai/billing"
        output = io.StringIO()
        with patch("ayascode.can_use_raw_terminal", return_value=False):
            with patch("ayascode.run_provider_test", return_value=(False, error, 0.42)):
                with patch("ayascode.HistoryManager") as history_type:
                    history_type.return_value.load.return_value = []
                    with redirect_stdout(output):
                        repl_loop(cfg, tui=tui)

        rendered = output.getvalue()
        self.assertIn("Command Code API Plan Kısıtı (Go Plan)", rendered)
        self.assertIn("https://commandcode.ai/billing", rendered)
        self.assertIn("Google Gemini", rendered)
        self.assertNotIn("✗ Bağlantı başarısız", rendered)

    def test_noninteractive_test_command_generic_error_reports_failure(self):
        from contextlib import nullcontext
        from ayascode import repl_loop

        cfg = self._config()

        class SimpleTUI:
            simple = True

            def __init__(self):
                self.inputs = iter(["/test", "/exit"])

            def is_interactive(self):
                return False

            def screen_session(self, enabled=True):
                return nullcontext()

            def render_header(self, **kwargs):
                return ""

            def render_footer(self, **kwargs):
                return ""

            def get_input(self, **kwargs):
                return next(self.inputs)

        tui = SimpleTUI()
        output = io.StringIO()
        with patch("ayascode.can_use_raw_terminal", return_value=False):
            with patch("ayascode.run_provider_test", return_value=(False, "Bağlantı zaman aşımı", 5.0)):
                with patch("ayascode.HistoryManager") as history_type:
                    history_type.return_value.load.return_value = []
                    with redirect_stdout(output):
                        repl_loop(cfg, tui=tui)

        rendered = output.getvalue()
        self.assertIn("✗ Bağlantı başarısız", rendered)
        self.assertIn("Bağlantı zaman aşımı", rendered)
        self.assertNotIn("Command Code API Plan Kısıtı", rendered)

    def test_noninteractive_connect_wizard_shows_go_plan_diagnosis(self):
        import pathlib
        import tempfile
        from ayascode import run_connect_wizard
        from ayascode_context import ConversationManager

        cfg = Config(
            provider="",
            model="",
            config_file=pathlib.Path(tempfile.mkdtemp()) / "config.json",
        )

        class NonInteractiveTUI:
            simple = True

            def is_interactive(self):
                return False

        tui = NonInteractiveTUI()
        error = "HTTP 403: Your Go plan doesn't include API access. Upgrade at https://commandcode.ai/billing"
        output = io.StringIO()
        user_inputs = iter(["commandcode", "test-key", "deepseek/deepseek-v4-flash"])
        with patch("builtins.input", side_effect=lambda *args: next(user_inputs)):
            with patch("ayascode.can_use_raw_terminal", return_value=False):
                with patch("ayascode.run_provider_test", return_value=(False, error, 0.5)):
                    with redirect_stdout(output):
                        run_connect_wizard(cfg, tui, ConversationManager(cfg))

        rendered = output.getvalue()
        self.assertIn("Command Code API Plan Kısıtı (Go Plan)", rendered)
        self.assertIn("https://commandcode.ai/billing", rendered)
        self.assertEqual(cfg.provider, "commandcode")

    def test_connect_wizard_successful_test_reports_success(self):
        import pathlib
        import tempfile
        from ayascode import run_connect_wizard
        from ayascode_context import ConversationManager

        cfg = Config(
            provider="",
            model="",
            config_file=pathlib.Path(tempfile.mkdtemp()) / "config.json",
        )

        class NonInteractiveTUI:
            simple = True

            def is_interactive(self):
                return False

        tui = NonInteractiveTUI()
        output = io.StringIO()
        user_inputs = iter(["commandcode", "test-key", "deepseek/deepseek-v4-flash"])
        with patch("builtins.input", side_effect=lambda *args: next(user_inputs)):
            with patch("ayascode.can_use_raw_terminal", return_value=False):
                with patch("ayascode.run_provider_test", return_value=(True, "Pong", 0.12)):
                    with redirect_stdout(output):
                        run_connect_wizard(cfg, tui, ConversationManager(cfg))

        rendered = output.getvalue()
        self.assertIn("✓ Bağlantı Başarılı!", rendered)
        self.assertIn("0.12s", rendered)
        self.assertEqual(cfg.provider, "commandcode")

    def test_chat_generic_provider_error_does_not_trigger_go_plan_diagnosis(self):
        from ayascode import execute_turn
        from ayascode_context import ConversationManager
        from ayascode_providers import ProviderError

        cfg = self._config()
        conversation = ConversationManager(cfg)

        class NoninteractiveTUI:
            simple = True

            def is_interactive(self):
                return False

        provider = MagicMock()
        provider.chat.side_effect = ProviderError("HTTP 500: Internal Server Error", status_code=500)
        output = io.StringIO()
        with patch("ayascode.create_provider", return_value=provider):
            with redirect_stdout(output):
                execute_turn("hello", cfg, conversation, [], tui=NoninteractiveTUI())

        rendered = output.getvalue()
        self.assertIn("[HATA]", rendered)
        self.assertIn("HTTP 500", rendered)
        self.assertNotIn("Command Code API Plan Kısıtı", rendered)


class TestGeminiModelCatalog(unittest.TestCase):
    def test_gemini_provider_uses_current_models_and_default(self):
        gemini = PROVIDERS["gemini"]

        self.assertEqual(gemini["model"], "gemini-3.6-flash")
        self.assertIn("gemini-3.8-flash", gemini["models"])
        self.assertIn("gemini-3.6-flash", gemini["models"])
        self.assertNotIn("gemini-2.0-flash", gemini["models"])
        self.assertNotIn("gemini-1.5-flash", gemini["models"])

    def test_saved_retired_gemini_model_is_migrated_and_persisted(self):
        import pathlib
        import tempfile

        path = pathlib.Path(tempfile.mkdtemp()) / "config.json"
        path.write_text(
            json.dumps({
                "provider": "gemini",
                "model": "gemini-2.0-flash",
                "mode": "build",
                "base_url": "",
                "keys": {"gemini": "saved-gemini-key"},
            }),
            encoding="utf-8",
        )

        cfg = Config.load(custom_path=path)

        self.assertEqual(cfg.model, "gemini-3.6-flash")
        persisted = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(persisted["model"], "gemini-3.6-flash")
        self.assertEqual(cfg.get_api_key("gemini"), "saved-gemini-key")


class TestDisconnectAndErrorRedraw(unittest.TestCase):
    def _config(self, path):
        cfg = Config(
            provider="commandcode",
            model="deepseek/deepseek-v4-flash",
            config_file=path,
        )
        cfg.set_api_key("test-commandcode-key")
        return cfg

    def test_disconnect_clears_active_provider_and_all_saved_keys(self):
        import pathlib
        import tempfile

        path = pathlib.Path(tempfile.mkdtemp()) / "config.json"
        cfg = self._config(path)
        cfg.set_api_key("second-saved-key", "openai")

        self.assertEqual(cfg.disconnect(), "commandcode")
        self.assertEqual(cfg.provider, "")
        self.assertEqual(cfg.model, "")
        self.assertEqual(cfg.keys, {})
        self.assertFalse(cfg.is_connected())

        reloaded = Config.load(custom_path=path)
        self.assertEqual(reloaded.provider, "")
        self.assertEqual(reloaded.model, "")
        self.assertEqual(reloaded.keys, {})

    def test_disconnect_command_returns_to_disconnected_setup(self):
        from contextlib import nullcontext
        import pathlib
        import tempfile
        from ayascode import repl_loop

        path = pathlib.Path(tempfile.mkdtemp()) / "config.json"
        cfg = self._config(path)

        class SimpleTUI:
            simple = True

            def __init__(self):
                self.inputs = iter(["/disconnect", "/exit"])

            def is_interactive(self):
                return False

            def screen_session(self, enabled=True):
                return nullcontext()

            def get_input(self, **kwargs):
                return next(self.inputs)

        output = io.StringIO()
        with patch("ayascode.HistoryManager") as history_type:
            history_type.return_value.load.return_value = []
            with redirect_stdout(output):
                repl_loop(cfg, tui=SimpleTUI())

        self.assertEqual(cfg.provider, "")
        self.assertEqual(cfg.model, "")
        self.assertEqual(cfg.keys, {})
        self.assertIn("/connect", output.getvalue())
        self.assertIn("API anahtarları silindi", output.getvalue())

    def test_connected_splash_shows_disconnect_entry(self):
        import pathlib
        import tempfile
        from ayascode_tui import render_opencode_splash, strip_ansi

        path = pathlib.Path(tempfile.mkdtemp()) / "config.json"
        cfg = self._config(path)
        for width in (50, 60, 80, 120):
            connected = strip_ansi(render_opencode_splash(config=cfg, width=width, height=24, color=False))
            shortcut_line = next(line for line in connected.splitlines() if "/disconnect" in line)
            self.assertLessEqual(len(shortcut_line), width)
        self.assertIn("/disconnect", connected)

        cfg.disconnect()
        disconnected = strip_ansi(render_opencode_splash(config=cfg, width=80, height=24, color=False))
        self.assertNotIn("/disconnect", disconnected)
        self.assertIn("/connect", disconnected)

    def test_chat_provider_error_shows_modal_and_next_prompt_keeps_chat_surface(self):
        from contextlib import nullcontext
        import pathlib
        import tempfile
        from ayascode import repl_loop
        from ayascode_providers import ProviderError

        path = pathlib.Path(tempfile.mkdtemp()) / "config.json"
        cfg = self._config(path)

        class InteractiveTUI:
            simple = False

            def __init__(self):
                self.inputs = iter(["merhaba", "/exit"])
                self.splash_states = []

            def is_interactive(self):
                return True

            def screen_session(self, enabled=True):
                return nullcontext()

            def render_header(self, **kwargs):
                return ""

            def render_footer(self, **kwargs):
                return ""

            def get_input(self, **kwargs):
                self.splash_states.append(kwargs["splash"])
                return next(self.inputs)

        provider = MagicMock()
        provider.chat.side_effect = ProviderError(
            "HTTP 403: Your Go plan doesn't include API access. Upgrade at https://commandcode.ai/billing",
            status_code=403,
        )
        tui = InteractiveTUI()
        notices = []
        restore = MagicMock()

        def show_notice(title, message, **kwargs):
            notices.append((title, message))
            kwargs["restore_background"]()

        output = io.StringIO()
        with patch("ayascode.can_use_raw_terminal", return_value=True):
            with patch("ayascode.create_provider", return_value=provider):
                with patch("ayascode._restore_connect_splash", restore):
                    with patch("ayascode.show_notice_centered", side_effect=show_notice):
                        with patch("ayascode.HistoryManager") as history_type:
                            history_type.return_value.load.return_value = []
                            with redirect_stdout(output):
                                repl_loop(cfg, tui=tui)

        # After a real chat message the landing splash must never come back: the
        # transcript has to stay on screen while the error modal is shown.
        self.assertEqual(tui.splash_states, [True, False])
        self.assertEqual(len(notices), 1)
        self.assertIn("Go Plan", notices[0][0])
        self.assertNotIn("Your Go plan", output.getvalue())
        restore.assert_called_once_with(cfg, "")


    def test_disconnect_command_in_modal_tui_shows_notice_and_restores_splash(self):
        from contextlib import nullcontext
        import pathlib
        import tempfile
        from ayascode import repl_loop

        path = pathlib.Path(tempfile.mkdtemp()) / "config.json"
        cfg = self._config(path)

        class InteractiveTUI:
            simple = False

            def __init__(self):
                self.inputs = iter(["/disconnect", "/exit"])
                self.rendered_headers = []

            def is_interactive(self):
                return True

            def screen_session(self, enabled=True):
                return nullcontext()

            def render_header(self, **kwargs):
                self.rendered_headers.append(kwargs)
                return ""

            def render_footer(self, **kwargs):
                return ""

            def get_input(self, **kwargs):
                return next(self.inputs)

        tui = InteractiveTUI()
        notices = []
        restore = MagicMock()

        def show_notice(title, message, **kwargs):
            notices.append((title, message))
            if "restore_background" in kwargs and callable(kwargs["restore_background"]):
                kwargs["restore_background"]()

        output = io.StringIO()
        with patch("ayascode.can_use_raw_terminal", return_value=True):
            with patch("ayascode._restore_connect_splash", restore):
                with patch("ayascode.show_notice_centered", side_effect=show_notice):
                    with patch("ayascode.HistoryManager") as history_type:
                        history_type.return_value.load.return_value = []
                        with redirect_stdout(output):
                            repl_loop(cfg, tui=tui)

        self.assertFalse(cfg.is_connected())
        self.assertEqual(cfg.provider, "")
        self.assertEqual(cfg.model, "")
        self.assertEqual(cfg.keys, {})
        self.assertEqual(len(notices), 1)
        self.assertEqual(notices[0][0], "Bağlantı Kesildi")
        self.assertIn("commandcode sağlayıcısının bağlantısı kesildi", notices[0][1])
        self.assertIn("/connect", notices[0][1])
        self.assertIn("API anahtarları silindi", notices[0][1])
        restore.assert_called_once_with(cfg, "")

    def test_disconnected_splash_shortcuts_display_connect_on_various_widths(self):
        import pathlib
        import tempfile
        from ayascode_tui import render_opencode_splash, strip_ansi

        path = pathlib.Path(tempfile.mkdtemp()) / "config.json"
        cfg = self._config(path)
        cfg.disconnect()

        for width in (50, 60, 72, 80, 120):
            disconnected = strip_ansi(render_opencode_splash(config=cfg, width=width, height=24, color=False))
            sc_line = next((line for line in disconnected.splitlines() if "komutlar" in line and "çıkış" in line), None)
            self.assertIsNotNone(sc_line, f"Shortcut line not found for width {width}")
            self.assertIn("/connect", sc_line)
            self.assertNotIn("/disconnect", sc_line)
            self.assertLessEqual(len(sc_line), width)

    def test_execute_turn_error_does_not_print_orphan_prefix_before_modal(self):
        import pathlib
        import tempfile
        from ayascode import execute_turn
        from ayascode_context import ConversationManager
        from ayascode_providers import ProviderError

        path = pathlib.Path(tempfile.mkdtemp()) / "config.json"
        cfg = self._config(path)
        conversation = ConversationManager(cfg)

        class InteractiveTUI:
            simple = False

            def is_interactive(self):
                return True

            def format_markdown(self, text):
                return text

        provider = MagicMock()
        provider.chat.side_effect = ProviderError(
            "HTTP 403: Your Go plan doesn't include API access. Upgrade at https://commandcode.ai/billing",
            status_code=403,
        )

        notices = []
        restore = MagicMock()

        def show_notice(title, message, **kwargs):
            notices.append((title, message))
            if "restore_background" in kwargs and callable(kwargs["restore_background"]):
                kwargs["restore_background"]()

        output = io.StringIO()
        with patch("ayascode.can_use_raw_terminal", return_value=True):
            with patch("ayascode.create_provider", return_value=provider):
                with patch("ayascode._restore_connect_splash", restore):
                    with patch("ayascode.show_notice_centered", side_effect=show_notice):
                        with redirect_stdout(output):
                            success = execute_turn("test question", cfg, conversation, [], tui=InteractiveTUI())

        self.assertFalse(success)
        self.assertEqual(len(notices), 1)
        self.assertNotIn("AyasCode:", output.getvalue())
        restore.assert_called_once_with(cfg, "")

    def test_execute_turn_error_in_nonraw_interactive_tui_restores_splash(self):
        import pathlib
        import tempfile
        from ayascode import execute_turn
        from ayascode_context import ConversationManager
        from ayascode_providers import ProviderError

        path = pathlib.Path(tempfile.mkdtemp()) / "config.json"
        cfg = self._config(path)
        conversation = ConversationManager(cfg)

        class InteractiveTUI:
            simple = False

            def is_interactive(self):
                return True

            def format_markdown(self, text):
                return text

        provider = MagicMock()
        provider.chat.side_effect = ProviderError(
            "HTTP 403: Your Go plan doesn't include API access. Upgrade at https://commandcode.ai/billing",
            status_code=403,
        )

        restore = MagicMock()
        output = io.StringIO()
        with patch("ayascode.can_use_raw_terminal", return_value=False):
            with patch("ayascode.create_provider", return_value=provider):
                with patch("ayascode._restore_connect_splash", restore):
                    with redirect_stdout(output):
                        success = execute_turn("ping", cfg, conversation, [], tui=InteractiveTUI())

        self.assertFalse(success)
        restore.assert_called_once_with(cfg, "")
        self.assertIn("Command Code API Plan Kısıtı (Go Plan)", output.getvalue())
        self.assertNotIn("AyasCode:", output.getvalue())




class TestGeminiErrorAndDisconnectQA(unittest.TestCase):
    def test_extract_clean_error_parses_json_arrays_and_objects(self):
        from ayascode import extract_clean_error

        # Google Gemini 404 JSON format
        google_json = (
            'HTTP 404: [{\n'
            '  "error": {\n'
            '    "code": 404,\n'
            '    "message": "This model models/gemini-2.0-flash is no longer available. Please update your code to use models/gemini-3.6-flash.",\n'
            '    "status": "NOT_FOUND"\n'
            '  }\n'
            '}] (0.38s)'
        )
        cleaned = extract_clean_error(google_json)
        self.assertIn("This model models/gemini-2.0-flash is no longer available", cleaned)
        self.assertNotIn("NOT_FOUND", cleaned)
        self.assertNotIn("{", cleaned)
        self.assertNotIn("}", cleaned)

        # OpenAI format
        openai_json = '{"error": {"message": "Invalid API key provided", "type": "invalid_request_error"}}'
        self.assertEqual(extract_clean_error(openai_json), "Invalid API key provided")

        # Plain message
        plain = "Ağ bağlantısı zaman aşımına uğradı."
        self.assertEqual(extract_clean_error(plain), "Ağ bağlantısı zaman aşımına uğradı.")

    def test_gemini_404_deprecated_model_diagnosis(self):
        from ayascode import diagnose_provider_error

        raw_err = (
            'HTTP 404: [{\n'
            '  "error": {\n'
            '    "code": 404,\n'
            '    "message": "This model models/gemini-2.0-flash is no longer available. Please update your code to use models/gemini-3.6-flash for the latest features and improvements.",\n'
            '    "status": "NOT_FOUND"\n'
            '  }\n'
            '}]'
        )
        diagnostic = diagnose_provider_error("gemini", raw_err)
        self.assertIsNotNone(diagnostic)
        self.assertEqual(diagnostic.title, "Model Kullanımdan Kaldırılmış (404)")
        self.assertIn("gemini-2.0-flash is no longer available", diagnostic.description)
        self.assertNotIn("NOT_FOUND", diagnostic.description)
        self.assertTrue(any("gemini-3.6-flash" in s for s in diagnostic.solutions))
        self.assertTrue(any("/model" in s for s in diagnostic.solutions))

    def test_other_provider_404_model_not_found_diagnosis(self):
        from ayascode import diagnose_provider_error

        raw_err = 'HTTP 404: {"error": {"message": "The model `gpt-old` does not exist or you do not have access to it."}}'
        diagnostic = diagnose_provider_error("openai", raw_err)
        self.assertIsNotNone(diagnostic)
        self.assertEqual(diagnostic.title, "Model Bulunamadı veya Kaldırılmış (404)")
        self.assertIn("gpt-old", diagnostic.description)
        self.assertTrue(any("/model" in s for s in diagnostic.solutions))

    def test_gemini_connect_wizard_shows_clean_404_diagnostic_modal(self):
        import pathlib
        import tempfile
        from ayascode import run_connect_wizard
        from ayascode_context import ConversationManager

        cfg = Config(
            provider="",
            model="",
            config_file=pathlib.Path(tempfile.mkdtemp()) / "config.json",
        )

        class InteractiveTUI:
            simple = False

            def __init__(self):
                self.selections = iter(["gemini", "gemini-3.6-flash"])

            def is_interactive(self):
                return True

            def prompt_select(self, title, options, **kwargs):
                return next(self.selections)

        tui = InteractiveTUI()
        raw_404 = (
            'HTTP 404: [{\n'
            '  "error": {\n'
            '    "code": 404,\n'
            '    "message": "This model models/gemini-2.0-flash is no longer available. Please update your code to use models/gemini-3.6-flash.",\n'
            '    "status": "NOT_FOUND"\n'
            '  }\n'
            '}]'
        )
        notice = MagicMock()
        with patch("ayascode.can_use_raw_terminal", return_value=True):
            with patch("ayascode.read_text_input_centered", return_value="dummy-gemini-key"):
                with patch("ayascode.run_provider_test", return_value=(False, raw_404, 0.38)):
                    with patch("ayascode.show_notice_centered", notice):
                        with redirect_stdout(io.StringIO()):
                            run_connect_wizard(cfg, tui, ConversationManager(cfg))

        self.assertEqual(notice.call_args.args[0], "Model Kullanımdan Kaldırılmış (404)")
        notice_body = notice.call_args.args[1]
        self.assertIn("gemini-2.0-flash is no longer available", notice_body)
        self.assertNotIn("NOT_FOUND", notice_body)
        self.assertNotIn('"code": 404', notice_body)
        self.assertIn("API anahtarınız kaydedildi", notice_body)

    def test_disconnect_clears_saved_keys_so_no_provider_ticked_in_wizard(self):
        import pathlib
        import tempfile
        from ayascode import run_connect_wizard
        from ayascode_context import ConversationManager

        path = pathlib.Path(tempfile.mkdtemp()) / "config.json"
        cfg = Config(
            provider="commandcode",
            model="deepseek/deepseek-v4-flash",
            config_file=path,
        )
        cfg.set_api_key("saved-commandcode-key")
        cfg.set_api_key("saved-gemini-key", "gemini")

        self.assertTrue(cfg.has_api_key("commandcode"))
        self.assertTrue(cfg.has_api_key("gemini"))

        prev = cfg.disconnect()
        self.assertEqual(prev, "commandcode")
        self.assertEqual(cfg.provider, "")
        self.assertEqual(cfg.model, "")
        self.assertEqual(cfg.keys, {})

        captured_options = []
        captured_current = None

        class InteractiveTUI:
            simple = False

            def is_interactive(self):
                return True

            def prompt_select(self, title, options, **kwargs):
                nonlocal captured_options, captured_current
                captured_options = list(options)
                captured_current = kwargs.get("current")
                return ""

        tui = InteractiveTUI()
        with patch.dict(os.environ, {"COMMANDCODE_API_KEY": "", "GEMINI_API_KEY": ""}, clear=False):
            with patch("ayascode.can_use_raw_terminal", return_value=True):
                with redirect_stdout(io.StringIO()):
                    run_connect_wizard(cfg, tui, ConversationManager(cfg))

        self.assertEqual(captured_current, "")
        opt_dict = dict(captured_options)
        self.assertIn("commandcode", opt_dict)
        self.assertTrue(opt_dict["commandcode"].startswith("[ ]"), f"Expected [ ] but got: {opt_dict['commandcode']}")
        self.assertNotIn("[✓]", opt_dict["commandcode"])
        self.assertTrue(opt_dict["gemini"].startswith("[ ]"), f"Expected [ ] but got: {opt_dict['gemini']}")
        self.assertNotIn("[✓]", opt_dict["gemini"])

    def test_multiple_streamed_tool_calls_preserve_individual_thought_signatures(self):
        from ayascode_context import ConversationManager

        cfg = Config(provider="gemini", config_file=pathlib.Path(tempfile.mkdtemp()) / "config.json")
        cfg.model = "gemini-3.6-flash"
        cfg.keys["gemini"] = "test-key"
        provider = OpenAICompatibleProvider(cfg)

        chunk1 = {
            "choices": [{
                "delta": {
                    "tool_calls": [
                        {
                            "index": 0,
                            "id": "call_list",
                            "function": {"name": "list_files", "arguments": '{"dir":'},
                        },
                        {
                            "index": 1,
                            "id": "call_read",
                            "function": {"name": "read_file", "arguments": '{"path":'},
                        },
                    ]
                },
                "finish_reason": None,
            }]
        }
        chunk2 = {
            "choices": [{
                "delta": {
                    "tool_calls": [
                        {
                            "index": 0,
                            "function": {"arguments": '"."}'},
                            "extra_content": {"google": {"thought_signature": "sig_list_123"}},
                        },
                        {
                            "index": 1,
                            "function": {"arguments": '"main.py"}'},
                            "extra_content": {"google": {"thought_signature": "sig_read_456"}},
                        },
                    ]
                },
                "finish_reason": "tool_calls",
            }]
        }

        class FakeStream:
            def __init__(self, chunks):
                self._lines = b"".join(
                    f"data: {json.dumps(chunk)}\n\n".encode("utf-8") for chunk in chunks
                ) + b"data: [DONE]\n\n"

            def __iter__(self):
                return iter(self._lines.splitlines(keepends=True))

            def close(self):
                pass

        conversation = ConversationManager(cfg)
        conversation.add_user("List files and read main")
        with patch("ayascode_providers.urllib.request.urlopen", return_value=FakeStream([chunk1, chunk2])):
            response = provider.chat(conversation.get_messages(), tools=[{"name": "list_files"}, {"name": "read_file"}])
            conversation.add_assistant(response.text, response.tool_calls)

        self.assertEqual(len(response.tool_calls), 2)
        tc_dicts = [tc.to_dict() for tc in response.tool_calls]
        self.assertEqual(tc_dicts[0]["extra_content"]["google"]["thought_signature"], "sig_list_123")
        self.assertEqual(tc_dicts[1]["extra_content"]["google"]["thought_signature"], "sig_read_456")

        # Verify conversation history preserves both in payload format
        messages = conversation.get_messages()
        assistant_msg = messages[-1]
        self.assertEqual(len(assistant_msg["tool_calls"]), 2)
        self.assertEqual(
            assistant_msg["tool_calls"][0]["extra_content"]["google"]["thought_signature"],
            "sig_list_123",
        )
        self.assertEqual(
            assistant_msg["tool_calls"][1]["extra_content"]["google"]["thought_signature"],
            "sig_read_456",
        )

    def test_execute_turn_gemini_thought_signature_400_noninteractive(self):
        from ayascode import execute_turn
        from ayascode_context import ConversationManager
        from ayascode_providers import ProviderError

        cfg = Config(provider="gemini", config_file=pathlib.Path(tempfile.mkdtemp()) / "config.json")
        cfg.model = "gemini-3.6-flash"
        cfg.keys["gemini"] = "test-key"
        conversation = ConversationManager(cfg)

        class NoninteractiveTUI:
            simple = True

            def is_interactive(self):
                return False

            def format_markdown(self, text):
                return text

        user_error = (
            "HTTP 400: Function call is missing a thought_signature in functionCall parts. "
            "This is required for tools to work correctly, and missing thought_signature may lead to "
            "degraded model performance. Additional data, function call `default_api:list_files` , position 6. "
            "Please refer to https://ai.google.dev/gemini-api/docs/thought-signatures for more details."
        )

        provider = MagicMock()
        provider.chat.side_effect = ProviderError(user_error, status_code=400)

        output = io.StringIO()
        with patch("ayascode.create_provider", return_value=provider):
            with redirect_stdout(output):
                result = execute_turn("list files", cfg, conversation, [], tui=NoninteractiveTUI())

        self.assertFalse(result)
        out_text = output.getvalue()
        self.assertIn("Gemini Araç Çağrısı İmza Hatası (400)", out_text)
        self.assertIn("/clear", out_text)
        self.assertNotIn("AyasCode:", out_text)

    def test_diagnose_gemini_thought_signature_user_exact_error_string(self):
        from ayascode import diagnose_provider_error

        user_error = (
            "HTTP 400: Function call is missing a thought_signature in functionCall parts. "
            "This is required for tools to work correctly, and missing thought_signature may lead to "
            "degraded model performance. Additional data, function call `default_api:list_files` , position 6. "
            "Please refer to https://ai.google.dev/gemini-api/docs/thought-signatures for more details."
        )
        diag = diagnose_provider_error("gemini", user_error)
        self.assertIsNotNone(diag)
        self.assertEqual(diag.title, "Gemini Araç Çağrısı İmza Hatası (400)")
        self.assertIn("imzasını sonraki istekte bulamadı", diag.description)
        self.assertTrue(any("/clear" in s for s in diag.solutions))


class TestGeminiSignatureRecovery(unittest.TestCase):
    def _config(self):
        import pathlib
        import tempfile

        return Config(
            provider="gemini",
            model="gemini-3.6-flash",
            config_file=pathlib.Path(tempfile.mkdtemp()) / "config.json",
        )

    def test_prunes_unsigned_gemini3_tool_step_and_results(self):
        from ayascode_context import ConversationManager

        conversation = ConversationManager(self._config())
        conversation.add_user("old request")
        conversation.add_assistant("", [{
            "id": "old-call",
            "type": "function",
            "function": {"name": "list_files", "arguments": "{}"},
        }])
        conversation.add_tool_result("old-call", "list_files", {"success": True})

        pruned = conversation.prune_unsigned_gemini_tool_calls()

        self.assertEqual(pruned, 1)
        self.assertTrue(any(m.get("role") == "user" and m.get("content") == "old request" for m in conversation.messages))
        self.assertFalse(any(m.get("role") == "tool" for m in conversation.messages))
        self.assertFalse(any(m.get("tool_calls") for m in conversation.messages))

    def test_signed_first_parallel_call_keeps_unsigned_sibling(self):
        from ayascode_context import ConversationManager

        conversation = ConversationManager(self._config())
        conversation.add_user("parallel request")
        conversation.add_assistant("", [
            {
                "id": "call-1",
                "extra_content": {"google": {"thought_signature": "sig-1"}},
                "function": {"name": "list_files", "arguments": "{}"},
            },
            {
                "id": "call-2",
                "function": {"name": "read_file", "arguments": "{}"},
            },
        ])

        self.assertEqual(conversation.prune_unsigned_gemini_tool_calls(), 0)
        self.assertEqual(len(conversation.messages[-1]["tool_calls"]), 2)

    def test_signature_400_prunes_history_and_retries_once_without_tools(self):
        from ayascode import execute_turn
        from ayascode_context import ConversationManager
        from ayascode_providers import ProviderError

        cfg = self._config()
        conversation = ConversationManager(cfg)

        class NoninteractiveTUI:
            simple = True

            def is_interactive(self):
                return False

            def format_markdown(self, text):
                return text

        captured = {}

        def first_call(**kwargs):
            conversation.add_assistant("", [{
                "id": "legacy-call",
                "type": "function",
                "function": {"name": "list_files", "arguments": "{}"},
            }])
            conversation.add_tool_result("legacy-call", "list_files", {"success": True})
            raise ProviderError(
                "HTTP 400: Function call is missing a thought_signature in functionCall parts.",
                status_code=400,
            )

        def fallback_call(**kwargs):
            captured.update(kwargs)
            return MagicMock(text="The request needs filesystem tools to complete.", tool_calls=[])

        provider = MagicMock()
        call_index = 0

        def dispatch(**kwargs):
            nonlocal call_index
            call_index += 1
            return first_call(**kwargs) if call_index == 1 else fallback_call(**kwargs)

        provider.chat.side_effect = dispatch
        output = io.StringIO()
        with patch("ayascode.create_provider", return_value=provider):
            with patch("ayascode.execute_tool") as execute_tool:
                with redirect_stdout(output):
                    ok = execute_turn(
                        "Inspect files",
                        cfg,
                        conversation,
                        [{"name": "list_files"}],
                        tui=NoninteractiveTUI(),
                    )

        self.assertTrue(ok)
        self.assertEqual(provider.chat.call_count, 2)
        self.assertIsNone(captured["tools"])
        self.assertTrue(any("Ara\u00e7lar bu yeniden denemede kapal\u0131" in m.get("content", "") for m in captured["messages"] if m.get("role") == "system"))
        self.assertFalse(any(m.get("tool_call_id") == "legacy-call" for m in captured["messages"]))
        self.assertFalse(execute_tool.called)
        self.assertIn("The request needs filesystem tools", output.getvalue())
        self.assertFalse(any(m.get("tool_call_id") == "legacy-call" for m in conversation.messages))

    def test_failed_fallback_rolls_back_the_poisoned_user_turn(self):
        from ayascode import execute_turn
        from ayascode_context import ConversationManager
        from ayascode_providers import ProviderError

        cfg = self._config()
        conversation = ConversationManager(cfg)
        checkpoint = list(conversation.messages)

        class NoninteractiveTUI:
            simple = True

            def is_interactive(self):
                return False

        def first_call(**kwargs):
            conversation.add_assistant("", [{
                "id": "legacy-call",
                "function": {"name": "list_files", "arguments": "{}"},
            }])
            conversation.add_tool_result("legacy-call", "list_files", {"success": True})
            raise ProviderError("HTTP 400: missing thought_signature", status_code=400)

        provider = MagicMock()
        call_index = 0

        def dispatch(**kwargs):
            nonlocal call_index
            call_index += 1
            if call_index == 1:
                return first_call(**kwargs)
            raise ProviderError("HTTP 503: unavailable", status_code=503)

        provider.chat.side_effect = dispatch
        with patch("ayascode.create_provider", return_value=provider):
            with redirect_stdout(io.StringIO()):
                ok = execute_turn("Inspect files", cfg, conversation, [], tui=NoninteractiveTUI())

        self.assertFalse(ok)
        self.assertEqual(conversation.messages, checkpoint)

    def test_system_prompt_avoids_stock_greetings_and_false_tool_claims(self):
        from ayascode import _toolless_fallback_messages
        from ayascode_context import build_system_prompt

        prompt = build_system_prompt(self._config())
        self.assertIn("Gereksiz kal\u0131p selamlama", prompt)
        self.assertIn("do\u011fru ve do\u011fal", prompt)
        original = [{"role": "system", "content": "base prompt"}, {"role": "user", "content": "task"}]
        fallback = _toolless_fallback_messages(original)
        self.assertIn("yap\u0131ld\u0131\u011f\u0131n\u0131 iddia etme", fallback[0]["content"])
        self.assertEqual(original[0]["content"], "base prompt")

    def test_connect_signature_context_does_not_blame_the_api_key(self):
        from ayascode import _connect_failure_context, diagnose_provider_error

        diagnostic = diagnose_provider_error(
            "gemini",
            "HTTP 400: Function call is missing a thought_signature",
        )
        self.assertIsNotNone(diagnostic)
        context = _connect_failure_context(diagnostic)
        self.assertIn("/clear", context)
        self.assertNotIn("API anahtarınız kaydedildi", context)



class TestGeminiAutoPruningAndErrorUXQA(unittest.TestCase):
    def _config(self, provider="gemini", model="gemini-3.6-flash"):
        import pathlib
        import tempfile
        return Config(
            provider=provider,
            model=model,
            config_file=pathlib.Path(tempfile.mkdtemp()) / "config.json",
        )

    def test_toolless_fallback_grammar_negative_instruction(self):
        from ayascode import _toolless_fallback_messages
        messages = [{"role": "system", "content": "base prompt"}]
        fallback = _toolless_fallback_messages(messages)
        content = fallback[0]["content"]
        self.assertIn("Dosya okuyup yazamaz veya komut \u00e7al\u0131\u015ft\u0131ramazs\u0131n", content)
        self.assertNotIn("Dosya okuma/yazma veya komut \u00e7al\u0131\u015ft\u0131rma", content)

    def test_preflight_pruning_in_execute_turn_informs_user_and_runs_toolless(self):
        from ayascode import execute_turn
        from ayascode_context import ConversationManager

        cfg = self._config()
        conversation = ConversationManager(cfg)
        conversation.add_user("earlier turn")
        conversation.add_assistant("", [{
            "id": "stale-call",
            "function": {"name": "list_files", "arguments": "{}"},
        }])
        conversation.add_tool_result("stale-call", "list_files", {"files": []})

        class NoninteractiveTUI:
            simple = True
            def is_interactive(self):
                return False
            def format_markdown(self, text):
                return text

        captured = {}
        def mock_chat(**kwargs):
            captured.update(kwargs)
            return MagicMock(text="Toolless answer", tool_calls=[])

        provider = MagicMock()
        provider.chat.side_effect = mock_chat

        output = io.StringIO()
        with patch("ayascode.create_provider", return_value=provider):
            with redirect_stdout(output):
                ok = execute_turn("now do this", cfg, conversation, [{"name": "list_files"}], tui=NoninteractiveTUI())

        self.assertTrue(ok)
        self.assertIn("[Bilgi] 1 imzas\u0131z ara\u00e7 ad\u0131m\u0131 ge\u00e7mi\u015ften temizlendi, ara\u00e7s\u0131z devam ediliyor.", output.getvalue())
        self.assertIsNone(captured.get("tools"))
        self.assertIn("Toolless answer", output.getvalue())

    def test_toolless_fallback_returning_tool_calls_aborts_and_rolls_back(self):
        from ayascode import execute_turn
        from ayascode_context import ConversationManager
        from ayascode_providers import ProviderError

        cfg = self._config()
        conversation = ConversationManager(cfg)
        checkpoint = list(conversation.messages)

        class NoninteractiveTUI:
            simple = True
            def is_interactive(self):
                return False
            def format_markdown(self, text):
                return text

        def first_call(**kwargs):
            raise ProviderError("HTTP 400: Function call is missing a thought_signature", status_code=400)

        def fallback_call(**kwargs):
            # Model disobeys toolless prompt and emits a tool call
            return MagicMock(text="", tool_calls=[{"id": "bad-call", "function": {"name": "list_files", "arguments": "{}"}}])

        call_count = 0
        def dispatch(**kwargs):
            nonlocal call_count
            call_count += 1
            return first_call(**kwargs) if call_count == 1 else fallback_call(**kwargs)

        provider = MagicMock()
        provider.chat.side_effect = dispatch

        notices = []
        with patch("ayascode.create_provider", return_value=provider):
            with patch("ayascode.execute_tool") as mock_exec:
                output = io.StringIO()
                with redirect_stdout(output):
                    ok = execute_turn("test query", cfg, conversation, [{"name": "list_files"}], tui=NoninteractiveTUI())

        self.assertFalse(ok)
        self.assertFalse(mock_exec.called)
        self.assertEqual(conversation.messages, checkpoint)
        self.assertIn("Gemini Ara\u00e7s\u0131z Yedek Yan\u0131t Al\u0131namad\u0131", output.getvalue())

    def test_non_gemini_or_older_gemini_does_not_prune_unsigned_calls(self):
        from ayascode_context import ConversationManager

        # OpenAI provider
        cfg_openai = self._config(provider="openai", model="gpt-4o")
        conv_openai = ConversationManager(cfg_openai)
        conv_openai.add_assistant("", [{"id": "c1", "function": {"name": "list_files", "arguments": "{}"}}])
        conv_openai.add_tool_result("c1", "list_files", {})
        self.assertEqual(conv_openai.prune_unsigned_gemini_tool_calls(), 0)
        self.assertEqual(len(conv_openai.messages[-2]["tool_calls"]), 1)

        # Gemini 1.5
        cfg_gemini15 = self._config(provider="gemini", model="gemini-1.5-flash")
        conv_gemini15 = ConversationManager(cfg_gemini15)
        conv_gemini15.add_assistant("", [{"id": "c2", "function": {"name": "list_files", "arguments": "{}"}}])
        conv_gemini15.add_tool_result("c2", "list_files", {})
        self.assertEqual(conv_gemini15.prune_unsigned_gemini_tool_calls(), 0)
        self.assertEqual(len(conv_gemini15.messages[-2]["tool_calls"]), 1)

    def test_mixed_history_prunes_only_unsigned_turn_and_keeps_signed(self):
        from ayascode_context import ConversationManager

        cfg = self._config()
        conversation = ConversationManager(cfg)
        # Turn 1: signed
        conversation.add_user("step 1")
        conversation.add_assistant("", [{
            "id": "signed-call",
            "extra_content": {"google": {"thought_signature": "valid-sig"}},
            "function": {"name": "list_files", "arguments": "{}"},
        }])
        conversation.add_tool_result("signed-call", "list_files", {"files": ["a.txt"]})

        # Turn 2: unsigned (broken)
        conversation.add_user("step 2")
        conversation.add_assistant("", [{
            "id": "unsigned-call",
            "function": {"name": "read_file", "arguments": "{}"},
        }])
        conversation.add_tool_result("unsigned-call", "read_file", {"content": "hello"})

        pruned = conversation.prune_unsigned_gemini_tool_calls()
        self.assertEqual(pruned, 1)

        # Check that Turn 1 is completely preserved
        self.assertTrue(any(
            m.get("role") == "assistant"
            and m.get("tool_calls")
            and m["tool_calls"][0]["id"] == "signed-call"
            for m in conversation.messages
        ))
        self.assertTrue(any(
            m.get("role") == "tool" and m.get("tool_call_id") == "signed-call"
            for m in conversation.messages
        ))

        # Check that Turn 2's tool call and tool result are purged
        self.assertFalse(any(
            m.get("role") == "tool" and m.get("tool_call_id") == "unsigned-call"
            for m in conversation.messages
        ))
        self.assertFalse(any(
            m.get("role") == "assistant"
            and m.get("tool_calls")
            and any(c.get("id") == "unsigned-call" for c in m.get("tool_calls", []))
            for m in conversation.messages
        ))

    def test_interactive_tui_modal_diagnostics_for_server_5xx_and_connection_errors(self):
        from ayascode import execute_turn
        from ayascode_context import ConversationManager
        from ayascode_providers import ProviderError

        cfg = self._config()
        conversation = ConversationManager(cfg)

        class InteractiveTUI:
            simple = False
            def is_interactive(self):
                return True
            def format_markdown(self, text):
                return text

        notices = []
        def mock_notice(title, message, **kwargs):
            notices.append((title, message))

        # 1. Server 500 error
        p500 = MagicMock()
        p500.chat.side_effect = ProviderError("HTTP 500: Internal Server Error", status_code=500)
        with patch("ayascode.can_use_raw_terminal", return_value=True):
            with patch("ayascode.create_provider", return_value=p500):
                with patch("ayascode.show_notice_centered", side_effect=mock_notice):
                    with patch("ayascode._restore_connect_splash"):
                        execute_turn("hello", cfg, conversation, [], tui=InteractiveTUI())

        self.assertEqual(len(notices), 1)
        self.assertIn("Sunucu Hatas\u0131 (500)", notices[0][0])
        self.assertIn("Birkac dakika bekleyip", notices[0][1].replace("\u00e7", "c"))

        # 2. Connection timeout error
        notices.clear()
        ptimeout = MagicMock()
        ptimeout.chat.side_effect = ProviderError("Connection timed out while connecting to api.google.com")
        with patch("ayascode.can_use_raw_terminal", return_value=True):
            with patch("ayascode.create_provider", return_value=ptimeout):
                with patch("ayascode.show_notice_centered", side_effect=mock_notice):
                    with patch("ayascode._restore_connect_splash"):
                        execute_turn("hello", cfg, conversation, [], tui=InteractiveTUI())

        self.assertEqual(len(notices), 1)
        self.assertIn("Ba\u011flant\u0131 Hatas\u0131", notices[0][0])
        self.assertIn("\u0130nternet", notices[0][1])

    def test_diagnose_provider_error_401_and_429_variations(self):
        from ayascode import diagnose_provider_error

        # 401 via status code
        diag_401 = diagnose_provider_error("openai", "Invalid authentication token", status_code=401)
        self.assertIsNotNone(diag_401)
        self.assertIn("401", diag_401.title)
        self.assertTrue(any("/key" in s for s in diag_401.solutions))

        # 429 via string
        diag_429 = diagnose_provider_error("commandcode", "HTTP 429: Too many requests, rate limit exceeded")
        self.assertIsNotNone(diag_429)
        self.assertIn("429", diag_429.title)
        self.assertTrue(any("/connect" in s for s in diag_429.solutions))


if __name__ == "__main__":
    unittest.main()
