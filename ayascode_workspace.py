#!/usr/bin/env python3
"""AyasCode workspace — workspace file operations, backups, diffs, search, and tool execution.
Zero external dependencies.
"""

from __future__ import annotations

import html
import ipaddress
import os
import pathlib
import re
import socket
from html.parser import HTMLParser
from typing import Any, Callable
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, quote_plus, unquote, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from ayascode_base import (
    atomic_json_write,
    backup_file,
    format_diff,
    is_safe_workspace_path,
    load_json,
)
from ayascode_sandbox import run_command


DEFAULT_IGNORE_DIRS = {
    ".git",
    "__pycache__",
    ".ayascode",
    ".forcecode",
    "node_modules",
    ".venv",
    "venv",
    ".idea",
    ".vscode",
}


def read_file(path: str, start_line: int = 1, end_line: int = 800) -> dict[str, Any]:
    """Reads a file with line-number windowing and UTF-8 safety."""
    target = pathlib.Path(path).resolve()
    if not target.exists():
        return {"success": False, "error": f"Dosya bulunamadı: {path}"}
    if not target.is_file():
        return {"success": False, "error": f"Belirtilen yol bir dosya değil: {path}"}

    # Path safety check
    safe, reason = is_safe_workspace_path(target)
    if not safe:
        return {"success": False, "error": reason}

    try:
        with open(target, "r", encoding="utf-8", errors="replace") as f:
            lines = f.readlines()
    except Exception as e:
        return {"success": False, "error": f"Dosya okunamadı: {e}"}

    total_lines = len(lines)
    s_line = max(1, start_line)
    e_line = min(total_lines, max(s_line, end_line))

    # 1-indexed slice
    selected_lines = lines[s_line - 1 : e_line]
    formatted_content = "".join(
        f"{idx}: {line}" for idx, line in enumerate(selected_lines, start=s_line)
    )

    return {
        "success": True,
        "path": str(target),
        "total_lines": total_lines,
        "start_line": s_line,
        "end_line": e_line,
        "content": formatted_content,
    }


def write_file(path: str, content: str, mode: str = "build") -> dict[str, Any]:
    """Writes content to a file. Blocked in plan mode. Creates automatic backup if file exists."""
    if mode == "plan":
        return {
            "success": False,
            "error": "[PLAN MODU ENGELİ] write_file işlemi plan modunda yasaktır. Dosya oluşturmak/değiştirmek için 'build' moduna geçiniz.",
        }

    target = pathlib.Path(path).resolve()
    safe, reason = is_safe_workspace_path(target)
    if not safe:
        return {"success": False, "error": reason}

    backup_path = None
    if target.exists():
        backup_path = backup_file(target)

    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        with open(target, "w", encoding="utf-8") as f:
            f.write(content)

        return {
            "success": True,
            "path": str(target),
            "bytes_written": len(content.encode("utf-8")),
            "backup": str(backup_path) if backup_path else None,
        }
    except Exception as e:
        return {"success": False, "error": f"Dosya yazılamadı: {e}"}


def replace_text(
    path: str,
    old_text: str,
    new_text: str,
    mode: str = "build",
) -> dict[str, Any]:
    """Replaces unique text chunk in a file. Blocked in plan mode. Automatic backup."""
    if mode == "plan":
        return {
            "success": False,
            "error": "[PLAN MODU ENGELİ] replace_text işlemi plan modunda yasaktır. Dosya düzenlemek için 'build' moduna geçiniz.",
        }

    target = pathlib.Path(path).resolve()
    if not target.exists() or not target.is_file():
        return {"success": False, "error": f"Düzenlenecek dosya bulunamadı: {path}"}

    safe, reason = is_safe_workspace_path(target)
    if not safe:
        return {"success": False, "error": reason}

    try:
        with open(target, "r", encoding="utf-8", errors="replace") as f:
            content = f.read()
    except Exception as e:
        return {"success": False, "error": f"Dosya okunamadı: {e}"}

    occurrences = content.count(old_text)
    if occurrences == 0:
        return {
            "success": False,
            "error": "Değiştirilmek istenen 'old_text' içerikte bulunamadı. Lütfen dosyanın güncel içeriğini kontrol edin.",
        }
    if occurrences > 1:
        return {
            "success": False,
            "error": f"'old_text' dosya içinde {occurrences} defa geçiyor. Belirsizliği önlemek için daha benzersiz bir bağlam seçiniz.",
        }

    # Backup before modification
    backup_path = backup_file(target)
    modified = content.replace(old_text, new_text, 1)

    try:
        with open(target, "w", encoding="utf-8") as f:
            f.write(modified)

        diff = format_diff(content, modified, target.name)
        return {
            "success": True,
            "path": str(target),
            "diff": diff,
            "backup": str(backup_path) if backup_path else None,
        }
    except Exception as e:
        return {"success": False, "error": f"Değişiklik kaydedilemedi: {e}"}


