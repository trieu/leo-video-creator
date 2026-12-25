"""Build real SDK request objects against fake clients, so signature mistakes surface offline."""
import io
import json
import os
from importlib.metadata import PackageNotFoundError
from pathlib import Path
from types import SimpleNamespace

import pytest
from conftest import responses, wav_bytes
from PIL import Image

from leo_video_pipeline.ai import create_llm, create_tts
from leo_video_pipeline.ai.google import GoogleLLM, GoogleTTS, _ensure_adc
from leo_video_pipeline.cli import (
    CliApplication,
    apply_overrides,
    build_parser,
    read_inputs,
    request_from_pipeline,
    resolve_request,
    validate_delivery_paths,
)
from leo_video_pipeline.config import Settings
from leo_video_pipeline.delivery import atomic_deliver
from leo_video_pipeline.jobs import PipelineRequest, SourceMetadata
from leo_video_pipeline.models import VisionResult
from storage import LocalArtifactStore


def test_gemini_adapter(tmp_path):
    Image.new("RGB", (8, 8)).save(tmp_path / "a.jpg")
    seen = {}

    def generate_content(**kwargs):
        seen.update(kwargs)
        return SimpleNamespace(parsed=None, text=responses()[VisionResult].model_dump_json(), usage_metadata=None)

    client = SimpleNamespace(models=SimpleNamespace(generate_content=generate_content))
    result, usage = GoogleLLM(client, "m").generate(
        "p", VisionResult, images=[tmp_path / "a.jpg"], media="HIGH", thinking="MEDIUM", label="vision")
    assert result.image_facts[0].i == 0 and usage["node"] == "vision"
    assert usage["cost"] is None
    assert len(seen["contents"]) == 2 and seen["model"] == "m"


def test_gemini_adapter_estimates_cost_from_usage_metadata():
    meta = SimpleNamespace(
        prompt_token_count=3480,
        candidates_token_count=778,
        thoughts_token_count=None,
        total_token_count=4258,
    )
    client = SimpleNamespace(
        models=SimpleNamespace(
            generate_content=lambda **_: SimpleNamespace(
                parsed=None,
                text=responses()[VisionResult].model_dump_json(),
                usage_metadata=meta,
            )
        )
    )
    _, usage = GoogleLLM(client, "gemini-3.5-flash-lite").generate(
        "p", VisionResult, label="audio_first_narration"
    )
    assert usage["prompt_tokens"] == 3480
    assert usage["output_tokens"] == 778
    assert usage["total_tokens"] == 4258
    assert usage["cost"] == 0.002989


def test_gemini_adapter_includes_thought_tokens_and_handles_unknown_model():
    meta = SimpleNamespace(
        prompt_token_count=1000,
        candidates_token_count=500,
        thoughts_token_count=200,
        total_token_count=1700,
    )
    client = SimpleNamespace(
        models=SimpleNamespace(
            generate_content=lambda **_: SimpleNamespace(
                parsed=None,
                text=responses()[VisionResult].model_dump_json(),
                usage_metadata=meta,
            )
        )
    )
    _, usage = GoogleLLM(client, "publishers/google/models/gemini-3.5-flash-lite-001").generate(
        "p", VisionResult
    )
    assert usage["cost"] == 0.00205

    _, unknown_usage = GoogleLLM(client, "custom-unpriced-model").generate("p", VisionResult)
    assert unknown_usage["cost"] is None


def test_gemini_api_key_adapter(monkeypatch):
    import google.genai as genai

    seen = {}

    def client(**kwargs):
        seen.update(kwargs)
        return SimpleNamespace(models=SimpleNamespace(generate_content=lambda **_: None))

    monkeypatch.setattr(genai, "Client", client)
    adapter = GoogleLLM.from_settings(Settings(
        gemini_api_key="gemini-secret",
        gemini_text_model_id="gemini-3.5-flash-lite",
    ))
    assert seen == {"api_key": "gemini-secret"}
    assert adapter.model == "gemini-3.5-flash-lite"
    assert "gemini-secret" not in repr(adapter)


def test_expired_adc_has_actionable_error(monkeypatch):
    import google.auth
    from google.auth.exceptions import RefreshError

    class ExpiredCredentials:
        """Expired Google credentials used to verify ADC error messaging."""

        def refresh(self, request):
            raise RefreshError("refresh token revoked")

    monkeypatch.setattr(google.auth, "default", lambda: (ExpiredCredentials(), "leocdp"))
    with pytest.raises(RuntimeError, match="gcloud auth application-default login"):
        _ensure_adc("leocdp")


def test_tts_adapter_requests_lossless_audio():
    seen = {}

    def synthesize_speech(**kwargs):
        seen.update(kwargs)
        return SimpleNamespace(audio_content=wav_bytes(0.1))

    GoogleTTS(SimpleNamespace(synthesize_speech=synthesize_speech), "tts").synthesize("hi", "en-US", "Kore", "calm")
    assert seen["audio_config"].audio_encoding.name == "LINEAR16"
    assert "Speak only in English (en-US)" in seen["input"].prompt
    assert "do not translate" in seen["input"].prompt
    assert seen["input"].prompt.endswith("calm")


def test_tts_adapter_retries_without_prompt_after_usage_policy_rejection():
    from google.api_core.exceptions import InvalidArgument

    inputs = []

    def synthesize_speech(**kwargs):
        inputs.append(kwargs["input"])
        if len(inputs) == 1:
            raise InvalidArgument("input text or prompt violates usage guidelines")
        return SimpleNamespace(audio_content=wav_bytes(0.1))

    provider = GoogleTTS(SimpleNamespace(synthesize_speech=synthesize_speech), "tts")

    audio = provider.synthesize("The approved narration.", "en-US", "Kore", "calm")

    assert audio
    assert inputs[0].prompt
    assert not inputs[1].prompt
    assert inputs[0].text == inputs[1].text == "The approved narration."


