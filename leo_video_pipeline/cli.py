"""Command-line entry point for local video generation."""
from __future__ import annotations

import argparse
import json
import logging
import os
import uuid
from dataclasses import replace
from pathlib import Path

from dotenv import load_dotenv

from .ai import LLM_PROVIDERS, TTS_PROVIDERS
from .config import CONTENT_TYPES, DISTRIBUTION_TYPES, LANGUAGE_ALIASES, LANGUAGES, Settings, normalize_language
from .core_api import VideoCreator, VideoJobRequest, VideoJobResult
from .delivery import DeliveryPaths, atomic_deliver
from .jobs import DEFAULT_SOURCE_METADATA, PipelineRequest
from .runtime import open_service


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="LEO Video Creator - AI narration-to-video pipeline")
    p.add_argument("--source-metadata", type=Path, help="JSON file containing metadata and CLI defaults")
    p.add_argument("--input-dir", type=Path)
    p.add_argument("--topic")
    p.add_argument("--keywords", nargs="*")
    p.add_argument("--source-notes")
    p.add_argument("--output", type=Path)
    p.add_argument("--content-type", dest="content_type", choices=CONTENT_TYPES)
    p.add_argument("--distribution-type", dest="distribution_type",
                   choices=DISTRIBUTION_TYPES)
    p.add_argument("--no-summary", dest="summary_enabled", action="store_false", default=None,
                       help="disable the two-scene key-takeaways section")
    p.add_argument("--language", choices=[*LANGUAGES, *LANGUAGE_ALIASES], type=normalize_language)
    p.add_argument("--voice")
    p.add_argument("--music", "--background-music", type=Path,
                   help="override background_music from source-metadata.json")
    p.add_argument("--author")
    p.add_argument("--email")
    p.add_argument("--website")
    p.add_argument("--final-title")
    p.add_argument("--call-to-action", "--cal-to-action", dest="call_to_action")
    p.add_argument("--provider", choices=list(LLM_PROVIDERS), help="overrides AI_PROVIDER")
    p.add_argument("--tts-provider", choices=list(TTS_PROVIDERS), help="overrides TTS_PROVIDER")
    p.add_argument("--storage-backend", choices=["memory", "sqlite", "postgres"])
    p.add_argument("--sqlite-path", type=Path)
    p.add_argument("--database-url")
    p.add_argument("--revision", help="change to force a new video from the same inputs")
    p.add_argument("-f", "--force", "--overwrite", dest="overwrite", action="store_true",
                   default=None, help="rerender and replace the output even when the identical request succeeded before")
    p.add_argument("--job-id", help="execute or resume an already submitted job")
    return p


def apply_overrides(settings: Settings, args: argparse.Namespace) -> Settings:
    changes = {"ai_provider": args.provider, "tts_provider": args.tts_provider}
    return replace(settings, **{k: v for k, v in changes.items() if v})


def resolve_request(args: argparse.Namespace) -> argparse.Namespace:
    if getattr(args, "request_config", None) is not None:
        return args

    resolved = argparse.Namespace(**vars(args))
    config_path = resolved.source_metadata.resolve() if resolved.source_metadata else None
    cli_overrides = {}

    def cli_path(value: Path) -> str:
        path = value.expanduser()
        return str((path if path.is_absolute() else Path.cwd() / path).resolve())

    for arg_name, config_name in (
        ("topic", "topic"),
        ("keywords", "keywords"),
        ("source_notes", "source_notes"),
        ("voice", "voice"),
        ("provider", "provider"),
        ("tts_provider", "tts_provider"),
        ("storage_backend", "storage_backend"),
        ("database_url", "database_url"),
        ("revision", "revision"),
        ("job_id", "job_id"),
        ("author", "author"),
        ("email", "email"),
        ("website", "website"),
        ("final_title", "final_title"),
        ("call_to_action", "call_to_action"),
    ):
        value = getattr(resolved, arg_name)
        if value is not None:
            cli_overrides[config_name] = value

    if resolved.input_dir is not None:
        cli_overrides["input_dir"] = cli_path(resolved.input_dir)
    if resolved.output is not None:
        cli_overrides["output"] = cli_path(resolved.output)
    if resolved.sqlite_path is not None:
        cli_overrides["sqlite_path"] = cli_path(resolved.sqlite_path)
    if resolved.content_type is not None:
        cli_overrides["content_type"] = resolved.content_type
    if resolved.distribution_type is not None:
        cli_overrides["distribution_type"] = resolved.distribution_type
    if resolved.summary_enabled is not None:
        cli_overrides["summary_enabled"] = resolved.summary_enabled
    if resolved.language is not None:
        cli_overrides["language"] = normalize_language(resolved.language)
    if resolved.music is not None:
        cli_overrides["background_music"] = cli_path(resolved.music)
    if resolved.overwrite is not None:
        cli_overrides["overwrite"] = resolved.overwrite

    request = PipelineRequest.resolve(config_path, cli_overrides)
    resolved.request_config = request
    resolved.source_metadata_path = config_path
    resolved.source_metadata = request.source_metadata
    resolved.input_dir = request.input_dir
    resolved.topic = request.topic
    resolved.keywords = list(request.keywords)
    resolved.source_notes = request.source_notes
    resolved.output = request.output
    resolved.content_type = request.content_type
    resolved.distribution_type = request.distribution_type
    resolved.summary_enabled = request.summary_enabled
    resolved.language = request.language
    resolved.voice = request.voice
    resolved.music = Path(request.background_music) if request.background_music else None
    resolved.provider = request.provider
    resolved.tts_provider = request.tts_provider
    resolved.revision = request.revision
    resolved.overwrite = request.overwrite
    resolved.job_id = request.job_id
    return resolved


