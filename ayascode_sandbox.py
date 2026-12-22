#!/usr/bin/env python3
"""AyasCode sandbox — safe process execution, command timeouts, plan mode enforcement.
Zero external dependencies.
"""

from __future__ import annotations

import os
import re
import shlex
import subprocess
import sys
import time
from typing import Any


SAFE_READ_COMMANDS = {
    "cat", "type", "dir", "ls", "pwd", "echo", "where", "which", "grep",
    "findstr", "head", "tail", "more", "git", "python", "python3", "py",
    "node", "pytest", "uname", "whoami", "hostname"
}

SAFE_GIT_SUBCOMMANDS = {
    "status", "log", "diff", "branch", "show", "remote", "config", "describe", "blame", "version"
}

PROTECTED_TOOL_PATTERNS = [
    r"antigravity",
    r"\bagy\b",
    r"\.gemini",
    r"\.claude",
    r"\.cursor",
    r"\.vscode",
]

DELETION_VERB_PATTERNS = [
    r"\b(?:remove-item|ri)\b",
    r"\b(?:rmdir|rd)\b",
    r"\b(?:del|erase)\b",
    r"\brm\b",
    r"\bunlink\b",
    r"\bshred\b",
]

DESTRUCTIVE_PATTERNS = [
    # 1. Disk formatting and partitioning
    r"\bformat\b\s+[a-z]:",
    r"\bdiskpart\b",
    r"\bfdisk\b",
    r"\bmkfs\b",
    # 2. System shutdown / reboot / halt
    r"\bshutdown\b",
    r"\breboot\b",
    r"\binit\s+[06]\b",
    r"\bstop-computer\b",
    r"\brestart-computer\b",
    # 3. Recursive/forced drive root or filesystem root deletion
    r"\brmdir\b.*(/[sS].*/[qQ]|/[qQ].*/[sS]).*[a-zA-Z]:\\?$",
    r"\brd\b.*(/[sS].*/[qQ]|/[qQ].*/[sS]).*[a-zA-Z]:\\?$",
    r"\bdel\b.*(/[sS]|/[qQ]|/[fF]).*[a-zA-Z]:\\?$",
    r"\bdel\b.*(/[sS]|/[qQ]|/[fF]).*\\windows",
    # 4. Unix rm -rf on root or system directories
    r"\brm\b\s+-(?:[a-zA-Z]*r[a-zA-Z]*f|[a-zA-Z]*f[a-zA-Z]*r|[a-zA-Z]*r)\s+/\s*$",
    r"\brm\b\s+-(?:[a-zA-Z]*r[a-zA-Z]*f|[a-zA-Z]*f[a-zA-Z]*r)\s+/(?:bin|boot|dev|etc|lib|proc|root|sbin|sys|usr|var)\b",
    # 5. Mass deletion of User Home, AppData, or Windows system
    r"\brm\b\s+-(?:[a-zA-Z]*r[a-zA-Z]*f|[a-zA-Z]*f[a-zA-Z]*r)\s+(?:~|\$home|%userprofile%|\$env:userprofile)\b",
    r"\b(?:remove-item|ri)\b.*-(?:recurse|r)\b.*(?:-[a-z]+\s+)?['\"]?(?:[a-zA-Z]:\\?|/|~|\$home|\$env:userprofile|\$env:localappdata|\$env:appdata|\$env:windir)['\"]?\s*$",
    r"\b(?:remove-item|ri|rm|del|rmdir|rd|erase)\b.*(?:~|\$home|%userprofile%|\$env:userprofile|%localappdata%|\$env:localappdata)",
    # 6. PowerShell piped mass deletions
    r"\bget-childitem\b.*\|\s*(?:remove-item|ri|rm|del)\b.*-(?:recurse|force|r|fo)",
    # 7. Tampering with core agent packages via pip
    r"\bpip\s+uninstall\b.*(?:antigravity|agy|gemini)",
]


def is_catastrophic_command(cmd: str) -> tuple[bool, str]:
    """Check if command threatens system stability, user profile, or developer tools."""
    normalized = cmd.strip().lower()

    # 1. Check direct destructive patterns
    for pattern in DESTRUCTIVE_PATTERNS:
        if re.search(pattern, normalized):
            return True, f"Kritik zararlı sistem komutu tespit edildi ve engellendi: {cmd}"

    # 2. Check deletion commands targeting protected tools (Antigravity, agy, .gemini, etc.)
    has_deletion = any(re.search(vp, normalized) for vp in DELETION_VERB_PATTERNS)
    if has_deletion:
        for tp in PROTECTED_TOOL_PATTERNS:
            if re.search(tp, normalized):
                return True, f"Kritik zararlı sistem komutu tespit edildi ve engellendi (korunan araç/yapılandırma hedefi): {cmd}"

    return False, ""