def test_cli_reads_inputs(tmp_path):
    Image.new("RGB", (8, 8)).save(tmp_path / "a.png")
    args = build_parser().parse_args(["--input-dir", str(tmp_path), "--topic", "T", "--keywords", "a", "b"])
    fields = read_inputs(args)
    assert fields["keywords"] == ("a", "b") and [n for n, _ in fields["images"]] == ["a.png"]
    assert "voice" not in fields


def test_cli_script_builds_authored_request(monkeypatch, tmp_path):
    from leo_video_pipeline.cli import CliApplication
    from leo_video_pipeline.core_api import VideoJobResult

    sample = Path(__file__).parents[1] / "sample/input9"
    source = tmp_path / "video-script.md"
    source.write_text((sample / "video-script.md").read_text(encoding="utf-8"), encoding="utf-8")
    Image.new("RGB", (8, 8)).save(tmp_path / "info-transformer.png")
    result = VideoJobResult(
        job_id="vid-script",
        video="artifact/video.mp4",
        voiceover="artifact/voice.mp3",
        segments=3,
        duration=18.0,
        av_delta_seconds=0.0,
    )
    captured = {}

    def execute(_self, creator, args, settings=None, **kwargs):
        captured["request"] = args.script_request
        captured["output"] = args.output
        return result.job_id, result

    class CreatorContext:
        def __enter__(self):
            return SimpleNamespace()

        def __exit__(self, *args):
            return None

    monkeypatch.setattr(CliApplication, "_execute", execute)
    monkeypatch.setattr(
        "leo_video_pipeline.cli.Settings.from_env",
        classmethod(lambda cls: Settings()),
    )
    monkeypatch.setattr(
        "leo_video_pipeline.cli.VideoCreator.open",
        lambda **kwargs: CreatorContext(),
    )
    monkeypatch.setattr(
        "leo_video_pipeline.image.generate_topic_image",
        lambda _prompt, _settings: b"generated",
    )
    monkeypatch.setattr(
        "leo_video_pipeline.image._save_image",
        lambda _data, target: target.write_bytes(b"generated"),
    )

    payload = CliApplication().run([
        "--script",
        str(source),
        "--output",
        str(tmp_path / "script.mp4"),
    ])

    assert payload["job_id"] == "vid-script"
    assert captured["request"].authored_narration is not None
    assert captured["request"].authored_visuals is not None
    assert [image.name for image in captured["request"].images] == [
        "generated-scene-1.png",
        "info-transformer.png",
    ]
    assert captured["output"] == (tmp_path / "script.mp4").resolve()


def test_cli_help_documents_public_workflow_and_optional_contact_fields():
    help_text = build_parser().format_help()

    assert help_text.startswith("usage: leo-video-creator")
    assert "content and metadata" in help_text
    assert "--clear-email" in help_text
    assert "--clear-website" in help_text
    assert "--source-url" in help_text
    assert "--clear-source-url" in help_text
    assert "--summary" in help_text
    assert "--no-summary" in help_text
    assert "--job-id" in help_text
    assert "--script MARKDOWN" in help_text
    assert "--version" in help_text


def test_cli_version_falls_back_during_development(monkeypatch):
    monkeypatch.setattr(
        "leo_video_pipeline.cli.version",
        lambda _: (_ for _ in ()).throw(PackageNotFoundError()),
    )

    with pytest.raises(SystemExit):
        build_parser().parse_args(["--version"])


def test_cli_application_normalizes_job_id(monkeypatch, tmp_path):
    from leo_video_pipeline.cli import CliApplication, VideoCreator
    from leo_video_pipeline.core_api import VideoJobResult

    result = VideoJobResult(
        job_id="vid-test",
        video="artifact/video.mp4",
        voiceover="artifact/voice.mp3",
        segments=1,
        duration=1.0,
        av_delta_seconds=0.0,
    )
    delivered = []
    opened = {}
    creator = SimpleNamespace(
        deliver=lambda job_id, output: delivered.append((job_id, output)) or result,
    )

    class CreatorContext:
        def __enter__(self):
            return creator

        def __exit__(self, *args):
            return None

    monkeypatch.setattr(
        VideoCreator,
        "open",
        staticmethod(lambda **kwargs: opened.update(kwargs) or CreatorContext()),
    )
    monkeypatch.setattr(
        "leo_video_pipeline.cli.validate_delivery_paths",
        lambda _: (tmp_path / "video.mp4", tmp_path / "narration_full.mp3"),
    )

    payload = CliApplication().run([
        "--job-id",
        "  vid-test  ",
        "--output",
        str(tmp_path / "video.mp4"),
    ])

    assert payload["job_id"] == "vid-test"
    assert delivered == [("vid-test", tmp_path / "video.mp4")]
    assert opened["storage_backend"] == "sqlite"
    assert opened["sqlite_path"].endswith(".video_store/state.sqlite3")


@pytest.mark.parametrize(
    "argv,message",
    [
        (["--job-id", "   "], "--job-id must not be empty"),
        (["--job-id", "vid-test", "--overwrite"], "cannot be used with --job-id"),
    ],
)
def test_cli_application_rejects_inconsistent_mode_combinations(argv, message, capsys):
    with pytest.raises(SystemExit) as error:
        CliApplication().run(argv)

    assert error.value.code == 2
    assert message in capsys.readouterr().err


@pytest.mark.parametrize("missing_field", ["input_dir", "topic"])
def test_cli_application_requires_creation_inputs(tmp_path, missing_field, capsys):
    config = tmp_path / "project.json"
    values = {
        "author": "Trieu",
        "final_title": "Title",
        "call_to_action": "Learn more",
        "input_dir": str(tmp_path),
        "topic": "Topic",
    }
    values[missing_field] = None
    config.write_text(json.dumps(values))

    with pytest.raises(SystemExit) as error:
        CliApplication().run(["--source-metadata", str(config)])

    assert error.value.code == 2
    assert "--input-dir and --topic" in capsys.readouterr().err


