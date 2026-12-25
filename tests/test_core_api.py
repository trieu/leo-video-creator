from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from pydantic import ValidationError

import leo_video_creator
import leo_video_pipeline
from leo_video_pipeline.config import Settings
from leo_video_pipeline.core_api import (
    VideoCreator,
    VideoInput,
    VideoJobRequest,
    VideoJobResult,
    open_creator,
)
from leo_video_pipeline.jobs import JobSpec
from storage import LocalArtifactStore


def test_public_packages_export_the_same_api_surface():
    names = (
        "Settings",
        "SourceMetadata",
        "VideoCreator",
        "VideoInput",
        "VideoJobRequest",
        "VideoJobResult",
        "VideoJobSubmission",
        "VideoService",
        "WebCrawlArtifacts",
        "WebCrawler",
        "WebDocument",
        "WebDocumentWriter",
        "generate_metadata_files",
        "generate_metadata_from_url",
        "open_creator",
        "open_service",
    )

    for name in names:
        assert name in leo_video_pipeline.__all__
        assert name in leo_video_creator.__all__
        assert getattr(leo_video_pipeline, name) is getattr(leo_video_creator, name)
    assert set(leo_video_pipeline.__all__) == set(leo_video_creator.__all__)


def test_video_input_rejects_non_bytes_and_extra_fields():
    with pytest.raises(ValidationError):
        VideoInput.model_validate({"name": "cover.png", "content": "text"})
    with pytest.raises(ValidationError):
        VideoInput.model_validate({
            "name": "cover.png",
            "content": b"png",
            "unexpected": True,
        })
    with pytest.raises(ValidationError):
        VideoInput(name="cover.png", content=b"")


@pytest.mark.parametrize("name", ["", ".", "..", "../cover.png", r"folder\cover.png"])
def test_video_input_rejects_unsafe_names(name):
    with pytest.raises(ValidationError):
        VideoInput(name=name, content=b"png")


@pytest.mark.parametrize(
    "case",
    [
        {"topic": "test", "images": [("cover.png",)]},
        {"topic": "test", "images": [("cover.png", b"png", "extra")]},
        {"topic": "test", "music": ("music.mp3",)},
    ],
)
def test_request_rejects_malformed_file_tuples(case):
    with pytest.raises(ValidationError, match="exactly"):
        VideoJobRequest.model_validate(case)


def test_from_directory_loads_supported_inputs_deterministically(tmp_path):
    (tmp_path / "z.png").write_bytes(b"png-z")
    (tmp_path / "a.jpg").write_bytes(b"jpg-a")
    (tmp_path / "ignored.txt").write_bytes(b"text")
    music = tmp_path / "music.mp3"
    music.write_bytes(b"mp3")

    request = VideoJobRequest.from_directory(
        tmp_path,
        topic="  Directory request  ",
        music_path=music,
        language="vn",
    )

    assert request.topic == "Directory request"
    assert request.language == "vi"
    assert [item.name for item in request.images] == ["a.jpg", "z.png"]
    assert request.music == VideoInput(name="music.mp3", content=b"mp3")


def test_from_directory_allows_no_optional_music(tmp_path):
    (tmp_path / "cover.png").write_bytes(b"png")

    request = VideoJobRequest.from_directory(tmp_path, topic="No music")

    assert request.music is None


def test_from_directory_generates_requested_topic_images_beside_existing_inputs(
    tmp_path,
    monkeypatch,
):
    from PIL import Image

    Image.new("RGB", (8, 8)).save(tmp_path / "cover.png")
    calls = []

    def generated(prompt, settings):
        calls.append((prompt, settings))
        return (
            b"\x89PNG\r\n\x1a\n"
            + b"\x00" * 32
        )

    def save_valid(_data, target):
        Image.new("RGB", (320, 568), "white").save(
            target,
            format="PNG",
        )

    monkeypatch.setattr(
        "leo_video_pipeline.image.generate_topic_image",
        generated,
    )
    monkeypatch.setattr(
        "leo_video_pipeline.image._save_image",
        save_valid,
    )
    settings = Settings()

    request = VideoJobRequest.from_directory(
        tmp_path,
        topic="Agentic city",
        language="en",
        total_generated_images=3,
        generation_settings=settings,
    )

    assert len(calls) == 3
    assert all(seen_settings is settings for _, seen_settings in calls)
    assert [item.name for item in request.images] == [
        "cover.png",
        "generated-topic-1.png",
        "generated-topic-2.png",
        "generated-topic-3.png",
    ]


