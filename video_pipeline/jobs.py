"""A job is fully described by its spec, and its ID is a hash of that spec."""
from __future__ import annotations

import hashlib
import json
from dataclasses import asdict
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, field_validator

from .config import LANGUAGES, PROFILES, Profile, Settings, normalize_language

PIPELINE_VERSION = "5"  # bump when a code change should produce new videos for old inputs
PROJECT_ROOT = Path(__file__).resolve().parents[1]

# Settings that affect operations or hold secrets, not the produced video.
_OPERATIONAL = {"openrouter_api_key", "openrouter_base_url", "project_id", "gemini_api_key",
                "gemini_location", "tts_region", "http_timeout", "max_retries", "tts_concurrency",
                "card_font_path", "render_workers", "render_cpu_threads"}


class SourceMetadata(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    author: str
    email: str
    website: str
    final_title: str
    call_to_action: str
    background_music: str = ""

    @field_validator("author", "email", "website", "final_title", "call_to_action")
    @classmethod
    def present(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Source metadata values must not be empty")
        return value

    @field_validator("email")
    @classmethod
    def email_format(cls, value: str) -> str:
        if "@" not in value:
            raise ValueError("Source metadata email must contain @")
        return value

    @field_validator("website")
    @classmethod
    def website_format(cls, value: str) -> str:
        if not value.startswith(("http://", "https://")):
            raise ValueError("Source metadata website must start with http:// or https://")
        return value

    @classmethod
    def load(cls, path: Path | None = None) -> SourceMetadata:
        path = path or PROJECT_ROOT / "source-metadata.json"
        return cls.model_validate_json(path.read_text(encoding="utf-8"))

    def background_music_path(self) -> Path | None:
        if not self.background_music.strip():
            return None
        path = Path(self.background_music).expanduser()
        return path if path.is_absolute() else PROJECT_ROOT / path

    def credit_lines(self) -> tuple[str, str, str]:
        return (
            f"Author: {self.author}",
            f"Email: {self.email}",
            f"Website: {self.website}",
        )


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
    source_metadata: SourceMetadata = Field(default_factory=SourceMetadata.load)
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
        value = normalize_language(value)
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
