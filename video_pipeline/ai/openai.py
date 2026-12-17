"""OpenAI Responses and speech adapters."""
from __future__ import annotations

import base64

from .base import LLMProvider, LLMResponse, TTSProvider, image_content, speech_direction

_DETAIL = {"LOW": "low", "MEDIUM": "auto", "HIGH": "high"}
_SUPPORTED_IMAGES = frozenset({"image/gif", "image/jpeg", "image/png", "image/webp"})
_NON_OPENAI_VOICES = frozenset({"aoede", "charon", "fenrir", "kore", "puck"})


def _client(settings):
    if not settings.openai_api_key:
        raise RuntimeError("Set OPENAI_API_KEY in .env")
    from openai import OpenAI

    options = {
        "api_key": settings.openai_api_key,
        "timeout": settings.http_timeout,
        "max_retries": 0,
    }
    if settings.openai_base_url:
        options["base_url"] = settings.openai_base_url
    return OpenAI(**options)


class OpenAILLM(LLMProvider):
    """OpenAI Responses API implementation for structured text and vision."""

    name = "openai"

    def __init__(self, client, model: str, max_retries: int = 3, reasoning: bool = True):
        super().__init__(model, max_retries)
        self.client, self.reasoning = client, reasoning

    @classmethod
    def from_settings(cls, settings):
        return cls(
            _client(settings),
            settings.openai_model,
            settings.max_retries,
            settings.openai_reasoning,
        )

    def payload(self, request) -> dict:
        content: list[dict] = [{"type": "input_text", "text": request.prompt}]
        for path in request.images:
            mime, raw = image_content(path, _SUPPORTED_IMAGES)
            data = base64.b64encode(raw).decode()
            content.append({
                "type": "input_image",
                "image_url": f"data:{mime};base64,{data}",
                "detail": _DETAIL[request.media],
            })
        payload = {
            "model": self.model,
            "input": [{"role": "user", "content": content}],
            "text_format": request.schema,
        }
        if self.reasoning:
            payload["reasoning"] = {"effort": request.thinking.lower()}
        return payload

    def _complete(self, request):
        payload = self.payload(request)
        response = self.client.responses.parse(**payload)
        usage = getattr(response, "usage", None)
        details = getattr(usage, "output_tokens_details", None)
        content = getattr(response, "output_parsed", None)
        if content is None:
            content = getattr(response, "output_text", "")
        return LLMResponse(
            content,
            prompt_tokens=getattr(usage, "input_tokens", None),
            output_tokens=getattr(usage, "output_tokens", None),
            thought_tokens=getattr(details, "reasoning_tokens", None),
            total_tokens=getattr(usage, "total_tokens", None),
        )


class OpenAITTS(TTSProvider):
    """OpenAI speech synthesis returning WAV bytes."""

    name = "openai"

    def __init__(self, client, model: str, default_voice: str, max_retries: int = 3):
        super().__init__(model, max_retries)
        self.client, self.default_voice = client, default_voice.lower()

    @classmethod
    def from_settings(cls, settings):
        return cls(
            _client(settings),
            settings.openai_tts_model,
            settings.openai_tts_voice,
            settings.max_retries,
        )

    def resolve_voice(self, locale: str, requested: str) -> str:
        del locale
        requested = requested.lower()
        if not requested or requested in _NON_OPENAI_VOICES:
            return self.default_voice
        return requested

    def _speak(self, text, locale, voice, style):
        response = self.client.audio.speech.create(
            model=self.model,
            voice=voice,
            input=text,
            instructions=speech_direction(style, locale),
            response_format="wav",
        )
        return response.read()
