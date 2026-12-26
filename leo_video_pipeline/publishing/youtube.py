"""Fakeable adapter for the YouTube Data API v3."""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol
from uuid import uuid4

from googleapiclient.http import HttpRequest, MediaFileUpload

from .errors import (
    PermanentPublishingError,
    PublishingError,
    RetryablePublishingError,
    UnknownOutcomeError,
)
from .models import (
    AccountSnapshot,
    PlatformPublishResult,
    PublishError,
    YouTubePublishConfig,
    YouTubeUploadState,
    YouTubeVideoStatus,
)

_REDACT_URL = re.compile(r"https?://\S+", re.IGNORECASE)
_REDACT_SECRET = re.compile(r"(?i)(?:bearer\s+[a-z0-9._~+/-]+|(?:access|refresh|oauth)[_-]?token[=:]\s*\S+)")


class YouTubeRequest(Protocol):
    """Minimal contract implemented by googleapiclient requests and test fakes."""

    def next_chunk(self, num_retries: int = 0) -> tuple[Any, dict[str, Any] | None]:
        """Transfer one resumable chunk and return progress and final response."""

    def execute(self) -> dict[str, Any]:
        """Execute a non-resumable request."""


class YouTubeApiFactory(Protocol):
    """Injected media-upload factory contract."""

    def __call__(self, filename: str, **kwargs: Any) -> Any: ...


class _YouTubePublishingException:
    error: PublishError

    def __init__(self, error: PublishError, cause_category: str | None = None):
        super().__init__(error.message)
        self.error = error
        self.details = error
        self.cause_category = cause_category


class YouTubeRetryableError(_YouTubePublishingException, RetryablePublishingError):
    """A classified transient YouTube failure."""


class YouTubePermanentError(_YouTubePublishingException, PermanentPublishingError):
    """A classified non-retryable YouTube failure."""


class YouTubeUnknownOutcomeError(_YouTubePublishingException, UnknownOutcomeError):
    """A YouTube mutation whose remote outcome could not be established."""


@dataclass
class _UploadSession:
    state: YouTubeUploadState
    request: Any