def test_cli_can_clear_optional_contacts_and_restore_summary(tmp_path):
    (tmp_path / "a.png").write_bytes(b"png")
    config = tmp_path / "project.json"
    config.write_text(json.dumps({
        "author": "Trieu",
        "email": "trieu@example.com",
        "website": "https://example.com",
        "source_url": "https://example.com/article",
        "final_title": "Title",
        "call_to_action": "Learn more",
        "summary_enabled": False,
        "input_dir": ".",
        "topic": "Topic",
    }))
    args = build_parser().parse_args([
        "--source-metadata", str(config),
        "--clear-email",
        "--clear-website",
        "--clear-source-url",
        "--summary",
    ])

    fields = read_inputs(args)

    assert fields["source_metadata"].email is None
    assert fields["source_metadata"].website is None
    assert fields["source_metadata"].source_url is None
    assert fields["summary_enabled"] is True


def test_cli_result_includes_usage_and_model_metadata(tmp_path):
    from leo_video_pipeline.cli import CliApplication
    from leo_video_pipeline.core_api import VideoJobResult

    result = VideoJobResult(
        job_id="vid-test",
        video="artifact/video.mp4",
        voiceover="artifact/voice.mp3",
        segments=5,
        duration=10.0,
        av_delta_seconds=0.0,
        total_tokens=1234,
        actual_text_model="gemini-test",
        actual_tts_model="tts-test",
        total_cost=0.012345,
    )
    payload = CliApplication._output_payload(
        "vid-test",
        result,
        tmp_path / "video.mp4",
        tmp_path / "voice.mp3",
    )

    assert payload["total_tokens"] == 1234
    assert payload["actual_text_model"] == "gemini-test"
    assert payload["actual_tts_model"] == "tts-test"
    assert payload["total_cost"] == 0.012345


def test_cli_accepts_vn_and_normalizes_to_vi(tmp_path):
    (tmp_path / "a.png").write_bytes(b"png")
    args = build_parser().parse_args([
        "--input-dir", str(tmp_path),
        "--topic", "Vietnamese content",
        "--language", "vn",
    ])
    fields = read_inputs(args)
    assert args.language == "vi"
    assert fields["language"] == "vi"


def test_cli_accepts_content_and_distribution_strategies(tmp_path):
    (tmp_path / "a.png").write_bytes(b"png")
    args = build_parser().parse_args([
        "--input-dir", str(tmp_path),
        "--topic", "A short documentary",
        "--content-type", "documentary",
        "--distribution-type", "short_form",
    ])
    fields = read_inputs(args)

    assert fields["content_type"] == "documentary"
    assert fields["distribution_type"] == "short_form"
    assert fields["summary_enabled"] is True


def test_cli_accepts_positive_total_generated_images(tmp_path):
    args = build_parser().parse_args([
        "--input-dir", str(tmp_path),
        "--topic", "A visual series",
        "--total-generated-images", "3",
    ])

    resolved = resolve_request(args)

    assert resolved.total_generated_images == 3


def test_cli_request_generates_managed_images_beside_cover(
    monkeypatch,
    tmp_path,
):
    Image.new("RGB", (8, 8)).save(tmp_path / "cover.png")
    calls = []

    def generated_image(prompt, _settings):
        calls.append(prompt)
        buffer = io.BytesIO()
        Image.new("RGB", (320, 568), "white").save(buffer, format="JPEG")
        return buffer.getvalue()

    monkeypatch.setattr(
        "leo_video_pipeline.image.generate_topic_image",
        generated_image,
    )

    args = resolve_request(build_parser().parse_args([
        "--input-dir",
        str(tmp_path),
        "--topic",
        "A visual series",
        "--total-generated-images",
        "3",
    ]))

    request = request_from_pipeline(args.request_config, Settings())

    assert len(calls) == 3
    assert [image.name for image in request.images] == [
        "cover.png",
        "generated-topic-1.png",
        "generated-topic-2.png",
        "generated-topic-3.png",
    ]


