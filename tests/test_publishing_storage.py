import sqlite3
import threading
from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from leo_video_pipeline.publishing import (
    AccountSnapshot,
    PublishingPlan,
    VideoToSocialInput,
    YouTubePublishConfig,
)
from storage import (
    InMemoryPublishStore,
    PostgresPublishStore,
    PublishAuditEvent,
    PublishRecord,
    SqlitePublishStore,
)
from storage.publishing_postgres import _audit_event, _record


def _plan(*, revision: int = 1, record_id: str = "publish-1") -> PublishingPlan:
    config = YouTubePublishConfig(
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
    )
    video = VideoToSocialInput(
        generation_job_id="video-job",
        artifact_key="video.mp4",
        sha256="a" * 64,
        size_bytes=1024,
        duration_seconds=12.5,
        mime_type="video/mp4",
        width=1080,
        height=1920,
        fps=30.0,
        video_codec="h264",
        audio_codec="aac",
    )
    return PublishingPlan(
        publishing_record_id=record_id,
        job_id=video.generation_job_id,
        publishing_revision=revision,
        platform="youtube",
        config=config,
        video=video,
        config_fingerprint="b" * 64,
        artifact_sha256=video.sha256,
        artifact_size=video.size_bytes,
        operation_status="awaiting_approval",
    )


def _approved(plan: PublishingPlan) -> PublishingPlan:
    return PublishingPlan.model_validate(
        {
            **plan.model_dump(),
            "account_snapshot": AccountSnapshot(
                channel_id="channel-1",
                channel_title="Test channel",
            ),
            "approval_status": "approved",
            "operation_status": "processing",
        }
    )


@pytest.mark.parametrize("store_factory", [InMemoryPublishStore])
def test_memory_store_creates_lists_saves_and_appends_audit(store_factory):
    store = store_factory()
    plan = _plan()
    record, created = store.create(plan)
    assert created
    assert store.create(_plan(record_id="different-id")) == (record, False)
    assert store.list("video-job") == [record]

    transitioned = record.transition(
        plan=_approved(plan),
        platform_post_id="remote-video-1",
        upload_session_ref="opaque-session:7",
        processing_status="uploading",
    )
    store.save(transitioned)
    event = PublishAuditEvent.from_record(
        transitioned,
        "upload_started",
        from_status=record.operation_status,
        actor_ref="worker-1",
    )
    store.append_audit(event)

    assert store.get("video-job", "youtube", 1) == transitioned
    assert store.list_audit("video-job", "youtube", 1) == [event]


def test_memory_store_locks_only_the_matching_record():
    store = InMemoryPublishStore()
    with store.lock("video-job", "youtube", 1) as acquired:
        assert acquired
        with store.lock("video-job", "youtube", 1) as competing:
            assert not competing
        with store.lock("video-job", "youtube", 2) as independent:
            assert independent


def test_memory_create_is_atomic_across_threads():
    store = InMemoryPublishStore()
    results: list[tuple[PublishRecord, bool]] = []
    barrier = threading.Barrier(3)

    def create():
        barrier.wait()
        results.append(store.create(_plan()))

    threads = [threading.Thread(target=create) for _ in range(2)]
    for thread in threads:
        thread.start()
    barrier.wait()
    for thread in threads:
        thread.join()
    assert sum(created for _, created in results) == 1


def test_publish_record_rejects_raw_upload_urls_and_unsigned_safe_data():
    with pytest.raises(ValidationError, match="opaque reference"):
        PublishRecord.from_plan(_plan()).transition(upload_session_ref="https://upload.example/token")
    with pytest.raises(ValidationError, match="canonical"):
        PublishRecord.from_plan(_plan()).transition(published_url="https://example.test/watch?token=secret")

    payload = PublishRecord.from_plan(_plan()).model_dump_json()
    assert "provider_response" not in payload
    assert "upload_url" not in payload
    assert "YOUTUBE_PRIMARY" in payload


def test_sqlite_store_persists_records_transitions_audit_and_independent_locks(tmp_path):
    path = tmp_path / "state.sqlite3"
    store = SqlitePublishStore(path)
    store.setup()
    record, created = store.create(_plan())
    assert created
    assert not SqlitePublishStore(path).create(_plan())[1]

    transitioned = record.transition(
        plan=_approved(_plan()),
        platform_post_id="remote-video-1",
        processing_status="processing",
        completed_at=datetime(2030, 1, 1, tzinfo=UTC),
    )
    store.save(transitioned)
    store.append_audit(PublishAuditEvent.from_record(transitioned, "processing_started"))

    reopened = SqlitePublishStore(path)
    assert reopened.get("video-job", "youtube", 1) == transitioned
    assert reopened.list(platform="youtube") == [transitioned]
    assert len(reopened.list_audit("video-job", "youtube", 1)) == 1
    with reopened.lock("video-job", "youtube", 1) as acquired:
        assert acquired
        with store.lock("video-job", "youtube", 1) as competing:
            assert not competing

    with sqlite3.connect(path) as db:
        tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert "publishing_records" in tables
    assert "publishing_audit_events" in tables
    assert "video_jobs" not in tables


def test_sqlite_revisions_are_unique_and_audit_identity_is_checked(tmp_path):
    store = SqlitePublishStore(tmp_path / "publishing.sqlite3")
    store.setup()
    first, _ = store.create(_plan())
    second, created = store.create(_plan(revision=2, record_id="publish-2"))
    assert created
    assert store.list("video-job") == [first, second]

    with pytest.raises(ValueError, match="publishing_record_id"):
        store.append_audit(
            PublishAuditEvent(
                publishing_record_id="other-record",
                job_id=first.job_id,
                publishing_revision=1,
                event_type="invalid",
            )
        )


