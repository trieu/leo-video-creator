import json
import random
from importlib import resources
from pathlib import Path
from types import SimpleNamespace

import pytest
from jsonschema.validators import Draft202012Validator
from pydantic import ValidationError

from jobmd import MetadataFileConverter, from_markdown, to_markdown
from leo_video_pipeline.cli import CliApplication
from leo_video_pipeline.config import (
    AI_PROVIDER_NAMES,
    CONTENT_TYPES,
    DISTRIBUTION_TYPES,
    LANGUAGE_ALIASES,
    LANGUAGES,
    TTS_PROVIDER_NAMES,
    Settings,
)
from leo_video_pipeline.jobs import PipelineRequest
from leo_video_pipeline.schema.metadata_schema import (
    GeneratedMetadata,
    GeneratedMetadataFiles,
    generate_metadata_files,
    generate_metadata_from_url,
)
from leo_video_pipeline.web_crawler import WebDocument, WebDocumentWriter

BASE = {"author": "Trieu", "final_title": "A title", "call_to_action": "Go",
        "input_dir": ".", "topic": "Agentic city"}
PIECES = ["TITLE HERE", "1. STEP ONE", "- item", "  indented", "2. two", "text", "", "---",
          "===", "## Settings", "### ABC DEF", "<tag>", "\\<x", "end\\", "```", "a|b `c`",
          "<!-- -->", "# h", "**bold**", "Tiếng Việt → 城市", " ", "\\---", "null", "yes"]


def check(data):
    markdown = to_markdown(data)
    assert from_markdown(markdown) == data, markdown
    assert to_markdown(from_markdown(markdown)) == markdown


@pytest.mark.parametrize("piece", PIECES + ["x\r\ny", "\nedge\n", "—", "json:1", "a__b__"])
def test_every_field_shape(piece):
    check({**BASE, "source_notes": piece, "revision": piece, "keywords": [piece], "voice": None})


def test_random_documents():
    rng = random.Random(0)
    for _ in range(3000):
        notes = "\n".join(rng.choices(PIECES, k=rng.randint(1, 7)))
        check({**BASE, "source_notes": notes, "keywords": [], "overwrite": False})


@pytest.mark.parametrize("extra", ["stray\n", "\n## Settings\n", "\n| Typo | 1 |\n"])
def test_bad_markdown(extra):
    markdown = to_markdown(BASE)
    with pytest.raises(ValueError):
        from_markdown(extra + markdown if extra == "stray\n" else markdown + extra)


def test_sample_markdown_creates_pipeline_ready_metadata_files(tmp_path):
    sample = Path(__file__).resolve().parents[1] / "sample/input6/video-metadata.md"
    markdown = tmp_path / "video-metadata.md"
    markdown.write_text(sample.read_text(encoding="utf-8"), encoding="utf-8")

    json_result = CliApplication().run(["--create-metadata-json", str(markdown)])
    html_result = CliApplication().run(["--create-metadata-html", str(markdown)])

    json_path = tmp_path / "source-metadata.json"
    html_path = tmp_path / "source-metadata.html"
    assert json_result == {"metadata": str(json_path), "format": "json"}
    assert html_result == {"metadata": str(html_path), "format": "html"}

    values = json.loads(json_path.read_text(encoding="utf-8"))
    request = PipelineRequest.resolve(json_path)
    assert values["revision"] == "leo-video-pipeline-facts-v2"
    assert values["keywords"][0] == "LEO Video Creator"
    assert request.input_dir == tmp_path.resolve()
    assert request.storage_backend == "sqlite"

    rendered = html_path.read_text(encoding="utf-8")
    assert "<!doctype html>" in rendered
    assert "<title>Inside LEO Video Creator | From Source Evidence to a Finished MP4" in rendered
    assert "<h2>Keywords</h2>" in rendered


def test_metadata_file_converter_uses_consistent_default_names(tmp_path):
    source = tmp_path / "custom.md"
    source.write_text(to_markdown(BASE), encoding="utf-8")

    target = MetadataFileConverter().convert("md2json", source)

    assert target == tmp_path / "source-metadata.json"


