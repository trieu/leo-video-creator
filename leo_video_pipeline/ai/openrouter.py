"""OpenRouter: chat completions (structured output) and /audio/speech."""
from __future__ import annotations

import base64
import copy
import io
import re
import wave

import httpx

from .base import LLMProvider, LLMResponse, TTSProvider, image_content, speech_direction

_DETAIL = {"LOW": "low", "MEDIUM": "auto", "HIGH": "high"}
_QWEN_VOICES = frozenset({
    "qwen-audio-3.1-tts-flash-may_vi",
    "longanhuan_v3.1",
    "longanlingxin_v3.1",
    "longanfengyue_v3.1",
    "xunanchuan_v3.1",
})
_QWEN_MODELS_WITHOUT_VOICE_CATALOG = frozenset({
    "qwen/qwen-audio-3.1-tts-next",
})


class OpenRouterError(RuntimeError):
    """Normalized OpenRouter HTTP or upstream provider failure."""
    def __init__(self, code: int | None, message: str, retryable: bool = False):
        super().__init__(f"OpenRouter error {code}: {message}")
        self.code = code
        self.retryable = retryable


def build_client(settings) -> httpx.Client:
    if not settings.openrouter_api_key:
        raise RuntimeError("Set OPENROUTER_API_KEY in .env")
    return httpx.Client(
        base_url=settings.openrouter_base_url.rstrip("/") + "/",
        headers={"Authorization": f"Bearer {settings.openrouter_api_key}", "X-Title": "LEO Video Creator"},
        timeout=httpx.Timeout(settings.http_timeout, connect=10))


def check(response: httpx.Response) -> httpx.Response:
    """Raise on HTTP errors and on error bodies sent with status 200."""
    if response.status_code < 400 and "json" not in response.headers.get("content-type", ""):
        return response
    try:
        payload = response.json()
        error = payload.get("error") if isinstance(payload, dict) else None
    except ValueError:
        error = None
    if response.status_code >= 400 or error:
        error_details = error if isinstance(error, dict) else {}
        raw_code = response.status_code if response.status_code >= 400 else error_details.get("code")
        code = int(raw_code) if isinstance(raw_code, int | str) and str(raw_code).isdigit() else None
        raw_message = (
            error_details.get("message")
            or (error if not isinstance(error, dict) else "")
            or response.text[:500]
        )
        message = str(raw_message)
        retryable = code == 402 and "in-flight" in message.casefold()
        raise OpenRouterError(code, message, retryable)
    return response


def remove_unsupported_schema_formats(value: object) -> None:
    """Remove Pydantic JSON Schema formats rejected by OpenRouter providers."""
    if isinstance(value, dict):
        if value.get("format") == "path":
            value.pop("format", None)
        for child in value.values():
            remove_unsupported_schema_formats(child)
    elif isinstance(value, list):
        for child in value:
            remove_unsupported_schema_formats(child)


class OpenRouterLLM(LLMProvider):
    """OpenRouter implementation for structured text and vision requests."""
    name = "openrouter"

    def __init__(self, client: httpx.Client, model: str, max_retries: int = 3, reasoning: bool = True):
        super().__init__(model, max_retries)
        self.client, self.reasoning = client, reasoning

    @classmethod
    def from_settings(cls, settings):
        return cls(build_client(settings), settings.openrouter_model, settings.max_retries,
                   settings.openrouter_reasoning)

    def payload(self, request) -> dict:
        content: list = [{"type": "text", "text": request.prompt}]
        for path in request.images:
            mime, raw = image_content(path, frozenset({"image/gif", "image/jpeg", "image/png", "image/webp"}))
            data = base64.b64encode(raw).decode()
            content.append({"type": "image_url", "image_url": {
                "url": f"data:{mime};base64,{data}", "detail": _DETAIL[request.media]}})
        schema = copy.deepcopy(request.schema.model_json_schema())
        remove_unsupported_schema_formats(schema)
        body = {
            "model": self.model,
            "messages": [{"role": "user", "content": content}],
            "response_format": {"type": "json_schema", "json_schema": {
                "name": request.schema.__name__, "strict": True,
                "schema": schema}},
            # Only route to hosts that honour the schema.
            "provider": {"require_parameters": True},
        }
        if self.reasoning:
            body["reasoning"] = {"effort": request.thinking.lower()}
        return body

    def _complete(self, request):
        response = check(self.client.post("chat/completions", json=self.payload(request)))
        try:
            data = response.json()
        except ValueError as error:
            raise OpenRouterError(None, "Response is not valid JSON") from error
        if not isinstance(data, dict):
            raise OpenRouterError(None, "Response JSON must be an object")
        choices = data.get("choices") or []
        if not isinstance(choices, list) or not choices:
            raise OpenRouterError(None, "Response has no choices")
        choice = choices[0]
        if not isinstance(choice, dict) or not isinstance(choice.get("message"), dict):
            raise OpenRouterError(None, "Response choice has no message")
        usage = data.get("usage") or {}
        if not isinstance(usage, dict):
            usage = {}
        completion_details = usage.get("completion_tokens_details") or {}
        if not isinstance(completion_details, dict):
            completion_details = {}
        return LLMResponse(
            choice["message"].get("content") or "",
            prompt_tokens=usage.get("prompt_tokens"), output_tokens=usage.get("completion_tokens"),
            thought_tokens=completion_details.get("reasoning_tokens"),
            total_tokens=usage.get("total_tokens"), cost=usage.get("cost"))


