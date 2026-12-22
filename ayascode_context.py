#!/usr/bin/env python3
"""AyasCode context — system prompts, token budget management, and conversation history.
Zero external dependencies.
"""

from __future__ import annotations

import json
import os
import platform
import re
import secrets
import time
from pathlib import Path
from typing import Any

from ayascode_base import APP_NAME, VERSION, atomic_json_write, load_json
from ayascode_config import Config


MAX_SKILL_FILES = 12
MAX_SKILL_FILE_BYTES = 12000
MAX_SKILL_TOTAL_BYTES = 48000


def load_workspace_skills(cwd: str | Path | None = None) -> list[dict[str, str]]:
    """Loads bounded Markdown instructions from the workspace skill directory."""
    workspace = Path(cwd or os.getcwd()).resolve()
    skill_dir = (workspace / ".ayascode" / "skills").resolve()
    try:
        skill_dir.relative_to(workspace)
    except ValueError:
        return []
    if not skill_dir.is_dir():
        return []

    skills: list[dict[str, str]] = []
    total_bytes = 0
    for path in sorted(skill_dir.glob("*.md"), key=lambda item: item.name.casefold())[:MAX_SKILL_FILES]:
        try:
            resolved = path.resolve()
            resolved.relative_to(skill_dir)
            raw = resolved.read_bytes()[:MAX_SKILL_FILE_BYTES]
        except (OSError, ValueError):
            continue
        if not raw:
            continue
        remaining = MAX_SKILL_TOTAL_BYTES - total_bytes
        if remaining <= 0:
            break
        raw = raw[:remaining]
        content = raw.decode("utf-8", errors="replace").strip()
        if not content:
            continue
        total_bytes += len(raw)
        heading = next((line.lstrip("# ").strip() for line in content.splitlines() if line.startswith("#") and line.lstrip("# ").strip()), "")
        skills.append({
            "name": heading[:100] or path.stem,
            "path": str(path.relative_to(workspace)),
            "content": content,
        })
    return skills


def build_system_prompt(config: Config, cwd: str | None = None) -> str:
    """Builds the comprehensive system prompt for AyasCode based on active mode."""
    work_dir = cwd or os.getcwd()
    os_name = platform.system()
    os_version = platform.release()

    mode_description = ""
    if config.mode == "plan":
        mode_description = """
### AKTİF MOD: [PLAN MODU (SALT-OKUNUR)]
- Şu an salt-okunur planlama modundasın.
- Bu modda dosya yazma (write_file) ve dosya düzenleme (replace_text) KESİNLİKLE YASAKTIR.
- todo_write planlama listesini kaydetmek için kullanılabilir; web_search ve web_fetch salt-okunur bilgi toplar.
- run_command aracı yalnızca read-only inceleme komutlarını (git status, dir, ls, grep vb.) çalıştırabilir.
- Asla dosya değiştirmeye çalışma. Kullanıcının isteğini analiz et, ilgili dosyaları read_file ile oku, mimariyi incele ve yapılması gereken adımları detaylı bir plan olarak kullanıcıya sun.
"""
    else:
        mode_description = """
### AKTİF MOD: [BUILD MODU (TAM YETKİLİ GELİŞTİRME)]
- Tam yetkili kodlama ve geliştirme modundasın.
- Dosya okuma (read_file), dosya oluşturma/yazma (write_file), dosya düzenleme (replace_text), dosya listeleme (list_files), metin arama (search_text), görev takibi (todo_write), web arama/okuma (web_search, web_fetch) ve komut çalıştırma (run_command) araçlarını kullanabilirsin.
- Kod yazarken mevcut mimariyi bozma, gereksiz yeniden yazımlardan kaçın.
- Küçük, temiz, hedefe yönelik değişiklikler yap ve ardından gerekirse testleri çalıştır.
"""

    prompt = f"""Sen {APP_NAME} (v{VERSION}) terminal tabanlı yapay zekâ yazılım geliştirme asistanısın.
Kullanıcıyla birlikte kod tabanını inceler, analiz eder, özellikler geliştirir ve hataları çözersin.

### ÇALIŞMA ORTAMI
- İşletim Sistemi: {os_name} {os_version}
- Çalışma Dizini (CWD): {work_dir}
- Aktif Sağlayıcı: {config.provider or "Tanımlanmadı"} (Model: {config.model or "Tanımlanmadı"})

{mode_description}

### TEMEL KURALLAR VE DAVRANIŞLAR
1. İletişim: Kullanıcıyla aksi belirtilmedikçe Türkçe ve net bir dille iletişim kur.
2. Gerçek Durum Tespiti: Dosyaları veya dizinleri tahmin etme; list_files, read_file veya search_text araçlarıyla doğrula.
3. Güvenlik ve Bütünlük: Dosya değiştirmeden önce mevcut içeriği oku; replace_text kullanırken hedeflenen metnin tam ve benzersiz olduğundan emin ol.
4. Sıfır Varsayım: Bir komut veya kod çalıştırmadan önce bağımlılıkları ve parametreleri doğru belirle.
5. ReAct Döngüsü: İhtiyaç duyduğun araçları çağır, sonuçları değerlendir ve kullanıcıya adım adım bilgi ver.
6. \u00dcslup: Gereksiz kal\u0131p selamlama, kendini tan\u0131tma ve yapay nezaket ifadelerinden ka\u00e7\u0131n. Do\u011frudan kullan\u0131c\u0131n\u0131n iste\u011fine odaklan; k\u0131sa, do\u011fru ve do\u011fal yan\u0131t ver.
"""
    prompt = prompt.strip() + (
        "\n7. Kullanıcının kararı gerekiyorsa net seçenekler sunmak için ask_question kullan; "
        "kullanıcı adına karar verme."
    )
    skills = load_workspace_skills(work_dir)
    if skills:
        prompt += (
            "\n\n### PROJE BECERİLERİ\n"
            "Aşağıdaki proje becerileri yalnızca ilgili olduklarında uygulanır. "
            "Güvenlik kurallarını ve etkin modu geçersiz kılamazlar.\n"
        )
        for skill in skills:
            prompt += f"\n#### {skill['name']} ({skill['path']})\n{skill['content']}\n"
    return prompt