def test_markdown_parser_accepts_common_format_variations():
    markdown = """# A title

> Go

# KEYWORDS

- Agentic
- Smart City

## topic

Agentic city

## source-notes

Implementation facts.

## Configuration

Property | Entry
:--- | :---
Author | Trieu
input-dir | .
summary-enabled | true
overwrite | false
"""

    assert from_markdown(markdown) == {
        "author": "Trieu",
        "final_title": "A title",
        "call_to_action": "Go",
        "input_dir": ".",
        "topic": "Agentic city",
        "keywords": ["Agentic", "Smart City"],
        "source_notes": "Implementation facts.",
        "summary_enabled": True,
        "overwrite": False,
    }


def load_job_schema():
    return json.loads(
        resources.files("leo_video_pipeline.schema")
        .joinpath("job.schema.json")
        .read_text(encoding="utf-8")
    )


def schema_types(definition, schema):
    if "$ref" in definition:
        target = schema["$defs"][definition["$ref"].rsplit("/", 1)[-1]]
        return schema_types(target, schema)
    if "anyOf" in definition:
        return set().union(*(schema_types(item, schema) for item in definition["anyOf"]))
    value = definition.get("type")
    if isinstance(value, str):
        return {value}
    if isinstance(value, list):
        return set(value)
    if "enum" in definition:
        python_to_json = {str: "string", int: "integer", float: "number", bool: "boolean"}
        return {
            "null" if item is None else python_to_json.get(type(item), type(item).__name__)
            for item in definition["enum"]
        }
    return set()


def test_job_schema_tracks_pipeline_request_contract():
    schema = load_job_schema()
    Draft202012Validator.check_schema(schema)
    properties = schema["properties"]

    assert list(properties) == list(PipelineRequest.model_fields)
    assert schema["required"] == [
        "author",
        "final_title",
        "call_to_action",
        "input_dir",
        "topic",
    ]
    assert properties["content_type"]["enum"] == list(CONTENT_TYPES)
    assert properties["distribution_type"]["enum"] == list(DISTRIBUTION_TYPES)
    assert properties["language"]["enum"] == [*LANGUAGES, *LANGUAGE_ALIASES]
    assert properties["provider"]["enum"] == [*AI_PROVIDER_NAMES, None]
    assert properties["tts_provider"]["enum"] == [*TTS_PROVIDER_NAMES, None]
    assert properties["storage_backend"]["enum"] == ["memory", "sqlite", "postgres"]
    assert schema["x-markdown"]["title_property"] == "final_title"
    assert schema["x-markdown"]["call_to_action_property"] == "call_to_action"
    assert schema["x-markdown"]["keywords_property"] == "keywords"
    assert properties["topic"]["x-markdown"] == {"section": "Topic", "format": "text"}
    assert properties["source_notes"]["x-markdown"] == {
        "section": "Source notes",
        "format": "text",
    }


def test_job_schema_types_match_pipeline_request():
    schema = load_job_schema()
    model_schema = PipelineRequest.model_json_schema()
    execution_fields = {"input_dir", "topic"}

    for name, definition in schema["properties"].items():
        expected = schema_types(model_schema["properties"][name], model_schema)
        if name in execution_fields:
            expected.discard("null")
        assert schema_types(definition, schema) == expected, name

    for name in ("keywords",):
        assert schema_types(schema["properties"][name]["items"], schema) == schema_types(
            model_schema["properties"][name]["items"],
            model_schema,
        )


def test_job_schema_defaults_match_pipeline_request():
    properties = load_job_schema()["properties"]

    for name, field in PipelineRequest.model_fields.items():
        if field.is_required() or name in {"input_dir", "topic"}:
            continue
        expected = field.default
        if isinstance(expected, tuple):
            expected = list(expected)
        elif isinstance(expected, Path):
            expected = str(expected)
        assert properties[name]["default"] == expected, name


@pytest.mark.parametrize("path", sorted(Path("sample").glob("*/source-metadata.json")))
def test_runnable_sample_metadata_satisfies_job_schema(path):
    schema = load_job_schema()
    values = json.loads(path.read_text(encoding="utf-8"))

    Draft202012Validator(schema).validate(values)
    PipelineRequest.resolve(path)