def test_cli_generates_metadata_then_runs_from_generated_json(monkeypatch, tmp_path):
    from leo_video_pipeline.cli import CliApplication, VideoCreator
    from leo_video_pipeline.core_api import VideoJobResult
    from leo_video_pipeline.schema.metadata_schema import GeneratedMetadataFiles

    input_dir = tmp_path / "input7"
    input_dir.mkdir()
    source_path = input_dir / "source-metadata.json"
    markdown_path = input_dir / "video-metadata.md"
    source_path.write_text(json.dumps({
        "author": "Trieu",
        "final_title": "AI explained",
        "call_to_action": "Keep learning",
        "input_dir": ".",
        "topic": "What is AI",
        "language": "vi",
    }))
    generated = GeneratedMetadataFiles(
        markdown_path,
        source_path,
        SimpleNamespace(),
    )
    seen = {}

    def generate(topic, directory, output_directory, **kwargs):
        seen["generation"] = (topic, directory, output_directory, kwargs)
        return generated

    monkeypatch.setattr(
        "leo_video_pipeline.schema.metadata_schema.generate_metadata_files",
        generate,
    )
    class CreatorContext:
        def __enter__(self):
            return SimpleNamespace()

        def __exit__(self, *_args):
            return None

    result = VideoJobResult(
        job_id="vid-generated",
        video="artifact/video.mp4",
        voiceover="artifact/voice.mp3",
        segments=1,
        duration=1.0,
        av_delta_seconds=0.0,
    )
    def execute(_creator, args, _settings, *, output):
        assert output == tmp_path / "video.mp4"
        seen["request_config"] = args.request_config
        return "vid-generated", result

    monkeypatch.setattr(
        VideoCreator,
        "open",
        staticmethod(lambda **_kwargs: CreatorContext()),
    )
    monkeypatch.setattr(
        "leo_video_pipeline.cli.CliApplication._execute",
        staticmethod(execute),
    )
    monkeypatch.setattr(
        "leo_video_pipeline.cli.validate_delivery_paths",
        lambda _args: (tmp_path / "video.mp4", tmp_path / "voice.mp3"),
    )

    payload = CliApplication().run([
        "--generate-metadata",
        "What is AI",
        "--language",
        "vi",
        "--input-dir",
        str(input_dir),
        "--output-dir",
        str(tmp_path / "output7"),
        "--author",
        "Custom Author",
        "--provider",
        "openai",
        "--sqlite-path",
        ".state/jobs.sqlite3",
        "--music",
        "theme.mp3",
    ])

    assert seen["generation"][0] == "What is AI"
    assert seen["generation"][2] == tmp_path / "output7"
    assert seen["generation"][3]["settings"].ai_provider == "openai"
    overrides = seen["generation"][3]["overrides"]
    assert overrides["author"] == "Custom Author"
    assert Path(overrides["output"]).is_absolute()
    assert Path(overrides["sqlite_path"]).is_absolute()
    assert Path(overrides["background_music"]).is_absolute()
    assert seen["request_config"].source_metadata.final_title == "AI explained"
    assert seen["request_config"].topic == "What is AI"
    assert payload["job_id"] == "vid-generated"


def test_cli_generates_metadata_from_url_with_matching_options(monkeypatch, tmp_path):
    from leo_video_pipeline.cli import CliApplication, VideoCreator
    from leo_video_pipeline.core_api import VideoJobResult
    from leo_video_pipeline.schema.metadata_schema import GeneratedMetadataFiles

    input_dir = tmp_path / "input8"
    output_dir = tmp_path / "output8"
    input_dir.mkdir()
    source_path = input_dir / "source-metadata.json"
    source_path.write_text(json.dumps({
        "author": "Bethinking",
        "website": "https://www.bethinking.org/human-life/sapiens-review",
        "final_title": "Sapiens review",
        "call_to_action": "Learn more",
        "input_dir": ".",
        "topic": "Sapiens review",
        "language": "vi",
        "content_type": "book_summary",
        "total_generated_images": 3,
    }))
    generated = GeneratedMetadataFiles(
        input_dir / "video-metadata.md",
        source_path,
        SimpleNamespace(),
    )
    seen = {}

    monkeypatch.setattr(
        "leo_video_pipeline.schema.metadata_schema.generate_metadata_from_url",
        lambda url, directory, destination, **kwargs: (
            seen.update(
                url=url,
                input_dir=directory,
                output_dir=destination,
                kwargs=kwargs,
            )
            or generated
        ),
    )

    class CreatorContext:
        def __enter__(self):
            return SimpleNamespace()

        def __exit__(self, *_args):
            return None

    result = VideoJobResult(
        job_id="vid-url",
        video="artifact/video.mp4",
        voiceover="artifact/voice.mp3",
        segments=1,
        duration=1.0,
        av_delta_seconds=0.0,
    )

    monkeypatch.setattr(
        VideoCreator,
        "open",
        staticmethod(lambda **_kwargs: CreatorContext()),
    )
    monkeypatch.setattr(
        "leo_video_pipeline.cli.CliApplication._execute",
        staticmethod(lambda *_args, **_kwargs: ("vid-url", result)),
    )

    payload = CliApplication().run([
        "--generate-metadata-from-url",
        "https://www.bethinking.org/human-life/sapiens-review",
        "--language",
        "vi",
        "--input-dir",
        str(input_dir),
        "--output-dir",
        str(output_dir),
        "--content-type",
        "book_summary",
        "--total-generated-images",
        "3",
    ])

    assert seen["url"].endswith("/sapiens-review")
    assert seen["input_dir"] == input_dir
    assert seen["output_dir"] == output_dir
    assert seen["kwargs"]["language"] == "vi"
    assert seen["kwargs"]["overrides"]["content_type"] == "book_summary"
    assert seen["kwargs"]["overrides"]["total_generated_images"] == 3
    assert Path(seen["kwargs"]["overrides"]["output"]) == output_dir / "video.mp4"
    assert payload["job_id"] == "vid-url"


def test_cli_source_url_alias_generates_metadata_from_url(monkeypatch, tmp_path):
    from leo_video_pipeline.cli import CliApplication, VideoCreator
    from leo_video_pipeline.core_api import VideoJobResult
    from leo_video_pipeline.schema.metadata_schema import GeneratedMetadataFiles

    input_dir = tmp_path / "input-source-url"
    output_dir = tmp_path / "output-source-url"
    input_dir.mkdir()
    source_path = input_dir / "source-metadata.json"
    source_path.write_text(json.dumps({
        "author": "Big Data Vietnam",
        "website": "https://www.bigdatavietnam.org",
        "source_url": "https://www.bigdatavietnam.org/article",
        "final_title": "Vietnam AI",
        "call_to_action": "Learn more",
        "input_dir": ".",
        "topic": "AI interview",
        "language": "vi",
    }))
    generated = GeneratedMetadataFiles(
        input_dir / "video-metadata.md",
        source_path,
        SimpleNamespace(),
    )
    seen = {}

    monkeypatch.setattr(
        "leo_video_pipeline.schema.metadata_schema.generate_metadata_from_url",
        lambda url, directory, destination, **kwargs: (
            seen.update(url=url, input_dir=directory, output_dir=destination)
            or generated
        ),
    )

    class CreatorContext:
        def __enter__(self):
            return SimpleNamespace()

        def __exit__(self, *_args):
            return None

    result = VideoJobResult(
        job_id="vid-source-url",
        video="artifact/video.mp4",
        voiceover="artifact/voice.mp3",
        segments=1,
        duration=1.0,
        av_delta_seconds=0.0,
    )
    monkeypatch.setattr(
        VideoCreator,
        "open",
        staticmethod(lambda **_kwargs: CreatorContext()),
    )
    monkeypatch.setattr(
        "leo_video_pipeline.cli.CliApplication._execute",
        staticmethod(lambda *_args, **_kwargs: ("vid-source-url", result)),
    )

    payload = CliApplication().run([
        "--source-url",
        "https://www.bigdatavietnam.org/article",
        "--language",
        "vi",
        "--input-dir",
        str(input_dir),
        "--output-dir",
        str(output_dir),
    ])

    assert seen["url"] == "https://www.bigdatavietnam.org/article"
    assert seen["input_dir"] == input_dir
    assert seen["output_dir"] == output_dir
    assert payload["job_id"] == "vid-source-url"