class YouTubeAdapter:
    """Small transport adapter around an OAuth-authorized YouTube client.

    Pass either ``service`` or ``client``; the adapter never acquires credentials,
    refreshes OAuth tokens, or performs network access during construction.
    """

    def __init__(
        self,
        service: Any | None = None,
        *,
        client: Any | None = None,
        media_upload_factory: YouTubeApiFactory = MediaFileUpload,
    ):
        if service is not None and client is not None and service is not client:
            raise ValueError("provide only one of service or client")
        self.service = service if service is not None else client
        if self.service is None:
            raise ValueError("an OAuth-injected YouTube service or client is required")
        self._media_upload_factory = media_upload_factory
        self._uploads: dict[str, _UploadSession] = {}

    def initialize_upload(
        self,
        config: YouTubePublishConfig,
        video_path: str | os.PathLike[str],
        *,
        mime_type: str = "video/mp4",
        chunksize: int | None = None,
        chunk_size: int | None = None,
    ) -> YouTubeUploadState:
        """Create a resumable ``videos.insert`` request without uploading bytes."""
        path = _local_file(video_path, description="video")
        chunk_bytes = _one_chunk_size(chunksize, chunk_size)
        request = self._new_resumable_request(
            config,
            path,
            mime_type=mime_type,
            chunk_bytes=chunk_bytes,
        )
        session_ref = uuid4().hex
        state = YouTubeUploadState(
            session_ref=session_ref,
            size_bytes=path.stat().st_size,
            uploaded_bytes=0,
            chunks_uploaded=0,
            status="initialized",
        )
        self._uploads[session_ref] = _UploadSession(state=state, request=request)
        return state

    begin_upload = initialize_upload
    begin_insert = initialize_upload
    start_upload = initialize_upload

    def serialize_upload_session(
        self,
        session: YouTubeUploadState | str,
    ) -> str:
        """Serialize progress and protected googleapiclient request state."""
        session_ref = session.session_ref if isinstance(session, YouTubeUploadState) else str(session)
        active = self._active_upload(session_ref)
        request_to_json = getattr(active.request, "to_json", None)
        if not callable(request_to_json):
            raise TypeError("The active resumable request cannot be serialized")
        return json.dumps(
            {
                "schema_version": 1,
                "upload_state": active.state.model_dump(mode="json"),
                "http_request": request_to_json(),
            },
            sort_keys=True,
            separators=(",", ":"),
        )

    upload_session_payload = serialize_upload_session

    def restore_upload(
        self,
        config: YouTubePublishConfig,
        video_path: str | os.PathLike[str],
        serialized_session: str,
        *,
        mime_type: str = "video/mp4",
    ) -> YouTubeUploadState:
        """Rebuild a resumable request without initializing a provider upload."""
        path = _local_file(video_path, description="video")
        try:
            payload = json.loads(serialized_session)
            if (
                not isinstance(payload, dict)
                or payload.get("schema_version") != 1
                or not isinstance(payload.get("upload_state"), dict)
                or not isinstance(payload.get("http_request"), str)
            ):
                raise ValueError("invalid upload session payload")
            state = YouTubeUploadState.model_validate(payload["upload_state"])
            request_state = json.loads(payload["http_request"])
            if (
                not isinstance(request_state, dict)
                or not isinstance(request_state.get("resumable"), str)
            ):
                raise ValueError("invalid serialized HttpRequest")
            media_state = json.loads(request_state["resumable"])
            if not isinstance(media_state, dict):
                raise ValueError("invalid serialized MediaUpload")
            media_state["_filename"] = str(path)
            request_state["resumable"] = json.dumps(media_state, separators=(",", ":"))
        except (json.JSONDecodeError, TypeError, ValueError) as error:
            raise YouTubePermanentError(
                PublishError(
                    category="validation",
                    code="invalid_upload_session",
                    message="The persisted resumable upload session is invalid.",
                    retryable=False,
                )
            ) from error
        if state.size_bytes != path.stat().st_size:
            raise YouTubePermanentError(
                PublishError(
                    category="validation",
                    code="upload_session_artifact_mismatch",
                    message="The local video no longer matches the persisted upload session.",
                    retryable=False,
                )
            )

        seed = self._new_resumable_request(config, path, mime_type=mime_type)
        try:
            request = HttpRequest.from_json(
                json.dumps(request_state, separators=(",", ":")),
                seed.http,
                seed.postproc,
            )
            restored_progress = int(request_state.get("resumable_progress", 0))
        except (AttributeError, OSError, TypeError, ValueError, KeyError) as error:
            raise YouTubePermanentError(
                PublishError(
                    category="validation",
                    code="invalid_upload_session",
                    message="The persisted resumable request could not be reconstructed.",
                    retryable=False,
                )
            ) from error
        request.resumable_uri = request_state.get("resumable_uri")
        request.resumable_progress = restored_progress
        request._in_error_state = bool(request_state.get("_in_error_state", False))
        if request.resumable_uri is None and state.uploaded_bytes:
            raise YouTubePermanentError(
                PublishError(
                    category="validation",
                    code="invalid_upload_session",
                    message="The persisted resumable request is missing its upload URI.",
                    retryable=False,
                )
            )
        if request.resumable_uri is not None:
            request.resumable_uri = str(request.resumable_uri)
        self._uploads[state.session_ref] = _UploadSession(state=state, request=request)
        return state

    restore_upload_session = restore_upload

    def transfer_next_chunk(
        self,
        session: YouTubeUploadState | str,
        *,
        num_retries: int = 0,
    ) -> YouTubeUploadState:
        """Transfer the next chunk and return a sanitized progress DTO."""
        session_ref = session.session_ref if isinstance(session, YouTubeUploadState) else str(session)
        active = self._active_upload(session_ref)
        try:
            if num_retries:
                progress, response = active.request.next_chunk(num_retries=num_retries)
            else:
                progress, response = active.request.next_chunk()
        except Exception as exc:
            raise _normalize_provider_error(exc, mutation=True) from None

        previous = active.state
        uploaded = _progress_bytes(progress, previous.uploaded_bytes)
        if response is not None:
            video_id = _nonblank_provider_string(response.get("id"), "video id")
            uploaded = previous.size_bytes
            state = YouTubeUploadState(
                session_ref=session_ref,
                size_bytes=previous.size_bytes,
                uploaded_bytes=uploaded,
                chunks_uploaded=previous.chunks_uploaded + 1,
                status="complete",
                video_id=video_id,
            )
        else:
            state = YouTubeUploadState(
                session_ref=session_ref,
                size_bytes=previous.size_bytes,
                uploaded_bytes=uploaded,
                chunks_uploaded=previous.chunks_uploaded + 1,
                status="transferring",
            )
        active.state = state
        return state

    next_chunk = transfer_next_chunk
    continue_upload = transfer_next_chunk

    def upload(
        self,
        session: YouTubeUploadState | str,
        *,
        num_retries: int = 0,
    ) -> YouTubeUploadState:
        """Finish a previously initialized resumable upload."""
        state = self._state_for(session)
        while state.status != "complete":
            state = self.transfer_next_chunk(state, num_retries=num_retries)
        return state

    resume_upload = upload
    transfer_upload = upload

    def insert(
        self,
        config: YouTubePublishConfig,
        video_path: str | os.PathLike[str],
        *,
        mime_type: str = "video/mp4",
        chunksize: int | None = None,
        chunk_size: int | None = None,
        num_retries: int = 0,
    ) -> YouTubeUploadState:
        """Initialize and completely transfer one local video."""
        state = self.initialize_upload(
            config,
            video_path,
            mime_type=mime_type,
            chunksize=chunksize,
            chunk_size=chunk_size,
        )
        return self.upload(state, num_retries=num_retries)

    upload_video = insert
    insert_video = insert

    def attach_upload_request(self, state: YouTubeUploadState, request: Any) -> YouTubeUploadState:
        """Reattach a protected resumable request to a sanitized persisted state."""
        self._uploads[state.session_ref] = _UploadSession(state=state, request=request)
        return state

    def upload_state(self, session: YouTubeUploadState | str) -> YouTubeUploadState:
        """Return the latest sanitized progress for an active session."""
        return self._state_for(session)

    def poll_status(self, video_id: str) -> YouTubeVideoStatus:
        """Normalize ``videos.list`` upload and processing status."""
        video_id = _required_identifier(video_id, "video_id")
        try:
            payload = (
                self.service.videos()
                .list(
                    part="status,processingDetails",
                    id=video_id,
                )
                .execute()
            )
        except Exception as exc:
            raise _normalize_provider_error(exc, mutation=False) from None

        items = payload.get("items") if isinstance(payload, dict) else None
        if not isinstance(items, list) or not items:
            error = PublishError(
                category="unknown_outcome",
                code="video_not_found",
                message="The video status could not be found after a successful provider request.",
                retryable=False,
            )
            raise YouTubeUnknownOutcomeError(error)
        item = items[0]
        if not isinstance(item, dict):
            raise _make_exception(
                "provider",
                "invalid_status_response",
                "YouTube returned an invalid video status response.",
                retryable=False,
            )
        status = item.get("status") if isinstance(item.get("status"), dict) else {}
        processing = item.get("processingDetails") if isinstance(item.get("processingDetails"), dict) else {}
        upload_status = _safe_text(status.get("uploadStatus"), "unknown")
        processing_status = _normalized_processing_status(status, processing)
        failure_reason = _optional_safe_text(status.get("failureReason")) or _optional_safe_text(
            processing.get("processingFailureReason")
        )
        rejection_reason = _optional_safe_text(status.get("rejectionReason"))
        error = _processing_error(processing_status, failure_reason, rejection_reason)
        publish_at = _optional_datetime(status.get("publishAt"))

        returned_id = _safe_text(item.get("id"), video_id)
        return YouTubeVideoStatus(
            video_id=returned_id,
            upload_status=upload_status,
            processing_status=processing_status,
            privacy_status=_optional_safe_text(status.get("privacyStatus")),
            publish_at=publish_at,
            failure_reason=failure_reason,
            rejection_reason=rejection_reason,
            error=error,
        )

    status = poll_status
    poll = poll_status
    poll_video = poll_status

    def get_account_snapshot(self) -> AccountSnapshot:
        """Return the OAuth identity backing this client."""
        try:
            payload = (
                self.service.channels()
                .list(
                    part="snippet",
                    mine=True,
                )
                .execute()
            )
        except Exception as exc:
            raise _normalize_provider_error(exc, mutation=False) from None

        items = payload.get("items") if isinstance(payload, dict) else None
        if not isinstance(items, list) or len(items) != 1 or not isinstance(items[0], dict):
            raise _make_exception(
                "authorization",
                "channel_identity_unavailable",
                "The injected OAuth identity does not expose exactly one YouTube channel.",
                retryable=False,
            )
        item = items[0]
        snippet = item.get("snippet") if isinstance(item.get("snippet"), dict) else {}
        channel_id = _safe_text(item.get("id"), "")
        channel_title = _safe_text(snippet.get("title"), "")
        if not channel_id or not channel_title:
            raise _make_exception(
                "authorization",
                "channel_identity_invalid",
                "YouTube did not return a usable channel identity.",
                retryable=False,
            )
        return AccountSnapshot(channel_id=channel_id, channel_title=channel_title)

    identity = get_account_snapshot
    capabilities = get_account_snapshot

    def poll_result(self, video_id: str) -> PlatformPublishResult:
        """Convert a normalized video status to the publishing result contract."""
        return self.result_from_status(self.poll_status(video_id))

    @staticmethod
    def result_from_status(status: YouTubeVideoStatus) -> PlatformPublishResult:
        """Convert a normalized status without performing provider I/O."""
        if status.processing_status == "succeeded":
            operation_status = "scheduled" if status.publish_at is not None else "published"
            return PlatformPublishResult(
                operation_status=operation_status,
                processing_status="succeeded",
                platform_post_id=status.video_id,
                published_url=f"https://www.youtube.com/watch?v={status.video_id}",
            )
        if status.processing_status in {"failed", "terminated", "rejected"}:
            return PlatformPublishResult(
                operation_status="failed_permanent",
                processing_status=status.processing_status,
                platform_post_id=status.video_id,
                error=status.error,
            )
        return PlatformPublishResult(
            operation_status=("transferring" if status.processing_status in {"pending", "uploading"} else "processing"),
            processing_status=status.processing_status,
            platform_post_id=status.video_id,
        )

    def set_thumbnail(
        self,
        video_id: str,
        thumbnail_path: str | os.PathLike[str],
        *,
        status: YouTubeVideoStatus | None = None,
        mime_type: str | None = None,
    ) -> bool:
        """Set a custom thumbnail, first proving that processing succeeded."""
        video_id = _required_identifier(video_id, "video_id")
        path = _local_file(thumbnail_path, description="thumbnail")
        current = status or self.poll_status(video_id)
        if current.processing_status != "succeeded":
            raise _make_exception(
                "validation",
                "thumbnail_before_processing_success",
                "A custom thumbnail can only be uploaded after video processing succeeds.",
                retryable=False,
            )
        if current.video_id != video_id:
            raise _make_exception(
                "validation",
                "thumbnail_video_mismatch",
                "The supplied processing status belongs to a different video.",
                retryable=False,
            )
        kwargs: dict[str, Any] = {"resumable": False}
        if mime_type is not None:
            kwargs["mimetype"] = mime_type
        media_body = self._media_upload_factory(str(path), **kwargs)
        try:
            self.service.thumbnails().set(videoId=video_id, media_body=media_body).execute()
        except Exception as exc:
            raise _normalize_provider_error(exc, mutation=True) from None
        return True

    upload_thumbnail = set_thumbnail

    def _active_upload(self, session_ref: str) -> _UploadSession:
        session = self._uploads.get(session_ref)
        if session is None:
            raise _make_exception(
                "validation",
                "upload_session_unavailable",
                "The in-memory resumable request for this sanitized session is unavailable.",
                retryable=False,
            )
        return session

    def _new_resumable_request(
        self,
        config: YouTubePublishConfig,
        path: Path,
        *,
        mime_type: str,
        chunk_bytes: int | None = None,
    ) -> Any:
        upload_kwargs: dict[str, Any] = {
            "mimetype": mime_type,
            "resumable": True,
        }
        if chunk_bytes is not None:
            upload_kwargs["chunksize"] = chunk_bytes
        media_body = self._media_upload_factory(str(path), **upload_kwargs)
        try:
            return self.service.videos().insert(
                part="snippet,status,paidProductPlacementDetails",
                body=_video_body(config),
                media_body=media_body,
                notifySubscribers=config.notify_subscribers,
            )
        except Exception as exc:
            raise _normalize_provider_error(exc, mutation=True) from None

    def _state_for(self, session: YouTubeUploadState | str) -> YouTubeUploadState:
        session_ref = session.session_ref if isinstance(session, YouTubeUploadState) else str(session)
        return self._active_upload(session_ref).state


