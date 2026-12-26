"""Command-line entry point for local video generation."""
from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import uuid
from dataclasses import replace
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

from dotenv import load_dotenv

from .ai import LLM_PROVIDERS, TTS_PROVIDERS
from .config import CONTENT_TYPES, DISTRIBUTION_TYPES, LANGUAGE_ALIASES, LANGUAGES, Settings, normalize_language
from .core_api import VideoCreator, VideoJobRequest, VideoJobResult
from .delivery import DeliveryPaths
from .image import ensure_topic_image
from .jobs import DEFAULT_SOURCE_METADATA, PipelineRequest
from .publishing.handoff import VideoToSocialInputAdapter
from .publishing.models import AccountSnapshot, PublishingConfig, VideoToSocialInput
from .publishing.runtime import open_publisher
from .runtime import open_service

_METADATA_VALUE_OVERRIDES = (
    "keywords",
    "source_notes",
    "content_type",
    "distribution_type",
    "summary_enabled",
    "total_generated_images",
    "voice",
    "provider",
    "tts_provider",
    "revision",
    "overwrite",
    "job_id",
    "storage_backend",
    "database_url",
    "author",
    "email",
    "website",
    "source_url",
    "final_title",
    "call_to_action",
)
_METADATA_PATH_OVERRIDES = {
    "output": "output",
    "sqlite_path": "sqlite_path",
    "music": "background_music",
}


def _positive_image_count(value: str) -> int:
    try:
        count = int(value)
    except ValueError as error:
        raise argparse.ArgumentTypeError("must be an integer") from error
    if count < 1:
        raise argparse.ArgumentTypeError("must be at least 1")
    return count


def _metadata_overrides(args: argparse.Namespace) -> dict[str, object]:
    overrides: dict[str, object] = {}
    for name in _METADATA_VALUE_OVERRIDES:
        value = getattr(args, name)
        if value is not None:
            overrides[name] = list(value) if name == "keywords" else value
    for name, target in _METADATA_PATH_OVERRIDES.items():
        value = getattr(args, name)
        if value is not None:
            path = value.expanduser()
            overrides[target] = str(path if path.is_absolute() else Path.cwd() / path)
    return overrides