@pytest.mark.parametrize(
    ("argv", "message"),
    [
        (["--generate-metadata", "Topic"], "--input-dir is required"),
        (
            ["--generate-metadata", "Topic", "--input-dir", "."],
            "--language is required",
        ),
        (
            ["--generate-metadata", "Topic", "--input-dir", ".", "--language", "vi"],
            "--output-dir is required",
        ),
        (
            [
                "--generate-metadata", "Topic", "--topic", "Duplicate",
                "--input-dir", ".", "--language", "vi", "--output-dir", "out",
            ],
            "instead of --topic",
        ),
        (
            [
                "--generate-metadata", "Topic", "--source-metadata", "source.json",
                "--input-dir", ".", "--language", "vi", "--output-dir", "out",
            ],
            "cannot be combined with --source-metadata",
        ),
        (
            [
                "--generate-metadata", "Topic", "--input-dir", ".", "--language", "vi",
                "--output-dir", "out", "--output", "video.mp4",
            ],
            "--output cannot be combined",
        ),
        (
            ["--generate-metadata-from-url", "https://example.com"],
            "--input-dir is required",
        ),
        (
            [
                "--generate-metadata-from-url", "https://example.com",
                "--topic", "Duplicate",
                "--input-dir", ".", "--language", "vi", "--output-dir", "out",
            ],
            "instead of --topic",
        ),
    ],
)
def test_cli_rejects_incomplete_generate_metadata_requests(argv, message, capsys):
    with pytest.raises(SystemExit):
        CliApplication().run(argv)

    assert message in capsys.readouterr().err


@pytest.mark.parametrize("count", ["0", "-1", "two"])
def test_cli_rejects_invalid_total_generated_images(tmp_path, count):
    with pytest.raises(SystemExit):
        build_parser().parse_args([
            "--input-dir", str(tmp_path),
            "--topic", "A visual series",
            "--total-generated-images", count,
        ])


def test_cli_can_disable_summary_section(tmp_path):
    (tmp_path / "a.png").write_bytes(b"png")
    args = build_parser().parse_args([
        "--input-dir", str(tmp_path),
        "--topic", "No summary",
        "--no-summary",
    ])

    fields = read_inputs(args)

    assert fields["summary_enabled"] is False


@pytest.mark.parametrize("flag", ["--force", "--overwrite", "-f"])
def test_cli_force_flags_create_fresh_revision(tmp_path, flag):
    (tmp_path / "a.png").write_bytes(b"png")
    args = build_parser().parse_args([
        "--input-dir", str(tmp_path),
        "--topic", "Fresh render",
        flag,
    ])
    fields = read_inputs(args)
    assert args.overwrite is True
    assert fields["revision"].startswith("overwrite-")


def test_cli_reads_complete_request_from_source_metadata(tmp_path):
    photos = tmp_path / "photos"
    photos.mkdir()
    (photos / "a.png").write_bytes(b"png")
    music = tmp_path / "theme.mp3"
    music.write_bytes(b"music")
    config = tmp_path / "project.json"
    config.write_text(json.dumps({
        "author": "Trieu",
        "email": "trieu@example.com",
        "website": "https://example.com",
        "final_title": "Flight",
        "call_to_action": "Learn more",
        "background_music": "theme.mp3",
        "input_dir": "photos",
        "topic": "The history of flight",
        "keywords": ["aviation", "engineering"],
        "source_notes": "Milestones",
        "output": "output/flight.mp4",
        "content_type": "learning",
        "language": "en",
        "voice": "Kore",
    }))
    args = build_parser().parse_args(["--source-metadata", str(config)])

    fields = read_inputs(args)

    assert fields["topic"] == "The history of flight"
    assert fields["keywords"] == ("aviation", "engineering")
    assert fields["music"] == ("theme.mp3", b"music")
    assert fields["source_metadata"].author == "Trieu"
    assert fields["source_metadata"].final_title == "Flight"


def test_explicit_cli_values_override_source_metadata(tmp_path):
    photos = tmp_path / "photos"
    photos.mkdir()
    (photos / "a.png").write_bytes(b"png")
    (tmp_path / "config.mp3").write_bytes(b"config")
    override_music = tmp_path / "override.mp3"
    override_music.write_bytes(b"override")
    config = tmp_path / "project.json"
    config.write_text(json.dumps({
        "author": "Config",
        "email": "config@example.com",
        "website": "https://config.example",
        "source_url": "https://config.example/original",
        "final_title": "Config title",
        "call_to_action": "Config action",
        "background_music": "config.mp3",
        "input_dir": "photos",
        "topic": "Config topic",
        "language": "en",
    }))
    args = build_parser().parse_args([
        "--source-metadata", str(config),
        "--author", "CLI",
        "--topic", "CLI topic",
        "--language", "vi",
        "--music", str(override_music),
        "--source-url", "https://cli.example/source",
    ])

    fields = read_inputs(args)

    assert fields["topic"] == "CLI topic"
    assert fields["language"] == "vi"
    assert fields["music"] == ("override.mp3", b"override")
    assert fields["source_metadata"].author == "CLI"
    assert fields["source_metadata"].source_url == "https://cli.example/source"
    assert fields["source_metadata"].background_music == str(override_music.resolve())