def test_generate_metadata_files_writes_schema_valid_markdown_and_json(tmp_path):
    base = PipelineRequest.resolve().model_dump(mode="json")
    generated = GeneratedMetadata.model_validate({
        **base,
        "input_dir": ".",
        "topic": "Original topic",
        "final_title": "Generated title",
        "call_to_action": "Learn more",
        "language": "en",
    })
    seen = {}

    class FakeLlm:
        def generate(self, prompt, schema, **kwargs):
            seen.update({
                "prompt": prompt,
                "schema": schema,
                "label": kwargs["label"],
            })
            return generated, {}

    result = generate_metadata_files(
        "  What is AI?  ",
        tmp_path / "input7",
        tmp_path / "output7",
        language="vn",
        overrides={"content_type": "learning"},
        llm=FakeLlm(),
    )

    assert seen["schema"] is GeneratedMetadata
    assert seen["label"] == "metadata_creation"
    assert "What is AI?" in seen["prompt"]
    assert "Return only the" in seen["prompt"]
    assert "REQUIRED OVERRIDES are higher priority" not in seen["prompt"]
    assert "Preserve REQUIRED OVERRIDES exactly" in seen["prompt"]
    assert "Vietnamese (vi, vi-VN)" in seen["prompt"]
    assert '"total_generated_images"' in seen["prompt"]
    assert "OBJECTIVE" in seen["prompt"]
    assert result.markdown == tmp_path / "input7/video-metadata.md"
    assert result.source_metadata == tmp_path / "input7/source-metadata.json"
    assert result.metadata.topic == "What is AI?"
    assert result.metadata.language == "vi"
    payload = json.loads(result.source_metadata.read_text(encoding="utf-8"))
    assert payload["input_dir"] == "."
    assert payload["output"] == str((tmp_path / "output7/video.mp4").resolve())
    assert payload["content_type"] == "learning"
    Draft202012Validator(load_job_schema()).validate(payload)
    assert from_markdown(result.markdown.read_text(encoding="utf-8")) == payload


def test_generate_metadata_files_builds_provider_from_settings(monkeypatch, tmp_path):
    base = PipelineRequest.resolve().model_dump(mode="json")
    generated = GeneratedMetadata.model_validate({
        **base,
        "input_dir": ".",
        "topic": "Provider test",
    })
    settings = Settings(ai_provider="openai", narration_thinking_level="HIGH")
    seen = {}

    class FakeLlm:
        def generate(self, prompt, schema, **kwargs):
            seen["thinking"] = kwargs["thinking"]
            return generated, {}

    def create_llm(configured):
        seen["settings"] = configured
        return FakeLlm()

    monkeypatch.setattr(
        "leo_video_pipeline.schema.metadata_schema.create_llm",
        create_llm,
    )

    generate_metadata_files(
        "Provider test",
        tmp_path / "input",
        tmp_path / "output",
        language="en",
        settings=settings,
    )

    assert seen["settings"] is settings
    assert seen["thinking"] == "HIGH"


def test_generate_metadata_files_validates_overrides_before_writing(tmp_path):
    base = PipelineRequest.resolve().model_dump(mode="json")
    generated = GeneratedMetadata.model_validate({
        **base,
        "input_dir": ".",
        "topic": "Invalid override",
    })
    target = tmp_path / "input7"
    llm = SimpleNamespace(generate=lambda *_args, **_kwargs: (generated, {}))

    with pytest.raises(ValidationError):
        generate_metadata_files(
            "Invalid override",
            target,
            tmp_path / "output7",
            language="vi",
            overrides={"total_generated_images": 0},
            llm=llm,
        )

    assert not (target / "video-metadata.md").exists()
    assert not (target / "source-metadata.json").exists()


@pytest.mark.parametrize(
    ("topic", "language", "message"),
    [
        (" ", "en", "topic must not be empty"),
        ("Topic", "xx", "Unsupported language"),
    ],
)
def test_generate_metadata_files_rejects_invalid_request(
    tmp_path,
    topic,
    language,
    message,
):
    with pytest.raises(ValueError, match=message):
        generate_metadata_files(
            topic,
            tmp_path / "input",
            tmp_path / "output",
            language=language,
            llm=SimpleNamespace(generate=lambda *_args, **_kwargs: None),
        )


