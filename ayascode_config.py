#!/usr/bin/env python3
"""AyasCode config — configuration management, API keys, provider definitions.
Zero external dependencies.
"""

from __future__ import annotations

import os
import pathlib
from dataclasses import dataclass, field
from typing import Any

from ayascode_base import app_home, atomic_json_write, load_json


PROVIDERS: dict[str, dict[str, Any]] = {
    "commandcode": {
        "label": "Command Code Provider",
        "type": "openai",
        "url": "https://api.commandcode.ai/provider/v1",
        "model": "deepseek/deepseek-v4-flash",
        "env": "COMMANDCODE_API_KEY",
        "env_aliases": ["CMD_API_KEY"],
        "key": True,
        "models": [
            "deepseek/deepseek-v4-flash",
        ],
    },
    "openrouter": {
        "label": "OpenRouter (Çoklu Model)",
        "type": "openai",
        "url": "https://openrouter.ai/api/v1",
        "model": "openrouter/free",
        "env": "OPENROUTER_API_KEY",
        "key": True,
        "models": [
            "openrouter/free",
            "openrouter/auto",
            "anthropic/claude-3.5-sonnet",
            "openai/gpt-4o",
            "meta-llama/llama-3.3-70b-instruct",
            "deepseek/deepseek-chat",
            "google/gemini-2.0-flash-exp:free",
        ],
        "headers": {
            "HTTP-Referer": "https://ayascode.local",
            "X-Title": "AyasCode",
        },
    },
    "openai": {
        "label": "OpenAI",
        "type": "openai",
        "url": "https://api.openai.com/v1",
        "model": "gpt-4o-mini",
        "env": "OPENAI_API_KEY",
        "key": True,
        "models": ["gpt-4o-mini", "gpt-4o", "o1-mini", "o3-mini", "gpt-4.5-preview"],
    },
    "anthropic": {
        "label": "Anthropic Claude",
        "type": "anthropic",
        "url": "https://api.anthropic.com",
        "model": "claude-3-5-sonnet-20241022",
        "env": "ANTHROPIC_API_KEY",
        "key": True,
        "models": ["claude-3-5-sonnet-20241022", "claude-3-5-haiku-20241022", "claude-3-opus-20240229"],
    },
    "gemini": {
        "label": "Google Gemini",
        "type": "openai",
        "url": "https://generativelanguage.googleapis.com/v1beta/openai",
        "model": "gemini-3.6-flash",
        "env": "GEMINI_API_KEY",
        "key": True,
        "models": [
            "gemini-3.8-flash",
            "gemini-3.7-flash",
            "gemini-3.6-flash",
            "gemini-3.5-flash",
            "gemini-3.5-flash-lite",
            "gemini-3.1-flash-lite",
            "gemini-3.1-pro-preview",
            "gemini-3-flash-preview",
        ],
    },
    "groq": {
        "label": "GroqCloud",
        "type": "openai",
        "url": "https://api.groq.com/openai/v1",
        "model": "llama-3.3-70b-versatile",
        "env": "GROQ_API_KEY",
        "key": True,
        "models": ["llama-3.3-70b-versatile", "llama-3.1-8b-instant", "mixtral-8x7b-32768", "deepseek-r1-distill-llama-70b"],
    },
    "deepseek": {
        "label": "DeepSeek",
        "type": "openai",
        "url": "https://api.deepseek.com",
        "model": "deepseek-chat",
        "env": "DEEPSEEK_API_KEY",
        "key": True,
        "models": ["deepseek-chat", "deepseek-reasoner"],
    },
    "mistral": {
        "label": "Mistral AI",
        "type": "openai",
        "url": "https://api.mistral.ai/v1",
        "model": "mistral-large-latest",
        "env": "MISTRAL_API_KEY",
        "key": True,
        "models": ["mistral-large-latest", "mistral-small-latest", "codestral-latest"],
    },
    "xai": {
        "label": "xAI / Grok",
        "type": "openai",
        "url": "https://api.x.ai/v1",
        "model": "grok-2-latest",
        "env": "XAI_API_KEY",
        "key": True,
        "models": ["grok-2-latest", "grok-beta"],
    },
    "together": {
        "label": "Together AI",
        "type": "openai",
        "url": "https://api.together.xyz/v1",
        "model": "meta-llama/Llama-3.3-70B-Instruct-Turbo",
        "env": "TOGETHER_API_KEY",
        "key": True,
        "models": ["meta-llama/Llama-3.3-70B-Instruct-Turbo", "deepseek-ai/DeepSeek-V3"],
    },
    "fireworks": {
        "label": "Fireworks AI",
        "type": "openai",
        "url": "https://api.fireworks.ai/inference/v1",
        "model": "accounts/fireworks/models/llama-v3p3-70b-instruct",
        "env": "FIREWORKS_API_KEY",
        "key": True,
        "models": ["accounts/fireworks/models/llama-v3p3-70b-instruct", "accounts/fireworks/models/deepseek-v3"],
    },
    "perplexity": {
        "label": "Perplexity",
        "type": "openai",
        "url": "https://api.perplexity.ai",
        "model": "sonar-pro",
        "env": "PERPLEXITY_API_KEY",
        "key": True,
        "models": ["sonar-pro", "sonar"],
    },
    "cerebras": {
        "label": "Cerebras",
        "type": "openai",
        "url": "https://api.cerebras.ai/v1",
        "model": "llama3.1-70b",
        "env": "CEREBRAS_API_KEY",
        "key": True,
        "models": ["llama3.1-70b", "llama3.1-8b"],
    },
    "sambanova": {
        "label": "SambaNova",
        "type": "openai",
        "url": "https://api.sambanova.ai/v1",
        "model": "Meta-Llama-3.3-70B-Instruct",
        "env": "SAMBANOVA_API_KEY",
        "key": True,
        "models": ["Meta-Llama-3.3-70B-Instruct", "Qwen2.5-Coder-32B-Instruct"],
    },
    "nvidia": {
        "label": "NVIDIA NIM",
        "type": "openai",
        "url": "https://integrate.api.nvidia.com/v1",
        "model": "meta/llama-3.3-70b-instruct",
        "env": "NVIDIA_API_KEY",
        "key": True,
        "models": ["meta/llama-3.3-70b-instruct", "deepseek-ai/deepseek-r1"],
    },
    "cohere": {
        "label": "Cohere",
        "type": "openai",
        "url": "https://api.cohere.ai/compatibility/v1",
        "model": "command-r-plus",
        "env": "COHERE_API_KEY",
        "key": True,
        "models": ["command-r-plus", "command-r"],
    },
    "github": {
        "label": "GitHub Models",
        "type": "openai",
        "url": "https://models.github.ai/inference",
        "model": "gpt-4o",
        "env": "GITHUB_TOKEN",
        "key": True,
        "models": ["gpt-4o", "gpt-4o-mini", "meta-llama-3.1-70b-instruct"],
        "headers": {"Accept": "application/vnd.github+json"},
    },
    "huggingface": {
        "label": "Hugging Face",
        "type": "openai",
        "url": "https://router.huggingface.co/v1",
        "model": "meta-llama/Llama-3.3-70B-Instruct",
        "env": "HF_TOKEN",
        "key": True,
        "models": ["meta-llama/Llama-3.3-70B-Instruct", "deepseek-ai/DeepSeek-V3"],
    },
    "siliconflow": {
        "label": "SiliconFlow",
        "type": "openai",
        "url": "https://api.siliconflow.com/v1",
        "model": "deepseek-ai/DeepSeek-V3",
        "env": "SILICONFLOW_API_KEY",
        "key": True,
        "models": ["deepseek-ai/DeepSeek-V3", "deepseek-ai/DeepSeek-R1", "Qwen/Qwen2.5-Coder-32B-Instruct"],
    },
    "dashscope": {
        "label": "Alibaba DashScope / Qwen",
        "type": "openai",
        "url": "https://dashscope-intl.aliyuncs.com/compatible-mode/v1",
        "model": "qwen-plus",
        "env": "DASHSCOPE_API_KEY",
        "key": True,
        "models": ["qwen-plus", "qwen-max", "qwen-turbo"],
    },
    "ollama": {
        "label": "Ollama (Yerel, ücretsiz)",
        "type": "openai",
        "url": "http://localhost:11434/v1",
        "model": "qwen2.5-coder",
        "env": "",
        "key": False,
        "models": ["qwen2.5-coder", "deepseek-coder", "llama3.2", "codellama"],
    },
    "lmstudio": {
        "label": "LM Studio (Yerel)",
        "type": "openai",
        "url": "http://localhost:1234/v1",
        "model": "local-model",
        "env": "",
        "key": False,
        "models": ["local-model"],
    },
    "custom": {
        "label": "Özel OpenAI-uyumlu Servis",
        "type": "openai",
        "url": "http://localhost:8000/v1",
        "model": "custom-model",
        "env": "CUSTOM_API_KEY",
        "key": False,
        "models": [],
    },
}

