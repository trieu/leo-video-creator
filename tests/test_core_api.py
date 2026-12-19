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
        "open_creator",
        "open_service",
    )

    for name in names:
        assert name in leo_video_pipeline.__all__
        assert name in leo_video_creator.__all__
        assert getattr(leo_video_pipeline, name) is getattr(leo_video_creator, name)


def test_video_input_rejects_non_bytes_and_extra_fields():
    with pytest.raises(ValidationError):
        VideoInput.model_validate({"name": "cover.png", "content": "text"})
    with pytest.raises(ValidationError):
        VideoInput.model_validate({
            "name": "cover.png",
            "content": b"png",
            "unexpected": True,
        })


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


def test_from_directory_reports_missing_directory(tmp_path):
    missing = tmp_path / "missing"

    with pytest.raises(FileNotFoundError, match="Input directory"):
        VideoJobRequest.from_directory(missing, topic="test")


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


@pytest.mark.parametrize("job_id", ["", " ", "\t"])
def test_creator_rejects_empty_job_id(env, job_id):
    with pytest.raises(ValueError, match="job_id"):
        VideoCreator(env.service()).execute(job_id)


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
