"""A job is fully described by its spec, and its ID is a hash of that spec."""

from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Mapping
from dataclasses import asdict
from importlib import resources
from pathlib import Path
from typing import Literal

from dotenv import dotenv_values
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt, StrictStr, field_validator, model_validator

from .config import (
    DEFAULT_TOTAL_GENERATED_IMAGES,
    LANGUAGES,
    PROFILES,
    AIProviderName,
    ContentType,
    DistributionType,
    Profile,
    Settings,
    TTSProviderName,
    normalize_language,
)
from .models import NarrationPlan, VisualPlan

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SOURCE_METADATA = PROJECT_ROOT / "sample/input1/source-metadata.json"


def load_pipeline_version(
    env: Mapping[str, str] | None = None,
    project_root: Path = PROJECT_ROOT,
) -> str:
    """Load the pipeline revision from process environment, .env, or .env.example."""
    values = os.environ if env is None else env
    process_value = values.get("PIPELINE_VERSION")
    if process_value and process_value.strip():
        return process_value.strip()

    for path in (project_root / ".env", project_root / ".env.example"):
        file_value = dotenv_values(path).get("PIPELINE_VERSION")
        if file_value and file_value.strip():
            return file_value.strip()
    return "39"


PIPELINE_VERSION = load_pipeline_version()  # bump when code or prompts should invalidate old videos

# Settings that affect operations or hold secrets, not the produced video.
_OPERATIONAL = {
    "openrouter_api_key",
    "openrouter_base_url",
    "openai_api_key",
    "openai_base_url",
    "anthropic_api_key",
    "anthropic_base_url",
    "project_id",
    "gemini_api_key",
    "gemini_location",
    "tts_region",
    "http_timeout",
    "max_retries",
    "tts_concurrency",
    "render_workers",
    "render_cpu_threads",
}


class DuplicateJsonKeyError(ValueError):
    """Raised when a JSON object contains an ambiguous repeated key."""

    pass


def reject_duplicate_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise DuplicateJsonKeyError(f"Duplicate JSON key: {key}")
        result[key] = value
    return result


def load_json_object(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=reject_duplicate_keys)


def load_default_json_object() -> dict:
    if DEFAULT_SOURCE_METADATA.is_file():
        return load_json_object(DEFAULT_SOURCE_METADATA)
    try:
        text = (
            resources.files("leo_video_creator").joinpath("resources/source-metadata.json").read_text(encoding="utf-8")
        )
    except (FileNotFoundError, ModuleNotFoundError):
        raise FileNotFoundError("No source metadata found in the project or installed package") from None
    return json.loads(text, object_pairs_hook=reject_duplicate_keys)