def request_from_pipeline(request: PipelineRequest) -> VideoJobRequest:
    """Adapt merged CLI/JSON settings to the transport-independent request model."""
    if request.input_dir is None:
        raise ValueError("input_dir is required when creating a video")
    if not request.topic:
        raise ValueError("topic is required when creating a video")
    revision = request.revision
    if request.overwrite:
        revision = f"overwrite-{uuid.uuid4().hex}"
    return VideoJobRequest.from_directory(
        request.input_dir,
        topic=request.topic,
        keywords=request.keywords,
        source_notes=request.source_notes,
        content_type=request.content_type,
        distribution_type=request.distribution_type,
        summary_enabled=request.summary_enabled,
        language=request.language,
        voice=request.voice,
        source_metadata=request.source_metadata,
        music_path=request.background_music or None,
        revision=revision,
        provider=request.provider,
        tts_provider=request.tts_provider,
    )


def read_inputs(args: argparse.Namespace) -> dict:
    """Arguments for VideoService.submit."""
    args = resolve_request(args)
    fields = request_from_pipeline(args.request_config).submission_fields()
    fields["request_config"] = args.request_config
    return fields


def validate_delivery_paths(args: argparse.Namespace) -> tuple[Path, Path]:
    paths = DeliveryPaths.from_output(args.output)
    output, voiceover = paths.video, paths.voiceover

    project_root = Path(__file__).resolve().parents[1]
    protected_files = {
        (project_root / ".env").resolve(),
        (project_root / "pyproject.toml").resolve(),
        DEFAULT_SOURCE_METADATA.resolve(),
        (project_root / "leo_video_creator/__main__.py").resolve(),
        (project_root / "shell/create-video.sh").resolve(),
        (project_root / "shell/build.sh").resolve(),
        (project_root / "shell/setup-dev.sh").resolve(),
        (project_root / "shell/tests.sh").resolve(),
        (project_root / "shell/clean-video-caches.sh").resolve(),
    }
    if getattr(args, "source_metadata_path", None):
        protected_files.add(args.source_metadata_path.resolve())
    if getattr(args, "music", None):
        protected_files.add(args.music.resolve())

    protected_roots = []
    if getattr(args, "input_dir", None):
        protected_roots.append(args.input_dir.resolve())

    for target in (output, voiceover):
        if target in protected_files:
            raise ValueError(f"Output path is protected: {target}")
        if any(target.is_relative_to(root) for root in protected_roots):
            raise ValueError(f"Output path must not overwrite the input directory: {target}")
        if target.exists() and target.is_dir():
            raise ValueError(f"Output path is a directory: {target}")

    output.parent.mkdir(parents=True, exist_ok=True)
    voiceover.parent.mkdir(parents=True, exist_ok=True)
    return output, voiceover


class CliApplication:
    """CLI adapter over the public core API."""

    def __init__(self, parser: argparse.ArgumentParser | None = None):
        self.parser = parser or build_parser()

    def run(self, argv: list[str] | None = None) -> dict:
        args = resolve_request(self.parser.parse_args(argv))
        self._configure_runtime(args)
        if not args.job_id and not (args.input_dir and args.topic):
            self.parser.error("--input-dir and --topic are required unless --job-id is given")
        output, voiceover = validate_delivery_paths(args)
        with open_service() as service:
            service.settings = apply_overrides(service.settings, args)
            creator = VideoCreator(service)
            job_id, result = self._execute(creator, args)
            atomic_deliver(service.store, result.video, output)
            atomic_deliver(service.store, result.voiceover, voiceover)
        return self._output_payload(job_id, result, output, voiceover)

    @staticmethod
    def _output_payload(
        job_id: str,
        result: VideoJobResult,
        output: Path,
        voiceover: Path,
    ) -> dict:
        payload = result.model_dump(mode="json")
        payload["job_id"] = job_id
        payload["video"] = str(output)
        payload["voiceover"] = str(voiceover)
        return payload

    @staticmethod
    def _configure_runtime(args: argparse.Namespace) -> None:
        config = args.request_config
        os.environ["STORAGE_BACKEND"] = config.storage_backend
        os.environ["SQLITE_PATH"] = config.sqlite_path
        if config.database_url:
            os.environ["DATABASE_URL"] = config.database_url

    @staticmethod
    def _execute(creator: VideoCreator, args: argparse.Namespace) -> tuple[str, VideoJobResult]:
        if args.job_id:
            return args.job_id, creator.execute(args.job_id)
        request = request_from_pipeline(args.request_config)
        submission = creator.submit(request)
        if args.overwrite:
            logging.info("Overwrite requested: created a fresh job revision")
        logging.info(
            "Job %s %s (%s)",
            submission.job_id,
            "created" if submission.created else "already exists",
            submission.status,
        )
        return submission.job_id, creator.execute(submission.job_id)


def main(argv: list[str] | None = None) -> None:
    load_dotenv()
    logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"), format="%(asctime)s | %(levelname)s | %(message)s")
    print(json.dumps(CliApplication().run(argv), indent=2))
