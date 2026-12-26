import hashlib
from dataclasses import dataclass
from datetime import UTC, datetime

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from PIL import Image
from pydantic import ValidationError

from leo_video_pipeline.publishing import (
    AccountSnapshot,
    ApprovalRequiredError,
    PublishError,
    PublishingConfig,
    PublishingCredentials,
    PublishingManager,
    PublishingPlan,
    VideoToSocialInput,
    YouTubePublishConfig,
    YouTubeRetryableError,
    YouTubeUnknownOutcomeError,
    YouTubeUploadState,
    YouTubeVideoStatus,
)
from leo_video_pipeline.publishing.errors import PublishBusyError
from leo_video_pipeline.publishing.media import ProbedMedia
from leo_video_pipeline.publishing.pipeline import VideoToSocialPipeline
from storage import InMemoryPublishStore, LocalArtifactStore


class FakeCredentialStore:
    def __init__(self):
        self.references = []

    def resolve(self, reference):
        self.references.append(reference)
        return PublishingCredentials(access_token="fake-access-token")


@dataclass
class FakeProbe:
    def probe(self, path):
        assert path.is_file()
        return ProbedMedia(
            duration_seconds=45.0,
            container="mp4",
            width=1080,
            height=1920,
            fps=30.0,
            video_codec="h264",
            audio_codec="aac",
        )


class FakeAdapter:
    def __init__(self):
        self.identity_calls = 0
        self.initialize_calls = 0
        self.upload_calls = 0
        self.poll_calls = 0
        self.thumbnail_calls = 0
        self.fail_pollures = 0
        self.fail_uploadures = 0
        self.unknown_initialize = False
        self.active_upload = None

    def get_account_snapshot(self):
        self.identity_calls += 1
        return AccountSnapshot(
            channel_id="channel-123",
            channel_title="Test Channel",
        )

    def initialize_upload(self, config, video_path, *, mime_type):
        self.initialize_calls += 1
        assert video_path.is_file()
        assert mime_type == "video/mp4"
        if self.unknown_initialize:
            raise YouTubeUnknownOutcomeError(
                PublishError(
                    category="unknown_outcome",
                    code="response_lost",
                    message="The response was lost.",
                    retryable=False,
                )
            )
        self.active_upload = YouTubeUploadState(
            session_ref="opaque-session",
            size_bytes=video_path.stat().st_size,
            uploaded_bytes=0,
            chunks_uploaded=0,
            status="initialized",
        )
        return self.active_upload

    def upload_state(self, session_ref):
        assert self.active_upload is not None
        assert self.active_upload.session_ref == session_ref
        return self.active_upload

    def upload(self, session):
        self.upload_calls += 1
        if self.fail_uploadures:
            self.fail_uploadures -= 1
            raise YouTubeRetryableError(
                PublishError(
                    category="network",
                    code="transfer_retry",
                    message="Retry the transfer.",
                    retryable=True,
                )
            )
        self.active_upload = session.model_copy(
            update={
                "uploaded_bytes": session.size_bytes,
                "chunks_uploaded": 1,
                "status": "complete",
                "video_id": "video-123",
            }
        )
        return self.active_upload

    def poll_status(self, video_id):
        self.poll_calls += 1
        assert video_id == "video-123"
        if self.fail_pollures:
            self.fail_pollures -= 1
            raise YouTubeRetryableError(
                PublishError(
                    category="quota",
                    code="quota_exceeded",
                    message="Retry later.",
                    retryable=True,
                )
            )
        return YouTubeVideoStatus(
            video_id=video_id,
            upload_status="processed",
            processing_status="succeeded",
            privacy_status="private",
        )

    def set_thumbnail(
        self,
        video_id,
        thumbnail_path,
        *,
        status=None,
        mime_type=None,
    ):
        self.thumbnail_calls += 1
        assert video_id == "video-123"
        assert thumbnail_path.is_file()
        assert status is not None and status.processing_status == "succeeded"
        assert mime_type in {"image/jpeg", "image/png"}
        return True