def normalize_youtube_error(
    error: Exception,
    *,
    unknown_outcome: bool = False,
) -> PublishingError:
    """Return a publishing exception with sanitized, classifiable provider details."""
    return _normalize_provider_error(error, mutation=unknown_outcome)


def _normalize_provider_error(error: Exception, *, mutation: bool) -> PublishingError:
    if isinstance(error, PublishingError) and getattr(error, "error", None) is not None:
        return error

    status_code, reason = _http_error_details(error)
    category, retryable = _classify_provider_failure(status_code, reason, error)
    if mutation and _is_network_error(error):
        return _make_exception(
            "unknown_outcome",
            "network_outcome_unknown",
            "The provider response was lost; reconcile the operation before retrying.",
            retryable=False,
            exception_type=YouTubeUnknownOutcomeError,
            cause_category="network",
        )
    if category == "quota":
        code = "quota_exceeded"
        message = "YouTube API quota was exceeded; retry according to the quota policy."
    elif category == "rate_limit":
        code = "rate_limit"
        message = "YouTube API rate limit was reached."
    elif category == "network":
        code = "network_error"
        message = "The YouTube API network request failed."
    elif category == "timeout":
        code = "timeout"
        message = "The YouTube API request timed out."
    elif category == "authentication":
        code = "authentication_error"
        message = "YouTube rejected the injected OAuth credentials."
    elif category == "authorization":
        code = "authorization_error"
        message = "The injected OAuth identity is not authorized for this YouTube operation."
    elif status_code is not None and status_code >= 500:
        code = f"http_{status_code}"
        message = "YouTube encountered a server-side failure."
    else:
        code = reason or (f"http_{status_code}" if status_code is not None else "provider_error")
        message = "The YouTube API rejected the request."
    return _make_exception(
        category,
        code,
        message,
        retryable=retryable,
    )