def list_files(
    directory: str = ".",
    recursive: bool = False,
    max_depth: int = 2,
) -> dict[str, Any]:
    """Lists files and directories in workspace, filtering noise."""
    base = pathlib.Path(directory).resolve()
    if not base.exists() or not base.is_dir():
        return {"success": False, "error": f"Dizin bulunamadı: {directory}"}

    items = []
    try:
        if not recursive:
            for entry in sorted(base.iterdir()):
                if entry.name in DEFAULT_IGNORE_DIRS:
                    continue
                items.append({
                    "name": entry.name,
                    "path": str(entry.relative_to(base)),
                    "is_dir": entry.is_dir(),
                    "size": entry.stat().st_size if entry.is_file() else None,
                })
        else:
            base_depth = len(base.parts)
            for root, dirs, files in os.walk(base):
                # Filter ignore dirs in-place
                dirs[:] = [d for d in dirs if d not in DEFAULT_IGNORE_DIRS]
                current_depth = len(pathlib.Path(root).parts) - base_depth
                if current_depth >= max_depth:
                    dirs.clear()

                rel_root = pathlib.Path(root).relative_to(base)
                for d in dirs:
                    p = rel_root / d
                    items.append({"name": d, "path": str(p), "is_dir": True, "size": None})
                for f in files:
                    p = rel_root / f
                    full_p = base / p
                    items.append({
                        "name": f,
                        "path": str(p),
                        "is_dir": False,
                        "size": full_p.stat().st_size if full_p.exists() else None,
                    })

        return {
            "success": True,
            "directory": str(base),
            "total_items": len(items),
            "items": items[:200],  # safety cap
        }
    except Exception as e:
        return {"success": False, "error": f"Dizin listelenirken hata oluştu: {e}"}


def search_text(
    query: str,
    directory: str = ".",
    extension: str | None = None,
    is_regex: bool = False,
) -> dict[str, Any]:
    """Searches workspace files for text matches or regular expressions."""
    base = pathlib.Path(directory).resolve()
    if not base.exists() or not base.is_dir():
        return {"success": False, "error": f"Arama dizini bulunamadı: {directory}"}

    pattern = None
    if is_regex:
        try:
            pattern = re.compile(query)
        except Exception as e:
            return {"success": False, "error": f"Geçersiz regex deseni: {e}"}

    matches = []
    total_matches = 0
    cap = 50

    for root, dirs, files in os.walk(base):
        dirs[:] = [d for d in dirs if d not in DEFAULT_IGNORE_DIRS]
        for file in files:
            if extension and not file.endswith(extension):
                continue

            file_path = pathlib.Path(root) / file
            # Skip large files (> 2MB)
            try:
                if file_path.stat().st_size > 2 * 1024 * 1024:
                    continue
                with open(file_path, "r", encoding="utf-8", errors="ignore") as f:
                    for line_num, line in enumerate(f, 1):
                        matched = False
                        if pattern:
                            if pattern.search(line):
                                matched = True
                        else:
                            if query.lower() in line.lower():
                                matched = True

                        if matched:
                            total_matches += 1
                            if len(matches) < cap:
                                matches.append({
                                    "file": str(file_path.relative_to(base)),
                                    "line": line_num,
                                    "snippet": line.strip()[:200],
                                })
            except Exception:
                continue

    return {
        "success": True,
        "query": query,
        "total_matches": total_matches,
        "matches": matches,
    }


MAX_WEB_BYTES = 50 * 1024


