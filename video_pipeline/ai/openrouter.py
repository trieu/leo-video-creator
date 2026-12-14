"""OpenRouter: chat completions (structured output) and /audio/speech."""
from __future__ import annotations

import base64
import io
import re
import wave
from pathlib import Path

import httpx

from .base import LLMProvider, LLMResponse, TTSProvider
from .google import image_mime

_DETAIL = {"LOW": "low", "MEDIUM": "auto", "HIGH": "high"}


class OpenRouterError(RuntimeError):
    def __init__(self, code: int | None, message: str):
        super().__init__(f"OpenRouter error {code}: {message}")
        self.code = code


def build_client(settings) -> httpx.Client:
    if not settings.openrouter_api_key:
        raise RuntimeError("Set OPENROUTER_API_KEY in .env")
    return httpx.Client(
        base_url=settings.openrouter_base_url.rstrip("/") + "/",
        headers={"Authorization": f"Bearer {settings.openrouter_api_key}", "X-Title": "gemini-video-pipeline"},
        timeout=httpx.Timeout(settings.http_timeout, connect=10))


def check(response: httpx.Response) -> httpx.Response:
    """Raise on HTTP errors and on error bodies sent with status 200."""
    if response.status_code < 400 and "json" not in response.headers.get("content-type", ""):
        return response
    try:
        error = response.json().get("error")
    except ValueError:
        error = None
    if response.status_code >= 400 or error:
        error = error if isinstance(error, dict) else {}
        code = response.status_code if response.status_code >= 400 else error.get("code")
        raise OpenRouterError(code, error.get("message") or response.text[:500])
    return response


class OpenRouterLLM(LLMProvider):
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
            data = base64.b64encode(Path(path).read_bytes()).decode()
            content.append({"type": "image_url", "image_url": {
                "url": f"data:{image_mime(path)};base64,{data}", "detail": _DETAIL[request.media]}})
        body = {
            "model": self.model,
            "messages": [{"role": "user", "content": content}],
            "response_format": {"type": "json_schema", "json_schema": {
                "name": request.schema.__name__, "strict": True,
                "schema": request.schema.model_json_schema()}},
            # Only route to hosts that honour the schema.
            "provider": {"require_parameters": True},
        }
        if self.reasoning:
            body["reasoning"] = {"effort": request.thinking.lower()}
        return body

    def _complete(self, request):
        data = check(self.client.post("chat/completions", json=self.payload(request))).json()
        choices = data.get("choices") or []
        if not choices:
            raise OpenRouterError(None, "Response has no choices")
        usage = data.get("usage") or {}
        return LLMResponse(
            choices[0]["message"].get("content") or "",
            prompt_tokens=usage.get("prompt_tokens"), output_tokens=usage.get("completion_tokens"),
            thought_tokens=(usage.get("completion_tokens_details") or {}).get("reasoning_tokens"),
            total_tokens=usage.get("total_tokens"), cost=usage.get("cost"))


class OpenRouterTTS(TTSProvider):
    """Requests raw PCM (the only format Gemini voices offer here) and wraps it as WAV."""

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
        return f"{self.name}:{self.model}:{self.sample_rate}"

    def _speak(self, text, locale, voice, style):
        # No locale parameter: the model detects the language from the text.
        response = check(self.client.post("audio/speech", json={
            "model": self.model, "input": text, "voice": voice,
            "instructions": style, "response_format": "pcm"}))
        pcm = response.content
        if not pcm:
            return b""
        if len(pcm) % 2:
            raise OpenRouterError(None, "Audio is not 16-bit PCM")
        declared = re.search(r"rate=(\d+)", response.headers.get("content-type", ""))
        buffer = io.BytesIO()
        with wave.open(buffer, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(int(declared.group(1)) if declared else self.sample_rate)
            w.writeframes(pcm)
        return buffer.getvalue()
