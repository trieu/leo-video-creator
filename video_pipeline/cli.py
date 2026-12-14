"""Command-line entry point. Works with local storage, or Postgres + S3 when configured."""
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
from .config import LANGUAGE_ALIASES, LANGUAGES, PROFILES, SUPPORTED_EXTENSIONS, Settings, normalize_language
from .runtime import open_service


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Audio-first narration-to-video pipeline")
    p.add_argument("--input-dir", type=Path)
    p.add_argument("--topic")
    p.add_argument("--keywords", nargs="*", default=[])
    p.add_argument("--source-notes", default="")
    p.add_argument("--output", default=Path("output/video.mp4"), type=Path)
    p.add_argument("--type", choices=list(PROFILES), default="learning")
    p.add_argument("--language", choices=[*LANGUAGES, *LANGUAGE_ALIASES], type=normalize_language, default="vi")
    p.add_argument("--voice")
    p.add_argument("--music", type=Path)
    p.add_argument("--provider", choices=list(LLM_PROVIDERS), help="overrides AI_PROVIDER")
    p.add_argument("--tts-provider", choices=list(TTS_PROVIDERS), help="overrides TTS_PROVIDER")
    p.add_argument("--revision", default="", help="change to force a new video from the same inputs")
    p.add_argument("-f", "--force", "--overwrite", dest="overwrite", action="store_true",
                   help="rerender and replace the output even when the identical request succeeded before")
    p.add_argument("--submit-only", action="store_true", help="queue for Dagster instead of running here")
    p.add_argument("--job-id", help="execute or resume an already submitted job")
    return p


def apply_overrides(settings: Settings, args: argparse.Namespace) -> Settings:
    changes = {"ai_provider": args.provider, "tts_provider": args.tts_provider}
    return replace(settings, **{k: v for k, v in changes.items() if v})


def read_inputs(args: argparse.Namespace) -> dict:
    """Arguments for VideoService.submit."""
    if not args.input_dir.is_dir():
        raise FileNotFoundError(f"Input directory not found: {args.input_dir}")
    images = [(p.name, p.read_bytes()) for p in args.input_dir.iterdir()
              if p.is_file() and p.suffix.lower() in SUPPORTED_EXTENSIONS]
    revision = args.revision
    if getattr(args, "overwrite", False):
        revision = f"overwrite-{uuid.uuid4().hex}"
    fields = dict(images=images, topic=args.topic, keywords=tuple(args.keywords), video_type=args.type,
                  language=args.language, source_notes=args.source_notes, revision=revision,
                  music=(args.music.name, args.music.read_bytes()) if args.music else None)
    if args.voice:
        fields["voice"] = args.voice
    return fields


def main(argv: list[str] | None = None) -> None:
    load_dotenv()
    logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"), format="%(asctime)s | %(levelname)s | %(message)s")
    parser = build_parser()
    args = parser.parse_args(argv)
    if not args.job_id and not (args.input_dir and args.topic):
        parser.error("--input-dir and --topic are required unless --job-id is given")
    with open_service(require_persistent=args.submit_only) as service:
        service.settings = apply_overrides(service.settings, args)
        job_id = args.job_id
        if not job_id:
            if args.overwrite:
                logging.info("Overwrite requested: creating a fresh job revision")
            record, created = service.submit(**read_inputs(args))
            job_id = record.job_id
            logging.info("Job %s %s (%s)", job_id, "created" if created else "already exists", record.status)
        if args.submit_only:
            print(json.dumps({"job_id": job_id, "status": service.jobs.get(job_id).status}))
            return
        result = service.execute(job_id)
        output = args.output.resolve()
        service.store.get_file(result["video"], output)
        service.store.get_file(result["voiceover"], output.with_name("narration_full.mp3"))
        
    # Output the final result as JSON
    rs = {"job_id": job_id, "video": str(output), **{k: result[k] for k in ("segments", "duration")}}
    print(json.dumps(rs, indent=2))