def _validate_public_url(url: str) -> str | None:
    try:
        parsed = urlsplit(url)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            return "Yalnızca geçerli HTTP/HTTPS adresleri kullanılabilir."
        if parsed.username or parsed.password:
            return "Kimlik bilgisi içeren adreslere izin verilmiyor."
        addresses = socket.getaddrinfo(parsed.hostname, parsed.port or (443 if parsed.scheme == "https" else 80))
        for address in addresses:
            ip = ipaddress.ip_address(address[4][0])
            if not ip.is_global:
                return "Yerel veya özel ağ adreslerine erişim engellendi."
        return None
    except (ValueError, OSError, socket.gaierror):
        return "Adres çözümlenemedi veya geçersiz."


class _SafeRedirectHandler(HTTPRedirectHandler):
    def redirect_request(self, req: Request, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> Request | None:
        error = _validate_public_url(newurl)
        if error:
            raise URLError(error)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class _TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.hidden_depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in {"script", "style", "noscript", "svg"}:
            self.hidden_depth += 1
        elif tag in {"p", "div", "br", "li", "h1", "h2", "h3", "tr"} and not self.hidden_depth:
            self.parts.append("\\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in {"script", "style", "noscript", "svg"} and self.hidden_depth:
            self.hidden_depth -= 1
        elif tag in {"p", "div", "li", "h1", "h2", "h3", "tr"} and not self.hidden_depth:
            self.parts.append("\\n")

    def handle_data(self, data: str) -> None:
        if not self.hidden_depth:
            text = " ".join(data.split())
            if text:
                self.parts.append(text)


class _SearchResultParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.results: list[dict[str, str]] = []
        self._active: dict[str, str] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = dict(attrs)
        if tag == "a" and "result__a" in (values.get("class") or "").split() and values.get("href"):
            self._active = {"title": "", "url": values["href"] or ""}

    def handle_data(self, data: str) -> None:
        if self._active is not None:
            self._active["title"] += data

    def handle_endtag(self, tag: str) -> None:
        if tag == "a" and self._active is not None:
            self._active["title"] = " ".join(self._active["title"].split())
            self.results.append(self._active)
            self._active = None


def _http_get(url: str) -> tuple[bytes | None, str | None, int | None]:
    error = _validate_public_url(url)
    if error:
        return None, error, None
    request = Request(url, headers={"User-Agent": "AyasCode/1.0 (+https; web tools)", "Accept": "text/html,application/xhtml+xml,text/plain"})
    try:
        with build_opener(_SafeRedirectHandler).open(request, timeout=10) as response:
            content_type = response.headers.get_content_type()
            if content_type not in {"text/html", "application/xhtml+xml", "text/plain"}:
                return None, f"Desteklenmeyen içerik türü: {content_type}", response.status
            chunks = bytearray()
            while len(chunks) <= MAX_WEB_BYTES:
                chunk = response.read(min(8192, MAX_WEB_BYTES + 1 - len(chunks)))
                if not chunk:
                    break
                chunks.extend(chunk)
            return bytes(chunks), None, response.status
    except HTTPError as exc:
        return None, f"HTTP hatası: {exc.code}", exc.code
    except (URLError, TimeoutError, OSError, ValueError) as exc:
        return None, f"Web isteği başarısız: {exc}", None


def web_fetch(url: str) -> dict[str, Any]:
    body, error, status = _http_get(url)
    if error:
        return {"success": False, "error": error, "status": status}
    if body is None:
        return {"success": False, "error": "Yanıt içeriği alınamadı."}
    truncated = len(body) > MAX_WEB_BYTES
    source = body[:MAX_WEB_BYTES].decode("utf-8", errors="replace")
    parser = _TextExtractor()
    try:
        parser.feed(source)
        content = re.sub(r"[ \\t]+", " ", "".join(parser.parts))
        content = re.sub(r"\\n{3,}", "\\n\\n", content).strip()
    except Exception:
        content = html.unescape(re.sub(r"<[^>]+>", " ", source)).strip()
    return {"success": True, "status": status, "url": url, "content": content[:MAX_WEB_BYTES], "truncated": truncated}


def web_search(query: str, limit: int = 5) -> dict[str, Any]:
    if not query.strip():
        return {"success": False, "error": "Arama sorgusu boş olamaz."}
    url = "https://html.duckduckgo.com/html/?q=" + quote_plus(query.strip())
    body, error, status = _http_get(url)
    if error:
        return {"success": False, "error": error, "status": status}
    parser = _SearchResultParser()
    parser.feed((body or b"")[:MAX_WEB_BYTES].decode("utf-8", errors="replace"))
    results = []
    for item in parser.results:
        target = item["url"]
        if target.startswith("/l/?"):
            target = parse_qs(urlsplit(target).query).get("uddg", [target])[0]
        if item["title"] and target.startswith(("http://", "https://")):
            results.append({"title": item["title"], "url": unquote(target)})
        if len(results) >= max(1, min(int(limit), 10)):
            break
    return {"success": True, "query": query, "results": results}


def todo_write(items: list[dict[str, Any]], path: str = ".ayascode/todos.json") -> dict[str, Any]:
    if not isinstance(items, list):
        return {"success": False, "error": "Görevler bir liste olmalıdır."}
    normalized = []
    seen: set[str] = set()
    for item in items:
        if not isinstance(item, dict):
            return {"success": False, "error": "Her görev nesne olmalıdır."}
        task_id = str(item.get("id", "")).strip()
        content = str(item.get("content", "")).strip()
        status = str(item.get("status", "pending")).strip()
        if not task_id or not content or status not in {"pending", "in_progress", "completed"}:
            return {"success": False, "error": "Her görev id, content ve geçerli status içermelidir."}
        if task_id in seen:
            return {"success": False, "error": f"Yinelenen görev kimliği: {task_id}"}
        seen.add(task_id)
        normalized.append({"id": task_id, "content": content, "status": status})
    target = pathlib.Path(path).resolve()
    workspace = pathlib.Path.cwd().resolve()
    try:
        target.relative_to(workspace)
    except ValueError:
        return {"success": False, "error": "Görev dosyası çalışma alanı dışına yazılamaz."}
    safe, reason = is_safe_workspace_path(target)
    if not safe:
        return {"success": False, "error": reason}
    try:
        atomic_json_write(target, {"todos": normalized})
        return {"success": True, "path": str(target), "todos": normalized}
    except OSError as exc:
        return {"success": False, "error": f"Görev listesi kaydedilemedi: {exc}"}


def read_todos(path: str = ".ayascode/todos.json") -> dict[str, Any]:
    """Reads the workspace todo list while keeping the path inside the project."""
    target = pathlib.Path(path).resolve()
    workspace = pathlib.Path.cwd().resolve()
    try:
        target.relative_to(workspace)
    except ValueError:
        return {"success": False, "error": "G\u00f6rev dosyas\u0131 \u00e7al\u0131\u015fma alan\u0131 d\u0131\u015f\u0131nda."}
    safe, reason = is_safe_workspace_path(target)
    if not safe:
        return {"success": False, "error": reason}
    if not target.exists():
        return {"success": True, "path": str(target), "todos": []}
    data = load_json(target, default=None)
    items = data.get("todos") if isinstance(data, dict) else None
    if not isinstance(items, list):
        return {"success": False, "error": "G\u00f6rev dosyas\u0131n\u0131n bi\u00e7imi ge\u00e7ersiz."}
    valid = [
        item for item in items[:100]
        if isinstance(item, dict)
        and str(item.get("status", "")) in {"pending", "in_progress", "completed"}
        and str(item.get("content", "")).strip()
    ]
    return {"success": True, "path": str(target), "todos": valid}


def ask_question(
    question: str,
    options: list[Any],
    handler: Callable[[str, list[dict[str, str]]], str | None] | None = None,
) -> dict[str, Any]:
    """Asks the user to choose from a small, validated set of options."""
    clean_question = str(question or "").strip()
    if not clean_question or len(clean_question) > 1000:
        return {"success": False, "error": "Soru boş olamaz ve 1000 karakteri aşamaz."}
    if not isinstance(options, list) or not 2 <= len(options) <= 8:
        return {"success": False, "error": "Soru için 2 ile 8 arasında seçenek sağlayın."}

    normalized: list[dict[str, str]] = []
    seen: set[str] = set()
    for item in options:
        if isinstance(item, str):
            label, description = item.strip(), ""
        elif isinstance(item, dict):
            label = str(item.get("label", "")).strip()
            description = str(item.get("description", "")).strip()
        else:
            return {"success": False, "error": "Her seçenek metin veya label/description nesnesi olmalı."}
        if not label or len(label) > 120 or label.casefold() in seen:
            return {"success": False, "error": "Seçenek etiketleri boş, yinelenen veya 120 karakterden uzun olamaz."}
        seen.add(label.casefold())
        normalized.append({"label": label, "description": description[:240]})

    if handler is None:
        return {"success": False, "error": "Bu soru etkileşimli kullanıcı seçimi gerektiriyor."}
    try:
        answer = handler(clean_question, normalized)
    except (KeyboardInterrupt, EOFError):
        answer = None
    except Exception as exc:
        return {"success": False, "error": f"Kullanıcı seçimi alınamadı: {exc}"}
    if answer is None:
        return {"success": False, "cancelled": True, "error": "Kullanıcı soruyu iptal etti."}
    clean_answer = str(answer).strip()
    if clean_answer.casefold() not in seen:
        return {"success": False, "error": "Seçilen yanıt soru seçenekleri arasında bulunamadı."}
    return {"success": True, "question": clean_question, "answer": clean_answer}


def get_tool_definitions() -> list[dict[str, Any]]:
    """Returns OpenAI/Anthropic compatible function tool schemas."""
    return [
        {
            "name": "read_file",
            "description": "Bir dosyanın belirli satır aralığını okur. Satır numaralarıyla döndürür.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Okunacak dosyanın yolu."},
                    "start_line": {"type": "integer", "description": "Başlangıç satır numarası (1-indexed).", "default": 1},
                    "end_line": {"type": "integer", "description": "Bitiş satır numarası.", "default": 800},
                },
                "required": ["path"],
            },
        },
        {
            "name": "write_file",
            "description": "Belirtilen dosyayı oluşturur veya içeriğini tamamen yeniler. Plan modunda engellenir. Otomatik yedek alır.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Yazılacak dosyanın yolu."},
                    "content": {"type": "string", "description": "Dosyaya yazılacak içerik."},
                },
                "required": ["path", "content"],
            },
        },
        {
            "name": "replace_text",
            "description": "Dosyadaki belirli bir metin bloğunu yenisiyle değiştirir. Plan modunda engellenir. Otomatik yedek alır.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Düzenlenecek dosyanın yolu."},
                    "old_text": {"type": "string", "description": "Değiştirilecek mevcut metin (tam eşleşmeli)."},
                    "new_text": {"type": "string", "description": "Yerine konulacak yeni metin."},
                },
                "required": ["path", "old_text", "new_text"],
            },
        },
        {
            "name": "list_files",
            "description": "Çalışma alanındaki dosya ve dizinleri listeler.",
            "parameters": {
                "type": "object",
                "properties": {
                    "directory": {"type": "string", "description": "Listelenecek dizin.", "default": "."},
                    "recursive": {"type": "boolean", "description": "Alt dizinleri yinelemeli tara.", "default": False},
                    "max_depth": {"type": "integer", "description": "Maksimum derinlik.", "default": 2},
                },
            },
        },
        {
            "name": "search_text",
            "description": "Dosya içeriklerinde metin veya regex araması yapar.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Aranacak kelime veya regex deseni."},
                    "directory": {"type": "string", "description": "Aramanın yapılacağı dizin.", "default": "."},
                    "extension": {"type": "string", "description": "Filtrelenecek dosya uzantısı (örn: '.py')."},
                    "is_regex": {"type": "boolean", "description": "Regex araması mı?", "default": False},
                },
                "required": ["query"],
            },
        },
        {
            "name": "todo_write",
            "description": "Görev listesini pending, in_progress veya completed durumlarıyla günceller. Plan modunda kullanılabilir.",
            "parameters": {
                "type": "object",
                "properties": {
                    "items": {"type": "array", "items": {"type": "object", "properties": {"id": {"type": "string"}, "content": {"type": "string"}, "status": {"type": "string", "enum": ["pending", "in_progress", "completed"]}}, "required": ["id", "content", "status"]}},
                    "path": {"type": "string", "description": "Görev dosyasının çalışma alanı içindeki yolu.", "default": ".ayascode/todos.json"},
                },
                "required": ["items"],
            },
        },
        {
            "name": "ask_question",
            "description": "Kullanıcıya bir karar sorar ve seçeneklerden birini seçmesini ister. Plan modunda da kullanılabilir.",
            "parameters": {
                "type": "object",
                "properties": {
                    "question": {"type": "string", "description": "Kullanıcıya gösterilecek kısa soru."},
                    "options": {
                        "type": "array",
                        "minItems": 2,
                        "maxItems": 8,
                        "items": {
                            "type": "object",
                            "properties": {"label": {"type": "string"}, "description": {"type": "string"}},
                            "required": ["label"],
                        },
                    },
                },
                "required": ["question", "options"],
            },
        },
        {
            "name": "web_fetch",
            "description": "Genel erişime açık HTTP/HTTPS sayfasını metin olarak okur (en fazla 50 KB).",
            "parameters": {"type": "object", "properties": {"url": {"type": "string", "description": "Okunacak sayfanın adresi."}}, "required": ["url"]},
        },
        {
            "name": "web_search",
            "description": "Web'de DuckDuckGo HTML üzerinden arama yapar.",
            "parameters": {"type": "object", "properties": {"query": {"type": "string", "description": "Arama sorgusu."}, "limit": {"type": "integer", "description": "En fazla 10 sonuç.", "default": 5}}, "required": ["query"]},
        },
        {
            "name": "run_command",
            "description": "Terminalde komut çalıştırır. Plan modunda yalnızca güvenli salt-okunur inceleme komutlarına izin verilir.",
            "parameters": {
                "type": "object",
                "properties": {
                    "command": {"type": "string", "description": "Çalıştırılacak terminal komutu."},
                    "timeout": {"type": "integer", "description": "Saniye cinsinden zaman aşımı.", "default": 60},
                },
                "required": ["command"],
            },
        },
    ]