class RestartableFakeAdapter(FakeAdapter):
    def __init__(self, *, fail_second_chunk=False):
        super().__init__()
        self.fail_second_chunk = fail_second_chunk
        self.restore_calls = 0
        self._chunk = 0

    def transfer_next_chunk(self, session):
        self._chunk += 1
        assert session.session_ref == "opaque-session"
        if self._chunk == 1:
            self.active_upload = session.model_copy(
                update={
                    "uploaded_bytes": session.size_bytes // 2,
                    "chunks_uploaded": 1,
                    "status": "transferring",
                }
            )
            return self.active_upload
        if self.fail_second_chunk:
            self.fail_second_chunk = False
            raise YouTubeRetryableError(
                PublishError(
                    category="network",
                    code="transfer_retry",
                    message="Retry the transfer.",
                    retryable=True,
                )
            )
        self.active_upload = session.model_copy(
            update={
                "uploaded_bytes": session.size_bytes,
                "chunks_uploaded": session.chunks_uploaded + 1,
                "status": "complete",
                "video_id": "video-123",
            }
        )
        return self.active_upload

    def serialize_upload_session(self, session):
        return YouTubeUploadState.model_validate(session).model_dump_json()

    def restore_upload(self, config, video_path, serialized_session, *, mime_type):
        self.restore_calls += 1
        assert config.credentials_ref == "YOUTUBE_PRIMARY"
        assert video_path.is_file()
        assert mime_type == "video/mp4"
        self.active_upload = YouTubeUploadState.model_validate_json(serialized_session)
        self._chunk = self.active_upload.chunks_uploaded
        return self.active_upload


def publishing_config(*, require_approval=True, thumbnail=None):
    youtube = YouTubePublishConfig(
        platform="youtube",
        mode="upload",
        credentials_ref="YOUTUBE_PRIMARY",
        title="A title",
        description="A description.",
        privacy="private",
        self_declared_made_for_kids=False,
        contains_synthetic_media=True,
        paid_product_placement=False,
        notify_subscribers=False,
        thumbnail=thumbnail,
    )
    return PublishingConfig(
        schema_version="1.0",
        job_id="video-job",
        publishing_revision=1,
        require_approval=require_approval,
        platforms=(youtube,),
    )


@pytest.fixture
def publishing_case(tmp_path):
    artifacts = LocalArtifactStore(tmp_path / "artifacts")
    video_bytes = b"committed-video"
    artifacts.put_bytes("jobs/video-job/video.mp4", video_bytes)
    thumbnail = tmp_path / "thumbnail.jpg"
    Image.new("RGB", (1280, 720), "white").save(thumbnail, format="JPEG")
    video = VideoToSocialInput(
        generation_job_id="video-job",
        artifact_key="jobs/video-job/video.mp4",
        sha256=hashlib.sha256(video_bytes).hexdigest(),
        size_bytes=len(video_bytes),
        duration_seconds=45.0,
        mime_type="video/mp4",
        width=1080,
        height=1920,
        fps=30.0,
        video_codec="h264",
        audio_codec="aac",
    )
    store = InMemoryPublishStore()
    credentials = FakeCredentialStore()
    checkpointer = InMemorySaver()
    adapter = FakeAdapter()
    manager = PublishingManager(
        store,
        credentials,
        checkpointer,
        artifacts,
        adapter_factory=lambda resolved: adapter,
        media_probe=FakeProbe(),
        materialization_root=tmp_path / "publishing-media",
        retry_backoff_seconds=0,
    )
    return manager, store, credentials, checkpointer, adapter, video, thumbnail