def _classify_provider_failure(
    status_code: int | None,
    reason: str | None,
    error: Exception,
) -> tuple[str, bool]:
    reason_key = (reason or "").lower()
    if status_code == 429 or reason_key in {"ratelimitexceeded", "userratelimitexceeded"}:
        return "rate_limit", True
    if "quota" in reason_key or reason_key in {
        "dailylimitexceeded",
        "dailylimitexceededunreg",
    }:
        return "quota", True
    if _is_timeout(error):
        return "timeout", True
    if _is_network_error(error):
        return "network", True
    if status_code == 401:
        return "authentication", False
    if status_code == 403:
        return "authorization", False
    if status_code is not None and 500 <= status_code <= 599:
        return "provider", True
    if status_code in {408, 425}:
        return "timeout", True
    if status_code in {400, 404, 410, 422}:
        return "validation", False
    return "provider", False


def _http_error_details(error: Exception) -> tuple[int | None, str | None]:
    response = getattr(error, "resp", None)
    raw_status = getattr(response, "status", None)
    if raw_status is None:
        raw_status = getattr(error, "status_code", None)
    try:
        status_code = int(raw_status) if raw_status is not None else None
    except (TypeError, ValueError):
        status_code = None

    content = getattr(error, "content", None)
    if content:
        if isinstance(content, bytes):
            content = content.decode("utf-8", errors="replace")
        try:
            payload = json.loads(content)
            details = payload.get("error", payload)
            errors = details.get("errors") if isinstance(details, dict) else None
            if isinstance(errors, list) and errors:
                reason = errors[0].get("reason") if isinstance(errors[0], dict) else None
                if isinstance(reason, str):
                    return status_code, _safe_code(reason)
            reason = details.get("status") if isinstance(details, dict) else None
            if isinstance(reason, str):
                return status_code, _safe_code(reason)
        except (AttributeError, TypeError, ValueError, json.JSONDecodeError):
            pass
    reason = getattr(error, "reason", None)
    return status_code, _safe_code(reason) if isinstance(reason, str) else None


