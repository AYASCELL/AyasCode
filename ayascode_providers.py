#!/usr/bin/env python3
"""AyasCode providers — HTTP client for OpenAI, Anthropic, Gemini, Ollama, and Custom endpoints.
Full SSE streaming and tool calling support with zero external dependencies (pure standard library urllib).
"""

from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Callable

from ayascode_base import extract_json_from_text
from ayascode_config import Config, PROVIDERS


class ProviderError(Exception):
    """Raised when an LLM provider request fails."""
    def __init__(self, message: str, status_code: int | None = None):
        super().__init__(message)
        self.status_code = status_code


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: dict[str, Any]
    extra_content: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        result = {
            "id": self.id,
            "type": "function",
            "function": {
                "name": self.name,
                "arguments": json.dumps(self.arguments, ensure_ascii=False),
            },
        }
        if self.extra_content is not None:
            result["extra_content"] = self.extra_content
        return result


def _merge_dict_values(target: dict[str, Any], source: dict[str, Any]) -> None:
    """Merge nested streaming metadata without discarding previously received fields."""
    for key, value in source.items():
        current = target.get(key)
        if isinstance(current, dict) and isinstance(value, dict):
            _merge_dict_values(current, value)
        else:
            target[key] = value


@dataclass
class ModelResponse:
    text: str
    tool_calls: list[ToolCall] = field(default_factory=list)
    finish_reason: str = "stop"
    duration: float = 0.0


def format_tools_for_openai(tools: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Transforms tools into OpenAI function calling schema."""
    result = []
    for t in tools:
        result.append({
            "type": "function",
            "function": {
                "name": t["name"],
                "description": t.get("description", ""),
                "parameters": t.get("parameters", {"type": "object", "properties": {}}),
            },
        })
    return result


def format_tools_for_anthropic(tools: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Transforms tools into Anthropic tool schema."""
    result = []
    for t in tools:
        result.append({
            "name": t["name"],
            "description": t.get("description", ""),
            "input_schema": t.get("parameters", {"type": "object", "properties": {}}),
        })
    return result


class BaseProvider:
    def __init__(self, config: Config):
        self.config = config

    def chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        on_text: Callable[[str], None] | None = None,
    ) -> ModelResponse:
        raise NotImplementedError

    def test_connection(self) -> tuple[bool, str, float]:
        """Tests provider connectivity and returns (success, message, latency_seconds)."""
        start = time.time()
        try:
            resp = self.chat([{"role": "user", "content": "ping"}], tools=None)
            latency = round(time.time() - start, 2)
            msg = resp.text.strip()[:100] or "Bağlantı başarılı (yanıt alındı)."
            return True, msg, latency
        except Exception as e:
            latency = round(time.time() - start, 2)
            return False, str(e), latency


