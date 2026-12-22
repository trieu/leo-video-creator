"""Artifact delivery shared by the CLI and embeddable Python API."""
from __future__ import annotations

import os
import tempfile
from dataclasses import dataclass
from pathlib import Path

from storage import ArtifactStore

__all__ = ["DeliveryPaths", "atomic_deliver"]


@dataclass(frozen=True)
class DeliveryPaths:
    """Resolved final video and voiceover paths."""

    video: Path
    voiceover: Path

    @classmethod
    def from_output(cls, output: str | os.PathLike[str]) -> DeliveryPaths:
        video = Path(output).resolve()
        voiceover = video.with_name("narration_full.mp3")
        if video == voiceover:
            raise ValueError("--output cannot be named narration_full.mp3: it would overwrite the video")
        directories = [path for path in (video, voiceover) if path.exists() and path.is_dir()]
        if directories:
            raise ValueError(f"Output path is a directory: {directories[0]}")
        return cls(video, voiceover)


def atomic_deliver(store: ArtifactStore, key: str, target: Path) -> None:
    """Copy one artifact to its final path with atomic replacement."""
    target.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{target.name}.",
        suffix=".tmp",
        dir=target.parent,
    )
    os.close(descriptor)
    temporary = Path(temporary_name)
    try:
        store.get_file(key, temporary)
        os.replace(temporary, target)
    except Exception:
        temporary.unlink(missing_ok=True)
        raise
