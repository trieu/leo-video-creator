"""LEO Video Creator public package API."""
from importlib.metadata import PackageNotFoundError, version

from leo_video_pipeline import (
    GeneratedMetadata,
    GeneratedMetadataFiles,
    JobSpec,
    Settings,
    SourceMetadata,
    VideoCreator,
    VideoInput,
    VideoJobRequest,
    VideoJobResult,
    VideoJobSubmission,
    VideoService,
    WebCrawlArtifacts,
    WebCrawler,
    WebDocument,
    WebDocumentWriter,
    generate_metadata_files,
    generate_metadata_from_url,
    open_creator,
    open_service,
)

try:
    __version__ = version("leo-video-creator")
except PackageNotFoundError:
    __version__ = "0+unknown"
__all__ = [
    "GeneratedMetadata",
    "GeneratedMetadataFiles",
    "JobSpec",
    "Settings",
    "SourceMetadata",
    "VideoCreator",
    "VideoInput",
    "VideoJobRequest",
    "VideoJobResult",
    "VideoJobSubmission",
    "VideoService",
    "WebCrawlArtifacts",
    "WebCrawler",
    "WebDocument",
    "WebDocumentWriter",
    "generate_metadata_files",
    "generate_metadata_from_url",
    "open_creator",
    "open_service",
]