def test_relative_cli_path_uses_working_directory(monkeypatch, tmp_path):
    photos = tmp_path / "photos"
    photos.mkdir()
    (photos / "a.png").write_bytes(b"png")
    config = tmp_path / "project.json"
    config.write_text(json.dumps({
        "author": "Trieu",
        "email": "trieu@example.com",
        "website": "https://example.com",
        "final_title": "Flight",
        "call_to_action": "Learn more",
        "input_dir": "other",
        "topic": "Config topic",
    }))
    monkeypatch.chdir(tmp_path)
    args = build_parser().parse_args([
        "--source-metadata", str(config),
        "--input-dir", "photos",
    ])

    fields = read_inputs(args)

    assert [name for name, _ in fields["images"]] == ["a.png"]


def test_resolve_request_is_idempotent(tmp_path):
    (tmp_path / "a.png").write_bytes(b"png")
    args = build_parser().parse_args([
        "--input-dir",
        str(tmp_path),
        "--topic",
        "Topic",
    ])

    resolved = resolve_request(args)

    assert resolve_request(resolved) is resolved


@pytest.mark.parametrize(
    "update,message",
    [
        ({"input_dir": None}, "input_dir is required"),
        ({"topic": None}, "topic is required"),
    ],
)
def test_request_from_pipeline_requires_creation_inputs(update, message):
    request = PipelineRequest.resolve(cli_overrides={"topic": "Topic"})
    invalid = request.model_copy(update=update)

    with pytest.raises(ValueError, match=message):
        request_from_pipeline(invalid)


def test_cli_can_repair_invalid_metadata_before_validation(tmp_path):
    photos = tmp_path / "photos"
    photos.mkdir()
    (photos / "a.png").write_bytes(b"png")
    config = tmp_path / "project.json"
    config.write_text(json.dumps({
        "author": "Config",
        "email": "not-an-email",
        "website": "https://example.com",
        "final_title": "Flight",
        "call_to_action": "Learn more",
        "input_dir": "photos",
        "topic": "Flight",
    }))
    args = build_parser().parse_args([
        "--source-metadata", str(config),
        "--email", "trieu@example.com",
    ])

    fields = read_inputs(args)

    assert fields["source_metadata"].email == "trieu@example.com"


@pytest.mark.parametrize("contact_fields", [{}, {"email": None, "website": ""}])
def test_cli_omits_optional_contact_fields(tmp_path, contact_fields):
    photos = tmp_path / "photos"
    photos.mkdir()
    (photos / "a.png").write_bytes(b"png")
    config = tmp_path / "project.json"
    config.write_text(json.dumps({
        "author": "Trieu",
        **contact_fields,
        "final_title": "Flight",
        "call_to_action": "Learn more",
        "input_dir": "photos",
        "topic": "Flight",
    }))
    args = build_parser().parse_args(["--source-metadata", str(config)])

    fields = read_inputs(args)

    assert fields["source_metadata"].email is None
    assert fields["source_metadata"].website is None


def test_source_metadata_rejects_duplicate_keys(tmp_path):
    config = tmp_path / "duplicate.json"
    config.write_text(
        '{"author":"A","author":"B","email":"a@example.com","website":"https://example.com",'
        '"final_title":"Title","call_to_action":"Go"}'
    )
    args = build_parser().parse_args(["--source-metadata", str(config)])

    with pytest.raises(ValueError, match="Duplicate JSON key: author"):
        read_inputs(args)


def test_source_metadata_rejects_non_boolean_overwrite(tmp_path):
    photos = tmp_path / "photos"
    photos.mkdir()
    (photos / "a.png").write_bytes(b"png")
    config = tmp_path / "project.json"
    config.write_text(json.dumps({
        "author": "Trieu",
        "email": "trieu@example.com",
        "website": "https://example.com",
        "final_title": "Flight",
        "call_to_action": "Learn more",
        "input_dir": "photos",
        "topic": "Flight",
        "overwrite": "false",
    }))

    args = build_parser().parse_args(["--source-metadata", str(config)])
    with pytest.raises(Exception, match="overwrite"):
        read_inputs(args)


def test_project_source_metadata_defaults_to_sqlite():
    metadata = SourceMetadata.load()
    request = PipelineRequest.resolve()
    project_root = Path(__file__).resolve().parents[1]

    assert metadata.author == "Trieu"
    assert request.storage_backend == "sqlite"
    assert request.input_dir == (project_root / "sample/input1").resolve()
    assert request.output == (project_root / "sample/output1/video_future_of_work_2027.mp4").resolve()
    assert request.background_music == str((project_root / "sounds/bensound-sunray.mp3").resolve())
    assert request.sqlite_path == str((project_root / ".video_store/state.sqlite3").resolve())


def test_source_metadata_resolves_music_relative_to_its_file(tmp_path):
    sounds = tmp_path / "sounds"
    sounds.mkdir()
    music = sounds / "theme.mp3"
    music.write_bytes(b"music")
    config_dir = tmp_path / "sample" / "input"
    config_dir.mkdir(parents=True)
    config = config_dir / "source-metadata.json"
    config.write_text(json.dumps({
        "author": "Author",
        "email": "author@example.com",
        "website": "https://example.com",
        "final_title": "Final",
        "call_to_action": "Continue",
        "background_music": "../../sounds/theme.mp3",
    }))

    metadata = SourceMetadata.load(config)

    assert metadata.background_music == str(music.resolve())
    assert metadata.background_music_path() == music.resolve()


