"""Abstract providers. Retry, parsing and caching live here; vendors implement one method."""
from __future__ import annotations

import hashlib
import io
import json
import logging
import mimetypes
import re
import threading
import time
from abc import ABC, abstractmethod
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, TypeVar

import httpx
from pydantic import BaseModel

if TYPE_CHECKING:
    from ..config import Settings

log = logging.getLogger(__name__)
T = TypeVar("T")
M = TypeVar("M", bound=BaseModel)
RETRYABLE_CODES = {408, 429, 500, 502, 503, 504, 529}
_FENCE = re.compile(r"^\s*```(?:json)?\s*|\s*```\s*$")


def image_content(path: Path, supported_mimes: frozenset[str]) -> tuple[str, bytes]:
    """Return SDK-supported image bytes, converting uncommon supported inputs to JPEG."""
    mime, _ = mimetypes.guess_type(path)
    if path.suffix.lower() == ".avif":
        mime = "image/avif"
    if not mime or not mime.startswith("image/"):
        raise ValueError(f"Unsupported image: {path}")
    data = path.read_bytes()
    if mime in supported_mimes:
        return mime, data

    try:
        from PIL import Image

        buffer = io.BytesIO()
        with Image.open(path) as image:
            image.convert("RGB").save(buffer, format="JPEG", quality=95)
        return "image/jpeg", buffer.getvalue()
    except OSError as error:
        raise ValueError(f"Unsupported image: {path}") from error


def speech_direction(style: str, locale: str) -> str:
    from ..config import LANGUAGES

    language = next(
        (name for name, expected_locale in LANGUAGES.values() if expected_locale == locale),
        locale,
    )
    direction = (
        f"Speak only in {language} ({locale}). The input is the final narration script, not OCR "
        "or source material; do not translate the script into any other language. Do not switch "
        "language based on English, image text, names, numbers, "
        "units, abbreviations, or other source-language fragments. Pronounce all numbers and "
        f"symbols using natural {language} words. Keep the same speaker and pronunciation "
        "throughout the video."
    )
    return f"{direction} {style.strip()}".strip()


def is_transient(error: Exception) -> bool:
    seen: set[int] = set()
    current: Exception | None = error
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        status = getattr(current, "status_code", None)
        if status is None:
            response = getattr(current, "response", None)
            status = getattr(response, "status_code", None)
        if (status in RETRYABLE_CODES
                or getattr(current, "code", None) in RETRYABLE_CODES
                or getattr(current, "retryable", False)
                or isinstance(current, (ConnectionError, TimeoutError, httpx.TransportError))):
            return True

        error_type = type(current)
        if (error_type.__module__.split(".", 1)[0] in {"anthropic", "openai"}
                and error_type.__name__ in {"APIConnectionError", "APITimeoutError"}):
            return True

        nested = current.__cause__ or current.__context__
        current = nested if isinstance(nested, Exception) else None
    return False


def with_retry(fn: Callable[[], T], attempts: int, sleep: Callable[[float], None] = time.sleep) -> T:
    if attempts < 1:
        raise ValueError("attempts must be >= 1")
    for attempt in range(1, attempts + 1):
        try:
            return fn()
        except Exception as error:
            if attempt == attempts or not is_transient(error):
                raise
            log.warning("Transient error (attempt %d/%d): %s", attempt, attempts, error)
            in_flight_credit = (
                getattr(error, "code", None) == 402
                and "in-flight" in str(error).casefold()
            )
            sleep(5 * (2 ** (attempt - 1)) if in_flight_credit else 2 ** attempt)
    raise AssertionError("retry loop did not run")


@dataclass(frozen=True)
class LLMRequest:
    """Inputs for one structured language-model call."""
    prompt: str
    schema: type[BaseModel]
    images: tuple[Path, ...] = ()
    media: str = "LOW"
    thinking: str = "LOW"
    label: str = "generation"


@dataclass(frozen=True)
class LLMResponse:
    """Normalized provider response and optional usage counters."""
    content: str | dict | BaseModel | None
    prompt_tokens: int | None = None
    output_tokens: int | None = None
    thought_tokens: int | None = None
    total_tokens: int | None = None
    cost: float | None = None


class InvalidResponse(ValueError):
    """The model answered, but not with valid data. Carries usage because the call was billed."""

    def __init__(self, message: str, usage: dict):
        super().__init__(message)
        self.usage = usage