def _video_body(config: YouTubePublishConfig) -> dict[str, Any]:
    status: dict[str, Any] = {
        "privacyStatus": config.privacy,
        "selfDeclaredMadeForKids": config.self_declared_made_for_kids,
        "containsSyntheticMedia": config.contains_synthetic_media,
    }
    if config.scheduled_at is not None:
        status["publishAt"] = config.scheduled_at.isoformat().replace("+00:00", "Z")
    return {
        "snippet": {
            "title": config.title,
            "description": config.description,
            "tags": list(config.tags),
            "categoryId": config.category_id,
        },
        "status": status,
        "paidProductPlacementDetails": {
            "hasPaidProductPlacement": config.paid_product_placement,
        },
    }


def _normalized_processing_status(
    status: dict[str, Any],
    processing: dict[str, Any],
) -> str:
    processing_status = str(processing.get("processingStatus") or "").lower()
    upload_status = str(status.get("uploadStatus") or "").lower()
    if processing_status == "succeeded" or upload_status == "processed":
        return "succeeded"
    if processing_status == "terminated" or upload_status == "deleted":
        return "terminated"
    if processing_status == "failed" or upload_status == "failed" or status.get("failureReason"):
        return "failed"
    if upload_status == "rejected" or status.get("rejectionReason"):
        return "rejected"
    if processing_status == "processing" or upload_status == "uploaded":
        return "processing"
    if upload_status == "uploading":
        return "uploading"
    return "pending"


