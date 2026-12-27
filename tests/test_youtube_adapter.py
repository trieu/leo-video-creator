import json
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import pytest
from googleapiclient.http import HttpRequest, MediaFileUpload

from leo_video_pipeline.publishing import (
    AccountSnapshot,
    PermanentPublishingError,
    PublishingCredentials,
    RetryablePublishingError,
    UnknownOutcomeError,
    YouTubeAdapter,
    YouTubePermanentError,
    YouTubePublishConfig,
)
from leo_video_pipeline.publishing.pipeline import default_youtube_adapter_factory


@pytest.fixture
def local_file():
    created = []

    def create(contents=b"video-bytes", suffix=".mp4"):
        path = Path.cwd() / f".youtube-adapter-{uuid4().hex}{suffix}"
        path.write_bytes(contents)
        created.append(path)
        return path

    yield create
    for path in created:
        path.unlink(missing_ok=True)


@pytest.fixture
def config():
    return YouTubePublishConfig.model_validate(
        {
            "platform": "youtube",
            "mode": "upload",
            "credentials_ref": "youtube-test",
            "title": "A title",
            "description": "A description",
            "tags": ("research", "video"),
            "category_id": "27",
            "privacy": "private",
            "self_declared_made_for_kids": False,
            "contains_synthetic_media": True,
            "paid_product_placement": True,
            "notify_subscribers": False,
        }
    )


class Progress:
    def __init__(self, uploaded):
        self.resumable_progress = uploaded


class Request:
    def __init__(self, chunks=(), response=None):
        self.chunks = list(chunks)
        self.response = response or {}
        self.calls = 0
        self.resumable_uri = "https://secret-upload-session.example/"

    def next_chunk(self, num_retries=0):
        self.calls += 1
        outcome = self.chunks.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    def execute(self):
        if isinstance(self.response, Exception):
            raise self.response
        return self.response


class Videos:
    def __init__(self, upload_request, statuses):
        self.upload_request = upload_request
        self.statuses = list(statuses)
        self.insert_calls = []
        self.list_calls = []

    def insert(self, **kwargs):
        self.insert_calls.append(kwargs)
        if isinstance(self.upload_request, Exception):
            raise self.upload_request
        return self.upload_request

    def list(self, **kwargs):
        self.list_calls.append(kwargs)
        response = self.statuses.pop(0)
        return Request(response=response)


class Thumbnails:
    def __init__(self, response=None):
        self.set_calls = []
        self.response = response or {}

    def set(self, **kwargs):
        self.set_calls.append(kwargs)
        return Request(response=self.response)


class Service:
    def __init__(self, *, upload_request=None, statuses=(), thumbnail_response=None):
        self.video_resource = Videos(upload_request or Request(chunks=[]), statuses)
        self.thumbnail_resource = Thumbnails(thumbnail_response)
        self.events = []

        original_insert = self.video_resource.insert
        original_list = self.video_resource.list
        original_set = self.thumbnail_resource.set

        def insert(**kwargs):
            self.events.append("insert")
            return original_insert(**kwargs)

        def list_(**kwargs):
            self.events.append("list")
            return original_list(**kwargs)

        def set_(**kwargs):
            self.events.append("thumbnail")
            return original_set(**kwargs)

        self.video_resource.insert = insert
        self.video_resource.list = list_
        self.thumbnail_resource.set = set_

    def videos(self):
        return self.video_resource

    def thumbnails(self):
        return self.thumbnail_resource


def media_factory(calls):
    def create(path, **kwargs):
        media = {"path": path, **kwargs}
        calls.append(media)
        return media

    return create


class ApiFailure(Exception):
    def __init__(self, status, reason):
        self.resp = type("Response", (), {"status": status})()
        self.content = json.dumps({"error": {"errors": [{"reason": reason}]}}).encode()
        super().__init__(reason)


def item(*, processing="processing", upload="uploaded", **extra_status):
    return {
        "items": [
            {
                "id": "video-123",
                "status": {"privacyStatus": "private", "uploadStatus": upload, **extra_status},
                "processingDetails": {"processingStatus": processing},
            }
        ]
    }


def test_resumable_insert_uses_local_path_body_chunks_and_sanitized_state(config, local_file):
    path = local_file(b"x" * 9)
    request = Request(
        chunks=[
            (Progress(4), None),
            (Progress(9), {"id": "video-123"}),
        ]
    )
    service = Service(upload_request=request)
    media_calls = []
    adapter = YouTubeAdapter(client=service, media_upload_factory=media_factory(media_calls))

    initialized = adapter.initialize_upload(config, path, mime_type="video/custom", chunk_size=256_000)
    transferring = adapter.transfer_next_chunk(initialized)
    completed = adapter.transfer_next_chunk(transferring)

    call = service.video_resource.insert_calls[0]
    assert call["part"] == "snippet,status,paidProductPlacementDetails"
    assert call["notifySubscribers"] is False
    assert call["body"]["snippet"] == {
        "title": "A title",
        "description": "A description",
        "tags": ["research", "video"],
        "categoryId": "27",
    }
    assert call["body"]["status"] == {
        "privacyStatus": "private",
        "selfDeclaredMadeForKids": False,
        "containsSyntheticMedia": True,
    }
    assert call["body"]["paidProductPlacementDetails"] == {"hasPaidProductPlacement": True}
    assert media_calls == [
        {
            "path": str(path),
            "mimetype": "video/custom",
            "resumable": True,
            "chunksize": 256_000,
        }
    ]
    assert transferring.uploaded_bytes == 4
    assert transferring.chunks_uploaded == 1
    assert completed.uploaded_bytes == 9
    assert completed.video_id == "video-123"
    assert completed.status == "complete"
    assert "resumable_uri" not in completed.model_dump()
    assert str(request.resumable_uri) not in str(completed.model_dump())