class LLMProvider(ABC):
    """Structured (schema-constrained), optionally multimodal generation."""

    name: str

    def __init__(self, model: str, max_retries: int = 3):
        if not model:
            raise ValueError("model must not be empty")
        if max_retries < 1:
            raise ValueError("max_retries must be >= 1")
        self.model, self.max_retries = model, max_retries

    @classmethod
    @abstractmethod
    def from_settings(cls, settings: Settings) -> LLMProvider: ...

    @abstractmethod
    def _complete(self, request: LLMRequest) -> LLMResponse:
        """One raw API call."""

    def generate(self, prompt: str, schema: type[M], *, images: Sequence[Path] = (), media: str = "LOW",
                 thinking: str = "LOW", label: str = "generation") -> tuple[M, dict]:
        request = LLMRequest(prompt, schema, tuple(images), media, thinking, label)
        response = with_retry(lambda: self._complete(request), self.max_retries)
        usage = {"node": label, "provider": self.name, "model": self.model,
                 "prompt_tokens": response.prompt_tokens, "output_tokens": response.output_tokens,
                 "thought_tokens": response.thought_tokens, "total_tokens": response.total_tokens,
                 "cost": response.cost}
        log.info("LLM usage: %s", usage)
        try:
            return self._parse(response.content, schema), usage
        except ValueError as error:
            raise InvalidResponse(f"Response does not match {schema.__name__}: {error}", usage) from error

    @staticmethod
    def _parse(content, schema: type[M]) -> M:
        if isinstance(content, schema):
            return content
        if isinstance(content, str):
            return schema.model_validate_json(_FENCE.sub("", content))
        return schema.model_validate(content)


class TTSProvider(ABC):
    """Speech synthesis returning a PCM16 WAV file."""

    name: str

    def __init__(self, model: str, max_retries: int = 3):
        if not model:
            raise ValueError("model must not be empty")
        if max_retries < 1:
            raise ValueError("max_retries must be >= 1")
        self.model, self.max_retries = model, max_retries

    @property
    def cache_id(self) -> str:
        return f"{self.name}:{self.model}"

    @classmethod
    @abstractmethod
    def from_settings(cls, settings: Settings) -> TTSProvider: ...

    @abstractmethod
    def resolve_voice(self, locale: str, requested: str) -> str:
        """Return a provider-compatible voice for the requested locale."""

    @abstractmethod
    def _speak(self, text: str, locale: str, voice: str, style: str) -> bytes:
        """One raw API call returning WAV bytes."""

    def synthesize(self, text: str, locale: str, voice: str, style: str) -> bytes:
        resolved_voice = self.resolve_voice(locale, voice)
        audio = with_retry(lambda: self._speak(text, locale, resolved_voice, style), self.max_retries)
        if not audio:
            raise RuntimeError("TTS returned empty audio")
        return audio


class CachingTTS(TTSProvider):
    """Decorator: a rerun after a failure does not pay for the same sentence twice."""
    _locks_guard = threading.Lock()
    _locks: dict[str, tuple[threading.Lock, int]] = {}

    def __init__(self, inner: TTSProvider, store, prefix: str = "cache/tts"):
        """`store` is any object with exists / get_bytes / put_bytes (see storage.ArtifactStore)."""
        super().__init__(inner.model, inner.max_retries)
        self.name, self.inner, self.store, self.prefix = inner.name, inner, store, prefix

    @property
    def cache_id(self) -> str:
        return self.inner.cache_id

    @classmethod
    def from_settings(cls, settings):
        del settings
        raise TypeError("CachingTTS wraps another provider")

    def resolve_voice(self, locale: str, requested: str) -> str:
        return self.inner.resolve_voice(locale, requested)

    def _speak(self, text, locale, voice, style):
        return self.inner.synthesize(text, locale, voice, style)

    def synthesize(self, text, locale, voice, style):
        voice = self.resolve_voice(locale, voice)
        key = json.dumps([self.cache_id, text, locale, voice, style], ensure_ascii=False)
        path = f"{self.prefix}/{hashlib.sha256(key.encode()).hexdigest()}.wav"
        with self._locks_guard:
            lock, users = self._locks.get(path, (threading.Lock(), 0))
            self._locks[path] = (lock, users + 1)
        try:
            with lock:
                if self.store.exists(path):
                    return self.store.get_bytes(path)
                audio = self._speak(text, locale, voice, style)
                self.store.put_bytes(path, audio)
                return audio
        finally:
            with self._locks_guard:
                lock, users = self._locks[path]
                if users == 1:
                    del self._locks[path]
                else:
                    self._locks[path] = (lock, users - 1)
