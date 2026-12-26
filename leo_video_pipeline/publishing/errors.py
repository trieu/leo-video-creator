"""Public exceptions for the publishing contracts."""

from __future__ import annotations


class PublishingError(RuntimeError):
    """Base exception for publishing failures."""

    retryable = False


class RetryablePublishingError(PublishingError):
    """A publishing failure that can be retried in the same revision."""

    retryable = True


class PermanentPublishingError(PublishingError):
    """A publishing failure that cannot be retried without operator action."""


class UnknownOutcomeError(PublishingError):
    """Initialization may have succeeded, but its remote result is unknown."""

    retryable = False


class ApprovalRequiredError(PublishingError):
    """Execution was requested before the plan was approved."""


class PublishBusyError(PublishingError):
    """Another worker currently owns the publishing record lock."""


class PublishRetryNotReadyError(PublishingError):
    """A retry was requested before the persisted provider backoff elapsed."""


class InvalidPublishingArtifactError(PermanentPublishingError):
    """The handoff artifact does not match the validated media contract."""


class InvalidPublishingScheduleError(PermanentPublishingError):
    """The requested provider schedule is no longer in the future."""
