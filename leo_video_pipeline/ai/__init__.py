"""AI providers. Add a vendor by subclassing LLMProvider / TTSProvider and registering it here."""
from __future__ import annotations

from ..config import AI_PROVIDER_NAMES, TTS_PROVIDER_NAMES, Settings
from .anthropic import AnthropicLLM
from .base import CachingTTS, InvalidResponse, LLMProvider, LLMRequest, LLMResponse, TTSProvider
from .google import GoogleLLM, GoogleTTS
from .openai import OpenAILLM, OpenAITTS
from .openrouter import OpenRouterLLM, OpenRouterTTS

LLM_PROVIDERS: dict[str, type[LLMProvider]] = {
    "anthropic": AnthropicLLM,
    "google": GoogleLLM,
    "openai": OpenAILLM,
    "openrouter": OpenRouterLLM,
}
TTS_PROVIDERS: dict[str, type[TTSProvider]] = {
    "google": GoogleTTS,
    "openai": OpenAITTS,
    "openrouter": OpenRouterTTS,
}

if set(LLM_PROVIDERS) != set(AI_PROVIDER_NAMES):
    raise RuntimeError("LLM provider registry and public AI provider names are out of sync")
if set(TTS_PROVIDERS) != set(TTS_PROVIDER_NAMES):
    raise RuntimeError("TTS provider registry and public TTS provider names are out of sync")


def _pick(registry: dict, name: str, kind: str):
    if name not in registry:
        raise ValueError(f"Unknown {kind} provider {name!r}; choose from {sorted(registry)}")
    return registry[name]


def create_llm(settings: Settings) -> LLMProvider:
    return _pick(LLM_PROVIDERS, settings.ai_provider, "AI").from_settings(settings)


def create_tts(settings: Settings) -> TTSProvider:
    name = settings.tts_provider or settings.ai_provider
    if not settings.tts_provider and name not in TTS_PROVIDERS:
        raise ValueError(
            f"AI provider {name!r} does not provide TTS; set TTS_PROVIDER to one of "
            f"{sorted(TTS_PROVIDERS)}"
        )
    return _pick(TTS_PROVIDERS, name, "TTS").from_settings(settings)


__all__ = ["CachingTTS", "InvalidResponse", "LLMProvider", "LLMRequest", "LLMResponse", "TTSProvider",
           "LLM_PROVIDERS", "TTS_PROVIDERS", "create_llm", "create_tts"]