def test_from_directory_reports_missing_directory(tmp_path):
    missing = tmp_path / "missing"

    with pytest.raises(FileNotFoundError, match="Input directory"):
        VideoJobRequest.from_directory(missing, topic="test")


def test_from_directory_reports_missing_music(tmp_path):
    (tmp_path / "cover.png").write_bytes(b"png")

    with pytest.raises(FileNotFoundError, match="Background music"):
        VideoJobRequest.from_directory(
            tmp_path,
            topic="test",
            music_path=tmp_path / "missing.mp3",
        )


def test_from_script_loads_authored_plans_and_relative_inputs():
    source = Path(__file__).parents[1] / "sample/input9/video-script.md"

    request = VideoJobRequest.from_script(source)

    assert request.summary_enabled is False
    assert request.authored_narration is not None
    assert request.authored_visuals is not None
    assert request.authored_narration.segments[0].narration.startswith("Kiến trúc nào")
    assert [item.name for item in request.images] == ["info-transformer.png"]
    fields = request.submission_fields()
    assert fields["authored_narration"]["segments"][1]["section"] == "Self-Attention"
    assert fields["authored_visuals"]["style"] == "authored_script"
    assert fields["authored_visuals"]["scenes"][0]["image_index"] is None
    assert fields["authored_visuals"]["scenes"][1]["image_index"] == 0
    assert fields["authored_narration"]["segments"][0]["source_image_index"] is None
    assert fields["authored_narration"]["segments"][1]["source_image_index"] == 0


def test_request_rejects_duplicate_image_names():
    with pytest.raises(ValidationError, match="unique"):
        VideoJobRequest(
            topic="test",
            images=[
                ("cover.png", b"first"),
                ("cover.png", b"second"),
            ],
        )


def test_request_accepts_image_free_video():
    request = VideoJobRequest(topic="Image-free request")

    assert request.images == ()
    assert request.submission_fields()["images"] == []


@pytest.mark.parametrize(
    "values,message",
    [
        ({"topic": "   "}, "topic must not be empty"),
        ({"topic": "test", "language": "xx"}, "Unsupported language"),
        ({"topic": "test", "images": "cover.png"}, "tuple"),
        ({"topic": "test", "images": [("cover.txt", b"text")]}, "Unsupported image extensions"),
    ],
)
def test_request_reports_actionable_field_validation(values, message):
    with pytest.raises(ValidationError, match=message):
        VideoJobRequest.model_validate(values)


def test_submission_fields_are_clean_service_arguments():
    request = VideoJobRequest.model_validate({
        "topic": "test",
        "provider": "openai",
        "images": [("cover.png", b"png")],
        "music": ("music.mp3", b"mp3"),
    })

    fields = request.submission_fields()

    assert fields["ai_provider"] == "openai"
    assert "provider" not in fields
    assert fields["images"] == [("cover.png", b"png")]
    assert fields["music"] == ("music.mp3", b"mp3")
    assert fields["source_metadata"] == request.source_metadata


def test_submission_fields_omit_null_provider_overrides():
    request = VideoJobRequest(topic="test", provider=None, tts_provider=None)

    fields = request.submission_fields()

    assert "provider" not in fields
    assert "ai_provider" not in fields
    assert "tts_provider" not in fields


def test_creator_rejects_non_mapping_request(env):
    creator = VideoCreator(env.service())

    with pytest.raises(TypeError, match="mapping"):
        creator.submit(cast(Any, "not-a-request"))


def test_creator_accepts_mapping_request(env):
    creator = VideoCreator(env.service())

    submission = creator.submit({
        "topic": "Mapping request",
        "images": (("cover.png", b"png"),),
    })

    assert submission.created and submission.status == "queued"


def test_creator_submit_accepts_existing_request_instance(env, monkeypatch):
    creator = VideoCreator(env.service())
    request = VideoJobRequest(topic="Validated request")
    submitted = []
    monkeypatch.setattr(
        creator._service,
        "submit",
        lambda **kwargs: submitted.append(kwargs) or (
            SimpleNamespace(job_id="vid-test", status="queued"),
            True,
        ),
    )

    result = creator.submit(request)

    assert result.job_id == "vid-test"
    assert submitted[0]["topic"] == "Validated request"