def test_plan_approve_execute_uses_record_truth_and_is_checkpointed(publishing_case):
    manager, store, credentials, checkpointer, adapter, video, thumbnail = publishing_case
    config = publishing_config(thumbnail=str(thumbnail))
    record = manager.plan(config, video)

    duplicate = manager.plan(config, video)
    assert duplicate == record
    assert store.list() == [record]
    with pytest.raises(ApprovalRequiredError):
        manager.execute(record.publishing_record_id)

    approved = manager.approve(
        record.publishing_record_id,
        AccountSnapshot(
            channel_id="channel-123",
            channel_title="Test Channel",
        ),
        expected_fingerprint=manager.fingerprint(config),
        actor_ref="operator-1",
        consent_version="consent-v1",
    )
    completed = manager.execute(record.publishing_record_id)

    assert approved.approval_status == "approved"
    assert completed.operation_status == "completed"
    assert completed.platform_post_id == "video-123"
    assert completed.published_url == "https://www.youtube.com/watch?v=video-123"
    assert completed.thumbnail_applied is True
    assert completed.attempts == 3
    assert credentials.references == ["YOUTUBE_PRIMARY"]
    assert adapter.initialize_calls == adapter.upload_calls == adapter.poll_calls == 1
    assert adapter.thumbnail_calls == 1

    thread = VideoToSocialPipeline.checkpoint_thread_id(record.publishing_record_id)
    checkpoints = list(checkpointer.list({"configurable": {"thread_id": thread}}))
    assert checkpoints
    assert all(item.config["configurable"]["thread_id"] == thread for item in checkpoints)

    assert manager.execute(record.publishing_record_id) == completed
    assert adapter.initialize_calls == adapter.upload_calls == adapter.poll_calls == 1


def test_known_video_id_retries_poll_without_reinitializing(publishing_case):
    manager, store, credentials, _checkpointer, adapter, video, thumbnail = publishing_case
    record = manager.plan(publishing_config(thumbnail=str(thumbnail)), video)
    manager.approve(
        record.publishing_record_id,
        AccountSnapshot(channel_id="channel-123", channel_title="Test Channel"),
        actor_ref="operator-1",
        consent_version="consent-v1",
    )
    adapter.fail_pollures = 1

    deferred = manager.execute(record.publishing_record_id)
    assert deferred.operation_status == "waiting_retry"
    assert deferred.platform_post_id == "video-123"
    assert adapter.initialize_calls == 1

    restarted_adapter = FakeAdapter()
    restarted = PublishingManager(
        store,
        credentials,
        InMemorySaver(),
        manager.pipeline.artifact_store,
        adapter_factory=lambda resolved: restarted_adapter,
        media_probe=FakeProbe(),
        materialization_root=manager.pipeline.materialization_root,
        retry_backoff_seconds=0,
    )
    completed = restarted.retry(record.publishing_record_id)
    assert completed.operation_status == "completed"
    assert adapter.initialize_calls == 1
    assert adapter.upload_calls == 1
    assert adapter.poll_calls == 1
    assert restarted_adapter.initialize_calls == 0
    assert restarted_adapter.poll_calls == 1
    assert restarted_adapter.thumbnail_calls == 1


def test_unknown_initialization_requires_manual_reconciliation(publishing_case):
    manager, store, _credentials, _checkpointer, adapter, video, _thumbnail = publishing_case
    record = manager.plan(publishing_config(), video)
    manager.approve(
        record.publishing_record_id,
        AccountSnapshot(channel_id="channel-123", channel_title="Test Channel"),
        actor_ref="operator-1",
        consent_version="consent-v1",
    )
    adapter.unknown_initialize = True

    unknown = manager.execute(record.publishing_record_id)
    assert unknown.operation_status == "awaiting_manual_reconciliation"
    assert unknown.error.category == "unknown_outcome"
    assert adapter.initialize_calls == 1
    with pytest.raises(ValueError, match="cannot execute"):
        manager.execute(record.publishing_record_id)

    reconciled = manager.reconcile(
        record.publishing_record_id,
        remote_operation_absent=True,
        actor_ref="operator-2",
    )
    assert reconciled.operation_status == "approved"
    assert reconciled.error is None
    assert reconciled.upload_session_ref is None
    assert store.list_audit(record.job_id, record.platform, 1)[-1].event_type == (
        "manual_reconciliation"
    )


