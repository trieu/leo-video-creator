"""Read-only handoff from completed generation to publishing."""

from __future__ import annotations

import hashlib
import math
import os
import tempfile
from collections.abc import Callable, Generator, Iterable
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Any

from storage.base import ArtifactStore, JobRecord

from .errors import InvalidPublishingArtifactError
from .media import FFprobeMediaProbe, MediaProbe, ProbedMedia, validate_youtube_shorts_media
from .models import VideoToSocialInput

if TYPE_CHECKING:
    from leo_video_pipeline.core_api import VideoJobResult

_CHUNK_SIZE = 1024 * 1024


class VideoToSocialInputAdapter:
    """Materialize only store-backed media and inspect immutable generation results."""

    def __init__(
        self,
        store: ArtifactStore | None = None,
        *,
        probe: MediaProbe | None = None,
        approved_delivered_paths: Iterable[str | os.PathLike[str]] = (),
        delivered_path_approver: Callable[[Path], bool] | None = None,
        materialization_root: str | os.PathLike[str] | None = None,
    ) -> None:
        self._store = store
        self._probe = probe or FFprobeMediaProbe()
        self._approved_paths = frozenset(Path(path).expanduser().resolve() for path in approved_delivered_paths)
        self._delivered_path_approver = delivered_path_approver
        self._materialization_root = (
            Path(materialization_root or Path.cwd() / ".publishing-media").expanduser().resolve()
        )

    def from_video_result(
        self,
        result: VideoJobResult,
        *,
        job_record: JobRecord | None = None,
        generation_status: str | None = None,
    ) -> VideoToSocialInput:
        """Build a validated handoff from a result returned by a successful job."""
        self._validate_generation_state(result, job_record, generation_status)
        artifact_key, delivered_path, path_context = self._resolve_reference(result.video)
        with path_context as path:
            sha256, size_bytes = self._file_fingerprint(path)
            try:
                media = self._coerce_probe_result(self._probe.probe(path))
            except InvalidPublishingArtifactError:
                raise
            except Exception as error:
                raise InvalidPublishingArtifactError("Publishing media probe failed") from error
            mime_type = validate_youtube_shorts_media(media, size_bytes=size_bytes)
            if not math.isclose(media.duration_seconds, result.duration, abs_tol=0.25):
                raise InvalidPublishingArtifactError(
                    "Publishing artifact duration differs from the succeeded generation result"
                )
            return VideoToSocialInput(
                generation_job_id=result.job_id,
                artifact_key=artifact_key,
                delivered_path=delivered_path,
                sha256=sha256,
                size_bytes=size_bytes,
                duration_seconds=media.duration_seconds,
                mime_type=mime_type,
                width=media.width,
                height=media.height,
                fps=media.fps,
                video_codec=media.video_codec,
                audio_codec=media.audio_codec,
            )

    @staticmethod
    def _validate_generation_state(
        result: VideoJobResult,
        job_record: JobRecord | None,
        generation_status: str | None,
    ) -> None:
        if generation_status is not None and generation_status != "succeeded":
            raise InvalidPublishingArtifactError("Publishing input requires a succeeded generation job")
        if job_record is None:
            return
        if job_record.job_id != result.job_id:
            raise InvalidPublishingArtifactError("Publishing input job record does not match the generation result")
        if job_record.status != "succeeded":
            raise InvalidPublishingArtifactError("Publishing input requires a succeeded generation job")

    def _resolve_reference(
        self,
        reference: str,
    ) -> tuple[str | None, str | None, Any]:
        candidate = Path(reference).expanduser()
        if candidate.is_absolute():
            resolved = candidate.resolve()
            if not self._is_approved_path(resolved):
                raise InvalidPublishingArtifactError("Delivered publishing path has not been approved")
            if not resolved.is_file():
                raise InvalidPublishingArtifactError("Approved publishing path is not a readable file")
            return None, str(resolved), self._existing_path(resolved)

        if self._store is not None:
            try:
                exists = self._store.exists(reference)
            except Exception as error:
                raise InvalidPublishingArtifactError("Could not resolve the generation artifact reference") from error
            if exists:
                return reference, None, self._materialize(reference)

        resolved = candidate.resolve()
        if self._is_approved_path(resolved) and resolved.is_file():
            return None, str(resolved), self._existing_path(resolved)
        raise InvalidPublishingArtifactError(
            "Generation artifact was not found in the artifact store or approved delivered paths"
        )

    def _is_approved_path(self, path: Path) -> bool:
        return path in self._approved_paths or bool(
            self._delivered_path_approver and self._delivered_path_approver(path)
        )

    @staticmethod
    @contextmanager
    def _existing_path(path: Path) -> Generator[Path, None, None]:
        yield path

    @contextmanager
    def _materialize(self, key: str) -> Generator[Path, None, None]:
        if self._store is None:
            raise InvalidPublishingArtifactError("Artifact store is unavailable")
        self._materialization_root.mkdir(parents=True, exist_ok=True)
        temporary_directory = tempfile.TemporaryDirectory(
            prefix="artifact-",
            dir=self._materialization_root,
        )
        path = Path(temporary_directory.name) / self._materialized_name(key)
        try:
            self._store.get_file(key, path)
            yield path
        except InvalidPublishingArtifactError:
            raise
        except Exception as error:
            raise InvalidPublishingArtifactError(
                "Could not materialize the generation artifact for publishing preflight"
            ) from error
        finally:
            temporary_directory.cleanup()
            try:
                self._materialization_root.rmdir()
            except OSError:
                pass

    @staticmethod
    def _materialized_name(key: str) -> str:
        suffix = Path(key).suffix
        return f"video{suffix}" if suffix else "video"

    @staticmethod
    def _file_fingerprint(path: Path) -> tuple[str, int]:
        digest = hashlib.sha256()
        size = 0
        try:
            with path.open("rb") as source:
                for chunk in iter(lambda: source.read(_CHUNK_SIZE), b""):
                    digest.update(chunk)
                    size += len(chunk)
        except OSError as error:
            raise InvalidPublishingArtifactError("Publishing artifact is not readable") from error
        if size <= 0:
            raise InvalidPublishingArtifactError("Publishing artifact is empty")
        return digest.hexdigest(), size

    @staticmethod
    def _coerce_probe_result(value: ProbedMedia | Any) -> ProbedMedia:
        if isinstance(value, ProbedMedia):
            return value
        try:
            fields = (
                {name: value[name] for name in ProbedMedia.__dataclass_fields__}
                if isinstance(value, dict)
                else {name: getattr(value, name) for name in ProbedMedia.__dataclass_fields__}
            )
            return ProbedMedia(
                duration_seconds=float(fields["duration_seconds"]),
                container=str(fields["container"]).lower(),
                width=int(fields["width"]),
                height=int(fields["height"]),
                fps=float(fields["fps"]),
                video_codec=str(fields["video_codec"]).lower(),
                audio_codec=str(fields["audio_codec"]).lower(),
            )
        except (AttributeError, KeyError, TypeError, ValueError) as error:
            raise InvalidPublishingArtifactError("Publishing media probe returned invalid metadata") from error


def create_video_to_social_input(
    result: VideoJobResult,
    store: ArtifactStore | None = None,
    **adapter_options: Any,
) -> VideoToSocialInput:
    """Convenience handoff for callers that do not retain an adapter."""
    job_record = adapter_options.pop("job_record", None)
    generation_status = adapter_options.pop("generation_status", None)
    return VideoToSocialInputAdapter(store, **adapter_options).from_video_result(
        result,
        job_record=job_record,
        generation_status=generation_status,
    )


__all__ = ["VideoToSocialInputAdapter", "create_video_to_social_input"]