class OpenAICompatibleProvider(BaseProvider):
    """Handles OpenAI, Google Gemini (via OpenAI-compatible endpoint), Ollama, and Custom servers."""

    def _execute_request_with_retry(self, req: urllib.request.Request, retries: int = 2) -> urllib.request.addinfourl:
        last_err = None
        for attempt in range(retries + 1):
            try:
                return urllib.request.urlopen(req, timeout=120)
            except urllib.error.HTTPError as e:
                last_err = e
                # Retry on rate limit (429) or server errors (500, 502, 503, 504)
                if e.code in {429, 500, 502, 503, 504} and attempt < retries:
                    wait_time = (2 ** attempt) + 0.5
                    time.sleep(wait_time)
                    continue
                error_body = ""
                try:
                    error_body = e.read().decode("utf-8", errors="replace")
                    parsed = json.loads(error_body)
                    if "error" in parsed:
                        err_obj = parsed["error"]
                        if isinstance(err_obj, dict):
                            err_msg = err_obj.get("message") or str(err_obj)
                        else:
                            err_msg = str(err_obj)
                        error_body = str(err_msg)
                except Exception:
                    pass
                raise ProviderError(f"HTTP {e.code}: {error_body or e.reason}", status_code=e.code)
            except urllib.error.URLError as e:
                last_err = e
                if attempt < retries:
                    time.sleep(1.0)
                    continue
                raise ProviderError(f"Ağ bağlantı hatası: {e.reason}")
            except Exception as e:
                raise ProviderError(f"Beklenmeyen istek hatası: {e}")

        raise ProviderError(f"İstek başarısız oldu: {last_err}")

    def chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        on_text: Callable[[str], None] | None = None,
    ) -> ModelResponse:
        api_key = self.config.get_api_key()
        prov_info = PROVIDERS.get(self.config.provider, {})

        if prov_info.get("key", True) and not api_key:
            env_var = prov_info.get("env", "")
            aliases = prov_info.get("env_aliases", []) or []
            env_hint = env_var
            if aliases:
                env_hint = f"{env_var} (veya {', '.join(aliases)})" if env_var else ", ".join(aliases)
            raise ProviderError(
                f"'{self.config.provider}' için API anahtarı bulunamadı!\n"
                f"Lütfen '/key <anahtarınız>' komutuyla kaydedin veya '{env_hint}' ortam değişkenini tanımlayın."
            )

        base = self.config.active_url.rstrip("/")
        if base.endswith("/chat/completions"):
            endpoint = base
        else:
            endpoint = f"{base}/chat/completions"

        headers = {
            "Content-Type": "application/json",
            "User-Agent": "AyasCode-CLI/1.0",
        }
        if "headers" in prov_info:
            headers.update(prov_info["headers"])

        if self.config.provider == "openrouter" or "openrouter.ai" in endpoint:
            headers["HTTP-Referer"] = "https://ayascode.local"
            headers["X-Title"] = "AyasCode"

        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"

        # Clean messages for OpenAI format
        formatted_messages = []
        for msg in messages:
            formatted_messages.append(msg)

        payload: dict[str, Any] = {
            "model": self.config.model,
            "messages": formatted_messages,
            "stream": True,
        }

        if tools:
            payload["tools"] = format_tools_for_openai(tools)
            payload["tool_choice"] = "auto"

        req_data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(endpoint, data=req_data, headers=headers, method="POST")

        start_time = time.time()
        response_stream = self._execute_request_with_retry(req)

        full_text = ""
        tool_call_chunks: dict[int, dict[str, Any]] = {}
        finish_reason = "stop"

        try:
            for line_bytes in response_stream:
                line = line_bytes.decode("utf-8", errors="replace").strip()
                if not line or not line.startswith("data:"):
                    continue

                raw_data = line[5:].strip()
                if raw_data == "[DONE]":
                    break

                try:
                    chunk = json.loads(raw_data)
                except Exception:
                    continue

                choices = chunk.get("choices") or []
                if not choices:
                    continue

                delta = choices[0].get("delta", {})
                if "content" in delta and delta["content"]:
                    content_part = delta["content"]
                    full_text += content_part
                    if on_text:
                        on_text(content_part)

                if "tool_calls" in delta and delta["tool_calls"]:
                    for tc in delta["tool_calls"]:
                        idx = tc.get("index", 0)
                        if idx not in tool_call_chunks:
                            tool_call_chunks[idx] = {
                                "id": tc.get("id", f"call_{idx}_{int(time.time())}"),
                                "name": "",
                                "arguments": "",
                                "extra_content": {},
                            }
                        if tc.get("id"):
                            tool_call_chunks[idx]["id"] = tc["id"]
                        fn = tc.get("function", {})
                        if fn.get("name"):
                            tool_call_chunks[idx]["name"] += fn["name"]
                        if fn.get("arguments"):
                            tool_call_chunks[idx]["arguments"] += fn["arguments"]
                        extra_content = tc.get("extra_content")
                        if isinstance(extra_content, dict):
                            _merge_dict_values(tool_call_chunks[idx]["extra_content"], extra_content)

                if choices[0].get("finish_reason"):
                    finish_reason = choices[0]["finish_reason"]

        finally:
            response_stream.close()

        # Reconstruct parsed tool calls
        final_tool_calls: list[ToolCall] = []
        for idx in sorted(tool_call_chunks.keys()):
            tc_data = tool_call_chunks[idx]
            call_id = tc_data["id"]
            call_name = tc_data["name"]
            raw_args = tc_data["arguments"]

            parsed_args = extract_json_from_text(raw_args)
            if not isinstance(parsed_args, dict):
                parsed_args = {}

            final_tool_calls.append(ToolCall(
                id=call_id,
                name=call_name,
                arguments=parsed_args,
                extra_content=tc_data["extra_content"] or None,
            ))

        duration = round(time.time() - start_time, 3)
        return ModelResponse(
            text=full_text,
            tool_calls=final_tool_calls,
            finish_reason=finish_reason,
            duration=duration,
        )


