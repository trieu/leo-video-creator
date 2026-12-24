"""Stable, transport-independent API for embedding LEO Video Creator."""
from __future__ import annotations

import logging
import os
from collections.abc import Generator, Mapping
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from typing import Literal, TypeAlias, cast

from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictBytes, StrictStr, field_validator, model_validator

from .config import (
    LANGUAGES,
    SUPPORTED_EXTENSIONS,
    AIProviderName,
    ContentType,
    DistributionType,
    Settings,
    TTSProviderName,
    normalize_language,
)
from .delivery import DeliveryPaths, atomic_deliver
from .jobs import SourceMetadata
from .models import NarrationPlan, VisualPlan
from .runtime import StorageBackend, open_service
from .service import VideoService

JobStatus: TypeAlias = Literal["queued", "running", "succeeded", "failed"]
_log = logging.getLogger(__name__)


class VideoInput(BaseModel):
    """One in-memory upload accepted by the Python API."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    name: StrictStr = Field(
        min_length=1,
        description="Original file name; must not contain path separators.",
    )
    content: StrictBytes = Field(
        min_length=1,
        description="Raw file bytes. Files are stored and hashed without temporary disk copies.",
    )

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
        description=(
            "Source images used for vision analysis and scene backgrounds. "
            "Names must be unique; supported extensions are JPG, JPEG, PNG, WebP, BMP, TIFF, TIF, and AVIF."
        ),
    )
    keywords: tuple[StrictStr, ...] = Field(
        default=(),
        description="Optional search terms or concepts that guide content selection.",
    )
    content_type: ContentType = Field(
        default="learning",
        description="Content objective and narrative strategy.",
    )
    distribution_type: DistributionType = Field(
        default="long_form",
        description="Distribution format that composes with the selected content strategy.",
    )
    summary_enabled: StrictBool = Field(
        default=True,
        description="Generate exactly two localized key-takeaways scenes before the closing card.",
    )
    language: StrictStr = Field(
        default="vi",
        description=(
            "Canonical language for narration, subtitles, summaries, scene text, and the localized closing card. "
            "Supported aliases include `vn` for Vietnamese."
        ),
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
        description=(
            "Author attribution, optional contact details, closing title/CTA, and optional default music. "
            "The closing title and CTA are localized to the request language during generation."
        ),
    )
    music: VideoInput | None = Field(
        default=None,
        description="Optional background-music file. When omitted, the source metadata default may be used.",
    )
    revision: StrictStr = Field(
        default="",
        description="Optional revision tag that changes job identity for otherwise identical inputs.",
    )
    provider: AIProviderName | None = Field(
        default=None,
        description="Language and vision provider override for this request.",
    )
    tts_provider: TTSProviderName | None = Field(
        default=None,
        description="Speech provider override. It may differ from the language and vision provider.",
    )
    authored_narration: NarrationPlan | None = Field(
        default=None,
        description="Pre-authored narration used by requests loaded from Markdown scripts.",
    )
    authored_visuals: VisualPlan | None = Field(
        default=None,
        description="Pre-authored visual plan used by requests loaded from Markdown scripts.",
    )

    @field_validator("images", mode="before")
    @classmethod
    def accept_image_tuples(cls, value: object) -> object:
        if not isinstance(value, (list, tuple)):
            return value
        return tuple(cls._coerce_video_input(item) for item in value)

    @field_validator("music", mode="before")
    @classmethod
    def accept_music_tuple(cls, value: object) -> object:
        return cls._coerce_video_input(value)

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
        if (self.authored_narration is None) != (self.authored_visuals is None):
            raise ValueError("authored_narration and authored_visuals must be provided together")
        return self

    @classmethod
    def from_directory(
        cls,
        input_dir: str | Path,
        *,
        topic: str,
        music_path: str | Path | None = None,
        total_generated_images: int | None = None,
        generation_settings: Settings | None = None,
        **fields,
    ) -> VideoJobRequest:
        """Build a request from supported images in a local directory.

        Files are ordered by name. ``music_path`` is read once into an in-memory
        :class:`VideoInput`, so execution does not depend on later filesystem changes.
        """
        directory = Path(input_dir).expanduser().resolve()
        if not directory.is_dir():
            raise FileNotFoundError(f"Input directory not found: {directory}")
        if total_generated_images is not None:
            from .image import ensure_topic_image

            ensure_topic_image(
                directory,
                topic,
                generation_settings or Settings.from_env(),
                content_type=cast(
                    ContentType,
                    fields.get("content_type", "learning"),
                ),
                language=cast(str, fields.get("language", "vi")),
                total_generated_images=total_generated_images,
            )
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
    def from_script(
        cls,
        path: str | Path,
        *,
        music_path: str | Path | None = None,
        generation_settings: Settings | None = None,
        **fields,
    ) -> VideoJobRequest:
        """Build a request whose narration and visuals come from a Markdown script."""
        from .schema.video_script_planning import VideoScriptPlanning

        source = Path(path).expanduser().resolve()
        planning = VideoScriptPlanning.from_file(
            source,
            generation_settings=generation_settings,
        )
        input_dir = (source.parent / str(planning.job["input_dir"])).resolve()
        raw_keywords = planning.job.get("keywords", ())
        keywords = (
            tuple(raw_keywords)
            if isinstance(raw_keywords, (list, tuple))
            else ()
        )
        script_fields = {
            "topic": str(planning.job["topic"]),
            "keywords": keywords,
            "source_notes": str(planning.job.get("source_notes", "")),
            "content_type": str(planning.job.get("content_type", "learning")),
            "distribution_type": str(
                planning.job.get("distribution_type", "long_form")
            ),
            "summary_enabled": False,
            "language": str(planning.job.get("language", "vi")),
            "voice": planning.job.get("voice"),
            "revision": str(planning.job.get("revision", "")),
            "provider": planning.job.get("provider"),
            "tts_provider": planning.job.get("tts_provider"),
        }
        script_fields.update(fields)
        script_fields["source_metadata"] = SourceMetadata.model_validate(planning.job)
        script_fields["authored_narration"] = planning.narration_plan()
        script_fields["authored_visuals"] = planning.visual_plan()

        if music_path is None:
            background_music = str(planning.job.get("background_music", ""))
            if background_music:
                music_path = source.parent / background_music
        script_fields["music"] = cls._read_optional_input(music_path)
        script_fields["images"] = tuple(
            VideoInput(name=name, content=(input_dir / name).read_bytes())
            for name in planning.image_names
        )
        return cls.model_validate(script_fields)

    @staticmethod
    def _read_optional_input(path: str | Path | None) -> VideoInput | None:
        if path is None:
            return None
        source = Path(path).expanduser().resolve()
        if not source.is_file():
            raise FileNotFoundError(f"Background music not found: {source}")
        return VideoInput(name=source.name, content=source.read_bytes())

    def submission_fields(self) -> dict[str, object]:
        """Convert the public request into arguments accepted by :class:`VideoService`.

        Null provider overrides are omitted so environment-derived providers remain active.
        """
        fields = self.model_dump(exclude={"images", "music"})
        fields = {name: value for name, value in fields.items() if value is not None}
        fields["source_metadata"] = self.source_metadata
        provider = fields.pop("provider", None)
        if provider is not None:
            fields["ai_provider"] = provider
        fields["images"] = [(item.name, item.content) for item in self.images]
        fields["music"] = (
            (self.music.name, self.music.content)
            if self.music is not None
            else None
        )
        return fields

    @staticmethod
    def _coerce_video_input(value: object) -> object:
        if isinstance(value, (tuple, list)):
            if len(value) != 2:
                raise ValueError("File input tuples must contain exactly (name, content)")
            return {"name": value[0], "content": value[1]}
        return value


RequestLike: TypeAlias = VideoJobRequest | Mapping[str, object]
__all__ = [
    "VideoCreator",
    "VideoInput",
    "VideoJobRequest",
    "VideoJobResult",
    "VideoJobSubmission",
    "open_creator",
]


class VideoJobSubmission(BaseModel):
    """Result of registering an immutable, deterministic job."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    job_id: StrictStr = Field(min_length=1, description="Stable persisted job identifier.")
    created: bool = Field(description="Whether this submission created a new job.")
    status: JobStatus = Field(description="Job state immediately after registration.")