@pytest.mark.parametrize("backend", ["memory", "sqlite"])
def test_transition_rolls_back_record_when_audit_insert_fails(tmp_path, backend):
    store = (
        InMemoryPublishStore()
        if backend == "memory"
        else SqlitePublishStore(tmp_path / "atomic.sqlite3")
    )
    if isinstance(store, SqlitePublishStore):
        store.setup()
    original, _ = store.create(_plan())
    updated = original.transition(
        plan=_approved(original.plan),
        upload_session_ref="restricted-session",
        processing_status="uploading",
    )
    duplicate = PublishAuditEvent.from_record(updated, "upload_initialized")
    store.append_audit(duplicate)

    expected_error = ValueError if backend == "memory" else sqlite3.IntegrityError
    with pytest.raises(expected_error):
        store.transition(
            updated,
            duplicate,
            upload_session_payload='{"upload_url":"restricted"}',
        )

    assert store.get("video-job", "youtube", 1) == original
    assert store.list_audit("video-job", "youtube", 1) == [duplicate]
    assert store.load_upload_session("restricted-session") is None


@pytest.mark.parametrize("backend", ["memory", "sqlite"])
def test_transition_rejects_an_event_with_a_mismatched_outcome(tmp_path, backend):
    store = (
        InMemoryPublishStore()
        if backend == "memory"
        else SqlitePublishStore(tmp_path / "invalid-event.sqlite3")
    )
    if isinstance(store, SqlitePublishStore):
        store.setup()
    original, _ = store.create(_plan())
    updated = original.transition(
        plan=_approved(original.plan),
        upload_session_ref="mismatched-session",
    )
    event = PublishAuditEvent.from_record(updated, "upload_initialized").model_copy(
        update={"to_status": "completed"}
    )

    with pytest.raises(ValueError, match="audit outcome"):
        store.transition(updated, event, upload_session_payload="restricted")

    assert store.get("video-job", "youtube", 1) == original
    assert store.list_audit("video-job", "youtube", 1) == []
    assert store.load_upload_session("mismatched-session") is None


@pytest.mark.parametrize("backend", ["memory", "sqlite"])
def test_transition_persists_restricted_upload_session_separately(tmp_path, backend):
    path = tmp_path / "secrets.sqlite3"
    store = (
        InMemoryPublishStore()
        if backend == "memory"
        else SqlitePublishStore(path)
    )
    if isinstance(store, SqlitePublishStore):
        store.setup()
    original, _ = store.create(_plan())
    updated = original.transition(
        plan=_approved(original.plan),
        upload_session_ref="opaque-session:secret",
        processing_status="uploading",
    )
    event = PublishAuditEvent.from_record(
        updated,
        "upload_initialized",
        from_status=original.operation_status,
    )
    session_payload = '{"upload_url":"https://upload.example.test/secret-token"}'

    store.transition(updated, event, upload_session_payload=session_payload)

    if isinstance(store, SqlitePublishStore):
        store = SqlitePublishStore(path)
    assert store.get("video-job", "youtube", 1) == updated
    assert store.list_audit("video-job", "youtube", 1) == [event]
    assert store.load_upload_session("opaque-session:secret") == session_payload
    assert session_payload not in updated.model_dump_json()
    assert session_payload not in event.model_dump_json()

    retried = updated.transition(attempts=1)
    retry_event = PublishAuditEvent.from_record(retried, "upload_resumed")
    replacement_payload = '{"upload_url":"https://upload.example.test/replacement"}'
    store.transition(
        retried,
        retry_event,
        upload_session_payload=replacement_payload,
    )
    assert store.load_upload_session("opaque-session:secret") == replacement_payload

    store.delete_upload_session("opaque-session:secret")
    assert store.load_upload_session("opaque-session:secret") is None


def test_sqlite_setup_creates_restricted_operation_secrets_table(tmp_path):
    path = tmp_path / "state.sqlite3"
    SqlitePublishStore(path).setup()

    with sqlite3.connect(path) as db:
        tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        secret_columns = [
            row[1] for row in db.execute("PRAGMA table_info(publishing_operation_secrets)")
        ]

    assert "publishing_operation_secrets" in tables
    assert secret_columns == ["session_ref", "upload_session_payload"]


def test_postgres_serialization_helpers_and_contract_are_typed():
    record = PublishRecord.from_plan(_plan())
    event = PublishAuditEvent.from_record(record, "planned")
    assert _record({"record": record.model_dump(mode="json")}) == record
    assert _audit_event({"event": event.model_dump(mode="json")}) == event
    assert issubclass(PostgresPublishStore, object)


@pytest.mark.parametrize("acquired", [True, False])
def test_postgres_lock_uses_nonblocking_advisory_lock_and_releases(monkeypatch, acquired):
    class FakeConnection:
        def __init__(self):
            self.queries = []

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def execute(self, query, parameters):
            self.queries.append((query, parameters))

            class Result:
                @staticmethod
                def fetchone():
                    return {"ok": acquired} if "pg_try_advisory_lock" in query else {"ok": True}

            return Result()

    connection = FakeConnection()
    store = PostgresPublishStore("postgresql://unused")
    monkeypatch.setattr(store, "_connect", lambda: connection)

    with store.lock("video-job", "youtube", 1) as lock_acquired:
        assert lock_acquired is acquired
    assert "pg_try_advisory_lock" in connection.queries[0][0]
    assert len(connection.queries) == (2 if acquired else 1)
    if acquired:
        assert "pg_advisory_unlock" in connection.queries[1][0]
