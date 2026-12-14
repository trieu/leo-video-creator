"""Thin FFmpeg wrapper."""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path


class FFmpegError(RuntimeError):
    pass


class FFmpeg:
    def require(self) -> None:
        for tool in ("ffmpeg", "ffprobe"):
            if not shutil.which(tool):
                raise FFmpegError(f"{tool} not found. Install FFmpeg including ffprobe.")
        filters = subprocess.run(["ffmpeg", "-hide_banner", "-filters"], capture_output=True, text=True).stdout
        if " subtitles " not in filters:
            raise FFmpegError("FFmpeg was built without libass (no 'subtitles' filter).")

    def run(self, args: list[str], cwd: Path | None = None) -> None:
        cmd = ["ffmpeg", "-hide_banner", "-nostdin", "-loglevel", "error", "-y", *args]
        result = subprocess.run(cmd, capture_output=True, text=True, cwd=cwd)
        if result.returncode:
            raise FFmpegError(f"FFmpeg failed:\n{' '.join(cmd)}\n{result.stderr[-5000:]}")

    def duration(self, path: Path) -> float:
        raw = subprocess.check_output(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration",
             "-of", "default=noprint_wrappers=1:nokey=1", str(path)], text=True).strip()
        value = float(raw)
        if value <= 0:
            raise FFmpegError(f"Invalid media duration for {path}: {value}")
        return value