@pytest.mark.parametrize(
    "metadata_name,input_dir,output_name",
    [
        ("input1", "input1", "video_future_of_work_2027.mp4"),
        ("input2", "input2", "video_human_wealth_equation.mp4"),
    ],
)
def test_nested_sample_source_metadata_resolves_relative_paths(
    metadata_name,
    input_dir,
    output_name,
):
    project_root = Path(__file__).resolve().parents[1]
    metadata = project_root / "sample" / metadata_name / "source-metadata.json"

    request = PipelineRequest.resolve(metadata)

    assert str(request.input_dir) == str((project_root / "sample" / input_dir).resolve())
    assert str(request.output) == str((project_root / "sample" / f"output{metadata_name[-1]}" / output_name).resolve())
    assert str(request.background_music) == str((project_root / "sounds/bensound-sunray.mp3").resolve())
    assert request.provider is None
    assert request.tts_provider is None


@pytest.mark.parametrize("metadata_name", ["input1", "input2"])
def test_sample_null_provider_uses_environment_default(metadata_name):
    metadata = Path(__file__).resolve().parents[1] / "sample" / metadata_name / "source-metadata.json"
    args = resolve_request(build_parser().parse_args(["--source-metadata", str(metadata)]))
    settings = apply_overrides(Settings(ai_provider="google"), args)

    assert args.provider is None
    assert settings.ai_provider == "google"


@pytest.mark.parametrize("metadata_name", ["input1", "input2"])
def test_cli_provider_overrides_sample_default(metadata_name):
    metadata = Path(__file__).resolve().parents[1] / "sample" / metadata_name / "source-metadata.json"
    args = resolve_request(build_parser().parse_args([
        "--source-metadata", str(metadata),
        "--provider", "openai",
        "--tts-provider", "openrouter",
    ]))

    assert args.provider == "openai"
    assert args.tts_provider == "openrouter"
    request = request_from_pipeline(args.request_config)
    fields = request.submission_fields()
    assert fields["ai_provider"] == "openai"
    assert fields["tts_provider"] == "openrouter"


def test_cli_storage_flags_override_source_metadata(tmp_path):
    config = tmp_path / "project.json"
    config.write_text(json.dumps({
        "author": "Trieu",
        "email": "trieu@example.com",
        "website": "https://example.com",
        "final_title": "Flight",
        "call_to_action": "Learn more",
        "input_dir": str(tmp_path),
        "topic": "Flight",
        "storage_backend": "sqlite",
        "sqlite_path": "state.sqlite3",
        "database_url": None,
    }))
    args = build_parser().parse_args([
        "--source-metadata", str(config),
        "--storage-backend", "postgres",
        "--database-url", "postgresql://localhost/agent_video",
    ])

    fields = read_inputs(args)

    assert fields["request_config"].storage_backend == "postgres"
    assert fields["request_config"].database_url == "postgresql://localhost/agent_video"


def test_delivery_rejects_narration_basename(tmp_path):
    args = build_parser().parse_args([
        "--input-dir", str(tmp_path),
        "--topic", "T",
        "--output", str(tmp_path / "narration_full.mp3"),
    ])
    args = resolve_request(args)
    with pytest.raises(ValueError, match="narration_full.mp3"):
        validate_delivery_paths(args)


def test_delivery_rejects_input_directory(tmp_path):
    input_dir = tmp_path / "photos"
    input_dir.mkdir()
    (input_dir / "a.png").write_bytes(b"png")
    args = build_parser().parse_args([
        "--input-dir", str(input_dir),
        "--topic", "T",
        "--output", str(input_dir / "result.mp4"),
    ])
    args = resolve_request(args)
    with pytest.raises(ValueError, match="input directory"):
        validate_delivery_paths(args)


def test_delivery_rejects_package_module_entry_point():
    project_root = Path(__file__).resolve().parents[1]
    args = build_parser().parse_args([
        "--input-dir", str(project_root),
        "--topic", "T",
        "--output", str(project_root / "leo_video_creator/__main__.py"),
    ])
    args = resolve_request(args)
    with pytest.raises(ValueError, match="protected"):
        validate_delivery_paths(args)


def test_delivery_rejects_directory_targets(tmp_path):
    input_dir = tmp_path / "photos"
    input_dir.mkdir()
    (input_dir / "a.png").write_bytes(b"png")
    output = tmp_path / "output"
    output.mkdir()
    args = resolve_request(build_parser().parse_args([
        "--input-dir",
        str(input_dir),
        "--topic",
        "T",
        "--output",
        str(output),
    ]))

    with pytest.raises(ValueError, match="directory"):
        validate_delivery_paths(args)


def test_delivery_creates_parent_directories_and_protects_metadata(tmp_path):
    input_dir = tmp_path / "photos"
    input_dir.mkdir()
    (input_dir / "a.png").write_bytes(b"png")
    metadata = tmp_path / "metadata.json"
    metadata.write_text("{}")
    output = tmp_path / "nested" / "video.mp4"
    args = resolve_request(build_parser().parse_args([
        "--source-metadata",
        str(metadata),
        "--input-dir",
        str(input_dir),
        "--topic",
        "T",
        "--output",
        str(output),
    ]))

    actual_video, actual_voiceover = validate_delivery_paths(args)

    assert actual_video.parent.is_dir()
    assert actual_voiceover.parent.is_dir()
    assert actual_voiceover.name == "narration_full.mp3"

    overwrite_metadata = args
    overwrite_metadata.output = metadata
    with pytest.raises(ValueError, match="protected"):
        validate_delivery_paths(overwrite_metadata)