class SourceMetadata(BaseModel):
    """Attribution and presentation metadata persisted with each job."""

    model_config = ConfigDict(extra="ignore", frozen=True)

    author: str = Field(description="Author name shown in the opening source-credit card.")
    email: str | None = Field(
        default=None,
        description="Optional contact email shown in the opening source-credit card.",
    )
    website: str | None = Field(
        default=None,
        description="Optional publisher or organization HTTP(S) website.",
    )
    source_url: str | None = Field(
        default=None,
        description="Canonical original web source URL shown in the opening source-credit card.",
    )
    final_title: str = Field(description="Brand or title centered on the closing scene.")
    call_to_action: str = Field(description="Call-to-action text displayed on the closing scene.")
    background_music: str = Field(
        default="",
        description="Optional relative or absolute background-music path used when no music upload is supplied.",
    )

    @field_validator("author", "final_title", "call_to_action")
    @classmethod
    def present(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Source metadata values must not be empty")
        return value

    @field_validator("email", "website", "source_url", mode="before")
    @classmethod
    def optional_contact(cls, value: object) -> object:
        if value is None:
            return None
        if isinstance(value, str):
            return value.strip() or None
        return value

    @field_validator("email")
    @classmethod
    def email_format(cls, value: str | None) -> str | None:
        if value is not None and "@" not in value:
            raise ValueError("Source metadata email must contain @")
        return value

    @field_validator("website", "source_url")
    @classmethod
    def website_format(cls, value: str | None) -> str | None:
        if value is not None and not value.startswith(("http://", "https://")):
            raise ValueError("Source metadata URL must start with http:// or https://")
        return value

    @classmethod
    def load(cls, path: Path | None = None) -> SourceMetadata:
        if path is not None:
            source_path = path.resolve()
            values = load_json_object(source_path)
            base_dir = source_path.parent
        elif DEFAULT_SOURCE_METADATA.is_file():
            source_path = DEFAULT_SOURCE_METADATA.resolve()
            values = load_json_object(source_path)
            base_dir = source_path.parent
        else:
            values = load_default_json_object()
            base_dir = PROJECT_ROOT
        background_music = values.get("background_music")
        if isinstance(background_music, str) and background_music.strip():
            music_path = Path(background_music).expanduser()
            if not music_path.is_absolute():
                values["background_music"] = str((base_dir / music_path).resolve())
        return cls.model_validate(values)

    def background_music_path(self, base_dir: Path | None = None) -> Path | None:
        if not self.background_music.strip():
            return None
        path = Path(self.background_music).expanduser()
        return path if path.is_absolute() else (base_dir or PROJECT_ROOT) / path

    def credit_lines(self) -> tuple[str, ...]:
        lines = [f"Author: {self.author}"]
        if self.email:
            lines.append(f"Email: {self.email}")
        if self.website:
            lines.append(f"Website: {self.website}")
        if self.source_url:
            lines.append(f"Source URL: {self.source_url}")
        return tuple(lines)


class PipelineRequest(SourceMetadata):
    """Validated, merged CLI and JSON request configuration."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    input_dir: Path | None = None
    topic: StrictStr | None = None
    keywords: tuple[StrictStr, ...] = ()
    source_notes: StrictStr = ""
    output: Path = Path("output/video.mp4")
    content_type: ContentType = Field(
        default="learning",
    )
    distribution_type: DistributionType = "long_form"
    summary_enabled: StrictBool = True
    language: StrictStr = "vi"
    total_generated_images: StrictInt = Field(
        default=DEFAULT_TOTAL_GENERATED_IMAGES,
        ge=1,
        description="Desired number of AI-generated topic images alongside existing source images.",
    )
    voice: StrictStr | None = None
    provider: AIProviderName | None = None
    tts_provider: TTSProviderName | None = None
    revision: StrictStr = ""
    overwrite: StrictBool = False
    job_id: StrictStr | None = None
    storage_backend: Literal["memory", "sqlite", "postgres"] = "sqlite"
    sqlite_path: StrictStr = ".video_store/state.sqlite3"
    database_url: StrictStr | None = None

    @field_validator("language")
    @classmethod
    def normalize_language(cls, value: str) -> str:
        normalized = normalize_language(value)
        if normalized not in LANGUAGES:
            raise ValueError(f"Unsupported language: {normalized}")
        return normalized

    @classmethod
    def resolve(cls, config_path: Path | None = None, cli_overrides: dict | None = None) -> PipelineRequest:
        config_path = config_path.resolve() if config_path else None
        if config_path and config_path != DEFAULT_SOURCE_METADATA:
            config_values = load_json_object(config_path)
            base_dir = config_path.parent
        else:
            config_values = load_default_json_object()
            base_dir = DEFAULT_SOURCE_METADATA.parent

        return cls.resolve_values(config_values, base_dir, cli_overrides)

    @classmethod
    def resolve_values(
        cls,
        config_values: Mapping[str, object],
        base_dir: Path,
        cli_overrides: dict | None = None,
    ) -> PipelineRequest:
        """Resolve complete configuration values relative to an explicit base directory."""
        cli_overrides = cli_overrides or {}
        config_values = dict(config_values)
        default_values = load_default_json_object()
        values = {**default_values, **config_values, **cli_overrides}
        if config_values != default_values:
            for name in ("email", "website"):
                if name not in config_values and name not in cli_overrides:
                    values[name] = None
        cli_keys = set(cli_overrides)

        for name in ("input_dir", "output", "background_music", "sqlite_path"):
            if name not in values:
                continue
            value = values[name]
            if value is None or value == "":
                continue
            path = Path(str(value)).expanduser()
            if not path.is_absolute():
                if name in cli_keys:
                    origin = Path.cwd()
                elif config_values != default_values and name not in config_values:
                    origin = DEFAULT_SOURCE_METADATA.parent
                else:
                    origin = base_dir
                path = origin / path
            values[name] = str(path.resolve())

        return cls.model_validate(values)

    @property
    def source_metadata(self) -> SourceMetadata:
        return SourceMetadata.model_validate(
            {
                "author": self.author,
                "email": self.email,
                "website": self.website,
                "source_url": self.source_url,
                "final_title": self.final_title,
                "call_to_action": self.call_to_action,
                "background_music": self.background_music,
            }
        )


class InputFile(BaseModel):
    """Immutable reference to one uploaded input by name and SHA-256."""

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
    """Complete reproducible definition and identity of one video job."""

    model_config = ConfigDict(extra="forbid", frozen=True, populate_by_name=True)

    topic: str
    keywords: tuple[str, ...] = ()
    content_type: ContentType = "learning"
    distribution_type: DistributionType = "long_form"
    summary_enabled: StrictBool = True
    language: str = "vi"
    voice: str = "Kore"
    source_notes: str = ""
    source_metadata: SourceMetadata = Field(default_factory=SourceMetadata.load)
    images: tuple[InputFile, ...] = ()
    music: InputFile | None = None
    authored_narration: NarrationPlan | None = None
    authored_visuals: VisualPlan | None = None
    generation: dict = {}  # settings frozen at submit time, so every worker renders the same video
    revision: str = ""  # set to force a new video from identical inputs
    pipeline_version: str = PIPELINE_VERSION

    @model_validator(mode="after")
    def authored_plans_are_paired(self) -> JobSpec:
        if (self.authored_narration is None) != (self.authored_visuals is None):
            raise ValueError("authored_narration and authored_visuals must be provided together")
        return self

    @field_validator("topic")
    @classmethod
    def topic_present(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Topic must not be empty")
        return value.strip()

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
        return PROFILES[self.content_type]

    @property
    def language_name(self) -> str:
        return LANGUAGES[self.language][0]

    @property
    def locale(self) -> str:
        return LANGUAGES[self.language][1]


def generation_settings(settings: Settings) -> dict:
    return {k: v for k, v in asdict(settings).items() if k not in _OPERATIONAL}
