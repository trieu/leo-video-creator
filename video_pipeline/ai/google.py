"""Vertex AI Gemini and Google Cloud Text-to-Speech. SDKs are imported lazily."""
from __future__ import annotations

import mimetypes
from pathlib import Path

from .base import LLMProvider, LLMResponse, TTSProvider, speech_direction


def image_mime(path: Path) -> str:
    mime, _ = mimetypes.guess_type(path)
    if path.suffix.lower() == ".avif":
        mime = "image/avif"
    if not mime or not mime.startswith("image/"):
        raise ValueError(f"Unsupported image: {path}")
    return mime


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
                blob = types.Blob(mime_type=image_mime(path), data=Path(path).read_bytes())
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
        return LLMResponse(
            parsed if parsed is not None else (response.text or "{}"),
            prompt_tokens=getattr(meta, "prompt_token_count", None),
            output_tokens=getattr(meta, "candidates_token_count", None),
            thought_tokens=getattr(meta, "thoughts_token_count", None),
            total_tokens=getattr(meta, "total_token_count", None))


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
            response = self.client.synthesize_speech(
                input=texttospeech.SynthesisInput(text=text, prompt=speech_direction(style, locale)),
                voice=texttospeech.VoiceSelectionParams(language_code=locale, name=voice, model_name=self.model),
                audio_config=texttospeech.AudioConfig(audio_encoding=texttospeech.AudioEncoding.LINEAR16))
            return response.audio_content
        except Exception as error:
            if error.__class__.__name__ == "RefreshError":
                raise _adc_error(error) from error
            raise