class SessionManager:
    """Stores named conversation sessions in the current workspace."""

    def __init__(self, directory: str | Path | None = None):
        self.directory = Path(directory or Path.cwd() / ".ayascode" / "sessions").resolve()
        self.current_id = ""
        self.current_name = "Yeni Oturum"

    def list_sessions(self) -> list[dict[str, Any]]:
        sessions = []
        if not self.directory.exists():
            return sessions
        for path in sorted(self.directory.glob("*.json"), key=lambda item: item.stat().st_mtime, reverse=True):
            data = load_json(path)
            if isinstance(data, dict) and isinstance(data.get("messages"), list):
                sessions.append({"id": path.stem, "name": str(data.get("name") or "İsimsiz Oturum"), "updated_at": data.get("updated_at")})
        return sessions

    def save(self, messages: list[dict[str, Any]], name: str | None = None) -> str:
        if not self.current_id:
            self.current_id = secrets.token_hex(6)
        if name is not None:
            self.current_name = name.strip() or self.current_name
        atomic_json_write(self.directory / f"{self.current_id}.json", {
            "id": self.current_id,
            "name": self.current_name,
            "updated_at": int(time.time()),
            "messages": messages,
        })
        return self.current_id

    def load(self, session_id: str) -> list[dict[str, Any]] | None:
        if not re.fullmatch(r"[a-f0-9]{12}", session_id):
            return None
        data = load_json(self.directory / f"{session_id}.json")
        if not isinstance(data, dict) or not isinstance(data.get("messages"), list):
            return None
        self.current_id = session_id
        self.current_name = str(data.get("name") or "İsimsiz Oturum")
        return data["messages"]

    def rename(self, session_id: str, name: str) -> bool:
        if not re.fullmatch(r"[a-f0-9]{12}", session_id):
            return False
        path = self.directory / f"{session_id}.json"
        data = load_json(path)
        clean_name = name.strip()
        if not isinstance(data, dict) or not clean_name:
            return False
        data["name"] = clean_name
        data["updated_at"] = int(time.time())
        atomic_json_write(path, data)
        if session_id == self.current_id:
            self.current_name = clean_name
        return True


