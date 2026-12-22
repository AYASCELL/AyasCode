#!/usr/bin/env python3
"""AyasCode — Zero-dependency autonomous coding agent CLI.
Windows-first, multi-provider, dual-mode (build/plan) terminal assistant.
"""

from __future__ import annotations

import argparse
import datetime
import itertools
import json
import os
import pathlib
import re
import shutil
import sys
import threading
import time
from dataclasses import dataclass
from typing import Any

if sys.stdout and hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
if sys.stderr and hasattr(sys.stderr, "reconfigure"):
    try:
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass

from ayascode_base import (
    APP_NAME,
    VERSION,
    Colors,
    c,
    get_system_info,
    get_backup_dir,
    safe_print,
)
from ayascode_config import Config, PROVIDERS, VALID_MODES
from ayascode_context import ConversationManager, SessionManager, load_workspace_skills
from ayascode_providers import (
    ProviderError,
    create_provider,
    fetch_commandcode_models,
)
from ayascode_tui import (
    BaseTUI,
    BoxChars,
    ChatViewport,
    GoldTheme,
    get_active_viewport,
    calculate_splash_cursor_coords,
    get_theme_palette,
    HistoryManager,
    ScreenManager,
    AlternateScreenSession,
    can_use_raw_terminal,
    clear_screen,
    format_mode_badge,
    split_provider_model,
    SPINNER_FRAMES,
    get_tui,
    load_history,
    normalize_theme_name,
    prompt_select,
    read_text_input_centered,
    SlashRegistry,
    render_bottom_bar,
    render_diff_box,
    render_footer,
    render_header,
    render_help_card,
    render_opencode_splash,
    render_status_card,
    render_todo_card,
    render_tool_card,
    render_block_tool,
    block_tool_title,
    format_markdown,
    show_notice_centered,
    save_history_entry,
)
from ayascode_workspace import execute_tool, get_tool_definitions, read_todos, run_command

# Guarantee crash-free console printing across Windows encodings
print = safe_print


BANNER = r"""
    _                      ____          _      
   / \  _   _  __ _ ___   / ___|___   __| | ___ 
  / _ \| | | |/ _` / __| | |   / _ \ / _` |/ _ \
 / ___ \ |_| | (_| \__ \ | |__| (_) | (_| |  __/
/_/   \_\__, |\__,_|___/  \____\___/ \__,_|\___|
        |___/                                   
"""


def setup_terminal() -> None:
    """Configures terminal output encoding and colors."""
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    if hasattr(sys.stderr, "reconfigure"):
        try:
            sys.stderr.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    Colors.setup()


DISCONNECTED_MSG = "Bağlantı yok — /connect ile kurun"


GEMINI_SIGNATURE_ERROR_TITLE = "Gemini Ara\u00e7 \u00c7a\u011fr\u0131s\u0131 \u0130mza Hatas\u0131 (400)"


@dataclass(frozen=True)
class ProviderDiagnostic:
    title: str
    description: str
    solutions: tuple[str, ...]

    def as_text(self) -> str:
        return "\n".join(
            [self.description, "", "Yapabilecekleriniz:", *(f"• {item}" for item in self.solutions)]
        )


def extract_clean_error(error: str | Exception) -> str:
    """Extracts a clean, human-readable error message from raw provider strings or JSON payloads."""
    message = str(error).strip()
    for start_char in ("[", "{"):
        idx = message.find(start_char)
        if idx != -1:
            end_char = "]" if start_char == "[" else "}"
            r_idx = message.rfind(end_char)
            if r_idx > idx:
                candidate = message[idx : r_idx + 1]
                try:
                    data = json.loads(candidate)
                    if isinstance(data, list) and data and isinstance(data[0], dict):
                        data = data[0]
                    if isinstance(data, dict):
                        err = data.get("error", data)
                        if isinstance(err, dict):
                            msg = err.get("message") or err.get("msg")
                            if msg:
                                prefix = message[:idx].strip().rstrip(":")
                                return f"{prefix}: {msg}".strip() if prefix else str(msg).strip()
                        elif isinstance(err, str):
                            prefix = message[:idx].strip().rstrip(":")
                            return f"{prefix}: {err}".strip() if prefix else str(err).strip()
                except Exception:
                    pass
    return message


def diagnose_provider_error(
    provider_id: str,
    error: str | Exception,
    status_code: int | None = None,
) -> ProviderDiagnostic | None:
    """Recognizes actionable provider errors, including Gemini tool-call signature failures."""
    message = str(error)
    code = status_code or getattr(error, "status_code", None)
    if code is None:
        match = re.search(r"\bHTTP\s+(\d{3})\b", message, re.IGNORECASE)
        code = int(match.group(1)) if match else None

    normalized = message.casefold().replace("’", "'")

    # Gemini 3 requires the thought signature on function calls to be echoed in history.
    if (
        provider_id.casefold() == "gemini"
        and code == 400
        and ("thought_signature" in normalized or "thoughtsignature" in normalized)
    ):
        return ProviderDiagnostic(
            title=GEMINI_SIGNATURE_ERROR_TITLE,
            description=(
                "Gemini, \u00f6nceki ara\u00e7 \u00e7a\u011fr\u0131s\u0131n\u0131n imzas\u0131n\u0131 sonraki istekte bulamad\u0131 "
                "ve iste\u011fi reddetti. Bu tur tamamlanmad\u0131."
            ),
            solutions=(
                "Hatal\u0131 ara\u00e7 ge\u00e7mi\u015fini /clear ile temizleyip tekrar deneyin.",
                "Hata tekrarlan\u0131rsa /connect ile Gemini modelini yeniden se\u00e7in veya ba\u015fka bir sa\u011flay\u0131c\u0131 deneyin.",
            ),
        )

    # 1. Command Code Go plan 403 API restriction
    if (
        provider_id.casefold() == "commandcode"
        and code == 403
        and "go plan" in normalized
        and ("billing" in normalized or "api access" in normalized)
    ):
        return ProviderDiagnostic(
            title="Command Code API Plan Kısıtı (Go Plan)",
            description="API anahtarınız geçerli fakat hesabınız API erişimi içermeyen Go planında.",
            solutions=(
                "https://commandcode.ai/billing adresinden Provider veya üstü plana geçiş yapabilirsiniz.",
                "/connect yazarak ücretsiz kullanılabilen sağlayıcılardan birini bağlayabilirsiniz: Google Gemini (ücretsiz API), Groq, OpenRouter veya yerel Ollama.",
            ),
        )

    if code == 401:
        return ProviderDiagnostic(
            title="Kimlik Do\u011frulama Hatas\u0131 (401)",
            description="Sa\u011flay\u0131c\u0131 API iste\u011fini do\u011frulayamad\u0131. Anahtar ge\u00e7ersiz, eksik veya bu model i\u00e7in yetkisiz olabilir.",
            solutions=(
                "/key <api-anahtar\u0131> ile anahtar\u0131 tekrar girin.",
                "/connect ile sa\u011flay\u0131c\u0131 ve model ayarlar\u0131n\u0131 kontrol edin.",
            ),
        )

    if code == 429:
        return ProviderDiagnostic(
            title="H\u0131z veya Kota S\u0131n\u0131r\u0131 A\u015f\u0131ld\u0131 (429)",
            description="Sa\u011flay\u0131c\u0131 iste\u011fi h\u0131z s\u0131n\u0131r\u0131na veya hesap kotas\u0131na tak\u0131ld\u0131.",
            solutions=(
                "Biraz bekleyip iste\u011fi yeniden deneyin; s\u00fcrerse sa\u011flay\u0131c\u0131 panelindeki kota ve kullan\u0131m durumunu kontrol edin.",
                "/connect ile ba\u015fka bir model veya sa\u011flay\u0131c\u0131 se\u00e7ebilirsiniz.",
            ),
        )

    # 2. Gemini / Provider 404 Deprecated or Not Found model
    if code == 404 or "not_found" in normalized or "no longer available" in normalized:
        clean_text = extract_clean_error(message)
        if provider_id.casefold() == "gemini":
            title = "Model Kullanımdan Kaldırılmış (404)"
            description = (
                f"Seçilen Gemini modeli artık kullanılamıyor veya bulunamadı.\n{clean_text}"
                if clean_text
                else "Seçilen Gemini modeli artık kullanılamıyor veya bulunamadı."
            )
            solutions = (
                "/model komutuyla güncel modellerden birini (örn. gemini-3.6-flash veya gemini-3.8-flash) seçebilirsiniz.",
                "/connect yazarak sağlayıcı ve model yapılandırmasını güncelleyebilirsiniz.",
            )
        else:
            title = "Model Bulunamadı veya Kaldırılmış (404)"
            description = (
                f"Seçilen model bulunamadı veya kullanımdan kaldırılmış.\n{clean_text}"
                if clean_text
                else "Seçilen model bulunamadı veya kullanımdan kaldırılmış."
            )
            solutions = (
                "/model komutuyla sağlayıcının desteklediği güncel bir model seçebilirsiniz.",
                "/connect yazarak sağlayıcı ve model yapılandırmasını güncelleyebilirsiniz.",
            )
        return ProviderDiagnostic(
            title=title,
            description=description,
            solutions=solutions,
        )

    return None


def _requires_gemini_tool_signature(config: Config) -> bool:
    model_id = (config.model or "").casefold().rsplit("/", 1)[-1]
    return config.provider.casefold() == "gemini" and model_id.startswith("gemini-3")


