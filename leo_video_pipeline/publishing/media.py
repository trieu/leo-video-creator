"""FFprobe-backed publishing media inspection."""

from __future__ import annotations

import hashlib
import io
import json
import math
import subprocess
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from typing import Any, Protocol

from PIL import Image, UnidentifiedImageError

from .errors import InvalidPublishingArtifactError
from .models import ThumbnailApproval


@dataclass(frozen=True)
class ProbedMedia:
    """Exact properties read from a committed media file."""

    duration_seconds: float
    container: str
    width: int
    height: int
    fps: float
    video_codec: str
    audio_codec: str


class MediaProbe(Protocol):
    """Injectable media inspection boundary."""

    def probe(self, path: Path) -> ProbedMedia: ...


class FFprobeMediaProbe:
    """Inspect a readable local media file using FFprobe."""

    def __init__(
        self,
        *,
        subprocess_run: Any = subprocess.run,
        timeout: float = 30,
        executable: str = "ffprobe",
    ) -> None:
        self._subprocess_run = subprocess_run
        self._timeout = timeout
        self._executable = executable

    def probe(self, path: Path) -> ProbedMedia:
        command = [
            self._executable,
            "-v",
            "error",
            "-show_entries",
            "format=format_name,duration:stream=codec_type,codec_name,width,height,avg_frame_rate,r_frame_rate",
            "-of",
            "json",
            str(path),
        ]
        try:
            completed = self._subprocess_run(
                command,
                capture_output=True,
                text=True,
                timeout=self._timeout,
                check=False,
            )
        except subprocess.TimeoutExpired as error:
            raise InvalidPublishingArtifactError(
                "FFprobe timed out while inspecting the publishing artifact"
            ) from error
        except OSError as error:
            raise InvalidPublishingArtifactError("Could not start FFprobe for publishing preflight") from error
        if completed.returncode != 0:
            raise InvalidPublishingArtifactError("FFprobe could not read the publishing artifact")
        try:
            payload = json.loads(completed.stdout)
            return self._from_payload(payload)
        except (json.JSONDecodeError, KeyError, TypeError, ValueError) as error:
            raise InvalidPublishingArtifactError("FFprobe returned incomplete publishing media metadata") from error

    @classmethod
    def _from_payload(cls, payload: dict[str, Any]) -> ProbedMedia:
        streams = payload.get("streams")
        if not isinstance(streams, list):
            raise TypeError("streams")
        videos = [stream for stream in streams if isinstance(stream, dict) and stream.get("codec_type") == "video"]
        audios = [stream for stream in streams if isinstance(stream, dict) and stream.get("codec_type") == "audio"]
        if len(videos) != 1 or len(audios) != 1:
            raise ValueError("publishing media must contain exactly one video and one audio stream")
        video, audio = videos[0], audios[0]
        duration = float(payload["format"]["duration"])
        width = int(video["width"])
        height = int(video["height"])
        fps = cls._parse_fps(video.get("avg_frame_rate")) or cls._parse_fps(video.get("r_frame_rate"))
        if fps is None:
            raise ValueError("frame rate")
        container = cls._normalize_container(str(payload["format"]["format_name"]))
        return ProbedMedia(
            duration_seconds=duration,
            container=container,
            width=width,
            height=height,
            fps=fps,
            video_codec=str(video["codec_name"]).lower(),
            audio_codec=str(audio["codec_name"]).lower(),
        )

    @staticmethod
    def _parse_fps(value: object) -> float | None:
        if not isinstance(value, str) or not value:
            return None
        try:
            fraction = Fraction(value)
        except (ValueError, ZeroDivisionError):
            return None
        result = float(fraction)
        return result if result > 0 and math.isfinite(result) else None

    @staticmethod
    def _normalize_container(format_name: str) -> str:
        formats = {item.strip().lower() for item in format_name.split(",") if item.strip()}
        if "mp4" in formats:
            return "mp4"
        if formats & {"matroska", "webm"}:
            return "webm" if "webm" in formats else "matroska"
        if formats & {"mov", "quicktime"}:
            return "mov"
        return next(iter(sorted(formats)), "")


