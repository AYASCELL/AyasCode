#!/usr/bin/env python3
"""AyasCode base — core utilities, ANSI formatting, safe filesystem operations, diffs.
Zero external dependencies.
"""

from __future__ import annotations

import difflib
import json
import os
import pathlib
import platform
import re
import shutil
import sys
import tempfile
import time
from typing import Any


APP_NAME = "AyasCode"
VERSION = "1.0.0"


class Colors:
    """Terminal ANSI colors with automatic detection for tty and NO_COLOR."""
    RESET = "\033[0m"
    BOLD = "\033[1m"
    DIM = "\033[2m"
    ITALIC = "\033[3m"
    UNDERLINE = "\033[4m"

    RED = "\033[31m"
    GREEN = "\033[32m"
    YELLOW = "\033[33m"
    BLUE = "\033[34m"
    MAGENTA = "\033[35m"
    CYAN = "\033[36m"
    WHITE = "\033[37m"

    BRIGHT_BLACK = "\033[90m"
    BRIGHT_RED = "\033[91m"
    BRIGHT_GREEN = "\033[92m"
    BRIGHT_YELLOW = "\033[93m"
    BRIGHT_BLUE = "\033[94m"
    BRIGHT_MAGENTA = "\033[95m"
    BRIGHT_CYAN = "\033[96m"
    BRIGHT_WHITE = "\033[97m"

    _enabled = True

    @classmethod
    def setup(cls) -> None:
        """Configure ANSI terminal support."""
        if os.environ.get("NO_COLOR") or os.environ.get("TERM") == "dumb":
            cls._enabled = False
            return

        if platform.system().lower() == "windows":
            # Enable ANSI escape sequences on Windows console
            try:
                import ctypes
                kernel32 = ctypes.windll.kernel32
                # STD_OUTPUT_HANDLE = -11
                handle = kernel32.GetStdHandle(-11)
                mode = ctypes.c_ulong()
                if kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
                    # ENABLE_VIRTUAL_TERMINAL_PROCESSING = 0x0004
                    kernel32.SetConsoleMode(handle, mode.value | 0x0004)
            except Exception:
                pass

        if not hasattr(sys.stdout, "isatty") or not sys.stdout.isatty():
            cls._enabled = False

    @classmethod
    def colorize(cls, text: str, *styles: str) -> str:
        if not cls._enabled:
            return text
        prefix = "".join(styles)
        return f"{prefix}{text}{cls.RESET}"


def c(text: str, *styles: str) -> str:
    """Shorthand for Colors.colorize."""
    return Colors.colorize(text, *styles)


def safe_print(*args: Any, sep: str = " ", end: str = "\n", flush: bool = False) -> None:
    """Prints text safely without crashing on non-UTF-8 console encodings."""
    text = sep.join(str(a) for a in args)
    try:
        sys.stdout.write(text + end)
        if flush:
            sys.stdout.flush()
    except UnicodeEncodeError:
        encoding = getattr(sys.stdout, "encoding", "ascii") or "ascii"
        encoded = text.encode(encoding, errors="replace")
        try:
            sys.stdout.buffer.write(encoded + end.encode(encoding, errors="replace"))
            if flush:
                sys.stdout.buffer.flush()
        except Exception:
            pass
    except Exception:
        pass


def app_home() -> pathlib.Path:
    """Returns application data directory:
    Windows: %LOCALAPPDATA%/AyasCode (fallback ~/.ayascode)
    Unix/Mac: ~/.ayascode
    """
    if platform.system().lower() == "windows":
        local_app_data = os.environ.get("LOCALAPPDATA")
        if local_app_data:
            path = pathlib.Path(local_app_data) / APP_NAME
            try:
                path.mkdir(parents=True, exist_ok=True)
                return path
            except Exception:
                pass
    path = pathlib.Path.home() / f".{APP_NAME.lower()}"
    try:
        path.mkdir(parents=True, exist_ok=True)
    except Exception:
        pass
    return path


def atomic_json_write(target_path: pathlib.Path | str, data: Any) -> None:
    """Atomically write JSON data with UTF-8 encoding."""
    path = pathlib.Path(target_path).resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_file = path.with_suffix(f".tmp.{os.getpid()}.{time.time_ns()}")
    try:
        content = json.dumps(data, indent=2, ensure_ascii=False)
        with open(tmp_file, "w", encoding="utf-8") as f:
            f.write(content)
            f.flush()
            os.fsync(f.fileno())
        shutil.move(str(tmp_file), str(path))
    except Exception:
        if tmp_file.exists():
            try:
                tmp_file.unlink()
            except Exception:
                pass
        raise


def load_json(target_path: pathlib.Path | str, default: Any = None) -> Any:
    """Safely load JSON data with UTF-8 encoding."""
    path = pathlib.Path(target_path).resolve()
    if not path.exists():
        return default
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def get_backup_dir(base_dir: pathlib.Path | str | None = None) -> pathlib.Path:
    """Returns local project backup directory (.ayascode/backups).
    Falls back to user app home or temp directory if base_dir is not writable.
    """
    base = pathlib.Path(base_dir or pathlib.Path.cwd()).resolve()
    backup_dir = base / f".{APP_NAME.lower()}" / "backups"
    try:
        backup_dir.mkdir(parents=True, exist_ok=True)
        return backup_dir
    except (PermissionError, OSError):
        pass

    # Fallback 1: %LOCALAPPDATA%/AyasCode/backups or ~/.ayascode/backups
    try:
        fallback_dir = app_home() / "backups"
        fallback_dir.mkdir(parents=True, exist_ok=True)
        return fallback_dir
    except (PermissionError, OSError):
        pass

    # Fallback 2: System temp dir
    temp_dir = pathlib.Path(tempfile.gettempdir()) / APP_NAME.lower() / "backups"
    try:
        temp_dir.mkdir(parents=True, exist_ok=True)
    except Exception:
        pass
    return temp_dir