def build_parser() -> argparse.ArgumentParser:
    try:
        package_version = version("leo-video-creator")
    except PackageNotFoundError:
        package_version = "development"

    p = argparse.ArgumentParser(
        prog="leo-video-creator",
        description="Create an evidence-grounded, narrated MP4 with LEO Video Creator.",
        epilog=(
            "Precedence: explicit CLI options override source-metadata JSON, which overrides "
            "packaged/sample defaults. Provider null/omitted values retain environment defaults."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument("--version", action="version", version=f"%(prog)s {package_version}")

    source = p.add_argument_group("content and metadata")
    metadata = source.add_mutually_exclusive_group()
    metadata.add_argument(
        "--create-metadata-json",
        type=Path,
        metavar="MARKDOWN",
        help="convert Markdown metadata to source-metadata.json in the same directory and exit",
    )
    metadata.add_argument(
        "--create-metadata-html",
        type=Path,
        metavar="MARKDOWN",
        help="convert Markdown metadata to source-metadata.html in the same directory and exit",
    )
    metadata.add_argument(
        "--generate-metadata",
        metavar="TOPIC",
        help="generate video-metadata.md and source-metadata.json, then create the video",
    )
    metadata.add_argument(
        "--generate-metadata-from-url",
        metavar="URL",
        help="crawl a public web page, generate metadata from its main content, then create the video",
    )
    metadata.add_argument(
        "--script",
        type=Path,
        metavar="MARKDOWN",
        help="create a video using narration and visuals authored in a video script",
    )
    source.add_argument(
        "--source-metadata",
        type=Path,
        metavar="FILE",
        help="JSON file containing source metadata and request defaults",
    )
    source.add_argument("--input-dir", type=Path, metavar="DIR", help="directory of source images")
    source.add_argument("--topic", metavar="TEXT", help="required topic for a new video")
    source.add_argument("--keywords", nargs="*", metavar="TERM", help="optional terms guiding content selection")
    source.add_argument("--source-notes", metavar="TEXT", help="high-priority evidence and constraints")
    source.add_argument("--music", "--background-music", type=Path, metavar="FILE",
                    help="override source metadata background_music")
    source.add_argument("--author", metavar="TEXT", help="opening-credit author name")
    email = source.add_mutually_exclusive_group()
    email.add_argument("--email", metavar="ADDRESS", help="optional opening-credit email")
    email.add_argument("--clear-email", dest="email", action="store_const", const="",
                   help="omit the email row even when source metadata supplies one")
    website = source.add_mutually_exclusive_group()
    website.add_argument("--website", metavar="URL", help="optional opening-credit HTTP(S) URL")
    website.add_argument("--clear-website", dest="website", action="store_const", const="",
                     help="omit the website row even when source metadata supplies one")
    source_url = source.add_mutually_exclusive_group()
    source_url.add_argument("--source-url", metavar="URL", help="canonical original web source URL")
    source_url.add_argument(
        "--clear-source-url",
        dest="source_url",
        action="store_const",
        const="",
        help="omit the source URL row even when source metadata supplies one",
    )
    source.add_argument("--final-title", metavar="TEXT", help="closing title, localized during generation")
    source.add_argument("--call-to-action", "--cal-to-action", dest="call_to_action", metavar="TEXT",
                    help="closing CTA, localized during generation")

    strategy = p.add_argument_group("content and rendering strategy")
    strategy.add_argument("--content-type", choices=CONTENT_TYPES, help="editorial content strategy")
    strategy.add_argument("--distribution-type", choices=DISTRIBUTION_TYPES,
                      help="long_form or short_form scene-count and duration strategy")
    summary = strategy.add_mutually_exclusive_group()
    summary.add_argument("--summary", dest="summary_enabled", action="store_true", default=None,
                     help="enable exactly two summary scenes")
    summary.add_argument("--no-summary", dest="summary_enabled", action="store_false", default=None,
                     help="disable summary extraction and summary scenes")
    strategy.add_argument("--language", choices=[*LANGUAGES, *LANGUAGE_ALIASES],
                       type=normalize_language, metavar="CODE",
                       help="narration, summary, subtitle, scene, and closing-card language; vn normalizes to vi")
    strategy.add_argument(
        "--total-generated-images",
        type=_positive_image_count,
        metavar="COUNT",
        help="desired number of managed generated-topic images alongside user images",
    )
    strategy.add_argument("--voice", metavar="NAME", help="provider-compatible TTS voice override")

    providers = p.add_argument_group("provider overrides")
    providers.add_argument("--provider", choices=list(LLM_PROVIDERS), help="override environment AI_PROVIDER")
    providers.add_argument("--tts-provider", choices=list(TTS_PROVIDERS),
                       help="override environment TTS_PROVIDER independently")

    storage = p.add_argument_group("storage and identity")
    storage.add_argument("--storage-backend", choices=["memory", "sqlite", "postgres"],
                     help="override the configured job/checkpoint backend")
    storage.add_argument("--sqlite-path", type=Path, metavar="FILE", help="SQLite job-state path")
    storage.add_argument("--database-url", metavar="URL", help="PostgreSQL connection URL")
    storage.add_argument("--revision", metavar="TEXT", help="force a distinct job identity")
    storage.add_argument("-f", "--force", "--overwrite", dest="overwrite", action="store_true",
                     default=None, help="create a fresh revision and replace the requested output")
    storage.add_argument("--job-id", metavar="ID", help="execute or resume an existing job instead of submitting")

    output = p.add_argument_group("delivery")
    output.add_argument(
        "--output-dir",
        type=Path,
        metavar="DIR",
        help="output directory; required with --generate-metadata",
    )
    output.add_argument("--output", type=Path, metavar="FILE",
                    help="MP4 path; narration_full.mp3 is written beside it")
    return p


def build_publishing_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="leo-video-creator publish",
        description="Plan and operate independently persisted video publishing work.",
    )
    actions = parser.add_subparsers(dest="publishing_action", required=True)

    plan = actions.add_parser("plan", help="create an immutable publishing plan")
    plan.add_argument(
        "--config",
        "--publishing-config",
        dest="publishing_config",
        type=Path,
        required=True,
        metavar="JSON",
    )
    video_source = plan.add_mutually_exclusive_group(required=True)
    video_source.add_argument(
        "--job-id",
        help="persisted succeeded generation job to adapt as publishing input",
    )
    video_source.add_argument(
        "--video",
        "--video-manifest",
        dest="video_manifest",
        type=Path,
        metavar="JSON",
        help="explicit validated publishing video manifest",
    )
    _add_publishing_runtime_options(plan)
    generation = plan.add_argument_group("generation job persistence")
    generation.add_argument(
        "--generation-storage-backend",
        choices=["memory", "sqlite", "postgres"],
        help="storage backend used only to load the generation job",
    )
    generation.add_argument(
        "--generation-sqlite-path",
        type=Path,
        metavar="FILE",
        help="generation job SQLite path",
    )
    generation.add_argument(
        "--generation-database-url",
        metavar="URL",
        help="generation job PostgreSQL URL",
    )
    generation.add_argument(
        "--generation-artifact-dir",
        type=Path,
        metavar="DIR",
        help="generation artifact store shared with publishing for --job-id plans",
    )

    approve = actions.add_parser("approve", help="freeze account identity and consent")
    _add_record_id(approve)
    approve.add_argument("--channel-id", required=True)
    approve.add_argument("--channel-title", required=True)
    approve.add_argument("--expected-fingerprint")
    approve.add_argument("--actor-ref", default="cli:operator")
    approve.add_argument("--consent-version", default="cli-approval-v1")
    approve.add_argument("--context-ref")
    _add_publishing_runtime_options(approve)

    for action in ("execute", "retry", "status", "result"):
        command = actions.add_parser(action, help=f"{action} a publishing record")
        _add_record_id(command)
        _add_publishing_runtime_options(command)
        if action != "result":
            command.add_argument(
                "--result",
                dest="normalized_result",
                action="store_true",
                help="emit the normalized publishing result instead of the record",
            )

    reconcile = actions.add_parser(
        "reconcile",
        help="resolve a remote operation with an unknown outcome",
    )
    _add_record_id(reconcile)
    outcome = reconcile.add_mutually_exclusive_group(required=True)
    outcome.add_argument("--platform-post-id")
    outcome.add_argument("--remote-operation-absent", action="store_true")
    thumbnail = reconcile.add_mutually_exclusive_group()
    thumbnail.add_argument(
        "--thumbnail-applied",
        action="store_true",
        dest="thumbnail_applied",
        default=None,
    )
    thumbnail.add_argument(
        "--no-thumbnail-applied",
        action="store_false",
        dest="thumbnail_applied",
    )
    reconcile.add_argument("--actor-ref", default="cli:operator")
    reconcile.add_argument("--context-ref")
    _add_publishing_runtime_options(reconcile)
    return parser


def _add_record_id(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "publishing_record_id",
        nargs="?",
        metavar="RECORD_ID",
        help="record ID returned by publish plan",
    )
    parser.add_argument(
        "--record-id",
        "--publishing-record-id",
        dest="record_id_option",
        metavar="ID",
        help="record ID returned by publish plan",
    )


def _add_publishing_runtime_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--storage-backend",
        choices=["memory", "sqlite", "postgres"],
        help="override publishing persistence backend",
    )
    parser.add_argument("--sqlite-path", type=Path, metavar="FILE")
    parser.add_argument("--database-url", metavar="URL")
    parser.add_argument("--checkpoint-path", type=Path, metavar="FILE")
    parser.add_argument("--artifact-dir", type=Path, metavar="DIR")
    parser.add_argument("--materialization-root", type=Path, metavar="DIR")
    parser.add_argument(
        "--credential-prefix",
        metavar="PREFIX",
        help="environment-variable prefix for named publishing credentials",
    )
    parser.add_argument(
        "--max-provider-attempts",
        type=int,
        help="maximum initialize, transfer, and poll attempts per revision",
    )
    parser.add_argument(
        "--retry-backoff-seconds",
        type=float,
        help="initial retry delay in seconds",
    )
    parser.add_argument(
        "--retry-backoff-multiplier",
        type=float,
        help="retry delay multiplier; use 1 for fixed backoff",
    )
    parser.add_argument(
        "--retry-max-backoff-seconds",
        type=float,
        help="maximum retry delay in seconds",
    )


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
        ("source_url", "source_url"),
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
    if resolved.total_generated_images is not None:
        cli_overrides["total_generated_images"] = resolved.total_generated_images
    if resolved.music is not None:
        cli_overrides["background_music"] = cli_path(resolved.music)
    if resolved.overwrite is not None:
        cli_overrides["overwrite"] = resolved.overwrite

    if resolved.script is not None:
        from .schema.video_script_planning import VideoScriptPlanning

        script_path = resolved.script.expanduser().resolve()
        planning = VideoScriptPlanning.from_file(script_path)
        request = PipelineRequest.resolve_values(planning.job, script_path.parent, cli_overrides)
        request_fields = {
            name: value
            for name, value in cli_overrides.items()
            if name
            in {
                "topic",
                "keywords",
                "source_notes",
                "content_type",
                "distribution_type",
                "summary_enabled",
                "language",
                "voice",
                "provider",
                "tts_provider",
                "revision",
            }
        }
        if cli_overrides.get("overwrite"):
            request_fields["revision"] = f"overwrite-{uuid.uuid4().hex}"
        music_path = Path(cli_overrides["background_music"]) if "background_music" in cli_overrides else None
        resolved.script_request = VideoJobRequest.from_script(
            script_path,
            music_path=music_path,
            **request_fields,
        )
        resolved.script_request_fields = request_fields
    else:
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
    resolved.total_generated_images = request.total_generated_images
    resolved.voice = request.voice
    resolved.music = Path(request.background_music) if request.background_music else None
    resolved.provider = request.provider
    resolved.tts_provider = request.tts_provider
    resolved.revision = request.revision
    resolved.overwrite = request.overwrite
    resolved.job_id = request.job_id
    return resolved