def test_generate_metadata_files_rejects_output_inside_input(tmp_path):
    with pytest.raises(ValueError, match="must be outside input_dir"):
        generate_metadata_files(
            "Topic",
            tmp_path / "input",
            tmp_path / "input/output",
            language="en",
            llm=SimpleNamespace(generate=lambda *_args, **_kwargs: None),
        )


def test_generate_metadata_files_preserves_two_argument_public_call(tmp_path):
    generated = GeneratedMetadata.model_validate({
        **PipelineRequest.resolve().model_dump(mode="json"),
        "input_dir": ".",
        "topic": "Backward compatible",
    })

    result = generate_metadata_files(
        "Backward compatible",
        tmp_path / "input",
        llm=SimpleNamespace(
            generate=lambda *_args, **_kwargs: (generated, {}),
        ),
    )

    payload = json.loads(result.source_metadata.read_text(encoding="utf-8"))
    assert result.metadata.language == "vi"
    assert payload["output"] == PipelineRequest.resolve().output.as_posix()


def test_public_api_exposes_metadata_generation():
    import leo_video_creator

    assert leo_video_creator.GeneratedMetadata is GeneratedMetadata
    assert leo_video_creator.GeneratedMetadataFiles is GeneratedMetadataFiles
    assert leo_video_creator.generate_metadata_files is generate_metadata_files
    assert leo_video_creator.generate_metadata_from_url is generate_metadata_from_url


def test_generate_metadata_from_url_uses_extracted_content_as_evidence(tmp_path):
    generated = GeneratedMetadata.model_validate({
        **PipelineRequest.resolve().model_dump(mode="json"),
        "input_dir": ".",
        "topic": "Sapiens review",
        "content_type": "book_summary",
    })
    document = WebDocument(
        url="https://example.com/sapiens-review",
        title="Sapiens review",
        author="Bethinking",
        description="A critical review",
        content="The review evaluates claims about human cooperation and shared stories.",
        images=("https://example.com/cover.jpg",),
    )
    seen = {}

    class FakeCrawler:
        def crawl_and_save(self, url, output_dir):
            seen["url"] = url
            seen["crawl_output_dir"] = output_dir
            return document, WebDocumentWriter(output_dir).write(document)

        def save_images(self, crawled, output_dir):
            seen["image_urls"] = crawled.images
            seen["image_output_dir"] = output_dir
            return ()

    class FakeLlm:
        def generate(self, prompt, _schema, **_kwargs):
            seen["prompt"] = prompt
            return generated, {}

    result = generate_metadata_from_url(
        "https://example.com/article",
        tmp_path / "input8",
        tmp_path / "output8",
        language="vi",
        overrides={
            "content_type": "book_summary",
            "total_generated_images": 3,
        },
        crawler=FakeCrawler(),
        llm=FakeLlm(),
    )

    assert seen["url"] == "https://example.com/article"
    assert seen["crawl_output_dir"] == (tmp_path / "input8").resolve()
    assert seen["image_urls"] == ("https://example.com/cover.jpg",)
    assert seen["image_output_dir"] == (tmp_path / "input8").resolve()
    assert "Canonical URL: https://example.com/sapiens-review" in seen["prompt"]
    assert "human cooperation and shared stories" in seen["prompt"]
    assert result.metadata.source_url == "https://example.com/sapiens-review"
    payload = json.loads(result.source_metadata.read_text(encoding="utf-8"))
    assert payload["source_url"] == "https://example.com/sapiens-review"
    assert payload["content_type"] == "book_summary"
    assert payload["total_generated_images"] == 3
    assert result.output_markdown is None
    assert result.output_source_metadata is None
    assert result.web_artifacts.markdown == tmp_path / "input8/web-content.md"
    assert result.web_artifacts.source == tmp_path / "input8/web-content.json"
    assert result.markdown.is_file()
    assert result.source_metadata.is_file()
    assert result.markdown.parent == (tmp_path / "input8").resolve()
    assert result.source_metadata.parent == (tmp_path / "input8").resolve()
    assert not (tmp_path / "output8/video-metadata.md").exists()
    assert not (tmp_path / "output8/source-metadata.json").exists()
    assert not (tmp_path / "output8/web-content.md").exists()
    assert not (tmp_path / "output8/web-content.json").exists()