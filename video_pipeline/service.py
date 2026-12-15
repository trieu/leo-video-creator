"""Use cases for submitting and executing video jobs."""
from __future__ import annotations

import hashlib
import logging
from collections.abc import Callable
from dataclasses import replace

from storage import ArtifactStore, JobRecord, JobStore

from .ai import LLMProvider, TTSProvider, create_llm, create_tts
from .config import Settings
from .jobs import InputFile, JobSpec, SourceMetadata, generation_settings
from .media import FFmpeg
from .pipeline import VideoPipeline
from .visuals import FontProvider

log = logging.getLogger(__name__)
ProviderFactory = Callable[[Settings], tuple[LLMProvider, TTSProvider]]


class JobBusy(RuntimeError):
    """Another worker is executing this job."""


def default_providers(settings: Settings) -> tuple[LLMProvider, TTSProvider]:
    return create_llm(settings), create_tts(settings)


class VideoService:
    """Application service for submitting, executing, and resuming jobs."""
    def __init__(self, settings: Settings, jobs: JobStore, store: ArtifactStore, checkpointer,
                 providers: ProviderFactory = default_providers):
        self.settings, self.jobs, self.store = settings, jobs, store
        self.checkpointer, self.providers = checkpointer, providers

    def submit(self, images: list[tuple[str, bytes]], music: tuple[str, bytes] | None = None,
               **fields) -> tuple[JobRecord, bool]:
        """Persist inputs and register the job. Identical requests return the existing job."""
        fields.pop("request_config", None)
        if len(images) > self.settings.max_images:
            raise ValueError(f"Image count {len(images)} exceeds MAX_IMAGES={self.settings.max_images}")
        if len({name for name, _ in images}) != len(images):
            raise ValueError("Image file names must be unique")

        def describe(item):
            return InputFile(name=item[0], sha256=hashlib.sha256(item[1]).hexdigest())

        fields.setdefault("voice", self.settings.tts_voice)
        source_metadata = SourceMetadata.model_validate(fields.setdefault("source_metadata", SourceMetadata.load()))
        if music is None and (default_music := source_metadata.background_music_path()) is not None:
            if not default_music.is_file():
                raise FileNotFoundError(f"Background music not found: {default_music}")
            music = (default_music.name, default_music.read_bytes())
        spec = JobSpec(images=tuple(describe(i) for i in sorted(images)),
                       music=describe(music) if music else None,
                       generation=generation_settings(self.settings), **fields)
        prefix = f"jobs/{spec.job_id}/inputs"
        uploads = [(f"{prefix}/images/{name}", data) for name, data in images]
        if music:
            uploads.append((f"{prefix}/music/{music[0]}", music[1]))
        for key, data in uploads:  # inputs first: a visible job always has its inputs
            if not self.store.exists(key):
                self.store.put_bytes(key, data)
        record, created = self.jobs.create(spec.job_id, spec.model_dump(mode="json"))
        if not created and record.status == "failed":
            record = self.jobs.requeue(spec.job_id)  # resubmitting resumes a failed job
        return record, created

    def pipeline(self, spec: JobSpec) -> VideoPipeline:
        settings = replace(self.settings, **spec.generation)
        llm, speech = self.providers(settings)
        return VideoPipeline(spec, settings, llm, speech, self.store)

    def execute(self, job_id: str) -> dict:
        with self.jobs.lock(job_id) as acquired:
            if not acquired:
                raise JobBusy(f"{job_id} is already running")
            record = self.jobs.get(job_id)
            cached_result = record.result
            if (record.status == "succeeded" and cached_result is not None
                    and all(self.store.exists(cached_result.get(key, "")) for key in ("video", "voiceover"))):
                return cached_result
            self.jobs.update(job_id, status="running", attempts=record.attempts + 1, error=None)
            try:
                spec = JobSpec.model_validate(record.spec)
                FFmpeg().require()  # fail before any paid call
                FontProvider(spec.language, self.settings.card_font_path).get(32)
                result = self.pipeline(spec).run(self.checkpointer)
            except Exception as error:
                self.jobs.update(job_id, status="failed", error=f"{type(error).__name__}: {error}"[:2000])
                raise
            self.jobs.update(job_id, status="succeeded", result=result)
            return result
