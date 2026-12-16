"""Stable, transport-independent API for embedding LEO Video Creator."""
from __future__ import annotations

import uuid
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, StrictStr, field_validator, model_validator

from .config import (
    LANGUAGES,
    SUPPORTED_EXTENSIONS,
    Settings,
    normalize_language,
)
from .jobs import PipelineRequest, SourceMetadata
from .runtime import open_service
from .service import VideoService


class VideoInput(BaseModel):
    """One in-memory upload accepted by the Python API."""

    model_config = ConfigDict(frozen=True)

    name: StrictStr = Field(description="Original file name; must not contain path separators.")
    content: bytes = Field(description="Raw file bytes. Files are stored and hashed without temporary disk copies.")

    @model_validator(mode="after")
    def valid_name(self) -> VideoInput:
        if not self.name or "/" in self.name or "\\" in self.name or self.name in {".", ".."}:
            raise ValueError(f"Invalid input file name: {self.name!r}")
        return self


class VideoJobRequest(BaseModel):
    """Validated job request shared by Python, CLI, and web integrations.

    Instances are immutable and are converted to an internal :class:`JobSpec` at submission
    time. The same request fields and validation rules are used by the shell CLI and
    ``VideoCreator``.
    """

    model_config = ConfigDict(frozen=True, extra="forbid", populate_by_name=True)

    topic: StrictStr = Field(
        min_length=1,
        description="Required topic or subject that the narration explains.",
        examples=["What is a customer data platform?"],
    )
    images: tuple[VideoInput, ...] = Field(
        default=(),
        description="Source images used for vision analysis and scene backgrounds. Duplicate names are rejected.",
    )
    keywords: tuple[StrictStr, ...] = Field(
        default=(),
        description="Optional search terms or concepts that guide content selection.",
    )
    content_type: Literal[
        "learning",
        "creative_ad",
        "business_report",
        "book_summary",
        "promotional",
        "documentary",
        "news_analysis",
    ] = Field(
        default="learning",
        description="Content objective and narrative strategy.",
    )
    distribution_type: Literal["long_form", "short_form"] = Field(
        default="long_form",
        description="Distribution format that composes with the selected content strategy.",
    )
    language: StrictStr = Field(
        default="vi",
        description="Canonical narration language code. Supported aliases include `vn` for Vietnamese.",
        examples=["en", "vi", "ja"],
    )
    source_notes: StrictStr = Field(
        default="",
        description="Optional source context or constraints; treated as high-priority user evidence.",
    )
    voice: StrictStr | None = Field(
        default=None,
        description="Optional provider-compatible voice override. When omitted, the configured TTS voice is used.",
        examples=["Kore", "Puck"],
    )
    source_metadata: SourceMetadata = Field(
        default_factory=SourceMetadata.load,
        description="Author attribution and closing scene content persisted with the job.",
    )
    music: VideoInput | None = Field(
        default=None,
        description="Optional background-music file. When omitted, the source metadata default may be used.",
    )
    revision: StrictStr = Field(
        default="",
        description="Optional revision tag that changes job identity for otherwise identical inputs.",
    )
    provider: Literal["google", "openrouter"] | None = Field(
        default=None,
        description="Language and vision provider override for this request.",
    )
    tts_provider: Literal["google", "openrouter"] | None = Field(
        default=None,
        description="Speech provider override. It may differ from the language and vision provider.",
    )

    @field_validator("images", mode="before")
    @classmethod
    def accept_image_tuples(cls, value) -> object:
        return tuple(VideoInput(name=item[0], content=item[1])
                     if isinstance(item, (tuple, list)) else item for item in value)

    @field_validator("music", mode="before")
    @classmethod
    def accept_music_tuple(cls, value) -> object:
        if isinstance(value, (tuple, list)):
            return VideoInput(name=value[0], content=value[1])
        return value

    @field_validator("topic")
    @classmethod
    def topic_present(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("topic must not be empty")
        return value

    @field_validator("language")
    @classmethod
    def normalize_supported_language(cls, value: str) -> str:
        normalized = normalize_language(value)
        if normalized not in LANGUAGES:
            raise ValueError(
                f"Unsupported language {value!r}; choose from: {', '.join(LANGUAGES)}"
            )
        return normalized

    @model_validator(mode="after")
    def valid_images(self) -> VideoJobRequest:
        if len({item.name for item in self.images}) != len(self.images):
            raise ValueError("Image file names must be unique")
        unsupported = [
            item.name for item in self.images
            if Path(item.name).suffix.lower() not in SUPPORTED_EXTENSIONS
        ]
        if unsupported:
            raise ValueError(
                f"Unsupported image extensions: {', '.join(sorted(unsupported))}"
            )
        return self

    @classmethod
    def from_directory(
        cls,
        input_dir: str | Path,
        *,
        topic: str,
        music_path: str | Path | None = None,
        **fields,
    ) -> VideoJobRequest:
        """Build a request from local files, matching the shell workflow."""
        directory = Path(input_dir).expanduser().resolve()
        if not directory.is_dir():
            raise FileNotFoundError(f"Input directory not found: {directory}")
        paths = sorted(
            path
            for path in directory.iterdir()
            if path.is_file() and path.suffix.lower() in SUPPORTED_EXTENSIONS
        )
        music = cls._read_optional_input(music_path)
        return cls(
            topic=topic,
            images=tuple(VideoInput(name=path.name, content=path.read_bytes()) for path in paths),
            music=music,
            **fields,
        )

    @classmethod
    def from_pipeline_request(cls, request: PipelineRequest) -> VideoJobRequest:
        """Build a request from merged CLI/JSON defaults."""
        if request.input_dir is None:
            raise ValueError("input_dir is required when creating a video")
        if not request.topic:
            raise ValueError("topic is required when creating a video")
        revision = request.revision
        if request.overwrite:
            revision = f"overwrite-{uuid.uuid4().hex}"
        return cls.from_directory(
            request.input_dir,
            topic=request.topic,
            keywords=request.keywords,
            source_notes=request.source_notes,
            content_type=request.content_type,
            distribution_type=request.distribution_type,
            language=request.language,
            voice=request.voice,
            source_metadata=request.source_metadata,
            music_path=request.background_music or None,
            revision=revision,
            provider=request.provider,
            tts_provider=request.tts_provider,
        )

    @staticmethod
    def _read_optional_input(path: str | Path | None) -> VideoInput | None:
        if path is None:
            return None
        source = Path(path).expanduser().resolve()
        if not source.is_file():
            raise FileNotFoundError(f"Background music not found: {source}")
        return VideoInput(name=source.name, content=source.read_bytes())

    def submission_fields(self) -> dict:
        """Translate the public model to the internal application-service contract."""
        fields = self.model_dump(exclude={"images", "music"}, exclude_none=True)
        fields["source_metadata"] = self.source_metadata
        if fields.get("provider"):
            fields["ai_provider"] = fields.pop("provider")
        if fields.get("tts_provider"):
            fields["tts_provider"] = fields["tts_provider"]
        fields["images"] = [(item.name, item.content) for item in self.images]
        fields["music"] = (
            (self.music.name, self.music.content)
            if self.music is not None
            else None
        )
        return fields


class VideoJobSubmission(BaseModel):
    """Result of registering a job."""

    model_config = ConfigDict(frozen=True)

    job_id: str
    created: bool
    status: str


class VideoJobResult(BaseModel):
    """Completed job information containing artifact-store keys."""

    model_config = ConfigDict(frozen=True)

    job_id: str
    video: str
    voiceover: str
    segments: int
    duration: float
    av_delta_seconds: float


class VideoCreator:
    """Object-oriented facade for submitting, executing, and resuming jobs."""

    def __init__(self, service: VideoService):
        self._service = service

    @property
    def service(self) -> VideoService:
        """Expose the configured service for advanced integrations."""
        return self._service

    def submit(self, request: VideoJobRequest | Mapping) -> VideoJobSubmission:
        validated = (
            request
            if isinstance(request, VideoJobRequest)
            else VideoJobRequest.model_validate(request)
        )
        record, created = self._service.submit(**validated.submission_fields())
        return VideoJobSubmission(job_id=record.job_id, created=created, status=record.status)

    def execute(self, job_id: str) -> VideoJobResult:
        result = self._service.execute(job_id)
        return VideoJobResult(job_id=job_id, **result)

    def run(self, request: VideoJobRequest | Mapping) -> VideoJobResult:
        submission = self.submit(request)
        return self.execute(submission.job_id)

    def deliver(self, job_id: str, output: str | Path) -> VideoJobResult:
        """Execute a job and atomically copy its final files to a requested path."""
        from .cli import DeliveryPaths, atomic_deliver

        result = self.execute(job_id)
        paths = DeliveryPaths.from_output(Path(output))
        atomic_deliver(self._service.store, result.video, paths.video)
        atomic_deliver(self._service.store, result.voiceover, paths.voiceover)
        return result.model_copy(update={
            "video": str(paths.video),
            "voiceover": str(paths.voiceover),
        })


@contextmanager
def open_creator(
    *,
    settings: Settings | None = None,
    setting_overrides: Mapping[str, object] | None = None,
    storage_backend: str | None = None,
    sqlite_path: str | Path | None = None,
    database_url: str | None = None,
    artifact_dir: str | Path | None = None,
) -> Iterator[VideoCreator]:
    """Open an embeddable creator with correctly scoped database resources."""
    with open_service(
        settings=settings,
        storage_backend=storage_backend,
        sqlite_path=sqlite_path,
        database_url=database_url,
        artifact_dir=artifact_dir,
    ) as service:
        if setting_overrides:
            service.settings = replace(service.settings, **dict(setting_overrides))
        yield VideoCreator(service)