class AnthropicProvider(BaseProvider):
    """Handles Anthropic Messages API with streaming and tool use."""

    def _execute_request_with_retry(self, req: urllib.request.Request, retries: int = 2) -> urllib.request.addinfourl:
        for attempt in range(retries + 1):
            try:
                return urllib.request.urlopen(req, timeout=120)
            except urllib.error.HTTPError as e:
                if e.code in {429, 500, 502, 503, 504} and attempt < retries:
                    time.sleep((2 ** attempt) + 0.5)
                    continue
                error_body = ""
                try:
                    error_body = e.read().decode("utf-8", errors="replace")
                    parsed = json.loads(error_body)
                    if "error" in parsed:
                        error_body = parsed["error"].get("message", error_body)
                except Exception:
                    pass
                raise ProviderError(f"Anthropic HTTP {e.code}: {error_body or e.reason}", status_code=e.code)
            except urllib.error.URLError as e:
                if attempt < retries:
                    time.sleep(1.0)
                    continue
                raise ProviderError(f"Anthropic ağ hatası: {e.reason}")
            except Exception as e:
                raise ProviderError(f"Anthropic istek hatası: {e}")

        raise ProviderError("Anthropic isteği başarısız oldu.")

    def chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        on_text: Callable[[str], None] | None = None,
    ) -> ModelResponse:
        api_key = self.config.get_api_key()
        if not api_key:
            raise ProviderError(
                "Anthropic için API anahtarı bulunamadı!\n"
                "Lütfen '/key <anahtarınız>' komutuyla kaydedin veya 'ANTHROPIC_API_KEY' ortam değişkenini tanımlayın."
            )

        endpoint = f"{self.config.active_url}/v1/messages"
        headers = {
            "Content-Type": "application/json",
            "x-api-key": api_key,
            "anthropic-version": "2023-06-01",
            "User-Agent": "AyasCode-CLI/1.0",
        }

        system_prompt = ""
        anthropic_messages = []

        for msg in messages:
            role = msg.get("role")
            if role == "system":
                system_prompt = str(msg.get("content", ""))
            elif role in {"user", "assistant"}:
                content = msg.get("content", "")
                tool_calls = msg.get("tool_calls")
                if tool_calls:
                    # Assistant message with tool use blocks
                    parts = []
                    if content:
                        parts.append({"type": "text", "text": content})
                    for tc in tool_calls:
                        fn = tc.get("function", {})
                        raw_args = fn.get("arguments", "{}")
                        try:
                            args = json.loads(raw_args) if isinstance(raw_args, str) else raw_args
                        except Exception:
                            args = {}
                        parts.append({
                            "type": "tool_use",
                            "id": tc.get("id", ""),
                            "name": fn.get("name", ""),
                            "input": args,
                        })
                    anthropic_messages.append({"role": "assistant", "content": parts})
                else:
                    anthropic_messages.append({"role": role, "content": content})
            elif role == "tool":
                # Tool result in Anthropic (must be inside a user message)
                tool_result_block = {
                    "type": "tool_result",
                    "tool_use_id": msg.get("tool_call_id", ""),
                    "content": str(msg.get("content", "")),
                }
                # If preceding message is already a user message with content blocks, append
                if (
                    anthropic_messages
                    and anthropic_messages[-1]["role"] == "user"
                    and isinstance(anthropic_messages[-1]["content"], list)
                ):
                    anthropic_messages[-1]["content"].append(tool_result_block)
                else:
                    anthropic_messages.append({
                        "role": "user",
                        "content": [tool_result_block],
                    })

        payload: dict[str, Any] = {
            "model": self.config.model,
            "messages": anthropic_messages,
            "max_tokens": 4096,
            "stream": True,
        }
        if system_prompt:
            payload["system"] = system_prompt
        if tools:
            payload["tools"] = format_tools_for_anthropic(tools)

        req_data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(endpoint, data=req_data, headers=headers, method="POST")

        start_time = time.time()
        response_stream = self._execute_request_with_retry(req)

        full_text = ""
        tool_call_blocks: dict[int, dict[str, Any]] = {}
        finish_reason = "stop"

        try:
            for line_bytes in response_stream:
                line = line_bytes.decode("utf-8", errors="replace").strip()
                if not line or not line.startswith("data:"):
                    continue

                raw_data = line[5:].strip()
                try:
                    chunk = json.loads(raw_data)
                except Exception:
                    continue

                event_type = chunk.get("type")
                if event_type == "content_block_start":
                    idx = chunk.get("index", 0)
                    block = chunk.get("content_block", {})
                    if block.get("type") == "tool_use":
                        tool_call_blocks[idx] = {
                            "id": block.get("id", f"call_{idx}"),
                            "name": block.get("name", ""),
                            "arguments": "",
                        }
                elif event_type == "content_block_delta":
                    idx = chunk.get("index", 0)
                    delta = chunk.get("delta", {})
                    delta_type = delta.get("type")
                    if delta_type == "text_delta":
                        t = delta.get("text", "")
                        full_text += t
                        if on_text:
                            on_text(t)
                    elif delta_type == "input_json_delta":
                        if idx in tool_call_blocks:
                            tool_call_blocks[idx]["arguments"] += delta.get("partial_json", "")
                elif event_type == "message_delta":
                    finish_reason = chunk.get("delta", {}).get("stop_reason", "stop")

        finally:
            response_stream.close()

        final_tool_calls: list[ToolCall] = []
        for idx in sorted(tool_call_blocks.keys()):
            tc = tool_call_blocks[idx]
            args = extract_json_from_text(tc["arguments"])
            if not isinstance(args, dict):
                args = {}
            final_tool_calls.append(ToolCall(id=tc["id"], name=tc["name"], arguments=args))

        duration = round(time.time() - start_time, 3)
        return ModelResponse(
            text=full_text,
            tool_calls=final_tool_calls,
            finish_reason=finish_reason,
            duration=duration,
        )