def request_from_pipeline(
    request: PipelineRequest,
    settings: Settings | None = None,
) -> VideoJobRequest:
    """Adapt merged CLI/JSON settings to the transport-independent request model."""
    if request.input_dir is None:
        raise ValueError("input_dir is required when creating a video")
    if not request.topic:
        raise ValueError("topic is required when creating a video")
    if settings is not None:
        ensure_topic_image(
            request.input_dir,
            request.topic,
            settings,
            content_type=request.content_type,
            language=request.language,
            total_generated_images=request.total_generated_images,
        )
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
    request = getattr(args, "script_request", None) or request_from_pipeline(args.request_config)
    fields = request.submission_fields()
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
    if getattr(args, "script", None):
        protected_files.add(args.script.resolve())
    if getattr(args, "music", None):
        protected_files.add(args.music.resolve())

    protected_roots = []
    if getattr(args, "input_dir", None):
        input_dir = args.input_dir.resolve()
        if getattr(args, "script", None):
            script_request = getattr(args, "script_request", None)
            if script_request is not None:
                for image in script_request.images:
                    protected_files.add((input_dir / image.name).resolve())
        else:
            protected_roots.append(input_dir)

    for target in (output, voiceover):
        if target in protected_files:
            raise ValueError(f"Output path is protected: {target}")
        if any(target.is_relative_to(root) for root in protected_roots):
            raise ValueError(f"Output path must not overwrite the input directory: {target}")

    output.parent.mkdir(parents=True, exist_ok=True)
    voiceover.parent.mkdir(parents=True, exist_ok=True)
    return output, voiceover