def backup_file(target_path: pathlib.Path | str, base_dir: pathlib.Path | str | None = None) -> pathlib.Path | None:
    """Creates a timestamped backup copy of target_path before modifying it."""
    try:
        path = pathlib.Path(target_path).resolve()
        if not path.exists() or not path.is_file():
            return None

        backup_dir = get_backup_dir(base_dir)
        timestamp = time.strftime("%Y%m%d_%H%M%S")
        safe_name = f"{timestamp}_{re.sub(r'[^a-zA-Z0-9._-]', '_', path.name)}"
        backup_file_path = backup_dir / safe_name
        shutil.copy2(path, backup_file_path)
        return backup_file_path
    except Exception:
        return None


def is_safe_workspace_path(path: pathlib.Path | str, base_dir: pathlib.Path | str | None = None) -> tuple[bool, str]:
    """Validates that a path is safe to read/write.
    Blocks system directories, dangerous system files, and .git internals from writes.
    """
    try:
        target = pathlib.Path(path).resolve()
    except Exception as e:
        return False, f"Geçersiz yol formatı: {e}"

    target_str = str(target).lower()

    # Block Windows system paths
    windows_forbidden = [
        "\\windows\\system32",
        "\\windows\\syswow64",
        "\\windows\\winxs",
        "\\boot",
        "c:\\windows",
        "c:\\boot",
    ]
    for forbidden in windows_forbidden:
        if forbidden in target_str:
            return False, f"Sistem dizinlerine erişim engellendi: {target}"

    # Block Unix system paths
    unix_forbidden = ["/etc", "/bin", "/sbin", "/usr/bin", "/usr/sbin", "/boot", "/dev", "/sys", "/proc"]
    posix_path = target.as_posix().lower()
    raw_posix = str(path).replace("\\", "/").lower()
    posix_without_drive = posix_path[2:] if len(posix_path) >= 2 and posix_path[1] == ":" else posix_path

    for forbidden in unix_forbidden:
        if (
            target_str.startswith(forbidden)
            or raw_posix.startswith(forbidden)
            or posix_without_drive.startswith(forbidden)
        ):
            return False, f"Sistem dizinlerine erişim engellendi: {target}"

    # Block protected agent/IDE/tool directories from workspace tampering
    protected_tools = {"antigravity", "agy", ".gemini", ".claude", ".cursor"}
    for p in target.parts[:-1]:
        p_low = p.lower()
        if p_low in protected_tools or any(p_low.startswith(t) for t in (".gemini", "antigravity")):
            return False, f"Korunan geliştirici aracı dizinine ({p}) erişim engellendi: {target}"

    # Block direct modifications to .git directory or files within it
    parts = target.parts
    if any(p.lower() == ".git" for p in parts):
        return False, ".git iç dizinlerine doğrudan yazma engellendi."

    return True, ""


def format_diff(old_text: str, new_text: str, file_name: str = "") -> str:
    """Generates unified diff between old_text and new_text with colored output."""
    old_lines = old_text.splitlines(keepends=True)
    new_lines = new_text.splitlines(keepends=True)
    diff = list(difflib.unified_diff(
        old_lines,
        new_lines,
        fromfile=f"a/{file_name}" if file_name else "a",
        tofile=f"b/{file_name}" if file_name else "b",
    ))
    if not diff:
        return ""

    result = []
    for line in diff:
        if line.startswith("+") and not line.startswith("+++"):
            result.append(c(line.rstrip(), Colors.GREEN))
        elif line.startswith("-") and not line.startswith("---"):
            result.append(c(line.rstrip(), Colors.RED))
        elif line.startswith("@"):
            result.append(c(line.rstrip(), Colors.CYAN))
        else:
            result.append(line.rstrip())
    return "\n".join(result)


def extract_json_from_text(text: str) -> Any:
    """Robustly extracts JSON from an LLM response or code block."""
    if not text or not isinstance(text, str):
        return None

    cleaned = text.strip()
    # Try direct parse
    try:
        return json.loads(cleaned)
    except Exception:
        pass

    # Try markdown code blocks ```json ... ``` or ``` ... ```
    pattern = r"```(?:json)?\s*([\s\S]*?)\s*```"
    matches = re.findall(pattern, cleaned, re.DOTALL)
    for match in matches:
        try:
            return json.loads(match.strip())
        except Exception:
            continue

    # Try finding first { ... } or [ ... ]
    first_brace = cleaned.find("{")
    last_brace = cleaned.rfind("}")
    if first_brace != -1 and last_brace > first_brace:
        try:
            return json.loads(cleaned[first_brace : last_brace + 1])
        except Exception:
            pass

    first_bracket = cleaned.find("[")
    last_bracket = cleaned.rfind("]")
    if first_bracket != -1 and last_bracket > first_bracket:
        try:
            return json.loads(cleaned[first_bracket : last_bracket + 1])
        except Exception:
            pass

    return None


def get_system_info() -> dict[str, Any]:
    """Returns OS and runtime system info."""
    return {
        "os": platform.system(),
        "os_release": platform.release(),
        "os_version": platform.version(),
        "architecture": platform.machine(),
        "python_version": platform.python_version(),
        "default_encoding": sys.getdefaultencoding(),
        "stdout_encoding": getattr(sys.stdout, "encoding", "utf-8"),
        "cwd": os.getcwd(),
    }