def is_safe_for_plan_mode(cmd: str) -> tuple[bool, str]:
    """Check if command is strictly read-only for plan mode."""
    cleaned = cmd.strip()

    # Disallow redirection operators that write to files
    if ">" in cleaned or ">>" in cleaned:
        return False, "Plan modunda dosya yönlendirmesi (> veya >>) ile yazma yapılamaz."

    # Split chained commands (&&, ||, ;, |)
    sub_commands = re.split(r"&&|\|\||;|\|", cleaned)
    for sub in sub_commands:
        parts = sub.strip().split()
        if not parts:
            continue
        base_cmd = os.path.basename(parts[0]).lower()
        if base_cmd.endswith(".exe") or base_cmd.endswith(".bat") or base_cmd.endswith(".cmd"):
            base_cmd = base_cmd.rsplit(".", 1)[0]

        if base_cmd not in SAFE_READ_COMMANDS:
            return False, f"Plan modu salt-okunurdur. Yan etkili komut engellendi: '{base_cmd}'. Yalnızca durum ve dosya inceleme komutlarına izin verilir."

        # If base is git, ensure it's a read-only git command
        if base_cmd == "git":
            args = [p.lower() for p in parts[1:] if not p.startswith("-")]
            if not args:
                continue
            sub_git = args[0]
            if sub_git not in SAFE_GIT_SUBCOMMANDS:
                return False, f"Plan modunda yalnızca okuma amaçlı git komutları ({', '.join(sorted(SAFE_GIT_SUBCOMMANDS))}) çalıştırılabilir. Engellenen: git {sub_git}"

        # If base is python or node, only allow informational flags.
        # Any code execution (-c, -m, -e) or script file must be blocked.
        if base_cmd in {"python", "python3", "py", "node"}:
            args = [p.lower() for p in parts[1:]]
            safe_info_flags = {"--version", "-v", "-V", "--help", "-h"}
            if args and all(arg in safe_info_flags for arg in args):
                continue
            return False, f"Plan modunda keyfi kod çalıştırılamaz: '{sub.strip()}'."

    return True, ""


def decode_bytes(data: bytes | None) -> str:
    """Multi-encoding decoder with Turkish/Windows fallbacks."""
    if not data:
        return ""
    for enc in ("utf-8", "cp1254", "cp857", "latin1"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def run_command(
    command: str,
    cwd: str | None = None,
    timeout: int = 60,
    mode: str = "build",
) -> dict[str, Any]:
    """Safely executes a shell command with timeout and mode constraints.
    Returns:
        success: bool
        stdout: str
        stderr: str
        exit_code: int
        duration: float
        timeout: bool
    """
    cmd = command.strip()
    if not cmd:
        return {
            "success": False,
            "stdout": "",
            "stderr": "Boş komut çalıştırılamaz.",
            "exit_code": 1,
            "duration": 0.0,
            "timeout": False,
        }

    # 1. Catastrophic system guard
    catastrophic, reason = is_catastrophic_command(cmd)
    if catastrophic:
        return {
            "success": False,
            "stdout": "",
            "stderr": reason,
            "exit_code": 126,
            "duration": 0.0,
            "timeout": False,
        }

    # 2. Plan mode guard
    if mode == "plan":
        safe, reason = is_safe_for_plan_mode(cmd)
        if not safe:
            return {
                "success": False,
                "stdout": "",
                "stderr": f"[PLAN MODU ENGELİ] {reason}",
                "exit_code": 126,
                "duration": 0.0,
                "timeout": False,
            }

    work_dir = os.path.abspath(cwd) if cwd else os.getcwd()
    start_time = time.time()
    timed_out = False

    try:
        proc = subprocess.Popen(
            cmd,
            cwd=work_dir,
            shell=True,
            stdin=subprocess.DEVNULL,  # Prevent hanging on interactive prompts
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )

        try:
            raw_stdout, raw_stderr = proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            proc.kill()
            try:
                raw_stdout, raw_stderr = proc.communicate(timeout=2)
            except Exception:
                raw_stdout, raw_stderr = b"", "Süreç zorla sonlandırıldı (timeout).".encode("utf-8")

        duration = round(time.time() - start_time, 3)
        stdout_str = decode_bytes(raw_stdout)
        stderr_str = decode_bytes(raw_stderr)
        exit_code = proc.returncode if proc.returncode is not None else -1

        if timed_out:
            stderr_str = (stderr_str + f"\n[HATA] Komut {timeout} saniye zaman aşımına uğradı ve sonlandırıldı.").strip()
            return {
                "success": False,
                "stdout": stdout_str,
                "stderr": stderr_str,
                "exit_code": 124,
                "duration": duration,
                "timeout": True,
            }

        return {
            "success": exit_code == 0,
            "stdout": stdout_str,
            "stderr": stderr_str,
            "exit_code": exit_code,
            "duration": duration,
            "timeout": False,
        }

    except Exception as e:
        duration = round(time.time() - start_time, 3)
        return {
            "success": False,
            "stdout": "",
            "stderr": f"Komut çalıştırma hatası: {e}",
            "exit_code": 1,
            "duration": duration,
            "timeout": False,
        }