def _processing_error(
    processing_status: str,
    failure_reason: str | None,
    rejection_reason: str | None,
) -> PublishError | None:
    if processing_status not in {"failed", "terminated", "rejected"}:
        return None
    reason = rejection_reason or failure_reason or f"processing_{processing_status}"
    category = "media" if processing_status in {"failed", "terminated", "rejected"} else "provider"
    return PublishError(
        category=category,
        code=_safe_code(reason),
        message={
            "failed": "YouTube could not process the uploaded video.",
            "terminated": "YouTube terminated video processing.",
            "rejected": "YouTube rejected the uploaded video.",
        }[processing_status],
        retryable=False,
    )


def _make_exception(
    category: str,
    code: str,
    message: str,
    *,
    retryable: bool,
    exception_type: type[PublishingError] | None = None,
    cause_category: str | None = None,
) -> PublishingError:
    sanitized = PublishError(
        category=category,
        code=_safe_code(code),
        message=_sanitize_message(message),
        retryable=retryable,
    )
    exception_class = exception_type
    if exception_class is None:
        if category == "unknown_outcome":
            exception_class = YouTubeUnknownOutcomeError
        else:
            exception_class = YouTubeRetryableError if retryable else YouTubePermanentError
    return exception_class(sanitized, cause_category)