def _has_required_gemini_tool_signature(resp: Any) -> bool:
    if not resp.tool_calls:
        return True
    first_call = resp.tool_calls[0]
    extra = getattr(first_call, "extra_content", None) or {}
    google = extra.get("google", {}) if isinstance(extra, dict) else {}
    signature = google.get("thought_signature") if isinstance(google, dict) else None
    return isinstance(signature, str) and bool(signature)


def _toolless_fallback_messages(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Add a one-request safety instruction without changing saved conversation history."""
    instruction = (
        "Ara\u00e7lar bu yeniden denemede kapal\u0131. Dosya okuyup yazamaz veya komut \u00e7al\u0131\u015ft\u0131ramazs\u0131n. "
        "Ara\u00e7lar\u0131n \u00f6nceki ad\u0131mlarda \u00e7al\u0131\u015fm\u0131\u015f olabilece\u011fini dikkate al; ancak mevcut ge\u00e7mi\u015fte "
        "sonucu g\u00f6r\u00fcnmeyen bir i\u015flemin yap\u0131ld\u0131\u011f\u0131n\u0131 iddia etme veya tekrarlama. "
        "Yaln\u0131zca g\u00f6r\u00fcnen ba\u011flamdan yan\u0131t ver; iste\u011fi ara\u00e7s\u0131z tamamlayam\u0131yorsan bunu a\u00e7\u0131k\u00e7a belirt."
    )
    result = [dict(message) for message in messages]
    for message in result:
        if message.get("role") == "system":
            message["content"] = f"{message.get('content', '')}\n\n{instruction}"
            break
    else:
        result.insert(0, {"role": "system", "content": instruction})
    return result


def _connect_failure_context(diagnostic: ProviderDiagnostic) -> str:
    if diagnostic.title == GEMINI_SIGNATURE_ERROR_TITLE:
        return "Bu hata API anahtarından değil, oturumdaki araç çağrısı geçmişinden kaynaklanıyor. /clear ile geçmişi temizleyip tekrar deneyin."
    if diagnostic.title.startswith("Model Kullan"):
        return "API anahtarınız kaydedildi; /model ile desteklenen güncel bir model seçip tekrar deneyin."
    if diagnostic.title.startswith("Kimlik Doğrulama"):
        return "Girilen anahtar yapılandırmaya kaydedildi ancak sağlayıcı kabul etmedi; /key ile doğru anahtarı girin."
    if diagnostic.title.startswith("Hız veya Kota"):
        return "API anahtarınız yapılandırmada; sağlayıcı panelindeki kota ve kullanım durumunu kontrol edin."
    return "API anahtarınız kaydedildi."


class Spinner:
    def __init__(self, message: str = "Bağlantı test ediliyor...") -> None:
        self.message = message
        self.frames = itertools.cycle(SPINNER_FRAMES)
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def _spin(self) -> None:
        while not self._stop.is_set():
            frame = next(self.frames)
            sys.stdout.write(f"\r{frame} {self.message}")
            sys.stdout.flush()
            self._stop.wait(0.08)
        sys.stdout.write("\r" + " " * (len(self.message) + 2) + "\r")
        sys.stdout.flush()

    def __enter__(self) -> "Spinner":
        if sys.stdout.isatty():
            self._thread = threading.Thread(target=self._spin, daemon=True)
            self._thread.start()
        else:
            print(f"{c(self.message, Colors.YELLOW)}")
        return self

    def __exit__(self, *exc: object) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=1.0)
            self._thread = None


def run_provider_test(config: Config, show_spinner: bool = True) -> tuple[bool, str, float]:
    if not show_spinner:
        return create_provider(config).test_connection()
    with Spinner(f"Bağlantı test ediliyor... ({config.provider} - {config.model})"):
        prov = create_provider(config)
        return prov.test_connection()


def print_banner(config: Config) -> None:
    """Prints startup ASCII banner with status info."""
    print(c(BANNER, GoldTheme.ACCENT, Colors.BOLD))
    mode_badge = (
        c(f"[{config.mode.upper()}]", Colors.GREEN, Colors.BOLD)
        if config.mode == "build"
        else c(f"[{config.mode.upper()} - SALT-OKUNUR]", Colors.YELLOW, Colors.BOLD)
    )
    prov_label = PROVIDERS.get(config.provider, {}).get("label", config.provider)
    if config.is_connected():
        model_str = f"Sağlayıcı: {c(prov_label, GoldTheme.ACCENT)} ({config.model})"
    else:
        model_str = f"{c(DISCONNECTED_MSG, Colors.YELLOW)}"
    print(f"  {c(APP_NAME, Colors.BOLD)} v{VERSION} | Mod: {mode_badge} | {model_str}")
    print(f"  Dizin: {c(os.getcwd(), Colors.DIM)}")
    print(f"  Yardım için {c('/help', Colors.BRIGHT_YELLOW)}, bağlantı için {c('/connect', Colors.BRIGHT_GREEN)} yazabilirsiniz.\n")


def print_help() -> None:
    """Prints REPL slash commands."""
    print(f"\n{c('=== AyasCode Komutlar\u0131 ===', Colors.BOLD, GoldTheme.ACCENT)}")
    print(f"  {c('/help', Colors.YELLOW):<24} Bu yard\u0131m mesaj\u0131n\u0131 g\u00f6sterir.")
    print(f"  {c('/connect', Colors.YELLOW):<24} Sa\u011flay\u0131c\u0131, API anahtar\u0131 ve model kurulum sihirbaz\u0131.")
    print(f"  {c('/disconnect', Colors.YELLOW):<24} T\u00fcm kay\u0131tl\u0131 API anahtarlar\u0131n\u0131 siler ve ba\u011flant\u0131y\u0131 kapat\u0131r.")
    print(f"  {c('/baseurl <url>', Colors.YELLOW):<24} \u00d6zel sunucu veya proxy API endpoint adresi ayarlar.")
    print(f"  {c('/mode <build|plan>', Colors.YELLOW):<24} \u00c7al\u0131\u015fma modunu de\u011fi\u015ftirir (build: geli\u015ftirme, plan: salt-okunur).")
    print(f"  {c('/provider <ad>', Colors.YELLOW):<24} Sa\u011flay\u0131c\u0131y\u0131 de\u011fi\u015ftirir (/provider ile listelenir).")
    print(f"  {c('/model <ad>', Colors.YELLOW):<24} Aktif modeli de\u011fi\u015ftirir (/model ile listelenir).")
    print(f"  {c('/key <api-anahtar\u0131>', Colors.YELLOW):<24} Aktif sa\u011flay\u0131c\u0131 i\u00e7in API anahtar\u0131n\u0131 g\u00fcvenli kaydeder.")
    print(f"  {c('/test', Colors.YELLOW):<24} Aktif sa\u011flay\u0131c\u0131 ba\u011flant\u0131s\u0131n\u0131 ve gecikmesini test eder.")
    print(f"  {c('/status', Colors.YELLOW):<24} Oturum, yap\u0131land\u0131rma ve token durumunu listeler.")
    print(f"  {c('/sessions', Colors.YELLOW):<24} Kaydedilmi\u015f konu\u015fmalar\u0131 listeler.")
    print(f"  {c('/session new|load|rename', Colors.YELLOW):<24} Oturum olu\u015fturur, y\u00fckler veya adland\u0131r\u0131r.")
    print(f"  {c('/diff', Colors.YELLOW):<24} \u00c7al\u0131\u015fma a\u011fac\u0131ndaki de\u011fi\u015fiklik \u00f6zetini g\u00f6sterir.")
    print(f"  {c('/', Colors.YELLOW):<24} Etkile\u015fimli komut paletini a\u00e7ar.")
    print(f"  {c('/theme [gold|night|matrix]', Colors.YELLOW):<24} Terminal renk temas\u0131n\u0131 de\u011fi\u015ftirir.")
    print(f"  {c('/skill [ad]', Colors.YELLOW):<24} Proje becerilerini listeler; beceri i\u00e7eri\u011fini g\u00f6sterir.")
    print(f"  {c('/todo', Colors.YELLOW):<24} G\u00f6rev plan\u0131n\u0131 ve tamamlanma durumunu g\u00f6sterir.")
    print(f"  {c('/clear', Colors.YELLOW):<24} Terminal ekran\u0131n\u0131 ve konu\u015fma ge\u00e7mi\u015fini temizler.")
    print(f"  {c('/exit', Colors.YELLOW):<24} AyasCode'dan \u00e7\u0131kar.")
    print()


def run_doctor(config: Config) -> None:
    """Performs system diagnostic and connectivity checks."""
    print(f"\n{c('=== AyasCode Sistem ve Bağlantı Kontrolü (Doctor) ===', Colors.BOLD, GoldTheme.ACCENT)}")
    info = get_system_info()
    print(f"  İşletim Sistemi:  {info['os']} {info['os_release']} ({info['architecture']})")
    print(f"  Python Sürümü:    {info['python_version']}")
    print(f"  Çalışma Dizini:   {info['cwd']}")
    print(f"  Varsayılan Kod:   {info['default_encoding']} (stdout: {info['stdout_encoding']})")

    # Check write access
    try:
        test_file = os.path.join(os.getcwd(), f".ayascode_test_{int(time.time())}")
        with open(test_file, "w") as f:
            f.write("test")
        try:
            os.remove(test_file)
        except Exception:
            pass
        print(f"  Yazma İzni:       {c('OK', Colors.GREEN)}")
    except Exception as e:
        print(f"  Yazma İzni:       {c(f'BAŞARISIZ ({e})', Colors.RED)}")
        print(
            f"    {c('UYARI: Lütfen bir proje dizinine geçin (`cd %USERPROFILE%\\\\Documents\\\\project\\\\...`), System32 veya korumalı sistem dizinlerinden çalıştırmayın.', Colors.YELLOW)}"
        )

    # Check backup directory
    try:
        backup_dir = get_backup_dir()
        expected_local = pathlib.Path.cwd().resolve() / f".{APP_NAME.lower()}" / "backups"
        if backup_dir.resolve() == expected_local:
            print(f"  Yedek Dizini:     {backup_dir} ({c('Aktif', Colors.GREEN)})")
        else:
            print(f"  Yedek Dizini:     {backup_dir} ({c('Fallback Aktif', Colors.YELLOW)})")
    except Exception as e:
        print(f"  Yedek Dizini:     {c(f'BAŞARISIZ (yazma izni yok - {e})', Colors.RED)}")

    # Check provider & keys
    print(f"\n{c('--- Sağlayıcı Durumu ---', Colors.BOLD)}")
    for p_id, p_info in PROVIDERS.items():
        key = config.get_api_key(p_id)
        has_key = bool(key)
        is_active = p_id == config.provider
        marker = c("[AKTİF] ", Colors.GREEN, Colors.BOLD) if is_active else "        "

        if not p_info.get("key", True):
            key_status = c("Anahtar gerekmez", Colors.DIM)
        elif has_key:
            masked = key[:4] + "..." + key[-4:] if len(key) > 8 else "****"
            key_status = c(f"Yapılandırıldı ({masked})", Colors.GREEN)
        else:
            env_var = p_info.get("env", "")
            key_status = c(f"Eksik (Gerekli: {env_var} veya /key)", Colors.YELLOW)

        print(f"  {marker}{p_info['label']:<26} -> {key_status}")

    print(f"\nAktif Sağlayıcı: {c(config.provider or 'Tanımlanmadı', Colors.BOLD, GoldTheme.ACCENT)} (Model: {config.model or 'Tanımlanmadı'})")
    if not config.is_connected():
        print(f"{c(DISCONNECTED_MSG, Colors.YELLOW)}\n")
    else:
        print("Bağlantıyı test etmek için REPL içinde /test komutunu çalıştırabilirsiniz.\n")


def _vp_print(text: str = "", **kwargs: Any) -> None:
    """Routes output to the active ChatViewport if present, otherwise falls back to print."""
    vp = get_active_viewport()
    if vp is not None:
        vp.add_message(text)
        vp.render()
    else:
        print(text, **kwargs)


class TurnDisplay:
    """Turn-scoped output handler that routes to ChatViewport or falls back to print."""

    def __init__(self, config: Config, use_viewport: bool = True) -> None:
        self.config = config
        self.vp: ChatViewport | None = get_active_viewport() if use_viewport else None
        self._prefix_shown = False
        self._streaming = False
        self._stream_buf = ""
        self._rendered_len = 0
        self._tool_msg: int | None = None
        self._tool_title: str | None = None

    def _ensure_prefix(self) -> None:
        if self._prefix_shown:
            return
        self._prefix_shown = True
        if self.vp:
            self.vp.add_message("")
            self.vp.render()

    def _render_block(self, title: str, lines: list[str], status: str, error: str = "") -> str:
        width = self.vp._term_size()[0] if self.vp else 80
        return render_block_tool(
            title=title,
            lines=lines,
            status=status,
            width=width,
            palette=self.vp.palette if self.vp else GoldTheme,
            error=error,
        )

    def begin(self) -> None:
        """Flags the turn as generating so the status row reacts at dispatch time.

        The activity indicator must appear when the request is sent, not when the
        first token lands — otherwise a slow model reads as a frozen prompt.
        """
        if not self.vp:
            return
        self.vp.is_streaming = True
        self.vp.render()

    def show_stream(self, chunk: str) -> None:
        self._ensure_prefix()
        if not self.vp:
            print(chunk, end="", flush=True)
            return
        if not self._streaming:
            self._streaming = True
            self.vp.is_streaming = True
        self._stream_buf += chunk
        # Re-render the live answer as markdown so fenced code opens its own
        # window while streaming instead of showing raw ``` markers.
        if "\n" in chunk or "`" in chunk or len(self._stream_buf) - self._rendered_len >= 24:
            self._repaint_stream()

    def _repaint_stream(self) -> None:
        if not self.vp:
            return
        width = self.vp._term_size()[0]
        self._rendered_len = len(self._stream_buf)
        self.vp.update_last(format_markdown(self._stream_buf, width=width))
        self.vp.render()

    def show_tool_start(self, tool_name: str, args_summary: str) -> None:
        title = block_tool_title(tool_name, args_summary)
        self._tool_title = title
        if self.vp:
            self.vp.add_message(self._render_block(title, [], "running"))
            self._tool_msg = len(self.vp.messages) - 1
            self.vp.render()
        else:
            print(f"\n  {c('▶', GoldTheme.GOLD)} {c(tool_name, Colors.BOLD, GoldTheme.ACCENT)} {args_summary}", flush=True)

    def show_tool_end(self, tool_name: str, status: str = "tamamlandı") -> None:
        failed = status.startswith("hata:")
        detail = status.split(":", 1)[1].strip() if failed else status
        title = self._tool_title or block_tool_title(tool_name)
        self._tool_title = None
        window = self._render_block(
            title,
            [] if failed else [detail],
            "error" if failed else "done",
            error=(detail or "nedeni bildirilmedi") if failed else "",
        )
        if self.vp:
            if self._tool_msg is not None and self._tool_msg < len(self.vp.messages):
                self.vp.update_at(self._tool_msg, window)
            else:
                self.vp.add_message(window)
            self._tool_msg = None
            self.vp.render()
        else:
            icon = c("!", Colors.RED) if failed else c("✓", Colors.GREEN)
            print(f"  {icon} {c(tool_name, Colors.BOLD, GoldTheme.ACCENT)} — {status}", flush=True)

    def show_info(self, text: str) -> None:
        if self.vp:
            self.vp.add_message(c(f"[Bilgi] {text}", Colors.YELLOW))
            self.vp.render()
        else:
            print(c(f"[Bilgi] {text}", Colors.YELLOW))

    def show_error(self, text: str) -> None:
        if self.vp:
            self.vp.add_message(c(f"[HATA] {text}", Colors.RED, Colors.BOLD))
            self.vp.render()
        else:
            print(f"\n{c('[HATA]', Colors.RED, Colors.BOLD)} {text}")

    def end_stream(self) -> None:
        if self.vp:
            if self._stream_buf and self._rendered_len != len(self._stream_buf):
                self._repaint_stream()
            self.vp.is_streaming = False
            self._streaming = False
        if not self.vp:
            print()

    def show_turn_summary(self, duration: float) -> None:
        model = self.config.model or ""
        provider = self.config.provider or ""
        mode = self.config.mode or "build"
        badge = format_mode_badge(mode, colorize=True)
        provider, model = split_provider_model(provider, model)
        model_str = f"{provider} ({model})" if provider and model else (provider or model)
        if self.vp:
            pal = self.vp.palette
            badge = format_mode_badge(mode, colorize=True, theme=self.vp.theme_name)
            summary = f" {c('▣', pal.ACCENT)} {badge} · {c(model_str, pal.TEXT)} · {c(f'{duration:.1f}s', pal.MUTED)} "
            self.vp.add_message(summary)
            self.vp.render()
        else:
            summary = f" ▣ {badge} · {model_str} · {duration:.1f}s "
            print(f"\n{c(summary, GoldTheme.MUTED)}")

    def finish(self) -> None:
        if self.vp:
            self.vp.is_streaming = False


def execute_turn(
    user_prompt: str,
    config: Config,
    conversation: ConversationManager,
    tools: list[dict[str, Any]],
    max_steps: int = 25,
    tui: BaseTUI | None = None,
) -> bool:
    """Executes a full ReAct loop turn (user prompt -> LLM -> tools -> LLM final answer)."""
    import time as _time
    _turn_start = _time.monotonic()
    display = TurnDisplay(config, use_viewport=get_active_viewport() is not None)
    pruned_before_turn = conversation.prune_unsigned_gemini_tool_calls()
    turn_checkpoint = list(conversation.messages)
    conversation.add_user(user_prompt)
    provider = create_provider(config)
    active_tui = tui or get_tui()
    is_interactive_tui = active_tui.is_interactive() and not getattr(active_tui, "simple", False)
    tool_fallback_used = bool(pruned_before_turn)
    if pruned_before_turn:
        display.show_info(f"{pruned_before_turn} imzasız araç adımı geçmişten temizlendi, araçsız devam ediliyor.")

    def note_error_in_transcript(title: str) -> None:
        # Leaves a one-line trace in the chat so the turn does not look like it
        # silently vanished once the modal is dismissed.
        vp = get_active_viewport()
        if vp is None:
            return
        vp.add_message(f"{Colors.RED}\u2717 {title}{Colors.RESET}")
        vp.add_message("")

    def display_diagnostic(diagnostic: ProviderDiagnostic) -> None:
        if is_interactive_tui and can_use_raw_terminal():
            note_error_in_transcript(diagnostic.title)
            show_notice_centered(
                diagnostic.title,
                diagnostic.as_text(),
                restore_background=lambda: _restore_connect_splash(config, ""),
            )
        else:
            if is_interactive_tui:
                _restore_connect_splash(config, "")
            print(f"\n{c(diagnostic.title, Colors.YELLOW, Colors.BOLD)}")
            print(diagnostic.as_text())

    def report_provider_error(error: ProviderError) -> None:
        display.finish()
        diagnostic = diagnose_provider_error(config.provider, error)
        if diagnostic:
            display_diagnostic(diagnostic)
            return
        clean_err = extract_clean_error(error)
        code = getattr(error, "status_code", None)
        if code is None:
            match = re.search(r"\bHTTP\s+(\d{3})\b", str(error), re.IGNORECASE)
            code = int(match.group(1)) if match else None

        if is_interactive_tui and can_use_raw_terminal():
            if code and code >= 500:
                modal_title = f"Sunucu Hatas\u0131 ({code})"
                modal_body = (
                    f"Sa\u011flay\u0131c\u0131 taraf\u0131nda bir sunucu hatas\u0131 olu\u015ftu.\n{clean_err}\n\n"
                    "Yapabilecekleriniz:\n"
                    "\u2022 Birka\u00e7 dakika bekleyip iste\u011fi tekrar deneyin.\n"
                    "\u2022 Sorun devam ederse /connect ile ba\u015fka bir sa\u011flay\u0131c\u0131 veya model se\u00e7ebilirsiniz."
                )
            elif any(tok in clean_err.casefold() for tok in ("timed out", "timeout", "connection refused", "connecterror", "connection error")):
                modal_title = "Ba\u011flant\u0131 Hatas\u0131"
                modal_body = (
                    f"Sa\u011flay\u0131c\u0131ya ula\u015f\u0131lamad\u0131 veya ba\u011flant\u0131 zaman a\u015f\u0131m\u0131na u\u011frad\u0131.\n{clean_err}\n\n"
                    "Yapabilecekleriniz:\n"
                    "\u2022 \u0130nternet ba\u011flant\u0131n\u0131z\u0131 kontrol edip tekrar deneyin.\n"
                    "\u2022 Yerel bir sa\u011flay\u0131c\u0131 (\u00f6rn. Ollama) kullan\u0131yorsan\u0131z \u00e7al\u0131\u015ft\u0131\u011f\u0131ndan emin olun."
                )
            else:
                modal_title = "Sa\u011flay\u0131c\u0131 Ba\u011flant\u0131 Hatas\u0131"
                modal_body = clean_err

            note_error_in_transcript(modal_title)
            show_notice_centered(
                modal_title,
                modal_body,
                restore_background=lambda: _restore_connect_splash(config, ""),
            )
        else:
            if is_interactive_tui:
                _restore_connect_splash(config, "")
            print(f"\n{c('[HATA]', Colors.RED, Colors.BOLD)} {clean_err}")

    for step in range(max_steps):
        display._prefix_shown = False
        current_response_text = []

        def on_stream_text(chunk: str) -> None:
            current_response_text.append(chunk)
            display.show_stream(chunk)

        def call_toolless_fallback() -> Any:
            if current_response_text:
                display.end_stream()
                current_response_text.clear()
                display._prefix_shown = False
            return provider.chat(
                messages=_toolless_fallback_messages(conversation.get_messages()),
                tools=None,
                on_text=on_stream_text,
            )

        def ask_user_to_choose(question: str, options: list[dict[str, str]]) -> str | None:
            labels = [option["label"] for option in options]
            choices = [
                (str(index), option["label"] + (f" — {option['description']}" if option.get("description") else ""))
                for index, option in enumerate(options)
            ]
            if is_interactive_tui:
                selected = active_tui.prompt_select(
                    question,
                    choices,
                    centered=can_use_raw_terminal(),
                    max_visible=8,
                )
                if selected is None:
                    return None
                try:
                    return labels[int(selected)]
                except (ValueError, IndexError):
                    return None
            if not getattr(sys.stdin, "isatty", lambda: False)():
                raise RuntimeError("Soru yalnızca etkileşimli terminalde yanıtlanabilir.")
            print(f"\n{question}")
            for index, option in enumerate(options, 1):
                suffix = f" — {option['description']}" if option.get("description") else ""
                print(f"  {index}. {option['label']}{suffix}")
            while True:
                answer = input("Seçiminiz (1-{}): ".format(len(options))).strip()
                if answer.isdigit() and 1 <= int(answer) <= len(options):
                    return labels[int(answer) - 1]
                print("Listeden bir numara girin.")

        try:
            display.begin()
            if tool_fallback_used:
                resp = call_toolless_fallback()
            else:
                resp = provider.chat(
                    messages=conversation.get_messages(),
                    tools=tools,
                    on_text=on_stream_text,
                )
                if (
                    _requires_gemini_tool_signature(config)
                    and resp.tool_calls
                    and not _has_required_gemini_tool_signature(resp)
                ):
                    # Do not run a tool call that cannot be safely continued by Gemini 3.
                    tool_fallback_used = True
                    resp = call_toolless_fallback()
        except ProviderError as pe:
            diagnostic = diagnose_provider_error(config.provider, pe)
            is_signature_error = bool(
                diagnostic and diagnostic.title == GEMINI_SIGNATURE_ERROR_TITLE
            )
            if is_signature_error and not tool_fallback_used:
                conversation.prune_unsigned_gemini_tool_calls()
                tool_fallback_used = True
                try:
                    resp = call_toolless_fallback()
                except ProviderError as fallback_error:
                    conversation.messages = turn_checkpoint
                    report_provider_error(fallback_error)
                    return False
                except Exception as fallback_error:
                    conversation.messages = turn_checkpoint
                    note_error_in_transcript("Beklenmeyen Hata")
                    if is_interactive_tui and can_use_raw_terminal():
                        show_notice_centered(
                            "Beklenmeyen Hata",
                            f"{fallback_error}\n\nTekrar deneyin; sürerse /clear ile geçmişi temizleyin.",
                            restore_background=lambda: _restore_connect_splash(config, ""),
                        )
                    else:
                        if is_interactive_tui:
                            _restore_connect_splash(config, "")
                        print(f"\n{c('[BEKLENMEYEN HATA]', Colors.RED, Colors.BOLD)} {fallback_error}")
                    return False
            else:
                if tool_fallback_used:
                    conversation.messages = turn_checkpoint
                report_provider_error(pe)
                return False
        except Exception as e:
            display.finish()
            if tool_fallback_used:
                conversation.messages = turn_checkpoint
            note_error_in_transcript("Beklenmeyen Hata")
            if is_interactive_tui and can_use_raw_terminal():
                show_notice_centered(
                    "Beklenmeyen Hata",
                    f"{e}\n\nTekrar deneyin; sürerse /clear ile geçmişi temizleyin.",
                    restore_background=lambda: _restore_connect_splash(config, ""),
                )
            else:
                if is_interactive_tui:
                    _restore_connect_splash(config, "")
                print(f"\n{c('[BEKLENMEYEN HATA]', Colors.RED, Colors.BOLD)} {e}")
            return False

        if tool_fallback_used and resp.tool_calls:
            conversation.messages = turn_checkpoint
            display.finish()
            display_diagnostic(ProviderDiagnostic(
                title="Gemini Ara\u00e7s\u0131z Yedek Yan\u0131t Al\u0131namad\u0131",
                description="Gemini yedek istekte yine ara\u00e7 \u00e7a\u011fr\u0131s\u0131 d\u00f6nd\u00fcrd\u00fc. Bu ara\u00e7lar \u00e7al\u0131\u015ft\u0131r\u0131lmad\u0131 ve tur tamamlanmad\u0131.",
                solutions=(
                    "/clear ile geçmişi temizleyip tekrar deneyin; sürerse /model ile başka bir model seçin.",
                    "/connect ile başka bir sağlayıcı kullanın.",
                ),

            ))
            return False

        # End streaming
        display.end_stream()

        # If response was not streamed chunk-by-chunk, format with markdown
        if not current_response_text and resp.text:
            display._prefix_shown = False
            display.show_stream(resp.text)
            display.end_stream()

        # Add assistant reply to conversation
        conversation.add_assistant(resp.text, resp.tool_calls)

        # If no tool calls, this turn is finished
        if not resp.tool_calls:
            break

        # Execute requested tools
        for tc in resp.tool_calls:
            tool_name = tc.name
            tool_args = tc.arguments
            tool_id = tc.id
            arg_preview = ", ".join(f"{k}={repr(v)[:50]}" for k, v in tool_args.items())
            display.show_tool_start(tool_name, arg_preview)

            tool_result = execute_tool(
                tool_name,
                tool_args,
                mode=config.mode,
                ask_question_handler=ask_user_to_choose,
            )

            if not tool_result.get("success", False):
                err_msg = tool_result.get("error") or tool_result.get("stderr") or "İşlem başarısız."
                display.show_tool_end(tool_name, f"hata: {err_msg}")
            else:
                status_map = {
                    "read_file": lambda r: f"{r.get('end_line', 0) - r.get('start_line', 0) + 1} satır okundu",
                    "write_file": lambda r: f"{r.get('bytes_written')} bayt yazıldı",
                    "replace_text": lambda r: "güncellendi",
                    "run_command": lambda r: f"çıkış kodu: {r.get('exit_code')} ({r.get('duration')}s)",
                    "list_files": lambda r: f"{r.get('total_items')} öge listelendi",
                    "search_text": lambda r: f"{r.get('total_matches')} eşleşme",
                }
                fmt = status_map.get(tool_name, lambda r: "tamamlandı")
                display.show_tool_end(tool_name, fmt(tool_result))

            conversation.add_tool_result(tool_id, tool_name, tool_result)

    display.show_turn_summary(_time.monotonic() - _turn_start)
    display.finish()
    if not get_active_viewport() and is_interactive_tui:
        cols = shutil.get_terminal_size((80, 24)).columns
        div_len = min(80, max(40, cols))
        safe_print(c("─" * div_len, Colors.DIM))
    return True


def _restore_connect_splash(config: Config, input_text: str = "") -> None:
    """Redraws whichever surface owns the screen behind a centered picker.

    Before the first message that is the landing splash; once a chat is active
    the transcript is repainted instead, so closing a modal (Esc) never throws
    the conversation away.
    """
    viewport = get_active_viewport()
    if viewport is not None:
        viewport.render()
        return
    terminal = shutil.get_terminal_size((80, 24))
    width = max(30, terminal.columns)
    height = max(18, terminal.lines)
    splash = render_opencode_splash(
        config=config,
        width=width,
        height=height,
        cwd=os.getcwd(),
        input_text=input_text,
        theme=config.theme,
    )
    lines = [f"\033[2K\033[1G{line}\033[K" for line in splash.splitlines()]
    try:
        clean_splash = "\r\n".join(lines)
        sys.stdout.write(f"\033[H{clean_splash}\033[J")
        row, col = calculate_splash_cursor_coords(width=width, height=height, theme=config.theme)
        cursor_col = min(width - 2, col + len(input_text))
        sys.stdout.write(f"\033[{row};{cursor_col}H\033[?25h")
        sys.stdout.flush()
    except Exception:
        pass


def _model_picker_options(config: Config) -> tuple[list[str], list[tuple[str, str]]]:
    """Builds model choices from discovery, static fallbacks and current config."""
    models = list(PROVIDERS.get(config.provider, {}).get("models", []) or [])
    api_key = config.get_api_key(config.provider) if config.provider else ""
    if config.provider == "commandcode" and api_key:
        try:
            discovered = fetch_commandcode_models(api_key=api_key, base_url=config.active_url)
        except Exception:
            discovered = []
        if discovered:
            models = discovered

    model_ids: list[str] = []
    seen: set[str] = set()
    for model_id in [*models, config.model]:
        model_id = str(model_id or "").strip()
        normalized = model_id.casefold()
        if model_id and normalized not in seen:
            seen.add(normalized)
            model_ids.append(model_id)

    options = [
        (model_id, f"{model_id}  (seçili)" if model_id == config.model else model_id)
        for model_id in model_ids
    ]
    options.append(("__custom__", "Model kimliğini kendin gir..."))
    return model_ids, options


def run_connect_wizard(config: Config, tui: BaseTUI, conversation: ConversationManager) -> None:
    """Interactive wizard to configure provider, API key, model and verify connectivity."""
    is_interactive = tui.is_interactive() and not getattr(tui, "simple", False)
    modal_tui = is_interactive and can_use_raw_terminal()
    restore_background = None
    if modal_tui:
        restore_background = lambda: _restore_connect_splash(config, "")
    box = BoxChars.get() if modal_tui else None

    # Step 1: Provider selection
    opts = []
    # Order: popular providers first, then others
    popular = ["commandcode", "openrouter", "openai", "anthropic", "gemini", "groq", "deepseek", "mistral", "xai", "ollama", "custom"]
    sorted_provs = sorted(PROVIDERS.keys(), key=lambda p: (0 if p in popular else 1, popular.index(p) if p in popular else p))

    for p_id in sorted_provs:
        p_info = PROVIDERS[p_id]
        has_key = config.has_api_key(p_id)
        tag = "[✓]" if has_key else "[ ]"
        lbl = f"{tag} {p_info.get('label', p_id)}"
        opts.append((p_id, lbl))

    if is_interactive:
        sel_prov = tui.prompt_select(
            "Sağlayıcı Seçimi (/connect)",
            opts,
            current=config.provider,
            centered=modal_tui,
            restore_background=restore_background,
        )
    else:
        print(f"\n{c('=== Sağlayıcı Seçimi ===', Colors.BOLD, GoldTheme.ACCENT)}")
        for p_id, lbl in opts:
            print(f"  {lbl} ({p_id})")
        current_hint = config.provider if config.provider else "yok"
        choice = input(f"Sağlayıcı seçin [{current_hint}]: ").strip().lower()
        sel_prov = choice if choice in PROVIDERS else (config.provider if config.provider else "")

    if not sel_prov or sel_prov not in PROVIDERS:
        if not modal_tui:
            print(c("Seçim iptal edildi.", Colors.DIM))
        return

    config.set_provider(sel_prov)
    prov_info = PROVIDERS[sel_prov]
    if not modal_tui:
        print(f"\nSeçilen Sağlayıcı: {c(prov_info.get('label', sel_prov), Colors.BOLD, GoldTheme.ACCENT)}")

    # Step 2: Key configuration (if required)
    if prov_info.get("key", True):
        curr_key = config.get_api_key(sel_prov)
        if modal_tui:
            default_key = curr_key if curr_key else ""
            new_key = read_text_input_centered(
                title=f"API Anahtarı ({prov_info.get('label', sel_prov)})",
                prompt="> ",
                mask=True,
                default=default_key,
                box=box,
                restore_background=restore_background,
            )
            if new_key is None:
                return
            if new_key != default_key:
                config.set_api_key(new_key, sel_prov)
        else:
            masked = (curr_key[:4] + "..." + curr_key[-4:]) if len(curr_key) > 8 else ("(Yapılandırıldı)" if curr_key else "(Tanımlanmadı)")
            print(f"Mevcut API Anahtarı: {c(masked, Colors.YELLOW)}")
            env_var = prov_info.get("env", "")
            env_names = [env_var] + list(prov_info.get("env_aliases", []) or []) if env_var else list(prov_info.get("env_aliases", []) or [])
            if any(os.environ.get(name) for name in env_names if name):
                print(f"Not: '{env_var}' ortam değişkeni sistemde tanımlı.")
            new_key = input("Yeni API anahtarını girin (mevcut olanı korumak için Enter): ").strip()
            if new_key:
                config.set_api_key(new_key, sel_prov)
                print(c("✓ API anahtarı kaydedildi.", Colors.GREEN))

    # Step 3: Model selection
    models = list(prov_info.get("models", []))
    live_failed = False
    if sel_prov == "commandcode":
        try:
            live = fetch_commandcode_models(
                api_key=config.get_api_key(sel_prov),
                base_url=config.active_url,
            )
        except Exception:
            live = []
        if live:
            models = live
        else:
            live_failed = bool(config.get_api_key(sel_prov))
    if models and is_interactive:
        m_opts = [(m, m) for m in models]
        m_opts.append(("__custom__", "Özel model adı gir..."))
        title_extra = " — Canlı liste alınamadı (API erişimi gerekli)" if live_failed else ""
        sel_m = tui.prompt_select(
            f"Model Seçimi ({sel_prov}){title_extra}",
            m_opts,
            current=config.model,
            centered=modal_tui,
            restore_background=restore_background,
            searchable=modal_tui,
            search_placeholder="Model ara",
        )
        if not sel_m:
            return
        if sel_m == "__custom__":
            if modal_tui:
                custom_m = read_text_input_centered(
                    title="Özel Model Adı",
                    prompt="Model: ",
                    mask=False,
                    box=box,
                    restore_background=restore_background,
                )
                if custom_m:
                    config.set_model(custom_m)
                else:
                    return
            else:
                custom_m = input("Model adı girin: ").strip()
                if custom_m:
                    config.set_model(custom_m)
                else:
                    return
        else:
            config.set_model(sel_m)
    elif not models and is_interactive and modal_tui:
        custom_m = read_text_input_centered(
            title="Model Adı",
            prompt="Model: ",
            mask=False,
            default=config.model or prov_info.get("model", ""),
            box=box,
            restore_background=restore_background,
        )
        if custom_m:
            config.set_model(custom_m)
        else:
            return
    elif models:
        if not modal_tui:
            print(f"\nÖnerilen modeller:")
            for m in models:
                print(f"  - {m}")
            custom_m = input(f"Model seçin veya girin [{config.model}]: ").strip()
            if custom_m:
                config.set_model(custom_m)

    conversation.update_system_prompt()
    try:
        success, msg, latency = run_provider_test(config, show_spinner=not modal_tui)
    except Exception as exc:
        success, msg, latency = False, str(exc), 0.0

    if success:
        success_title = "Bağlantı Başarılı"
        success_message = (
            f"Sağlayıcı: {config.provider}\n"
            f"Model: {config.model}\n"
            f"Gecikme: {latency}s\n"
            f"Yanıt: {msg}"
        )
        if modal_tui:
            show_notice_centered(
                success_title,
                success_message,
                restore_background=restore_background,
            )
        else:
            print(f"{c('✓ Bağlantı Başarılı!', Colors.GREEN, Colors.BOLD)} Gecikme: {latency}s")
            print(f"Aktif Model: {c(config.model, Colors.BOLD, GoldTheme.ACCENT)} ({config.provider})\n")
    else:
        diagnostic = diagnose_provider_error(config.provider, msg)
        clean_msg = extract_clean_error(msg)
        if diagnostic:
            failure_title = diagnostic.title
            failure_message = f"{diagnostic.as_text()}\n\n{_connect_failure_context(diagnostic)}"
        else:
            failure_title = "Bağlantı Testi Başarısız"
            failure_message = (
                f"{clean_msg} ({latency}s)\n\n"
                "API anahtarınız kaydedildi — ayarları /connect veya /model ile güncelleyebilirsiniz."
            )
        if modal_tui:
            show_notice_centered(
                failure_title,
                failure_message,
                restore_background=restore_background,
            )
        elif diagnostic:
            print(f"{c(diagnostic.title, Colors.YELLOW, Colors.BOLD)}")
            print(diagnostic.as_text())
            print(f"\nGecikme: {latency}s. {_connect_failure_context(diagnostic)}\n")
        else:
            print(f"{c('! Bağlantı testi başarısız:', Colors.YELLOW, Colors.BOLD)} {clean_msg} ({latency}s)")
            print("API anahtarınız kaydedildi — ayarları /connect veya /model ile güncelleyebilirsiniz.\n")

def repl_loop(config: Config, tui: BaseTUI | None = None) -> None:
    """Interactive command-line loop."""
    if tui is None:
        tui = get_tui()

    is_interactive_tui = tui.is_interactive() and not getattr(tui, "simple", False)

    with tui.screen_session(enabled=is_interactive_tui):
        connected = config.is_connected()
        in_splash = is_interactive_tui
        if is_interactive_tui:
            header_text = tui.render_header(
                mode=config.mode,
                provider=config.provider if connected else "",
                model=config.model if connected else "",
                cwd=os.getcwd(),
                connected=connected,
                theme=config.theme,
            )
            footer_text = tui.render_footer(connected=connected, theme=config.theme)
            if not can_use_raw_terminal():
                print(header_text)
                print(footer_text + "\n")
        else:
            print_banner(config)

        conversation = ConversationManager(config)
        session_manager = SessionManager()
        tools = get_tool_definitions()
        history_mgr = HistoryManager()
        history = history_mgr.load()
        queued_command = ""
        chat_started = False

        while True:
            if is_interactive_tui:
                prompt_str = "> "
            else:
                mode_tag = format_mode_badge(config.mode, colorize=True)
                prompt_str = f"{c('AyasCode', Colors.BOLD)} {mode_tag} > "

            try:
                user_input = queued_command or tui.get_input(
                    prompt=prompt_str,
                    title="Giriş",
                    mode=config.mode,
                    history=history,
                    splash=in_splash and not chat_started,
                    config=config,
                ).strip()
                queued_command = ""
            except (KeyboardInterrupt, EOFError):
                print(f"\n{c('AyasCode oturumu sonlandırıldı. İyi çalışmalar!', GoldTheme.ACCENT)}")
                break

            if not user_input:
                continue

            # A real message pins the session to the chat surface: afterwards closing a
            # modal (Esc), /theme or a provider error must repaint the transcript instead
            # of throwing the user back to the landing screen. Only /clear returns to it.
            if not user_input.startswith("/"):
                in_splash = False
                chat_started = True

            # Create ChatViewport for docked layout in interactive TUI
            # Slash commands are controls, not chat: they neither open the chat
            # surface nor get echoed into the transcript (opencode parity).
            is_slash = user_input.startswith("/")
            if (
                not is_slash
                and is_interactive_tui
                and can_use_raw_terminal()
                and get_active_viewport() is None
            ):
                theme_name = normalize_theme_name(config.theme, default="gold")
                pal = get_theme_palette(theme_name)
                viewport = ChatViewport(config=config, palette=pal, theme_name=theme_name)
                viewport.render()

            # Show user message in viewport
            if get_active_viewport() is not None:
                if not is_slash:
                    vp_active = get_active_viewport()
                    pal = vp_active.palette
                    user_msg = f"{c('▌', pal.ACCENT)} {c(user_input, Colors.BOLD, pal.TEXT)}"
                    vp_active.add_message(user_msg)
                    vp_active.add_message("")
                    vp_active.render()
            else:
                print()

            # Save to persistent history and in-memory list
            history_mgr.append(user_input)
            if not history or history[-1] != user_input:
                history.append(user_input)

            # Slash commands
            if user_input.startswith("/"):
                parts = user_input.split(maxsplit=1)
                cmd = parts[0].lower()
                arg = parts[1].strip() if len(parts) > 1 else ""

                if cmd in {"/", "/commands"}:
                    reg = getattr(tui, "registry", None) or SlashRegistry()
                    options = [(item.name, item.description) for item in reg.all_commands()]
                    restore_bg = (lambda: _restore_connect_splash(config, "")) if can_use_raw_terminal() else None
                    selected = tui.prompt_select("Komut Paleti", options, centered=is_interactive_tui and can_use_raw_terminal(), searchable=True, restore_background=restore_bg)
                    if selected:
                        queued_command = selected
                elif cmd == "/sessions":
                    sessions = session_manager.list_sessions()
                    if not sessions:
                        print("Kaydedilmi\u015f oturum yok.")
                    elif is_interactive_tui:
                        options = [(session["id"], f"{session['name']} \u00b7 {session['id']}") for session in sessions]
                        restore_bg = (lambda: _restore_connect_splash(config, "")) if can_use_raw_terminal() else None
                        selected = tui.prompt_select("Oturum Se\u00e7imi", options, centered=can_use_raw_terminal(), searchable=True, restore_background=restore_bg)
                        if selected:
                            messages = session_manager.load(selected)
                            if messages is not None:
                                conversation.load_messages(messages)
                                print(f"Oturum y\u00fcklendi: {session_manager.current_name}")
                            else:
                                print("Oturum y\u00fcklenemedi \u2014 dosya okunamad\u0131.")
                    else:
                        print("\nKaydedilmi\u015f oturumlar:")
                        for session in sessions:
                            ts = datetime.datetime.fromtimestamp(session.get("updated_at", 0)).strftime("%d.%m %H:%M") if session.get("updated_at") else ""
                            ts_str = f"  {ts}" if ts else ""
                            print(f"  {session['id']}  {session['name']}{ts_str}")
                elif cmd == "/session":
                    action, _, value = arg.partition(" ")
                    action = action.lower()
                    if action == "new":
                        saved_id = session_manager.save(conversation.get_messages())
                        conversation.reset()
                        session_manager.current_id = ""
                        session_manager.current_name = value.strip() or "Yeni Oturum"
                        print(f"Mevcut oturum kaydedildi ({saved_id}). Yeni oturum ba\u015flat\u0131ld\u0131.")
                    elif action == "load" and value.strip():
                        messages = session_manager.load(value.strip())
                        if messages is None:
                            print("Oturum bulunamad\u0131.")
                        else:
                            conversation.load_messages(messages)
                            print(f"Oturum y\u00fcklendi: {session_manager.current_name}")
                    elif action == "rename":
                        name = value.strip().strip('"')
                        if not session_manager.current_id:
                            sessions = session_manager.list_sessions()
                            if sessions:
                                session_manager.current_id = sessions[0]["id"]
                                print(f"Aktif oturum se\u00e7ilmedi, en son oturum hedeflendi: {sessions[0]['name']}")
                            else:
                                session_manager.save(conversation.get_messages())
                        if session_manager.rename(session_manager.current_id, name):
                            print(f"Oturum ad\u0131 g\u00fcncellendi: {name}")
                        else:
                            print("Kullan\u0131m: /session rename <yeni-ad>")
                    else:
                        print("Kullan\u0131m: /session new [ad] | /session load <id> | /session rename <ad>")
                elif cmd == "/diff":
                    result = run_command("git diff --no-ext-diff --unified=2", mode="plan")
                    if result.get("success"):
                        diff_text = result.get("stdout", "").strip()
                        if diff_text:
                            safe_print(render_diff_box(diff_text, title="Çalışma Değişiklikleri"))
                        else:
                            print("Değişiklik bulunamadı.")
                    else:
                        error_text = str(result.get("stderr") or result.get("error") or "").strip()
                        lowered_error = error_text.casefold()
                        if "not a git repository" in lowered_error or "not a git dir" in lowered_error:
                            print("Git deposu bulunamadı; diff özeti gösterilemiyor.")
                        elif error_text:
                            print(f"Diff özeti alınamadı: {error_text.splitlines()[0][:240]}")
                        else:
                            print("Git çalışma alanı bulunamadı; diff özeti alınamadı.")
                elif cmd == "/todo":
                    result = read_todos()
                    if result.get("success"):
                        safe_print(render_todo_card(result.get("todos", [])))
                    else:
                        print(result.get("error", "Görev listesi okunamadı."))
                elif cmd in {"/exit", "/quit"}:
                    print(c("Görüşmek üzere!", GoldTheme.ACCENT))
                    break

                elif cmd == "/disconnect":
                    previous_provider = config.provider
                    had_saved_keys = bool(config.keys)
                    config.disconnect()
                    conversation.update_system_prompt()

                    if not is_interactive_tui:
                        if previous_provider:
                            print(
                                f"{previous_provider} sağlayıcısının bağlantısı kesildi; "
                                "AyasCode'a kaydedilmiş tüm API anahtarları silindi. "
                                "Yeniden bağlanmak için /connect kullanın."
                            )
                        elif had_saved_keys:
                            print("AyasCode'a kaydedilmiş tüm API anahtarları silindi. Yeniden bağlanmak için /connect kullanın.")
                        else:
                            print("Etkin bağlantı veya kayıtlı API anahtarı yok. /connect ile bağlanabilirsiniz.")

                    if is_interactive_tui:
                        connected = False
                        in_splash = True
                        tui.render_header(
                            mode=config.mode,
                            provider="",
                            model="",
                            cwd=os.getcwd(),
                            connected=False,
                            theme=config.theme,
                        )
                        if can_use_raw_terminal():
                            if previous_provider:
                                msg = (
                                    f"{previous_provider} sağlayıcısının bağlantısı kesildi.\n"
                                    "AyasCode'a kaydedilmiş tüm API anahtarları silindi.\n\n"
                                    "Yeniden bağlanmak için /connect kullanabilirsiniz."
                                )
                            elif had_saved_keys:
                                msg = (
                                    "Etkin sağlayıcı yoktu.\n"
                                    "AyasCode'a kaydedilmiş tüm API anahtarları silindi.\n\n"
                                    "Yeniden bağlanmak için /connect kullanabilirsiniz."
                                )
                            else:
                                msg = "Etkin bağlantı veya kayıtlı API anahtarı yok.\n\n/connect ile bağlanabilirsiniz."
                            show_notice_centered(
                                "Bağlantı Kesildi",
                                msg,
                                restore_background=lambda: _restore_connect_splash(config, ""),
                            )
                        else:
                            _restore_connect_splash(config, "")

                elif cmd == "/help":
                    if is_interactive_tui:
                        safe_print(tui.render_help_card() if hasattr(tui, "render_help_card") else render_help_card())
                    else:
                        print_help()

                elif cmd == "/connect":
                    run_connect_wizard(config, tui, conversation)
                    if is_interactive_tui:
                        connected = config.is_connected()
                        in_splash = is_interactive_tui
                        tui.render_header(
                            mode=config.mode,
                            provider=config.provider if connected else "",
                            model=config.model if connected else "",
                            cwd=os.getcwd(),
                            connected=connected,
                            theme=config.theme,
                        )

                elif cmd == "/clear":
                    if get_active_viewport() is not None:
                        get_active_viewport().cleanup()
                    if hasattr(tui, "clear_screen"):
                        tui.clear_screen()
                    else:
                        clear_screen()
                    conversation.reset()
                    connected = config.is_connected()
                    in_splash = is_interactive_tui
                    chat_started = not is_interactive_tui
                    if is_interactive_tui:
                        header_text = tui.render_header(
                            mode=config.mode,
                            provider=config.provider if connected else "",
                            model=config.model if connected else "",
                            cwd=os.getcwd(),
                            connected=connected,
                            theme=config.theme,
                        )
                        footer_text = tui.render_footer(connected=connected, theme=config.theme)
                        if not can_use_raw_terminal():
                            print(header_text)
                            print(footer_text + "\n")
                    else:
                        print_banner(config)
                    print(c("Ekran ve konuşma geçmişi temizlendi.", Colors.GREEN))

                elif cmd == "/status":
                    if is_interactive_tui:
                        safe_print(tui.render_status_card(config, conversation) if hasattr(tui, "render_status_card") else render_status_card(config, conversation))
                    else:
                        prov_disp = config.provider or "Tanımlanmadı"
                        model_disp = config.model or "Tanımlanmadı"
                        base_disp = config.active_url if config.provider else "Tanımlanmadı"
                        print(f"\n{c('=== Oturum Durumu ===', Colors.BOLD, GoldTheme.ACCENT)}")
                        print(f"  Sağlayıcı:      {prov_disp}")
                        print(f"  Model:          {model_disp}")
                        print(f"  Mod:            {config.mode}")
                        print(f"  Base URL:       {base_disp}")
                        print(f"  Geçmiş Mesaj:   {len(conversation.messages)} adet")
                        print(f"  API Key:        {'Ayarlandı' if config.get_api_key() else 'Eksik'}\n")

                elif cmd == "/theme":
                    theme_labels = {
                        "gold": "Gold — sıcak altın vurgular",
                        "night": "Night — gece mavisi ve camgöbeği",
                        "matrix": "Matrix — sade yeşil terminal",
                    }
                    selected_theme = arg.casefold() if arg else ""
                    if not selected_theme and is_interactive_tui:
                        selected_theme = tui.prompt_select(
                            "Görünüm Teması",
                            [(name, label) for name, label in theme_labels.items()],
                            current=config.theme,
                            centered=can_use_raw_terminal(),
                            restore_background=(lambda: _restore_connect_splash(config, "")) if can_use_raw_terminal() else None,
                        ) or ""
                        if not chat_started:
                            in_splash = True
                    elif not selected_theme:
                        print(f"Etkin tema: {config.theme}")
                        print("Kullanım: /theme <gold|night|matrix>")
                        continue

                    if selected_theme:
                        if not config.set_theme(selected_theme):
                            print("Bilinmeyen tema. Seçenekler: gold, night, matrix")
                        else:
                            vp = get_active_viewport()
                            if vp is not None:
                                vp.theme_name = config.theme
                                vp.palette = get_theme_palette(config.theme)
                                vp.render()
                            elif is_interactive_tui and can_use_raw_terminal():
                                in_splash = True
                                show_notice_centered(
                                    "Tema Değiştirildi",
                                    f"Etkin tema: {config.theme}",
                                    restore_background=lambda: _restore_connect_splash(config, ""),
                                )
                            elif is_interactive_tui:
                                connected_now = config.is_connected()
                                print(tui.render_header(
                                    mode=config.mode,
                                    provider=config.provider if connected_now else "",
                                    model=config.model if connected_now else "",
                                    cwd=os.getcwd(),
                                    connected=connected_now,
                                    theme=config.theme,
                                ))
                                print(tui.render_footer(connected=connected_now, theme=config.theme))
                                if not chat_started:
                                    in_splash = True
                            else:
                                print(f"Tema değiştirildi: {config.theme}")

                elif cmd == "/skill":
                    skills = load_workspace_skills(os.getcwd())
                    conversation.update_system_prompt()
                    if not skills:
                        print("Bu çalışma alanında .ayascode/skills/*.md becerisi bulunamadı.")
                    else:
                        selected_skill = None
                        if arg:
                            query = arg.strip().casefold()
                            selected_skill = next((
                                skill for skill in skills
                                if query in {skill["name"].casefold(), pathlib.Path(skill["path"]).stem.casefold(), skill["path"].casefold()}
                            ), None)
                            if selected_skill is None:
                                print("Beceri bulunamadı. /skill ile yüklü becerileri listeleyin.")
                        elif is_interactive_tui:
                            choices = [(skill["path"], f"{skill['name']} — isteme yüklü") for skill in skills]
                            chosen_path = tui.prompt_select(
                                "Proje Becerileri",
                                choices,
                                centered=can_use_raw_terminal(),
                                restore_background=(lambda: _restore_connect_splash(config, "")) if can_use_raw_terminal() else None,
                                searchable=len(choices) > 5,
                            )
                            if not chat_started:
                                in_splash = True
                            selected_skill = next((skill for skill in skills if skill["path"] == chosen_path), None)
                        else:
                            print("Yüklenen proje becerileri:")
                            for skill in skills:
                                print(f"  {skill['name']} ({skill['path']})")

                        if selected_skill:
                            content_text = selected_skill["content"]
                            display_text = content_text[:6000]
                            if len(content_text) > 6000:
                                display_text += f"\n\n... ({len(content_text) - 6000} karakter daha, dosyay\u0131 inceleyin: {selected_skill['path']})"
                            if is_interactive_tui and can_use_raw_terminal():
                                show_notice_centered(
                                    f"Beceri: {selected_skill['name']}",
                                    display_text,
                                    restore_background=lambda: _restore_connect_splash(config, ""),
                                )
                                if not chat_started:
                                    in_splash = True
                            else:
                                print(f"\n{selected_skill['name']} ({selected_skill['path']})\n")
                                print(display_text)

                elif cmd == "/mode":
                    if not arg:
                        if is_interactive_tui:
                            opts = [
                                ("build", "Tam yetki: dosya oluşturma, düzenleme, komut"),
                                ("plan", "Salt-okunur: mimari analiz ve inceleme"),
                            ]
                            sel = tui.prompt_select("Mod Seçimi", opts, current=config.mode)
                            if sel and sel in VALID_MODES:
                                config.set_mode(sel)
                                conversation.update_system_prompt()
                                print(f"Mod değiştirildi: {c(config.mode, Colors.BOLD, Colors.GREEN)}")
                        else:
                            print(f"Mevcut mod: {c(config.mode, Colors.BOLD)}")
                            print(f"Kullanım: /mode <{'|'.join(VALID_MODES)}>")
                    elif arg in VALID_MODES:
                        config.set_mode(arg)
                        conversation.update_system_prompt()
                        print(f"Mod değiştirildi: {c(config.mode, Colors.BOLD, Colors.GREEN)}")
                    else:
                        print(f"{c('Hatalı mod!', Colors.RED)} Geçerli modlar: {', '.join(VALID_MODES)}")

                elif cmd == "/provider":
                    if not arg:
                        if is_interactive_tui:
                            opts = [(p_id, p_info.get("label", p_id)) for p_id, p_info in PROVIDERS.items()]
                            sel = tui.prompt_select("Sağlayıcı Seçimi", opts, current=config.provider)
                            if sel and sel in PROVIDERS:
                                config.set_provider(sel)
                                conversation.update_system_prompt()
                                print(f"Sağlayıcı değiştirildi: {c(config.provider, Colors.BOLD, Colors.GREEN)} (Model: {config.model})")
                        else:
                            curr_prov = config.provider or "Tanımlanmadı"
                            print(f"Mevcut sağlayıcı: {c(curr_prov, Colors.BOLD)}")
                            print(f"Kullanılabilir sağlayıcılar: {', '.join(PROVIDERS.keys())}")
                    elif arg in PROVIDERS:
                        config.set_provider(arg)
                        conversation.update_system_prompt()
                        print(f"Sağlayıcı değiştirildi: {c(config.provider, Colors.BOLD, Colors.GREEN)} (Model: {config.model})")
                    else:
                        print(f"{c('Bilinmeyen sağlayıcı!', Colors.RED)} Seçenekler: {', '.join(PROVIDERS.keys())}")

                elif cmd == "/model":
                    if not arg:
                        available, opts = _model_picker_options(config)

                        if is_interactive_tui and config.provider:
                            modal_tui = can_use_raw_terminal()
                            restore_background = lambda: _restore_connect_splash(config, "")
                            prov_models = set(PROVIDERS.get(config.provider, {}).get("models", []) or [])
                            live_failed = bool(
                                config.provider == "commandcode"
                                and config.get_api_key(config.provider)
                                and set(available) <= prov_models
                            )
                            title_extra = " — Canlı liste alınamadı (API erişimi gerekli)" if live_failed else ""
                            sel = tui.prompt_select(
                                f"Model Seçimi ({config.provider}){title_extra}",
                                opts,
                                current=config.model,
                                centered=modal_tui,
                                restore_background=restore_background,
                                searchable=modal_tui,
                                search_placeholder="Model ara",
                            )
                            chosen_model = sel
                            if sel == "__custom__":
                                if modal_tui:
                                    chosen_model = read_text_input_centered(
                                        title="Özel Model Adı",
                                        prompt="Model: ",
                                        restore_background=restore_background,
                                    )
                                else:
                                    chosen_model = input("Model kimliği: ").strip()
                            if chosen_model and chosen_model != "__custom__":
                                config.set_model(chosen_model)
                                conversation.update_system_prompt()
                                if not modal_tui:
                                    print(f"Model güncellendi: {c(config.model, Colors.BOLD, Colors.GREEN)}")
                            if not chat_started:
                                in_splash = True
                        else:
                            curr_model = config.model or "Tanımlanmadı"
                            print(f"Mevcut model: {c(curr_model, Colors.BOLD)}")
                            if available:
                                print(f"Önerilen modeller: {', '.join(available)}")
                            elif not config.provider:
                                print("Önce /connect veya /provider ile sağlayıcı seçin.")
                    else:
                        config.set_model(arg)
                        conversation.update_system_prompt()
                        print(f"Model güncellendi: {c(config.model, Colors.BOLD, Colors.GREEN)}")

                elif cmd == "/baseurl":
                    if not arg:
                        curr = config.base_url or PROVIDERS.get(config.provider, {}).get("url", "")
                        print(f"Mevcut Base URL: {c(curr, Colors.BOLD, GoldTheme.ACCENT)}")
                        print(f"Kullanım: /baseurl <url> (varsayılana dönmek için: /baseurl reset)")
                    elif arg.lower() in ("reset", "default", "none", "clear"):
                        config.set_base_url("")
                        print(f"{c('✓ Base URL sıfırlandı, sağlayıcı varsayılanı aktif:', Colors.GREEN)} {config.active_url}")
                    else:
                        config.set_base_url(arg)
                        print(f"{c('✓ Base URL güncellendi:', Colors.GREEN)} {config.active_url}")

                elif cmd == "/key":
                    if not arg:
                        print(f"Kullanım: /key <api-anahtarı>")
                    elif not config.provider:
                        print(f"{c('Önce sağlayıcı seçin:', Colors.YELLOW)} /connect veya /provider <ad> ile sağlayıcı belirleyin.")
                    else:
                        config.set_api_key(arg)
                        print(f"{c('API anahtarı başarıyla kaydedildi.', Colors.GREEN)} ({config.provider})")

                elif cmd == "/test":
                    if not config.provider or not config.is_connected():
                        print(f"{c(DISCONNECTED_MSG, Colors.YELLOW)}")
                    else:
                        modal_tui = is_interactive_tui and can_use_raw_terminal()
                        restore_background = (
                            (lambda: _restore_connect_splash(config, "")) if modal_tui else None
                        )
                        try:
                            success, msg, latency = run_provider_test(
                                config,
                                show_spinner=not modal_tui,
                            )
                        except Exception as exc:
                            success, msg, latency = False, str(exc), 0.0
                        if success:
                            title = "Bağlantı Testi Başarılı"
                            message = f"Sağlayıcı: {config.provider}\nModel: {config.model}\nGecikme: {latency}s\nYanıt: {msg}"
                        else:
                            clean_msg = extract_clean_error(msg)
                            diagnostic = diagnose_provider_error(config.provider, msg)
                            if diagnostic:
                                title = diagnostic.title
                                message = f"{diagnostic.as_text()}\n\nGecikme: {latency}s"
                            else:
                                title = "Bağlantı Testi Başarısız"
                                message = f"{clean_msg} ({latency}s)"

                        if modal_tui:
                            show_notice_centered(
                                title,
                                message,
                                restore_background=restore_background,
                            )
                            in_splash = True
                        elif success:
                            print(f"{c('✓ Başarılı!', Colors.GREEN, Colors.BOLD)} Gecikme: {latency}s | Yanıt: {msg}")
                        elif diagnostic:
                            print(f"{c(diagnostic.title, Colors.YELLOW, Colors.BOLD)}")
                            print(diagnostic.as_text())
                            print(f"Gecikme: {latency}s")
                        else:
                            print(f"{c('✗ Bağlantı başarısız:', Colors.RED, Colors.BOLD)} {clean_msg} ({latency}s)")

                else:
                    print(f"{c('Bilinmeyen komut:', Colors.RED)} {cmd}. Yardım için /help yazabilirsiniz.")

                continue

            # Execute normal turn
            if not config.is_connected():
                print(f"{c(DISCONNECTED_MSG, Colors.YELLOW)}")
                continue
            turn_succeeded = execute_turn(user_input, config, conversation, tools, tui=tui)
            session_manager.save(conversation.get_messages())
            if is_interactive_tui and not turn_succeeded and not chat_started:
                if get_active_viewport() is not None:
                    get_active_viewport().cleanup()
                in_splash = True

    # Clean up viewport on REPL exit
    if get_active_viewport() is not None:
        get_active_viewport().cleanup()


def main(argv: list[str] | None = None) -> int:
    setup_terminal()

    parser = argparse.ArgumentParser(
        description=f"{APP_NAME} — Terminal tabanlı yapay zekâ yazılım geliştirme asistanı.",
        prog="ayascode",
    )
    parser.add_argument(
        "-p", "--prompt",
        type=str,
        help="One-shot prompt çalıştır ve çık.",
    )
    parser.add_argument(
        "positional_prompt",
        nargs="?",
        type=str,
        help="Doğrudan prompt çalıştırma (örn: ayascode \"dosyaları listele\").",
    )
    parser.add_argument(
        "--mode",
        choices=VALID_MODES,
        help="Ajan modunu belirler (build: tam yetkili, plan: salt-okunur).",
    )
    parser.add_argument(
        "--provider",
        choices=list(PROVIDERS.keys()),
        help="Kullanılacak sağlayıcıyı belirler.",
    )
    parser.add_argument(
        "--model",
        type=str,
        help="Kullanılacak modeli belirler.",
    )
    parser.add_argument(
        "--doctor",
        action="store_true",
        help="Sistem ve sağlayıcı kontrollerini çalıştırır.",
    )
    tui_group = parser.add_mutually_exclusive_group()
    tui_group.add_argument(
        "--tui",
        dest="tui",
        action="store_true",
        default=None,
        help="Gelişmiş TUI modunu etkinleştirir (varsayılan).",
    )
    tui_group.add_argument(
        "--no-tui", "--simple",
        dest="no_tui",
        action="store_true",
        help="Gelişmiş TUI'yi devre dışı bırakır, klasik sade terminal modunu kullanır.",
    )
    parser.add_argument(
        "-v", "--version",
        action="version",
        version=f"{APP_NAME} {VERSION}",
    )

    args = parser.parse_args(argv)

    if getattr(args, "no_tui", False):
        os.environ["AYASCODE_NO_TUI"] = "1"
    elif getattr(args, "tui", False):
        os.environ.pop("AYASCODE_NO_TUI", None)

    force_simple = bool(getattr(args, "no_tui", False))
    force_tui = bool(getattr(args, "tui", False))
    tui = get_tui(force_simple=force_simple, force_tui=force_tui)

    config = Config.load()

    # Override config with CLI arguments if provided
    if args.provider:
        config.set_provider(args.provider)
    if args.model:
        config.set_model(args.model)
    if args.mode:
        config.set_mode(args.mode)

    if args.doctor:
        run_doctor(config)
        return 0

    target_prompt = args.prompt or args.positional_prompt
    if target_prompt:
        # One-shot mode
        if not config.is_connected():
            print(f"{c(DISCONNECTED_MSG, Colors.YELLOW)}")
            return 2
        conversation = ConversationManager(config)
        tools = get_tool_definitions()
        execute_turn(target_prompt, config, conversation, tools, tui=tui)
        return 0

    # REPL mode
    repl_loop(config, tui=tui)
    return 0


if __name__ == "__main__":
    sys.exit(main())
