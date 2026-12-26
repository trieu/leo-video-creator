"""Durable, transport-independent publishing storage contracts."""
from __future__ import annotations

import re
from abc import ABC, abstractmethod
from collections.abc import Generator
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Self
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StrictBool, StrictInt, StrictStr, model_validator

from leo_video_pipeline.publishing.models import (
    AccountSnapshot,
    ApprovalStatus,
    OperationStatus,
    Platform,
    ProcessingStatus,
    PublishError,
    PublishingPlan,
)

NonBlank = StrictStr


def _utcnow() -> datetime:
    return datetime.now(UTC)


class PublishingStorageModel(BaseModel):
    """Strict immutable value object suitable for JSON database columns."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True, validate_default=True)


class PublishRecord(PublishingStorageModel):
    """One publishing revision, its plan, and sanitized remote operation state."""

    publishing_record_id: NonBlank = Field(min_length=1)
    job_id: NonBlank = Field(min_length=1)
    publishing_revision: StrictInt = Field(ge=1)
    platform: Platform = "youtube"
    plan: PublishingPlan
    operation_key: NonBlank = Field(min_length=1)
    platform_post_id: NonBlank | None = None
    platform_publish_id: NonBlank | None = None
    platform_public_post_ids: tuple[NonBlank, ...] = ()
    upload_session_ref: NonBlank | None = None
    processing_status: ProcessingStatus | None = None
    published_url: NonBlank | None = None
    thumbnail_applied: StrictBool = False
    attempts: StrictInt = Field(default=0, ge=0)
    next_attempt_at: AwareDatetime | None = None
    created_at: AwareDatetime = Field(default_factory=_utcnow)
    updated_at: AwareDatetime = Field(default_factory=_utcnow)
    completed_at: AwareDatetime | None = None

    @classmethod
    def from_plan(cls, plan: PublishingPlan) -> PublishRecord:
        return cls(
            publishing_record_id=plan.publishing_record_id,
            job_id=plan.job_id,
            publishing_revision=plan.publishing_revision,
            platform=plan.platform,
            plan=plan,
            operation_key=f"publish:{plan.job_id}:{plan.platform}:{plan.publishing_revision}",
        )

    @property
    def account_snapshot(self) -> AccountSnapshot | None:
        return self.plan.account_snapshot

    @property
    def approval_status(self) -> ApprovalStatus:
        return self.plan.approval_status

    @property
    def operation_status(self) -> OperationStatus:
        return self.plan.operation_status

    @property
    def error(self) -> PublishError | None:
        return self.plan.error

    def transition(self, *, plan: PublishingPlan | None = None, **changes: object) -> Self:
        values = self.model_dump(mode="python")
        values.update(changes)
        values["plan"] = plan if plan is not None else self.plan
        values["updated_at"] = _utcnow()
        return type(self).model_validate(values)

    @model_validator(mode="after")
    def identities_and_persistence_state_match(self) -> Self:
        if self.publishing_record_id != self.plan.publishing_record_id:
            raise ValueError("publishing_record_id must match the plan")
        if self.job_id != self.plan.job_id:
            raise ValueError("job_id must match the plan")
        if self.publishing_revision != self.plan.publishing_revision:
            raise ValueError("publishing_revision must match the plan")
        if self.platform != self.plan.platform:
            raise ValueError("platform must match the plan")
        for value in (
            self.publishing_record_id,
            self.job_id,
            self.operation_key,
            self.platform_post_id,
            self.platform_publish_id,
            self.upload_session_ref,
            *self.platform_public_post_ids,
        ):
            if value is not None and not value.strip():
                raise ValueError("identifiers and references must not be blank")
        if self.upload_session_ref is not None:
            reference = self.upload_session_ref.lower()
            if "://" in reference or reference.startswith(("http:", "https:")) or "?" in reference:
                raise ValueError("upload_session_ref must be an opaque reference, not a URL")
        if self.published_url is not None:
            parsed = urlsplit(self.published_url)
            query = parse_qs(parsed.query, keep_blank_values=True)
            youtube_video_id = query.get("v", ())
            youtube_watch = (
                parsed.scheme == "https"
                and parsed.hostname in {"www.youtube.com", "youtube.com"}
                and parsed.path == "/watch"
                and set(query) == {"v"}
                and len(youtube_video_id) == 1
                and bool(re.fullmatch(r"[A-Za-z0-9_-]{1,200}", youtube_video_id[0]))
            )
            if (
                parsed.scheme != "https"
                or not parsed.hostname
                or parsed.username is not None
                or parsed.password is not None
                or (parsed.query and not youtube_watch)
                or parsed.fragment
            ):
                raise ValueError("published_url must be a canonical credential-free HTTPS URL")
        if len(set(self.platform_public_post_ids)) != len(self.platform_public_post_ids):
            raise ValueError("platform_public_post_ids must be unique")
        return self


class PublishAuditEvent(PublishingStorageModel):
    """Append-only, sanitized lifecycle and approval record."""

    event_id: NonBlank = Field(default_factory=lambda: str(uuid4()))
    publishing_record_id: NonBlank = Field(min_length=1)
    job_id: NonBlank = Field(min_length=1)
    publishing_revision: StrictInt = Field(ge=1)
    platform: Platform = "youtube"
    event_type: NonBlank = Field(min_length=1)
    from_status: OperationStatus | None = None
    to_status: OperationStatus | None = None
    actor_ref: NonBlank | None = None
    consent_version: NonBlank | None = None
    context_ref: NonBlank | None = None
    error: PublishError | None = None
    occurred_at: AwareDatetime = Field(default_factory=_utcnow)

    @classmethod
    def from_record(
        cls,
        record: PublishRecord,
        event_type: str,
        *,
        from_status: OperationStatus | None = None,
        actor_ref: str | None = None,
        consent_version: str | None = None,
        context_ref: str | None = None,
    ) -> PublishAuditEvent:
        return cls(
            publishing_record_id=record.publishing_record_id,
            job_id=record.job_id,
            publishing_revision=record.publishing_revision,
            platform=record.platform,
            event_type=event_type,
            from_status=from_status,
            to_status=record.operation_status,
            actor_ref=actor_ref,
            consent_version=consent_version,
            context_ref=context_ref,
            error=record.error,
        )

    @model_validator(mode="after")
    def fields_are_safe_references(self) -> Self:
        for value in (
            self.event_id,
            self.publishing_record_id,
            self.job_id,
            self.event_type,
            self.actor_ref,
            self.consent_version,
            self.context_ref,
        ):
            if value is not None and not value.strip():
                raise ValueError("audit identifiers and references must not be blank")
        return self


class PublishStore(ABC):
    """Persistence contract for publishing records, transitions, and audit events."""

    @abstractmethod
    def create(self, plan: PublishingPlan | PublishRecord) -> tuple[PublishRecord, bool]:
        """Atomically insert a plan; return the existing record if already present."""

    @abstractmethod
    def get(
        self,
        job_id: str,
        platform: Platform,
        publishing_revision: int,
    ) -> PublishRecord: ...

    @abstractmethod
    def list(
        self,
        job_id: str | None = None,
        platform: Platform | None = None,
        publishing_revision: int | None = None,
    ) -> list[PublishRecord]: ...

    @abstractmethod
    def save(self, record: PublishRecord) -> None: ...

    @abstractmethod
    def append_audit(self, event: PublishAuditEvent) -> None: ...

    @abstractmethod
    def transition(
        self,
        record: PublishRecord,
        event: PublishAuditEvent,
        *,
        upload_session_payload: str | None = None,
    ) -> None:
        """Atomically save a record, append its audit, and store any session secret."""

    @abstractmethod
    def load_upload_session(self, session_ref: str) -> str | None:
        """Load a restricted upload-session payload by opaque reference."""

    @abstractmethod
    def delete_upload_session(self, session_ref: str) -> None:
        """Delete a restricted upload-session payload if it exists."""

    @abstractmethod
    def list_audit(
        self,
        job_id: str,
        platform: Platform,
        publishing_revision: int,
    ) -> list[PublishAuditEvent]: ...

    @abstractmethod
    @contextmanager
    def lock(
        self,
        job_id: str,
        platform: Platform,
        publishing_revision: int,
    ) -> Generator[bool, None, None]:
        """Try to acquire an exclusive per-record lock without waiting."""