def test_cli_passes_runtime_configuration_without_mutating_environment(
    monkeypatch,
    tmp_path,
):
    from leo_video_pipeline.cli import VideoCreator
    from leo_video_pipeline.core_api import VideoJobResult

    monkeypatch.setenv("STORAGE_BACKEND", "memory")
    monkeypatch.setenv("DATABASE_URL", "postgresql://stale")
    opened = {}
    result = VideoJobResult(
        job_id="vid-test",
        video="artifact/video.mp4",
        voiceover="artifact/voice.mp3",
        segments=1,
        duration=1.0,
        av_delta_seconds=0.0,
    )

    class CreatorContext:
        def __enter__(self):
            return SimpleNamespace(deliver=lambda *_args: result)

        def __exit__(self, *_args):
            return None

    monkeypatch.setattr(
        VideoCreator,
        "open",
        staticmethod(lambda **kwargs: opened.update(kwargs) or CreatorContext()),
    )

    CliApplication().run([
        "--job-id",
        "vid-test",
        "--output",
        str(tmp_path / "video.mp4"),
        "--storage-backend",
        "postgres",
        "--database-url",
        "postgresql://localhost/video",
    ])

    assert opened["storage_backend"] == "postgres"
    assert opened["database_url"] == "postgresql://localhost/video"
    assert os.environ["STORAGE_BACKEND"] == "memory"
    assert os.environ["DATABASE_URL"] == "postgresql://stale"


def test_cli_rejects_output_dir_outside_generation_mode(capsys):
    with pytest.raises(SystemExit):
        CliApplication().run(["--output-dir", "output"])

    assert "--output-dir can only be used with --generate-metadata" in capsys.readouterr().err


def test_cli_new_job_path_submits_and_executes(monkeypatch, tmp_path):
    from leo_video_pipeline.core_api import VideoJobResult

    input_dir = tmp_path / "photos"
    input_dir.mkdir()
    (input_dir / "a.png").write_bytes(b"png")
    result = VideoJobResult(
        job_id="vid-new",
        video="artifact/video.mp4",
        voiceover="artifact/voice.mp3",
        segments=1,
        duration=1.0,
        av_delta_seconds=0.0,
    )
    requests = []
    creator = SimpleNamespace(
        run=lambda request: requests.append(request) or result,
    )
    seen = []
    args = resolve_request(build_parser().parse_args([
        "--input-dir",
        str(input_dir),
        "--topic",
        "Topic",
        "--overwrite",
    ]))

    monkeypatch.setattr(
        "leo_video_pipeline.cli.logging.info",
        lambda message, *values: seen.append((message, values)),
    )

    job_id, completed = CliApplication._execute(creator, args)

    assert (job_id, completed) == ("vid-new", result)
    assert requests and requests[0].topic == "Topic"
    assert any(message == "Overwrite requested: created a fresh job revision" for message, _ in seen)


def test_cli_new_job_path_uses_public_run_operation(tmp_path):
    from leo_video_pipeline.core_api import VideoJobResult

    input_dir = tmp_path / "photos"
    input_dir.mkdir()
    (input_dir / "a.png").write_bytes(b"png")
    result = VideoJobResult(
        job_id="vid-existing",
        video="artifact/video.mp4",
        voiceover="artifact/voice.mp3",
        segments=1,
        duration=1.0,
        av_delta_seconds=0.0,
    )
    calls = []
    creator = SimpleNamespace(
        run=lambda request, **kwargs: calls.append((request, kwargs)) or result,
    )
    args = resolve_request(build_parser().parse_args([
        "--input-dir",
        str(input_dir),
        "--topic",
        "Topic",
    ]))
    output = tmp_path / "video.mp4"

    job_id, completed = CliApplication._execute(creator, args, output=output)

    assert (job_id, completed) == ("vid-existing", result)
    assert calls[0][0].topic == "Topic"
    assert calls[0][1] == {"output": output}


def test_main_loads_environment_and_prints_json(monkeypatch, capsys):
    from leo_video_pipeline import cli

    monkeypatch.setattr(cli, "load_dotenv", lambda: None)
    monkeypatch.setattr(cli.CliApplication, "run", lambda self, argv: {"job_id": argv[0]})

    cli.main(["vid-test"])

    assert json.loads(capsys.readouterr().out) == {"job_id": "vid-test"}


def test_atomic_deliver_replaces_output(tmp_path):
    store = LocalArtifactStore(tmp_path / "store")
    store.put_bytes("video.mp4", b"video")
    target = tmp_path / "output" / "result.mp4"

    atomic_deliver(store, "video.mp4", target)

    assert target.read_bytes() == b"video"


def test_cli_provider_override(tmp_path):
    args = build_parser().parse_args(["--input-dir", str(tmp_path), "--topic", "T", "--provider", "openrouter"])
    settings = apply_overrides(Settings(), args)
    assert settings.ai_provider == "openrouter"
    with pytest.raises(RuntimeError, match="OPENROUTER_API_KEY"):
        create_llm(settings)


def test_factory_can_mix_providers_and_hides_the_key():
    settings = Settings(ai_provider="google", tts_provider="openrouter", openrouter_api_key="sk-secret")
    assert create_tts(settings).name == "openrouter"
    assert "sk-secret" not in repr(settings)
    with pytest.raises(ValueError, match="Unknown AI provider"):
        create_llm(Settings(ai_provider="nope"))


@pytest.mark.parametrize("provider", ["openai", "anthropic"])
def test_cli_accepts_direct_ai_providers(tmp_path, provider):
    args = build_parser().parse_args([
        "--input-dir", str(tmp_path), "--topic", "T", "--provider", provider
    ])

    assert apply_overrides(Settings(), args).ai_provider == provider