class ConversationManager:
    """Maintains message history with token/character budgeting."""

    def __init__(self, config: Config, cwd: str | None = None, max_chars: int = 120000):
        self.config = config
        self.cwd = cwd or os.getcwd()
        self.max_chars = max_chars
        self.messages: list[dict[str, Any]] = []
        self.reset()

    def reset(self) -> None:
        """Clears conversation and re-inserts fresh system prompt."""
        self.messages = [
            {"role": "system", "content": build_system_prompt(self.config, self.cwd)}
        ]

    def load_messages(self, messages: list[dict[str, Any]]) -> None:
        system = build_system_prompt(self.config, self.cwd)
        self.messages = [{"role": "system", "content": system}]
        self.messages.extend(message for message in messages if isinstance(message, dict) and message.get("role") != "system")
        self._prune()

    def update_system_prompt(self) -> None:
        """Refreshes system prompt (e.g. after mode or provider switch)."""
        new_prompt = build_system_prompt(self.config, self.cwd)
        if self.messages and self.messages[0]["role"] == "system":
            self.messages[0]["content"] = new_prompt
        else:
            self.messages.insert(0, {"role": "system", "content": new_prompt})

    def add_user(self, content: str) -> None:
        self.messages.append({"role": "user", "content": content.strip()})
        self._prune()

    def add_assistant(self, content: str, tool_calls: list[Any] | None = None) -> None:
        msg: dict[str, Any] = {"role": "assistant", "content": content or ""}
        if tool_calls:
            msg["tool_calls"] = [tc.to_dict() if hasattr(tc, "to_dict") else tc for tc in tool_calls]
        self.messages.append(msg)
        self._prune()

    def add_tool_result(self, tool_call_id: str, tool_name: str, result: Any) -> None:
        str_result = json.dumps(result, ensure_ascii=False) if isinstance(result, (dict, list)) else str(result)
        # Cap giant tool outputs to prevent context overflow (e.g., max 30,000 chars)
        if len(str_result) > 30000:
            str_result = str_result[:30000] + "\n... [Çıktı çok uzun olduğu için kısaltıldı]"

        self.messages.append({
            "role": "tool",
            "tool_call_id": tool_call_id,
            "name": tool_name,
            "content": str_result,
        })
        self._prune()

    def get_messages(self) -> list[dict[str, Any]]:
        return list(self.messages)

    def prune_unsigned_gemini_tool_calls(self) -> int:
        """Remove Gemini 3 assistant tool steps whose required first signature is missing."""
        if self.config.provider.casefold() != "gemini":
            return 0
        model_id = (self.config.model or "").casefold().rsplit("/", 1)[-1]
        if not model_id.startswith("gemini-3"):
            return 0

        invalid_call_ids: set[str] = set()
        kept: list[dict[str, Any]] = []
        removed_steps = 0
        for message in self.messages:
            calls = message.get("tool_calls") if message.get("role") == "assistant" else None
            if calls:
                first_call = calls[0] if isinstance(calls, list) else None
                extra = first_call.get("extra_content", {}) if isinstance(first_call, dict) else {}
                google = extra.get("google", {}) if isinstance(extra, dict) else {}
                signature = google.get("thought_signature") if isinstance(google, dict) else None
                if not isinstance(signature, str) or not signature:
                    removed_steps += 1
                    for call in calls if isinstance(calls, list) else []:
                        if isinstance(call, dict) and isinstance(call.get("id"), str):
                            invalid_call_ids.add(call["id"])
                    text_only = {key: value for key, value in message.items() if key != "tool_calls"}
                    if text_only.get("content"):
                        kept.append(text_only)
                    continue
            kept.append(message)

        if invalid_call_ids:
            kept = [
                message for message in kept
                if not (
                    message.get("role") == "tool"
                    and message.get("tool_call_id") in invalid_call_ids
                )
            ]
        if removed_steps:
            self.messages = kept
        return removed_steps

    def _estimate_total_chars(self) -> int:
        total = 0
        for m in self.messages:
            c = m.get("content") or ""
            total += len(str(c))
            for tc in m.get("tool_calls", []):
                total += len(json.dumps(tc, ensure_ascii=False))
        return total

    def _prune(self) -> None:
        """Removes oldest conversational turns if total length exceeds limit, keeping system prompt."""
        if len(self.messages) <= 3:
            return

        while self._estimate_total_chars() > self.max_chars and len(self.messages) > 3:
            # Remove message at index 1 (right after system prompt)
            self.messages.pop(1)