def test_serialized_upload_restores_real_request_without_reinitializing(config, local_file):
    original_path = local_file(b"x" * 9)
    original_request = HttpRequest(
        http=object(),
        postproc=HttpRequest.null_postproc,
        uri="https://www.googleapis.com/upload/youtube/v3/videos",
        method="POST",
        body="{}",
        resumable=MediaFileUpload(
            str(original_path),
            mimetype="video/mp4",
            chunksize=4,
            resumable=True,
        ),
    )
    original = YouTubeAdapter(Service(upload_request=original_request))
    state = original.initialize_upload(config, original_path)
    original_request.resumable_uri = "https://upload.example.test/signed-token"
    original_request.resumable_progress = 4
    original_request._in_error_state = True
    state = state.model_copy(
        update={
            "uploaded_bytes": 4,
            "chunks_uploaded": 1,
            "status": "transferring",
        }
    )
    original._uploads[state.session_ref].state = state
    payload = original.serialize_upload_session(state)

    restarted_path = local_file(b"x" * 9)
    seed_request = HttpRequest(
        http=object(),
        postproc=HttpRequest.null_postproc,
        uri="https://www.googleapis.com/upload/youtube/v3/videos",
        method="POST",
        body="{}",
        resumable=MediaFileUpload(
            str(restarted_path),
            mimetype="video/mp4",
            chunksize=4,
            resumable=True,
        ),
    )
    restarted_service = Service(upload_request=seed_request)
    restarted = YouTubeAdapter(restarted_service)
    restarted.initialize_upload = lambda *args, **kwargs: pytest.fail("reinitialized upload")

    restored = restarted.restore_upload(
        config,
        restarted_path,
        payload,
        mime_type="video/mp4",
    )
    request = restarted._uploads[restored.session_ref].request

    assert restored == state
    assert request.resumable_uri == "https://upload.example.test/signed-token"
    assert request.resumable_progress == 4
    assert request._in_error_state is True
    assert request.resumable._filename == str(restarted_path)
    assert "signed-token" in payload
    assert "signed-token" not in state.model_dump_json()


def test_insert_rejects_bytes_and_both_chunk_spelling_disagreement(config):
    with pytest.raises(TypeError, match="local path"):
        YouTubeAdapter(Service()).initialize_upload(config, b"not-a-path")
    with pytest.raises(ValueError, match="disagree"):
        YouTubeAdapter(Service()).initialize_upload(
            config, __file__, chunksize=1, chunk_size=2
        )


def test_default_adapter_passes_token_uri_to_google_refresh_credentials(monkeypatch):
    credentials_seen = {}

    def credentials_factory(**kwargs):
        credentials_seen.update(kwargs)
        return object()

    monkeypatch.setattr(
        "leo_video_pipeline.publishing.pipeline.Credentials",
        credentials_factory,
    )
    monkeypatch.setattr(
        "leo_video_pipeline.publishing.pipeline.build",
        lambda *args, **kwargs: object(),
    )

    default_youtube_adapter_factory(
        PublishingCredentials(
            access_token="access",
            refresh_token="refresh",
            client_id="client",
            client_secret="secret",
            token_uri="https://oauth2.googleapis.com/token",
            expires_at=datetime(2030, 1, 1, tzinfo=UTC),
        )
    )

    assert credentials_seen["token_uri"] == "https://oauth2.googleapis.com/token"
    assert credentials_seen["refresh_token"] == "refresh"
    assert credentials_seen["expiry"] == datetime(2030, 1, 1)
    assert credentials_seen["expiry"].tzinfo is None


def test_refresh_credentials_require_token_uri():
    with pytest.raises(ValueError, match="token_uri"):
        PublishingCredentials(
            access_token="access",
            refresh_token="refresh",
            client_id="client",
            client_secret="secret",
        )


def test_scheduled_at_maps_to_official_private_publish_at_field(config, local_file):
    scheduled = config.model_copy(update={"scheduled_at": datetime(2030, 1, 2, 3, 4, tzinfo=UTC)})
    service = Service(upload_request=Request())
    adapter = YouTubeAdapter(service, media_upload_factory=media_factory([]))

    adapter.initialize_upload(scheduled, local_file())

    call = service.video_resource.insert_calls[0]
    assert call["body"]["status"]["publishAt"] == "2030-01-02T03:04:00Z"
    assert call["body"]["status"]["privacyStatus"] == "private"


