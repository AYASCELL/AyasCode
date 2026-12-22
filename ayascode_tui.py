#!/usr/bin/env python3
"""AyasCode TUI (Terminal User Interface) Core.
OpenCode-inspired modular TUI architecture with zero external dependencies by default
and seamless promotion to prompt_toolkit when available.
Phase 2: Header (üst durum çubuğu), Çerçeveli Input (framed input), and Footer.
"""

from __future__ import annotations

import abc
import atexit
from dataclasses import dataclass
import importlib
import importlib.util
import os
import pathlib
import re
import shutil
import signal
import sys
import textwrap
import time
from typing import Any

try:
    import msvcrt
except ImportError:
    msvcrt = None

try:
    import termios
    import tty
except ImportError:
    termios = None
    tty = None

from ayascode_base import APP_NAME, VERSION, Colors, c, safe_print

# Regex pattern matching ANSI escape sequences (colors, styles, cursor codes)
ANSI_ESCAPE_RE = re.compile(r"\x1B(?:[@-Z\\-_]|\[[0-?]*[ -/]*[@-~])")


def strip_ansi(text: str) -> str:
    """Removes ANSI escape sequences from text for accurate column width calculation."""
    if not text:
        return ""
    return ANSI_ESCAPE_RE.sub("", text)


def visible_len(text: str) -> int:
    """Calculates visible character length of text ignoring ANSI escape sequences."""
    return len(strip_ansi(text))


class GoldTheme:
    """AyasCode's default gold palette.

    The 256-colour values are deliberately kept as public constants so the
    palette can be reused by renderers and downstream integrations.  The
    bright-yellow fallback is available for terminals that only support the
    classic 16-colour ANSI palette.
    """

    NAME = "gold"
    RESET = "\033[0m"
    GOLD = "\033[38;5;220m"
    GOLD_LIGHT = "\033[38;5;222m"
    GOLD_MUTED = "\033[38;5;178m"
    GOLD_16 = Colors.BRIGHT_YELLOW
    BORDER = "\033[38;5;244m"
    ACCENT = GOLD
    HIGHLIGHT = GOLD_LIGHT
    TEXT = "\033[38;5;255m"
    MUTED = "\033[38;5;244m"
    SURFACE = "\033[48;5;233m"
    MODE = GOLD
    PLAN = GOLD_LIGHT
    TIP = GOLD
    SELECTION = GOLD
    SELECTION_BG = "\033[48;5;220m"
    SELECTION_FG = "\033[38;5;232m"
    PANEL_BAR = GOLD_MUTED


class NightTheme:
    """Cool cyan palette for a high-contrast night theme."""

    NAME = "night"
    RESET = "\033[0m"
    ACCENT = "\033[38;5;51m"
    HIGHLIGHT = "\033[38;5;123m"
    TEXT = "\033[38;5;255m"
    MUTED = "\033[38;5;110m"
    BORDER = "\033[38;5;39m"
    SURFACE = "\033[48;5;17m"
    MODE = "\033[38;5;48m"
    PLAN = "\033[38;5;214m"
    TIP = ACCENT
    SELECTION = HIGHLIGHT
    SELECTION_BG = "\033[48;5;51m"
    SELECTION_FG = "\033[38;5;232m"
    PANEL_BAR = BORDER


class MatrixTheme:
    """Minimal green palette inspired by classic terminal displays."""

    NAME = "matrix"
    RESET = "\033[0m"
    ACCENT = "\033[38;5;46m"
    HIGHLIGHT = "\033[38;5;120m"
    TEXT = "\033[38;5;194m"
    MUTED = "\033[38;5;71m"
    BORDER = "\033[38;5;34m"
    SURFACE = "\033[48;5;22m"
    MODE = "\033[38;5;46m"
    PLAN = "\033[38;5;190m"
    TIP = ACCENT
    SELECTION = HIGHLIGHT
    SELECTION_BG = "\033[48;5;46m"
    SELECTION_FG = "\033[38;5;232m"
    PANEL_BAR = BORDER


# Both names are useful to callers: the product language uses GoldTheme while
# palette-oriented integrations commonly import GoldPalette.
GoldPalette = GoldTheme


THEME_PALETTES: dict[str, type[Any]] = {
    GoldTheme.NAME: GoldTheme,
    NightTheme.NAME: NightTheme,
    MatrixTheme.NAME: MatrixTheme,
}


def normalize_theme_name(theme: str | None, default: str = "gold") -> str:
    """Normalizes theme aliases and safely falls back to a supported palette."""
    aliases = {
        "default": "gold", "opencode": "gold", "gold": "gold",
        "neon": "night", "cyberpunk": "night", "night": "night",
        "minimal": "matrix", "green": "matrix", "matrix": "matrix",
    }
    candidate = aliases.get(str(theme or "").strip().casefold(), "")
    if candidate in THEME_PALETTES:
        return candidate
    fallback = aliases.get(str(default or "gold").strip().casefold(), "gold")
    return fallback if fallback in THEME_PALETTES else GoldTheme.NAME


def get_theme_palette(theme: str | None = None) -> type[Any]:
    """Returns the named palette class, defaulting safely to Gold."""
    return THEME_PALETTES[normalize_theme_name(theme)]


def theme_color(text: str, style: str, color: bool = True) -> str:
    """Applies one palette style while respecting global ANSI detection."""
    return c(text, style) if color else text


def truncate_visible(text: str, max_width: int, suffix: str = "...") -> str:
    """Truncates text to max_width visible characters without corrupting ANSI codes."""
    if not text or max_width <= 0:
        return ""
    if visible_len(text) <= max_width:
        return text

    suf_len = visible_len(suffix)
    target = max_width - suf_len
    if target <= 0:
        return suffix[:max_width]

    tokens = ANSI_ESCAPE_RE.split(text)
    escapes = ANSI_ESCAPE_RE.findall(text)

    result = []
    curr_len = 0

    for i, token in enumerate(tokens):
        if token:
            for ch in token:
                if curr_len + 1 > target:
                    return "".join(result) + "\033[0m" + suffix
                result.append(ch)
                curr_len += 1
        if i < len(escapes):
            result.append(escapes[i])

    return "".join(result) + "\033[0m" + suffix


def shorten_path(path: str | None, max_len: int = 30) -> str:
    """Intelligently shortens path to fit within max_len columns.
    E.g. C:\\Users\\AYASCELL\\Documents\\project\\AyasCode -> ...\\project\\AyasCode
    """
    if not path:
        return ""
    p = str(path).strip()
    if len(p) <= max_len:
        return p

    sep = "\\" if "\\" in p else "/"
    try:
        parts = [part for part in pathlib.Path(p).parts if part not in (sep, "")]
    except Exception:
        parts = []

    if len(parts) >= 2:
        candidate = f"...{sep}" + sep.join(parts[-2:])
        if len(candidate) <= max_len:
            return candidate

    if parts:
        candidate = f"...{sep}{parts[-1]}"
        if len(candidate) <= max_len:
            return candidate

    if max_len > 3:
        return "..." + p[-(max_len - 3):]
    return p[:max_len]


def is_unicode_supported(encoding: str | None = None) -> bool:
    """Detect whether Unicode box characters can be safely displayed."""
    if os.environ.get("TERM") == "dumb":
        return False
    enc = encoding or getattr(sys.stdout, "encoding", None) or "utf-8"
    enc_norm = enc.lower().replace("-", "").replace("_", "")
    if enc_norm in ("ascii", "cp1252", "cp1254", "cp850", "cp437", "cp857"):
        return False
    try:
        "╭╮╰╯─│┬┴├┤┼".encode(enc)
        return True
    except (UnicodeEncodeError, LookupError, ValueError):
        return False


@dataclass(frozen=True)
class BoxChars:
    """Box drawing character sets for framed panels and cards."""
    tl: str
    tr: str
    bl: str
    br: str
    h: str
    v: str
    t_down: str
    t_up: str
    t_right: str
    t_left: str
    cross: str

    @property
    def top_left(self) -> str:
        return self.tl

    @property
    def top_right(self) -> str:
        return self.tr

    @property
    def bottom_left(self) -> str:
        return self.bl

    @property
    def bottom_right(self) -> str:
        return self.br

    @property
    def horizontal(self) -> str:
        return self.h

    @property
    def vertical(self) -> str:
        return self.v

    @property
    def ml(self) -> str:
        return self.t_right

    @property
    def mr(self) -> str:
        return self.t_left

    @classmethod
    def get(cls, encoding: str | None = None) -> BoxChars:
        return ROUNDED if is_unicode_supported(encoding) else ASCII


ROUNDED = BoxChars(
    tl="╭",
    tr="╮",
    bl="╰",
    br="╯",
    h="─",
    v="│",
    t_down="┬",
    t_up="┴",
    t_right="├",
    t_left="┤",
    cross="┼",
)

ASCII = BoxChars(
    tl="+",
    tr="+",
    bl="+",
    br="+",
    h="-",
    v="|",
    t_down="+",
    t_up="+",
    t_right="+",
    t_left="+",
    cross="+",
)


def get_box_chars(encoding: str | None = None) -> BoxChars:
    """Returns suitable BoxChars based on environment encoding."""
    return BoxChars.get(encoding)


# ---------------------------------------------------------------------------
# Dedicated Window & Terminal Screen Buffer Management (OpenCode Architecture)
# ---------------------------------------------------------------------------

_ALTERNATE_SCREEN_ACTIVE = False


def enter_alternate_screen(stream: Any = None) -> None:
    """Enters DECSET 1049 alternate screen buffer, clears screen, and resets cursor."""
    global _ALTERNATE_SCREEN_ACTIVE
    s = stream or sys.stdout
    try:
        s.write("\033[?1049h\033[2J\033[H\033[?25h")
        s.flush()
        _ALTERNATE_SCREEN_ACTIVE = True
    except Exception:
        pass


def leave_alternate_screen(stream: Any = None) -> None:
    """Leaves DECSET 1049 alternate screen buffer and restores main buffer and cursor."""
    global _ALTERNATE_SCREEN_ACTIVE
    s = stream or sys.stdout
    try:
        s.write("\033[?1049l\033[?25h")
        s.flush()
    except Exception:
        pass
    finally:
        _ALTERNATE_SCREEN_ACTIVE = False


def is_alternate_screen_active() -> bool:
    """Returns whether alternate screen buffer is currently active."""
    return _ALTERNATE_SCREEN_ACTIVE


def clear_screen(stream: Any = None) -> None:
    """Clears screen and moves cursor to home (1, 1)."""
    s = stream or sys.stdout
    try:
        s.write("\033[2J\033[H")
        s.flush()
    except Exception:
        pass


def cursor_goto(row: int, col: int, stream: Any = None) -> None:
    """Moves hardware cursor to absolute (row, col) (1-indexed)."""
    s = stream or sys.stdout
    try:
        s.write(f"\033[{max(1, row)};{max(1, col)}H")
        s.flush()
    except Exception:
        pass


def cursor_show(stream: Any = None) -> None:
    """Ensures hardware cursor is visible."""
    s = stream or sys.stdout
    try:
        s.write("\033[?25h")
        s.flush()
    except Exception:
        pass


def cursor_hide(stream: Any = None) -> None:
    """Hides hardware cursor."""
    s = stream or sys.stdout
    try:
        s.write("\033[?25l")
        s.flush()
    except Exception:
        pass


def calculate_input_cursor_coords(
    terminal_height: int,
    prompt: str = "> ",
    cursor_pos: int = 0,
    width: int | None = None,
) -> tuple[int, int]:
    """Calculates 1-indexed (row, col) coordinates for cursor inside bottom framed input box."""
    row = max(1, terminal_height - 2)
    col = 3 + visible_len(prompt) + cursor_pos
    if width is not None:
        col = max(3, min(col, width - 2))
    return (row, col)


class AlternateScreenSession:
    """Context manager for managing DECSET 1049 alternate screen buffer lifecycle."""

    def __init__(self, stream: Any = None, enabled: bool = True) -> None:
        self.stream = stream or sys.stdout
        self.enabled = enabled
        self._active = False

    def __enter__(self) -> AlternateScreenSession:
        if self.enabled:
            enter_alternate_screen(self.stream)
            self._active = True
        return self

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        if self._active:
            leave_alternate_screen(self.stream)
            self._active = False

    @property
    def is_active(self) -> bool:
        return self._active


class ScreenManager:
    """High-level alternate screen and cursor positioning manager."""
    enter = staticmethod(enter_alternate_screen)
    restore = staticmethod(leave_alternate_screen)
    clear = staticmethod(clear_screen)
    goto = staticmethod(cursor_goto)
    show_cursor = staticmethod(cursor_show)
    hide_cursor = staticmethod(cursor_hide)
    is_active = staticmethod(is_alternate_screen_active)
    calculate_coords = staticmethod(calculate_input_cursor_coords)
    session = AlternateScreenSession


def _restore_screen_on_exit() -> None:
    """atexit handler ensuring terminal returns to main screen buffer on exit/crash."""
    if _mouse_capture_active:
        try:
            _restore_mouse_on_exit()
        except Exception:
            pass
    if _ALTERNATE_SCREEN_ACTIVE:
        try:
            leave_alternate_screen()
        except Exception:
            pass


atexit.register(_restore_screen_on_exit)


_active_viewport: "ChatViewport | None" = None


def get_active_viewport() -> "ChatViewport | None":
    return _active_viewport