def test_retryable_transfer_resumes_the_active_session_without_reinitializing(
    publishing_case,
):
    manager, _store, _credentials, _checkpointer, adapter, video, _thumbnail = publishing_case
    record = manager.plan(publishing_config(), video)
    manager.approve(
        record.publishing_record_id,
        AccountSnapshot(channel_id="channel-123", channel_title="Test Channel"),
        actor_ref="operator-1",
        consent_version="consent-v1",
    )
    adapter.fail_uploadures = 1

    deferred = manager.execute(record.publishing_record_id)
    assert deferred.operation_status == "waiting_retry"
    assert deferred.upload_session_ref == "opaque-session"

    completed = manager.retry(record.publishing_record_id)
    assert completed.operation_status == "completed"
    assert adapter.initialize_calls == 1
    assert adapter.upload_calls == 2


def test_chunk_progress_is_persisted_in_operation_secrets(publishing_case):
    manager, store, credentials, checkpointer, _adapter, video, _thumbnail = publishing_case
    chunking = RestartableFakeAdapter(fail_second_chunk=True)
    chunking_manager = PublishingManager(
        store,
        credentials,
        checkpointer,
        manager.pipeline.artifact_store,
        adapter_factory=lambda resolved: chunking,
        media_probe=FakeProbe(),
        materialization_root=manager.pipeline.materialization_root,
        retry_backoff_seconds=0,
    )
    record = chunking_manager.plan(publishing_config(), video)
    chunking_manager.approve(
        record.publishing_record_id,
        AccountSnapshot(channel_id="channel-123", channel_title="Test Channel"),
        actor_ref="operator-1",
        consent_version="consent-v1",
    )

    deferred = chunking_manager.execute(record.publishing_record_id)

    payload = store.load_upload_session(deferred.upload_session_ref)
    persisted = YouTubeUploadState.model_validate_json(payload)
    assert deferred.operation_status == "waiting_retry"
    assert persisted.uploaded_bytes > 0
    assert persisted.chunks_uploaded == 1
    assert payload not in deferred.model_dump_json()
    assert chunking.initialize_calls == 1


def test_fake_restart_reconstructs_upload_without_reinitializing_and_cleans_secret(
    publishing_case,
):
    manager, store, credentials, _checkpointer, _adapter, video, _thumbnail = publishing_case
    original_adapter = RestartableFakeAdapter(fail_second_chunk=True)
    first = PublishingManager(
        store,
        credentials,
        InMemorySaver(),
        manager.pipeline.artifact_store,
        adapter_factory=lambda resolved: original_adapter,
        media_probe=FakeProbe(),
        materialization_root=manager.pipeline.materialization_root,
        retry_backoff_seconds=0,
    )
    record = first.plan(publishing_config(), video)
    first.approve(
        record.publishing_record_id,
        AccountSnapshot(channel_id="channel-123", channel_title="Test Channel"),
        actor_ref="operator-1",
        consent_version="consent-v1",
    )
    deferred = first.execute(record.publishing_record_id)
    session_ref = deferred.upload_session_ref
    assert store.load_upload_session(session_ref) is not None

    restored_adapter = RestartableFakeAdapter()
    restarted = PublishingManager(
        store,
        credentials,
        InMemorySaver(),
        manager.pipeline.artifact_store,
        adapter_factory=lambda resolved: restored_adapter,
        media_probe=FakeProbe(),
        materialization_root=manager.pipeline.materialization_root,
        retry_backoff_seconds=0,
    )
    completed = restarted.retry(record.publishing_record_id)

    assert completed.operation_status == "completed"
    assert original_adapter.initialize_calls == 1
    assert restored_adapter.initialize_calls == 0
    assert restored_adapter.restore_calls == 1
    assert store.load_upload_session(session_ref) is None