def test_poll_normalizes_processing_success_failure_and_rejection(config):
    statuses = [
        item(processing="succeeded", upload="processed"),
        item(processing="failed", upload="failed", failureReason="codec"),
        item(processing="processing", upload="rejected", rejectionReason="spam"),
    ]
    service = Service(statuses=statuses)
    adapter = YouTubeAdapter(service)

    success = adapter.poll_status("video-123")
    failure = adapter.poll_status("video-123")
    rejection = adapter.poll_status("video-123")

    assert service.video_resource.list_calls[0] == {
        "part": "status,processingDetails",
        "id": "video-123",
    }
    assert success.processing_status == "succeeded"
    assert adapter.result_from_status(success).operation_status == "published"
    assert failure.processing_status == "failed"
    assert failure.error.category == "media"
    assert failure.error.code == "codec"
    assert rejection.processing_status == "rejected"
    assert rejection.error.retryable is False


def test_channel_identity_uses_only_mine_channel_snapshot():
    class Channels:
        def __init__(self):
            self.calls = []

        def list(self, **kwargs):
            self.calls.append(kwargs)
            return Request(
                response={
                    "items": [
                        {
                            "id": "channel-123",
                            "snippet": {"title": "Test Channel"},
                        }
                    ]
                }
            )

    channels = Channels()
    service = Service()
    service.channels = lambda: channels

    snapshot = YouTubeAdapter(service).get_account_snapshot()

    assert snapshot == AccountSnapshot(
        channel_id="channel-123",
        channel_title="Test Channel",
    )
    assert channels.calls == [{"part": "snippet", "mine": True}]


def test_custom_thumbnail_waits_for_success_and_uses_file_path(config, local_file):
    path = local_file(b"thumbnail", ".jpg")
    service = Service(
        statuses=[item(processing="succeeded", upload="processed")],
        thumbnail_response={},
    )
    media_calls = []
    adapter = YouTubeAdapter(service, media_upload_factory=media_factory(media_calls))

    assert adapter.set_thumbnail("video-123", path, mime_type="image/jpeg") is True
    assert service.events == ["list", "thumbnail"]
    assert service.thumbnail_resource.set_calls[0]["videoId"] == "video-123"
    assert media_calls[0] == {
        "path": str(path),
        "mimetype": "image/jpeg",
        "resumable": False,
    }


def test_custom_thumbnail_is_not_called_before_processing_success(local_file):
    path = local_file(b"thumbnail", ".jpg")
    service = Service(statuses=[item(processing="processing")])
    adapter = YouTubeAdapter(service, media_upload_factory=media_factory([]))

    with pytest.raises(YouTubePermanentError, match="after video processing succeeds"):
        adapter.set_thumbnail("video-123", path)

    assert service.thumbnail_resource.set_calls == []


@pytest.mark.parametrize(
    ("failure", "expected_category", "expected_type"),
    [
        (ApiFailure(429, "rateLimitExceeded"), "rate_limit", RetryablePublishingError),
        (ApiFailure(500, "backendError"), "provider", RetryablePublishingError),
        (ApiFailure(403, "quotaExceeded"), "quota", RetryablePublishingError),
        (ApiFailure(400, "invalidTitle"), "validation", PermanentPublishingError),
    ],
)
def test_provider_failures_are_classified_and_sanitized(
    failure, expected_category, expected_type
):
    service = Service(statuses=[failure])
    with pytest.raises(expected_type) as caught:
        YouTubeAdapter(service).poll_status("video-123")

    assert caught.value.error.category == expected_category
    assert "secret-upload-session" not in caught.value.error.message


def test_network_poll_is_retryable_but_lost_upload_response_is_unknown(config, local_file):
    path = local_file(b"x" * 4)
    service = Service(statuses=[OSError("https://oauth.example/bearer token")])
    adapter = YouTubeAdapter(service)
    with pytest.raises(RetryablePublishingError) as poll_error:
        adapter.poll_status("video-123")
    assert poll_error.value.error.category == "network"
    assert "oauth.example" not in poll_error.value.error.message

    request = Request(chunks=[ConnectionError("lost response")])
    upload_adapter = YouTubeAdapter(
        Service(upload_request=request),
        media_upload_factory=media_factory([]),
    )
    state = upload_adapter.initialize_upload(config, path)
    with pytest.raises(UnknownOutcomeError) as upload_error:
        upload_adapter.transfer_next_chunk(state)
    assert upload_error.value.error.category == "unknown_outcome"
    assert upload_error.value.cause_category == "network"


def test_insert_initialization_network_error_is_an_unknown_outcome(config, local_file):
    adapter = YouTubeAdapter(
        Service(upload_request=OSError("request response lost")),
        media_upload_factory=media_factory([]),
    )
    with pytest.raises(UnknownOutcomeError):
        adapter.initialize_upload(config, local_file())


def test_missing_video_status_requires_manual_reconciliation():
    adapter = YouTubeAdapter(Service(statuses=[{"items": []}]))
    with pytest.raises(UnknownOutcomeError) as caught:
        adapter.poll_status("unknown-video")
    assert caught.value.error.category == "unknown_outcome"
