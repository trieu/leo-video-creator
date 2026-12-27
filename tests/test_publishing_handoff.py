import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import pytest

from leo_video_pipeline.core_api import VideoJobResult
from leo_video_pipeline.publishing import (
    EnvironmentCredentialStore,
    FFprobeMediaProbe,
    InvalidPublishingArtifactError,
    ProbedMedia,
    PublishingCredentialError,
    PublishingCredentials,
    VideoToSocialInput,
    VideoToSocialInputAdapter,
    validate_youtube_shorts_media,
)
from storage.base import JobRecord, LocalArtifactStore


def video_result(**updates):
    values = {
        "job_id": "vid-test",
        "video": "jobs/vid-test/video.mp4",
        "voiceover": "jobs/vid-test/audio/narration.mp3",
        "segments": 1,
        "duration": 45.0,
        "av_delta_seconds": 0.0,
    }
    values.update(updates)
    return VideoJobResult.model_validate(values)


def media(**updates):
    values = {
        "duration_seconds": 45.0,
        "container": "mp4",
        "width": 1080,
        "height": 1920,
        "fps": 30.0,
        "video_codec": "h264",
        "audio_codec": "aac",
    }
    values.update(updates)
    return ProbedMedia(**values)


@dataclass
class FakeProbe:
    result: ProbedMedia
    paths: list[Path]

    def probe(self, path: Path) -> ProbedMedia:
        self.paths.append(path)
        assert path.read_bytes()
        return self.result


def test_handoff_materializes_store_key_only_for_inspection(tmp_path):
    store = LocalArtifactStore(tmp_path / "store")
    content = b"committed-video-bytes"
    result = video_result()
    store.put_bytes(result.video, content)
    probe = FakeProbe(media(), [])
    materialization_root = tmp_path / "publishing"
    adapter = VideoToSocialInputAdapter(
        store,
        probe=probe,
        materialization_root=materialization_root,
    )

    handoff = adapter.from_video_result(
        result,
        job_record=JobRecord(result.job_id, {}, status="succeeded"),
    )

    assert handoff == VideoToSocialInput(
        generation_job_id=result.job_id,
        artifact_key=result.video,
        sha256=hashlib.sha256(content).hexdigest(),
        size_bytes=len(content),
        duration_seconds=45.0,
        mime_type="video/mp4",
        width=1080,
        height=1920,
        fps=30.0,
        video_codec="h264",
        audio_codec="aac",
    )
    assert not probe.paths[0].exists()
    assert not materialization_root.exists()


def test_handoff_uses_approved_delivered_path_without_materializing(tmp_path):
    delivered = tmp_path / "delivered.mp4"
    delivered.write_bytes(b"delivered-video")
    probe = FakeProbe(media(), [])

    handoff = VideoToSocialInput.from_video_result(
        video_result(video=str(delivered)),
        probe=probe,
        approved_delivered_paths=(delivered,),
        materialization_root=tmp_path / "unused",
    )

    assert probe.paths == [delivered.resolve()]
    assert handoff.artifact_key is None
    assert handoff.delivered_path == str(delivered.resolve())
    assert not (tmp_path / "unused").exists()


@pytest.mark.parametrize("status", ["queued", "running", "failed"])
def test_handoff_rejects_non_succeeded_generation(tmp_path, status):
    probe = FakeProbe(media(), [])
    adapter = VideoToSocialInputAdapter(probe=probe)
    result = video_result(video=str(tmp_path / "approved.mp4"))

    with pytest.raises(InvalidPublishingArtifactError, match="succeeded"):
        adapter.from_video_result(
            result,
            job_record=JobRecord(result.job_id, {}, status=status),
        )

    assert probe.paths == []


def test_handoff_rejects_unapproved_delivered_path(tmp_path):
    delivered = tmp_path / "delivered.mp4"
    delivered.write_bytes(b"video")

    with pytest.raises(InvalidPublishingArtifactError, match="not been approved"):
        VideoToSocialInputAdapter().from_video_result(video_result(video=str(delivered)))


