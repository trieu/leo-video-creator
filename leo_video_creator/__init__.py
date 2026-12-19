"""LEO Video Creator public package API."""
from importlib.metadata import PackageNotFoundError, version

from leo_video_pipeline import (
    JobSpec,
    Settings,
    SourceMetadata,
    VideoCreator,
    VideoInput,
    VideoJobRequest,
    VideoJobResult,
    VideoJobSubmission,
    VideoService,
    open_creator,
    open_service,
)

try:
    __version__ = version("leo-video-creator")
except PackageNotFoundError:
    __version__ = "0+unknown"
__all__ = [
    "JobSpec",
    "Settings",
    "SourceMetadata",
    "VideoCreator",
    "VideoInput",
    "VideoJobRequest",
    "VideoJobResult",
    "VideoJobSubmission",
    "VideoService",
    "open_creator",
    "open_service",
]
