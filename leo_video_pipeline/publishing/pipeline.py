"""Independent LangGraph workflow for publishing committed video artifacts."""

from __future__ import annotations

import hashlib
import math
import operator
import shutil
import tempfile
from collections.abc import Callable, Generator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Annotated, Any, Protocol, TypedDict

from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph

from storage.base import ArtifactStore
from storage.publishing import PublishAuditEvent, PublishRecord, PublishStore

from .credentials import PublishingCredentials
from .errors import (
    InvalidPublishingArtifactError,
    InvalidPublishingScheduleError,
    PermanentPublishingError,
    PublishingError,
    UnknownOutcomeError,
)
from .media import (
    FFprobeMediaProbe,
    MediaProbe,
    ProbedMedia,
    inspect_thumbnail,
    validate_youtube_shorts_media,
)
from .models import (
    AccountSnapshot,
    PublishError,
    ThumbnailApproval,
    YouTubeUploadState,
    YouTubeVideoStatus,
)
from .ports import CredentialStore
from .youtube import YouTubeAdapter


class VideoToSocialState(TypedDict, total=False):
    """Checkpoint-safe publishing progress; operational truth remains in the store."""

    publishing_record_id: str
    job_id: str
    platform: str
    publishing_revision: int
    done: Annotated[list[str], operator.add]
    phase: str
    uploaded_bytes: int
    chunks_uploaded: int


class PublishAdapter(Protocol):
    """Operations used by the publishing graph after client construction."""

    def get_account_snapshot(self) -> AccountSnapshot: ...

    def initialize_upload(self, config: Any, video_path: Path, *, mime_type: str) -> YouTubeUploadState: ...

    def upload(self, session: YouTubeUploadState | str) -> YouTubeUploadState: ...

    def poll_status(self, video_id: str) -> YouTubeVideoStatus: ...

    def set_thumbnail(
        self,
        video_id: str,
        thumbnail_path: Path,
        *,
        status: YouTubeVideoStatus | None = None,
        mime_type: str | None = None,
    ) -> bool: ...


AdapterFactory = Callable[[PublishingCredentials], PublishAdapter]


def default_youtube_adapter_factory(credentials: PublishingCredentials) -> PublishAdapter:
    """Construct an authorized YouTube client without contacting a credential network."""
    expiry = credentials.expires_at
    google_credentials = Credentials(
        token=credentials.access_token,
        refresh_token=credentials.refresh_token,
        client_id=credentials.client_id,
        client_secret=credentials.client_secret,
        token_uri=credentials.token_uri,
        expiry=expiry.astimezone(UTC).replace(tzinfo=None) if expiry is not None else None,
    )
    service = build(
        "youtube",
        "v3",
        credentials=google_credentials,
        cache_discovery=False,
        static_discovery=True,
    )
    return YouTubeAdapter(service)


@dataclass
class _RunContext:
    record: PublishRecord
    video_path: Path
    thumbnail_path: Path | None = None
    adapter: PublishAdapter | None = None
    identity: AccountSnapshot | None = None
    upload_state: YouTubeUploadState | None = None
    video_status: YouTubeVideoStatus | None = None