class VideoJobResult(BaseModel):
    """Completed job information containing store keys or delivered artifact paths."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    job_id: StrictStr = Field(min_length=1, description="Stable persisted job identifier.")
    video: StrictStr = Field(min_length=1, description="Video artifact-store key or delivered path.")
    voiceover: StrictStr = Field(min_length=1, description="Audio artifact-store key or delivered path.")
    segments: int = Field(ge=0, description="Number of narrated segments.")
    editorial_segments: int = Field(
        default=0,
        ge=0,
        description="Narrated editorial segments, including the opening hook.",
    )
    editorial_content_segments: int = Field(
        default=0,
        ge=0,
        description="Narrated detail segments, excluding the opening hook and summary.",
    )
    summary_segments: int = Field(
        default=0,
        ge=0,
        description="Narrated key-takeaways segments.",
    )
    opening_scenes: int = Field(
        default=1,
        ge=0,
        description="Number of opening visual scenes.",
    )
    closing_scenes: int = Field(
        default=1,
        ge=0,
        description="Number of renderer-owned closing visual scenes.",
    )
    rendered_scenes: int = Field(
        default=0,
        ge=0,
        description="Total visual scenes, including opening, summary, and closing.",
    )
    duration: float = Field(ge=0, description="Video duration in seconds.")
    av_delta_seconds: float = Field(description="Audio/video duration difference in seconds.")
    total_tokens: int = Field(
        default=0,
        ge=0,
        description="Total recorded language-model tokens across all generation attempts.",
    )
    actual_text_model: StrictStr = Field(
        default="",
        description="Text-model identifier used for this completed job.",
    )
    actual_tts_model: StrictStr = Field(
        default="",
        description="Text-to-speech model identifier used for this completed job.",
    )
    total_cost: float | None = Field(
        default=None,
        ge=0,
        description="Recorded model cost in USD, or null when provider cost data is incomplete.",
    )


class VideoCreator:
    """Stable facade for submitting, executing, resuming, and delivering jobs."""

    def __init__(self, service: VideoService):
        self._service = service

    @classmethod
    @contextmanager
    def open(
        cls,
        *,
        settings: Settings | None = None,
        setting_overrides: Mapping[str, object] | None = None,
        storage_backend: StorageBackend | None = None,
        sqlite_path: str | os.PathLike[str] | None = None,
        database_url: str | None = None,
        artifact_dir: str | os.PathLike[str] | None = None,
    ) -> Generator[VideoCreator, None, None]:
        """Open a creator with scoped job, artifact, and checkpoint resources."""
        configured = replace(
            settings or Settings.from_env(),
            **dict(setting_overrides or {}),
        )
        with open_service(
            settings=configured,
            storage_backend=storage_backend,
            sqlite_path=sqlite_path,
            database_url=database_url,
            artifact_dir=artifact_dir,
        ) as service:
            yield cls(service)

    @property
    def service(self) -> VideoService:
        """Expose the configured service for advanced integrations."""
        return self._service

    def submit(self, request: RequestLike) -> VideoJobSubmission:
        """Validate and persist a request, returning its deterministic job ID."""
        validated = self._validate_request(request)
        fields = validated.submission_fields()
        images = cast(list[tuple[str, bytes]], fields.pop("images"))
        music = cast(tuple[str, bytes] | None, fields.pop("music"))
        record, created = self._service.submit(images=images, music=music, **fields)
        return VideoJobSubmission.model_validate({
            "job_id": record.job_id,
            "created": created,
            "status": record.status,
        })

    def execute(self, job_id: str) -> VideoJobResult:
        """Execute, resume, or return a validated cached result for ``job_id``."""
        if not isinstance(job_id, str) or not job_id.strip():
            raise ValueError("job_id must not be empty")
        normalized = job_id.strip()
        result = self._service.execute(normalized)
        return VideoJobResult(job_id=normalized, **result)

    def run(
        self,
        request: RequestLike,
        *,
        output: str | os.PathLike[str] | None = None,
    ) -> VideoJobResult:
        """Submit and execute a request, optionally delivering its artifacts."""
        paths = DeliveryPaths.from_output(output) if output is not None else None
        submission = self.submit(request)
        _log.info(
            "Job %s %s (%s)",
            submission.job_id,
            "created" if submission.created else "already exists",
            submission.status,
        )
        result = self.execute(submission.job_id)
        return self._deliver_result(result, paths) if paths is not None else result

    def deliver(
        self,
        job_id: str,
        output: str | os.PathLike[str],
    ) -> VideoJobResult:
        """Execute a job and atomically copy its final files to a requested path."""
        paths = DeliveryPaths.from_output(output)
        result = self.execute(job_id)
        return self._deliver_result(result, paths)

    def _deliver_result(
        self,
        result: VideoJobResult,
        paths: DeliveryPaths,
    ) -> VideoJobResult:
        atomic_deliver(self._service.store, result.video, paths.video)
        atomic_deliver(self._service.store, result.voiceover, paths.voiceover)
        return result.model_copy(update={
            "video": str(paths.video),
            "voiceover": str(paths.voiceover),
        })

    @staticmethod
    def _validate_request(request: RequestLike) -> VideoJobRequest:
        if isinstance(request, VideoJobRequest):
            return request
        if not isinstance(request, Mapping):
            raise TypeError("request must be a VideoJobRequest or mapping")
        return VideoJobRequest.model_validate(request)


@contextmanager
def open_creator(
    *,
    settings: Settings | None = None,
    setting_overrides: Mapping[str, object] | None = None,
    storage_backend: StorageBackend | None = None,
    sqlite_path: str | os.PathLike[str] | None = None,
    database_url: str | None = None,
    artifact_dir: str | os.PathLike[str] | None = None,
) -> Generator[VideoCreator, None, None]:
    """Open an embeddable creator with scoped job, artifact, and checkpoint resources.

    ``setting_overrides`` are applied to an immutable :class:`Settings` copy before
    provider and storage services are constructed.
    """
    with VideoCreator.open(
        settings=settings,
        setting_overrides=setting_overrides,
        storage_backend=storage_backend,
        sqlite_path=sqlite_path,
        database_url=database_url,
        artifact_dir=artifact_dir,
    ) as creator:
        yield creator