class CliApplication:
    """CLI adapter over the public core API."""

    def __init__(self, parser: argparse.ArgumentParser | None = None):
        self.parser = parser or build_parser()

    def run(self, argv: list[str] | None = None) -> dict:
        command_line = list(argv) if argv is not None else sys.argv[1:]
        if command_line and command_line[0] == "publish":
            return self._run_publishing(command_line[1:])

        parsed = self.parser.parse_args(argv)
        if parsed.create_metadata_json or parsed.create_metadata_html:
            return self._create_metadata(parsed)
        if parsed.generate_metadata:
            parsed = self._generate_metadata(parsed)
        elif parsed.generate_metadata_from_url:
            parsed = self._generate_metadata_from_url(parsed)
        elif parsed.source_url and parsed.input_dir and parsed.output_dir:
            parsed.generate_metadata_from_url = parsed.source_url
            parsed = self._generate_metadata_from_url(parsed)
        if parsed.script and parsed.source_metadata:
            self.parser.error("--script cannot be combined with --source-metadata")
        if parsed.script and (
            parsed.input_dir is not None
            or parsed.topic is not None
            or parsed.summary_enabled is True
            or parsed.job_id is not None
            or parsed.total_generated_images is not None
        ):
            self.parser.error(
                "--script cannot be combined with --input-dir, --topic, --summary, "
                "--job-id, or --total-generated-images"
            )

        args = resolve_request(parsed)
        if (
            args.output_dir is not None
            and not args.generate_metadata
            and not args.generate_metadata_from_url
        ):
            self.parser.error(
                "--output-dir can only be used with --generate-metadata "
                "or --generate-metadata-from-url"
            )
        if args.job_id is not None:
            args.job_id = args.job_id.strip()
            if not args.job_id:
                self.parser.error("--job-id must not be empty")
        if not args.job_id and not (args.input_dir and args.topic):
            self.parser.error("--input-dir and --topic are required unless --job-id is given")
        if args.job_id and args.overwrite:
            self.parser.error("--overwrite/--force cannot be used with --job-id")
        settings = apply_overrides(Settings.from_env(), args)
        if args.script:
            args.script_request = VideoJobRequest.from_script(
                args.script.expanduser().resolve(),
                music_path=args.music,
                generation_settings=settings,
                **getattr(args, "script_request_fields", {}),
            )
        output, voiceover = validate_delivery_paths(args)
        config = args.request_config
        with VideoCreator.open(
            settings=settings,
            storage_backend=config.storage_backend,
            sqlite_path=config.sqlite_path,
            database_url=config.database_url,
        ) as creator:
            job_id, result = self._execute(
                creator,
                args,
                settings,
                output=output,
            )
        return self._output_payload(job_id, result, output, voiceover)

    def _run_publishing(self, argv: list[str]) -> dict:
        parser = build_publishing_parser()
        args = parser.parse_args(argv)
        record_id = getattr(args, "record_id_option", None) or getattr(
            args,
            "publishing_record_id",
            None,
        )
        if record_id is not None:
            record_id = record_id.strip()
            if not record_id:
                parser.error("publishing record ID must not be blank")
        elif args.publishing_action != "plan":
            parser.error("a publishing record ID is required")

        if args.publishing_action == "plan":
            return self._publish_plan(args, parser)

        with open_publisher(**self._publishing_runtime_kwargs(args)) as manager:
            if args.publishing_action == "result":
                return manager.result(record_id).model_dump(mode="json")
            if args.publishing_action == "approve":
                record = manager.approve(
                    record_id,
                    AccountSnapshot(
                        channel_id=args.channel_id,
                        channel_title=args.channel_title,
                    ),
                    expected_fingerprint=args.expected_fingerprint,
                    actor_ref=args.actor_ref,
                    consent_version=args.consent_version,
                    context_ref=args.context_ref,
                )
            elif args.publishing_action == "execute":
                record = manager.execute(record_id)
            elif args.publishing_action == "retry":
                record = manager.retry(record_id)
            elif args.publishing_action == "status":
                record = manager.status(record_id)
            else:
                record = manager.reconcile(
                    record_id,
                    platform_post_id=args.platform_post_id,
                    remote_operation_absent=args.remote_operation_absent,
                    thumbnail_applied=args.thumbnail_applied,
                    actor_ref=args.actor_ref,
                    context_ref=args.context_ref,
                )
            if getattr(args, "normalized_result", False):
                return manager.result(record.publishing_record_id).model_dump(mode="json")
            return record.model_dump(mode="json")

    def _publish_plan(
        self,
        args: argparse.Namespace,
        parser: argparse.ArgumentParser,
    ) -> dict:
        try:
            config = PublishingConfig.model_validate_json(
                args.publishing_config.read_text(encoding="utf-8")
            )
        except (OSError, ValueError) as error:
            parser.error(f"could not load publishing config: {error}")

        runtime_kwargs = self._publishing_runtime_kwargs(args)
        if args.video_manifest is not None:
            try:
                video = VideoToSocialInput.model_validate_json(
                    args.video_manifest.read_text(encoding="utf-8")
                )
            except (OSError, ValueError) as error:
                parser.error(f"could not load video manifest: {error}")
            with open_publisher(**runtime_kwargs) as manager:
                return manager.plan(config, video).model_dump(mode="json")

        job_id = args.job_id.strip()
        if not job_id:
            parser.error("--job-id must not be blank")
        generation_kwargs = {
            name.removeprefix("generation_"): value
            for name in (
                "generation_storage_backend",
                "generation_sqlite_path",
                "generation_database_url",
                "generation_artifact_dir",
            )
            if (value := getattr(args, name, None)) is not None
        }
        with open_service(Settings.from_env(), **generation_kwargs) as service:
            try:
                job_record = service.jobs.get(job_id)
            except KeyError:
                parser.error(f"unknown generation job: {job_id}")
            if job_record.status != "succeeded" or job_record.result is None:
                parser.error(f"generation job is not persisted as succeeded: {job_id}")
            result = VideoJobResult.model_validate(
                {"job_id": job_id, **job_record.result}
            )
            adapter = VideoToSocialInputAdapter(
                service.store,
                materialization_root=runtime_kwargs.get("materialization_root"),
            )
            video = adapter.from_video_result(result, job_record=job_record)
            with open_publisher(
                **runtime_kwargs,
                artifact_store=service.store,
            ) as manager:
                return manager.plan(config, video).model_dump(mode="json")

    @staticmethod
    def _publishing_runtime_kwargs(args: argparse.Namespace) -> dict[str, object]:
        return {
            name: getattr(args, name)
            for name in (
                "storage_backend",
                "sqlite_path",
                "database_url",
                "checkpoint_path",
                "artifact_dir",
                "materialization_root",
                "credential_prefix",
                "max_provider_attempts",
                "retry_backoff_seconds",
                "retry_backoff_multiplier",
                "retry_max_backoff_seconds",
            )
        }

    def _generate_metadata(self, args: argparse.Namespace) -> argparse.Namespace:
        from .schema.metadata_schema import generate_metadata_files

        self._prepare_metadata_generation(args, "--generate-metadata")

        settings = apply_overrides(Settings.from_env(), args)
        try:
            generated = generate_metadata_files(
                args.generate_metadata,
                args.input_dir,
                args.output_dir,
                language=args.language,
                settings=settings,
                overrides=_metadata_overrides(args),
            )
        except (OSError, RuntimeError, ValueError) as error:
            self.parser.error(str(error))
        resolved = argparse.Namespace(**vars(args))
        resolved.source_metadata = generated.source_metadata
        return resolved

    def _generate_metadata_from_url(self, args: argparse.Namespace) -> argparse.Namespace:
        from .schema.metadata_schema import generate_metadata_from_url

        self._prepare_metadata_generation(args, "--generate-metadata-from-url")

        settings = apply_overrides(Settings.from_env(), args)
        try:
            generated = generate_metadata_from_url(
                args.generate_metadata_from_url,
                args.input_dir,
                args.output_dir,
                language=args.language,
                settings=settings,
                overrides=_metadata_overrides(args),
            )
        except (OSError, RuntimeError, ValueError) as error:
            self.parser.error(str(error))
        resolved = argparse.Namespace(**vars(args))
        resolved.source_metadata = generated.source_metadata
        return resolved

    def _prepare_metadata_generation(
        self,
        args: argparse.Namespace,
        option: str,
    ) -> None:
        if args.source_metadata is not None:
            self.parser.error(f"{option} cannot be combined with --source-metadata")
        if args.topic is not None:
            self.parser.error(f"use {option} instead of --topic when generating metadata")
        if args.input_dir is None:
            self.parser.error(f"--input-dir is required with {option}")
        if args.language is None:
            self.parser.error(f"--language is required with {option}")
        if args.output_dir is None:
            self.parser.error(f"--output-dir is required with {option}")
        if args.output is not None:
            self.parser.error("--output cannot be combined with --output-dir")

        output_directory = args.output_dir.expanduser()
        if not output_directory.is_absolute():
            output_directory = Path.cwd() / output_directory
        args.output = (output_directory / "video.mp4").resolve()

    def _create_metadata(self, args: argparse.Namespace) -> dict:
        from .schema.jsonmd import MetadataFileConverter

        if args.create_metadata_json:
            command = "md2json"
            source = args.create_metadata_json
            output_format = "json"
        else:
            command = "md2html"
            source = args.create_metadata_html
            output_format = "html"
        try:
            target = MetadataFileConverter().convert(command, source)
        except (OSError, ValueError) as exc:
            self.parser.error(str(exc))
        return {
            "metadata": str(target),
            "format": output_format,
        }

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
    def _execute(
        creator: VideoCreator,
        args: argparse.Namespace,
        settings: Settings | None = None,
        *,
        output: Path | None = None,
    ) -> tuple[str, VideoJobResult]:
        if args.job_id:
            result = (
                creator.deliver(args.job_id, output)
                if output is not None
                else creator.execute(args.job_id)
            )
            return args.job_id, result
        if getattr(args, "script", None):
            request = args.script_request
        else:
            request = request_from_pipeline(args.request_config, settings)
        if args.overwrite:
            logging.info("Overwrite requested: created a fresh job revision")
        result = (
            creator.run(request, output=output)
            if output is not None
            else creator.run(request)
        )
        return result.job_id, result


def main(argv: list[str] | None = None) -> None:
    load_dotenv()
    logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"), format="%(asctime)s | %(levelname)s | %(message)s")
    print(json.dumps(CliApplication().run(argv), indent=2))