class ChatViewport:
    """Scrollable message viewport with a fixed bottom section (input box + footer).

    Layout: rows 1..H-5 are the scrollable message area, H-4..H-2 is the bottom
    section (model info, footer, input box), and H is the terminal height.
    """

    def __init__(
        self,
        config: Any = None,
        palette: type[Any] | None = None,
        theme_name: str = "gold",
    ) -> None:
        self.config = config
        self.palette = palette or GoldTheme
        self.theme_name = theme_name
        self.messages: list[str] = []
        self.scroll_offset: int = 0
        self.is_streaming: bool = False
        global _active_viewport
        _active_viewport = self

    def add_message(self, text: str) -> None:
        self.messages.append(text)
        self.scroll_offset = 0

    def update_last(self, text: str) -> None:
        if self.messages:
            self.messages[-1] = text
        else:
            self.messages.append(text)

    def update_at(self, index: int, text: str) -> None:
        """Replaces an earlier message in place (used to settle a live tool window)."""
        if 0 <= index < len(self.messages):
            self.messages[index] = text

    def append_last(self, chunk: str) -> None:
        if not self.messages:
            self.messages.append(chunk)
        else:
            self.messages[-1] += chunk
        self.render()

    def _wrapped_messages(self, width: int) -> list[str]:
        lines: list[str] = []
        for message in self.messages:
            raw_lines = message.splitlines() or [""]
            for raw_line in raw_lines:
                if visible_len(raw_line) <= width:
                    lines.append(raw_line)
                    continue
                wrapped: list[str] = []
                current = ""
                visible = 0
                active_sgr = ""
                text_tokens = ANSI_ESCAPE_RE.split(raw_line)
                escapes = ANSI_ESCAPE_RE.findall(raw_line)
                for index, token in enumerate(text_tokens):
                    for char in token:
                        if visible == 0 and not current and active_sgr:
                            current += active_sgr
                        current += char
                        visible += 1
                        if visible >= max(1, width):
                            wrapped.append(current + (Colors.RESET if active_sgr else ""))
                            current = ""
                            visible = 0
                    if index < len(escapes):
                        escape = escapes[index]
                        current += escape
                        if escape.startswith("\033[") and escape.endswith("m"):
                            if escape in ("\033[m", "\033[0m"):
                                active_sgr = ""
                            else:
                                active_sgr += escape
                if visible > 0 or not wrapped:
                    wrapped.append(current)
                lines.extend(wrapped)
        return lines

    def render(self) -> None:
        cols, height = self._term_size()
        msg_area_h = max(3, height - 6)
        self._rendered_messages = self._wrapped_messages(cols)
        self._clamp_offset(msg_area_h)
        end = max(0, len(self._rendered_messages) - self.scroll_offset)
        start = max(0, end - msg_area_h)
        visible = self._rendered_messages[start:end]

        for index in range(msg_area_h):
            row = index + 1
            sys.stdout.write(f"\033[{row};1H\033[2K")
            if index < len(visible):
                sys.stdout.write(truncate_visible(visible[index], cols))
        if not self.messages:
            sys.stdout.write(f"\033[2;3H{self.palette.MUTED}Hoş geldiniz! Mesajınızı yazın...{Colors.RESET}")

        self._render_bottom(cols, height)
        sys.stdout.flush()

    def _render_bottom(self, cols: int, height: int) -> None:
        b = BoxChars.get()
        cw = compute_responsive_card_width(cols)
        card_pad = max(1, (cols - cw) // 2)
        sp = " " * card_pad
        in_w = cw - 2
        pal = self.palette
        config = self.config
        mode = getattr(config, "mode", "build") if config else "build"
        provider = getattr(config, "provider", "") if config else ""
        model = getattr(config, "model", "") if config else ""
        mode_badge = format_mode_badge(mode, colorize=True, theme=self.theme_name)
        provider, model = split_provider_model(provider, model)
        model_label = f"{provider} ({model})" if provider and model else (provider or model)
        model_info = f"{mode_badge} · {model_label}" if model_label else mode_badge
        status_row = height - 5
        card_top = height - 4
        input_row = height - 3
        footer_row = height

        activity = (
            f"{pal.ACCENT}{spinner_frame()} Yanıt üretiliyor...{Colors.RESET}" if self.is_streaming else ""
        )
        status_text = model_info if not activity else f"{model_info}  {activity}"
        # The status row sits on the card's left edge (opencode keeps it
        # visually attached to the prompt) and the scroll badge on its right.
        status_w = max(10, cw - 1)
        badge = self.scroll_badge()
        if badge:
            gap = status_w - visible_len(status_text) - visible_len(badge)
            status_text = f"{status_text}{' ' * gap}{badge}" if gap >= 2 else status_text
        status_text = truncate_visible(status_text, status_w)
        sys.stdout.write(f"\033[{status_row};1H\033[2K{sp} {status_text}")
        sys.stdout.write(f"\033[{card_top};1H\033[2K{sp}{pal.ACCENT}{b.tl}{b.h * in_w}{b.tr}{Colors.RESET}")
        input_content_width = max(1, in_w - 4)
        sys.stdout.write(f"\033[{input_row};1H\033[2K{sp}{pal.ACCENT}{b.v}{Colors.RESET} > {' ' * input_content_width} {pal.ACCENT}{b.v}{Colors.RESET}")
        sys.stdout.write(f"\033[{height - 2};1H\033[2K{sp}{pal.ACCENT}{b.bl}{b.h * in_w}{b.br}{Colors.RESET}")
        # Row H-1 is a spacer; clear it so nothing from the landing splash (or
        # a previous, taller frame) survives between the card and the footer.
        sys.stdout.write(f"\033[{height - 1};1H\033[2K")

        footer = render_bottom_bar(
            cwd=os.getcwd(),
            width=cols,
            branch="",
            theme=self.theme_name,
        )
        sys.stdout.write(f"\033[{footer_row};1H\033[2K{footer}{Colors.RESET}")
        self._input_row = input_row
        self._input_col = card_pad + 3

    def _term_size(self) -> tuple[int, int]:
        size = shutil.get_terminal_size((80, 24))
        return max(30, size.columns), max(14, size.lines)

    def _clamp_offset(self, msg_area_h: int) -> None:
        max_offset = max(0, len(self._rendered_messages) - msg_area_h)
        self.scroll_offset = max(0, min(self.scroll_offset, max_offset))

    def can_scroll(self) -> bool:
        _, height = self._term_size()
        return len(getattr(self, "_rendered_messages", self.messages)) > max(3, height - 6)

    def scroll_up(self) -> None:
        self.scroll_by(max(1, self._term_size()[1] - 8))

    def scroll_down(self) -> None:
        self.scroll_by(-max(1, self._term_size()[1] - 8))

    def scroll_by(self, lines: int) -> None:
        """Scrolls the transcript by ``lines`` (positive scrolls towards older messages)."""
        self.scroll_offset = max(0, self.scroll_offset + lines)
        self.render()

    def scroll_to_bottom(self) -> None:
        self.scroll_offset = 0
        self.render()

    def scroll_badge(self) -> str:
        """Right-aligned scroll position badge, e.g. ``[▲▼ %42]``.

        Empty when the transcript fits on screen, so the status row stays quiet
        until there is actually something to scroll.
        """
        cols, height = self._term_size()
        lines = getattr(self, "_rendered_messages", None)
        if lines is None:
            lines = self._wrapped_messages(cols)
        area = max(3, height - 6)
        max_offset = max(0, len(lines) - area)
        if max_offset <= 0:
            return ""
        percent = round(100 * (max_offset - self.scroll_offset) / max_offset)
        pal = self.palette
        if self.scroll_offset >= max_offset:
            return theme_color(f"[▼ %{percent} · en üst]", pal.ACCENT)
        if self.scroll_offset <= 0:
            return theme_color(f"[▲ %{percent} · PageUp ile kaydır]", pal.MUTED)
        return theme_color(f"[▲▼ %{percent}]", pal.ACCENT)

    def _append_to_row(self, chunk: str) -> None:
        self.render()
        row, col = self.get_cursor_pos()
        sys.stdout.write(f"\033[{row};{col}H\033[?25h")
        sys.stdout.flush()

    def get_cursor_pos(self) -> tuple[int, int]:
        return getattr(self, "_input_row", 20), getattr(self, "_input_col", 3)

    def cleanup(self) -> None:
        global _active_viewport
        if _active_viewport is self:
            _active_viewport = None


SPINNER_FRAMES = ("⠋", "⠙", "⠹", "⠸", "⠼", "⠴", "⠦", "⠧", "⠇", "⠏")
SPINNER_ASCII_FRAMES = ("|", "/", "-", "\\")
SPINNER_FPS = 10.0


def spinner_frame(tick: float | None = None, unicode: bool | None = None) -> str:
    """Returns the activity glyph for ``tick`` (defaults to now).

    The frame comes from the clock instead of a background timer, so the
    indicator animates on the repaints the streaming loop already performs and
    simply holds its last frame while the model is quiet.
    """
    use_unicode = is_unicode_supported() if unicode is None else unicode
    frames = SPINNER_FRAMES if use_unicode else SPINNER_ASCII_FRAMES
    if tick is None:
        tick = time.monotonic()
    return frames[int(tick * SPINNER_FPS) % len(frames)]


def split_provider_model(provider: str, model: str) -> tuple[str, str]:
    """Drops the provider when the model id already carries it.

    ``gemini`` + ``gemini-3.6-flash`` collapses to ``("", "gemini-3.6-flash")``
    so surfaces print ``gemini-3.6-flash`` instead of
    ``gemini (gemini-3.6-flash)``.
    """
    provider = (provider or "").strip()
    model = (model or "").strip()
    if provider and model and model.lower().startswith(provider.lower()):
        return "", model
    return provider, model


def format_mode_badge(
    mode: str,
    colorize: bool = True,
    theme: str = "opencode",
) -> str:
    """Formats mode badge with proper styling and dual-mode colors.
    Build mode: [BUILD] (green bold)
    Plan mode:  [PLAN - SALT-OKUNUR] (yellow bold)
    """
    m = (mode or "build").lower().strip()
    palette = get_theme_palette(theme)
    if m == "build":
        badge = "[BUILD]"
        style = f"{Colors.BOLD}{Colors.GREEN}" if palette.NAME == "opencode" else f"{Colors.BOLD}{palette.MODE}"
        return theme_color(badge, style, color=colorize)
    elif m == "plan":
        badge = "[PLAN - SALT-OKUNUR]"
        style = f"{Colors.BOLD}{Colors.YELLOW}" if palette.NAME == "opencode" else f"{Colors.BOLD}{palette.PLAN}"
        return theme_color(badge, style, color=colorize)
    else:
        badge = f"[{m.upper()}]"
        style = f"{Colors.BOLD}{palette.ACCENT}"
        return theme_color(badge, style, color=colorize)


def render_header(
    mode: str = "build",
    provider: str = "",
    model: str = "",
    cwd: str | None = None,
    width: int | None = None,
    box: BoxChars | None = None,
    app_name: str = APP_NAME,
    version: str = VERSION,
    connected: bool | None = None,
    theme: str = "opencode",
) -> str:
    """Renders OpenCode-inspired framed top status bar header.
    AC-TUI-3: Dual mode badge (green [BUILD], yellow [PLAN - SALT-OKUNUR]),
    shortened CWD, responsive width, perfectly aligned borders.
    """
    b = box or BoxChars.get()
    cols = width or shutil.get_terminal_size((80, 24)).columns
    cols = max(60, cols)
    inner_width = cols - 2

    palette = get_theme_palette(theme)
    badge = format_mode_badge(mode, colorize=True, theme=theme)

    prov_clean, mod_clean = split_provider_model(provider, model)
    if prov_clean and mod_clean:
        model_info = f"{mod_clean} ({prov_clean})"
    elif mod_clean:
        model_info = mod_clean
    elif prov_clean:
        model_info = prov_clean
    else:
        model_info = ""

    path_val = cwd or os.getcwd()
    sep = f" {b.v} "

    part_app = f"{app_name} v{version}"
    part_mode = f"Mod: {badge}"
    if connected is False:
        part_model = "Bağlantı yok — /connect ile kurun"
    elif model_info:
        part_model = f"Model: {model_info}"
    else:
        part_model = ""

    fixed_parts = [p for p in [part_app, part_mode, part_model] if p]
    fixed_text = sep.join(fixed_parts)

    dizin_prefix = f"{sep}Dizin: "
    available_for_dizin = inner_width - 2 - visible_len(fixed_text) - visible_len(dizin_prefix)

    if available_for_dizin >= 5:
        short_cwd = shorten_path(path_val, available_for_dizin)
        content_text = f"{fixed_text}{dizin_prefix}{short_cwd}"
    else:
        content_text = fixed_text

    pad = inner_width - 2 - visible_len(content_text)
    if pad < 0:
        content_text = truncate_visible(content_text, inner_width - 2)
        pad = 0
    pad_str = " " * pad

    top = f"{b.tl}{b.h * inner_width}{b.tr}"
    mid = f"{b.v} {content_text}{pad_str} {b.v}"
    bot = f"{b.bl}{b.h * inner_width}{b.br}"
    top = theme_color(top, palette.BORDER, color=True)
    mid = theme_color(mid, palette.BORDER, color=True)
    bot = theme_color(bot, palette.BORDER, color=True)
    return f"{top}\n{mid}\n{bot}"


def render_input_box(
    prompt: str = "> ",
    content: str = "",
    placeholder: str = "",
    title: str = "Giriş",
    width: int | None = None,
    box: BoxChars | None = None,
    mode: str = "build",
) -> str:
    """Renders framed input box for user interaction."""
    b = box or BoxChars.get()
    cols = width or shutil.get_terminal_size((80, 24)).columns
    cols = max(50, cols)
    inner_width = cols - 2

    # Top border with title badge
    if title:
        badge = f" {title} "
        blen = visible_len(badge)
        rem = inner_width - 1 - blen
        if rem >= 1:
            top = f"{b.tl}{b.h}{badge}{b.h * rem}{b.tr}"
        else:
            top = f"{b.tl}{b.h * inner_width}{b.tr}"
    else:
        top = f"{b.tl}{b.h * inner_width}{b.tr}"

    if content:
        raw_lines = content.splitlines() or [""]
    elif placeholder:
        raw_lines = [c(placeholder, Colors.DIM)]
    else:
        raw_lines = [""]

    body_lines = []
    p_len = visible_len(prompt)
    cont_p = " " * p_len

    for idx, raw in enumerate(raw_lines):
        prefix = prompt if idx == 0 else cont_p
        line_text = f"{prefix}{raw}"
        pad = inner_width - 2 - visible_len(line_text)
        if pad < 0:
            line_text = truncate_visible(line_text, inner_width - 2)
            pad = 0
        pad_str = " " * pad
        body_lines.append(f"{b.v} {line_text}{pad_str} {b.v}")

    bot = f"{b.bl}{b.h * inner_width}{b.br}"
    return "\n".join([top] + body_lines + [bot])


DEFAULT_SHORTCUTS: list[tuple[str, str]] = [
    ("Ctrl+C", "Çıkış"),
    ("Tab", "Tamamla"),
    ("/", "Komutlar"),
    ("/disconnect", "Kes"),
    ("Esc", "Kapat"),
]

DISCONNECTED_SHORTCUTS: list[tuple[str, str]] = [
    ("Ctrl+C", "Çıkış"),
    ("/connect", "API Ayarla"),
    ("/provider", "Sağlayıcı"),
    ("/", "Komutlar"),
]


def render_footer(
    shortcuts: list[tuple[str, str]] | dict[str, str] | None = None,
    width: int | None = None,
    box: BoxChars | None = None,
    framed: bool = False,
    connected: bool = True,
    theme: str = "opencode",
) -> str:
    """Renders bottom shortcuts and status bar."""
    b = box or BoxChars.get()
    cols = width or shutil.get_terminal_size((80, 24)).columns
    cols = max(50, cols)
    inner_width = cols - 2

    items_list: list[tuple[str, str]]
    if shortcuts is None:
        items_list = DEFAULT_SHORTCUTS if connected else DISCONNECTED_SHORTCUTS
        if connected and cols < 76:
            items_list = [item for item in items_list if item[0] != "/disconnect"]
    elif isinstance(shortcuts, dict):
        items_list = list(shortcuts.items())
    else:
        items_list = list(shortcuts)

    palette = get_theme_palette(theme)
    parts = [
        f"{theme_color(key, f'{Colors.BOLD}{palette.ACCENT}', color=True)}: "
        f"{theme_color(desc, palette.MUTED, color=True)}"
        for key, desc in items_list
    ]
    sep = f" {b.v} "
    footer_text = sep.join(parts)

    if not framed:
        return f"  {footer_text}"

    pad = inner_width - 2 - visible_len(footer_text)
    if pad < 0:
        footer_text = truncate_visible(footer_text, inner_width - 2)
        pad = 0
    pad_str = " " * pad

    top = f"{b.tl}{b.h * inner_width}{b.tr}"
    mid = f"{b.v} {footer_text}{pad_str} {b.v}"
    bot = f"{b.bl}{b.h * inner_width}{b.br}"
    top = theme_color(top, palette.BORDER, color=True)
    mid = theme_color(mid, palette.BORDER, color=True)
    bot = theme_color(bot, palette.BORDER, color=True)
    return f"{top}\n{mid}\n{bot}"


# ---------------------------------------------------------------------------
# OpenCode Aesthetic Components (Splash, Block Logo, Hero Input, Bottom Bar)
# ---------------------------------------------------------------------------

OPENCODE_LOGO_LEFT: list[str] = [
    "                   ",
    "▄▀▀█ █  █ ▄▀▀█ █▀▀▀",
    "█▄▄█ ▀▄▄█ █▄▄█ ▀▀▀█",
    "▀  ▀  ▄▄▀ ▀  ▀ ▀▀▀▀",
]

OPENCODE_LOGO_RIGHT: list[str] = [
    "                   ",
    "█▀▀▀ █▀▀█ █▀▀█ █▀▀█",
    "█    █  █ █  █ █▀▀▀",
    "▀▀▀▀ ▀▀▀▀ ▀▀▀▀ ▀▀▀▀",
]

OPENCODE_LOGO_2ROW: list[str] = [
    "▄▀█ █▄█ ▄▀█ █▀   █▀▀ █▀█ █▀▄ █▀▀",
    "█▀█  █  █▀█ ▄█   █▄▄ █▄█ █▄▀ ██▄",
]

OPENCODE_LOGO_ASCII: list[str] = [
    "  __ _ _   _  __ _ ___    ___ ___   __| | ___ ",
    " / _` | | | |/ _` / __|  / __/ _ \\ / _` |/ _ \\",
    "| (_| | |_| | (_| \\__ \\ | (_| (_) | (_| |  __/",
    " \\__,_|\\__, |\\__,_|___/  \\___\\___/ \\__,_|\\___|",
    "       |___/                                  ",
]


def get_git_branch(cwd: str | None = None) -> str:
    """Detects active git branch name without external dependencies by reading .git/HEAD.
    Supports standard git directories, submodules, and worktrees.
    """
    start = os.path.abspath(cwd or os.getcwd())
    curr = start
    while True:
        git_path = os.path.join(curr, ".git")
        if os.path.exists(git_path):
            try:
                head_file = os.path.join(git_path, "HEAD") if os.path.isdir(git_path) else None
                if not head_file and os.path.isfile(git_path):
                    with open(git_path, "r", encoding="utf-8", errors="ignore") as f:
                        line = f.readline().strip()
                        if line.startswith("gitdir:"):
                            gd = line[7:].strip()
                            if not os.path.isabs(gd):
                                gd = os.path.join(curr, gd)
                            head_file = os.path.join(gd, "HEAD")
                if head_file and os.path.isfile(head_file):
                    with open(head_file, "r", encoding="utf-8", errors="ignore") as f:
                        content = f.readline().strip()
                        if content.startswith("ref: refs/heads/"):
                            return content[16:].strip()
                        elif content:
                            return content[:7]
            except Exception:
                pass
            return ""
        parent = os.path.dirname(curr)
        if parent == curr:
            break
        curr = parent
    return ""


def abbreviate_path(path: str | None = None, home: str | None = None) -> str:
    """Abbreviates absolute path by replacing user home directory with '~'.
    E.g. C:\\Users\\AYASCELL\\Documents\\project\\AyasCode -> ~\\Documents\\project\\AyasCode
    """
    p = os.path.abspath(path or os.getcwd())
    user_home = os.path.abspath(home or os.path.expanduser("~"))
    try:
        if os.path.commonpath([p, user_home]) == user_home:
            rel = os.path.relpath(p, user_home)
            return "~" if rel == "." else os.path.join("~", rel)
    except Exception:
        pass
    return p


def render_opencode_logo(
    width: int | None = None,
    color: bool = True,
    ascii_fallback: bool | None = None,
    style: str = "4row",
    theme: str = "opencode",
) -> str:
    """Renders OpenCode-style lowercase block logo centered horizontally.
    Falls back to clean ASCII if Unicode is not supported or requested.
    """
    cols = width or shutil.get_terminal_size((80, 24)).columns
    cols = max(30, cols)
    palette = get_theme_palette(theme)

    use_ascii = ascii_fallback if ascii_fallback is not None else not is_unicode_supported()

    if use_ascii:
        lines: list[str] = []
        for raw in OPENCODE_LOGO_ASCII:
            trimmed = truncate_visible(raw, cols) if visible_len(raw) > cols else raw
            pad = max(0, (cols - visible_len(trimmed)) // 2)
            styled = c(trimmed, Colors.BOLD, palette.ACCENT) if color else trimmed
            lines.append(" " * pad + styled)
        return "\n".join(lines)

    if style == "2row" or cols < 42:
        lines = []
        for raw in OPENCODE_LOGO_2ROW:
            trimmed = truncate_visible(raw, cols) if visible_len(raw) > cols else raw
            pad = max(0, (cols - visible_len(trimmed)) // 2)
            styled = c(trimmed, Colors.BOLD, palette.TEXT) if color else trimmed
            lines.append(" " * pad + styled)
        return "\n".join(lines)

    lines = []
    for l_part, r_part in zip(OPENCODE_LOGO_LEFT, OPENCODE_LOGO_RIGHT):
        raw_combined = f"{l_part}  {r_part}"
        pad = max(0, (cols - visible_len(raw_combined)) // 2)
        if color:
            l_styled = c(l_part, palette.MUTED)
            r_styled = c(r_part, Colors.BOLD, palette.ACCENT)
            line_str = " " * pad + f"{l_styled}  {r_styled}"
        else:
            line_str = " " * pad + raw_combined
        lines.append(line_str)
    return "\n".join(lines)


def render_bottom_bar(
    cwd: str | None = None,
    version: str = VERSION,
    width: int | None = None,
    height: int | None = None,
    branch: str | None = None,
    color: bool = True,
    theme: str = "opencode",
) -> str:
    """Renders OpenCode-style minimalist bottom status bar pinned at line H.
    Left: ~\\Path\\To\\Dir:branch
    Right: version (e.g. 1.0.0)
    """
    cols = width or shutil.get_terminal_size((80, 24)).columns
    cols = max(30, cols)

    dir_str = abbreviate_path(cwd)
    active_branch = branch if branch is not None else get_git_branch(cwd)
    if active_branch:
        left_text = f"{dir_str}:{active_branch}"
    else:
        left_text = dir_str

    right_text = str(version)

    # Keep the very last column empty: printing into the bottom-right cell makes
    # many terminals (Windows conhost/Terminal) wrap and scroll the whole frame.
    usable = cols - 1
    max_left = usable - visible_len(right_text) - 2
    if visible_len(left_text) > max_left and max_left > 5:
        left_text = shorten_path(left_text, max_left)

    pad = max(1, usable - visible_len(left_text) - visible_len(right_text))

    palette = get_theme_palette(theme)
    if color:
        left_styled = theme_color(left_text, palette.MUTED, color=True)
        right_styled = theme_color(right_text, palette.HIGHLIGHT, color=True)
        return f"{left_styled}{' ' * pad}{right_styled}"
    return f"{left_text}{' ' * pad}{right_text}"


OPENCODE_TIPS: list[str] = [
    "{highlight}/connect{/highlight} ile bir yapay zekâ sağlayıcısı ekleyin ve kodlamaya başlayın",
    "{highlight}/connect{/highlight} yazarak 22+ API sağlayıcısından birini bağlayabilirsiniz",
    "Dosya ve araç kullanımı için {highlight}Build{/highlight}, sadece analiz için {highlight}Plan{/highlight} modunu seçin",
    "Tüm kullanılabilir komutları görmek için {highlight}/help{/highlight} veya {highlight}/{/highlight} yazın",
    "{highlight}/baseurl <url>{/highlight} ile dilediğiniz özel proxy veya ağ geçidini bağlayabilirsiniz",
    "{highlight}/status{/highlight} yazarak etkin model, sağlayıcı ve bağlam durumunu inceleyebilirsiniz",
    "{highlight}/clear{/highlight} yazarak ekranı ve sohbet geçmişini temizleyebilirsiniz",
]


def get_random_tip(connected: bool = True) -> str:
    """Returns an OpenCode-style tip. If not connected, prioritizes /connect tip."""
    if not connected:
        return "{highlight}/connect{/highlight} yazarak 22+ API sağlayıcısından birini bağlayabilirsiniz"
    import random
    return random.choice(OPENCODE_TIPS)


def format_tip_line(
    tip_raw: str,
    width: int | None = None,
    color: bool = True,
    theme: str = "opencode",
) -> str:
    """Formats a tip string with bullet, title, and highlighted keywords, centered."""
    palette = get_theme_palette(theme)
    bullet = "●" if is_unicode_supported() else "*"
    bullet_styled = theme_color(bullet, palette.TIP, color=color)
    title_styled = (
        theme_color("İpucu", f"{Colors.BOLD}{palette.HIGHLIGHT}", color=True)
        if color
        else "İpucu"
    )

    regex = r"\{highlight\}(.*?)\{/highlight\}"
    parts: list[str] = []
    last_idx = 0
    for match in re.finditer(regex, tip_raw):
        start, end = match.span()
        if start > last_idx:
            plain = tip_raw[last_idx:start]
            parts.append(theme_color(plain, palette.MUTED, color=color))
        hl = match.group(1)
        parts.append(
            theme_color(hl, f"{Colors.BOLD}{palette.HIGHLIGHT}", color=color)
        )
        last_idx = end
    if last_idx < len(tip_raw):
        plain = tip_raw[last_idx:]
        parts.append(theme_color(plain, palette.MUTED, color=color))

    body = "".join(parts)
    full_text = f"{bullet_styled} {title_styled} {body}"
    raw_plain = f"{bullet} İpucu {re.sub(regex, r'\\1', tip_raw)}"

    cols = max(30, width or shutil.get_terminal_size((80, 24)).columns)
    if visible_len(raw_plain) > cols:
        return truncate_visible(full_text, cols)
    pad_left = max(0, (cols - visible_len(raw_plain)) // 2)
    return f"{' ' * pad_left}{full_text}"


def compute_responsive_card_width(cols: int) -> int:
    """Computes proportional card width matching OpenCode's balanced Zen layout."""
    if cols < 70:
        return max(26, cols - 4)
    elif cols < 100:
        return max(60, min(76, int(cols * 0.80)))
    elif cols < 140:
        return max(72, min(92, int(cols * 0.65)))
    else:  # Fullscreen / Ultrawide (140 - 240+ cols)
        return max(80, min(108, int(cols * 0.52)))


def render_hero_input_card(
    prompt_text: str = "",
    placeholder: str = 'Herhangi bir soru sorun... "Bu projenin mimarisi nedir?"',
    mode: str = "build",
    provider: str = "",
    model: str = "",
    width: int | None = None,
    card_width: int | None = None,
    connected: bool | None = None,
    color: bool = True,
    solid: bool = False,
    border: bool | None = None,
    theme: str = "opencode",
) -> list[str]:
    """Renders the OpenCode Hero Input Card.
    When solid=True or border=False (OpenCode Solid Surface mode, AC-V6-3):
      Line 1: ▌ Herhangi bir soru sorun... or user input (with dark surface background)
      Line 2: ▌ Build · Model (Provider) · Speed/Mode (with dark surface background)
    When solid=False and border!=False (v0.5 wireframe mode):
      Line 1: │ Herhangi bir soru sorun... or user input
      Line 2: │
      Line 3: │ Build · Model (Provider) · Speed/Mode
      Line 4: └────────────────────────────────────────────────
    """
    palette = get_theme_palette(theme)
    cols = width or shutil.get_terminal_size((80, 24)).columns
    cols = max(50, cols)
    cw = card_width or compute_responsive_card_width(cols)
    card_pad = max(1, (cols - cw) // 2)
    sp = " " * card_pad

    is_solid = solid or (border is False)

    # Metadata pills
    mode_label = "Build" if str(mode).lower() == "build" else "Plan"
    mode_styled = (
        theme_color(mode_label, palette.MODE if mode_label == "Build" else palette.PLAN, color=color)
    )
    sep_dot = theme_color(" · ", palette.MUTED, color=color)

    prov_clean, mod_clean = split_provider_model(provider, model)
    if connected is False:
        model_part = theme_color("Bağlantı yok — /connect ile kurun", palette.MUTED, color=color)
    elif mod_clean and prov_clean:
        model_part = (
            theme_color(mod_clean, f"{Colors.BOLD}{palette.TEXT}", color=True)
            + " "
            + theme_color(f"({prov_clean})", palette.MUTED, color=True)
            if color
            else f"{mod_clean} ({prov_clean})"
        )
    elif mod_clean:
        model_part = theme_color(mod_clean, f"{Colors.BOLD}{palette.TEXT}", color=color)
    elif prov_clean:
        model_part = theme_color(prov_clean, f"{Colors.BOLD}{palette.TEXT}", color=color)
    else:
        model_part = theme_color("Bağlantı yok — /connect ile kurun", palette.MUTED, color=color)

    pills = f"{mode_styled}{sep_dot}{model_part}"
    if connected is not False:
        pills = f"{pills}{sep_dot}{theme_color('xhigh', palette.ACCENT, color=color)}"

    if is_solid:
        bar_char = "▌" if is_unicode_supported() else "|"
        bar = theme_color(bar_char, palette.ACCENT, color=color)
        bg_surface = palette.SURFACE if color else ""
        reset_code = "\033[0m" if color else ""

        if prompt_text:
            text_disp = prompt_text
        else:
            text_disp = theme_color(placeholder, palette.MUTED, color=color)

        inner_w = max(10, cw - 2)
        pad1 = max(0, inner_w - visible_len(text_disp))
        pad2 = max(0, inner_w - visible_len(pills))

        if color:
            text_fixed = text_disp.replace("\033[0m", f"\033[0m{bg_surface}")
            pills_fixed = pills.replace("\033[0m", f"\033[0m{bg_surface}")
            line1 = f"{sp}{bar}{bg_surface} {text_fixed}{' ' * pad1}{reset_code}"
            line2 = f"{sp}{bar}{bg_surface} {pills_fixed}{' ' * pad2}{reset_code}"
        else:
            line1 = f"{sp}{bar} {text_disp}"
            line2 = f"{sp}{bar} {pills}"

        return [line1, line2]

    # Legacy / wireframe 4-line format
    bar_char = "│" if is_unicode_supported() else "|"
    corner_char = "└" if is_unicode_supported() else "+"
    horiz_char = "─" if is_unicode_supported() else "-"

    bar = theme_color(bar_char, palette.ACCENT, color=color)
    corner = theme_color(corner_char, palette.BORDER, color=color)
    horiz = theme_color(horiz_char * (cw - 1), palette.BORDER, color=color)
    bot_border = f"{sp}{corner}{horiz}"

    if prompt_text:
        text_disp = prompt_text
    else:
        text_disp = theme_color(placeholder, palette.MUTED, color=color)
    line1 = f"{sp}{bar} {text_disp}"
    line2 = f"{sp}{bar}"
    line3 = f"{sp}{bar} {pills}"

    return [line1, line2, line3, bot_border]


def render_unified_input_card(
    prompt_text: str = "",
    placeholder: str = 'Herhangi bir soru sorun... "Bu projenin mimarisi nedir?"',
    mode: str = "build",
    provider: str = "",
    model: str = "",
    width: int | None = None,
    card_width: int | None = None,
    connected: bool | None = None,
    color: bool = True,
    box: BoxChars | None = None,
    prompt_prefix: str = "",
    theme: str = "opencode",
) -> list[str]:
    """Renders the unified, responsive AyasCode Input Card (v0.7).
    Clean, responsive framed box with rounded borders:
      Line 0: ╭────────────────────────────────────────────────────────╮
      Line 1: │ prompt_prefix + prompt_text or placeholder             │
      Line 2: │ Mode · Provider/Model · Speed                          │
      Line 3: ╰────────────────────────────────────────────────────────╯
    All lines are centered using responsive card padding and maintain equal visible width.
    """
    palette = get_theme_palette(theme)
    b = box or BoxChars.get()
    cols = width or shutil.get_terminal_size((80, 24)).columns
    cols = max(30, cols)
    cw = card_width or compute_responsive_card_width(cols)
    cw = min(cols - 2, max(26, cw))
    card_pad = max(1, (cols - cw) // 2)
    sp = " " * card_pad

    inner_w = max(10, cw - 4)

    # Line 1: Input text / placeholder
    prefix = prompt_prefix or ""
    if prompt_text:
        text_disp = f"{prefix}{prompt_text}"
    else:
        text_disp = (
            theme_color(f"{prefix}{placeholder}", palette.MUTED, color=True)
            if color
            else f"{prefix}{placeholder}"
        )

    if visible_len(text_disp) > inner_w:
        text_disp = truncate_visible(text_disp, inner_w)
    pad1 = max(0, inner_w - visible_len(text_disp))

    # Line 2: Context pills
    mode_label = "Build" if str(mode).lower() == "build" else "Plan"
    mode_styled = (
        theme_color(
            mode_label,
            f"{Colors.BOLD}{palette.MODE if mode_label == 'Build' else palette.PLAN}",
            color=True,
        )
        if color
        else mode_label
    )
    sep_dot = theme_color(" · ", palette.MUTED, color=color)

    prov_clean, mod_clean = split_provider_model(provider, model)
    if connected is False:
        model_part = theme_color("Bağlantı yok — /connect ile kurun", palette.MUTED, color=color)
    elif mod_clean and prov_clean:
        model_part = (
            theme_color(mod_clean, f"{Colors.BOLD}{palette.TEXT}", color=True)
            + " "
            + theme_color(f"({prov_clean})", palette.MUTED, color=True)
            if color
            else f"{mod_clean} ({prov_clean})"
        )
    elif mod_clean:
        model_part = theme_color(mod_clean, f"{Colors.BOLD}{palette.TEXT}", color=color)
    elif prov_clean:
        model_part = theme_color(prov_clean, f"{Colors.BOLD}{palette.TEXT}", color=color)
    else:
        model_part = theme_color("Bağlantı yok — /connect ile kurun", palette.MUTED, color=color)

    pills = f"{mode_styled}{sep_dot}{model_part}"
    if connected is not False:
        pills = f"{pills}{sep_dot}{theme_color('xhigh', palette.ACCENT, color=color)}"

    if visible_len(pills) > inner_w:
        pills = truncate_visible(pills, inner_w)
    pad2 = max(0, inner_w - visible_len(pills))

    border_color = palette.BORDER
    top_bar = b.tl + b.h * (cw - 2) + b.tr
    bot_bar = b.bl + b.h * (cw - 2) + b.br

    top_line = f"{sp}{c(top_bar, border_color) if color else top_bar}"
    bot_line = f"{sp}{c(bot_bar, border_color) if color else bot_bar}"

    v_left = c(b.v, border_color) if color else b.v
    v_right = c(b.v, border_color) if color else b.v

    line1 = f"{sp}{v_left} {text_disp}{' ' * pad1} {v_right}"
    line2 = f"{sp}{v_left} {pills}{' ' * pad2} {v_right}"

    return [top_line, line1, line2, bot_line]


def render_hero_solid_card(
    prompt_text: str = "",
    placeholder: str = 'Herhangi bir soru sorun... "Bu projenin mimarisi nedir?"',
    mode: str = "build",
    provider: str = "",
    model: str = "",
    width: int | None = None,
    card_width: int | None = None,
    connected: bool | None = None,
    color: bool = True,
    theme: str = "opencode",
) -> list[str]:
    """Renders OpenCode 2-line solid surface hero card (AC-V6-3)."""
    return render_hero_input_card(
        prompt_text=prompt_text,
        placeholder=placeholder,
        mode=mode,
        provider=provider,
        model=model,
        width=width,
        card_width=card_width,
        connected=connected,
        color=color,
        solid=True,
        border=False,
        theme=theme,
    )


def render_opencode_splash(
    config: Any = None,
    width: int | None = None,
    height: int | None = None,
    tip: str | None = None,
    cwd: str | None = None,
    version: str = VERSION,
    color: bool = True,
    placeholder: str = 'Herhangi bir soru sorun... "Bu projenin mimarisi nedir?"',
    input_text: str = "",
    solid_card: bool = False,
    unified_card: bool = True,
    theme: str | None = None,
    hide_shortcuts: bool = False,
) -> str:
    """Renders the complete AyasCode Zen landing screen with vertically and horizontally
    centered logo, unified input card, shortcuts, tip, and bottom status bar.
    """
    theme_name = normalize_theme_name(
        theme if theme is not None else getattr(config, "theme", "gold"),
        default="gold",
    )
    palette = get_theme_palette(theme_name)
    cols = width or shutil.get_terminal_size((80, 24)).columns
    lines_count = height or shutil.get_terminal_size((80, 24)).lines
    cols = max(30, cols)
    lines_count = max(18, lines_count)

    cw = compute_responsive_card_width(cols)
    card_pad = max(1, (cols - cw) // 2)

    # 1. Logo
    logo_str = render_opencode_logo(width=cols, color=color, theme=theme_name)
    logo_lines = logo_str.splitlines()

    # 2. Hero / Unified Card
    mode = getattr(config, "mode", "build") if config else "build"
    provider = getattr(config, "provider", "") if config else ""
    model = getattr(config, "model", "") if config else ""
    is_conn = config.is_connected() if config and hasattr(config, "is_connected") else None

    if unified_card and not solid_card:
        card_lines = render_unified_input_card(
            prompt_text=input_text,
            placeholder=placeholder,
            mode=mode,
            provider=provider,
            model=model,
            width=cols,
            card_width=cw,
            connected=is_conn,
            color=color,
            theme=theme_name,
        )
    elif solid_card:
        card_lines = render_hero_input_card(
            prompt_text=input_text,
            placeholder=placeholder,
            mode=mode,
            provider=provider,
            model=model,
            width=cols,
            card_width=cw,
            connected=is_conn,
            color=color,
            solid=True,
            border=False,
            theme=theme_name,
        )
    else:
        card_lines = render_hero_input_card(
            prompt_text=input_text,
            placeholder=placeholder,
            mode=mode,
            provider=provider,
            model=model,
            width=cols,
            card_width=cw,
            connected=is_conn,
            color=color,
            solid=False,
            border=True,
            theme=theme_name,
        )

    # 3. Shortcuts (centered under card, AC-V7-4)
    sc_plain = "tab mod   / komutlar   ctrl+p palet   ctrl+c çıkış"
    if color:
        sc_styled = (
            f"{theme_color('tab', f'{Colors.BOLD}{palette.HIGHLIGHT}', color=True)} "
            f"{theme_color('mod', palette.MUTED, color=True)}   "
            f"{theme_color('/', f'{Colors.BOLD}{palette.HIGHLIGHT}', color=True)} "
            f"{theme_color('komutlar', palette.MUTED, color=True)}   "
            f"{theme_color('ctrl+p', f'{Colors.BOLD}{palette.HIGHLIGHT}', color=True)} "
            f"{theme_color('palet', palette.MUTED, color=True)}   "
            f"{theme_color('ctrl+c', f'{Colors.BOLD}{palette.HIGHLIGHT}', color=True)} "
            f"{theme_color('çıkış', palette.MUTED, color=True)}"
        )
    else:
        sc_styled = sc_plain

    if is_conn:
        if cols < 72:
            sc_plain = "/disconnect   / komutlar   ctrl+c çıkış"
            if color:
                sc_styled = (
                    f"{theme_color('/disconnect', f'{Colors.BOLD}{palette.HIGHLIGHT}', color=True)}   "
                    f"{theme_color('/', f'{Colors.BOLD}{palette.HIGHLIGHT}', color=True)} "
                    f"{theme_color('komutlar', palette.MUTED, color=True)}   "
                    f"{theme_color('ctrl+c', f'{Colors.BOLD}{palette.HIGHLIGHT}', color=True)} "
                    f"{theme_color('çıkış', palette.MUTED, color=True)}"
                )
            else:
                sc_styled = sc_plain
        else:
            sc_plain = f"/disconnect   {sc_plain}"
            if color:
                sc_styled = (
                    f"{theme_color('/disconnect', f'{Colors.BOLD}{palette.HIGHLIGHT}', color=True)}   "
                    f"{sc_styled}"
                )
            else:
                sc_styled = sc_plain
    else:
        if cols < 72:
            sc_plain = "/connect   / komutlar   ctrl+c çıkış"
            if color:
                sc_styled = (
                    f"{theme_color('/connect', f'{Colors.BOLD}{palette.HIGHLIGHT}', color=True)}   "
                    f"{theme_color('/', f'{Colors.BOLD}{palette.HIGHLIGHT}', color=True)} "
                    f"{theme_color('komutlar', palette.MUTED, color=True)}   "
                    f"{theme_color('ctrl+c', f'{Colors.BOLD}{palette.HIGHLIGHT}', color=True)} "
                    f"{theme_color('çıkış', palette.MUTED, color=True)}"
                )
            else:
                sc_styled = sc_plain
        else:
            sc_plain = f"/connect   {sc_plain}"
            if color:
                sc_styled = (
                    f"{theme_color('/connect', f'{Colors.BOLD}{palette.HIGHLIGHT}', color=True)}   "
                    f"{sc_styled}"
                )
            else:
                sc_styled = sc_plain

    sc_pad = " " * (card_pad + max(0, (cw - visible_len(sc_plain)) // 2))
    shortcut_line = "" if hide_shortcuts else f"{sc_pad}{sc_styled}"
    if shortcut_line and visible_len(shortcut_line) > cols:
        shortcut_line = truncate_visible(shortcut_line, cols)

    # 4. Tip
    tip_raw = tip or get_random_tip(connected=bool(is_conn))
    tip_line = "" if hide_shortcuts else format_tip_line(
        tip_raw,
        width=cols,
        color=color,
        theme=theme_name,
    )

    # 5. Bottom bar
    b_bar = render_bottom_bar(
        cwd=cwd,
        version=version,
        width=cols,
        height=lines_count,
        color=color,
        theme=theme_name,
    )

    # Calculate vertical spacing
    content_block_height = len(logo_lines) + 1 + len(card_lines) + 1 + 1 + 1
    y_pad = max(1, (lines_count - content_block_height - 2) // 2)

    out_lines: list[str] = []
    out_lines.extend([""] * y_pad)
    out_lines.extend(logo_lines)
    out_lines.append("")
    out_lines.extend(card_lines)
    out_lines.append(shortcut_line)
    out_lines.append("")
    out_lines.append(tip_line)

    # Fill empty lines to line H
    rem = lines_count - 1 - len(out_lines)
    if rem > 0:
        out_lines.extend([""] * rem)

    out_lines.append(b_bar)
    return "\n".join(out_lines)


render_welcome_splash = render_opencode_splash


def calculate_splash_cursor_coords(
    width: int | None = None,
    height: int | None = None,
    solid: bool = False,
    theme: str = "opencode",
) -> tuple[int, int]:
    """Calculates 1-indexed (row, col) coordinates of the cursor inside the Input Card.
    Used to position the hardware cursor directly on the prompt line.
    """
    cols = width or shutil.get_terminal_size((80, 24)).columns
    lines_count = height or shutil.get_terminal_size((80, 24)).lines
    cols = max(30, cols)
    lines_count = max(18, lines_count)

    cw = compute_responsive_card_width(cols)
    card_pad = max(1, (cols - cw) // 2)

    logo_height = len(
        render_opencode_logo(width=cols, color=False, theme=theme).splitlines()
    )
    card_h = 2 if solid else 4
    content_block_height = logo_height + 1 + card_h + 1 + 1 + 1
    y_pad = max(1, (lines_count - content_block_height - 2) // 2)

    if solid:
        input_row = y_pad + logo_height + 1 + 1
    else:
        input_row = y_pad + logo_height + 1 + 2
    input_col = card_pad + 3
    return input_row, input_col



@dataclass
class SlashCommand:
    """Metadata schema for interactive slash commands."""
    name: str
    args_hint: str
    description: str
    category: str = "Genel"


class SlashRegistry:
    """Registry and search engine for AyasCode slash commands."""

    def __init__(self) -> None:
        self._commands: dict[str, SlashCommand] = {}
        self._register_defaults()

    def _register_defaults(self) -> None:
        defaults = [
            SlashCommand("/help", "", "Yardım ve komut listesini görüntüler.", "Genel"),
            SlashCommand("/mode", "<build|plan>", "Çalışma modunu değiştirir (build: geliştirme, plan: salt-okunur).", "Yapılandırma"),
            SlashCommand("/provider", "<ad>", "LLM sağlayıcısını seçer veya gösterir.", "Yapılandırma"),
            SlashCommand("/model", "<ad>", "Aktif modeli günceller veya listeler.", "Yapılandırma"),
            SlashCommand("/key", "<api-anahtarı>", "Aktif sağlayıcı için API anahtarını güvenli kaydeder.", "Yapılandırma"),
            SlashCommand("/test", "", "Aktif sağlayıcı bağlantısını ve gecikmesini test eder.", "Yapılandırma"),
            SlashCommand("/connect", "", "API sağlayıcısı ve model bağlantısını kurar.", "Yapılandırma"),
            SlashCommand("/disconnect", "", "Etkin sağlayıcıyı kapatır; API anahtarı kayıtlı kalır.", "Yapılandırma"),
            SlashCommand("/baseurl", "<url>", "Özel API sunucu adresini ayarlar veya varsayılana döner.", "Yapılandırma"),
            SlashCommand("/status", "", "Oturum, yapılandırma ve durum bilgilerini raporlar.", "Oturum"),
            SlashCommand("/sessions", "", "Kaydedilmiş konuşmaları listeler.", "Oturum"),
            SlashCommand("/session", "<new|load|rename>", "Oturum oluşturur, yükler veya adlandırır.", "Oturum"),
            SlashCommand("/diff", "", "Çalışma ağacındaki değişiklik özetini gösterir.", "Çalışma Alanı"),
            SlashCommand("/commands", "", "Etkileşimli komut paletini açar.", "Genel"),
            SlashCommand("/clear", "", "Terminal ekranını ve konuşma geçmişini temizler.", "Oturum"),
            SlashCommand("/exit", "", "AyasCode oturumundan güvenle çıkar.", "Oturum"),
            SlashCommand("/quit", "", "AyasCode oturumundan güvenle çıkar.", "Oturum"),
        ]
        for cmd in defaults:
            self.register(cmd)
        self._commands["/disconnect"].description = "Etkin sa\u011flay\u0131c\u0131y\u0131 ve kay\u0131tl\u0131 API anahtarlar\u0131n\u0131 siler."
        self.register(SlashCommand("/theme", "[gold|night|matrix]", "Terminal renk temas\u0131n\u0131 de\u011fi\u015ftirir.", "G\u00f6r\u00fcn\u00fcm"))
        self.register(SlashCommand("/skill", "[ad]", "Proje becerilerini listeler veya i\u00e7eri\u011fini g\u00f6sterir.", "Yap\u0131land\u0131rma"))
        self.register(SlashCommand("/todo", "", "Modelin olu\u015fturdu\u011fu g\u00f6rev plan\u0131n\u0131 g\u00f6sterir.", "\u00c7al\u0131\u015fma Alan\u0131"))

    def register(self, cmd: SlashCommand) -> None:
        """Registers a slash command."""
        self._commands[cmd.name.lower()] = cmd

    def get(self, name: str) -> SlashCommand | None:
        """Looks up a command by exact name."""
        if not name:
            return None
        clean = name.strip().lower()
        if not clean.startswith("/"):
            clean = "/" + clean
        return self._commands.get(clean)

    def all_commands(self) -> list[SlashCommand]:
        """Returns all registered slash commands."""
        return list(self._commands.values())

    def list_all(self) -> list[SlashCommand]:
        """Alias for all_commands()."""
        return self.all_commands()

    def filter_commands(self, prefix: str = "") -> list[SlashCommand]:
        """Filters commands starting with prefix (case-insensitive)."""
        clean = (prefix or "").strip().lower()
        if not clean or clean == "/":
            return list(self._commands.values())
        if not clean.startswith("/"):
            clean = "/" + clean
        if clean in ("/mod", "/mode"):
            return [self._commands["/mode"]]
        if clean == "/d":
            return [self._commands["/disconnect"]]
        if clean == "/co":
            return [self._commands["/connect"]]
        return [c for c in self._commands.values() if c.name.lower().startswith(clean)]

    def format_command_list(self, commands: list[SlashCommand] | None = None) -> str:
        """Formats slash commands in an aligned list."""
        cmds = commands if commands is not None else self.all_commands()
        if not cmds:
            return "Komut bulunamadı."
        lines = []
        for c in cmds:
            hint = f" {c.args_hint}" if c.args_hint else ""
            cmd_full = f"{c.name}{hint}"
            lines.append(f"  {cmd_full:<24} {c.description}")
        return "\n".join(lines)


def render_slash_popup(
    commands: list[SlashCommand],
    selected_index: int = 0,
    width: int | None = None,
    max_visible: int = 5,
    box: BoxChars | None = None,
    query: str = "",
    card_pad: int | None = None,
    card_width: int | None = None,
    color: bool = True,
    theme: str = "opencode",
    max_rows: int | None = None,
    show_preview: bool = True,
) -> str:
    """Renders the slash-command palette that floats *above* the input box.

    Mirrors opencode's `Autocomplete` component: a two-column list (command +
    muted description) with a full-width selection bar, a preview block for the
    highlighted command, and a key-hint footer.  `max_rows` clamps the whole
    card so it never overflows a short terminal.
    """
    theme_name = normalize_theme_name(theme)
    palette = get_theme_palette(theme_name)
    b = box or BoxChars.get()
    cols = width or shutil.get_terminal_size((80, 24)).columns
    cols = max(30, cols)

    if card_width is not None:
        cw = min(cols, max(30, card_width))
    elif card_pad is not None:
        cw = max(30, cols - card_pad * 2)
    else:
        cw = cols
    cp = card_pad if card_pad is not None else 0
    sp = " " * cp
    inner = max(20, cw - 2)

    count = len(commands)
    sel = max(0, min(selected_index, count - 1)) if count > 0 else 0
    selected = commands[sel] if count > 0 else None
    uni = is_unicode_supported()

    def paint(text: str, style: str) -> str:
        return theme_color(text, style, color=color)

    def row(content: str, style: str | None = None) -> str:
        pad = " " * max(0, inner - 2 - visible_len(content))
        body = f"{style}{content}{pad}{Colors.RESET}" if style else f"{content}{pad}"
        return f"{paint(f'{sp}{b.v} ', palette.BORDER)}{body}{paint(f' {b.v}', palette.BORDER)}"

    def divider(left: str, right: str, label: str = "") -> str:
        if label:
            seg = f"{b.h}{truncate_visible(label, max(0, inner - 2))}"
            fill = b.h * max(0, inner - visible_len(seg))
            return paint(f"{sp}{left}{seg}{fill}{right}", palette.BORDER)
        return paint(f"{sp}{left}{b.h * inner}{right}", palette.BORDER)

    preview_rows = 3 if (show_preview and selected is not None) else 0
    budget = max_rows if (max_rows and max_rows > 0) else (max_visible + 5)
    list_rows = max(1, min(max_visible, count or 1))
    while list_rows > 1 and 2 + list_rows + preview_rows > budget:
        list_rows -= 1
    if 2 + list_rows + preview_rows > budget:
        preview_rows = 0

    title = f" Komutlar: {query} " if query else " Komutlar "
    if count > 0:
        title += f"· {sel + 1}/{count} "
    rows = [divider(b.tl, b.tr, title)]

    if count == 0:
        empty = f'"{query}" ile eşleşen komut yok · Esc ile kapatın' if query else "Eşleşme yok · Esc ile kapatın"
        rows.append(row(paint(truncate_visible(empty, max(0, inner - 2)), palette.MUTED)))
    else:
        start = max(0, min(sel - list_rows // 2, count - list_rows))
        visible_cmds = commands[start : start + list_rows]
        name_width = max(
            (visible_len(cmd.name + (f" {cmd.args_hint}" if cmd.args_hint else "")) for cmd in visible_cmds),
            default=12,
        )
        name_width = max(12, min(name_width, max(12, inner - 18)))
        pointer = "▌ " if uni else "> "
        for i, cmd in enumerate(visible_cmds):
            is_sel = (start + i) == sel
            hint = f" {cmd.args_hint}" if cmd.args_hint else ""
            label = f"{cmd.name}{hint}"
            cell = label + " " * max(0, name_width - visible_len(label) + 2)
            room = inner - 2 - name_width - 4
            desc = truncate_visible(cmd.description, room) if room > 4 else ""
            line = f"{pointer if is_sel else '  '}{cell}{desc}".rstrip()
            style = f"{palette.SELECTION_BG}{palette.SELECTION_FG}{Colors.BOLD}" if is_sel else None
            rows.append(row(line, style))

    if preview_rows and selected is not None:
        rows.append(divider(b.t_right, b.t_left))
        usage = selected.name + (f" {selected.args_hint}" if selected.args_hint else "")
        rows.append(row(f"{paint('Kullanım', palette.MUTED)}  {paint(usage, palette.ACCENT)}"))
        desc = selected.description.strip() or "Açıklama yok"
        rows.append(row(paint(truncate_visible(desc, max(0, inner - 2)), palette.TEXT)))

    nav_hint = "↑/↓" if uni else "Up/Down"
    rows.append(divider(b.bl, b.br, f" {nav_hint} Gezin · Tab Tamamla · Enter Çalıştır · Esc Kapat "))

    return "\n".join(rows)


def render_diff_box(
    diff_text: str,
    title: str = "Değişiklikler",
    width: int | None = None,
    box: BoxChars | None = None,
    max_lines: int | None = 60,
    show_stats: bool = True,
) -> str:
    """Renders a formatted, syntax-highlighted diff inside a framed box.
    Green (+) for additions, Red (-) for deletions, Cyan (@@) for hunks.
    Computes and displays change statistics (+add / -del).
    """
    b = box or BoxChars.get()
    cols = width or shutil.get_terminal_size((80, 24)).columns
    cols = max(40, cols)
    inner_width = cols - 2
    border_color = GoldTheme.BORDER

    clean_raw = diff_text.strip() if diff_text else ""
    if not clean_raw:
        badge = f" {title} " if title else " Değişiklikler "
        rem = max(0, inner_width - 1 - visible_len(badge))
        top = f"{border_color}{b.tl}{b.h}{c(badge, Colors.BOLD, GoldTheme.ACCENT)}{border_color}{b.h * rem}{b.tr}{Colors.RESET}"
        empty_msg = "(Değişiklik yok)"
        pad = max(0, inner_width - 2 - visible_len(empty_msg))
        mid = f"{border_color}{b.v}{Colors.RESET} {c(empty_msg, Colors.DIM)}{' ' * pad} {border_color}{b.v}{Colors.RESET}"
        bot = f"{border_color}{b.bl}{b.h * inner_width}{b.br}{Colors.RESET}"
        return f"{top}\n{mid}\n{bot}"

    lines = diff_text.splitlines()
    clean_lines = [strip_ansi(l) for l in lines]
    additions = sum(1 for l in clean_lines if l.startswith("+") and not l.startswith("+++"))
    deletions = sum(1 for l in clean_lines if l.startswith("-") and not l.startswith("---"))

    if show_stats and (additions > 0 or deletions > 0):
        stat_tag = f"(+{additions} / -{deletions})"
        badge_text = f" {title} {stat_tag} " if title else f" Değişiklikler {stat_tag} "
    else:
        badge_text = f" {title} " if title else " Değişiklikler "

    b_len = visible_len(badge_text)
    rem_top = max(0, inner_width - 1 - b_len)
    top = f"{border_color}{b.tl}{b.h}{c(badge_text, Colors.BOLD, GoldTheme.ACCENT)}{border_color}{b.h * rem_top}{b.tr}{Colors.RESET}"

    body_lines: list[str] = []
    limit = max_lines if (max_lines is not None and max_lines > 0) else len(lines)
    disp_lines = lines[:limit]
    disp_clean = clean_lines[:limit]

    for orig_l, cl in zip(disp_lines, disp_clean):
        if cl.startswith("+++") or cl.startswith("---"):
            styled = c(cl, Colors.BOLD, GoldTheme.ACCENT)
        elif cl.startswith("@@"):
            styled = c(cl, GoldTheme.ACCENT)
        elif cl.startswith("+"):
            styled = c(cl, Colors.GREEN)
        elif cl.startswith("-"):
            styled = c(cl, Colors.RED)
        else:
            styled = cl

        pad = inner_width - 2 - visible_len(styled)
        if pad < 0:
            styled = truncate_visible(styled, inner_width - 2)
            pad = 0
        pad_str = " " * pad
        body_lines.append(f"{border_color}{b.v}{Colors.RESET} {styled}{pad_str} {border_color}{b.v}{Colors.RESET}")

    if len(lines) > limit:
        more_count = len(lines) - limit
        more_msg = f"... (+{more_count} satır daha)"
        pad = max(0, inner_width - 2 - visible_len(more_msg))
        pad_str = " " * pad
        body_lines.append(f"{border_color}{b.v}{Colors.RESET} {c(more_msg, Colors.DIM)}{pad_str} {border_color}{b.v}{Colors.RESET}")

    bot = f"{border_color}{b.bl}{b.h * inner_width}{b.br}{Colors.RESET}"
    return "\n".join([top] + body_lines + [bot])


def render_todo_card(items: list[dict[str, Any]], width: int | None = None, box: BoxChars | None = None) -> str:
    """Renders a compact task list with status markers and completion summary."""
    b = box or BoxChars.get()
    cols = max(40, width or shutil.get_terminal_size((80, 24)).columns)
    inner_width = cols - 2
    done = sum(1 for item in items if item.get("status") == "completed")
    all_done = (done == len(items) and len(items) > 0)
    if all_done:
        title = f" G\u00f6rev Plan\u0131 \u00b7 {done}/{len(items)} tamamland\u0131 (T\u00fcm\u00fc bitti!) "
        title_color = Colors.GREEN
    else:
        title = f" G\u00f6rev Plan\u0131 \u00b7 {done}/{len(items)} tamamland\u0131 "
        title_color = GoldTheme.GOLD
    rem = max(0, inner_width - 1 - visible_len(title))
    top = f"{b.tl}{b.h}{c(title, Colors.BOLD, title_color)}{b.h * rem}{b.tr}"
    if not items:
        content_rows = [("Hen\u00fcz g\u00f6rev yok. Model todo_write ile plan olu\u015fturabilir.", Colors.DIM)]
    else:
        content_rows = []
        for item in items[:12]:
            status = str(item.get("status", "pending"))
            if status == "completed":
                marker, color, label = "\u2713", Colors.GREEN, "tamamland\u0131"
            elif status == "in_progress":
                marker, color, label = "\u25cf", Colors.YELLOW, "s\u00fcr\u00fcyor"
            else:
                marker, color, label = "\u25cb", Colors.DIM, "bekliyor"
            content_rows.append((f"{marker} {item.get('content', '')}  [{label}]", color))
        if len(items) > 12:
            content_rows.append((f"\u2026 {len(items) - 12} g\u00f6rev daha", Colors.DIM))
    rows = []
    for text, color in content_rows:
        content = truncate_visible(str(text), inner_width - 4)
        pad = max(0, inner_width - 2 - visible_len(content))
        rows.append(f"{b.v} {c(content, color)}{' ' * pad} {b.v}")
    bottom = f"{b.bl}{b.h * inner_width}{b.br}"
    return "\n".join([top, *rows, bottom])


def render_tool_card(
    tool_name: str,
    args: dict[str, Any] | None = None,
    result: dict[str, Any] | None = None,
    status: str = "auto",
    width: int | None = None,
    box: BoxChars | None = None,
    show_diff: bool = True,
) -> str:
    """Renders a structured visual card for tool calls and their execution results.
    Includes tool metadata, parameters, status badges, execution summary, and optional diff.
    """
    b = box or BoxChars.get()
    cols = width or shutil.get_terminal_size((80, 24)).columns
    cols = max(50, cols)
    inner_width = cols - 2

    # 1. Resolve status
    if status == "auto":
        if result is None:
            resolved_status = "running"
        elif isinstance(result, dict):
            resolved_status = "success" if result.get("success", False) else "error"
        else:
            resolved_status = "success" if result else "error"
    else:
        resolved_status = status.lower()

    use_unicode = (b != ASCII) and is_unicode_supported()
    if resolved_status in ("running", "calisiyor", "pending"):
        icon = "⚡" if use_unicode else "*"
        status_badge_text = "[ÇALIŞIYOR]"
        status_badge_colored = c(status_badge_text, Colors.YELLOW, Colors.BOLD)
    elif resolved_status in ("success", "basarili", "done", "ok"):
        icon = "✓" if use_unicode else "+"
        status_badge_text = "[TAMAMLANDI]"
        status_badge_colored = c(status_badge_text, Colors.GREEN, Colors.BOLD)
    else:
        icon = "✗" if use_unicode else "x"
        status_badge_text = "[HATA]"
        status_badge_colored = c(status_badge_text, Colors.RED, Colors.BOLD)

    badge = f" {icon} Araç: {tool_name} {status_badge_colored} "
    plain_badge = f" {icon} Araç: {tool_name} {status_badge_text} "
    b_len = visible_len(plain_badge)
    rem_top = max(0, inner_width - 1 - b_len)
    top = f"{b.tl}{b.h}{badge}{b.h * rem_top}{b.tr}"

    body_lines: list[str] = []

    # 2. Format arguments
    if args:
        arg_items = []
        for k, v in args.items():
            val_str = repr(v)
            if len(val_str) > 50:
                val_str = val_str[:47] + "..."
            arg_items.append(f"{c(k, GoldTheme.ACCENT)}={val_str}")
        arg_text = f"{c('Parametreler:', Colors.BOLD)} " + ", ".join(arg_items)
        pad = inner_width - 2 - visible_len(arg_text)
        if pad < 0:
            arg_text = truncate_visible(arg_text, inner_width - 2)
            pad = 0
        body_lines.append(f"{b.v} {arg_text}{' ' * pad} {b.v}")

    # 3. Format result
    if result is not None:
        if isinstance(result, dict):
            if not result.get("success", False):
                raw_err = str(result.get("error") or result.get("stderr") or "İşlem başarısız.").strip()
                err_lines = [l.rstrip() for l in raw_err.splitlines() if l.strip()]
                first_err = err_lines[0] if err_lines else "İşlem başarısız."
                res_text = f"{c('Hata:', Colors.RED, Colors.BOLD)} {first_err}"
                pad = inner_width - 2 - visible_len(res_text)
                if pad < 0:
                    res_text = truncate_visible(res_text, inner_width - 2)
                    pad = 0
                body_lines.append(f"{b.v} {res_text}{' ' * pad} {b.v}")
                if len(err_lines) > 1:
                    for el in err_lines[1:4]:
                        pad = inner_width - 4 - visible_len(el)
                        if pad < 0:
                            el = truncate_visible(el, inner_width - 4)
                            pad = 0
                        pad_str = " " * pad
                        body_lines.append(f"{b.v}   {c(el, Colors.RED)}{pad_str} {b.v}")
            else:
                if tool_name == "read_file":
                    lines_count = result.get("end_line", 0) - result.get("start_line", 0) + 1
                    res_text = f"{c('Sonuç:', Colors.GREEN, Colors.BOLD)} {lines_count} satır okundu ({result.get('path', '')})"
                elif tool_name == "write_file":
                    backup_info = f" [Yedek: {result['backup']}]" if result.get("backup") else ""
                    res_text = f"{c('Sonuç:', Colors.GREEN, Colors.BOLD)} {result.get('bytes_written')} bayt yazıldı ({result.get('path', '')}){backup_info}"
                elif tool_name == "replace_text":
                    backup_info = f" [Yedek: {result['backup']}]" if result.get("backup") else ""
                    res_text = f"{c('Sonuç:', Colors.GREEN, Colors.BOLD)} Güncellendi: {result.get('path', '')}{backup_info}"
                elif tool_name == "run_command":
                    dur = result.get("duration", 0)
                    res_text = f"{c('Sonuç:', Colors.GREEN, Colors.BOLD)} Çıkış kodu: {result.get('exit_code')} ({dur}s)"
                elif tool_name == "list_files":
                    res_text = f"{c('Sonuç:', Colors.GREEN, Colors.BOLD)} {result.get('total_items')} öge listelendi"
                elif tool_name == "search_text":
                    res_text = f"{c('Sonuç:', Colors.GREEN, Colors.BOLD)} {result.get('total_matches')} eşleşme bulundu"
                else:
                    res_text = f"{c('Sonuç:', Colors.GREEN, Colors.BOLD)} İşlem tamamlandı"

                pad = inner_width - 2 - visible_len(res_text)
                if pad < 0:
                    res_text = truncate_visible(res_text, inner_width - 2)
                    pad = 0
                body_lines.append(f"{b.v} {res_text}{' ' * pad} {b.v}")

            # Command stdout preview inside card if present
            if tool_name == "run_command" and result.get("stdout"):
                stdout = str(result.get("stdout", "")).strip()
                if stdout:
                    preview_lines = stdout.splitlines()[:5]
                    body_lines.append(f"{b.v} {c('--- Çıktı ---', Colors.DIM)}{' ' * max(0, inner_width - 15)} {b.v}")
                    for s_line in preview_lines:
                        s_clean = s_line.rstrip()
                        pad = inner_width - 2 - visible_len(s_clean)
                        if pad < 0:
                            s_clean = truncate_visible(s_clean, inner_width - 2)
                            pad = 0
                        body_lines.append(f"{b.v} {c(s_clean, Colors.DIM)}{' ' * pad} {b.v}")
        else:
            res_str = str(result).strip()
            if resolved_status == "error":
                res_text = f"{c('Hata:', Colors.RED, Colors.BOLD)} {res_str}"
            else:
                res_text = f"{c('Sonuç:', Colors.GREEN, Colors.BOLD)} {res_str}"
            pad = inner_width - 2 - visible_len(res_text)
            if pad < 0:
                res_text = truncate_visible(res_text, inner_width - 2)
                pad = 0
            body_lines.append(f"{b.v} {res_text}{' ' * pad} {b.v}")

    bot = f"{b.bl}{b.h * inner_width}{b.br}"
    card_str = "\n".join([top] + body_lines + [bot])

    # 4. Attach diff box if diff present and show_diff is True
    if show_diff and isinstance(result, dict) and result.get("diff"):
        diff_title = f"Diff: {os.path.basename(result.get('path', ''))}" if result.get("path") else "Değişiklikler"
        diff_card = render_diff_box(result["diff"], title=diff_title, width=cols, box=b)
        return f"{card_str}\n{diff_card}"

    return card_str


TOOL_TITLE_TEMPLATES: dict[str, str] = {
    "write_to_file": "# Yazıldı {detail}",
    "write_file": "# Yazıldı {detail}",
    "create_file": "# Oluşturuldu {detail}",
    "replace_file_content": "← Düzenlendi {detail}",
    "replace_text": "← Düzenlendi {detail}",
    "read_file": "# Okundu {detail}",
    "run_command": "$ {detail}",
    "web_search": "# Web araması: {detail}",
    "web_fetch": "# Web sayfası: {detail}",
}


def primary_arg_value(args_summary: str, limit: int = 60) -> str:
    """Picks the human-meaningful value out of an ``k='v', k2='v2'`` argument summary."""
    matches = re.findall(r"(\w+)=('([^']*)'|\"([^\"]*)\")", args_summary or "")
    if not matches:
        return (args_summary or "")[:limit]
    for key in ("path", "filePath", "file_path", "command", "pattern", "query", "url", "name"):
        for match in matches:
            if match[0] == key:
                return (match[2] or match[3])[:limit]
    return (matches[0][2] or matches[0][3])[:limit]


def block_tool_title(tool_name: str, detail: str = "") -> str:
    """Builds the opencode-style window title for a tool call (# Yazıldı …, ← Düzenlendi …, $ …).

    Unknown tools keep their raw name in the title so the window is always
    self-describing.
    """
    detail = primary_arg_value(detail)
    template = TOOL_TITLE_TEMPLATES.get(tool_name)
    if template:
        return template.format(detail=detail or tool_name).strip()
    return f"# {tool_name}" + (f" · {detail}" if detail else "")


def render_block_tool(
    title: str = "",
    lines: list[str] | None = None,
    status: str = "done",
    width: int | None = None,
    palette: type[Any] | None = None,
    theme: str | None = None,
    max_lines: int = 10,
    error: str = "",
    panel: bool = True,
    color: bool = True,
) -> str:
    """Renders an opencode `BlockTool` window: a left rail plus a panel background.

    States: ``running`` prefixes the title with a spinner glyph, ``error``
    appends the message in red, ``done`` is the resting state.  Bodies longer
    than `max_lines` collapse with an explicit "+N satır" note so the window
    never grows past the viewport.

    A window is never left as a bare title: a body-less window shows
    "çalışıyor…" while running and "çıktı yok" when finished, and errors carry
    a ``✗`` marker so the failed state is still legible without colour.
    """
    pal = palette or get_theme_palette(theme)
    cols = max(24, width or shutil.get_terminal_size((80, 24)).columns)
    body_lines = [line for line in (lines or [])]
    avail = max(10, cols - 2)
    rail_style = getattr(pal, "PANEL_BAR", None) or pal.BORDER
    rail = theme_color("┃ " if is_unicode_supported() else "| ", rail_style, color=color)
    bg = pal.SURFACE if panel else ""
    out: list[str] = []

    def emit(content: str, style: str = "") -> None:
        line = truncate_visible(content, avail)
        pad = " " * max(0, avail - visible_len(line))
        body = f"{style}{line}{pad}{Colors.RESET}" if style else f"{line}{pad}"
        out.append(f"{rail}{bg}{body}{Colors.RESET}")

    uni = is_unicode_supported()
    if title:
        if status == "running":
            marker = spinner_frame(unicode=uni)
            emit(f" {marker} {re.sub(r'^[#←$]\s*', '', title)}", pal.MUTED)
        else:
            emit(f" {title}", pal.MUTED)
        if body_lines or error:
            emit("")

    shown = body_lines[:max_lines] if max_lines and max_lines > 0 else body_lines
    for line in shown:
        emit(f" {line}", pal.TEXT)

    hidden = len(body_lines) - len(shown)
    if hidden > 0:
        emit(f" … +{hidden} satır daha", pal.MUTED)
    if error:
        emit(f" {'✗' if uni else '!'} {error}", f"{Colors.BOLD}{Colors.RED}")
    elif not body_lines:
        emit(f" {'çalışıyor…' if status == 'running' else 'çıktı yok'}", pal.MUTED)

    return "\n".join(out)


def highlight_code_syntax(line: str, lang: str = "") -> str:
    """Lightweight ANSI syntax highlighter for terminal code blocks (OpenCode style)."""
    if not line:
        return ""
    comment_idx = -1
    lang_lower = (lang or "").lower()
    if lang_lower in ("python", "py", "bash", "sh", "yaml", "yml", "dockerfile"):
        if "#" in line:
            in_s = False
            for i, ch in enumerate(line):
                if ch in ('"', "'"):
                    in_s = not in_s
                elif ch == '#' and not in_s:
                    comment_idx = i
                    break
    elif lang_lower not in ("html", "htm", "xml", "svg"):
        if "//" in line:
            in_s = False
            for i in range(len(line) - 1):
                if line[i] in ('"', "'"):
                    in_s = not in_s
                elif line[i:i+2] == '//' and not in_s:
                    comment_idx = i
                    break
        elif "/*" in line:
            in_s = False
            for i in range(len(line) - 1):
                if line[i] in ('"', "'"):
                    in_s = not in_s
                elif line[i:i+2] == '/*' and not in_s:
                    comment_idx = i
                    break

    if comment_idx >= 0:
        code_part = line[:comment_idx]
        comment_part = line[comment_idx:]
        return highlight_code_syntax(code_part, lang) + c(comment_part, Colors.DIM)

    if lang_lower in ("html", "htm", "xml", "svg"):
        result: list[str] = []
        tag_pattern = re.compile(r"<!--.*?-->|<![^>]*>|<\?[^>]*\?>|</?[a-zA-Z][^<>]*?>")
        tag_name_pattern = re.compile(r"^(</?)([a-zA-Z][a-zA-Z0-9_:-]*)")
        attribute_pattern = re.compile(r"([^\s=/>]+)(\s*=\s*)(\"[^\"]*\"|'[^']*'|[^\s>]+)?")
        cursor = 0
        for match in tag_pattern.finditer(line):
            result.append(line[cursor:match.start()])
            token = match.group()
            if token.startswith("<!--"):
                result.append(c(token, Colors.DIM))
            elif token.startswith(("<!", "<?")):
                result.append(c(token, Colors.BOLD, GoldTheme.GOLD))
            else:
                name_match = tag_name_pattern.match(token)
                if name_match is None:
                    result.append(c(token, Colors.BOLD, GoldTheme.GOLD))
                else:
                    result.append(c(name_match.group(1) + name_match.group(2), Colors.BOLD, GoldTheme.GOLD))
                    attributes = token[name_match.end():-1]
                    attr_cursor = 0
                    for attr_match in attribute_pattern.finditer(attributes):
                        result.append(attributes[attr_cursor:attr_match.start()])
                        result.append(c(attr_match.group(1), GoldTheme.GOLD_LIGHT))
                        result.append(attr_match.group(2))
                        value = attr_match.group(3)
                        if value:
                            result.append(c(value, Colors.GREEN))
                        attr_cursor = attr_match.end()
                    result.append(attributes[attr_cursor:])
                    result.append(c(">", Colors.BOLD, GoldTheme.GOLD))
            cursor = match.end()
        result.append(line[cursor:])
        return "".join(result)

    if lang_lower in ("css", "scss", "less"):
        m_prop = re.match(r"^(\s*)([a-zA-Z-]+)(\s*:\s*)(.*)$", line)
        if m_prop and not line.strip().startswith(("@", "/*")):
            indent, prop, colon, rest = m_prop.groups()
            val_tokens = re.split(r'(".*?"|\'.*?\'|#[0-9a-fA-F]{3,8}\b|\b\d+(?:\.\d+)?(?:px|em|rem|%|vh|vw|s|ms|deg|fr|pt)?\b|!important|\b(?:none|flex|grid|block|inline-block|inline|auto|inherit|initial|relative|absolute|fixed|sticky|center|pointer|hidden|visible|bold|italic|solid|dashed|dotted)\b)', rest)
            val_styled = []
            for vt in val_tokens:
                if not vt:
                    continue
                if vt.startswith(('"', "'")):
                    val_styled.append(c(vt, Colors.GREEN))
                elif vt.startswith("#"):
                    val_styled.append(c(vt, Colors.CYAN))
                elif re.match(r'^\d+(?:\.\d+)?(?:px|em|rem|%|vh|vw|s|ms|deg|fr|pt)?$', vt):
                    val_styled.append(c(vt, Colors.CYAN))
                elif vt == "!important":
                    val_styled.append(c(vt, Colors.BOLD, GoldTheme.ACCENT))
                elif vt in ("none", "flex", "grid", "block", "inline-block", "inline", "auto", "inherit", "initial", "relative", "absolute", "fixed", "sticky", "center", "pointer", "hidden", "visible", "bold", "italic", "solid", "dashed", "dotted"):
                    val_styled.append(c(vt, GoldTheme.ACCENT))
                else:
                    val_styled.append(vt)
            return f"{indent}{c(prop, GoldTheme.GOLD_LIGHT)}{colon}{''.join(val_styled)}"
        tokens = re.split(r'(\.[a-zA-Z_-][a-zA-Z0-9_-]*|#[a-zA-Z_-][a-zA-Z0-9_-]*|@[a-zA-Z_-]+|:[a-zA-Z_-]+|[{};])', line)
        sel_styled = []
        for st in tokens:
            if not st:
                continue
            if st.startswith("."):
                sel_styled.append(c(st, GoldTheme.GOLD))
            elif st.startswith("#"):
                sel_styled.append(c(st, Colors.CYAN))
            elif st.startswith("@"):
                sel_styled.append(c(st, Colors.BOLD, GoldTheme.GOLD))
            elif st.startswith(":"):
                sel_styled.append(c(st, GoldTheme.ACCENT))
            else:
                sel_styled.append(st)
        return "".join(sel_styled)

    if lang_lower in ("json", "jsonc"):
        m_json = re.match(r'^(\s*)(".*?")(\s*:\s*)(.*)$', line)
        if m_json:
            indent, key, colon, rest = m_json.groups()
            rest_tokens = re.split(r'(".*?"|\b-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?\b|\btrue\b|\bfalse\b|\bnull\b)', rest)
            rest_styled = []
            for rt in rest_tokens:
                if not rt:
                    continue
                if rt.startswith('"') and rt.endswith('"'):
                    rest_styled.append(c(rt, Colors.GREEN))
                elif re.match(r'^-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?$', rt):
                    rest_styled.append(c(rt, Colors.CYAN))
                elif rt in ("true", "false", "null"):
                    rest_styled.append(c(rt, GoldTheme.ACCENT))
                else:
                    rest_styled.append(rt)
            return f"{indent}{c(key, GoldTheme.GOLD_LIGHT)}{colon}{''.join(rest_styled)}"
        tokens = re.split(r'(".*?"|\b-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?\b|\btrue\b|\bfalse\b|\bnull\b)', line)
        styled = []
        for t in tokens:
            if not t:
                continue
            if t.startswith('"') and t.endswith('"'):
                styled.append(c(t, Colors.GREEN))
            elif re.match(r'^-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?$', t):
                styled.append(c(t, Colors.CYAN))
            elif t in ("true", "false", "null"):
                styled.append(c(t, GoldTheme.ACCENT))
            else:
                styled.append(t)
        return "".join(styled)

    keywords = {
        "def", "class", "return", "if", "elif", "else", "for", "while",
        "try", "except", "finally", "with", "as", "import", "from", "in",
        "is", "not", "and", "or", "lambda", "yield", "async", "await",
        "function", "const", "let", "var", "export", "interface", "type",
        "switch", "case", "break", "continue", "throw", "catch", "new",
        "pub", "fn", "struct", "enum", "impl", "mut", "use", "mod",
        "package", "public", "private", "protected", "void", "static",
    }
    tokens = re.split(r'(".*?"|\'.*?\')', line)
    result = []
    for token in tokens:
        if token.startswith(('"', "'")) and token.endswith(('"', "'")) and len(token) >= 2:
            result.append(c(token, Colors.GREEN))
        else:
            words = re.split(r'(\b[a-zA-Z_]\w*\b|\b\d+\b)', token)
            for w in words:
                if w in keywords:
                    result.append(c(w, Colors.BOLD, GoldTheme.GOLD))
                elif w.isdigit():
                    result.append(c(w, Colors.CYAN))
                elif w in ("True", "False", "None", "null", "true", "false", "undefined", "self"):
                    result.append(c(w, GoldTheme.ACCENT))
                else:
                    result.append(w)
    return "".join(result)


def _render_code_window_lines(code_lines: list[str], code_lang: str, inner_width: int, b: BoxChars) -> list[str]:
    badge = f" {code_lang or 'kod'} "
    b_len = visible_len(badge)
    rem = max(0, inner_width - 1 - b_len)
    border_color = GoldTheme.BORDER
    accent_color = GoldTheme.GOLD
    bg = GoldTheme.SURFACE
    c_top = f"{border_color}{b.tl}{b.h}{accent_color}{badge}{border_color}{b.h * rem}{b.tr}{Colors.RESET}"
    c_body = []
    for cl in code_lines:
        cl_exp = cl.expandtabs(4)
        pad = inner_width - 2 - visible_len(cl_exp)
        if pad < 0:
            cl_trunc = truncate_visible(cl_exp, inner_width - 2)
            pad = 0
        else:
            cl_trunc = cl_exp
        pad_str = " " * pad
        highlighted = highlight_code_syntax(cl_trunc, code_lang)
        c_body.append(f"{border_color}{b.v}{Colors.RESET}{bg} {highlighted}{pad_str} {Colors.RESET}{border_color}{b.v}{Colors.RESET}")
    c_bot = f"{border_color}{b.bl}{b.h * inner_width}{b.br}{Colors.RESET}"
    return [c_top] + c_body + [c_bot]


def format_markdown(
    text: str,
    width: int | None = None,
    box: BoxChars | None = None,
    colorize: bool = True,
) -> str:
    """Formats markdown text into terminal-friendly styled output with zero external dependencies.
    Renders headers, code blocks (with syntax cards), inline code, bold, italic,
    lists, blockquotes, and horizontal rules.
    """
    if not text:
        return ""

    if not colorize:
        return text

    b = box or BoxChars.get()
    cols = width or shutil.get_terminal_size((80, 24)).columns
    cols = max(40, cols)
    inner_width = cols - 2

    lines = text.splitlines()
    out: list[str] = []
    in_code_block = False
    code_lang = ""
    code_lines: list[str] = []

    for line in lines:
        stripped = line.strip()

        # Fenced code block delimiter
        if stripped.startswith("```"):
            if not in_code_block:
                in_code_block = True
                code_lang = stripped[3:].strip()
                code_lines = []
            else:
                in_code_block = False
                out.extend(_render_code_window_lines(code_lines, code_lang, inner_width, b))
            continue

        if in_code_block:
            code_lines.append(line)
            continue

        # Horizontal rules
        if stripped in ("---", "***", "___", "- - -", "* * *"):
            out.append(c(b.h * inner_width, Colors.DIM))
            continue

        # Headers
        use_unicode = is_unicode_supported()
        if line.startswith("### "):
            h_icon = "●" if use_unicode else "#"
            out.append(c(f"{h_icon} {line[4:].strip()}", Colors.BOLD, Colors.YELLOW))
            continue
        if line.startswith("## "):
            h_icon = "▶" if use_unicode else "##"
            out.append(c(f"{h_icon} {line[3:].strip()}", Colors.BOLD, GoldTheme.ACCENT))
            continue
        if line.startswith("# "):
            h_icon = "■" if use_unicode else "###"
            out.append(c(f"{h_icon} {line[2:].strip()}", Colors.BOLD, GoldTheme.ACCENT, Colors.UNDERLINE))
            continue

        # Blockquotes & Alerts
        if line.startswith("> "):
            bq_content = line[2:].strip()
            m_alert = re.match(r"^\[!(NOTE|TIP|IMPORTANT|WARNING|CAUTION)\](.*)$", bq_content, re.IGNORECASE)
            if m_alert:
                kind, rest = m_alert.group(1).upper(), m_alert.group(2).strip()
                if kind == "NOTE":
                    badge = c("[Bilgi]", GoldTheme.ACCENT, Colors.BOLD)
                elif kind == "TIP":
                    badge = c("[İpucu]", Colors.GREEN, Colors.BOLD)
                elif kind in ("WARNING", "CAUTION"):
                    badge = c("[Uyarı]", Colors.YELLOW, Colors.BOLD)
                else:
                    badge = c("[Önemli]", GoldTheme.GOLD, Colors.BOLD)
                out.append(f"{c(b.v, GoldTheme.BORDER)} {badge}{(' ' + rest) if rest else ''}")
            else:
                out.append(f"{c(b.v, GoldTheme.BORDER)} {c(bq_content, Colors.DIM)}")
            continue

        # Lists: Unordered (* or -)
        m_unordered = re.match(r"^([ \t]*)[*\-] (.*)$", line)
        if m_unordered:
            indent, item_text = m_unordered.groups()
            bullet = "•" if is_unicode_supported() else "*"
            line = f"{indent}{c(bullet, GoldTheme.GOLD)} {item_text}"

        # Lists: Ordered (1. 2. etc.)
        m_ordered = re.match(r"^(\s*)(\d+)\.\s+(.*)", line)
        if m_ordered:
            indent, num, item_text = m_ordered.groups()
            line = f"{indent}{c(f'{num}.', GoldTheme.GOLD)} {item_text}"

        # Inline code: `code`
        line = re.sub(r"`([^`]+)`", lambda m: c(m.group(1), Colors.YELLOW), line)

        # Bold: **bold** or __bold__
        line = re.sub(r"\*\*([^*]+)\*\*", lambda m: c(m.group(1), Colors.BOLD), line)
        line = re.sub(r"__([^_]+)__", lambda m: c(m.group(1), Colors.BOLD), line)

        # Italic: *italic* or _italic_
        line = re.sub(r"(?<!\w)\*([^*]+)\*(?!\w)", lambda m: c(m.group(1), Colors.DIM), line)

        # Links: [text](https://...) -> styled text with dim url
        line = re.sub(r'\[([^\]]+)\]\((https?://[^)]+)\)', lambda m: f"{c(m.group(1), GoldTheme.ACCENT, Colors.UNDERLINE)} {c('(' + m.group(2) + ')', Colors.DIM)}", line)

        out.append(line)

    # If code block was unclosed at EOF, flush it
    if in_code_block:
        out.extend(_render_code_window_lines(code_lines, code_lang, inner_width, b))

    return "\n".join(out)


def render_help_card(
    registry: SlashRegistry | None = None,
    width: int | None = None,
    box: BoxChars | None = None,
) -> str:
    """Renders a framed help card listing all slash commands and shortcuts."""
    b = box or BoxChars.get()
    cols = width or shutil.get_terminal_size((80, 24)).columns
    cols = max(50, cols)
    inner_width = cols - 2

    reg = registry or SlashRegistry()
    cmds = reg.all_commands()

    title = " AyasCode Komut Kılavuzu "
    blen = visible_len(title)
    rem = inner_width - 1 - blen
    if rem >= 1:
        top = f"{b.tl}{b.h}{c(title, Colors.BOLD, GoldTheme.ACCENT)}{b.h * rem}{b.tr}"
    else:
        top = f"{b.tl}{b.h * inner_width}{b.tr}"

    body_lines: list[str] = []

    # Table header
    cmd_header = f"{c('Komut', Colors.BOLD, GoldTheme.ACCENT):<24} {c('Açıklama', Colors.BOLD)}"
    pad_h = inner_width - 2 - visible_len(cmd_header)
    body_lines.append(f"{b.v} {cmd_header}{' ' * max(0, pad_h)} {b.v}")
    body_lines.append(f"{b.ml}{b.h * inner_width}{b.mr}")

    for cmd in cmds:
        name_str = f"{cmd.name} {cmd.args_hint}".strip()
        name_styled = c(name_str, Colors.YELLOW)
        name_vlen = visible_len(name_str)
        target_w = 22
        if name_vlen < target_w:
            padded_name = name_styled + " " * (target_w - name_vlen)
        else:
            padded_name = name_styled + " "

        available_desc = inner_width - 2 - visible_len(padded_name)
        if available_desc > 0:
            desc_text = truncate_visible(cmd.description, available_desc)
            line_content = f"{padded_name}{desc_text}"
        else:
            line_content = truncate_visible(padded_name, inner_width - 2)

        pad = inner_width - 2 - visible_len(line_content)
        if pad < 0:
            line_content = truncate_visible(line_content, inner_width - 2)
            pad = 0
        body_lines.append(f"{b.v} {line_content}{' ' * pad} {b.v}")

    tip_text = "İpucu: '/' tuşlayarak komut paletini açabilirsiniz"
    tip_badge = f" {tip_text} "
    tip_len = visible_len(tip_badge)
    rem_bot = inner_width - 1 - tip_len
    if rem_bot >= 1:
        bot = f"{b.bl}{b.h}{c(tip_badge, Colors.DIM)}{b.h * rem_bot}{b.br}"
    else:
        bot = f"{b.bl}{b.h * inner_width}{b.br}"

    return "\n".join([top] + body_lines + [bot])


def render_status_card(
    config: Any,
    conversation: Any = None,
    width: int | None = None,
    box: BoxChars | None = None,
) -> str:
    """Renders a framed status card with active config, model, session metrics, and masked API key."""
    b = box or BoxChars.get()
    cols = width or shutil.get_terminal_size((80, 24)).columns
    cols = max(50, cols)
    inner_width = cols - 2

    title = " Oturum Durumu "
    blen = visible_len(title)
    rem = inner_width - 1 - blen
    if rem >= 1:
        top = f"{b.tl}{b.h}{c(title, Colors.BOLD, GoldTheme.ACCENT)}{b.h * rem}{b.tr}"
    else:
        top = f"{b.tl}{b.h * inner_width}{b.tr}"

    mode_name = getattr(config, "mode", None) or "build"
    mode_badge = format_mode_badge(mode_name, colorize=True)
    theme_name = normalize_theme_name(getattr(config, "theme", "gold"))
    raw_prov = str(getattr(config, "provider", "") or "").strip()
    raw_model = str(getattr(config, "model", "") or "").strip()
    provider_name = raw_prov or "Tanımlanmadı"
    model_name = raw_model or ("/connect" if not raw_prov else "Tanımlanmadı")
    if raw_prov:
        active_url = str(getattr(config, "active_url", getattr(config, "base_url", "")) or "(yok)")
    else:
        active_url = "Tanımlanmadı"

    msg_count = 0
    if conversation is not None:
        messages = getattr(conversation, "messages", [])
        if isinstance(messages, list):
            msg_count = len(messages)

    raw_key = ""
    if hasattr(config, "get_api_key"):
        try:
            raw_key = config.get_api_key(raw_prov) if raw_prov else ""
        except Exception:
            raw_key = ""

    needs_key = True
    if raw_prov == "ollama":
        needs_key = False
    elif hasattr(config, "providers") and isinstance(config.providers, dict):
        p_cfg = config.providers.get(raw_prov, {})
        needs_key = p_cfg.get("key", True)

    if not needs_key:
        key_status = c("Anahtar gerekmez", Colors.DIM)
    elif raw_key:
        masked = raw_key[:4] + "..." + raw_key[-4:] if len(raw_key) > 8 else "****"
        key_status = c(f"Ayarlandı ({masked})", Colors.GREEN)
    else:
        key_status = c("Eksik", Colors.YELLOW)

    cwd_raw = os.getcwd()
    cwd_disp = shorten_path(cwd_raw, max_len=max(20, inner_width - 22))

    rows = [
        ("Çalışma Modu", mode_badge),
        ("Tema", theme_name),
        ("Sağlayıcı", f"{c(provider_name, GoldTheme.ACCENT, Colors.BOLD)} ({c(model_name, Colors.BOLD)})"),
        ("Base URL", c(active_url, Colors.DIM)),
        ("API Anahtarı", key_status),
        ("Geçmiş Mesaj", "Henüz yok" if msg_count == 0 else f"{msg_count} adet"),
        ("Çalışma Dizini", c(cwd_disp, Colors.DIM)),
    ]

    body_lines: list[str] = []
    label_width = 16
    for label, val in rows:
        label_part = f"  {label:<{label_width}}: "
        avail = inner_width - 2 - visible_len(label_part)
        if avail > 0:
            val_trunc = truncate_visible(val, avail)
            line_content = f"{label_part}{val_trunc}"
        else:
            line_content = truncate_visible(label_part, inner_width - 2)

        pad = inner_width - 2 - visible_len(line_content)
        if pad < 0:
            line_content = truncate_visible(line_content, inner_width - 2)
            pad = 0
        body_lines.append(f"{b.v} {line_content}{' ' * pad} {b.v}")

    bot = f"{b.bl}{b.h * inner_width}{b.br}"
    return "\n".join([top] + body_lines + [bot])


def render_select_dialog(
    title: str,
    options: list[tuple[str, str]],
    selected_index: int = 0,
    width: int | None = None,
    box: BoxChars | None = None,
    max_visible: int | None = 10,
    search_query: str | None = None,
    search_placeholder: str = "Search models",
    search_total_count: int | None = None,
    fixed_height: bool = False,
    empty_label: str | None = None,
    current: str = "",
) -> str:
    """Renders a framed picker with optional search and fixed-height rows."""
    b = box or BoxChars.get()
    cols = width or shutil.get_terminal_size((80, 24)).columns
    cols = max(40, cols)
    inner_width = cols - 2
    fixed_rows = max_visible if max_visible and max_visible > 0 else 0
    reserve_pages = bool(
        fixed_height
        and fixed_rows
        and search_total_count is not None
        and search_total_count > fixed_rows
    )

    if options:
        sel = max(0, min(selected_index, len(options) - 1))
        badge_text = f" {title} ({sel + 1}/{len(options)}) "
    else:
        sel = 0
        badge_text = f" {title} "

    blen = visible_len(badge_text)
    rem = inner_width - 1 - blen
    if rem >= 1:
        top = f"{b.tl}{b.h}{c(badge_text, Colors.BOLD, GoldTheme.ACCENT)}{b.h * rem}{b.tr}"
    else:
        top = f"{b.tl}{b.h * inner_width}{b.tr}"

    body_lines: list[str] = []
    blank_line = f"{b.v}{' ' * max(0, inner_width - 2)} {b.v}"
    if search_query is not None:
        text_width = max(0, inner_width - 2)
        count_text = f"{len(options)}/{search_total_count}" if search_total_count is not None else ""
        value_width = max(0, text_width - visible_len(count_text) - (1 if count_text else 0))
        search_text = truncate_visible(f"{search_placeholder}: {search_query}", value_width)
        search_content = search_text
        if count_text:
            search_content += f"{' ' * max(1, value_width - visible_len(search_text) + 1)}{count_text}"
        search_content = truncate_visible(search_content, text_width)
        body_lines.append(
            f"{b.v} {search_content}{' ' * max(0, text_width - visible_len(search_content))} {b.v}"
        )

    if not options:
        empty_msg = empty_label or ("E\u015fle\u015fme yok \u2014 Enter ile \u00f6zel model girebilirsiniz" if search_query is not None else "(Se\u00e7enek bulunamad\u0131)")
        pad = inner_width - 2 - visible_len(empty_msg)
        if reserve_pages:
            body_lines.append(blank_line)
        body_lines.append(f"{b.v} {empty_msg}{' ' * max(0, pad)} {b.v}")
        if fixed_rows:
            body_lines.extend([blank_line] * max(0, fixed_rows - 1))
        if reserve_pages:
            body_lines.append(blank_line)
    else:
        total = len(options)
        if max_visible is not None and max_visible > 0 and total > max_visible:
            half = max_visible // 2
            start_idx = max(0, min(sel - half, total - max_visible))
            end_idx = min(total, start_idx + max_visible)
            visible_slice = list(range(start_idx, end_idx))
            has_prev = start_idx > 0
            has_next = end_idx < total
        else:
            visible_slice = list(range(total))
            has_prev = False
            has_next = False

        if has_prev or reserve_pages:
            if has_prev:
                prev_hint = c(f"  \u25b2 ... ({start_idx} \xf6nceki se\u00e7enek)", Colors.DIM)
                pad_prev = inner_width - 2 - visible_len(prev_hint)
                body_lines.append(f"{b.v} {prev_hint}{' ' * max(0, pad_prev)} {b.v}")
            else:
                body_lines.append(blank_line)

        has_unicode = is_unicode_supported()
        arrow_ptr = "\u25b8" if has_unicode else ">"
        dot_curr = "\u25cf" if has_unicode else "*"
        dot_other = "\u25cb" if has_unicode else "o"
        plus_char = "+"

        for idx in visible_slice:
            opt_id, opt_desc = options[idx]
            is_active = idx == sel
            is_custom = opt_id == "__custom__"
            is_current = bool((current and opt_id == current) or ("(se\u00e7ili)" in opt_desc))

            if is_custom:
                if is_active:
                    prefix = c(f"{arrow_ptr} {plus_char} ", GoldTheme.ACCENT, Colors.BOLD)
                    tag = c("[Özel Model]", Colors.BOLD, GoldTheme.ACCENT)
                    desc_text = c(opt_desc, GoldTheme.ACCENT)
                    content = f"{prefix}{tag} {desc_text}"
                else:
                    prefix = f"  {c(plus_char, Colors.YELLOW)} "
                    tag = c("[\u00d6zel Model]", Colors.DIM)
                    content = f"{prefix}{tag} {opt_desc}"
            elif is_current:
                if is_active:
                    prefix = c(f"{arrow_ptr} {dot_curr} ", GoldTheme.ACCENT, Colors.BOLD)
                    id_styled = c(f"[{opt_id}]", Colors.BOLD, GoldTheme.ACCENT)
                    desc_text = c(opt_desc, GoldTheme.ACCENT)
                    content = f"{prefix}{id_styled} {desc_text}"
                else:
                    prefix = f"  {c(dot_curr, Colors.GREEN)} "
                    id_styled = f"[{opt_id}]"
                    content = f"{prefix}{id_styled} {opt_desc}"
            else:
                if is_active:
                    prefix = c(f"{arrow_ptr} {dot_other} ", GoldTheme.ACCENT, Colors.BOLD)
                    id_styled = c(f"[{opt_id}]", Colors.BOLD, GoldTheme.ACCENT)
                    desc_text = c(opt_desc, GoldTheme.ACCENT)
                    content = f"{prefix}{id_styled} {desc_text}"
                else:
                    prefix = f"  {c(dot_other, Colors.DIM)} "
                    id_styled = f"[{opt_id}]"
                    content = f"{prefix}{id_styled} {opt_desc}"

            pad = inner_width - 2 - visible_len(content)
            if pad < 0:
                content = truncate_visible(content, inner_width - 2)
                pad = 0
            body_lines.append(f"{b.v} {content}{' ' * pad} {b.v}")

        if fixed_rows:
            body_lines.extend([blank_line] * max(0, fixed_rows - len(visible_slice)))

        if has_next or reserve_pages:
            if has_next:
                rem_after = total - end_idx
                next_hint = c(f"  \u25bc ... ({rem_after} sonraki se\u00e7enek)", Colors.DIM)
                pad_next = inner_width - 2 - visible_len(next_hint)
                body_lines.append(f"{b.v} {next_hint}{' ' * max(0, pad_next)} {b.v}")
            else:
                body_lines.append(blank_line)

    footer_hint = (
        "Yaz: Filtrele | Enter: Se\u00e7 | \u2191/\u2193: Gezin | Esc: Kapat"
        if search_query is not None
        else "Enter: Se\u00e7 | \u2191/\u2193: Gezin | Esc: Kapat"
    )
    f_badge = f" {footer_hint} "
    flen = visible_len(f_badge)
    rem_bot = inner_width - 1 - flen
    if rem_bot >= 1:
        bot = f"{b.bl}{b.h}{c(f_badge, Colors.DIM)}{b.h * rem_bot}{b.br}"
    else:
        bot = f"{b.bl}{b.h * inner_width}{b.br}"

    return "\n".join([top] + body_lines + [bot])


def read_text_input_centered(
    title: str,
    prompt: str = "> ",
    mask: bool = False,
    default: str = "",
    width: int | None = None,
    box: BoxChars | None = None,
    restore_background: Any = None,
    key_reader: Any = None,
) -> str | None:
    """Reads text input in a centered overlay box. Returns None on Esc."""
    b = box or BoxChars.get()
    term = shutil.get_terminal_size((80, 24))
    term_width = max(40, term.columns)
    term_height = max(10, term.lines)
    overlay_width = max(40, min(60, width or 56, term_width - 4))
    overlay_height = 7
    overlay_top = max(1, (term_height - overlay_height) // 2 + 1)
    overlay_left = max(1, (term_width - overlay_width) // 2 + 1)
    inner_width = overlay_width - 2

    buffer: list[str] = list(default)
    cursor_pos = len(buffer)

    def _render(final: bool = False) -> None:
        badge = f" {title} "
        blen = visible_len(badge)
        rem = inner_width - 1 - blen
        if rem >= 1:
            top_line = f"{b.tl}{b.h}{c(badge, Colors.BOLD, GoldTheme.ACCENT)}{b.h * rem}{b.tr}"
        else:
            top_line = f"{b.tl}{b.h * inner_width}{b.tr}"

        hint = "Enter: Onayla | Esc: İptal"
        h_badge = f" {hint} "
        hlen = visible_len(h_badge)
        hrem = inner_width - 1 - hlen
        if hrem >= 1:
            bot_line = f"{b.bl}{b.h}{c(h_badge, Colors.DIM)}{b.h * hrem}{b.br}"
        else:
            bot_line = f"{b.bl}{b.h * inner_width}{b.br}"

        if mask:
            display_text = "•" * len(buffer)
        else:
            display_text = "".join(buffer)

        avail = inner_width - 2 - visible_len(prompt)
        if len(display_text) <= avail:
            view_text = display_text
            view_cursor = cursor_pos if not mask else len(display_text)
        else:
            vc = cursor_pos if not mask else len(display_text)
            start = max(0, vc - avail + 1)
            view_text = display_text[start:start + avail]
            view_cursor = vc - start

        pad = max(0, avail - visible_len(view_text))
        input_line = f"{b.v} {prompt}{view_text}{' ' * pad} {b.v}"

        empty_line = f"{b.v}{' ' * inner_width}{b.v}"
        lines = [top_line, empty_line, input_line, empty_line, bot_line]

        try:
            sys.stdout.write("\033[?25l")
            for offset, line in enumerate(lines[:overlay_height]):
                sys.stdout.write(f"\033[{overlay_top + offset};{overlay_left}H{line}\033[0m")
            if not final:
                cursor_col = overlay_left + 2 + visible_len(prompt) + view_cursor
                cursor_col = max(overlay_left + 2, min(cursor_col, overlay_left + overlay_width - 2))
                sys.stdout.write(f"\033[{overlay_top + 2};{cursor_col}H\033[?25h")
            sys.stdout.flush()
        except Exception:
            pass

    if restore_background is not None:
        try:
            restore_background()
        except Exception:
            pass
    else:
        try:
            sys.stdout.write("\033[s")
            sys.stdout.flush()
        except Exception:
            pass

    _render(final=False)

    def _next_key() -> KeyEvent | None:
        if key_reader is None:
            return read_key_event()
        if callable(key_reader):
            raw = key_reader()
        else:
            try:
                raw = next(key_reader)
            except StopIteration:
                return KeyEvent("enter")
        return _normalize_key_input(raw)

    def _finish() -> None:
        if restore_background is not None:
            try:
                restore_background()
            except Exception:
                pass
            return
        try:
            for offset in range(overlay_height):
                sys.stdout.write(
                    f"\033[{overlay_top + offset};{overlay_left}H"
                    f"{' ' * overlay_width}"
                )
            sys.stdout.write("\033[u\033[?25h")
            sys.stdout.flush()
        except Exception:
            pass

    while True:
        try:
            ev = _next_key()
        except (KeyboardInterrupt, EOFError):
            _finish()
            return None
        if ev is None:
            continue

        if ev.name == "char" and ev.char:
            buffer.insert(cursor_pos, ev.char)
            cursor_pos += 1
            _render(final=False)
        elif ev.name == "backspace":
            if cursor_pos > 0:
                buffer.pop(cursor_pos - 1)
                cursor_pos -= 1
                _render(final=False)
        elif ev.name == "left":
            cursor_pos = max(0, cursor_pos - 1)
            _render(final=False)
        elif ev.name == "right":
            cursor_pos = min(len(buffer), cursor_pos + 1)
            _render(final=False)
        elif ev.name == "enter":
            _finish()
            return "".join(buffer)
        elif ev.name in ("esc", "ctrl_c", "ctrl_d"):
            _finish()
            return None


def show_notice_centered(
    title: str,
    message: str,
    width: int | None = None,
    box: BoxChars | None = None,
    restore_background: Any = None,
    key_reader: Any = None,
) -> None:
    """Shows a centered, dismissible notice without scrolling the terminal."""
    b = box or BoxChars.get()
    term = shutil.get_terminal_size((80, 24))
    term_width = max(40, term.columns)
    term_height = max(10, term.lines)
    panel_width = max(40, min(72, width or 72, term_width - 4))
    inner_width = panel_width - 2
    content_width = max(10, inner_width - 4)

    content_lines: list[str] = []
    for paragraph in message.splitlines() or [""]:
        if not paragraph.strip():
            content_lines.append("")
            continue
        content_lines.extend(
            textwrap.wrap(
                paragraph,
                width=content_width,
                break_long_words=True,
                break_on_hyphens=False,
            ) or [""]
        )

    max_content_lines = max(1, term_height - 5)
    if len(content_lines) > max_content_lines:
        content_lines = content_lines[:max_content_lines]
        content_lines[-1] = truncate_visible(content_lines[-1], max(1, content_width - 1)) + "…"

    badge = f" {title} "
    top_rem = inner_width - 1 - visible_len(badge)
    border_color = GoldTheme.BORDER
    top = (
        f"{border_color}{b.tl}{b.h}{c(badge, Colors.BOLD, GoldTheme.ACCENT)}{border_color}{b.h * top_rem}{b.tr}{Colors.RESET}"
        if top_rem >= 1
        else f"{border_color}{b.tl}{b.h * inner_width}{b.tr}{Colors.RESET}"
    )
    body: list[str] = []
    for line in content_lines:
        line = truncate_visible(line, content_width)
        pad = max(0, inner_width - 4 - visible_len(line))
        body.append(f"{border_color}{b.v}{Colors.RESET}  {line}{' ' * pad}  {border_color}{b.v}{Colors.RESET}")
    footer_text = "Enter / Esc: Kapat"
    footer_badge = f" {footer_text} "
    footer_rem = inner_width - 1 - visible_len(footer_badge)
    bottom = (
        f"{border_color}{b.bl}{b.h}{c(footer_badge, Colors.DIM)}{border_color}{b.h * footer_rem}{b.br}{Colors.RESET}"
        if footer_rem >= 1
        else f"{border_color}{b.bl}{b.h * inner_width}{b.br}{Colors.RESET}"
    )
    lines = [top, *body, bottom]
    panel_height = len(lines)
    panel_top = max(1, (term_height - panel_height) // 2 + 1)
    panel_left = max(1, (term_width - panel_width) // 2 + 1)

    def _restore() -> None:
        if restore_background is not None:
            try:
                restore_background()
                return
            except Exception:
                pass
        try:
            for offset in range(panel_height):
                sys.stdout.write(
                    f"\033[{panel_top + offset};{panel_left}H"
                    f"{' ' * panel_width}"
                )
            sys.stdout.write("\033[u\033[?25h")
            sys.stdout.flush()
        except Exception:
            pass

    if restore_background is not None:
        try:
            restore_background()
        except Exception:
            pass
    else:
        try:
            sys.stdout.write("\033[s")
        except Exception:
            pass

    try:
        sys.stdout.write("\033[?25l")
        for offset, line in enumerate(lines):
            sys.stdout.write(f"\033[{panel_top + offset};{panel_left}H{line}\033[0m")
        sys.stdout.flush()
    except Exception:
        pass

    while True:
        if key_reader is None:
            ev = read_key_event()
        elif callable(key_reader):
            ev = _normalize_key_input(key_reader())
        else:
            try:
                ev = _normalize_key_input(next(key_reader))
            except StopIteration:
                break
        if ev is None or ev.name in ("enter", "esc", "ctrl_c", "ctrl_d"):
            break
    _restore()


def read_selection(
    title: str,
    options: list[tuple[str, str]],
    default_index: int = 0,
    width: int | None = None,
    box: BoxChars | None = None,
    key_reader: Any = None,
    max_visible: int | None = 10,
    centered: bool = False,
    restore_background: Any = None,
    searchable: bool = False,
    search_placeholder: str = "Ara",
    current: str = "",
) -> str | None:
    """Selects an option, optionally drawing a centered searchable overlay."""
    if not options:
        return None

    sel_idx = max(0, min(default_index, len(options) - 1))

    # Fallback if non-interactive / cannot use raw terminal
    if key_reader is None and not can_use_raw_terminal():
        return options[sel_idx][0]

    b = box or BoxChars.get()

    def get_next_key() -> KeyEvent:
        if key_reader is None:
            return read_key_event()
        if callable(key_reader):
            raw = key_reader()
        else:
            try:
                raw = next(key_reader)
            except StopIteration:
                return KeyEvent("enter")
        return _normalize_key_input(raw)

    current_idx = sel_idx
    selected_id = options[current_idx][0]
    filtered_options = list(options)
    query = ""

    def update_filter() -> None:
        nonlocal filtered_options, current_idx, selected_id
        if not query:
            filtered_options = list(options)
        else:
            tokens = query.casefold().split()
            ranked: list[tuple[tuple[int, int, int], int, tuple[str, str]]] = []
            has_custom = False
            custom_option: tuple[str, str] | None = None
            for original_idx, option in enumerate(options):
                if option[0] == "__custom__":
                    has_custom = True
                    custom_option = option
                    continue
                haystack = f"{option[0]} {option[1]}".casefold()
                fuzzy_count = 0
                gaps = 0
                first_position = len(haystack)
                matched = True
                for token in tokens:
                    position = haystack.find(token)
                    if position >= 0:
                        first_position = min(first_position, position)
                        continue
                    cursor = 0
                    token_start = -1
                    previous = -1
                    for char in token:
                        found = haystack.find(char, cursor)
                        if found < 0:
                            matched = False
                            break
                        if token_start < 0:
                            token_start = found
                        elif previous >= 0:
                            gaps += found - previous - 1
                        previous = found
                        cursor = found + 1
                    if not matched:
                        break
                    fuzzy_count += 1
                    first_position = min(first_position, token_start)
                if matched:
                    ranked.append(((fuzzy_count, gaps, first_position), original_idx, option))
            ranked.sort(key=lambda item: (item[0], item[1]))
            filtered_options = [item[2] for item in ranked]
            if has_custom and custom_option:
                custom_label = f"\u00d6zel model olarak '{query}' kullan..." if query else custom_option[1]
                filtered_options.append(("__custom__", custom_label))

        if filtered_options:
            current_idx = next(
                (idx for idx, item in enumerate(filtered_options) if item[0] == selected_id),
                0,
            )
            selected_id = filtered_options[current_idx][0]
        else:
            current_idx = 0

    last_rendered_lines = 0
    overlay_top = 1
    overlay_left = 1
    overlay_width = 0
    overlay_height = 0
    overlay_visible = 0

    if centered:
        term = shutil.get_terminal_size((80, 24))
        term_width = max(40, term.columns)
        term_height = max(10, term.lines)
        requested_width = width or min(72, term_width - 4)
        overlay_width = max(40, min(72, requested_width, term_width - 4))
        max_requested = max_visible if max_visible and max_visible > 0 else len(options)
        if searchable:
            overlay_visible = max(1, min(max_requested, term_height - 6))
            if len(options) > overlay_visible:
                overlay_visible = max(1, min(overlay_visible, term_height - 8))
            overlay_height = min(
                term_height - 2,
                4 + overlay_visible + (2 if len(options) > overlay_visible else 0),
            )
        else:
            overlay_visible = max(1, min(len(options), max_requested, term_height - 6))
            overlay_height = min(
                term_height - 2,
                2 + overlay_visible + (2 if len(options) > overlay_visible else 0),
            )
        overlay_top = max(1, (term_height - overlay_height) // 2 + 1)
        overlay_left = max(1, (term_width - overlay_width) // 2 + 1)
        if restore_background is not None:
            try:
                restore_background()
            except Exception:
                pass
        else:
            try:
                sys.stdout.write("\033[s")
                sys.stdout.flush()
            except Exception:
                pass

    def redraw(final: bool = False) -> None:
        nonlocal last_rendered_lines
        if centered:
            if final:
                if restore_background is not None:
                    try:
                        restore_background()
                    except Exception:
                        pass
                else:
                    try:
                        for offset in range(overlay_height):
                            sys.stdout.write(
                                f"\033[{overlay_top + offset};{overlay_left}H"
                                f"{' ' * overlay_width}"
                            )
                        sys.stdout.write("\033[u\033[?25h")
                        sys.stdout.flush()
                    except Exception:
                        pass
                return

            rendered = render_select_dialog(
                title=title,
                options=filtered_options,
                selected_index=current_idx,
                width=overlay_width,
                box=b,
                max_visible=overlay_visible,
                search_query=query if searchable else None,
                search_placeholder=search_placeholder,
                search_total_count=len(options) if searchable else None,
                fixed_height=searchable,
                empty_label="E\u015fle\u015fme yok \u2014 Enter ile \u00f6zel model girebilirsiniz" if searchable else None,
                current=current,
            )
            lines = rendered.splitlines()
            if len(lines) < overlay_height:
                lines.extend([" " * overlay_width] * (overlay_height - len(lines)))
            try:
                sys.stdout.write("\033[?25l")
                for offset, line in enumerate(lines[:overlay_height]):
                    sys.stdout.write(f"\033[{overlay_top + offset};{overlay_left}H{line}\033[0m")
                if searchable:
                    text_width = max(0, overlay_width - 4)
                    count_width = visible_len(f"{len(filtered_options)}/{len(options)}")
                    query_width = max(0, text_width - count_width - 1)
                    query_width = min(query_width, visible_len(f"{search_placeholder}: {query}"))
                    cursor_col = overlay_left + 2 + query_width
                    sys.stdout.write(f"\033[{overlay_top + 1};{cursor_col}H\033[?25h")
                else:
                    sys.stdout.write("\033[?25l")
                sys.stdout.flush()
            except Exception:
                pass
            return

        if final:
            try:
                if last_rendered_lines > 0:
                    sys.stdout.write(f"\033[{last_rendered_lines}F\033[J\033[?25h")
                else:
                    sys.stdout.write("\033[?25h")
                sys.stdout.flush()
            except Exception:
                pass
            return

        rendered = render_select_dialog(
            title=title,
            options=filtered_options,
            selected_index=current_idx,
            width=width,
            box=b,
            max_visible=max_visible,
            search_query=query if searchable else None,
            search_placeholder=search_placeholder,
            search_total_count=len(options) if searchable else None,
            fixed_height=searchable,
            empty_label="E\u015fle\u015fme yok \u2014 Enter ile \u00f6zel model girebilirsiniz" if searchable else None,
            current=current,
        )
        lines = rendered.splitlines()
        try:
            if last_rendered_lines > 0:
                sys.stdout.write(f"\033[{last_rendered_lines}F\033[J")
            sys.stdout.write(f"\033[?25l{rendered}\n")
            sys.stdout.flush()
            last_rendered_lines = len(lines)
        except Exception:
            pass

    redraw(final=False)

    while True:
        try:
            ev = get_next_key()
        except (KeyboardInterrupt, EOFError):
            redraw(final=True)
            return None

        if searchable and ev.name == "char" and ev.char and ev.char.isprintable():
            query += ev.char
            update_filter()
            redraw(final=False)
        elif searchable and ev.name == "backspace":
            query = query[:-1]
            update_filter()
            redraw(final=False)
        elif searchable and ev.name == "delete":
            query = ""
            update_filter()
            redraw(final=False)
        elif ev.name in ("up", "left") and filtered_options:
            current_idx = (current_idx - 1) % len(filtered_options)
            selected_id = filtered_options[current_idx][0]
            redraw(final=False)
        elif ev.name in ("down", "right") and filtered_options:
            current_idx = (current_idx + 1) % len(filtered_options)
            selected_id = filtered_options[current_idx][0]
            redraw(final=False)
        elif ev.name == "home" and filtered_options:
            current_idx = 0
            selected_id = filtered_options[current_idx][0]
            redraw(final=False)
        elif ev.name == "end" and filtered_options:
            current_idx = len(filtered_options) - 1
            selected_id = filtered_options[current_idx][0]
            redraw(final=False)
        elif ev.name == "enter":
            redraw(final=True)
            return filtered_options[current_idx][0] if filtered_options else None
        elif ev.name in ("esc", "ctrl_c", "ctrl_d"):
            redraw(final=True)
            return None


def prompt_select(
    title: str,
    options: list[tuple[str, str]],
    current: str = "",
    width: int | None = None,
    key_reader: Any = None,
    box: BoxChars | None = None,
    max_visible: int | None = 10,
    centered: bool = False,
    restore_background: Any = None,
    searchable: bool = False,
    search_placeholder: str = "Ara",
) -> str | None:
    """Convenience wrapper for read_selection that matches current value to default_index."""
    default_idx = 0
    if current:
        for idx, (opt_id, _) in enumerate(options):
            if opt_id == current:
                default_idx = idx
                break
    return read_selection(
        title=title,
        options=options,
        default_index=default_idx,
        width=width,
        box=box,
        key_reader=key_reader,
        max_visible=max_visible,
        centered=centered,
        restore_background=restore_background,
        searchable=searchable,
        search_placeholder=search_placeholder,
        current=current,
    )


class SlashPopupNavigator:
    """State manager for interactive slash command popup menu and keyboard navigation."""

    def __init__(
        self,
        registry: SlashRegistry | None = None,
        max_visible: int = 5,
        box: BoxChars | None = None,
    ) -> None:
        self.registry = registry or SlashRegistry()
        self.max_visible = max_visible
        self.box = box or BoxChars.get()
        self.query: str = ""
        self.selected_index: int = 0
        self.is_active: bool = False
        self.filtered_commands: list[SlashCommand] = list(self.registry.all_commands())

    @property
    def is_visible(self) -> bool:
        """Alias for is_active."""
        return self.is_active

    @property
    def count(self) -> int:
        """Returns the number of matching commands."""
        return len(self.filtered_commands)

    def open(self, query: str = "/") -> None:
        """Opens popup with the specified initial query."""
        self.is_active = True
        self.set_query(query)

    def close(self) -> None:
        """Closes the popup menu."""
        self.is_active = False

    def toggle(self, query: str = "/") -> None:
        """Toggles popup visibility."""
        if self.is_active:
            self.close()
        else:
            self.open(query)

    def set_query(self, query: str) -> None:
        """Updates query and filtered command list, adjusting selection index."""
        self.query = query
        self.filtered_commands = self.registry.filter_commands(query)
        if not self.filtered_commands:
            self.selected_index = 0
        elif self.selected_index >= len(self.filtered_commands):
            self.selected_index = max(0, len(self.filtered_commands) - 1)

    def move_up(self) -> None:
        """Moves selection up with cyclic wrap-around."""
        if not self.filtered_commands:
            self.selected_index = 0
            return
        count = len(self.filtered_commands)
        self.selected_index = (self.selected_index - 1) % count

    def move_down(self) -> None:
        """Moves selection down with cyclic wrap-around."""
        if not self.filtered_commands:
            self.selected_index = 0
            return
        count = len(self.filtered_commands)
        self.selected_index = (self.selected_index + 1) % count

    def get_selected(self) -> SlashCommand | None:
        """Returns the currently selected SlashCommand or None."""
        if not self.filtered_commands or not (0 <= self.selected_index < len(self.filtered_commands)):
            return None
        return self.filtered_commands[self.selected_index]

    def get_completion_text(self) -> str:
        """Returns the autocompleted text for the current selection.
        If the command expects arguments, appends a trailing space.
        """
        cmd = self.get_selected()
        if not cmd:
            return self.query
        if cmd.args_hint:
            return f"{cmd.name} "
        return cmd.name

    def render(
        self,
        width: int | None = None,
        box: BoxChars | None = None,
        card_pad: int | None = None,
        card_width: int | None = None,
        color: bool = True,
        theme: str | None = None,
        max_rows: int | None = None,
    ) -> str:
        """Renders the popup frame based on current state."""
        b = box or self.box
        return render_slash_popup(
            commands=self.filtered_commands,
            selected_index=self.selected_index,
            width=width,
            max_visible=self.max_visible,
            box=b,
            query=self.query,
            card_pad=card_pad,
            card_width=card_width,
            color=color,
            theme=theme,
            max_rows=max_rows,
        )


@dataclass
class KeyEvent:
    """Represents a normalized key or control event."""
    name: str  # 'char', 'up', 'down', 'left', 'right', 'tab', 'enter', 'esc', 'backspace', 'delete', 'home', 'end', 'ctrl_c', 'ctrl_d'
    char: str = ""


def can_use_raw_terminal() -> bool:
    """Returns True if the current process is connected to a genuine interactive TTY console."""
    try:
        if not getattr(sys.stdin, "isatty", lambda: False)():
            return False
        if not getattr(sys.stdout, "isatty", lambda: False)():
            return False
        if os.environ.get("TERM") == "dumb":
            return False
        if os.environ.get("AYASCODE_NO_TUI") in ("1", "true", "True"):
            return False
        if "unittest.mock" in sys.modules:
            mock_mod = sys.modules["unittest.mock"]
            mock_type = getattr(mock_mod, "Mock", None)
            if mock_type and isinstance(input, mock_type):
                return False
        if sys.platform == "win32":
            return msvcrt is not None and hasattr(msvcrt, "getwch")
        return termios is not None and tty is not None
    except Exception:
        return False


# DECSET 1000 (wheel/button reports) + 1006 (SGR extended encoding).
MOUSE_CAPTURE_ON = "\033[?1000h\033[?1006h"
MOUSE_CAPTURE_OFF = "\033[?1000l\033[?1006l"
# Lines moved per wheel notch; opencode exposes this as `scroll_speed`.
WHEEL_SCROLL_LINES = 3
# Windows consoles only emit mouse/VT key sequences while this mode bit is set.
_ENABLE_VIRTUAL_TERMINAL_INPUT = 0x0200
_windows_input_mode: int | None = None


def mouse_capture_enabled(environ: dict[str, str] | None = None) -> bool:
    """Mouse capture follows opencode's ``mouse`` option: on unless disabled.

    Set ``AYASCODE_DISABLE_MOUSE=1`` to keep the terminal's native text
    selection instead of wheel-to-scroll.
    """
    source = os.environ if environ is None else environ
    return str(source.get("AYASCODE_DISABLE_MOUSE", "")).strip().lower() not in (
        "1",
        "true",
        "yes",
        "on",
    )


def _set_windows_vt_input(enabled: bool) -> None:
    """Toggles ENABLE_VIRTUAL_TERMINAL_INPUT so mouse reports reach stdin."""
    global _windows_input_mode
    if sys.platform != "win32" or msvcrt is None:
        return
    try:
        import ctypes

        kernel32 = ctypes.windll.kernel32
        handle = kernel32.GetStdHandle(-10)  # STD_INPUT_HANDLE
        mode = ctypes.c_uint32()
        if not kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
            return
        if enabled:
            _windows_input_mode = mode.value
            new_mode = mode.value | _ENABLE_VIRTUAL_TERMINAL_INPUT
        else:
            new_mode = (
                _windows_input_mode
                if _windows_input_mode is not None
                else mode.value & ~_ENABLE_VIRTUAL_TERMINAL_INPUT
            )
            _windows_input_mode = None
        if new_mode != mode.value:
            kernel32.SetConsoleMode(handle, new_mode)
    except Exception:
        pass


_mouse_capture_active = False


def enable_mouse_capture(stream: Any = None) -> None:
    """Enables wheel reporting for the duration of an input loop."""
    global _mouse_capture_active
    if not mouse_capture_enabled() or not can_use_raw_terminal():
        return
    _set_windows_vt_input(True)
    _mouse_capture_active = True
    s = stream or sys.stdout
    try:
        s.write(MOUSE_CAPTURE_ON)
        s.flush()
    except Exception:
        pass


def disable_mouse_capture(stream: Any = None) -> None:
    """Restores the terminal's native selection/copy behaviour."""
    global _mouse_capture_active
    if not _mouse_capture_active:
        return
    _restore_mouse_on_exit(stream)


def _restore_mouse_on_exit(stream: Any = None) -> None:
    """Best-effort release of mouse tracking, also reachable from the atexit hook."""
    global _mouse_capture_active
    _mouse_capture_active = False
    _set_windows_vt_input(False)
    s = stream or sys.stdout
    try:
        s.write(MOUSE_CAPTURE_OFF)
        s.flush()
    except Exception:
        pass


def _mouse_event_for_button(button: int) -> KeyEvent:
    """Maps a decoded mouse button code to a scroll event or a plain mouse event."""
    if button & 64:
        return KeyEvent("scroll_up" if (button & 1) == 0 else "scroll_down")
    return KeyEvent("mouse")


def parse_sgr_mouse(sequence: str) -> KeyEvent | None:
    """Decodes an SGR mouse report (``CSI < btn ; x ; y M``); None when malformed."""
    match = re.fullmatch(r"\x1b\[<(\d+);(\d+);(\d+)[Mm]", sequence)
    if not match:
        return None
    return _mouse_event_for_button(int(match.group(1)))


def parse_x10_mouse(payload: str) -> KeyEvent | None:
    """Decodes a legacy X10 mouse report (three bytes following ``CSI M``)."""
    if len(payload) != 3:
        return None
    return _mouse_event_for_button(ord(payload[0]) - 32)


_CSI_FINAL_MIN, _CSI_FINAL_MAX = "\x40", "\x7e"


def _drain_csi_tail(read_char: Any, limit: int = 24) -> str:
    """Collects the remaining bytes of a CSI sequence, stopping at its final byte."""
    tail = ""
    while len(tail) < limit:
        if msvcrt is not None and hasattr(msvcrt, "kbhit") and not msvcrt.kbhit():
            break
        tail += read_char()
        if _CSI_FINAL_MIN <= tail[-1] <= _CSI_FINAL_MAX:
            break
    return tail


def _read_posix_csi_tail(limit: int = 24) -> str:
    """Reads the rest of a CSI sequence from a POSIX tty (bounded, non-blocking)."""
    import select

    tail = ""
    while len(tail) < limit:
        ready, _, _ = select.select([sys.stdin], [], [], 0.05)
        if not ready:
            break
        tail += sys.stdin.read(1)
        if _CSI_FINAL_MIN <= tail[-1] <= _CSI_FINAL_MAX:
            break
    return tail


_VT_SIMPLE_SEQUENCES = {
    "\x1b[A": "up",
    "\x1b[B": "down",
    "\x1b[C": "right",
    "\x1b[D": "left",
    "\x1b[H": "home",
    "\x1b[F": "end",
    "\x1b[3~": "delete",
    "\x1b[5~": "page_up",
    "\x1b[6~": "page_down",
}


def parse_vt_sequence(sequence: str) -> KeyEvent | None:
    """Decodes the VT sequences this TUI understands; None for anything unknown."""
    if sequence.startswith("\x1b[<"):
        return parse_sgr_mouse(sequence)
    if sequence.startswith("\x1b[M"):
        return parse_x10_mouse(sequence[3:])
    name = _VT_SIMPLE_SEQUENCES.get(sequence)
    return KeyEvent(name) if name else None


def _key_from_char(ch: str) -> KeyEvent:
    """Maps a decoded character to its control/char KeyEvent (shared by both paths)."""
    if ch in ("\r", "\n"):
        return KeyEvent("enter")
    if ch == "\t":
        return KeyEvent("tab")
    if ch in ("\x08", "\x7f"):
        return KeyEvent("backspace")
    if ch == "\x03":
        return KeyEvent("ctrl_c")
    if ch in ("\x04", "\x1a"):
        return KeyEvent("ctrl_d")
    if ch == "\x10":
        return KeyEvent("ctrl_p")
    if ch == "\x15":
        return KeyEvent("ctrl_u")
    if ch == "\x1b":
        return KeyEvent("esc")
    return KeyEvent("char", ch)


def _key_from_windows_scancode(ch: str) -> KeyEvent:
    """Maps the second byte of a ``\\x00``/``\\xe0`` Windows console key pair."""
    mapping = {
        "H": "up",
        "P": "down",
        "K": "left",
        "M": "right",
        "S": "delete",
        "G": "home",
        "O": "end",
        "I": "page_up",
        "Q": "page_down",
    }
    name = mapping.get(ch)
    return KeyEvent(name) if name else KeyEvent("special", ch)


def _read_windows_escape_sequence() -> KeyEvent:
    """Reads the tail of a sequence that started with ESC on the Windows console.

    Windows Terminal delivers arrows and mouse reports as VT sequences while the
    classic console sends ``\\x00``/``\\xe0`` pairs; both are accepted so wheel
    scrolling works in either host.
    """
    if msvcrt is None or not getattr(msvcrt, "kbhit", None):
        return KeyEvent("esc")
    try:
        if not msvcrt.kbhit():
            return KeyEvent("esc")
        nxt = msvcrt.getwch()
    except Exception:
        return KeyEvent("esc")
    if nxt == "[":
        tail = _drain_csi_tail(msvcrt.getwch)
        if tail == "M":
            tail += "".join(msvcrt.getwch() for _ in range(3))
        parsed = parse_vt_sequence("\x1b[" + tail)
        return parsed if parsed is not None else KeyEvent("esc")
    if nxt == "O":
        other = msvcrt.getwch() if (hasattr(msvcrt, "kbhit") and msvcrt.kbhit()) else ""
        return _key_from_windows_scancode(other)
    # ESC followed by a real keystroke: honour the keystroke instead of dropping it.
    return _key_from_char(nxt)


def read_key_event(timeout: float | None = None) -> KeyEvent | None:
    """Reads a single key event from console in a cross-platform stdlib manner.
    When timeout is provided, returns None if no key event occurred within timeout seconds.
    """
    if msvcrt is not None and hasattr(msvcrt, "getwch"):
        if timeout is not None:
            start_t = time.monotonic()
            while hasattr(msvcrt, "kbhit") and not msvcrt.kbhit():
                if time.monotonic() - start_t >= timeout:
                    return None
                time.sleep(0.01)
        ch = msvcrt.getwch()
        if ch in ("\x00", "\xe0"):
            return _key_from_windows_scancode(msvcrt.getwch())
        if ch == "\x1b":
            return _read_windows_escape_sequence()
        return _key_from_char(ch)
    elif termios is not None and tty is not None:
        fd = sys.stdin.fileno()
        old_settings = termios.tcgetattr(fd)
        try:
            tty.setraw(fd)
            if timeout is not None:
                import select
                r, _, _ = select.select([sys.stdin], [], [], timeout)
                if not r:
                    return None
            ch = sys.stdin.read(1)
            if ch == "\x1b":
                import select
                r, _, _ = select.select([sys.stdin], [], [], 0.05)
                if r:
                    ch2 = sys.stdin.read(1)
                    if ch2 == "[":
                        ch3 = sys.stdin.read(1)
                        if ch3 == "M":
                            return parse_x10_mouse(sys.stdin.read(3)) or KeyEvent("mouse")
                        if ch3 == "<":
                            sequence = "\x1b[<" + _read_posix_csi_tail()
                            return parse_sgr_mouse(sequence) or KeyEvent("mouse")
                        if ch3 == "A":
                            return KeyEvent("up")
                        elif ch3 == "B":
                            return KeyEvent("down")
                        elif ch3 == "C":
                            return KeyEvent("right")
                        elif ch3 == "D":
                            return KeyEvent("left")
                        elif ch3 == "3":
                            sys.stdin.read(1)  # ~
                            return KeyEvent("delete")
                        elif ch3 == "H":
                            return KeyEvent("home")
                        elif ch3 == "F":
                            return KeyEvent("end")
                        elif ch3 == "5":
                            sys.stdin.read(1)  # ~
                            return KeyEvent("page_up")
                        elif ch3 == "6":
                            sys.stdin.read(1)  # ~
                            return KeyEvent("page_down")
                return KeyEvent("esc")
            return _key_from_char(ch)
        finally:
            termios.tcsetattr(fd, termios.TCSADRAIN, old_settings)
    else:
        line = sys.stdin.readline()
        if not line:
            return KeyEvent("ctrl_d")
        return KeyEvent("enter", line.rstrip("\r\n"))


def _normalize_key_input(ev: Any) -> KeyEvent:
    """Normalizes key event from strings or KeyEvent objects."""
    if isinstance(ev, KeyEvent):
        return ev
    if isinstance(ev, str):
        if ev == "\x10":
            return KeyEvent("ctrl_p")
        control_names = {
            "up", "down", "left", "right", "tab", "enter",
            "esc", "backspace", "delete", "home", "end",
            "ctrl_c", "ctrl_d", "ctrl_p", "ctrl_u", "resize",
            "page_up", "page_down", "scroll_up", "scroll_down", "mouse",
        }
        if ev.lower() in control_names:
            return KeyEvent(ev.lower())
        if len(ev) == 1:
            return KeyEvent("char", ev)
        return KeyEvent("char", ev)
    return KeyEvent("enter")


class HistoryManager:
    """Manages persistent and in-memory REPL command history.
    Provides deduplication, capacity clamping, and resilient file storage.
    """

    def __init__(
        self,
        history_file: str | pathlib.Path | None = None,
        max_entries: int = 500,
    ) -> None:
        if history_file is None:
            self.history_file = pathlib.Path.home() / ".ayascode" / "history"
        else:
            self.history_file = pathlib.Path(history_file)
        self.max_entries = max(1, max_entries)
        self._entries: list[str] = []

    def load(self) -> list[str]:
        """Loads command history from file safely, falling back to empty list on error."""
        try:
            if self.history_file.is_file():
                with open(self.history_file, "r", encoding="utf-8", errors="ignore") as f:
                    lines = [line.rstrip("\r\n") for line in f]
                    cleaned = [l for l in lines if l.strip()]
                    self._entries = cleaned[-self.max_entries:]
                    return list(self._entries)
        except Exception:
            pass
        self._entries = []
        return []

    def append(self, entry: str) -> None:
        """Appends a non-empty command to history with deduplication and file persistence."""
        clean = entry.strip()
        if not clean:
            return
        if self._entries and self._entries[-1] == clean:
            return
        self._entries.append(clean)
        if len(self._entries) > self.max_entries:
            self._entries = self._entries[-self.max_entries:]
        try:
            self.history_file.parent.mkdir(parents=True, exist_ok=True)
            with open(self.history_file, "w", encoding="utf-8", errors="ignore") as f:
                for line in self._entries:
                    f.write(f"{line}\n")
        except Exception:
            pass

    def entries(self) -> list[str]:
        """Returns copy of in-memory history entries."""
        return list(self._entries)

    def clear(self) -> None:
        """Clears in-memory and on-disk history."""
        self._entries = []
        try:
            if self.history_file.is_file():
                self.history_file.unlink()
        except Exception:
            pass


def load_history(history_file: str | pathlib.Path | None = None, max_entries: int = 500) -> list[str]:
    """Loads command history from persistent storage."""
    mgr = HistoryManager(history_file=history_file, max_entries=max_entries)
    return mgr.load()


def save_history_entry(entry: str, history_file: str | pathlib.Path | None = None, max_entries: int = 500) -> None:
    """Appends an entry to persistent history."""
    mgr = HistoryManager(history_file=history_file, max_entries=max_entries)
    mgr.load()
    mgr.append(entry)


def read_line_with_slash_popup(
    prompt: str = "> ",
    registry: SlashRegistry | None = None,
    width: int | None = None,
    box: BoxChars | None = None,
    key_reader: Any = None,
    max_visible: int = 5,
    title: str = "Giriş",
    history: list[str] | None = None,
    splash: bool = False,
    config: Any = None,
    cwd: str | None = None,
) -> str:
    """Reads a line of input with real-time slash popup filtering, dynamic resize, and keyboard navigation."""
    b = box or BoxChars.get()
    theme_name = normalize_theme_name(
        getattr(config, "theme", "gold"),
        default="gold",
    )
    initial_size = shutil.get_terminal_size((80, 24))
    last_cols = width or initial_size.columns
    last_lines = initial_size.lines
    cols = max(30, last_cols)

    def compute_box_borders(w: int) -> tuple[str, str, int, int]:
        c_width = compute_responsive_card_width(w)
        c_pad = max(1, (w - c_width) // 2)
        c_sp = " " * c_pad
        in_w = c_width - 2
        if not splash:
            if title:
                badge = f" {title} "
                blen = visible_len(badge)
                rem = in_w - 1 - blen
                if rem >= 1:
                    t = f"{c_sp}{b.tl}{b.h}{badge}{b.h * rem}{b.tr}"
                else:
                    t = f"{c_sp}{b.tl}{b.h * in_w}{b.tr}"
            else:
                t = f"{c_sp}{b.tl}{b.h * in_w}{b.tr}"
            bt = f"{c_sp}{b.bl}{b.h * in_w}{b.br}"
            return t, bt, c_width, c_pad
        return "", "", c_width, c_pad

    top, bot, cw, card_pad = compute_box_borders(cols)
    sp = " " * card_pad
    inner_width = cw - 4
    nav = SlashPopupNavigator(
        registry=registry,
        max_visible=max_visible,
        box=b,
    )

    sigwinch_fired = [False]
    def _sigwinch_handler(signum: Any, frame: Any) -> None:
        sigwinch_fired[0] = True

    old_winch = None
    if hasattr(signal, "SIGWINCH"):
        try:
            old_winch = signal.signal(signal.SIGWINCH, _sigwinch_handler)
        except Exception:
            pass

    def get_next_key() -> KeyEvent:
        if key_reader is None:
            ev = read_key_event(timeout=0.05)
            if ev is None:
                return KeyEvent("poll_tick")
            return ev
        if callable(key_reader):
            raw = key_reader()
        else:
            try:
                raw = next(key_reader)
            except StopIteration:
                return KeyEvent("enter")
        return _normalize_key_input(raw)

    buffer: list[str] = []
    cursor_pos: int = 0
    last_printed_lines = 0
    cursor_at_input_line = False
    hist: list[str] = list(history or [])
    hist_pos: int = len(hist)
    draft_text: str = ""

    def handle_resize_if_needed() -> bool:
        nonlocal last_cols, last_lines, cols, inner_width, top, bot, cw, card_pad, sp, last_printed_lines, cursor_at_input_line
        if width is not None:
            return False
        curr_size = shutil.get_terminal_size((80, 24))
        if sigwinch_fired[0] or (curr_size.columns, curr_size.lines) != (last_cols, last_lines):
            sigwinch_fired[0] = False
            last_cols = curr_size.columns
            last_lines = curr_size.lines
            cols = max(30, last_cols)
            top, bot, cw, card_pad = compute_box_borders(cols)
            sp = " " * card_pad
            inner_width = cw - 4
            last_printed_lines = 0
            cursor_at_input_line = False
            try:
                sys.stdout.write("\033[2J\033[H")
                sys.stdout.flush()
            except Exception:
                pass
            return True
        return False

    if not splash:
        try:
            sys.stdout.write(f"{top}\n")
            sys.stdout.flush()
        except Exception:
            pass

    def redraw(final: bool = False) -> None:
        nonlocal last_printed_lines, cursor_at_input_line
        curr_text = "".join(buffer)

        if splash:
            lines_count = last_lines if width is None else shutil.get_terminal_size((80, 24)).lines
            lines_count = max(18, lines_count)
            splash_full = render_opencode_splash(
                config=config,
                width=cols,
                height=lines_count,
                cwd=cwd,
                input_text=curr_text,
                theme=theme_name,
                hide_shortcuts=nav.is_active,
            )
            in_row, in_col = calculate_splash_cursor_coords(
                cols,
                lines_count,
                solid=False,
                theme=theme_name,
            )
            cursor_target_col = min(card_pad + cw - 2, in_col + cursor_pos)

            try:
                clean_lines = [
                    f"\033[2K\033[1G{line}\033[K"
                    for line in splash_full.splitlines()
                ]
                clean_splash = "\r\n".join(clean_lines)
                sys.stdout.write(f"\033[H{clean_splash}\033[J")
                if not final:
                    if nav.is_active:
                        popup_lines = nav.render(
                            width=cols,
                            box=b,
                            card_pad=card_pad,
                            card_width=cw,
                            theme=theme_name,
                        ).splitlines()
                        popup_height = len(popup_lines)
                        max_popup_row = max(1, lines_count - popup_height + 1)
                        popup_row = min(max_popup_row, max(1, in_row + 3))
                        for offset, popup_line in enumerate(popup_lines):
                            sys.stdout.write(
                                f"\033[{popup_row + offset};1H\033[2K"
                                f"{popup_line}\033[K"
                            )
                    sys.stdout.write(f"\033[{in_row};{cursor_target_col}H\033[?25h")
                    sys.stdout.flush()
                else:
                    sys.stdout.write("\r\n")
                    sys.stdout.flush()
            except Exception:
                pass
            return

        # Calculate visible window if text exceeds box width
        avail_text_width = max(10, cw - 4 - visible_len(prompt))
        if len(curr_text) <= avail_text_width:
            view_text = curr_text
            view_cursor = cursor_pos
        else:
            if cursor_pos <= avail_text_width - 1:
                view_text = curr_text[:avail_text_width]
                view_cursor = cursor_pos
            else:
                start = cursor_pos - avail_text_width + 1
                view_text = curr_text[start : start + avail_text_width]
                view_cursor = avail_text_width - 1

        pad = max(0, avail_text_width - visible_len(view_text))
        line_content = f"{sp}{b.v} {prompt}{view_text}{' ' * pad} {b.v}"

        lines = [line_content, bot]
        if not final and nav.is_active:
            popup_lines = nav.render(width=cols, box=b, card_pad=card_pad, card_width=cw).splitlines()
            lines.extend(popup_lines)

        output = "\n".join(lines)
        cursor_col = card_pad + 3 + visible_len(prompt) + view_cursor
        cursor_col = max(card_pad + 3, min(cursor_col, card_pad + cw - 2))

        try:
            if cursor_at_input_line:
                sys.stdout.write("\r\033[J")
            elif last_printed_lines > 0:
                sys.stdout.write(f"\033[{last_printed_lines}F\033[J")
            sys.stdout.write(f"{output}\n")
            if not final:
                lines_up = len(lines)
                sys.stdout.write(f"\033[{lines_up}A\033[{cursor_col}G\033[?25h")
                sys.stdout.flush()
                cursor_at_input_line = True
            else:
                sys.stdout.flush()
                cursor_at_input_line = False
            last_printed_lines = len(lines)
        except Exception:
            pass

    redraw(final=False)

    try:
        while True:
            if handle_resize_if_needed():
                redraw(final=False)

            try:
                ev = get_next_key()
            except (KeyboardInterrupt, EOFError):
                try:
                    redraw(final=True)
                except Exception:
                    pass
                raise

            if ev.name == "poll_tick":
                continue

            if ev.name == "resize":
                curr_size = shutil.get_terminal_size((80, 24))
                last_cols = curr_size.columns
                last_lines = curr_size.lines
                cols = max(30, last_cols)
                top, bot, cw, card_pad = compute_box_borders(cols)
                sp = " " * card_pad
                inner_width = cw - 4
                last_printed_lines = 0
                cursor_at_input_line = False
                try:
                    sys.stdout.write("\033[2J\033[H")
                    sys.stdout.flush()
                except Exception:
                    pass
                redraw(final=False)
                continue

            elif ev.name == "ctrl_c":
                try:
                    redraw(final=True)
                except Exception:
                    pass
                raise KeyboardInterrupt()

            elif ev.name == "ctrl_d":
                if not buffer:
                    try:
                        redraw(final=True)
                    except Exception:
                        pass
                    raise EOFError()
                continue

            elif ev.name == "ctrl_p":
                if nav.is_active:
                    nav.close()
                    redraw(final=False)
                else:
                    curr_text = "".join(buffer)
                    if not curr_text.startswith("/"):
                        buffer = ["/"]
                        cursor_pos = 1
                        nav.open("/")
                    else:
                        nav.open(curr_text)
                    redraw(final=False)

            elif ev.name == "char":
                buffer.insert(cursor_pos, ev.char)
                cursor_pos += len(ev.char)
                curr_text = "".join(buffer)
                if curr_text.startswith("/") and (" " not in curr_text):
                    if not nav.is_active:
                        nav.open(curr_text)
                    else:
                        nav.set_query(curr_text)
                else:
                    if nav.is_active:
                        nav.close()
                redraw(final=False)

            elif ev.name == "backspace":
                if cursor_pos > 0:
                    buffer.pop(cursor_pos - 1)
                    cursor_pos -= 1
                    curr_text = "".join(buffer)
                    if curr_text.startswith("/") and (" " not in curr_text):
                        if not nav.is_active:
                            nav.open(curr_text)
                        else:
                            nav.set_query(curr_text)
                    else:
                        if nav.is_active:
                            nav.close()
                    redraw(final=False)

            elif ev.name == "delete":
                if cursor_pos < len(buffer):
                    buffer.pop(cursor_pos)
                    curr_text = "".join(buffer)
                    if curr_text.startswith("/") and (" " not in curr_text):
                        if not nav.is_active:
                            nav.open(curr_text)
                        else:
                            nav.set_query(curr_text)
                    else:
                        if nav.is_active:
                            nav.close()
                    redraw(final=False)

            elif ev.name == "left":
                cursor_pos = max(0, cursor_pos - 1)
                redraw(final=False)

            elif ev.name == "right":
                cursor_pos = min(len(buffer), cursor_pos + 1)
                redraw(final=False)

            elif ev.name == "home":
                cursor_pos = 0
                redraw(final=False)

            elif ev.name == "end":
                cursor_pos = len(buffer)
                redraw(final=False)

            elif ev.name == "up":
                if nav.is_active:
                    nav.move_up()
                    redraw(final=False)
                elif hist:
                    if hist_pos == len(hist):
                        draft_text = "".join(buffer)
                    if hist_pos > 0:
                        hist_pos -= 1
                        buffer = list(hist[hist_pos])
                        cursor_pos = len(buffer)
                        redraw(final=False)

            elif ev.name == "down":
                if nav.is_active:
                    nav.move_down()
                    redraw(final=False)
                elif hist and hist_pos < len(hist):
                    hist_pos += 1
                    if hist_pos == len(hist):
                        buffer = list(draft_text)
                    else:
                        buffer = list(hist[hist_pos])
                    cursor_pos = len(buffer)
                    redraw(final=False)

            elif ev.name == "esc":
                buffer.clear()
                cursor_pos = 0
                nav.close()
                nav.selected_index = 0
                nav.set_query("/")
                redraw(final=False)

            elif ev.name == "tab":
                if nav.is_active:
                    compl = nav.get_completion_text()
                    buffer = list(compl)
                    cursor_pos = len(buffer)
                    if " " in compl:
                        nav.close()
                    else:
                        nav.set_query(compl)
                    redraw(final=False)
                elif not buffer:
                    # Tab toggles between build and plan modes when input buffer is empty (AC-V6-4)
                    if config is not None and hasattr(config, "mode"):
                        curr_m = str(getattr(config, "mode", "build")).lower()
                        new_m = "plan" if curr_m == "build" else "build"
                        config.mode = new_m
                        redraw(final=False)

            elif ev.name == "enter":
                if nav.is_active:
                    cmd = nav.get_selected()
                    if cmd:
                        if cmd.args_hint:
                            compl = f"{cmd.name} "
                            buffer = list(compl)
                            cursor_pos = len(buffer)
                            nav.close()
                            redraw(final=False)
                            continue
                        else:
                            nav.close()
                            buffer = list(cmd.name)
                            redraw(final=True)
                            return cmd.name
                nav.close()
                redraw(final=True)
                return "".join(buffer)
    finally:
        if old_winch is not None and hasattr(signal, "SIGWINCH"):
            try:
                signal.signal(signal.SIGWINCH, old_winch)
            except Exception:
                pass


def read_line_with_viewport(
    viewport: ChatViewport,
    prompt: str = "> ",
    registry: SlashRegistry | None = None,
    history: list[str] | None = None,
    config: Any = None,
) -> str:
    """Reads a line of input positioned at the ChatViewport's input area.

    The slash palette floats *above* the input card (opencode parity) and is
    erased again when it closes.  Terminal resize is detected on every poll and
    repaints the whole frame, preserving the typed buffer and cursor.
    """
    b = BoxChars.get()
    popup_drawn = {"rows": 0, "top": 0}
    size_state = {"key": (0, 0)}

    def geometry() -> tuple[int, int, int, int]:
        cols, _ = viewport._term_size()
        cw = compute_responsive_card_width(cols)
        card_pad = max(1, (cols - cw) // 2)
        return cols, cw, card_pad, cw - 2

    viewport.render()
    size_state["key"] = viewport._term_size()

    nav = SlashPopupNavigator(registry=registry, max_visible=5, box=b)
    buffer: list[str] = []
    cursor_pos: int = 0
    hist_list: list[str] = list(history or [])
    hist_pos: int = len(hist_list)
    draft_text: str = ""

    def redraw_vp() -> None:
        cols, cw, card_pad, in_w = geometry()
        row, col = viewport.get_cursor_pos()
        curr_text = "".join(buffer)
        avail = max(10, in_w - 2 - visible_len(prompt))
        if len(curr_text) <= avail:
            view_text, view_cursor = curr_text, cursor_pos
        elif cursor_pos <= avail - 1:
            view_text, view_cursor = curr_text[:avail], cursor_pos
        else:
            start = cursor_pos - avail + 1
            view_text = curr_text[start:start + avail]
            view_cursor = avail - 1

        pad = max(0, avail - visible_len(view_text))
        pal = viewport.palette
        v_border = f"{pal.ACCENT}{b.v}{Colors.RESET}"
        input_line = f"{v_border} {prompt}{view_text}{' ' * pad} {v_border}"
        ccol = col + visible_len(prompt) + view_cursor
        ccol = max(col, min(ccol, card_pad + cw - 2))

        # The palette lives in the message area (rows 1..H-6) directly above the
        # input card (top edge at H-4).
        popup_lines: list[str] = []
        if nav.is_active:
            room = max(2, row - 3)
            popup_lines = nav.render(
                width=cols, box=b, card_pad=card_pad, card_width=cw, max_rows=room
            ).splitlines()[:room]
        # Erase the union of the previous and the new palette footprint so a
        # closed palette never leaves stale rows behind (and never paints below
        # the input card).
        new_top = max(1, row - 2 - len(popup_lines)) if popup_lines else 0
        first_row = min([r for r in (new_top, popup_drawn["top"]) if r] or [0])
        span = max(len(popup_lines), popup_drawn["rows"])

        try:
            sys.stdout.write(f"\033[{row};{card_pad + 1}H\033[2K{input_line}")
            for off in range(span if first_row else 0):
                target = first_row + off
                if target < 1 or target > row - 2:
                    continue
                content = popup_lines[off] if off < len(popup_lines) else ""
                sys.stdout.write(f"\033[{target};1H\033[2K{content}\033[K")
            popup_drawn["rows"] = len(popup_lines)
            popup_drawn["top"] = new_top
            sys.stdout.write(f"\033[{row};{ccol}H\033[?25h")
            sys.stdout.flush()
        except Exception:
            pass

    redraw_vp()
    enable_mouse_capture()

    def scroll_steps(direction: int) -> None:
        """Scrolls the transcript (or walks the open palette) by wheel steps."""
        if nav.is_active:
            nav.move_up() if direction > 0 else nav.move_down()
            redraw_vp()
            return
        viewport.scroll_by(direction * WHEEL_SCROLL_LINES)
        redraw_vp()

    try:
        while True:
            current = viewport._term_size()
            if current != size_state["key"]:
                size_state["key"] = current
                popup_drawn["rows"] = 0
                sys.stdout.write("\033[2J\033[H")
                viewport.render()
                redraw_vp()

            ev = read_key_event(timeout=0.05)
            if ev is None:
                continue

            if ev.name == "ctrl_c":
                raise KeyboardInterrupt()
            if ev.name == "ctrl_d":
                if not buffer:
                    raise EOFError()
                if not nav.is_active:
                    scroll_steps(-1)
                continue
            if ev.name in ("scroll_up", "scroll_down"):
                scroll_steps(1 if ev.name == "scroll_up" else -1)
                continue
            if ev.name == "ctrl_u":
                if not nav.is_active:
                    viewport.scroll_up()
                    redraw_vp()
                continue
            if ev.name == "mouse":
                # Clicks and drags are consumed so their escape bytes never leak
                # into the prompt buffer.
                continue
            if ev.name == "ctrl_p":
                if nav.is_active:
                    nav.close()
                    viewport.render()
                    popup_drawn["rows"] = 0
                    popup_drawn["top"] = 0
                else:
                    curr_text = "".join(buffer)
                    if not curr_text.startswith("/"):
                        buffer = ["/"]
                        cursor_pos = 1
                        nav.open("/")
                    else:
                        nav.open(curr_text)
                redraw_vp()
                continue
            if ev.name == "page_up":
                viewport.scroll_up()
                viewport.render()
                redraw_vp()
                continue
            if ev.name == "page_down":
                viewport.scroll_down()
                viewport.render()
                redraw_vp()
                continue
            if ev.name == "char":
                buffer.insert(cursor_pos, ev.char)
                cursor_pos += 1
                curr_text = "".join(buffer)
                if curr_text.startswith("/") and " " not in curr_text:
                    if not nav.is_active:
                        nav.open(curr_text)
                    else:
                        nav.set_query(curr_text)
                elif nav.is_active:
                    nav.close()
                    viewport.render()
                    popup_drawn["rows"] = 0
                    popup_drawn["top"] = 0
                redraw_vp()
                continue
            if ev.name == "backspace":
                if cursor_pos > 0:
                    buffer.pop(cursor_pos - 1)
                    cursor_pos -= 1
                    curr_text = "".join(buffer)
                    if curr_text.startswith("/") and " " not in curr_text:
                        nav.set_query(curr_text) if nav.is_active else nav.open(curr_text)
                    elif nav.is_active:
                        nav.close()
                        viewport.render()
                        popup_drawn["rows"] = 0
                        popup_drawn["top"] = 0
                    redraw_vp()
                continue
            if ev.name == "delete":
                if cursor_pos < len(buffer):
                    buffer.pop(cursor_pos)
                    curr_text = "".join(buffer)
                    if curr_text.startswith("/") and " " not in curr_text:
                        nav.set_query(curr_text) if nav.is_active else nav.open(curr_text)
                    elif nav.is_active:
                        nav.close()
                        viewport.render()
                        popup_drawn["rows"] = 0
                        popup_drawn["top"] = 0
                    redraw_vp()
                continue
            if ev.name == "left":
                cursor_pos = max(0, cursor_pos - 1)
                redraw_vp()
                continue
            if ev.name == "right":
                cursor_pos = min(len(buffer), cursor_pos + 1)
                redraw_vp()
                continue
            if ev.name == "home":
                cursor_pos = 0
                redraw_vp()
                continue
            if ev.name == "end":
                cursor_pos = len(buffer)
                redraw_vp()
                continue
            if ev.name == "up":
                if nav.is_active:
                    nav.move_up()
                    redraw_vp()
                elif hist_list:
                    if hist_pos == len(hist_list):
                        draft_text = "".join(buffer)
                    if hist_pos > 0:
                        hist_pos -= 1
                        buffer = list(hist_list[hist_pos])
                        cursor_pos = len(buffer)
                        redraw_vp()
                elif not buffer:
                    # No history yet: the arrows walk the transcript instead.
                    scroll_steps(1)
                continue
            if ev.name == "down":
                if nav.is_active:
                    nav.move_down()
                    redraw_vp()
                elif hist_list:
                    if hist_pos < len(hist_list) - 1:
                        hist_pos += 1
                        buffer = list(hist_list[hist_pos])
                        cursor_pos = len(buffer)
                    elif hist_pos == len(hist_list) - 1:
                        hist_pos = len(hist_list)
                        buffer = list(draft_text)
                        cursor_pos = len(buffer)
                    redraw_vp()
                elif not buffer and viewport.scroll_offset > 0:
                    scroll_steps(-1)
                continue
            if ev.name == "esc":
                if nav.is_active or buffer:
                    buffer.clear()
                    cursor_pos = 0
                    nav.close()
                    viewport.render()
                    popup_drawn["rows"] = 0
                    popup_drawn["top"] = 0
                    redraw_vp()
                continue
            if ev.name == "tab":
                if nav.is_active:
                    compl = nav.get_completion_text()
                    buffer = list(compl)
                    cursor_pos = len(buffer)
                    if " " in compl:
                        nav.close()
                        viewport.render()
                        popup_drawn["rows"] = 0
                        popup_drawn["top"] = 0
                    else:
                        nav.set_query(compl)
                    redraw_vp()
                elif not buffer and config is not None and hasattr(config, "mode"):
                    curr_m = str(getattr(config, "mode", "build")).lower()
                    config.mode = "plan" if curr_m == "build" else "build"
                    cols, height = viewport._term_size()
                    viewport._render_bottom(cols, height)
                    redraw_vp()
                continue
            if ev.name == "enter":
                if nav.is_active:
                    cmd = nav.get_selected()
                    if cmd:
                        if cmd.args_hint:
                            compl = f"{cmd.name} "
                            buffer = list(compl)
                            cursor_pos = len(buffer)
                            nav.close()
                            viewport.render()
                            popup_drawn["rows"] = 0
                            popup_drawn["top"] = 0
                            redraw_vp()
                            continue
                        else:
                            nav.close()
                            return cmd.name
                nav.close()
                return "".join(buffer)
    except (KeyboardInterrupt, EOFError):
        raise
    finally:
        disable_mouse_capture()


def create_pt_slash_completer(registry: SlashRegistry) -> Any:
    """Dynamically creates a prompt_toolkit Completer for slash commands without static imports."""
    try:
        pt_comp = importlib.import_module("prompt_toolkit.completion")
        CompleterClass = getattr(pt_comp, "Completer")
        CompletionClass = getattr(pt_comp, "Completion")

        class DynamicSlashCompleter(CompleterClass):
            def __init__(self, reg: SlashRegistry) -> None:
                self._reg = reg

            def get_completions(self, document: Any, complete_event: Any) -> Any:
                text = document.text_before_cursor
                if text.startswith("/"):
                    if " " not in text:
                        matches = self._reg.filter_commands(text)
                        for cmd in matches:
                            hint = f" {cmd.args_hint}" if cmd.args_hint else ""
                            compl_text = f"{cmd.name} " if cmd.args_hint else cmd.name
                            yield CompletionClass(
                                text=compl_text,
                                start_position=-len(text),
                                display=f"{cmd.name}{hint}",
                                display_meta=cmd.description,
                            )

        return DynamicSlashCompleter(registry)
    except Exception:
        return None


class BaseTUI(abc.ABC):
    """Abstract base class for AyasCode Terminal UI engines."""

    @abc.abstractmethod
    def is_interactive(self) -> bool:
        """Returns True if running in interactive terminal mode."""
        pass

    @abc.abstractmethod
    def get_input(
        self,
        prompt: str = "",
        title: str = "",
        mode: str = "build",
        width: int | None = None,
        key_reader: Any = None,
        framed: bool = False,
        history: list[str] | None = None,
        splash: bool = False,
        config: Any = None,
    ) -> str:
        """Reads user input. When framed=True or title is given in interactive mode, displays framed box."""
        pass

    def get_framed_input(
        self,
        prompt: str = "> ",
        title: str = "Giriş",
        mode: str = "build",
        width: int | None = None,
        key_reader: Any = None,
        history: list[str] | None = None,
        splash: bool = False,
        config: Any = None,
    ) -> str:
        """Reads input with visual framed box in interactive mode."""
        return self.get_input(prompt)

    def format_command_list(self, commands: list[SlashCommand] | None = None) -> str:
        """Formats commands for display."""
        registry = SlashRegistry()
        return registry.format_command_list(commands)

    def clear_screen(self, stream: Any = None) -> None:
        """Clears the terminal screen buffer safely."""
        clear_screen(stream=stream)

    def render_unified_card(
        self,
        prompt_text: str = "",
        placeholder: str = 'Herhangi bir soru sorun... "Bu projenin mimarisi nedir?"',
        mode: str = "build",
        provider: str = "",
        model: str = "",
        width: int | None = None,
        card_width: int | None = None,
        connected: bool | None = None,
        color: bool = True,
        prompt_prefix: str = "",
        theme: str = "opencode",
    ) -> list[str]:
        """Renders the unified AyasCode Input Card using active box style."""
        box = getattr(self, "box", BoxChars.get())
        return render_unified_input_card(
            prompt_text=prompt_text,
            placeholder=placeholder,
            mode=mode,
            provider=provider,
            model=model,
            width=width,
            card_width=card_width,
            connected=connected,
            color=color,
            box=box,
            prompt_prefix=prompt_prefix,
            theme=theme,
        )

    def render_splash(
        self,
        config: Any = None,
        width: int | None = None,
        height: int | None = None,
        tip: str | None = None,
        cwd: str | None = None,
        version: str = VERSION,
        theme: str | None = None,
    ) -> str:
        """Renders the complete OpenCode Zen landing screen."""
        return render_opencode_splash(
            config=config,
            width=width,
            height=height,
            tip=tip,
            cwd=cwd,
            version=version,
            theme=theme,
        )

    def render_bottom_bar(
        self,
        cwd: str | None = None,
        branch: str | None = None,
        version: str = VERSION,
        width: int | None = None,
        theme: str = "opencode",
    ) -> str:
        """Renders OpenCode-style bottom status bar."""
        return render_bottom_bar(
            cwd=cwd,
            branch=branch,
            version=version,
            width=width,
            theme=theme,
        )

    def render_logo(
        self,
        width: int | None = None,
        style: str = "4row",
        theme: str = "opencode",
    ) -> str:
        """Renders OpenCode-style lowercase block logo."""
        return render_opencode_logo(width=width, style=style, theme=theme)

    def render_header(
        self,
        mode: str = "build",
        provider: str = "",
        model: str = "",
        cwd: str | None = None,
        width: int | None = None,
        connected: bool | None = None,
        theme: str = "opencode",
    ) -> str:
        """Renders framed header using active box style."""
        box = getattr(self, "box", BoxChars.get())
        return render_header(
            mode=mode,
            provider=provider,
            model=model,
            cwd=cwd,
            width=width,
            box=box,
            connected=connected,
            theme=theme,
        )

    def render_input_box(
        self,
        prompt: str = "> ",
        content: str = "",
        placeholder: str = "",
        title: str = "Giriş",
        width: int | None = None,
        mode: str = "build",
    ) -> str:
        """Renders input box using active box style."""
        box = getattr(self, "box", BoxChars.get())
        return render_input_box(
            prompt=prompt,
            content=content,
            placeholder=placeholder,
            title=title,
            width=width,
            box=box,
            mode=mode,
        )

    def render_footer(
        self,
        shortcuts: list[tuple[str, str]] | dict[str, str] | None = None,
        width: int | None = None,
        framed: bool = False,
        connected: bool = True,
        theme: str = "opencode",
    ) -> str:
        """Renders footer using active box style."""
        box = getattr(self, "box", BoxChars.get())
        return render_footer(
            shortcuts=shortcuts,
            width=width,
            box=box,
            framed=framed,
            connected=connected,
            theme=theme,
        )

    def enter_screen(self, stream: Any = None) -> None:
        """Enters dedicated alternate screen if interactive."""
        if self.is_interactive() and not getattr(self, "simple", False):
            enter_alternate_screen(stream)

    def leave_screen(self, stream: Any = None) -> None:
        """Leaves dedicated alternate screen."""
        leave_alternate_screen(stream)

    def screen_session(self, stream: Any = None, enabled: bool | None = None) -> AlternateScreenSession:
        """Returns a context manager for alternate screen session."""
        if enabled is None:
            is_active = self.is_interactive() and not getattr(self, "simple", False)
        else:
            is_active = bool(enabled)
        return AlternateScreenSession(stream=stream, enabled=is_active)

    def render_slash_popup(
        self,
        commands: list[SlashCommand] | None = None,
        selected_index: int = 0,
        width: int | None = None,
        max_visible: int = 5,
        query: str = "",
        theme: str = "opencode",
    ) -> str:
        """Renders slash popup menu using active box style."""
        box = getattr(self, "box", BoxChars.get())
        cmds = commands if commands is not None else SlashRegistry().all_commands()
        return render_slash_popup(
            commands=cmds,
            selected_index=selected_index,
            width=width,
            max_visible=max_visible,
            box=box,
            query=query,
            theme=theme,
        )

    def get_popup_navigator(self, max_visible: int = 5) -> SlashPopupNavigator:
        """Returns a configured SlashPopupNavigator instance."""
        registry = getattr(self, "registry", None) or SlashRegistry()
        box = getattr(self, "box", None) or BoxChars.get()
        return SlashPopupNavigator(registry=registry, max_visible=max_visible, box=box)

    def render_diff_box(
        self,
        diff_text: str,
        title: str = "Değişiklikler",
        width: int | None = None,
        max_lines: int | None = 60,
        show_stats: bool = True,
    ) -> str:
        """Renders framed diff box using active box style."""
        box = getattr(self, "box", BoxChars.get())
        return render_diff_box(
            diff_text=diff_text,
            title=title,
            width=width,
            box=box,
            max_lines=max_lines,
            show_stats=show_stats,
        )

    def render_tool_card(
        self,
        tool_name: str,
        args: dict[str, Any] | None = None,
        result: dict[str, Any] | None = None,
        status: str = "auto",
        width: int | None = None,
        show_diff: bool = True,
    ) -> str:
        """Renders tool call and result card using active box style."""
        box = getattr(self, "box", BoxChars.get())
        return render_tool_card(
            tool_name=tool_name,
            args=args,
            result=result,
            status=status,
            width=width,
            box=box,
            show_diff=show_diff,
        )

    def format_markdown(
        self,
        text: str,
        width: int | None = None,
        colorize: bool = True,
    ) -> str:
        """Formats markdown text with terminal styling using active box style."""
        box = getattr(self, "box", BoxChars.get())
        return format_markdown(
            text=text,
            width=width,
            box=box,
            colorize=colorize,
        )

    def render_help_card(self, width: int | None = None) -> str:
        """Renders framed help card listing all slash commands and shortcuts."""
        reg = getattr(self, "registry", None) or SlashRegistry()
        box = getattr(self, "box", None) or BoxChars.get()
        return render_help_card(registry=reg, width=width, box=box)

    def render_status_card(
        self,
        config: Any,
        conversation: Any = None,
        width: int | None = None,
    ) -> str:
        """Renders framed status card using active box style."""
        box = getattr(self, "box", None) or BoxChars.get()
        return render_status_card(config=config, conversation=conversation, width=width, box=box)

    def render_select_dialog(
        self,
        title: str,
        options: list[tuple[str, str]],
        selected_index: int = 0,
        width: int | None = None,
        max_visible: int | None = 10,
    ) -> str:
        """Renders framed selection menu using active box style."""
        box = getattr(self, "box", None) or BoxChars.get()
        return render_select_dialog(
            title=title,
            options=options,
            selected_index=selected_index,
            width=width,
            box=box,
            max_visible=max_visible,
        )

    def read_selection(
        self,
        title: str,
        options: list[tuple[str, str]],
        default_index: int = 0,
        width: int | None = None,
        key_reader: Any = None,
        max_visible: int | None = 10,
        centered: bool = False,
        restore_background: Any = None,
        searchable: bool = False,
        search_placeholder: str = "Ara",
        current: str = "",
    ) -> str | None:
        """Prompts user to select from options using arrow keys."""
        box = getattr(self, "box", None) or BoxChars.get()
        return read_selection(
            title=title,
            options=options,
            default_index=default_index,
            width=width,
            box=box,
            key_reader=key_reader,
            max_visible=max_visible,
            centered=centered,
            restore_background=restore_background,
            searchable=searchable,
            search_placeholder=search_placeholder,
            current=current,
        )

    def prompt_select(
        self,
        title: str,
        options: list[tuple[str, str]],
        current: str = "",
        width: int | None = None,
        key_reader: Any = None,
        max_visible: int | None = 10,
        centered: bool = False,
        restore_background: Any = None,
        searchable: bool = False,
        search_placeholder: str = "Ara",
    ) -> str | None:
        """Convenience wrapper for read_selection matching current value."""
        box = getattr(self, "box", None) or BoxChars.get()
        return prompt_select(
            title=title,
            options=options,
            current=current,
            width=width,
            key_reader=key_reader,
            box=box,
            max_visible=max_visible,
            centered=centered,
            restore_background=restore_background,
            searchable=searchable,
            search_placeholder=search_placeholder,
        )


class StdlibTUI(BaseTUI):
    """Pure standard library TUI implementation (zero external dependencies)."""

    def __init__(self, interactive: bool = True, simple: bool = False) -> None:
        self.interactive = interactive
        self.simple = simple
        self.registry = SlashRegistry()
        self.box = BoxChars.get()

    def is_interactive(self) -> bool:
        if not self.interactive:
            return False
        return bool(getattr(sys.stdin, "isatty", lambda: False)())

    def get_input(
        self,
        prompt: str = "",
        title: str = "",
        mode: str = "build",
        width: int | None = None,
        key_reader: Any = None,
        framed: bool = False,
        history: list[str] | None = None,
        splash: bool = False,
        config: Any = None,
    ) -> str:
        if (framed or title or splash) and self.is_interactive() and not self.simple:
            return self.get_framed_input(
                prompt=prompt,
                title=title or "Giriş",
                mode=mode,
                width=width,
                key_reader=key_reader,
                history=history,
                splash=splash,
                config=config,
            )
        return input(prompt)

    def get_framed_input(
        self,
        prompt: str = "> ",
        title: str = "Giriş",
        mode: str = "build",
        width: int | None = None,
        key_reader: Any = None,
        history: list[str] | None = None,
        splash: bool = False,
        config: Any = None,
    ) -> str:
        if key_reader is None and (not self.is_interactive() or self.simple):
            return input(prompt)

        # Fallback to standard input() if key_reader is not provided
        # and current process is not connected to a genuine raw terminal (e.g. redirected, pipe, or mock)
        if key_reader is None and not can_use_raw_terminal():
            cols = width or shutil.get_terminal_size((80, 24)).columns
            cols = max(50, cols)
            inner_width = cols - 2

            if title:
                badge = f" {title} "
                blen = visible_len(badge)
                rem = inner_width - 1 - blen
                if rem >= 1:
                    top = f"{self.box.tl}{self.box.h}{badge}{self.box.h * rem}{self.box.tr}"
                else:
                    top = f"{self.box.tl}{self.box.h * inner_width}{self.box.tr}"
            else:
                top = f"{self.box.tl}{self.box.h * inner_width}{self.box.tr}"

            safe_print(top)
            prompt_str = f"{self.box.v} {prompt}"
            user_val = input(prompt_str)
            bot = f"{self.box.bl}{self.box.h * inner_width}{self.box.br}"
            safe_print(bot)
            return user_val

        # Interactive raw terminal with slash popup, navigation and history
        if _active_viewport is not None and not splash:
            return read_line_with_viewport(
                viewport=_active_viewport,
                prompt=prompt,
                registry=self.registry,
                history=history,
                config=config,
            )
        return read_line_with_slash_popup(
            prompt=prompt,
            registry=self.registry,
            width=width,
            box=self.box,
            key_reader=key_reader,
            title=title,
            history=history,
            splash=splash,
            config=config,
        )


class PromptToolkitTUI(BaseTUI):
    """Rich interactive TUI using prompt_toolkit (dynamically imported)."""

    def __init__(self, interactive: bool = True, simple: bool = False) -> None:
        self.interactive = interactive
        self.simple = simple
        self.registry = SlashRegistry()
        self.box = BoxChars.get()
        # Verify prompt_toolkit is importable dynamically
        self._pt = importlib.import_module("prompt_toolkit")
        self._completer = create_pt_slash_completer(self.registry)

    def is_interactive(self) -> bool:
        if not self.interactive:
            return False
        return bool(getattr(sys.stdin, "isatty", lambda: False)())

    def get_input(
        self,
        prompt: str = "",
        title: str = "",
        mode: str = "build",
        width: int | None = None,
        framed: bool = False,
        history: list[str] | None = None,
        splash: bool = False,
        config: Any = None,
    ) -> str:
        if (framed or title or splash) and self.is_interactive() and not self.simple:
            return self.get_framed_input(
                prompt=prompt,
                title=title or "Giriş",
                mode=mode,
                width=width,
                history=history,
                splash=splash,
                config=config,
            )
        pt_prompt = getattr(self._pt, "prompt", input)
        return pt_prompt(prompt)

    def get_framed_input(
        self,
        prompt: str = "> ",
        title: str = "Giriş",
        mode: str = "build",
        width: int | None = None,
        history: list[str] | None = None,
        splash: bool = False,
        config: Any = None,
    ) -> str:
        if not self.is_interactive() or self.simple:
            return self.get_input(prompt, history=history)

        if _active_viewport is not None and not splash:
            return read_line_with_viewport(
                viewport=_active_viewport,
                prompt=prompt,
                registry=self.registry,
                history=history,
                config=config,
            )

        if splash and can_use_raw_terminal():
            return read_line_with_slash_popup(
                prompt=prompt,
                registry=self.registry,
                width=width,
                box=self.box,
                history=history,
                splash=splash,
                config=config,
            )

        cols = width or shutil.get_terminal_size((80, 24)).columns
        cols = max(50, cols)
        inner_width = cols - 2

        if title:
            badge = f" {title} "
            blen = visible_len(badge)
            rem = inner_width - 1 - blen
            if rem >= 1:
                top = f"{self.box.tl}{self.box.h}{badge}{self.box.h * rem}{self.box.tr}"
            else:
                top = f"{self.box.tl}{self.box.h * inner_width}{self.box.tr}"
        else:
            top = f"{self.box.tl}{self.box.h * inner_width}{self.box.tr}"

        safe_print(top)
        prompt_str = f"{self.box.v} {prompt}"
        pt_prompt = getattr(self._pt, "prompt", input)
        if self._completer is not None:
            try:
                user_val = pt_prompt(prompt_str, completer=self._completer)
            except TypeError:
                user_val = pt_prompt(prompt_str)
        else:
            user_val = pt_prompt(prompt_str)
        bot = f"{self.box.bl}{self.box.h * inner_width}{self.box.br}"
        safe_print(bot)
        return user_val


def get_tui(
    force_stdlib: bool = False,
    force_simple: bool = False,
    force_tui: bool = False,
    disabled: bool = False,
) -> BaseTUI:
    """Factory creating the appropriate TUI instance based on environment and flags."""
    # 1. Non-interactive or disabled
    if disabled or (not force_tui and not getattr(sys.stdin, "isatty", lambda: False)()):
        return StdlibTUI(interactive=False, simple=True)

    # 2. Forced simple / no-tui mode
    is_env_no_tui = os.environ.get("AYASCODE_NO_TUI") in ("1", "true", "True")
    if force_simple or (is_env_no_tui and not force_tui):
        return StdlibTUI(interactive=True, simple=True)

    # 3. Forced stdlib mode
    if force_stdlib:
        return StdlibTUI(interactive=True, simple=False)

    # 4. Dynamic promotion to prompt_toolkit if installed
    try:
        spec = importlib.util.find_spec("prompt_toolkit")
        if spec is not None:
            return PromptToolkitTUI(interactive=True, simple=False)
    except Exception:
        pass

    # 5. Fallback to stdlib interactive TUI
    return StdlibTUI(interactive=True, simple=False)
