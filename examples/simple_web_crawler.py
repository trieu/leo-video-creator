"""Standalone example for crawling a web page and generating Leo metadata."""

import argparse
import logging
from collections.abc import Sequence
from pathlib import Path

from dotenv import load_dotenv

from leo_video_creator import (
    GeneratedMetadataFiles,
    Settings,
    SourceMetadata,
    VideoCreator,
    VideoJobRequest,
    VideoJobResult,
    generate_metadata_from_url,
)

DEFAULT_URL = "https://vnexpress.net/cach-mang-ai-trong-toan-hoc-tro-thanh-dot-pha-cua-nam-5157631.html"
REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
logger = logging.getLogger("leo_demo")


def create_video_from_metadata(generated: GeneratedMetadataFiles) -> VideoJobResult:
    """Create and deliver a video from URL-generated Leo metadata."""
    settings = Settings.from_env()
    metadata = generated.metadata
    source_metadata = SourceMetadata.load(generated.source_metadata)
    request = VideoJobRequest.from_directory(
        generated.source_metadata.parent,
        topic=metadata.topic,
        keywords=metadata.keywords,
        content_type=metadata.content_type,
        distribution_type=metadata.distribution_type,
        summary_enabled=metadata.summary_enabled,
        language=metadata.language,
        source_notes=metadata.source_notes,
        voice=metadata.voice,
        source_metadata=source_metadata,
        revision=metadata.revision,
        provider=metadata.provider,
        tts_provider=metadata.tts_provider,
        total_generated_images=metadata.total_generated_images,
        generation_settings=settings,
    )

    with VideoCreator.open(settings=settings) as creator:
        return creator.run(request, output=metadata.output)


def configure_logging(level: int = logging.INFO) -> None:
    """Configure logging for the standalone example."""
    logging.basicConfig(
        level=level,
        format="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
        datefmt="%H:%M:%S",
        force=True,
    )


def build_parser() -> argparse.ArgumentParser:
    """Build command-line arguments for the crawler example."""
    parser = argparse.ArgumentParser(
        description="Crawl a web page and generate Leo video metadata.",
    )
    parser.add_argument("url", nargs="?", default=DEFAULT_URL)
    parser.add_argument(
        "--input-dir",
        type=Path,
        default=REPOSITORY_ROOT / "data" / "input-video",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=REPOSITORY_ROOT / "data" / "output-video",
    )
    parser.add_argument("--language", default="vi")
    parser.add_argument("--content-type", default="book_summary")
    parser.add_argument("--images", type=int, default=1)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Run the web crawler example."""
    configure_logging()
    load_dotenv(REPOSITORY_ROOT / ".env")

    args = build_parser().parse_args(argv)

    # Step 1: Crawl the URL and generate schema-validated video metadata.
    generated = generate_metadata_from_url(
        args.url,
        args.input_dir,
        args.output_dir,
        language=args.language,
        overrides={
            "content_type": args.content_type,
            "total_generated_images": args.images,
        },
    )

    logger.info("Source URL: %s", generated.metadata.source_url)
    logger.info("Generated metadata JSON: %s", generated.source_metadata)
    logger.info("Generated metadata Markdown: %s", generated.markdown)
    logger.info("Mirrored output JSON: %s", generated.output_source_metadata)
    if generated.web_artifacts is not None:
        logger.info("Crawled web JSON: %s", generated.web_artifacts.source)

    # Step 2: Generate the images, narration, visuals, speech, and final video.
    result = create_video_from_metadata(generated)
    logger.info("Created video: %s", result.video)
    logger.info("Created voiceover: %s", result.voiceover)
    logger.info("Job ID: %s", result.job_id)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
