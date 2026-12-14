"""AI providers. Add a vendor by subclassing LLMProvider / TTSProvider and registering it here."""
from __future__ import annotations

from ..config import Settings
from .base import CachingTTS, InvalidResponse, LLMProvider, LLMRequest, LLMResponse, TTSProvider
from .google import GoogleLLM, GoogleTTS
from .openrouter import OpenRouterLLM, OpenRouterTTS

LLM_PROVIDERS: dict[str, type[LLMProvider]] = {"google": GoogleLLM, "openrouter": OpenRouterLLM}
TTS_PROVIDERS: dict[str, type[TTSProvider]] = {"google": GoogleTTS, "openrouter": OpenRouterTTS}


def _pick(registry: dict, name: str, kind: str):
    if name not in registry:
        raise ValueError(f"Unknown {kind} provider {name!r}; choose from {sorted(registry)}")
    return registry[name]


def create_llm(settings: Settings) -> LLMProvider:
    return _pick(LLM_PROVIDERS, settings.ai_provider, "AI").from_settings(settings)


def create_tts(settings: Settings) -> TTSProvider:
    return _pick(TTS_PROVIDERS, settings.tts_provider or settings.ai_provider, "TTS").from_settings(settings)


__all__ = ["CachingTTS", "InvalidResponse", "LLMProvider", "LLMRequest", "LLMResponse", "TTSProvider",
           "LLM_PROVIDERS", "TTS_PROVIDERS", "create_llm", "create_tts"]
