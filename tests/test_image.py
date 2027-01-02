import base64
import io
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image
from pydantic import ValidationError

from leo_video_pipeline.cli import request_from_pipeline
from leo_video_pipeline.config import Settings
from leo_video_pipeline.image import (
    GENERATED_IMAGE_METADATA_NAME,
    GENERATED_IMAGE_NAME,
    IMAGE_ASPECT_RATIO,
    GoogleImageProvider,
    OpenAIImageProvider,
    OpenRouterImageProvider,
    _fingerprint,
    _fit_three_four,
    _google_image,
    _managed_images_are_current,
    _openai_image,
    _save_image,
    _source_images,
    ensure_scene_images,
    ensure_topic_image,
    generate_topic_image,
)
from leo_video_pipeline.jobs import PipelineRequest, SourceMetadata


def image_bytes() -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (320, 568), (25, 80, 140)).save(buffer, format="JPEG")
    return buffer.getvalue()


def test_scene_images_are_reused_changed_and_removed(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(
        "leo_video_pipeline.image.generate_topic_image",
        lambda prompt, _settings: calls.append(prompt) or image_bytes(),
    )

    assert ensure_scene_images(tmp_path, Settings(), {1: "First scene"}) == {1: "generated-scene-1.png"}
    assert ensure_scene_images(tmp_path, Settings(), {1: "First scene"}) == {1: "generated-scene-1.png"}
    assert calls == ["First scene"]

    ensure_scene_images(tmp_path, Settings(), {1: "Changed scene", 3: "Third scene"})
    assert calls == ["First scene", "Changed scene", "Third scene"]
    assert {path.name for path in _source_images(tmp_path)} == {
        "generated-scene-1.png",
        "generated-scene-3.png",
    }

    assert ensure_scene_images(tmp_path, Settings(), {}) == {}
    assert list(_source_images(tmp_path)) == []


def test_scene_image_generation_validates_count_and_prompts(tmp_path, monkeypatch):
    Image.new("RGB", (10, 10)).save(tmp_path / "source.png")
    monkeypatch.setattr(
        "leo_video_pipeline.image.generate_topic_image",
        lambda *_args: (_ for _ in ()).throw(AssertionError("validation must precede generation")),
    )

    with pytest.raises(ValueError, match="MAX_IMAGES=1"):
        ensure_scene_images(tmp_path, Settings(max_images=1), {1: "Scene"})
    with pytest.raises(ValueError, match="must not be empty"):
        ensure_scene_images(tmp_path, Settings(), {1: "  "})


def test_scene_image_failure_does_not_mark_set_current(tmp_path, monkeypatch):
    attempts = []

    def fail(prompt, _settings):
        attempts.append(prompt)
        raise RuntimeError("provider failed")

    monkeypatch.setattr("leo_video_pipeline.image.generate_topic_image", fail)

    with pytest.raises(RuntimeError, match="provider failed"):
        ensure_scene_images(tmp_path, Settings(), {1: "Scene one"})

    assert attempts == ["Scene one"]
    assert not (tmp_path / "generated-scenes.metadata.json").exists()


def test_topic_images_are_generated_beside_existing_source_images(
    tmp_path,
    monkeypatch,
):
    Image.new("RGB", (10, 10)).save(tmp_path / "source.png")
    calls = []
    monkeypatch.setattr(
        "leo_video_pipeline.image.generate_topic_image",
        lambda prompt, _settings: calls.append(prompt) or image_bytes(),
    )

    target = ensure_topic_image(
        tmp_path,
        "Smart city",
        Settings(),
        total_generated_images=3,
    )

    assert target == tmp_path / "generated-topic-1.png"
    assert (tmp_path / "source.png").is_file()
    assert [path.name for path in _source_images(tmp_path)] == [
        "generated-topic-1.png",
        "generated-topic-2.png",
        "generated-topic-3.png",
        "source.png",
    ]
    assert len(calls) == 3


def test_existing_generated_topic_images_only_fill_the_missing_count(
    tmp_path,
    monkeypatch,
):
    Image.new("RGB", (10, 10)).save(tmp_path / "cover.png")
    Image.new("RGB", (10, 10)).save(tmp_path / "generated-topic-1.png")
    calls = []
    monkeypatch.setattr(
        "leo_video_pipeline.image.generate_topic_image",
        lambda prompt, _settings: calls.append(prompt) or image_bytes(),
    )

    ensure_topic_image(
        tmp_path,
        "Smart city",
        Settings(),
        total_generated_images=3,
    )

    assert len(calls) == 2
    assert [path.name for path in _source_images(tmp_path) if path.name.startswith("generated-topic-")] == [
        "generated-topic-1.png",
        "generated-topic-2.png",
        "generated-topic-3.png",
    ]
    assert (tmp_path / "cover.png").is_file()


def test_request_includes_user_and_all_requested_generated_images(
    tmp_path,
    monkeypatch,
):
    Image.new("RGB", (10, 10)).save(tmp_path / "cover.png")
    monkeypatch.setattr(
        "leo_video_pipeline.image.generate_topic_image",
        lambda _prompt, _settings: image_bytes(),
    )

    request = request_from_pipeline(
        PipelineRequest(
            input_dir=tmp_path,
            topic="Agentic city",
            language="en",
            total_generated_images=3,
            **SourceMetadata.load().model_dump(),
        ),
        Settings(),
    )

    assert [image.name for image in request.images] == [
        "cover.png",
        "generated-topic-1.png",
        "generated-topic-2.png",
        "generated-topic-3.png",
    ]


def test_managed_images_are_replenished_when_one_is_missing(
    tmp_path,
    monkeypatch,
):
    calls = []
    monkeypatch.setattr(
        "leo_video_pipeline.image.generate_topic_image",
        lambda prompt, _settings: calls.append(prompt) or image_bytes(),
    )
    ensure_topic_image(
        tmp_path,
        "Agentic city",
        Settings(),
        total_generated_images=3,
    )
    (tmp_path / "generated-topic-2.png").unlink()
    calls.clear()

    ensure_topic_image(
        tmp_path,
        "Agentic city",
        Settings(),
        total_generated_images=3,
    )

    assert len(calls) == 1
    assert (tmp_path / "generated-topic-2.png").is_file()


def test_requested_generated_images_respect_max_image_limit(
    tmp_path,
    monkeypatch,
):
    Image.new("RGB", (10, 10)).save(tmp_path / "cover.png")
    monkeypatch.setattr(
        "leo_video_pipeline.image.generate_topic_image",
        lambda *_args: (_ for _ in ()).throw(AssertionError("must validate before generation")),
    )

    with pytest.raises(ValueError, match="MAX_IMAGES=2"):
        ensure_topic_image(
            tmp_path,
            "Smart city",
            Settings(max_images=2),
            total_generated_images=2,
        )


def test_topic_image_is_generated_and_saved_for_an_empty_input(tmp_path, monkeypatch):
    prompts = []

    def generate(prompt, settings):
        prompts.append((prompt, settings))
        return image_bytes()

    monkeypatch.setattr("leo_video_pipeline.image.generate_topic_image", generate)
    settings = Settings()

    target = ensure_topic_image(tmp_path, "What is an AI Agent for a Smart City?", settings)

    assert target == tmp_path / GENERATED_IMAGE_NAME
    assert target.is_file()
    assert "What is an AI Agent for a Smart City?" in prompts[0][0]
    assert "Content strategy: learning" in prompts[0][0]
    assert "Explain concepts progressively" in prompts[0][0]
    assert "Vietnamese (vi)" in prompts[0][0]
    assert IMAGE_ASPECT_RATIO in prompts[0][0]
    assert prompts[0][1] is settings
    with Image.open(target) as image:
        assert image.format == "PNG"
        assert image.size == (318, 424)
        assert image.width / image.height == 3 / 4


def test_pipeline_request_reads_the_generated_image(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "leo_video_pipeline.image.generate_topic_image",
        lambda _prompt, _settings: image_bytes(),
    )

    request = request_from_pipeline(
        PipelineRequest(
            input_dir=tmp_path,
            topic="Agentic city",
            language="en",
            content_type="documentary",
            total_generated_images=2,
            **SourceMetadata.load().model_dump(),
        ),
        Settings(),
    )

    assert [image.name for image in request.images] == [
        "generated-topic-1.png",
        "generated-topic-2.png",
    ]
    assert all(image.content.startswith(b"\x89PNG") for image in request.images)


def test_managed_topic_image_is_reused_only_for_the_same_topic(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(
        "leo_video_pipeline.image.generate_topic_image",
        lambda prompt, _settings: calls.append(prompt) or image_bytes(),
    )

    assert ensure_topic_image(tmp_path, "First topic", Settings()) is not None
    assert ensure_topic_image(tmp_path, "First topic", Settings()) is None
    assert ensure_topic_image(tmp_path, "Second topic", Settings()) is not None
    assert len(calls) == 2


def test_managed_topic_images_are_reused_for_the_same_complete_request(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(
        "leo_video_pipeline.image.generate_topic_image",
        lambda prompt, _settings: calls.append(prompt) or image_bytes(),
    )

    ensure_topic_image(
        tmp_path,
        "Agentic city",
        Settings(),
        content_type="learning",
        language="vi",
        total_generated_images=2,
    )
    assert (
        ensure_topic_image(
            tmp_path,
            "Agentic city",
            Settings(),
            content_type="learning",
            language="vi",
            total_generated_images=2,
        )
        is None
    )
    assert len(calls) == 2


def test_changing_generated_image_count_removes_stale_managed_images(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "leo_video_pipeline.image.generate_topic_image",
        lambda _prompt, _settings: image_bytes(),
    )

    ensure_topic_image(
        tmp_path,
        "Agentic city",
        Settings(),
        content_type="learning",
        language="vi",
        total_generated_images=2,
    )
    assert (tmp_path / "generated-topic-1.png").is_file()
    assert (tmp_path / "generated-topic-2.png").is_file()

    ensure_topic_image(
        tmp_path,
        "Agentic city",
        Settings(),
        content_type="learning",
        language="vi",
        total_generated_images=1,
    )

    assert (tmp_path / GENERATED_IMAGE_NAME).is_file()
    assert not (tmp_path / "generated-topic-1.png").exists()
    assert not (tmp_path / "generated-topic-2.png").exists()
    assert (tmp_path / GENERATED_IMAGE_METADATA_NAME).is_file()


def test_untracked_excess_generated_images_are_trimmed_to_requested_count(
    tmp_path,
    monkeypatch,
):
    for index in range(1, 4):
        Image.new("RGB", (10, 10)).save(tmp_path / f"generated-topic-{index}.png")
    monkeypatch.setattr(
        "leo_video_pipeline.image.generate_topic_image",
        lambda *_args: (_ for _ in ()).throw(AssertionError("excess images should not trigger generation")),
    )

    ensure_topic_image(
        tmp_path,
        "Agentic city",
        Settings(),
        total_generated_images=2,
    )

    assert [path.name for path in _source_images(tmp_path) if path.name.startswith("generated-topic-")] == [
        "generated-topic-1.png",
        "generated-topic-2.png",
    ]


def test_existing_generated_name_without_metadata_is_preserved(tmp_path, monkeypatch):
    Image.new("RGB", (320, 568), "white").save(tmp_path / GENERATED_IMAGE_NAME)
    monkeypatch.setattr(
        "leo_video_pipeline.image.generate_topic_image",
        lambda *_args: (_ for _ in ()).throw(AssertionError("must preserve user image")),
    )

    assert ensure_topic_image(tmp_path, "A new topic", Settings()) is None
    assert (tmp_path / GENERATED_IMAGE_NAME).is_file()
    assert (tmp_path / GENERATED_IMAGE_METADATA_NAME).is_file()


def test_existing_images_cannot_exceed_maximum_before_reconciliation(
    tmp_path,
    monkeypatch,
):
    Image.new("RGB", (10, 10)).save(tmp_path / "one.png")
    Image.new("RGB", (10, 10)).save(tmp_path / "two.png")
    monkeypatch.setattr(
        "leo_video_pipeline.image.generate_topic_image",
        lambda *_args: (_ for _ in ()).throw(AssertionError("must validate before generation")),
    )

    with pytest.raises(ValueError, match="Input image count 2 exceeds MAX_IMAGES=1"):
        ensure_topic_image(
            tmp_path,
            "Smart city",
            Settings(max_images=1),
        )


def test_topic_image_prompt_uses_content_purpose_language_and_image_index(tmp_path, monkeypatch):
    prompts = []
    monkeypatch.setattr(
        "leo_video_pipeline.image.generate_topic_image",
        lambda prompt, _settings: prompts.append(prompt) or image_bytes(),
    )

    ensure_topic_image(
        tmp_path,
        "How cities coordinate autonomous systems",
        Settings(),
        content_type="business_report",
        language="ja",
        total_generated_images=2,
    )

    assert len(prompts) == 2
    assert "Content strategy: business_report" in prompts[0]
    assert "Explain verified context, metrics, findings" in prompts[0]
    assert "Audience language: Japanese (ja)" in prompts[0]
    assert "image 1 of 2" in prompts[0]
    assert "image 2 of 2" in prompts[1]


def test_total_generated_images_defaults_to_one():
    request = PipelineRequest(
        topic="Default image count",
        **SourceMetadata.load().model_dump(),
    )

    assert request.total_generated_images == 1


def test_pipeline_request_reads_total_generated_images_from_sample_metadata():
    metadata = Path(__file__).resolve().parents[1] / "sample/input5/source-metadata.json"

    assert PipelineRequest.resolve(metadata).total_generated_images == 2


@pytest.mark.parametrize("count", [0, -1])
def test_total_generated_images_must_be_positive(count):
    with pytest.raises(ValidationError, match="greater than or equal to 1"):
        PipelineRequest(
            topic="Invalid image count",
            total_generated_images=count,
            **SourceMetadata.load().model_dump(),
        )


@pytest.mark.parametrize("count", [0, -1, 1.5, True])
def test_topic_image_count_must_be_a_positive_integer(tmp_path, count):
    with pytest.raises(ValueError, match="integer of at least 1"):
        ensure_topic_image(
            tmp_path,
            "Invalid image count",
            Settings(),
            total_generated_images=count,
        )


def test_source_images_requires_an_existing_directory(tmp_path):
    missing = tmp_path / "missing"

    with pytest.raises(FileNotFoundError, match="Input directory not found"):
        _source_images(missing)


def test_topic_image_requires_a_non_empty_topic(tmp_path):
    with pytest.raises(ValueError, match="topic must not be empty"):
        ensure_topic_image(tmp_path, "  ", Settings())


@pytest.mark.parametrize(
    ("content_type", "language", "message"),
    [
        ("unsupported", "vi", "Unsupported content type"),
        ("learning", "unsupported", "Unsupported language"),
    ],
)
def test_topic_image_rejects_invalid_generation_context(
    tmp_path,
    content_type,
    language,
    message,
):
    with pytest.raises(ValueError, match=message):
        ensure_topic_image(
            tmp_path,
            "Valid topic",
            Settings(),
            content_type=content_type,
            language=language,
        )


def test_fit_three_four_rejects_too_small_images():
    with pytest.raises(RuntimeError, match="too small"):
        _fit_three_four(Image.new("RGB", (1, 1)))


def test_save_image_rejects_invalid_bytes(tmp_path):
    target = tmp_path / "invalid.png"

    with pytest.raises(RuntimeError, match="invalid image bytes"):
        _save_image(b"not an image", target)


@pytest.mark.parametrize(
    "provider",
    ["google", "openai", "openrouter", "anthropic"],
)
def test_generate_topic_image_dispatches_supported_provider(monkeypatch, provider):
    seen = []

    monkeypatch.setattr(
        GoogleImageProvider,
        "generate",
        lambda self, prompt: seen.append(("google", prompt, self.settings)) or b"google",
    )
    monkeypatch.setattr(
        OpenAIImageProvider,
        "generate",
        lambda self, prompt: seen.append(("openai", prompt, self.settings)) or b"openai",
    )
    monkeypatch.setattr(
        OpenRouterImageProvider,
        "generate",
        lambda self, prompt: seen.append(("openrouter", prompt, self.settings)) or b"openai",
    )
    settings = Settings(ai_provider=provider)

    if provider == "anthropic":
        with pytest.raises(RuntimeError, match="cannot generate images"):
            generate_topic_image("prompt", settings)
    else:
        assert generate_topic_image("prompt", settings) in {b"google", b"openai"}
        assert seen[0][1] == "prompt"


def test_google_image_uses_api_key_and_returns_inline_data(monkeypatch):
    closed = []

    class Models:
        def generate_content(self, **kwargs):
            assert kwargs["model"] == "gemini-image"
            assert kwargs["contents"] == "prompt"
            assert kwargs["config"].response_modalities == ["IMAGE"]
            return SimpleNamespace(
                candidates=[
                    SimpleNamespace(
                        content=SimpleNamespace(
                            parts=[SimpleNamespace(inline_data=SimpleNamespace(data=b"google-image"))]
                        )
                    )
                ]
            )

    class Client:
        models = Models()

        def close(self):
            closed.append(True)

    types = SimpleNamespace(
        GenerateContentConfig=lambda **kwargs: SimpleNamespace(**kwargs),
        ImageConfig=lambda **kwargs: SimpleNamespace(**kwargs),
    )
    genai = SimpleNamespace(Client=lambda **kwargs: Client())
    monkeypatch.setitem(sys.modules, "google", SimpleNamespace(genai=genai))
    monkeypatch.setitem(sys.modules, "google.genai", SimpleNamespace(types=types))
    monkeypatch.setitem(
        sys.modules,
        "google.genai.types",
        types,
    )

    result = _google_image(
        "prompt",
        Settings(
            gemini_api_key="secret",
            gemini_image_model_id="gemini-image",
        ),
    )

    assert result == b"google-image"
    assert closed == [True]


def test_google_image_uses_vertex_configuration(monkeypatch):
    seen = {}

    class Client:
        models = SimpleNamespace(generate_content=lambda **kwargs: SimpleNamespace(candidates=[]))

        def close(self):
            seen["closed"] = True

    def fake_require_project(settings):
        seen["project"] = True
        return "project-id"

    def fake_ensure_adc(project):
        seen["adc"] = project

    monkeypatch.setattr("leo_video_pipeline.image._require_project", fake_require_project)
    monkeypatch.setattr("leo_video_pipeline.image._ensure_adc", fake_ensure_adc)
    types = SimpleNamespace(
        GenerateContentConfig=lambda **kwargs: SimpleNamespace(**kwargs),
        ImageConfig=lambda **kwargs: SimpleNamespace(**kwargs),
    )

    def fake_client(**kwargs):
        seen["client"] = kwargs
        return Client()

    genai = SimpleNamespace(Client=fake_client)
    monkeypatch.setitem(sys.modules, "google", SimpleNamespace(genai=genai))
    monkeypatch.setitem(sys.modules, "google.genai", SimpleNamespace(types=types))
    monkeypatch.setitem(sys.modules, "google.genai.types", types)

    with pytest.raises(RuntimeError, match="returned no image data"):
        _google_image("prompt", Settings())

    assert seen["project"] is True
    assert seen["adc"] == "project-id"
    assert seen["client"]["vertexai"] is True
    assert seen["closed"] is True


def test_openai_image_supports_openai_and_openrouter(monkeypatch):
    created = []

    class Images:
        def generate(self, **kwargs):
            created.append(kwargs)
            return SimpleNamespace(data=[SimpleNamespace(b64_json=base64.b64encode(b"provider-image").decode())])

    class Client:
        def __init__(self, **kwargs):
            created.append(kwargs)
            self.images = Images()

        def close(self):
            created.append("closed")

    openai = SimpleNamespace(OpenAI=Client)
    monkeypatch.setitem(sys.modules, "openai", openai)

    openai_result = _openai_image(
        "prompt",
        Settings(
            image_provider="openai",
            openai_api_key="secret",
            openai_base_url="https://example.test/v1",
        ),
    )
    openrouter_result = _openai_image(
        "prompt",
        Settings(
            image_provider="openrouter",
            openrouter_api_key="secret",
            openrouter_image_model="black-forest-labs/custom-flux",
            openrouter_image_size="768",
            openrouter_image_aspect_ratio="3:4",
        ),
    )

    assert openai_result == b"provider-image"
    assert openrouter_result == b"provider-image"
    assert created[-1] == "closed"
    image_requests = [item for item in created if isinstance(item, dict) and item.get("prompt") == "prompt"]
    assert image_requests[0]["size"] == "1024x1536"
    assert "extra_body" not in image_requests[0]
    assert image_requests[1]["model"] == "black-forest-labs/custom-flux"
    assert image_requests[1]["size"] == "768"
    assert image_requests[1]["extra_body"] == {"aspect_ratio": IMAGE_ASPECT_RATIO}


@pytest.mark.parametrize(
    ("settings", "message"),
    [
        (Settings(image_provider="openai"), "Set OPENAI_API_KEY"),
        (Settings(image_provider="openrouter"), "Set OPENROUTER_API_KEY"),
    ],
)
def test_openai_image_requires_provider_key(monkeypatch, settings, message):
    monkeypatch.setitem(sys.modules, "openai", SimpleNamespace(OpenAI=object))

    with pytest.raises(RuntimeError, match=message):
        _openai_image("prompt", settings)


@pytest.mark.parametrize(
    ("data", "message"),
    [
        (SimpleNamespace(data=[]), "returned no image data"),
        (
            SimpleNamespace(data=[SimpleNamespace(b64_json="%%%")]),
            "invalid base64 data",
        ),
    ],
)
def test_openai_image_rejects_bad_responses(monkeypatch, data, message):
    class Client:
        def __init__(self, **_kwargs):
            self.images = SimpleNamespace(generate=lambda **_kwargs: data)

        def close(self):
            pass

    monkeypatch.setitem(sys.modules, "openai", SimpleNamespace(OpenAI=Client))

    with pytest.raises(RuntimeError, match=message):
        _openai_image("prompt", Settings(image_provider="openai", openai_api_key="secret"))


@pytest.mark.parametrize(
    ("payload", "message"),
    [
        ("{", "Invalid generated image metadata"),
        (json.dumps({"wrong": "fingerprint"}), "Invalid generated image metadata"),
    ],
)
def test_managed_image_metadata_is_validated(tmp_path, payload, message):
    metadata = tmp_path / GENERATED_IMAGE_METADATA_NAME
    metadata.write_text(payload, encoding="utf-8")

    with pytest.raises(ValueError, match=message):
        _managed_images_are_current(
            [tmp_path / GENERATED_IMAGE_NAME],
            (tmp_path / GENERATED_IMAGE_NAME,),
            metadata,
            "fingerprint",
        )


def test_managed_image_metadata_accepts_matching_fingerprint(tmp_path):
    metadata = tmp_path / GENERATED_IMAGE_METADATA_NAME
    target = tmp_path / GENERATED_IMAGE_NAME
    target.touch()
    metadata.write_text(
        json.dumps({"fingerprint": "fingerprint"}),
        encoding="utf-8",
    )

    assert _managed_images_are_current(
        [target],
        (target,),
        metadata,
        "fingerprint",
    )


def test_fingerprint_distinguishes_provider_model_and_prompts():
    settings = Settings(ai_provider="openrouter", openrouter_image_model="muse")

    first = _fingerprint(("first", "second"), settings)
    second = _fingerprint(("first", "changed"), settings)

    assert first != second
    assert len(first) == 64


def test_fingerprint_distinguishes_openrouter_image_size():
    first = _fingerprint(
        ("prompt",),
        Settings(ai_provider="openrouter", openrouter_image_size="768"),
    )
    second = _fingerprint(
        ("prompt",),
        Settings(ai_provider="openrouter", openrouter_image_size="2K"),
    )

    assert first != second