_THUMBNAIL_MIME_TYPES = {
    "JPEG": "image/jpeg",
    "PNG": "image/png",
}


def inspect_thumbnail(path: Path) -> ThumbnailApproval:
    """Inspect one exact, immutable thumbnail byte sequence."""
    try:
        contents = path.read_bytes()
        with Image.open(io.BytesIO(contents)) as image:
            width, height = image.size
            image_format = (image.format or "").upper()
            image.verify()
        mime_type = _THUMBNAIL_MIME_TYPES[image_format]
        return ThumbnailApproval(
            sha256=hashlib.sha256(contents).hexdigest(),
            size_bytes=len(contents),
            mime_type=mime_type,
            width=width,
            height=height,
        )
    except KeyError as error:
        raise InvalidPublishingArtifactError(
            "The approved thumbnail format is not supported"
        ) from error
    except (OSError, UnidentifiedImageError, ValueError) as error:
        raise InvalidPublishingArtifactError(
            "The approved thumbnail bytes are not a valid image"
        ) from error


_CONTAINER_MIME_TYPES = {
    "mov": "video/quicktime",
    "mp4": "video/mp4",
    "webm": "video/webm",
}
_YOUTUBE_CONTAINERS = frozenset(_CONTAINER_MIME_TYPES)
_YOUTUBE_VIDEO_CODECS = frozenset({"av1", "h264", "hevc", "vp8", "vp9"})
YOUTUBE_SHORTS_MAX_DURATION_SECONDS = 180.0
YOUTUBE_UPLOAD_MAX_SIZE_BYTES = 256 * 1024**3


def mime_type_for_container(container: str) -> str:
    try:
        return _CONTAINER_MIME_TYPES[container]
    except KeyError as error:
        raise InvalidPublishingArtifactError(f"Unsupported publishing container: {container or 'unknown'}") from error


def validate_youtube_shorts_media(
    media: ProbedMedia,
    *,
    size_bytes: int,
) -> str:
    """Validate readable media against conservative YouTube Shorts preflight rules."""
    values = (media.duration_seconds, media.fps, float(size_bytes))
    if not all(math.isfinite(value) and value > 0 for value in values):
        raise InvalidPublishingArtifactError("Publishing media properties must be finite and positive")
    if media.container not in _YOUTUBE_CONTAINERS:
        raise InvalidPublishingArtifactError(
            f"Unsupported YouTube publishing container: {media.container or 'unknown'}"
        )
    if media.video_codec not in _YOUTUBE_VIDEO_CODECS:
        raise InvalidPublishingArtifactError(f"Unsupported YouTube publishing video codec: {media.video_codec}")
    if not media.audio_codec:
        raise InvalidPublishingArtifactError("Publishing media must contain an audio stream")
    if media.width <= 0 or media.height <= 0:
        raise InvalidPublishingArtifactError("Publishing media dimensions must be positive")
    if media.height < media.width:
        raise InvalidPublishingArtifactError("YouTube Shorts media must be square or vertical")
    if media.duration_seconds > YOUTUBE_SHORTS_MAX_DURATION_SECONDS:
        raise InvalidPublishingArtifactError("YouTube Shorts media cannot exceed 180 seconds")
    if size_bytes > YOUTUBE_UPLOAD_MAX_SIZE_BYTES:
        raise InvalidPublishingArtifactError("Publishing media exceeds YouTube's 256 GiB upload limit")
    return mime_type_for_container(media.container)


__all__ = [
    "FFprobeMediaProbe",
    "MediaProbe",
    "ProbedMedia",
    "inspect_thumbnail",
    "mime_type_for_container",
    "validate_youtube_shorts_media",
]