def execute_tool(
    name: str,
    args: dict[str, Any],
    mode: str = "build",
    ask_question_handler: Callable[[str, list[dict[str, str]]], str | None] | None = None,
) -> dict[str, Any]:
    """Dispatches tool call to corresponding workspace or sandbox function."""
    name_clean = name.strip().lower()
    if name_clean == "read_file":
        return read_file(
            path=str(args.get("path", "")),
            start_line=int(args.get("start_line", 1)),
            end_line=int(args.get("end_line", 800)),
        )
    elif name_clean == "write_file":
        return write_file(
            path=str(args.get("path", "")),
            content=str(args.get("content", "")),
            mode=mode,
        )
    elif name_clean == "replace_text":
        return replace_text(
            path=str(args.get("path", "")),
            old_text=str(args.get("old_text", "")),
            new_text=str(args.get("new_text", "")),
            mode=mode,
        )
    elif name_clean == "list_files":
        return list_files(
            directory=str(args.get("directory", ".")),
            recursive=bool(args.get("recursive", False)),
            max_depth=int(args.get("max_depth", 2)),
        )
    elif name_clean == "search_text":
        return search_text(
            query=str(args.get("query", "")),
            directory=str(args.get("directory", ".")),
            extension=args.get("extension"),
            is_regex=bool(args.get("is_regex", False)),
        )
    elif name_clean == "todo_write":
        return todo_write(items=args.get("items", []), path=str(args.get("path", ".ayascode/todos.json")))
    elif name_clean == "ask_question":
        return ask_question(
            question=str(args.get("question", "")),
            options=args.get("options", []),
            handler=ask_question_handler,
        )
    elif name_clean == "web_fetch":
        return web_fetch(url=str(args.get("url", "")))
    elif name_clean == "web_search":
        return web_search(query=str(args.get("query", "")), limit=int(args.get("limit", 5)))
    elif name_clean == "run_command":
        return run_command(
            command=str(args.get("command", "")),
            timeout=int(args.get("timeout", 60)),
            mode=mode,
        )
    else:
        return {"success": False, "error": f"Bilinmeyen araç: '{name}'"}