def test_restart_after_known_video_deletes_unneeded_upload_secret(
    publishing_case,
    monkeypatch,
):
    manager, store, credentials, _checkpointer, adapter, video, _thumbnail = publishing_case
    record = manager.plan(publishing_config(), video)
    manager.approve(
        record.publishing_record_id,
        AccountSnapshot(channel_id="channel-123", channel_title="Test Channel"),
        actor_ref="operator-1",
        consent_version="consent-v1",
    )
    original_delete = store.delete_upload_session
    delete_attempts = 0

    def fail_first_delete(session_ref):
        nonlocal delete_attempts
        delete_attempts += 1
        if delete_attempts == 1:
            raise OSError("local secret database unavailable")
        original_delete(session_ref)

    monkeypatch.setattr(store, "delete_upload_session", fail_first_delete)
    with pytest.raises(OSError, match="secret database"):
        manager.execute(record.publishing_record_id)

    persisted = manager.status(record.publishing_record_id)
    session_ref = persisted.upload_session_ref
    assert persisted.platform_post_id == "video-123"
    assert persisted.operation_status == "processing"
    assert persisted.error is None
    assert store.load_upload_session(session_ref) is not None

    restarted_adapter = FakeAdapter()
    restarted = PublishingManager(
        store,
        credentials,
        InMemorySaver(),
        manager.pipeline.artifact_store,
        adapter_factory=lambda resolved: restarted_adapter,
        media_probe=FakeProbe(),
        materialization_root=manager.pipeline.materialization_root,
        retry_backoff_seconds=0,
    )
    completed = restarted.retry(record.publishing_record_id)

    assert completed.operation_status == "completed"
    assert restarted_adapter.initialize_calls == 0
    assert restarted_adapter.poll_calls == 1
    assert store.load_upload_session(session_ref) is None


def test_transfer_session_lost_on_restart_is_reconciled_without_reinitializing(
    publishing_case,
):
    manager, store, credentials, _checkpointer, adapter, video, _thumbnail = publishing_case
    record = manager.plan(publishing_config(), video)
    manager.approve(
        record.publishing_record_id,
        AccountSnapshot(channel_id="channel-123", channel_title="Test Channel"),
        actor_ref="operator-1",
        consent_version="consent-v1",
    )
    adapter.fail_uploadures = 1
    deferred = manager.execute(record.publishing_record_id)
    assert deferred.operation_status == "waiting_retry"

    restarted_adapter = FakeAdapter()
    restarted = PublishingManager(
        store,
        credentials,
        InMemorySaver(),
        manager.pipeline.artifact_store,
        adapter_factory=lambda resolved: restarted_adapter,
        media_probe=FakeProbe(),
        materialization_root=manager.pipeline.materialization_root,
        retry_backoff_seconds=0,
    )
    unknown = restarted.retry(record.publishing_record_id)

    assert unknown.operation_status == "awaiting_manual_reconciliation"
    assert restarted_adapter.initialize_calls == 0
    assert restarted_adapter.upload_calls == 0


def test_no_approval_policy_is_auto_approved_only_after_identity(publishing_case):
    manager, _store, credentials, _checkpointer, adapter, video, _thumbnail = publishing_case
    record = manager.plan(publishing_config(require_approval=False), video)

    completed = manager.execute(record.publishing_record_id)

    assert completed.operation_status == "completed"
    assert completed.approval_status == "approved"
    assert completed.account_snapshot.channel_id == "channel-123"
    assert credentials.references == ["YOUTUBE_PRIMARY"]
    assert adapter.identity_calls == 1


def test_pending_preflight_failure_remains_model_valid(publishing_case):
    manager, store, _credentials, _checkpointer, _adapter, video, _thumbnail = publishing_case
    record = manager.plan(publishing_config(require_approval=False), video)
    manager.pipeline.artifact_store.delete(video.artifact_key)

    failed = manager.execute(record.publishing_record_id)

    assert failed.approval_status == "pending"
    assert failed.operation_status == "failed_permanent"
    assert failed.error.category == "validation"
    with pytest.raises(ValidationError):
        PublishingPlan.model_validate(
            {
                **failed.plan.model_dump(mode="python"),
                "approval_status": "pending",
                "operation_status": "starting_remote_operation",
                "error": None,
            }
        )


