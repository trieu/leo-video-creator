"""Public contracts for video publishing."""

from .credentials import (
    EnvironmentCredentialStore,
    PublishingCredentialError,
    PublishingCredentials,
)
from .errors import (
    ApprovalRequiredError,
    InvalidPublishingArtifactError,
    PermanentPublishingError,
    PublishBusyError,
    PublishingError,
    PublishRetryNotReadyError,
    RetryablePublishingError,
    UnknownOutcomeError,
)
from .handoff import VideoToSocialInputAdapter, create_video_to_social_input
from .media import FFprobeMediaProbe, ProbedMedia, validate_youtube_shorts_media
from .models import (
    AccountSnapshot,
    ApprovalStatus,
    ErrorCategory,
    OperationStatus,
    PlatformPublishResult,
    ProcessingStatus,
    PublishError,
    PublishingConfig,
    PublishingPlan,
    PublishingResult,
    ThumbnailApproval,
    VideoToSocialInput,
    YouTubePrivacy,
    YouTubePublishConfig,
    YouTubeUploadState,
    YouTubeVideoStatus,
)
from .ports import CredentialStore
from .youtube import (
    YouTubeAdapter,
    YouTubePermanentError,
    YouTubeRetryableError,
    YouTubeUnknownOutcomeError,
    normalize_youtube_error,
)


def __getattr__(name: str):
    if name == "open_publisher":
        from .runtime import open_publisher

        return open_publisher
    if name == "PublishingManager":
        from .manager import PublishingManager

        return PublishingManager
    if name in {
        "VideoToSocialPipeline",
        "VideoToSocialState",
        "default_youtube_adapter_factory",
    }:
        from .pipeline import (
            VideoToSocialPipeline,
            VideoToSocialState,
            default_youtube_adapter_factory,
        )

        return {
            "VideoToSocialPipeline": VideoToSocialPipeline,
            "VideoToSocialState": VideoToSocialState,
            "default_youtube_adapter_factory": default_youtube_adapter_factory,
        }[name]
    raise AttributeError(name)


__all__ = [
    "AccountSnapshot",
    "ApprovalRequiredError",
    "ApprovalStatus",
    "CredentialStore",
    "EnvironmentCredentialStore",
    "ErrorCategory",
    "FFprobeMediaProbe",
    "InvalidPublishingArtifactError",
    "OperationStatus",
    "PermanentPublishingError",
    "PlatformPublishResult",
    "ProbedMedia",
    "ProcessingStatus",
    "PublishError",
    "PublishBusyError",
    "PublishRetryNotReadyError",
    "PublishingConfig",
    "PublishingError",
    "PublishingManager",
    "PublishingPlan",
    "PublishingResult",
    "ThumbnailApproval",
    "PublishingCredentialError",
    "PublishingCredentials",
    "RetryablePublishingError",
    "UnknownOutcomeError",
    "VideoToSocialInput",
    "VideoToSocialInputAdapter",
    "VideoToSocialPipeline",
    "VideoToSocialState",
    "YouTubePrivacy",
    "YouTubePublishConfig",
    "YouTubeAdapter",
    "YouTubePermanentError",
    "YouTubeRetryableError",
    "YouTubeUnknownOutcomeError",
    "YouTubeUploadState",
    "YouTubeVideoStatus",
    "normalize_youtube_error",
    "create_video_to_social_input",
    "default_youtube_adapter_factory",
    "open_publisher",
    "validate_youtube_shorts_media",
]