VALID_MODES = ("build", "plan")
VALID_THEMES = ("gold", "night", "matrix")

GEMINI_MODEL_MIGRATIONS = {
    "gemini-2.0-flash": "gemini-3.6-flash",
    "gemini-2.0-flash-001": "gemini-3.6-flash",
    "gemini-2.0-flash-lite": "gemini-3.1-flash-lite",
    "gemini-2.0-flash-lite-001": "gemini-3.1-flash-lite",
    "gemini-1.5-flash": "gemini-3.6-flash",
    "gemini-1.5-pro": "gemini-3.6-flash",
}


@dataclass
class Config:
    """Manages application configuration, provider preferences, and keys."""
    provider: str = ""
    model: str = ""
    mode: str = "build"
    base_url: str = ""
    keys: dict[str, str] = field(default_factory=dict)
    config_file: pathlib.Path = field(default_factory=lambda: app_home() / "config.json")
    theme: str = "gold"

    def __post_init__(self) -> None:
        if self.provider not in PROVIDERS:
            # Fresh profile (no persisted provider): stay empty, do not
            # auto-select a provider. Only fall back for invalid values
            # when a provider was explicitly given.
            if self.provider:
                self.provider = ""
        if not self.provider:
            self.model = ""
        elif not self.model:
            self.model = PROVIDERS[self.provider]["model"]
        if self.mode not in VALID_MODES:
            self.mode = "build"
        self.theme = str(self.theme or "gold").strip().casefold()
        self.theme = {"default": "gold", "opencode": "gold", "neon": "night", "cyberpunk": "night", "minimal": "matrix"}.get(self.theme, self.theme)
        if self.theme not in VALID_THEMES:
            self.theme = "gold"

    @property
    def active_url(self) -> str:
        if self.base_url:
            return self.base_url.rstrip("/")
        return PROVIDERS.get(self.provider, {}).get("url", "https://api.openai.com/v1").rstrip("/")

    @property
    def active_provider_type(self) -> str:
        return PROVIDERS.get(self.provider, {}).get("type", "openai")

    def get_api_key(self, target_provider: str | None = None) -> str:
        """Retrieves API key for provider. Environment variable takes precedence."""
        prov = target_provider or self.provider
        if prov not in PROVIDERS:
            return ""
        prov_info = PROVIDERS.get(prov, {})
        env_var = prov_info.get("env", "")
        if env_var:
            val = os.environ.get(env_var, "").strip()
            if val:
                return val
        for alias in prov_info.get("env_aliases", []) or []:
            val = os.environ.get(alias, "").strip()
            if val:
                return val
        return self.keys.get(prov, "").strip()

    def set_api_key(self, key: str, target_provider: str | None = None) -> None:
        prov = target_provider or self.provider
        if prov not in PROVIDERS:
            return
        self.keys[prov] = key.strip()
        self.save()

    def has_api_key(self, target_provider: str | None = None) -> bool:
        """Returns True if provider requires no key (local/free) or has a valid key configured."""
        prov = target_provider or self.provider
        if prov not in PROVIDERS:
            return False
        prov_info = PROVIDERS.get(prov, {})
        if not prov_info.get("key", True):
            return True
        return bool(self.get_api_key(prov))

    def is_connected(self) -> bool:
        """Returns True if current provider is ready to make API calls."""
        return self.has_api_key(self.provider)

    def set_provider(self, prov: str) -> bool:
        prov = prov.strip().lower()
        if prov not in PROVIDERS:
            return False
        self.provider = prov
        self.model = PROVIDERS[prov]["model"]
        self.save()
        return True

    def disconnect(self) -> str:
        """Clears the active provider and all API keys saved in AyasCode."""
        previous_provider = self.provider
        self.provider = ""
        self.model = ""
        self.keys.clear()
        self.save()
        return previous_provider

    def set_model(self, model_name: str) -> None:
        self.model = model_name.strip()
        self.save()

    def set_base_url(self, url: str) -> None:
        """Sets custom base URL endpoint override."""
        self.base_url = url.strip()
        self.save()

    def set_mode(self, new_mode: str) -> bool:
        new_mode = new_mode.strip().lower()
        if new_mode not in VALID_MODES:
            return False
        self.mode = new_mode
        self.save()
        return True

    def set_theme(self, new_theme: str) -> bool:
        new_theme = str(new_theme or "").strip().casefold()
        aliases = {"default": "gold", "opencode": "gold", "neon": "night", "cyberpunk": "night", "minimal": "matrix"}
        new_theme = aliases.get(new_theme, new_theme)
        if new_theme not in VALID_THEMES:
            return False
        self.theme = new_theme
        self.save()
        return True

    def to_dict(self) -> dict[str, Any]:
        return {
            "provider": self.provider,
            "model": self.model,
            "mode": self.mode,
            "theme": self.theme,
            "base_url": self.base_url,
            "keys": self.keys,
        }

    def save(self) -> None:
        atomic_json_write(self.config_file, self.to_dict())

    @classmethod
    def load(cls, custom_path: pathlib.Path | None = None) -> Config:
        target = custom_path or (app_home() / "config.json")
        data = load_json(target, default=None)
        if not isinstance(data, dict):
            # Fresh profile: no persisted provider/model — stay empty so
            # first-run UI shows blank / "Tanımlanmadı" state.
            cfg = cls(provider="", model="", config_file=target)
            return cfg

        provider = data.get("provider", "")
        if provider not in PROVIDERS:
            provider = ""

        model = data.get("model") or ""
        original_model = model
        if provider == "gemini":
            model = GEMINI_MODEL_MIGRATIONS.get(model, model)
        if provider and not model:
            model = PROVIDERS[provider]["model"]
        mode = data.get("mode", "build")
        if mode not in VALID_MODES:
            mode = "build"
        theme = str(data.get("theme", "gold") or "gold").strip().casefold()
        theme_aliases = {"default": "gold", "opencode": "gold", "neon": "night", "cyberpunk": "night", "minimal": "matrix"}
        theme = theme_aliases.get(theme, theme)
        if theme not in VALID_THEMES:
            theme = "gold"

        base_url = data.get("base_url", "")
        keys = data.get("keys", {})
        if not isinstance(keys, dict):
            keys = {}

        cfg = cls(
            provider=provider,
            model=model,
            mode=mode,
            theme=theme,
            base_url=base_url,
            keys=keys,
            config_file=target,
        )
        if model != original_model:
            cfg.save()
        return cfg
