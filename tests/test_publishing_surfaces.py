import hashlib
from contextlib import contextmanager
from types import SimpleNamespace

import leo_video_creator
import leo_video_pipeline
from leo_video_pipeline.cli import CliApplication
from leo_video_pipeline.publishing.models import (
    PublishingConfig,
    VideoToSocialInput,
)
from storage.base import JobRecord


def publishing_config():
    return {
        "schema_version": "1.0",
        "job_id": "video-job",
        "publishing_revision": 1,
        "require_approval": True,
        "platforms": [
            {
                "platform": "youtube",
                "mode": "upload",
                "credentials_ref": "YOUTUBE_PRIMARY",
                "title": "A title",
                "description": "A description.",
                "privacy": "private",
                "self_declared_made_for_kids": False,
                "contains_synthetic_media": True,
                "paid_product_placement": False,
            }
        ],
    }


def video_manifest():
    digest = hashlib.sha256(b"video").hexdigest()
    return {
        "generation_job_id": "video-job",
        "artifact_key": "jobs/video-job/video.mp4",
        "sha256": digest,
        "size_bytes": 5,
        "duration_seconds": 45,
        "mime_type": "video/mp4",
        "width": 1080,
        "height": 1920,
        "fps": 30,
        "video_codec": "h264",
        "audio_codec": "aac",
    }


class Payload:
    def __init__(self, value):
        self.value = value

    def model_dump(self, **_kwargs):
        return self.value


def context_with(value):
    @contextmanager
    def opened():
        yield value

    return opened()


def test_root_packages_export_publishing_composition_surface():
    assert leo_video_pipeline.PublishingManager is leo_video_creator.PublishingManager
    assert leo_video_pipeline.open_publisher is leo_video_creator.open_publisher
    assert leo_video_pipeline.PublishingConfig is leo_video_creator.PublishingConfig
    assert (
        leo_video_pipeline.VideoToSocialInput
        is leo_video_creator.VideoToSocialInput
    )


def test_open_publisher_supports_memory_and_separate_sqlite_checkpointer(tmp_path):
    from storage import InMemoryPublishStore, SqlitePublishStore

    with leo_video_pipeline.open_publisher(
        storage_backend="memory",
        artifact_dir=tmp_path / "memory-artifacts",
    ) as publisher:
        assert isinstance(publisher.store, InMemoryPublishStore)

    checkpoint_path = tmp_path / "publishing-checkpoints.sqlite3"
    with leo_video_pipeline.open_publisher(
        storage_backend="sqlite",
        sqlite_path=tmp_path / "publishing.sqlite3",
        checkpoint_path=checkpoint_path,
        artifact_dir=tmp_path / "sqlite-artifacts",
    ) as publisher:
        assert isinstance(publisher.store, SqlitePublishStore)
        assert checkpoint_path.exists()


def test_open_publisher_composes_postgres_store_and_checkpointer(monkeypatch):
    seen = {}

    class Store:
        def __init__(self, url):
            seen["store_url"] = url

        def setup(self):
            seen["setup"] = True

    @contextmanager
    def checkpointer(url):
        seen["checkpoint_url"] = url
        yield object()

    monkeypatch.setattr(
        "storage.publishing_postgres.PostgresPublishStore",
        Store,
    )
    monkeypatch.setattr("storage.postgres.postgres_checkpointer", checkpointer)

    with leo_video_pipeline.open_publisher(
        storage_backend="postgres",
        database_url="postgresql://localhost/publishing",
    ) as publisher:
        assert isinstance(publisher.store, Store)
        assert seen["setup"] is True
    assert seen["store_url"] == "postgresql://localhost/publishing"
    assert seen["checkpoint_url"] == "postgresql://localhost/publishing"


def test_publish_plan_accepts_explicit_video_manifest(monkeypatch, tmp_path):
    config_path = tmp_path / "publishing.json"
    manifest_path = tmp_path / "video.json"
    config_path.write_text(PublishingConfig.model_validate(publishing_config()).model_dump_json())
    manifest_path.write_text(
        VideoToSocialInput.model_validate(video_manifest()).model_dump_json()
    )
    seen = {}

    class Manager:
        def plan(self, config, video):
            seen["config"] = config
            seen["video"] = video
            return Payload({"action": "planned"})

    monkeypatch.setattr(
        "leo_video_pipeline.cli.open_publisher",
        lambda **kwargs: context_with(Manager()),
    )

    payload = CliApplication().run([
        "publish",
        "plan",
        "--config",
        str(config_path),
        "--video",
        str(manifest_path),
        "--storage-backend",
        "memory",
    ])

    assert payload == {"action": "planned"}
    assert seen["config"].job_id == "video-job"
    assert seen["video"].artifact_key == "jobs/video-job/video.mp4"


def test_publish_plan_adapts_only_persisted_succeeded_job(monkeypatch, tmp_path):
    config_path = tmp_path / "publishing.json"
    config_path.write_text(PublishingConfig.model_validate(publishing_config()).model_dump_json())
    record = JobRecord(
        job_id="video-job",
        spec={},
        status="succeeded",
        result={
            "video": "jobs/video-job/video.mp4",
            "voiceover": "jobs/video-job/audio.mp3",
            "segments": 1,
            "duration": 45,
            "av_delta_seconds": 0,
        },
    )
    service = SimpleNamespace(
        jobs=SimpleNamespace(get=lambda job_id: record),
        store=object(),
    )
    seen = {}

    class Adapter:
        def __init__(self, store, **kwargs):
            seen["store"] = store
            seen["adapter_options"] = kwargs

        def from_video_result(self, result, *, job_record):
            seen["result"] = result
            seen["record"] = job_record
            return VideoToSocialInput.model_validate(video_manifest())

    class Manager:
        def plan(self, config, video):
            seen["config"] = config
            seen["video"] = video
            return Payload({"action": "planned-job"})

    monkeypatch.setattr("leo_video_pipeline.cli.VideoToSocialInputAdapter", Adapter)
    monkeypatch.setattr(
        "leo_video_pipeline.cli.open_service",
        lambda *_args, **_kwargs: context_with(service),
    )
    monkeypatch.setattr(
        "leo_video_pipeline.cli.open_publisher",
        lambda **kwargs: context_with(Manager()),
    )

    payload = CliApplication().run([
        "publish",
        "plan",
        "--config",
        str(config_path),
        "--job-id",
        "video-job",
    ])

    assert payload == {"action": "planned-job"}
    assert seen["result"].job_id == "video-job"
    assert seen["record"] is record
    assert seen["store"] is service.store


def test_publish_approve_supplies_explicit_account_identity(monkeypatch):
    seen = {}

    class Manager:
        def approve(self, record_id, account_snapshot, **kwargs):
            seen["record_id"] = record_id
            seen["snapshot"] = account_snapshot
            seen["kwargs"] = kwargs
            return Payload({"action": "approved"})

    monkeypatch.setattr(
        "leo_video_pipeline.cli.open_publisher",
        lambda **_kwargs: context_with(Manager()),
    )

    payload = CliApplication().run([
        "publish",
        "approve",
        "publish-123",
        "--channel-id",
        "channel-123",
        "--channel-title",
        "Test Channel",
        "--actor-ref",
        "operator-1",
        "--consent-version",
        "consent-v1",
    ])

    assert payload == {"action": "approved"}
    assert seen["record_id"] == "publish-123"
    assert seen["snapshot"].channel_id == "channel-123"
    assert seen["snapshot"].channel_title == "Test Channel"
    assert seen["kwargs"]["actor_ref"] == "operator-1"
    assert seen["kwargs"]["consent_version"] == "consent-v1"