def test_creator_run_submits_then_executes(env, monkeypatch):
    creator = VideoCreator(env.service())
    submission = SimpleNamespace(job_id="vid-test", created=True, status="queued")
    result = VideoJobResult(
        job_id="vid-test",
        video="video.mp4",
        voiceover="voice.mp3",
        segments=1,
        duration=1.0,
        av_delta_seconds=0.0,
    )
    submitted = []
    executed = []
    monkeypatch.setattr(
        creator,
        "submit",
        lambda request: submitted.append(request) or submission,
    )
    monkeypatch.setattr(
        creator,
        "execute",
        lambda job_id: executed.append(job_id) or result,
    )
    request = VideoJobRequest(topic="Run request")

    completed = creator.run(request)

    assert submitted == [request]
    assert executed == ["vid-test"]
    assert completed is result


def test_creator_run_can_execute_and_deliver_in_one_operation(tmp_path, env, monkeypatch):
    creator = VideoCreator(env.service())
    submission = SimpleNamespace(job_id="vid-test", created=True, status="queued")
    result = VideoJobResult(
        job_id="vid-test",
        video="jobs/vid-test/video.mp4",
        voiceover="jobs/vid-test/audio/narration.mp3",
        segments=1,
        duration=1.0,
        av_delta_seconds=0.0,
    )
    env.store.put_bytes(result.video, b"video")
    env.store.put_bytes(result.voiceover, b"voice")
    monkeypatch.setattr(creator, "submit", lambda _request: submission)
    monkeypatch.setattr(creator, "execute", lambda job_id: result)
    output = tmp_path / "final.mp4"

    completed = creator.run({"topic": "Run and deliver"}, output=output)

    assert completed.video == str(output.resolve())
    assert completed.voiceover == str(output.resolve().with_name("narration_full.mp3"))
    assert output.read_bytes() == b"video"
    assert Path(completed.voiceover).read_bytes() == b"voice"


def test_creator_run_rejects_reserved_output_before_submission(env, monkeypatch):
    creator = VideoCreator(env.service())
    submitted = []
    monkeypatch.setattr(
        creator,
        "submit",
        lambda request: submitted.append(request),
    )

    with pytest.raises(ValueError, match="narration_full.mp3"):
        creator.run({"topic": "No submission"}, output="narration_full.mp3")

    assert submitted == []


@pytest.mark.parametrize("job_id", ["", " ", "\t"])
def test_creator_rejects_empty_job_id(env, job_id):
    with pytest.raises(ValueError, match="job_id"):
        VideoCreator(env.service()).execute(job_id)


@pytest.mark.parametrize("job_id", [None, 1, Path("vid-test")])
def test_creator_rejects_non_string_job_id(env, job_id):
    with pytest.raises(ValueError, match="job_id"):
        VideoCreator(env.service()).execute(cast(Any, job_id))


def test_creator_normalizes_surrounding_job_id_whitespace(env, monkeypatch):
    creator = VideoCreator(env.service())
    result = {
        "video": "jobs/vid-test/video.mp4",
        "voiceover": "jobs/vid-test/audio/narration_full.mp3",
        "segments": 1,
        "duration": 1.0,
        "av_delta_seconds": 0.0,
    }
    seen = []
    monkeypatch.setattr(creator._service, "execute", lambda job_id: seen.append(job_id) or result)

    completed = creator.execute("  vid-test  ")

    assert seen == ["vid-test"]
    assert completed.job_id == "vid-test"


def test_job_result_rejects_contract_drift():
    with pytest.raises(ValidationError):
        VideoJobResult.model_validate({
            "job_id": "vid-test",
            "video": "video.mp4",
            "voiceover": "voice.wav",
            "segments": 1,
            "duration": 1.0,
            "av_delta_seconds": 0.0,
            "future_field": True,
        })


def test_creator_delivers_artifacts_and_returns_resolved_paths(tmp_path, env, monkeypatch):
    creator = VideoCreator(env.service())
    result = VideoJobResult(
        job_id="vid-test",
        video="jobs/vid-test/video.mp4",
        voiceover="jobs/vid-test/audio/narration.mp3",
        segments=1,
        duration=1.0,
        av_delta_seconds=0.0,
    )
    env.store.put_bytes(result.video, b"video")
    env.store.put_bytes(result.voiceover, b"voice")
    monkeypatch.setattr(creator, "execute", lambda _: result)
    output = tmp_path / "output" / "final.mp4"

    delivered = creator.deliver("vid-test", output)

    assert delivered.video == str(output.resolve())
    assert delivered.voiceover == str(output.resolve().with_name("narration_full.mp3"))
    assert output.read_bytes() == b"video"
    assert Path(delivered.voiceover).read_bytes() == b"voice"
    assert delivered.total_tokens == 0
    assert delivered.actual_text_model == ""
    assert delivered.actual_tts_model == ""
    assert delivered.total_cost is None


