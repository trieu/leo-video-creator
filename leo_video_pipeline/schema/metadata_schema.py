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
    *,
    language: str = "vi",
    settings: Settings | None = None,
    overrides: Mapping[str, Any] | None = None,
    llm: LLMProvider | None = None,
) -> GeneratedMetadataFiles:
    """Generate, validate, and write complete Markdown and JSON metadata."""
    normalized_topic = topic.strip()
    if not normalized_topic:
        raise ValueError("topic must not be empty")
    normalized_language = normalize_language(language)
    if normalized_language not in LANGUAGES:
        raise ValueError(f"Unsupported language: {language}")

    directory = Path(input_dir).expanduser().resolve()
    directory.mkdir(parents=True, exist_ok=True)
    configured = settings or Settings.from_env()
    provider = llm or create_llm(configured)
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    defaults = load_default_json_object()
    requested = _metadata_overrides(
        normalized_topic,
        normalized_language,
        overrides,
    )
    prompt = _metadata_prompt(
        normalized_topic,
        normalized_language,
        schema,
        defaults,
        requested,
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