def test_busy_record_cannot_be_executed_twice(publishing_case):
    manager, store, _credentials, _checkpointer, _adapter, video, _thumbnail = publishing_case
    record = manager.plan(publishing_config(require_approval=False), video)

    with store.lock(record.job_id, record.platform, record.publishing_revision) as acquired:
        assert acquired
        with pytest.raises(PublishBusyError):
            manager.execute(record.publishing_record_id)


def test_canonical_fingerprint_ignores_mapping_order():
    base = publishing_config()
    reordered = PublishingConfig.model_validate(
        dict(reversed(tuple(base.model_dump(mode="json").items())))
    )
    assert PublishingManager.fingerprint(base) == PublishingManager.fingerprint(reordered)


def test_past_schedule_fails_before_upload_initialization(publishing_case):
    manager, _store, _credentials, _checkpointer, adapter, video, _thumbnail = (
        publishing_case
    )
    config = publishing_config()
    platform = config.platforms[0].model_copy(
        update={"scheduled_at": datetime(2020, 1, 1, tzinfo=UTC)}
    )
    record = manager.plan(config.model_copy(update={"platforms": (platform,)}), video)
    manager.approve(
        record.publishing_record_id,
        AccountSnapshot(channel_id="channel-123", channel_title="Test Channel"),
        actor_ref="operator-1",
        consent_version="consent-v1",
    )

    failed = manager.execute(record.publishing_record_id)

    assert failed.operation_status == "failed_permanent"
    assert failed.error.code == "invalid_publishing_schedule"
    assert adapter.initialize_calls == 0


def test_thumbnail_is_rejected_if_bytes_change_after_approval(publishing_case):
    manager, _store, _credentials, _checkpointer, adapter, video, thumbnail = (
        publishing_case
    )
    record = manager.plan(
        publishing_config(thumbnail=str(thumbnail)),
        video,
    )
    approved = manager.approve(
        record.publishing_record_id,
        AccountSnapshot(channel_id="channel-123", channel_title="Test Channel"),
        actor_ref="operator-1",
        consent_version="consent-v1",
    )
    assert approved.plan.thumbnail_approval is not None
    Image.new("RGB", (640, 360), "black").save(thumbnail, format="JPEG")

    failed = manager.execute(record.publishing_record_id)

    assert failed.operation_status == "failed_permanent"
    assert failed.error.code == "invalid_publishing_artifact"
    assert adapter.thumbnail_calls == 0


def test_atomic_transition_failure_does_not_persist_known_video_id(
    publishing_case,
    monkeypatch,
):
    manager, store, _credentials, _checkpointer, adapter, video, thumbnail = (
        publishing_case
    )
    record = manager.plan(publishing_config(thumbnail=str(thumbnail)), video)
    manager.approve(
        record.publishing_record_id,
        AccountSnapshot(channel_id="channel-123", channel_title="Test Channel"),
        actor_ref="operator-1",
        consent_version="consent-v1",
    )
    original = store.transition
    events = []

    def transition(updated, event, *, upload_session_payload=None):
        events.append(event.event_type)
        if event.event_type == "upload_transferred":
            raise OSError("local audit database unavailable")
        original(
            updated,
            event,
            upload_session_payload=upload_session_payload,
        )

    monkeypatch.setattr(store, "transition", transition)

    with pytest.raises(OSError, match="local audit"):
        manager.execute(record.publishing_record_id)

    persisted = manager.status(record.publishing_record_id)
    assert "upload_transferred" in events
    assert persisted.operation_status == "transferring"
    assert persisted.platform_post_id is None
    assert persisted.error is None
    assert adapter.initialize_calls == adapter.upload_calls == 1