def test_creator_delivery_rejects_reserved_voiceover_name(env, monkeypatch):
    creator = VideoCreator(env.service())
    execute = SimpleNamespace(called=False)
    monkeypatch.setattr(
        creator,
        "execute",
        lambda job_id: setattr(execute, "called", True),
    )

    with pytest.raises(ValueError, match="narration_full.mp3"):
        creator.deliver("vid-test", "narration_full.mp3")

    assert execute.called is False


@pytest.mark.parametrize("target_name", ["video.mp4", "narration_full.mp3"])
def test_creator_delivery_rejects_directory_targets_before_execution(
    tmp_path,
    env,
    monkeypatch,
    target_name,
):
    creator = VideoCreator(env.service())
    executed = []
    monkeypatch.setattr(
        creator,
        "execute",
        lambda job_id: executed.append(job_id),
    )
    directory = tmp_path / target_name
    directory.mkdir()

    with pytest.raises(ValueError, match="directory|narration_full"):
        creator.deliver("vid-test", directory)

    assert executed == []


def test_service_hydrates_usage_metadata_for_legacy_result(env):
    record, _ = env.submit()
    result = {
        "video": f"jobs/{record.job_id}/video.mp4",
        "voiceover": f"jobs/{record.job_id}/audio/narration_full.mp3",
        "segments": 5,
        "duration": 10.0,
        "av_delta_seconds": 0.0,
    }
    env.store.put_json(f"jobs/{record.job_id}/usage.json", [
        {
            "node": "narration",
            "model": "actual-text-model",
            "total_tokens": 42,
            "cost": 0.01,
        },
    ])

    hydrated = env.service()._with_result_usage(
        JobSpec.model_validate(record.spec),
        result,
    )

    assert hydrated["total_tokens"] == 42
    assert hydrated["actual_text_model"] == "actual-text-model"
    assert hydrated["actual_tts_model"] == env.settings.tts_model
    assert hydrated["total_cost"] == 0.01


def test_open_creator_applies_settings_overrides_before_composition(monkeypatch):
    seen = {}
    settings = Settings(tts_voice="Kore")

    @contextmanager
    def fake_open_service(**kwargs):
        seen.update(kwargs)
        yield SimpleNamespace(settings=kwargs["settings"])

    monkeypatch.setattr("leo_video_pipeline.core_api.open_service", fake_open_service)

    with open_creator(
        settings=settings,
        setting_overrides={"tts_voice": "Puck"},
        storage_backend="memory",
    ) as creator:
        assert creator.service.settings.tts_voice == "Puck"

    assert seen["settings"].tts_voice == "Puck"
    assert seen["storage_backend"] == "memory"
    assert settings.tts_voice == "Kore"


def test_video_creator_open_forwards_scoped_runtime_configuration(monkeypatch):
    settings = Settings(tts_voice="Kore")
    seen = {}

    @contextmanager
    def fake_open_service(**kwargs):
        seen.update(kwargs)
        yield SimpleNamespace(settings=kwargs["settings"])

    monkeypatch.setattr("leo_video_pipeline.core_api.open_service", fake_open_service)

    with VideoCreator.open(
        settings=settings,
        setting_overrides={"tts_voice": "Puck"},
        storage_backend="memory",
        sqlite_path="state.sqlite3",
        database_url="postgresql://localhost/video",
        artifact_dir="artifacts",
    ) as creator:
        assert creator.service.settings.tts_voice == "Puck"

    assert seen["settings"].tts_voice == "Puck"
    assert seen["storage_backend"] == "memory"
    assert seen["sqlite_path"] == "state.sqlite3"
    assert seen["database_url"] == "postgresql://localhost/video"
    assert seen["artifact_dir"] == "artifacts"


def test_atomic_delivery_cleans_temporary_file_on_failure(tmp_path):
    class FailingStore(LocalArtifactStore):
        def get_file(self, key, target):
            del key
            Path(target).write_bytes(b"partial")
            raise OSError("copy failed")

    store = FailingStore(tmp_path / "store")
    output = tmp_path / "video.mp4"

    from leo_video_pipeline.delivery import atomic_deliver

    with pytest.raises(OSError, match="copy failed"):
        atomic_deliver(store, "missing", output)

    assert not output.exists()
    assert not list(tmp_path.glob(".video.mp4.*.tmp"))