class OpenRouterTTS(TTSProvider):
    """Requests raw 16-bit PCM and wraps the response as WAV."""

    name = "openrouter"

    def __init__(self, client: httpx.Client, model: str, max_retries: int = 3, sample_rate: int = 24000):
        super().__init__(model, max_retries)
        self.client, self.sample_rate = client, sample_rate

    @classmethod
    def from_settings(cls, settings):
        return cls(build_client(settings), settings.openrouter_tts_model, settings.max_retries,
                   settings.openrouter_pcm_rate)

    @property
    def cache_id(self) -> str:
        return f"{self.name}:{self.model}:{self.sample_rate}:qwen-input-v2" if self.is_qwen else (
            f"{self.name}:{self.model}:{self.sample_rate}"
        )

    @property
    def is_qwen(self) -> bool:
        return self.model.lower().startswith("qwen/")

    @property
    def has_voice_catalog(self) -> bool:
        return self.model.lower() not in _QWEN_MODELS_WITHOUT_VOICE_CATALOG

    def resolve_voice(self, locale: str, requested: str) -> str:
        if not self.has_voice_catalog:
            return ""
        if not self.is_qwen or requested in _QWEN_VOICES:
            return requested
        fallback = "qwen-audio-3.1-tts-flash-may_vi" if locale.lower().startswith("vi") else "longanhuan_v3.1"
        return fallback

    @staticmethod
    def _pcm_format(content_type: str, fallback_rate: int) -> tuple[int, int]:
        rate_match = re.search(r"(?:^|[;,])\s*rate=(\d+)", content_type, re.IGNORECASE)
        channels_match = re.search(r"(?:^|[;,])\s*channels=(\d+)", content_type, re.IGNORECASE)
        rate = int(rate_match.group(1)) if rate_match else fallback_rate
        channels = int(channels_match.group(1)) if channels_match else 1
        if rate < 1 or channels < 1:
            raise OpenRouterError(None, "Invalid PCM response format")
        return rate, channels

    def _speak(self, text, locale, voice, style):
        payload = {
            "model": self.model,
            "input": text,
            "response_format": "pcm",
        }
        if self.is_qwen and not self.has_voice_catalog:
            speaker = style.strip() or "Use a clear, natural, consistent delivery."
            payload["input"] = (
                f"Use a female adult voice. {speaker}\n"
                f"{speech_direction('', locale)}\n\n"
                f"Read this text naturally: {text}"
            )
        if voice:
            payload["voice"] = voice
        if not self.is_qwen:
            payload["instructions"] = speech_direction(style, locale)
        response = check(self.client.post("audio/speech", json=payload))
        pcm = response.content
        if not pcm:
            return b""
        rate, channels = self._pcm_format(
            response.headers.get("content-type", ""),
            self.sample_rate,
        )
        frame_size = 2 * channels
        if len(pcm) % frame_size:
            raise OpenRouterError(None, f"Audio is not complete 16-bit PCM ({channels}-channel)")
        buffer = io.BytesIO()
        with wave.open(buffer, "wb") as w:
            w.setnchannels(channels)
            w.setsampwidth(2)
            w.setframerate(rate)
            w.writeframes(pcm)
        return buffer.getvalue()
