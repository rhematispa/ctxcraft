from __future__ import annotations

import random
import time
from dataclasses import dataclass
from typing import Protocol

from config import Settings

try:
    from google import genai as _genai
    _HAS_GEMINI = True
except ImportError:
    _HAS_GEMINI = False

try:
    import anthropic as _anthropic
    _HAS_ANTHROPIC = True
except ImportError:
    _HAS_ANTHROPIC = False


class Provider(Protocol):
    def generate(self, *, system: str, prompt: str) -> str: ...


def _retry(fn, *, attempts: int = 3, base: float = 2.0):
    for i in range(attempts):
        try:
            return fn()
        except Exception:
            if i == attempts - 1:
                raise
            time.sleep(base * (2 ** i) + random.uniform(0, 0.5))


@dataclass
class GeminiProvider:
    settings: Settings

    def __post_init__(self) -> None:
        if not _HAS_GEMINI:
            raise RuntimeError("google-genai is not installed. Run: pip install google-genai")
        if not self.settings.api_key:
            raise RuntimeError("GEMINI_API_KEY or GOOGLE_API_KEY is required.")
        self.client = _genai.Client(api_key=self.settings.api_key)

    def generate(self, *, system: str, prompt: str) -> str:
        def _call():
            response = self.client.models.generate_content(
                model=self.settings.resolved_model,
                contents=prompt,
                config={
                    "temperature": self.settings.temperature,
                    "system_instruction": system,
                },
            )
            return getattr(response, "text", "") or ""

        return _retry(_call)

    def ping(self) -> None:
        self.client.models.generate_content(
            model=self.settings.resolved_model,
            contents="ping",
            config={"temperature": 0, "max_output_tokens": 1},
        )


@dataclass
class AnthropicProvider:
    settings: Settings

    def __post_init__(self) -> None:
        if not _HAS_ANTHROPIC:
            raise RuntimeError("anthropic is not installed. Run: pip install anthropic")
        if not self.settings.api_key:
            raise RuntimeError("ANTHROPIC_API_KEY is required.")
        self.client = _anthropic.Anthropic(api_key=self.settings.api_key)

    def generate(self, *, system: str, prompt: str) -> str:
        def _call():
            response = self.client.messages.create(
                model=self.settings.resolved_model,
                max_tokens=8192,
                temperature=self.settings.temperature,
                system=system,
                messages=[{"role": "user", "content": prompt}],
            )
            return response.content[0].text

        return _retry(_call)

    def ping(self) -> None:
        self.client.messages.create(
            model=self.settings.resolved_model,
            max_tokens=1,
            messages=[{"role": "user", "content": "ping"}],
        )


def build_provider(settings: Settings) -> Provider:
    if settings.provider == "anthropic":
        return AnthropicProvider(settings)
    if settings.provider == "gemini":
        return GeminiProvider(settings)
    raise RuntimeError(
        f"Unsupported provider: '{settings.provider}'. "
        "Set LLM_PROVIDER=gemini or LLM_PROVIDER=anthropic."
    )