def test_shorts_preflight_rejects_landscape_and_accepts_youtube_video_codec():
    with pytest.raises(InvalidPublishingArtifactError, match="square or vertical"):
        validate_youtube_shorts_media(media(width=1920, height=1080), size_bytes=12)

    assert (
        validate_youtube_shorts_media(
            media(video_codec="hevc"),
            size_bytes=12,
        )
        == "video/mp4"
    )


def test_shorts_preflight_rejects_video_longer_than_180_seconds():
    assert (
        validate_youtube_shorts_media(
            media(duration_seconds=180),
            size_bytes=12,
        )
        == "video/mp4"
    )

    with pytest.raises(InvalidPublishingArtifactError, match="cannot exceed 180 seconds"):
        validate_youtube_shorts_media(
            media(duration_seconds=180.01),
            size_bytes=12,
        )


def test_ffprobe_probe_uses_injectable_subprocess():
    calls = []

    def run(command, **kwargs):
        calls.append((command, kwargs))

        class Result:
            returncode = 0
            stdout = json.dumps(
                {
                    "format": {"format_name": "mov,mp4,m4a,3gp,3g2,mj2", "duration": "45.125"},
                    "streams": [
                        {
                            "codec_type": "video",
                            "codec_name": "h264",
                            "width": 1080,
                            "height": 1920,
                            "avg_frame_rate": "30000/1001",
                            "r_frame_rate": "30/1",
                        },
                        {"codec_type": "audio", "codec_name": "aac"},
                    ],
                }
            )

        return Result()

    probe = FFprobeMediaProbe(subprocess_run=run)

    inspected = probe.probe(Path("exact.mp4"))

    assert inspected == media(duration_seconds=45.125, fps=30000 / 1001)
    assert calls[0][0][0] == "ffprobe"
    assert calls[0][0][-1] == "exact.mp4"
    assert calls[0][1]["capture_output"] is True


def test_environment_credential_store_resolves_named_reference_and_redacts_repr():
    store = EnvironmentCredentialStore(
        {
            "PUBLISHING_YOUTUBE_PRIMARY_ACCESS_TOKEN": "access-secret",
            "PUBLISHING_YOUTUBE_PRIMARY_REFRESH_TOKEN": "refresh-secret",
            "PUBLISHING_YOUTUBE_PRIMARY_CLIENT_ID": "client-id",
            "PUBLISHING_YOUTUBE_PRIMARY_CLIENT_SECRET": "client-secret",
            "PUBLISHING_YOUTUBE_PRIMARY_TOKEN_URI": "https://oauth2.googleapis.com/token",
            "PUBLISHING_YOUTUBE_PRIMARY_EXPIRES_AT": "2030-01-02T03:04:05Z",
        },
        prefix="PUBLISHING_",
    )

    credentials = store.resolve("youtube-primary")

    assert credentials == PublishingCredentials(
        access_token="access-secret",
        refresh_token="refresh-secret",
        client_id="client-id",
        client_secret="client-secret",
        token_uri="https://oauth2.googleapis.com/token",
        expires_at=datetime(2030, 1, 2, 3, 4, 5, tzinfo=UTC),
    )
    rendered = repr(credentials)
    assert "access-secret" not in rendered
    assert "refresh-secret" not in rendered
    assert "client-secret" not in rendered
    assert "https://oauth2.googleapis.com/token" in rendered
    assert "access_token='***'" in rendered
    assert store.get("YOUTUBE_PRIMARY") == credentials


def test_environment_credential_store_reports_missing_and_invalid_references_safely():
    with pytest.raises(PublishingCredentialError, match="ACCESS_TOKEN"):
        EnvironmentCredentialStore({}).resolve("YOUTUBE_PRIMARY")

    store = EnvironmentCredentialStore(
        {
            "YOUTUBE_PRIMARY_ACCESS_TOKEN": "secret-value",
            "YOUTUBE_PRIMARY_EXPIRES_AT": "not-a-date",
        }
    )
    with pytest.raises(PublishingCredentialError) as exc_info:
        store.resolve("YOUTUBE_PRIMARY")
    assert "secret-value" not in str(exc_info.value)
