"""Application facade for publishing plans, approval, execution, and reconciliation."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Generator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.memory import InMemorySaver

from storage.base import ArtifactStore
from storage.publishing import PublishAuditEvent, PublishRecord, PublishStore

from .errors import ApprovalRequiredError, PublishBusyError, PublishRetryNotReadyError
from .media import MediaProbe
from .models import (
    AccountSnapshot,
    OperationStatus,
    PublishError,
    PublishingConfig,
    PublishingPlan,
    PublishingResult,
    VideoToSocialInput,
)
from .pipeline import AdapterFactory, VideoToSocialPipeline, default_youtube_adapter_factory
from .ports import CredentialStore
from .sanitization import sanitize_persistence_reference


class PublishingManager:
    """Coordinate durable publishing use cases without touching generation."""

    def __init__(
        self,
        store: PublishStore,
        credential_store: CredentialStore,
        checkpointer: BaseCheckpointSaver | None = None,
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
        self.store = store
        self.credential_store = credential_store
        self.checkpointer = checkpointer or InMemorySaver()
        self.pipeline = VideoToSocialPipeline(
            store,
            credential_store,
            artifact_store,
            adapter_factory=adapter_factory,
            media_probe=media_probe,
            materialization_root=materialization_root,
            max_provider_attempts=max_provider_attempts,
            retry_backoff_seconds=retry_backoff_seconds,
            retry_backoff_multiplier=retry_backoff_multiplier,
            retry_max_backoff_seconds=retry_max_backoff_seconds,
        )

    def plan(
        self,
        config: PublishingConfig,
        video: VideoToSocialInput,
    ) -> PublishRecord:
        """Create one immutable publishing plan and record for this revision."""
        if config.job_id != video.generation_job_id:
            raise ValueError("Publishing config job_id must match the video handoff")
        platform_config = config.platforms[0]
        now = datetime.now(UTC)
        plan = PublishingPlan(
            publishing_record_id=f"publish-{uuid4().hex}",
            job_id=config.job_id,
            publishing_revision=config.publishing_revision,
            platform=platform_config.platform,
            config=platform_config,
            video=video,
            config_fingerprint=self.fingerprint(config),
            artifact_sha256=video.sha256,
            artifact_size=video.size_bytes,
            operation_status=(
                "awaiting_approval" if config.require_approval else "planned"
            ),
            created_at=now,
            updated_at=now,
        )
        record, created = self.store.create(plan)
        if not created:
            if (
                record.plan.config_fingerprint != plan.config_fingerprint
                or record.plan.artifact_sha256 != plan.artifact_sha256
                or record.plan.artifact_size != plan.artifact_size
                or record.plan.config != plan.config
                or record.plan.video != plan.video
            ):
                raise ValueError(
                    "Publishing revision already exists with different intent or artifact"
                )
            return record
        self._audit(record, "plan_created")
        return record

    def approve(
        self,
        publishing_record_id: str,
        account_snapshot: AccountSnapshot,
        *,
        expected_fingerprint: str | None = None,
        actor_ref: str,
        consent_version: str,
        context_ref: str | None = None,
    ) -> PublishRecord:
        """Freeze the account identity and explicit approval onto the plan."""
        actor_ref = sanitize_persistence_reference(actor_ref, field_name="actor_ref")
        consent_version = sanitize_persistence_reference(
            consent_version,
            field_name="consent_version",
        )
        context_ref = (
            sanitize_persistence_reference(context_ref, field_name="context_ref")
            if context_ref is not None
            else None
        )
        with self._locked_record(publishing_record_id) as record:
            if expected_fingerprint is not None:
                if expected_fingerprint != record.plan.config_fingerprint:
                    raise ValueError("Publishing approval fingerprint no longer matches")
            if record.approval_status == "approved":
                if record.account_snapshot == account_snapshot:
                    return record
                raise ValueError("Approved publishing record cannot change account identity")
            if record.operation_status not in {"planned", "awaiting_approval"}:
                raise ValueError("Only a pending publishing plan can be approved")
            thumbnail_approval = self.pipeline.capture_thumbnail_approval(record)
            approved = self._transition_plan(
                record,
                approval_status="approved",
                operation_status="approved",
                account_snapshot=account_snapshot,
                thumbnail_approval=thumbnail_approval,
                error=None,
                event_type="approval_granted",
                from_status=record.operation_status,
                actor_ref=actor_ref,
                consent_version=consent_version,
                context_ref=context_ref,
            )
            return approved

    def reject(
        self,
        publishing_record_id: str,
        *,
        actor_ref: str,
        reason: str = "Publishing approval was rejected.",
        consent_version: str | None = None,
        expired: bool = False,
    ) -> PublishRecord:
        """Persist an explicit rejection without beginning a remote operation."""
        actor_ref = sanitize_persistence_reference(actor_ref, field_name="actor_ref")
        consent_version = (
            sanitize_persistence_reference(
                consent_version,
                field_name="consent_version",
            )
            if consent_version is not None
            else None
        )
        error = PublishError(
            category="authorization",
            code="approval_expired" if expired else "approval_rejected",
            message=reason,
            retryable=False,
            occurred_at=datetime.now(UTC),
        )
        with self._locked_record(publishing_record_id) as record:
            if record.approval_status != "pending":
                raise ValueError("Only a pending publishing plan can be rejected")
            rejected = self._transition_plan(
                record,
                approval_status="expired" if expired else "rejected",
                operation_status="failed_permanent",
                error=error,
                event_type="approval_expired" if expired else "approval_rejected",
                from_status=record.operation_status,
                actor_ref=actor_ref,
                consent_version=consent_version,
            )
            return rejected

    def execute(self, publishing_record_id: str) -> PublishRecord:
        """Execute the graph while holding the publishing record lock."""
        with self._locked_record(publishing_record_id) as record:
            self._assert_executable(record)
            current = self._prepare_retry(record)
            if current.operation_status == "completed":
                return current
            return self.pipeline.run(current, self.checkpointer)

    def retry(self, publishing_record_id: str) -> PublishRecord:
        """Retry the same known operation or revision without reinitializing."""
        record = self.status(publishing_record_id)
        if record.operation_status == "failed_permanent":
            raise ValueError("Permanent publishing failures cannot be retried")
        if record.operation_status == "awaiting_manual_reconciliation":
            raise ValueError("Manual reconciliation is required before retrying")
        if record.approval_status == "pending" and record.operation_status == "awaiting_approval":
            raise ApprovalRequiredError("Publishing execution requires approval")
        return self.execute(publishing_record_id)

    def status(self, publishing_record_id: str) -> PublishRecord:
        """Read current status from the publishing record, not graph state."""
        matches = [
            record
            for record in self.store.list()
            if record.publishing_record_id == publishing_record_id
        ]
        if len(matches) != 1:
            raise KeyError(f"Unknown publishing record: {publishing_record_id}")
        return matches[0]

    def status_result(self, publishing_record_id: str) -> PublishingResult:
        """Return the supported normalized public result for current status."""
        return PublishingResult.from_publish_record(self.status(publishing_record_id))

    def result(self, publishing_record_id: str) -> PublishingResult:
        """Return the supported normalized public result for a publishing record."""
        return self.status_result(publishing_record_id)

    def reconcile(
        self,
        publishing_record_id: str,
        *,
        platform_post_id: str | None = None,
        remote_operation_absent: bool = False,
        thumbnail_applied: bool | None = None,
        actor_ref: str,
        context_ref: str | None = None,
    ) -> PublishRecord:
        """Record operator-confirmed identity for an ambiguous provider mutation."""
        actor_ref = sanitize_persistence_reference(actor_ref, field_name="actor_ref")
        context_ref = (
            sanitize_persistence_reference(context_ref, field_name="context_ref")
            if context_ref is not None
            else None
        )
        if platform_post_id is not None:
            platform_post_id = sanitize_persistence_reference(
                platform_post_id,
                field_name="platform_post_id",
            )
        if bool(platform_post_id) == remote_operation_absent:
            raise ValueError(
                "Specify either a known platform_post_id or confirmed remote_operation_absent"
            )
        if remote_operation_absent and thumbnail_applied:
            raise ValueError("A thumbnail cannot exist without a known remote operation")
        with self._locked_record(publishing_record_id) as record:
            if record.operation_status != "awaiting_manual_reconciliation":
                raise ValueError("Only an unknown publishing outcome can be reconciled")
            if platform_post_id is not None:
                updated = self._transition_plan(
                    record,
                    operation_status="processing",
                    error=None,
                    platform_post_id=platform_post_id,
                    processing_status="uploading",
                    published_url=None,
                    thumbnail_applied=(
                        record.thumbnail_applied
                        if thumbnail_applied is None
                        else thumbnail_applied
                    ),
                    event_type="manual_reconciliation",
                    from_status=record.operation_status,
                    actor_ref=actor_ref,
                    context_ref=context_ref or platform_post_id,
                )
            else:
                updated = self._transition_plan(
                    record,
                    operation_status="approved",
                    error=None,
                    platform_post_id=None,
                    upload_session_ref=None,
                    processing_status=None,
                    published_url=None,
                    thumbnail_applied=False,
                    event_type="manual_reconciliation",
                    from_status=record.operation_status,
                    actor_ref=actor_ref,
                    context_ref=context_ref or platform_post_id,
                )
            return updated

    @staticmethod
    def fingerprint(config: PublishingConfig) -> str:
        """Hash canonical JSON for the complete publishing intent."""
        canonical = json.dumps(
            config.model_dump(mode="json", exclude_none=False),
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
        ).encode("utf-8")
        return hashlib.sha256(canonical).hexdigest()

    def _assert_executable(self, record: PublishRecord) -> None:
        if (
            record.approval_status == "pending"
            and record.operation_status == "awaiting_approval"
        ):
            raise ApprovalRequiredError("Publishing execution requires approval")
        if record.approval_status in {"rejected", "expired"}:
            raise ValueError("Rejected or expired publishing plans cannot execute")
        if record.operation_status in {
            "failed_permanent",
            "awaiting_manual_reconciliation",
        }:
            raise ValueError(
                f"Publishing record cannot execute in {record.operation_status}"
            )

    def _prepare_retry(self, record: PublishRecord) -> PublishRecord:
        if record.operation_status != "waiting_retry":
            return record
        if (
            record.next_attempt_at is not None
            and record.next_attempt_at > datetime.now(UTC)
        ):
            raise PublishRetryNotReadyError(
                f"Publishing retry is not due until {record.next_attempt_at.isoformat()}"
            )
        if record.approval_status == "approved":
            if record.platform_post_id is not None:
                operation_status: OperationStatus = "processing"
            elif record.upload_session_ref is not None:
                operation_status = "transferring"
            else:
                operation_status = "approved"
        else:
            operation_status = "planned"
        return self._transition_plan(
            record,
            operation_status=operation_status,
            error=None,
            next_attempt_at=None,
            event_type="publish_retry_prepared",
            from_status=record.operation_status,
        )

    def _transition_plan(
        self,
        record: PublishRecord,
        *,
        event_type: str,
        from_status: OperationStatus | None = None,
        actor_ref: str | None = None,
        consent_version: str | None = None,
        context_ref: str | None = None,
        **changes: Any,
    ) -> PublishRecord:
        plan_fields = set(PublishingPlan.model_fields)
        plan_changes = {key: value for key, value in changes.items() if key in plan_fields}
        record_changes = {key: value for key, value in changes.items() if key not in plan_fields}
        plan_values = record.plan.model_dump(mode="python")
        plan_values.update(plan_changes)
        plan_values["updated_at"] = datetime.now(UTC)
        plan = PublishingPlan.model_validate(plan_values)
        updated = record.transition(plan=plan, **record_changes)
        event = PublishAuditEvent.from_record(
            updated,
            event_type,
            from_status=from_status,
            actor_ref=actor_ref,
            consent_version=consent_version,
            context_ref=context_ref,
        )
        self.store.transition(updated, event)
        return updated

    def _audit(
        self,
        record: PublishRecord,
        event_type: str,
        *,
        from_status: OperationStatus | None = None,
        actor_ref: str | None = None,
        consent_version: str | None = None,
        context_ref: str | None = None,
    ) -> None:
        safe_actor_ref = (
            sanitize_persistence_reference(actor_ref, field_name="actor_ref")
            if actor_ref is not None
            else None
        )
        safe_consent_version = (
            sanitize_persistence_reference(
                consent_version,
                field_name="consent_version",
            )
            if consent_version is not None
            else None
        )
        safe_context_ref = (
            sanitize_persistence_reference(
                context_ref,
                field_name="context_ref",
            )
            if context_ref is not None
            else None
        )
        self.store.append_audit(
            PublishAuditEvent.from_record(
                record,
                event_type,
                from_status=from_status,
                actor_ref=safe_actor_ref,
                consent_version=safe_consent_version,
                context_ref=safe_context_ref,
            )
        )

    @contextmanager
    def _locked_record(
        self,
        publishing_record_id: str,
    ) -> Generator[PublishRecord, None, None]:
        record = self.status(publishing_record_id)
        with self.store.lock(
            record.job_id,
            record.platform,
            record.publishing_revision,
        ) as acquired:
            if not acquired:
                raise PublishBusyError(
                    f"{publishing_record_id} is already being updated"
                )
            yield self.status(publishing_record_id)


__all__ = ["PublishingManager"]