def _progress_bytes(progress: Any, fallback: int) -> int:
    value = getattr(progress, "resumable_progress", None)
    if value is None:
        value = getattr(progress, "progress", fallback)
    try:
        return max(int(value), fallback)
    except (TypeError, ValueError):
        return fallback


def _local_file(path: str | os.PathLike[str], *, description: str) -> Path:
    if isinstance(path, (bytes, bytearray, memoryview)):
        raise TypeError(f"{description} must be supplied as a local path, not bytes")
    try:
        local = Path(path)
    except TypeError as exc:
        raise TypeError(f"{description} must be a local path") from exc
    if not local.is_file():
        raise ValueError(f"{description} local path is not a file")
    return local


def _one_chunk_size(chunksize: int | None, chunk_size: int | None) -> int | None:
    if chunksize is not None and chunk_size is not None and chunksize != chunk_size:
        raise ValueError("chunksize and chunk_size disagree")
    value = chunksize if chunksize is not None else chunk_size
    if value is not None and (isinstance(value, bool) or not isinstance(value, int) or value <= 0):
        raise ValueError("chunk size must be a positive integer")
    return value


def _state_identifier(value: Any) -> str:
    return str(value) if value is not None else ""


def _required_identifier(value: Any, name: str) -> str:
    identifier = _state_identifier(value).strip()
    if not identifier:
        raise _make_exception(
            "validation",
            f"invalid_{name}",
            f"A non-blank {name} is required.",
            retryable=False,
        )
    return identifier


def _nonblank_provider_string(value: Any, name: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,200}", value.strip()):
        raise _make_exception(
            "unknown_outcome",
            f"missing_{name.replace(' ', '_')}",
            f"YouTube did not return a usable {name}; reconcile before retrying.",
            retryable=False,
        )
    return value.strip()


def _safe_text(value: Any, default: str) -> str:
    if not isinstance(value, str) or not value.strip():
        return default
    return _sanitize_message(value.strip())[:200]


def _optional_safe_text(value: Any) -> str | None:
    if not isinstance(value, str) or not value.strip():
        return None
    return _sanitize_message(value.strip())[:200]


def _safe_code(value: Any) -> str:
    text = _REDACT_URL.sub("", str(value or "provider_error"))
    text = _REDACT_SECRET.sub("", text).strip()
    text = re.sub(r"[^A-Za-z0-9_.:-]+", "_", text)
    return text[:120] or "provider_error"


def _sanitize_message(value: str) -> str:
    return _REDACT_SECRET.sub("[REDACTED]", _REDACT_URL.sub("[REDACTED]", value)).strip() or (
        "The YouTube API request failed."
    )


def _is_timeout(error: Exception) -> bool:
    return isinstance(error, TimeoutError) or "timeout" in type(error).__name__.lower()


def _is_network_error(error: Exception) -> bool:
    network_names = {
        "TransportError",
        "ConnectionResetError",
        "ServerNotFoundError",
        "SocketTimeout",
        "ReadTimeout",
        "ConnectTimeout",
    }
    return (
        isinstance(error, (ConnectionError, OSError))
        or type(error).__name__ in network_names
        or error.__class__.__module__.startswith(("httplib2", "socket"))
    )


def _optional_datetime(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    parsed = value.strip()
    try:
        result = datetime.fromisoformat(parsed.replace("Z", "+00:00"))
    except ValueError:
        return None
    return result if result.tzinfo is not None else result.replace(tzinfo=UTC)
