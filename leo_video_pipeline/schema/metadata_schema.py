"""AI-assisted generation of schema-valid video metadata."""
from __future__ import annotations

import json
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import ConfigDict, Field, StrictStr

from ..ai import LLMProvider, create_llm
from ..ai_prompts import render_prompt
from ..config import LANGUAGES, Settings, normalize_language
from ..jobs import PipelineRequest, load_default_json_object
from ..web_crawler import WebCrawlArtifacts, WebCrawler
from .jsonmd import SCHEMA_PATH, JsonMarkdownCodec


class GeneratedMetadata(PipelineRequest):
    """Complete metadata returned by a structured LLM call."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    input_dir: StrictStr = Field(description="Input directory relative to the metadata file.")
    topic: StrictStr = Field(min_length=1, description="Video topic.")


@dataclass(frozen=True)
class GeneratedMetadataFiles:
    """Artifacts produced by metadata generation."""

    markdown: Path
    source_metadata: Path
    metadata: GeneratedMetadata
    output_markdown: Path | None = None
    output_source_metadata: Path | None = None
    web_artifacts: WebCrawlArtifacts | None = None


def _metadata_overrides(
    topic: str,
    language: str,
    overrides: Mapping[str, Any] | None,
) -> dict[str, Any]:
    requested = dict(overrides or {})
    requested.update({
        "topic": topic,
        "input_dir": ".",
        "language": language,
    })
    return requested


def _metadata_prompt(
    topic: str,
    language: str,
    schema: Mapping[str, Any],
    defaults: Mapping[str, Any],
    overrides: Mapping[str, Any],
    source_context: str = "",
) -> str:
    language_name, locale = LANGUAGES[language]
    return render_prompt(
        "metadata_creation.txt",
        topic=topic,
        input_dir=".",
        language=language,
        language_name=language_name,
        locale=locale,
        schema=json.dumps(schema, ensure_ascii=False, indent=2),
        defaults=json.dumps(defaults, ensure_ascii=False, indent=2),
        overrides=json.dumps(overrides, ensure_ascii=False, indent=2, default=str),
        source_context=source_context or "No web research material was supplied.",
    )


def _validated_payload(
    generated: GeneratedMetadata,
    overrides: Mapping[str, Any],
    codec: JsonMarkdownCodec,
) -> tuple[GeneratedMetadata, dict[str, Any]]:
    values = generated.model_dump(mode="json")
    values.update(overrides)
    metadata = GeneratedMetadata.model_validate(values)
    payload = metadata.model_dump(mode="json")
    codec.validate(payload)
    return metadata, payload


def _write_text(path: Path, content: str) -> None:
    temporary = path.with_name(f".{path.stem}-{uuid.uuid4().hex}.tmp")
    try:
        temporary.write_text(content, encoding="utf-8", newline="\n")
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def generate_metadata_files(
    topic: str,
    input_dir: str | Path,
    output_dir: str | Path | None = None,
    *,
    language: str = "vi",
    settings: Settings | None = None,
    overrides: Mapping[str, Any] | None = None,
    llm: LLMProvider | None = None,
    source_context: str = "",
) -> GeneratedMetadataFiles:
    """Generate, validate, and write complete Markdown and JSON metadata."""
    normalized_topic = topic.strip()
    if not normalized_topic:
        raise ValueError("topic must not be empty")
    normalized_language = normalize_language(language)
    if normalized_language not in LANGUAGES:
        raise ValueError(f"Unsupported language: {language}")

    directory = Path(input_dir).expanduser().resolve()
    output_directory = (
        Path(output_dir).expanduser().resolve()
        if output_dir is not None
        else None
    )
    if output_directory is not None and output_directory.is_relative_to(directory):
        raise ValueError("output_dir must be outside input_dir")
    directory.mkdir(parents=True, exist_ok=True)
    if output_directory is not None:
        output_directory.mkdir(parents=True, exist_ok=True)
    configured = settings or Settings.from_env()
    provider = llm or create_llm(configured)
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    defaults = load_default_json_object()
    requested = _metadata_overrides(
        normalized_topic,
        normalized_language,
        overrides,
    )
    if output_directory is not None:
        requested["output"] = str(output_directory / "video.mp4")
    prompt = _metadata_prompt(
        normalized_topic,
        normalized_language,
        schema,
        defaults,
        requested,
        source_context,
    )
    generated, _usage = provider.generate(
        prompt,
        GeneratedMetadata,
        thinking=configured.narration_thinking_level,
        label="metadata_creation",
    )

    codec = JsonMarkdownCodec(schema)
    metadata, payload = _validated_payload(generated, requested, codec)

    markdown = codec.to_markdown(payload)
    markdown_path = directory / "video-metadata.md"
    source_path = directory / "source-metadata.json"
    _write_text(markdown_path, markdown)
    _write_text(
        source_path,
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
    )
    return GeneratedMetadataFiles(markdown_path, source_path, metadata)


def generate_metadata_from_url(
    url: str,
    input_dir: str | Path,
    output_dir: str | Path | None = None,
    *,
    language: str = "vi",
    settings: Settings | None = None,
    overrides: Mapping[str, Any] | None = None,
    llm: LLMProvider | None = None,
    crawler: WebCrawler | None = None,
) -> GeneratedMetadataFiles:
    """Crawl a public page and generate validated video metadata from its main content."""
    configured = settings or Settings.from_env()
    input_directory = Path(input_dir).expanduser().resolve()
    output_directory = (
        Path(output_dir).expanduser().resolve()
        if output_dir is not None
        else None
    )
    if (
        output_directory is not None
        and output_directory.is_relative_to(input_directory)
    ):
        raise ValueError("output_dir must be outside input_dir")
    web_crawler = crawler or WebCrawler(timeout=configured.http_timeout)
    if output_directory is None:
        document = web_crawler.crawl(url)
        web_artifacts = None
    else:
        document, web_artifacts = web_crawler.crawl_and_save(
            url,
            output_directory,
        )
    requested = dict(overrides or {})
    requested["source_url"] = document.url
    generated = generate_metadata_files(
        document.title,
        input_dir,
        output_dir,
        language=language,
        settings=configured,
        overrides=requested,
        llm=llm,
        source_context=document.as_source_context(),
    )
    if output_directory is None:
        return GeneratedMetadataFiles(
            markdown=generated.markdown,
            source_metadata=generated.source_metadata,
            metadata=generated.metadata,
            web_artifacts=web_artifacts,
        )

    output_markdown = output_directory / generated.markdown.name
    output_source_metadata = output_directory / generated.source_metadata.name
    _write_text(output_markdown, generated.markdown.read_text(encoding="utf-8"))
    _write_text(
        output_source_metadata,
        generated.source_metadata.read_text(encoding="utf-8"),
    )
    return GeneratedMetadataFiles(
        markdown=generated.markdown,
        source_metadata=generated.source_metadata,
        metadata=generated.metadata,
        output_markdown=output_markdown,
        output_source_metadata=output_source_metadata,
        web_artifacts=web_artifacts,
    )