class VideoToSocialPipeline:
    """Publishing graph with record-backed transitions and a distinct checkpoint thread."""

    NODE_NAMES = (
        "prepare_input",
        "preflight_media",
        "load_capabilities",
        "await_approval",
        "initialize_operation",
        "transfer_media",
        "poll_status",
        "apply_followup",
        "complete",
    )

    def __init__(
        self,
        store: PublishStore,
        credential_store: CredentialStore,
        artifact_store: ArtifactStore | None = None,
        *,
        adapter_factory: AdapterFactory = default_youtube_adapter_factory,
        media_probe: MediaProbe | None = None,
        materialization_root: str | Path | None = None,
        max_provider_attempts: int = 10,
        retry_backoff_seconds: float = 1.0,
        retry_backoff_multiplier: float = 2.0,
        retry_max_backoff_seconds: float = 300.0,
    ) -> None:
        if (
            isinstance(max_provider_attempts, bool)
            or max_provider_attempts < 1
        ):
            raise ValueError("max_provider_attempts must be a positive integer")
        if retry_backoff_seconds < 0:
            raise ValueError("retry_backoff_seconds cannot be negative")
        if retry_backoff_multiplier < 1:
            raise ValueError("retry_backoff_multiplier must be at least 1")
        if retry_max_backoff_seconds < 0:
            raise ValueError("retry_max_backoff_seconds cannot be negative")
        self.store = store
        self.credential_store = credential_store
        self.artifact_store = artifact_store
        self.adapter_factory = adapter_factory
        self.media_probe = media_probe or FFprobeMediaProbe()
        self.materialization_root = Path(
            materialization_root or Path.cwd() / ".publishing-media"
        ).resolve()
        self.max_provider_attempts = int(max_provider_attempts)
        self.retry_backoff_seconds = float(retry_backoff_seconds)
        self.retry_backoff_multiplier = float(retry_backoff_multiplier)
        self.retry_max_backoff_seconds = float(retry_max_backoff_seconds)
        self._context: _RunContext | None = None
        self._active_adapters: dict[str, PublishAdapter] = {}

    @staticmethod
    def checkpoint_thread_id(publishing_record_id: str) -> str:
        return f"publish:{publishing_record_id}"

    def build_graph(
        self,
        checkpointer: BaseCheckpointSaver | None = None,
    ) -> CompiledStateGraph:
        graph = StateGraph(VideoToSocialState)
        graph.add_node("prepare_input", self._prepare_input)
        graph.add_node("preflight_media", self._preflight_media)
        graph.add_node("load_capabilities", self._load_capabilities)
        graph.add_node("await_approval", self._await_approval)
        graph.add_node("initialize_operation", self._initialize_operation)
        graph.add_node("transfer_media", self._transfer_media)
        graph.add_node("poll_status", self._poll_status)
        graph.add_node("apply_followup", self._apply_followup)
        graph.add_node("complete", self._complete)
        for source, target in zip(
            (START, *self.NODE_NAMES),
            (*self.NODE_NAMES, END),
        ):
            graph.add_edge(source, target)
        return graph.compile(checkpointer=checkpointer, name="video-to-social-publishing")

    def run(
        self,
        record: PublishRecord | str,
        checkpointer: BaseCheckpointSaver | None = None,
        *,
        resume: bool = True,
    ) -> PublishRecord:
        """Run or resume this record under its isolated publishing checkpoint."""
        current = self._coerce_record(record)
        if current.platform_post_id is not None and current.upload_session_ref is not None:
            self.store.delete_upload_session(current.upload_session_ref)
        graph = self.build_graph(checkpointer)
        config = {
            "configurable": {
                "thread_id": self.checkpoint_thread_id(current.publishing_record_id),
            }
        }
        initial: VideoToSocialState = {
            "publishing_record_id": current.publishing_record_id,
            "job_id": current.job_id,
            "platform": current.platform,
            "publishing_revision": current.publishing_revision,
            "done": [],
        }
        snapshot = graph.get_state(config)
        resume_existing = (
            resume
            and bool(snapshot.values)
            and bool(snapshot.next)
            and snapshot.values.get("publishing_record_id") == current.publishing_record_id
        )
        try:
            with self._materialized_context(current) as context:
                self._context = context
                graph.invoke(None if resume_existing else initial, config, durability="sync")
        except InvalidPublishingArtifactError as error:
            self._fail(current, error, phase="prepare_input")
        finally:
            self._context = None
        return self._record(current.publishing_record_id)

    def resume(
        self,
        record: PublishRecord | str,
        checkpointer: BaseCheckpointSaver | None = None,
    ) -> PublishRecord:
        """Resume a partial graph invocation, or start one when no checkpoint exists."""
        return self.run(record, checkpointer, resume=True)

    def _prepare_input(self, state: VideoToSocialState) -> VideoToSocialState:
        context = self._require_context()
        record = self._refresh(context)
        if self._media_work_is_finished(record):
            return self._node_progress("prepare_input", state)
        try:
            size = context.video_path.stat().st_size
            if size != record.plan.artifact_size:
                raise InvalidPublishingArtifactError(
                    "Publishing artifact size differs from the approved handoff"
                )
            digest = self._fingerprint(context.video_path)
            if digest != record.plan.artifact_sha256:
                raise InvalidPublishingArtifactError(
                    "Publishing artifact digest differs from the approved handoff"
                )
        except OSError as error:
            self._fail(
                record,
                InvalidPublishingArtifactError("Publishing artifact is not readable"),
                phase="prepare_input",
                cause=error,
            )
        except PublishingError as error:
            self._fail(record, error, phase="prepare_input")
        return self._node_progress("prepare_input", state)

    def _preflight_media(self, state: VideoToSocialState) -> VideoToSocialState:
        context = self._require_context()
        record = self._refresh(context)
        if self._media_work_is_finished(record) or self._is_terminal_failure(record):
            return self._node_progress("preflight_media", state)
        try:
            media = self.media_probe.probe(context.video_path)
            inspected = self._coerce_media(media)
            mime_type = validate_youtube_shorts_media(
                inspected,
                size_bytes=record.plan.artifact_size,
            )
            expected = record.plan.video
            if (
                mime_type != expected.mime_type
                or inspected.width != expected.width
                or inspected.height != expected.height
                or inspected.video_codec != expected.video_codec
                or inspected.audio_codec != expected.audio_codec
                or not math.isclose(inspected.duration_seconds, expected.duration_seconds, abs_tol=0.25)
                or not math.isclose(inspected.fps, expected.fps, rel_tol=0.001)
            ):
                raise InvalidPublishingArtifactError(
                    "Probed publishing media no longer matches the approved handoff"
                )
        except PublishingError as error:
            self._fail(record, error, phase="preflight_media")
        except Exception as error:
            self._fail(
                record,
                InvalidPublishingArtifactError("Publishing media preflight failed"),
                phase="preflight_media",
                cause=error,
            )
        return self._node_progress("preflight_media", state)

    def _load_capabilities(self, state: VideoToSocialState) -> VideoToSocialState:
        context = self._require_context()
        record = self._refresh(context)
        if record.operation_status == "completed" or self._is_terminal_failure(record):
            return self._node_progress("load_capabilities", state)
        try:
            adapter = self._ensure_adapter(context, record)
            identity = adapter.get_account_snapshot()
            context.identity = identity
            approved_snapshot = record.account_snapshot
            if approved_snapshot is not None and approved_snapshot != identity:
                raise PermanentPublishingError(
                    "The approved YouTube account no longer matches the active credential"
                )
        except PublishingError as error:
            self._fail(record, error, phase="load_capabilities")
        except Exception as error:
            self._fail(
                record,
                PermanentPublishingError(
                    "Could not determine the active YouTube publishing account"
                ),
                phase="load_capabilities",
                cause=error,
            )
        return self._node_progress("load_capabilities", state)

    def _await_approval(self, state: VideoToSocialState) -> VideoToSocialState:
        context = self._require_context()
        record = self._refresh(context)
        if record.operation_status == "completed" or self._is_terminal_failure(record):
            return self._node_progress("await_approval", state)
        if record.approval_status == "approved":
            return self._node_progress("await_approval", state)
        if record.operation_status == "awaiting_approval":
            return self._node_progress("await_approval", state)
        if record.operation_status != "planned":
            return self._node_progress("await_approval", state)
        if context.identity is None:
            try:
                context.identity = self._ensure_adapter(
                    context, record
                ).get_account_snapshot()
            except Exception as error:
                self._fail(record, error, phase="await_approval")
                return self._node_progress("await_approval", state)
        try:
            thumbnail_approval = self._approved_thumbnail(context.thumbnail_path, record)
        except InvalidPublishingArtifactError as error:
            self._fail(record, error, phase="await_approval")
            return self._node_progress("await_approval", state)
        self._approve_record(
            record,
            context.identity,
            actor_ref="system:auto-approval",
            consent_version="no-approval-required",
            thumbnail_approval=thumbnail_approval,
        )
        context.record = self._record(record.publishing_record_id)
        return self._node_progress("await_approval", state)

    def _initialize_operation(self, state: VideoToSocialState) -> VideoToSocialState:
        context = self._require_context()
        record = self._refresh(context)
        if record.platform_post_id is not None and record.upload_session_ref is not None:
            self.store.delete_upload_session(record.upload_session_ref)
        if (
            record.platform_post_id is not None
            or record.approval_status != "approved"
            or self._is_terminal_failure(record)
            or record.operation_status == "completed"
        ):
            return self._node_progress("initialize_operation", state)
        if record.upload_session_ref is not None:
            payload = self.store.load_upload_session(record.upload_session_ref)
            try:
                adapter = self._ensure_adapter(context, record)
                restorer = getattr(adapter, "restore_upload", None)
                if payload is not None and callable(restorer):
                    context.upload_state = restorer(
                        record.plan.config,
                        context.video_path,
                        payload,
                        mime_type=record.plan.video.mime_type,
                    )
                elif payload is None:
                    raise UnknownOutcomeError(
                        "An active upload session cannot be reconstructed safely"
                    )
                else:
                    state_loader = getattr(adapter, "upload_state", None)
                    if state_loader is None:
                        raise UnknownOutcomeError(
                            "An active upload session cannot be reconstructed safely"
                        )
                    context.upload_state = state_loader(record.upload_session_ref)
                if context.upload_state.session_ref != record.upload_session_ref:
                    raise UnknownOutcomeError(
                        "The persisted upload session does not match the publishing record"
                    )
            except Exception as error:
                self._fail(
                    record,
                    error,
                    phase="initialize_operation",
                    unknown=True,
                )
            return self._node_progress("initialize_operation", state)
        scheduled_at = record.plan.config.scheduled_at
        if scheduled_at is not None and scheduled_at <= datetime.now(UTC):
            self._fail(
                record,
                InvalidPublishingScheduleError(
                    "The publishing schedule must still be in the future"
                ),
                phase="initialize_operation",
            )
            return self._node_progress("initialize_operation", state)
        started = self._provider_attempt(
            record,
            operation_status="starting_remote_operation",
            event_type="upload_initialization_started",
        )
        if started is None:
            return self._node_progress("initialize_operation", state)
        adapter = self._ensure_adapter(context, started)
        try:
            upload = adapter.initialize_upload(
                started.plan.config,
                context.video_path,
                mime_type=started.plan.video.mime_type,
            )
        except Exception as error:
            self._fail(
                started,
                error,
                phase="initialize_operation",
                mutation=True,
            )
            return self._node_progress("initialize_operation", state)
        context.upload_state = upload
        payload = self._serialized_upload_session(adapter, upload)
        transferring = self._set_record(
            started,
            upload_session_ref=upload.session_ref,
            operation_status="transferring",
            event_type="upload_initialized",
            from_status=started.operation_status,
            upload_session_payload=payload,
        )
        context.record = transferring
        return self._node_progress("initialize_operation", state)

    def _transfer_media(self, state: VideoToSocialState) -> VideoToSocialState:
        context = self._require_context()
        record = self._refresh(context)
        if (
            record.platform_post_id is not None
            or record.approval_status != "approved"
            or self._is_terminal_failure(record)
            or record.operation_status == "completed"
        ):
            return self._node_progress("transfer_media", state)
        upload = context.upload_state
        if upload is None:
            self._fail(
                record,
                UnknownOutcomeError("The in-process upload request is unavailable"),
                phase="transfer_media",
                unknown=True,
            )
            return self._node_progress("transfer_media", state)
        attempted = self._provider_attempt(
            record,
            event_type="upload_transfer_started",
        )
        if attempted is None:
            return self._node_progress("transfer_media", state)
        adapter = self._ensure_adapter(context, attempted)
        next_chunk = getattr(adapter, "transfer_next_chunk", None)
        if callable(next_chunk):
            completed = upload
            progress_record = attempted
            while completed.status != "complete":
                try:
                    completed = next_chunk(completed)
                except Exception as error:
                    self._fail(progress_record, error, phase="transfer_media", mutation=True)
                    return self._node_progress("transfer_media", state)
                payload = self._serialized_upload_session(adapter, completed)
                final_chunk = completed.status == "complete"
                if final_chunk and completed.video_id is None:
                    raise InvalidPublishingArtifactError(
                        "YouTube upload finished without a usable video identifier"
                    )
                if final_chunk:
                    progress_record = self._set_record(
                        progress_record,
                        platform_post_id=completed.video_id,
                        upload_session_ref=completed.session_ref,
                        processing_status="uploading",
                        operation_status="processing",
                        event_type="upload_transferred",
                        from_status=progress_record.operation_status,
                        context_ref=completed.video_id,
                        upload_session_payload=payload,
                    )
                else:
                    progress_record = self._set_record(
                        progress_record,
                        upload_session_ref=completed.session_ref,
                        operation_status="transferring",
                        event_type="upload_chunk_transferred",
                        from_status=progress_record.operation_status,
                        upload_session_payload=payload,
                    )
                context.record = progress_record
                context.upload_state = completed
        else:
            try:
                completed = adapter.upload(upload)
                if completed.status != "complete" or completed.video_id is None:
                    raise InvalidPublishingArtifactError(
                        "YouTube upload finished without a usable video identifier"
                    )
            except Exception as error:
                self._fail(attempted, error, phase="transfer_media", mutation=True)
                return self._node_progress("transfer_media", state)
            payload = self._serialized_upload_session(adapter, completed)
            progress_record = self._set_record(
                attempted,
                platform_post_id=completed.video_id,
                upload_session_ref=completed.session_ref,
                processing_status="uploading",
                operation_status="processing",
                event_type="upload_transferred",
                from_status=attempted.operation_status,
                context_ref=completed.video_id,
                upload_session_payload=payload,
            )
        transferred = progress_record
        if record.upload_session_ref is not None:
            self.store.delete_upload_session(record.upload_session_ref)
        context.record = transferred
        context.upload_state = completed
        return {
            **self._node_progress("transfer_media", state),
            "uploaded_bytes": completed.uploaded_bytes,
            "chunks_uploaded": completed.chunks_uploaded,
        }

    def _poll_status(self, state: VideoToSocialState) -> VideoToSocialState:
        context = self._require_context()
        record = self._refresh(context)
        if (
            record.platform_post_id is None
            or self._is_terminal_failure(record)
            or record.operation_status == "completed"
        ):
            return self._node_progress("poll_status", state)
        attempted = self._provider_attempt(
            record,
            event_type="processing_poll_started",
        )
        if attempted is None:
            return self._node_progress("poll_status", state)
        adapter = self._ensure_adapter(context, attempted)
        try:
            status = adapter.poll_status(record.platform_post_id)
        except Exception as error:
            self._fail(attempted, error, phase="poll_status")
            return self._node_progress("poll_status", state)
        context.video_status = status
        if status.processing_status == "succeeded":
            operation_status = "scheduled" if status.publish_at is not None else "published"
            error = None
        elif status.processing_status in {"failed", "terminated", "rejected"}:
            operation_status = "failed_permanent"
            error = status.error
        else:
            operation_status = (
                "transferring" if status.processing_status == "uploading" else "processing"
            )
            error = None
        published_url = (
            f"https://www.youtube.com/watch?v={status.video_id}"
            if status.processing_status == "succeeded"
            else None
        )
        polled = self._set_record(
            attempted,
            platform_post_id=status.video_id,
            processing_status=status.processing_status,
            published_url=published_url,
            operation_status=operation_status,
            error=error,
            event_type="processing_polled",
            from_status=record.operation_status,
        )
        context.record = polled
        return self._node_progress("poll_status", state)

    def _apply_followup(self, state: VideoToSocialState) -> VideoToSocialState:
        context = self._require_context()
        record = self._refresh(context)
        if (
            self._is_terminal_failure(record)
            or record.operation_status == "completed"
            or record.thumbnail_applied
            or record.plan.config.thumbnail is None
            or record.platform_post_id is None
            or record.processing_status != "succeeded"
        ):
            return self._node_progress("apply_followup", state)
        if context.thumbnail_path is None:
            self._fail(
                record,
                InvalidPublishingArtifactError("The configured thumbnail is unavailable"),
                phase="apply_followup",
            )
            return self._node_progress("apply_followup", state)
        approval = record.plan.thumbnail_approval
        if approval is None:
            self._fail(
                record,
                InvalidPublishingArtifactError(
                    "The configured thumbnail was not bound during approval"
                ),
                phase="apply_followup",
            )
            return self._node_progress("apply_followup", state)
        try:
            current_approval = inspect_thumbnail(context.thumbnail_path)
        except InvalidPublishingArtifactError as error:
            self._fail(record, error, phase="apply_followup")
            return self._node_progress("apply_followup", state)
        if current_approval != approval:
            self._fail(
                record,
                InvalidPublishingArtifactError(
                    "The thumbnail no longer matches the approved bytes and metadata"
                ),
                phase="apply_followup",
            )
            return self._node_progress("apply_followup", state)
        adapter = self._ensure_adapter(context, record)
        try:
            status = context.video_status or adapter.poll_status(record.platform_post_id)
            if status.processing_status != "succeeded":
                return self._node_progress("apply_followup", state)
            adapter.set_thumbnail(
                record.platform_post_id,
                context.thumbnail_path,
                status=status,
                mime_type=approval.mime_type,
            )
        except Exception as error:
            self._fail(record, error, phase="apply_followup", mutation=True)
            return self._node_progress("apply_followup", state)
        updated = self._set_record(
            record,
            thumbnail_applied=True,
            event_type="thumbnail_applied",
            from_status=record.operation_status,
            context_ref=record.platform_post_id,
        )
        context.record = updated
        return self._node_progress("apply_followup", state)

    def _complete(self, state: VideoToSocialState) -> VideoToSocialState:
        context = self._require_context()
        record = self._refresh(context)
        if self._is_terminal_failure(record) or record.operation_status == "completed":
            return self._node_progress("complete", state)
        thumbnail_pending = (
            record.plan.config.thumbnail is not None and not record.thumbnail_applied
        )
        if record.operation_status in {"scheduled", "published"} and not thumbnail_pending:
            completed = self._set_status(
                record,
                "completed",
                completed_at=datetime.now(UTC),
                event_type="publish_completed",
                from_status=record.operation_status,
            )
            context.record = completed
            self._active_adapters.pop(record.publishing_record_id, None)
        return self._node_progress("complete", state)

    def _ensure_adapter(
        self,
        context: _RunContext,
        record: PublishRecord,
    ) -> PublishAdapter:
        if context.adapter is None:
            cached = self._active_adapters.get(record.publishing_record_id)
            if cached is not None:
                context.adapter = cached
            else:
                credentials = self.credential_store.resolve(
                    record.plan.config.credentials_ref
                )
                context.adapter = self.adapter_factory(credentials)
                self._active_adapters[record.publishing_record_id] = context.adapter
        return context.adapter

    def _approve_record(
        self,
        record: PublishRecord,
        account: AccountSnapshot,
        *,
        actor_ref: str,
        consent_version: str,
        thumbnail_approval: ThumbnailApproval | None,
    ) -> PublishRecord:
        approved = self._set_status(
            record,
            "approved",
            approval_status="approved",
            account_snapshot=account,
            thumbnail_approval=thumbnail_approval,
            error=None,
            event_type="approval_granted",
            from_status=record.operation_status,
            actor_ref=actor_ref,
            consent_version=consent_version,
        )
        return approved

    def _fail(
        self,
        record: PublishRecord,
        error: Exception,
        *,
        phase: str,
        mutation: bool = False,
        unknown: bool = False,
        cause: Exception | None = None,
    ) -> PublishRecord:
        del cause
        if isinstance(error, UnknownOutcomeError) or unknown or (
            mutation and isinstance(error, (ConnectionError, TimeoutError, OSError))
        ):
            status = "awaiting_manual_reconciliation"
            details = self._publish_error(error, category="unknown_outcome", retryable=False)
        elif isinstance(error, PublishingError) and getattr(error, "retryable", False):
            status = "waiting_retry"
            details = self._publish_error(error, retryable=True)
        elif isinstance(error, PermanentPublishingError) or isinstance(
            error, InvalidPublishingArtifactError
        ):
            status = "failed_permanent"
            details = self._publish_error(error, retryable=False)
        else:
            status = (
                "awaiting_manual_reconciliation"
                if mutation
                else "failed_permanent"
            )
            details = self._publish_error(
                error,
                category="unknown_outcome" if mutation else "provider",
                retryable=False,
            )
        if status == "waiting_retry" and record.attempts >= self.max_provider_attempts:
            status = "failed_permanent"
            details = details.model_copy(update={"retryable": False})
        next_attempt_at = (
            self._next_attempt_at(record.attempts)
            if status == "waiting_retry"
            else None
        )
        updated = self._set_status(
            record,
            status,
            error=details,
            next_attempt_at=next_attempt_at,
            event_type=f"{phase}_failed",
            from_status=record.operation_status,
        )
        if status != "waiting_retry":
            self._active_adapters.pop(record.publishing_record_id, None)
        context = self._context
        if context is not None:
            context.record = updated
        return updated

    def _provider_attempt(
        self,
        record: PublishRecord,
        *,
        operation_status: str | None = None,
        event_type: str,
    ) -> PublishRecord | None:
        if record.attempts >= self.max_provider_attempts:
            self._fail(
                record,
                PermanentPublishingError(
                    "The provider operation retry budget has been exhausted"
                ),
                phase="retry_budget",
            )
            return None
        if operation_status is not None:
            return self._set_status(
                record,
                operation_status,
                attempts=record.attempts + 1,
                event_type=event_type,
                from_status=record.operation_status,
            )
        return self._set_record(
            record,
            attempts=record.attempts + 1,
            event_type=event_type,
            from_status=record.operation_status,
        )

    def _next_attempt_at(self, attempts: int) -> datetime:
        exponent = max(0, attempts - 1)
        delay = min(
            self.retry_backoff_seconds
            * (self.retry_backoff_multiplier**exponent),
            self.retry_max_backoff_seconds,
        )
        return datetime.now(UTC) + timedelta(seconds=delay)

    @staticmethod
    def _publish_error(
        error: Exception,
        *,
        category: str | None = None,
        retryable: bool | None = None,
    ) -> PublishError:
        existing = getattr(error, "error", None)
        if isinstance(existing, PublishError):
            return existing.model_copy(
                update={
                    "category": category or existing.category,
                    "retryable": existing.retryable if retryable is None else retryable,
                    "occurred_at": datetime.now(UTC),
                }
            )
        if isinstance(
            error,
            (InvalidPublishingArtifactError, InvalidPublishingScheduleError),
        ):
            selected_category = "validation"
            if isinstance(error, InvalidPublishingScheduleError):
                code = "invalid_publishing_schedule"
                message = "The requested publishing schedule is no longer in the future."
            else:
                code = "invalid_publishing_artifact"
                message = "The approved publishing artifact is invalid."
        elif "account" in str(error).lower() or "channel" in str(error).lower():
            selected_category = "authorization"
            code = "account_identity_mismatch"
            message = "The active publishing account does not match the approved identity."
        elif category == "unknown_outcome":
            selected_category = "unknown_outcome"
            code = "unknown_mutation_outcome"
            message = "The provider mutation outcome is unknown and requires reconciliation."
        elif category is not None:
            selected_category = category
            code = "provider_operation_failed"
            message = "The provider operation failed."
        elif "credential" in type(error).__name__.lower() or "credential" in str(
            error
        ).lower():
            selected_category = "authentication"
            code = "credential_error"
            message = "The publishing credential could not be used."
        else:
            selected_category = "provider"
            code = "provider_operation_failed"
            message = "The publishing operation failed."
        return PublishError(
            category=selected_category,
            code=code,
            message=message,
            retryable=bool(retryable),
            occurred_at=datetime.now(UTC),
        )

    def _set_status(
        self,
        record: PublishRecord,
        operation_status: str,
        *,
        event_type: str,
        from_status: str | None = None,
        actor_ref: str | None = None,
        consent_version: str | None = None,
        context_ref: str | None = None,
        upload_session_payload: str | None = None,
        **plan_changes: Any,
    ) -> PublishRecord:
        plan_values = record.plan.model_dump(mode="python")
        plan_values["operation_status"] = operation_status
        plan_values["updated_at"] = datetime.now(UTC)
        for key in (
            "approval_status",
            "account_snapshot",
            "thumbnail_approval",
            "error",
        ):
            if key in plan_changes:
                plan_values[key] = plan_changes.pop(key)
        changes = dict(plan_changes)
        plan = type(record.plan).model_validate(plan_values)
        updated = record.transition(plan=plan, **changes)
        event = PublishAuditEvent.from_record(
            updated,
            event_type,
            from_status=from_status,
            actor_ref=actor_ref,
            consent_version=consent_version,
            context_ref=context_ref,
        )
        self.store.transition(
            updated,
            event,
            upload_session_payload=upload_session_payload,
        )
        return updated

    def _set_record(
        self,
        record: PublishRecord,
        *,
        operation_status: str | None = None,
        error: PublishError | None = None,
        event_type: str,
        from_status: str | None = None,
        actor_ref: str | None = None,
        consent_version: str | None = None,
        context_ref: str | None = None,
        upload_session_payload: str | None = None,
        **changes: Any,
    ) -> PublishRecord:
        if operation_status is not None:
            return self._set_status(
                record,
                operation_status,
                error=error,
                event_type=event_type,
                from_status=from_status,
                actor_ref=actor_ref,
                consent_version=consent_version,
                context_ref=context_ref,
                upload_session_payload=upload_session_payload,
                **changes,
            )
        updated = record.transition(**changes)
        event = PublishAuditEvent.from_record(
            updated,
            event_type,
            from_status=from_status,
            actor_ref=actor_ref,
            consent_version=consent_version,
            context_ref=context_ref,
        )
        self.store.transition(
            updated,
            event,
            upload_session_payload=upload_session_payload,
        )
        return updated

    @staticmethod
    def _serialized_upload_session(
        adapter: PublishAdapter,
        upload: YouTubeUploadState,
    ) -> str:
        serializer = getattr(adapter, "serialize_upload_session", None)
        if callable(serializer):
            return serializer(upload)
        return upload.model_dump_json()

    def _refresh(self, context: _RunContext) -> PublishRecord:
        context.record = self._record(context.record.publishing_record_id)
        return context.record

    def _record(self, publishing_record_id: str) -> PublishRecord:
        matches = [
            record
            for record in self.store.list()
            if record.publishing_record_id == publishing_record_id
        ]
        if len(matches) != 1:
            raise KeyError(f"Unknown publishing record: {publishing_record_id}")
        return matches[0]

    def _coerce_record(self, record: PublishRecord | str) -> PublishRecord:
        return record if isinstance(record, PublishRecord) else self._record(record)

    def _require_context(self) -> _RunContext:
        if self._context is None:
            raise RuntimeError("Publishing graph nodes require an active materialized run")
        return self._context

    @contextmanager
    def _materialized_context(
        self,
        record: PublishRecord,
    ) -> Generator[_RunContext, None, None]:
        thumbnail_pending = (
            record.plan.config.thumbnail is not None and not record.thumbnail_applied
        )
        if record.operation_status == "completed" or (
            record.platform_post_id is not None and not thumbnail_pending
        ):
            placeholder = Path(self.materialization_root / ".complete")
            yield _RunContext(record=record, video_path=placeholder)
            return
        self.materialization_root.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(
            prefix="run-",
            dir=self.materialization_root,
        ) as temporary:
            root = Path(temporary)
            try:
                video_path = (
                    Path(self.materialization_root / ".known-video")
                    if record.platform_post_id is not None
                    else self._materialize_video(record, root)
                )
                thumbnail_path = self._materialize_thumbnail(record, root)
                yield _RunContext(
                    record=record,
                    video_path=video_path,
                    thumbnail_path=thumbnail_path,
                )
            finally:
                try:
                    self.materialization_root.rmdir()
                except OSError:
                    pass

    def _materialize_video(self, record: PublishRecord, root: Path) -> Path:
        if record.plan.video.delivered_path is not None:
            path = Path(record.plan.video.delivered_path).expanduser().resolve()
            if path.is_file():
                return path
            if record.plan.video.artifact_key is None:
                raise InvalidPublishingArtifactError(
                    "The approved delivered publishing path is unavailable"
                )
        key = record.plan.video.artifact_key
        if key is None or self.artifact_store is None:
            raise InvalidPublishingArtifactError(
                "The approved publishing artifact cannot be materialized"
            )
        try:
            if not self.artifact_store.exists(key):
                raise InvalidPublishingArtifactError(
                    "The approved publishing artifact is missing"
                )
            return self.artifact_store.get_file(key, root / "video")
        except InvalidPublishingArtifactError:
            raise
        except Exception as error:
            raise InvalidPublishingArtifactError(
                "Could not materialize the approved publishing artifact"
            ) from error

    def _materialize_thumbnail(
        self,
        record: PublishRecord,
        root: Path,
    ) -> Path | None:
        reference = record.plan.config.thumbnail
        if reference is None:
            return None
        local = Path(reference).expanduser().resolve()
        if local.is_file():
            destination = root / "thumbnail"
            try:
                shutil.copyfile(local, destination)
                return destination
            except OSError as error:
                raise InvalidPublishingArtifactError(
                    "The approved thumbnail is not readable"
                ) from error
        if self.artifact_store is None or not self.artifact_store.exists(reference):
            return None
        try:
            return self.artifact_store.get_file(reference, root / "thumbnail")
        except Exception:
            return None

    def capture_thumbnail_approval(
        self,
        record: PublishRecord,
    ) -> ThumbnailApproval | None:
        """Freeze an exact thumbnail snapshot before approval is persisted."""
        if record.plan.config.thumbnail is None:
            return None
        self.materialization_root.mkdir(parents=True, exist_ok=True)
        try:
            with tempfile.TemporaryDirectory(
                prefix="approval-",
                dir=self.materialization_root,
            ) as temporary:
                path = self._materialize_thumbnail(record, Path(temporary))
                return self._approved_thumbnail(path, record)
        finally:
            try:
                self.materialization_root.rmdir()
            except OSError:
                pass

    @staticmethod
    def _approved_thumbnail(
        path: Path | None,
        record: PublishRecord,
    ) -> ThumbnailApproval | None:
        if record.plan.config.thumbnail is None:
            return None
        if path is None:
            raise InvalidPublishingArtifactError(
                "The configured thumbnail is unavailable"
            )
        return inspect_thumbnail(path)

    @staticmethod
    def _coerce_media(value: ProbedMedia | Any) -> ProbedMedia:
        if isinstance(value, ProbedMedia):
            return value
        try:
            fields = (
                {name: value[name] for name in ProbedMedia.__dataclass_fields__}
                if isinstance(value, dict)
                else {name: getattr(value, name) for name in ProbedMedia.__dataclass_fields__}
            )
            return ProbedMedia(**fields)
        except (AttributeError, KeyError, TypeError, ValueError) as error:
            raise InvalidPublishingArtifactError(
                "Publishing media probe returned invalid metadata"
            ) from error

    @staticmethod
    def _fingerprint(path: Path) -> str:
        digest = hashlib.sha256()
        with path.open("rb") as source:
            for chunk in iter(lambda: source.read(1024 * 1024), b""):
                digest.update(chunk)
        return digest.hexdigest()

    @staticmethod
    def _node_progress(node: str, state: VideoToSocialState) -> VideoToSocialState:
        return {"done": [node], "phase": node}

    @staticmethod
    def _is_terminal_failure(record: PublishRecord) -> bool:
        return record.operation_status in {
            "failed_permanent",
            "awaiting_manual_reconciliation",
            "waiting_retry",
        }

    @staticmethod
    def _media_work_is_finished(record: PublishRecord) -> bool:
        return record.platform_post_id is not None or record.operation_status == "completed"


__all__ = [
    "AdapterFactory",
    "VideoToSocialPipeline",
    "VideoToSocialState",
    "default_youtube_adapter_factory",
]
