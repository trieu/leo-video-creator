"""Strict, transport-independent contracts for video publishing."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StrictInt,
    StrictStr,
    ValidationInfo,
    field_validator,
    model_validator,
)

from .sanitization import (
    sanitize_persistence_code,
    sanitize_persistence_reference,
    sanitize_persistence_text,
)

type Platform = Literal["youtube"]
type PublishMode = Literal["upload"]
type YouTubePrivacy = Literal["public", "unlisted", "private"]
type ThumbnailMimeType = Literal["image/jpeg", "image/png"]
type ApprovalStatus = Literal["pending", "approved", "rejected", "expired"]
type OperationStatus = Literal[
    "planned",
    "awaiting_approval",
    "approved",
    "starting_remote_operation",
    "transferring",
    "processing",
    "scheduled",
    "published",
    "completed",
    "failed_permanent",
    "waiting_retry",
    "awaiting_manual_reconciliation",
]
type ProcessingStatus = Literal[
    "pending",
    "uploading",
    "processing",
    "succeeded",
    "failed",
    "terminated",
    "rejected",
]
type UploadSessionStatus = Literal["initialized", "transferring", "complete"]
type ErrorCategory = Literal[
    "validation",
    "authentication",
    "authorization",
    "media",
    "quota",
    "rate_limit",
    "network",
    "timeout",
    "provider",
    "unknown_outcome",
]

NonBlank = Annotated[StrictStr, Field(min_length=1, pattern=r"\S")]
Sha256 = Annotated[StrictStr, Field(pattern=r"^[0-9a-f]{64}$")]
PositiveStrictInt = Annotated[StrictInt, Field(gt=0)]


class PublishingModel(BaseModel):
    """Base for immutable models that reject undeclared or coercible input."""

    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
        strict=True,
        validate_default=True,
    )

    @field_validator("*", mode="after")
    @classmethod
    def sanitized_persistence_references(
        cls,
        value: object,
        info: ValidationInfo,
    ) -> object:
        """Apply shared safety rules to explicitly designated contract fields."""
        field = str(getattr(info, "field_name", ""))
        if not isinstance(value, str):
            return value
        if field in {
            "generation_job_id",
            "artifact_key",
            "credentials_ref",
            "publishing_record_id",
            "job_id",
            "config_fingerprint",
            "channel_id",
            "session_ref",
            "video_id",
            "platform_post_id",
        }:
            return sanitize_persistence_reference(value, field_name=field)
        if field in {
            "mime_type",
            "video_codec",
            "audio_codec",
            "upload_status",
            "privacy_status",
            "channel_title",
            "delivered_path",
            "thumbnail",
        }:
            return sanitize_persistence_text(
                value,
                field_name=field,
                max_length=300,
            )
        return value


class VideoToSocialInput(PublishingModel):
    """Validated manifest for one immutable generated video artifact."""

    generation_job_id: NonBlank
    artifact_key: NonBlank | None = None
    delivered_path: NonBlank | None = None
    sha256: Sha256
    size_bytes: PositiveStrictInt
    duration_seconds: float = Field(gt=0)
    mime_type: NonBlank
    width: PositiveStrictInt
    height: PositiveStrictInt
    fps: float = Field(gt=0)
    video_codec: NonBlank
    audio_codec: NonBlank

    @model_validator(mode="after")
    def has_video_reference(self) -> VideoToSocialInput:
        if self.artifact_key is None and self.delivered_path is None:
            raise ValueError("artifact_key or delivered_path is required")
        return self

    @field_validator("generation_job_id", "artifact_key", "delivered_path", "mime_type", "video_codec", "audio_codec")
    @classmethod
    def reject_blank_text(cls, value: str | None) -> str | None:
        if value is not None and not value.strip():
            raise ValueError("value must not be blank")
        return value

    @field_validator("mime_type")
    @classmethod
    def valid_video_mime_type(cls, value: str) -> str:
        if not value.startswith("video/") or len(value) == len("video/"):
            raise ValueError("mime_type must identify a video media type")
        return value

    @classmethod
    def from_video_result(
        cls,
        result: object,
        *args: object,
        **kwargs: object,
    ) -> VideoToSocialInput:
        """Create an inspected handoff without changing the generation result."""
        from .handoff import create_video_to_social_input

        return create_video_to_social_input(result, *args, **kwargs)


class YouTubePublishConfig(PublishingModel):
    """Metadata mapped to the writable YouTube ``videos.insert`` fields."""

    platform: Platform
    mode: PublishMode
    credentials_ref: NonBlank
    title: StrictStr = Field(min_length=1, max_length=100)
    description: StrictStr = Field(max_length=5000)
    tags: tuple[StrictStr, ...] = Field(default=(), strict=False)
    category_id: StrictStr = Field(default="27", pattern=r"^[0-9]+$")
    privacy: YouTubePrivacy
    scheduled_at: AwareDatetime | None = None
    self_declared_made_for_kids: StrictBool
    contains_synthetic_media: StrictBool
    paid_product_placement: StrictBool
    notify_subscribers: StrictBool = True
    thumbnail: NonBlank | None = None

    @field_validator("credentials_ref", "thumbnail")
    @classmethod
    def reject_blank_reference(cls, value: str | None) -> str | None:
        if value is not None and not value.strip():
            raise ValueError("value must not be blank")
        return value

    @field_validator("title", "description")
    @classmethod
    def reject_angle_brackets(cls, value: str) -> str:
        if "<" in value or ">" in value:
            raise ValueError("YouTube title and description cannot contain '<' or '>'")
        return value

    @field_validator("tags")
    @classmethod
    def valid_tags(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        if any(len(tag) > 100 for tag in value):
            raise ValueError("each YouTube tag must be at most 100 characters")
        if len(set(value)) != len(value):
            raise ValueError("YouTube tags must be unique")
        total = sum(len(tag) + (2 if " " in tag else 0) for tag in value)
        total += max(0, len(value) - 1)
        if total > 500:
            raise ValueError("YouTube tag input must total at most 500 characters")
        return value

    @model_validator(mode="after")
    def scheduled_video_is_private(self) -> YouTubePublishConfig:
        if self.scheduled_at is not None and self.privacy != "private":
            raise ValueError("scheduled_at requires privacy='private'")
        return self


class PublishingConfig(PublishingModel):
    """One independently validated publishing revision."""

    schema_version: Literal["1.0"]
    job_id: NonBlank
    publishing_revision: StrictInt = Field(ge=1)
    require_approval: StrictBool
    platforms: tuple[YouTubePublishConfig, ...] = Field(
        min_length=1,
        max_length=1,
        strict=False,
    )

    @field_validator("job_id")
    @classmethod
    def job_id_is_not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("job_id must not be blank")
        return value

    @model_validator(mode="after")
    def one_config_per_platform(self) -> PublishingConfig:
        platforms = [config.platform for config in self.platforms]
        if len(platforms) != len(set(platforms)):
            raise ValueError("a platform may appear at most once")
        return self


class ThumbnailApproval(PublishingModel):
    """Exact thumbnail bytes and media metadata frozen during approval."""

    sha256: Sha256
    size_bytes: PositiveStrictInt
    mime_type: ThumbnailMimeType
    width: PositiveStrictInt
    height: PositiveStrictInt


class AccountSnapshot(PublishingModel):
    """Sanitized destination identity captured when a plan is approved."""

    platform: Platform = "youtube"
    channel_id: NonBlank
    channel_title: NonBlank


class PublishError(PublishingModel):
    """Sanitized, persistence-safe provider failure details."""

    category: ErrorCategory
    code: NonBlank
    message: NonBlank
    retryable: StrictBool
    occurred_at: datetime | None = None

    @field_validator("code", "message")
    @classmethod
    def error_text_is_not_blank(cls, value: str) -> str:
        return sanitize_persistence_text(value, field_name="error", max_length=1000)

    @field_validator("code")
    @classmethod
    def error_code_is_safe(cls, value: str) -> str:
        return sanitize_persistence_code(value, field_name="code")


class YouTubeUploadState(PublishingModel):
    """Sanitized, resumable-upload progress safe for application persistence."""

    session_ref: NonBlank
    size_bytes: StrictInt = Field(ge=0)
    uploaded_bytes: StrictInt = Field(ge=0)
    chunks_uploaded: StrictInt = Field(ge=0)
    status: UploadSessionStatus
    video_id: NonBlank | None = None

    @model_validator(mode="after")
    def progress_is_consistent(self) -> YouTubeUploadState:
        if self.uploaded_bytes > self.size_bytes:
            raise ValueError("uploaded bytes cannot exceed the video size")
        if self.status == "complete":
            if self.uploaded_bytes != self.size_bytes or self.video_id is None:
                raise ValueError("a complete upload requires its full size and video id")
        elif self.video_id is not None:
            raise ValueError("an incomplete upload cannot report a video id")
        return self


class YouTubeVideoStatus(PublishingModel):
    """Normalized provider status for a created YouTube video."""

    video_id: NonBlank
    upload_status: NonBlank
    processing_status: ProcessingStatus
    privacy_status: NonBlank | None = None
    publish_at: datetime | None = None
    failure_reason: NonBlank | None = None
    rejection_reason: NonBlank | None = None
    error: PublishError | None = None

    @field_validator("failure_reason", "rejection_reason")
    @classmethod
    def provider_reasons_are_safe(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return sanitize_persistence_text(
            value,
            field_name="provider reason",
            max_length=300,
        )

    @model_validator(mode="after")
    def failed_status_has_error(self) -> YouTubeVideoStatus:
        failed = self.processing_status in {"failed", "terminated", "rejected"}
        if failed and self.error is None:
            raise ValueError("failed provider status requires an error")
        if not failed and self.error is not None:
            raise ValueError("active or successful provider status cannot carry an error")
        return self


class PublishingPlan(PublishingModel):
    """Persistable plan joining publishing intent to an immutable handoff."""

    publishing_record_id: NonBlank
    job_id: NonBlank
    publishing_revision: StrictInt = Field(ge=1)
    platform: Platform = "youtube"
    config: YouTubePublishConfig
    video: VideoToSocialInput
    config_fingerprint: Sha256
    artifact_sha256: Sha256
    artifact_size: PositiveStrictInt
    account_snapshot: AccountSnapshot | None = None
    thumbnail_approval: ThumbnailApproval | None = None
    approval_status: ApprovalStatus = "pending"
    operation_status: OperationStatus = "planned"
    error: PublishError | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None

    @model_validator(mode="after")
    def plan_references_same_artifact_and_job(self) -> PublishingPlan:
        if self.job_id != self.video.generation_job_id:
            raise ValueError("plan job_id must match the video handoff generation_job_id")
        if self.artifact_sha256 != self.video.sha256:
            raise ValueError("plan artifact_sha256 must match the video handoff sha256")
        if self.artifact_size != self.video.size_bytes:
            raise ValueError("plan artifact_size must match the video handoff size_bytes")
        if self.config.platform != self.platform:
            raise ValueError("plan platform must match its publishing config")
        if self.config.thumbnail is None and self.thumbnail_approval is not None:
            raise ValueError("a thumbnail approval requires a configured thumbnail")
        pre_approval = {"planned", "awaiting_approval"}
        if self.approval_status == "pending":
            if self.operation_status not in pre_approval | {
                "failed_permanent",
                "waiting_retry",
                "awaiting_manual_reconciliation",
            }:
                raise ValueError("a pending plan cannot start a remote publishing operation")
        elif self.approval_status == "approved":
            if self.operation_status in pre_approval:
                raise ValueError("an approved plan must have left the pre-approval lifecycle")
            if self.account_snapshot is None:
                raise ValueError("an approved plan requires an account snapshot")
            if (
                self.config.thumbnail is not None
                and self.thumbnail_approval is None
            ):
                raise ValueError(
                    "an approved plan with a thumbnail requires thumbnail approval metadata"
                )
        elif self.operation_status != "failed_permanent":
            raise ValueError("a rejected or expired plan must be failed_permanent")
        if self.error is not None and self.operation_status not in {
            "failed_permanent",
            "waiting_retry",
            "awaiting_manual_reconciliation",
        }:
            raise ValueError("successful or active operations cannot carry an error")
        if (
            self.operation_status
            in {
                "failed_permanent",
                "waiting_retry",
                "awaiting_manual_reconciliation",
            }
            and self.error is None
        ):
            raise ValueError("failed or deferred operations require an error")
        if self.error is not None:
            if self.operation_status == "waiting_retry" and not self.error.retryable:
                raise ValueError("waiting_retry requires a retryable error")
            if self.operation_status != "waiting_retry" and self.error.retryable:
                raise ValueError("only waiting_retry may carry a retryable error")
            if self.error.category == "unknown_outcome" and self.operation_status != "awaiting_manual_reconciliation":
                raise ValueError("unknown outcomes require awaiting_manual_reconciliation")
        return self


class PlatformPublishResult(PublishingModel):
    """Normalized outcome for one platform operation."""

    platform: Platform = "youtube"
    operation_status: OperationStatus
    processing_status: ProcessingStatus | None = None
    platform_post_id: NonBlank | None = None
    published_url: NonBlank | None = None
    attempts: StrictInt = Field(default=0, ge=0)
    error: PublishError | None = None

    @classmethod
    def from_publish_record(cls, record: Any) -> PlatformPublishResult:
        """Normalize one persisted publishing record without exposing internals."""
        return cls(
            platform=record.platform,
            operation_status=record.operation_status,
            processing_status=record.processing_status,
            platform_post_id=record.platform_post_id,
            published_url=record.published_url,
            attempts=record.attempts,
            error=record.error,
        )

    @model_validator(mode="after")
    def result_state_is_consistent(self) -> PlatformPublishResult:
        if self.operation_status in {"failed_permanent", "waiting_retry", "awaiting_manual_reconciliation"}:
            if self.error is None:
                raise ValueError("unsuccessful terminal or deferred operations require an error")
        elif self.error is not None:
            raise ValueError("successful or active operations cannot carry an error")
        if self.operation_status in {"scheduled", "published", "completed"}:
            if self.processing_status != "succeeded":
                raise ValueError("delivered operations require succeeded processing")
            if self.platform_post_id is None:
                raise ValueError("delivered operations require a platform post identifier")
        if self.processing_status in {"failed", "terminated", "rejected"} and self.error is None:
            raise ValueError("failed processing requires a sanitized error")
        if self.error is not None:
            if self.operation_status == "waiting_retry" and not self.error.retryable:
                raise ValueError("waiting_retry requires a retryable error")
            if self.operation_status != "waiting_retry" and self.error.retryable:
                raise ValueError("only waiting_retry may carry a retryable error")
            if self.error.category == "unknown_outcome" and self.operation_status != "awaiting_manual_reconciliation":
                raise ValueError("unknown outcomes require awaiting_manual_reconciliation")
        return self


class PublishingResult(PublishingModel):
    """Aggregate outcome for one publishing revision."""

    job_id: NonBlank
    publishing_revision: StrictInt = Field(ge=1)
    operation_status: OperationStatus
    results: tuple[PlatformPublishResult, ...] = Field(min_length=1, max_length=1)

    @classmethod
    def from_publish_record(cls, record: Any) -> PublishingResult:
        """Normalize a persisted publishing record for supported public output."""
        return cls(
            job_id=record.job_id,
            publishing_revision=record.publishing_revision,
            operation_status=record.operation_status,
            results=(PlatformPublishResult.from_publish_record(record),),
        )

    @model_validator(mode="after")
    def unique_platform_results(self) -> PublishingResult:
        platforms = [result.platform for result in self.results]
        if len(platforms) != len(set(platforms)):
            raise ValueError("a platform may appear at most once")
        if self.results[0].operation_status != self.operation_status:
            raise ValueError("aggregate operation_status must match its platform result")
        return self
