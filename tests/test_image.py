import io

from PIL import Image

from leo_video_pipeline.cli import request_from_pipeline
from leo_video_pipeline.config import Settings
from leo_video_pipeline.image import GENERATED_IMAGE_NAME, IMAGE_ASPECT_RATIO, ensure_topic_image
from leo_video_pipeline.jobs import PipelineRequest, SourceMetadata


def image_bytes() -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (320, 568), (25, 80, 140)).save(buffer, format="JPEG")
    return buffer.getvalue()


def test_topic_image_is_not_generated_when_input_has_an_image(tmp_path, monkeypatch):
    Image.new("RGB", (10, 10)).save(tmp_path / "source.png")

    def unexpected_call(*_args):
        raise AssertionError("image generation should not run")

    monkeypatch.setattr("leo_video_pipeline.image.generate_topic_image", unexpected_call)

    assert ensure_topic_image(tmp_path, "Smart city", Settings()) is None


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
            **SourceMetadata.load().model_dump(),
        ),
        Settings(),
    )

    assert [image.name for image in request.images] == [GENERATED_IMAGE_NAME]
    assert request.images[0].content.startswith(b"\x89PNG")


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


def test_existing_generated_name_without_metadata_is_preserved(tmp_path, monkeypatch):
    Image.new("RGB", (320, 568), "white").save(tmp_path / GENERATED_IMAGE_NAME)
    monkeypatch.setattr(
        "leo_video_pipeline.image.generate_topic_image",
        lambda *_args: (_ for _ in ()).throw(AssertionError("must preserve user image")),
    )

    assert ensure_topic_image(tmp_path, "A new topic", Settings()) is None
