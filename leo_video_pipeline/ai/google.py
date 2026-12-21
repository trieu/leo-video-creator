"""Vertex AI Gemini and Google Cloud Text-to-Speech. SDKs are imported lazily."""
from __future__ import annotations

import logging

from .base import LLMProvider, LLMResponse, TTSProvider, image_content, speech_direction

log = logging.getLogger(__name__)

_SUPPORTED_IMAGES = frozenset({
    "image/avif", "image/bmp", "image/jpeg", "image/png", "image/tiff", "image/webp",
})

# USD per 1M tokens: (input_rate, output_rate)
_GEMINI_PRICING_PER_MILLION: dict[str, tuple[float, float]] = {
    "gemini-3.5-flash-lite": (0.30, 2.50),
    "gemini-3.1-flash-lite": (0.25, 1.50),
    "gemini-3-flash-preview": (0.50, 3.00),
    "gemini-2.5-flash-lite": (0.10, 0.40),
    "gemini-2.5-flash": (0.30, 2.50),
    "gemini-2.5-pro": (1.25, 10.00),
    "gemini-2.0-flash-lite": (0.075, 0.30),
    "gemini-2.0-flash": (0.10, 0.40),
}


def _estimate_cost(
    model: str,
    prompt_tokens: int | None,
    output_tokens: int | None,
    thought_tokens: int | None,
) -> float | None:
    if prompt_tokens is None and output_tokens is None and thought_tokens is None:
        return None
    normalized = model.rsplit("/", 1)[-1].strip().lower()
    rates = _GEMINI_PRICING_PER_MILLION.get(normalized)
    if rates is None:
        for prefix in sorted(_GEMINI_PRICING_PER_MILLION, key=len, reverse=True):
            if normalized.startswith(f"{prefix}-"):
                rates = _GEMINI_PRICING_PER_MILLION[prefix]
                break
    if rates is None:
        return None
    input_rate, output_rate = rates
    billable_output = (output_tokens or 0) + (thought_tokens or 0)
    return round(((prompt_tokens or 0) * input_rate + billable_output * output_rate) / 1_000_000, 8)


def _require_project(settings) -> str:
    if not settings.project_id:
        raise RuntimeError("Set GOOGLE_CLOUD_PROJECT in .env")
    return settings.project_id


def _adc_error(error: Exception) -> RuntimeError:
    return RuntimeError(
        "Google Application Default Credentials expired or were revoked. "
        "Set GEMINI_API_KEY for Gemini Developer API, or refresh ADC with "
        "`gcloud auth application-default login --project <project-id>`. "
        "For service accounts, set GOOGLE_APPLICATION_CREDENTIALS to a valid JSON key file."
    )


def _ensure_adc(project: str) -> None:
    try:
        from google.auth import default
        from google.auth.exceptions import RefreshError
        from google.auth.transport.requests import Request

        credentials, _ = default()
        credentials.refresh(Request())
    except RefreshError as error:
        raise _adc_error(error) from error
    except Exception as error:
        if error.__class__.__name__ == "RefreshError":
            raise _adc_error(error) from error
        raise


class GoogleLLM(LLMProvider):
    """Google Gemini implementation for structured text and vision requests."""
    name = "google"

    def __init__(self, client, model: str, max_retries: int = 3):
        super().__init__(model, max_retries)
        self.client = client

    @classmethod
    def from_settings(cls, settings):
        from google import genai
        if settings.gemini_api_key:
            client = genai.Client(api_key=settings.gemini_api_key)
        else:
            project = _require_project(settings)
            _ensure_adc(project)
            client = genai.Client(vertexai=True, project=project, location=settings.gemini_location)
        model = settings.gemini_text_model_id or settings.gemini_model
        return cls(client, model, settings.max_retries)

    def _complete(self, request):
        try:
            from google.genai import types
            level = getattr(types.PartMediaResolutionLevel, f"MEDIA_RESOLUTION_{request.media}")
            contents: list = [request.prompt]
            for path in request.images:
                mime, data = image_content(path, _SUPPORTED_IMAGES)
                blob = types.Blob(mime_type=mime, data=data)
                contents.append(types.Part(inline_data=blob,
                                           media_resolution=types.PartMediaResolution(level=level)))
            config = types.GenerateContentConfig(
                response_mime_type="application/json", response_schema=request.schema,
                thinking_config=types.ThinkingConfig(thinking_level=request.thinking))
            response = self.client.models.generate_content(model=self.model, contents=contents, config=config)
        except Exception as error:
            if error.__class__.__name__ == "RefreshError":
                raise _adc_error(error) from error
            raise
        parsed = getattr(response, "parsed", None)
        meta = getattr(response, "usage_metadata", None)
        prompt_tokens = getattr(meta, "prompt_token_count", None)
        output_tokens = getattr(meta, "candidates_token_count", None)
        thought_tokens = getattr(meta, "thoughts_token_count", None)
        total_tokens = getattr(meta, "total_token_count", None)
        return LLMResponse(
            parsed if parsed is not None else (response.text or "{}"),
            prompt_tokens=prompt_tokens,
            output_tokens=output_tokens,
            thought_tokens=thought_tokens,
            total_tokens=total_tokens,
            cost=_estimate_cost(self.model, prompt_tokens, output_tokens, thought_tokens),
        )


class GoogleTTS(TTSProvider):
    """Google Cloud Text-to-Speech implementation."""
    name = "google"

    def __init__(self, client, model: str, max_retries: int = 3):
        super().__init__(model, max_retries)
        self.client = client

    @classmethod
    def from_settings(cls, settings):
        project = _require_project(settings)
        _ensure_adc(project)
        from google.api_core.client_options import ClientOptions
        from google.cloud import texttospeech
        prefix = "" if settings.tts_region == "global" else f"{settings.tts_region}-"
        options = ClientOptions(api_endpoint=f"{prefix}texttospeech.googleapis.com")
        client = texttospeech.TextToSpeechClient(client_options=options)
        return cls(client, settings.tts_model, settings.max_retries)

    def resolve_voice(self, locale: str, requested: str) -> str:
        return requested

    def _speak(self, text, locale, voice, style):
        try:
            from google.cloud import texttospeech
            voice_selection = texttospeech.VoiceSelectionParams(
                language_code=locale,
                name=voice,
                model_name=self.model,
            )
            audio_config = texttospeech.AudioConfig(
                audio_encoding=texttospeech.AudioEncoding.LINEAR16
            )

            def synthesize(include_prompt: bool):
                input_request = (
                    texttospeech.SynthesisInput(
                        text=text,
                        prompt=speech_direction(style, locale),
                    )
                    if include_prompt
                    else texttospeech.SynthesisInput(text=text)
                )
                return self.client.synthesize_speech(
                    input=input_request,
                    voice=voice_selection,
                    audio_config=audio_config,
                )

            try:
                response = synthesize(include_prompt=True)
            except Exception as error:
                from google.api_core.exceptions import InvalidArgument

                if not isinstance(error, InvalidArgument):
                    raise
                log.warning(
                    "Google TTS rejected the style prompt; retrying the same narration as plain speech text"
                )
                response = synthesize(include_prompt=False)
            return response.audio_content
        except Exception as error:
            if error.__class__.__name__ == "RefreshError":
                raise _adc_error(error) from error
            raise