def create_provider(cfg: Config) -> BaseProvider:
    """Factory creating appropriate provider instance for given config."""
    prov_type = cfg.active_provider_type
    if prov_type == "anthropic":
        return AnthropicProvider(cfg)
    return OpenAICompatibleProvider(cfg)


COMMANDCODE_MODELS_PATH = "/models"


def fetch_commandcode_models(api_key: str = "", base_url: str = "", timeout: int = 15) -> list[str]:
    """Fetches live model list from Command Code `/models` endpoint.

    Returns model ids (e.g. ``deepseek/deepseek-v4-flash``). Returns [] on any
    failure so callers can fall back to the static list in PROVIDERS.
    """
    prov_info = PROVIDERS.get("commandcode", {})
    base = (base_url or prov_info.get("url", "https://api.commandcode.ai/provider/v1")).rstrip("/")
    endpoint = f"{base}{COMMANDCODE_MODELS_PATH}"
    headers = {
        "Content-Type": "application/json",
        "User-Agent": "AyasCode-CLI/1.0",
    }
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    req = urllib.request.Request(endpoint, headers=headers, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            payload = json.loads(resp.read().decode("utf-8", errors="replace"))
    except Exception:
        return []
    items = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(items, list):
        return []
    models: list[str] = []
    for item in items:
        if isinstance(item, dict) and item.get("id"):
            models.append(str(item["id"]))
    return models
