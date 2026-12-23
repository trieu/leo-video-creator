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
        fields.setdefault("voice", self.settings.tts_voice)
        metadata = SourceMetadata.model_validate(
            fields.setdefault("source_metadata", SourceMetadata.load())
        )
        music = self._default_music(metadata, music)
        generation = generation_settings(self.settings)
        for name in ("ai_provider", "tts_provider"):
            if fields.get(name) is not None:
                generation[name] = fields.pop(name)
            else:
                fields.pop(name, None)
        spec = self._build_spec(images, music, fields, generation)
        self._persist_inputs(spec, images, music)
        record, created = self.jobs.create(spec.job_id, spec.model_dump(mode="json"))
        if not created and record.status == "failed":
            record = self.jobs.requeue(spec.job_id)  # resubmitting resumes a failed job
        return record, created

    def _build_spec(
        self,
        images: list[tuple[str, bytes]],
        music: tuple[str, bytes] | None,
        fields: dict,
        generation: dict,
    ) -> JobSpec:
        self._validate_uploads(images)
        return JobSpec(
            images=tuple(self._describe(item) for item in sorted(images)),
            music=self._describe(music) if music else None,
            generation=generation,
            **fields,
        )

    @staticmethod
    def _describe(item: tuple[str, bytes]) -> InputFile:
        return InputFile(name=item[0], sha256=hashlib.sha256(item[1]).hexdigest())

    def _validate_uploads(self, images: list[tuple[str, bytes]]) -> None:
        if len(images) > self.settings.max_images:
            raise ValueError(f"Image count {len(images)} exceeds MAX_IMAGES={self.settings.max_images}")
        if len({name for name, _ in images}) != len(images):
            raise ValueError("Image file names must be unique")

    @staticmethod
    def _default_music(
        metadata: SourceMetadata,
        music: tuple[str, bytes] | None,
    ) -> tuple[str, bytes] | None:
        if music is not None:
            return music
        path = metadata.background_music_path()
        if path is None:
            return None
        if not path.is_file():
            raise FileNotFoundError(f"Background music not found: {path}")
        return path.name, path.read_bytes()

    def _persist_inputs(
        self,
        spec: JobSpec,
        images: list[tuple[str, bytes]],
        music: tuple[str, bytes] | None,
    ) -> None:
        prefix = f"jobs/{spec.job_id}/inputs"
        uploads = [(f"{prefix}/images/{name}", data) for name, data in images]
        if music:
            uploads.append((f"{prefix}/music/{music[0]}", music[1]))
        for key, data in uploads:
            digest = hashlib.sha256(data).hexdigest()
            if not self.store.exists(key) or self.store.sha256(key) != digest:
                self.store.put_bytes(key, data)

    def settings_for(self, spec: JobSpec) -> Settings:
        return replace(self.settings, **spec.generation)

    def pipeline(self, spec: JobSpec) -> VideoPipeline:
        settings = self.settings_for(spec)
        if spec.authored_narration is not None and self.providers is default_providers:
            llm, speech = None, create_tts(settings)
        else:
            llm, speech = self.providers(settings)
        return VideoPipeline(spec, settings, llm, speech, self.store)

    def execute(self, job_id: str) -> dict:
        with self.jobs.lock(job_id) as acquired:
            if not acquired:
                raise JobBusy(f"{job_id} is already running")
            record = self.jobs.get(job_id)
            cached_result = record.result
            spec = JobSpec.model_validate(record.spec)
            if record.status == "succeeded" and cached_result is not None and self._result_is_valid(
                spec, cached_result
            ):
                return self._with_result_usage(spec, cached_result)
            self.jobs.update(job_id, status="running", attempts=record.attempts + 1, error=None)
            try:
                result = self._execute(spec)
            except Exception as error:
                self.jobs.update(job_id, status="failed", error=f"{type(error).__name__}: {error}"[:2000])
                raise
            self.jobs.update(job_id, status="succeeded", result=result)
            return self._with_result_usage(spec, result)

    def _with_result_usage(self, spec: JobSpec, result: dict) -> dict:
        """Hydrate current result metadata for completed and legacy jobs."""
        payload = dict(result)
        usage_key = f"jobs/{spec.job_id}/usage.json"
        usage = self.store.get_json(usage_key) if self.store.exists(usage_key) else []
        if not isinstance(usage, list):
            raise ValueError("Persisted usage metadata must be a list")
        total_tokens, total_cost = VideoPipeline._usage_totals(usage)
        models = {
            record.get("model")
            for record in usage
            if isinstance(record, dict) and isinstance(record.get("model"), str) and record["model"]
        }
        if len(models) > 1:
            raise ValueError(f"Persisted usage contains multiple text models: {sorted(models)}")
        settings = self.settings_for(spec)
        tts_provider = settings.tts_provider or settings.ai_provider
        tts_models = {
            "google": settings.tts_model,
            "openai": settings.openai_tts_model,
            "openrouter": settings.openrouter_tts_model,
        }
        payload.setdefault("total_tokens", total_tokens)
        payload.setdefault("actual_text_model", next(iter(models), ""))
        payload.setdefault("actual_tts_model", tts_models.get(tts_provider, ""))
        payload.setdefault("total_cost", total_cost)
        return payload

    def _result_is_valid(self, spec: JobSpec, result: dict) -> bool:
        completed = VideoPipeline(spec, self.settings_for(spec), None, None, self.store)
        result_key = completed.key(completed.ARTIFACTS["assemble"])
        if not self.store.exists(result_key) or self.store.get_json(result_key) != result:
            return False
        return all(completed.done(node) for node in completed.ARTIFACTS)

    def _execute(self, spec: JobSpec) -> dict:
        FFmpeg().require()  # fail before any paid call
        FontProvider(spec.language, self.settings.card_font_path).get(32)
        return self.pipeline(spec).run(self.checkpointer)
