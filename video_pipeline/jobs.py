"""A job is fully described by its spec, and its ID is a hash of that spec."""
from __future__ import annotations

import hashlib
import json
from dataclasses import asdict

from pydantic import BaseModel, ConfigDict, field_validator

from .config import LANGUAGES, PROFILES, Profile, Settings

PIPELINE_VERSION = "3"  # bump when a code change should produce new videos for old inputs

# Settings that affect operations or hold secrets, not the produced video.
_OPERATIONAL = {"openrouter_api_key", "openrouter_base_url", "project_id", "gemini_api_key",
                "gemini_location", "tts_region", "http_timeout", "max_retries", "tts_concurrency",
                "card_font_path"}


class InputFile(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    name: str
    sha256: str

    @field_validator("name")
    @classmethod
    def plain_name(cls, name: str) -> str:
        if not name or "/" in name or "\\" in name or name in (".", ".."):
            raise ValueError(f"Invalid input file name: {name!r}")
        return name


class JobSpec(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    topic: str
    keywords: tuple[str, ...] = ()
    video_type: str = "learning"
    language: str = "vi"
    voice: str = "Kore"
    source_notes: str = ""
    images: tuple[InputFile, ...] = ()
    music: InputFile | None = None
    generation: dict = {}       # settings frozen at submit time, so every worker renders the same video
    revision: str = ""          # set to force a new video from identical inputs
    pipeline_version: str = PIPELINE_VERSION

    @field_validator("topic")
    @classmethod
    def topic_present(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Topic must not be empty")
        return value.strip()

    @field_validator("video_type")
    @classmethod
    def known_type(cls, value: str) -> str:
        if value not in PROFILES:
            raise ValueError(f"Invalid video type: {value}")
        return value

    @field_validator("language")
    @classmethod
    def known_language(cls, value: str) -> str:
        if value not in LANGUAGES:
            raise ValueError(f"Unsupported language: {value}")
        return value

    @property
    def job_id(self) -> str:
        canonical = json.dumps(self.model_dump(mode="json"), sort_keys=True, ensure_ascii=False)
        return f"vid-{hashlib.sha256(canonical.encode()).hexdigest()[:24]}"

    @property
    def profile(self) -> Profile:
        return PROFILES[self.video_type]

    @property
    def language_name(self) -> str:
        return LANGUAGES[self.language][0]

    @property
    def locale(self) -> str:
        return LANGUAGES[self.language][1]


def generation_settings(settings: Settings) -> dict:
    return {k: v for k, v in asdict(settings).items() if k not in _OPERATIONAL}
