"""Thin FFmpeg wrapper with readable failures and processing logs."""
from __future__ import annotations

import logging
import shlex
import shutil
import subprocess
import time
from pathlib import Path

log = logging.getLogger(__name__)


class FFmpegError(RuntimeError):
    """FFmpeg or ffprobe command failed or returned an invalid result."""

    def __init__(self, message: str, *, command: list[str] | None = None,
                 exit_code: int | None = None, stderr: str = "", cwd: Path | None = None):
        self.command = command or []
        self.exit_code = exit_code
        self.stderr = stderr.strip()
        self.cwd = cwd
        details = [message]
        if exit_code is not None:
            details.append(f"exit_code={exit_code}")
        if cwd is not None:
            details.append(f"cwd={cwd}")
        if self.command:
            details.append(f"command={shlex.join(self.command)}")
        if self.stderr:
            details.append(f"stderr={self.stderr[-5000:]}")
        super().__init__(" | ".join(details))


class FFmpeg:
    def require(self) -> None:
        for tool in ("ffmpeg", "ffprobe"):
            if not shutil.which(tool):
                raise FFmpegError(f"{tool} not found. Install FFmpeg including ffprobe.")
        cmd = ["ffmpeg", "-hide_banner", "-filters"]
        try:
            result = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
        except subprocess.TimeoutExpired as error:
            raise FFmpegError("FFmpeg filter probe timed out", command=cmd,
                              stderr=str(error.stderr or "")) from error
        except OSError as error:
            raise FFmpegError(f"Could not run FFmpeg filter probe: {error}", command=cmd) from error
        if result.returncode:
            raise FFmpegError("FFmpeg filter probe failed", command=cmd,
                              exit_code=result.returncode, stderr=result.stderr)
        if " subtitles " not in result.stdout:
            raise FFmpegError("FFmpeg was built without libass (no 'subtitles' filter).",
                              command=cmd, exit_code=result.returncode)
        log.info("FFmpeg and libass subtitles support verified")

    def run(self, args: list[str], cwd: Path | None = None, timeout: float = 3600,
            label: str = "media operation") -> None:
        cmd = ["ffmpeg", "-hide_banner", "-nostdin", "-loglevel", "error", "-y", *args]
        started = time.monotonic()
        log.info("FFmpeg started: %s", label)
        try:
            result = subprocess.run(cmd, capture_output=True, text=True, cwd=cwd, timeout=timeout)
        except subprocess.TimeoutExpired as error:
            elapsed = time.monotonic() - started
            raise FFmpegError(
                f"FFmpeg timed out after {elapsed:.1f}s during {label}",
                command=cmd, stderr=str(error.stderr or ""), cwd=cwd,
            ) from error
        except OSError as error:
            raise FFmpegError(f"Could not start FFmpeg during {label}: {error}",
                              command=cmd, cwd=cwd) from error
        elapsed = time.monotonic() - started
        if result.returncode:
            log.error("FFmpeg failed: %s after %.1fs (exit=%d)", label, elapsed, result.returncode)
            raise FFmpegError(f"FFmpeg failed during {label}", command=cmd,
                              exit_code=result.returncode, stderr=result.stderr, cwd=cwd)
        log.info("FFmpeg finished: %s in %.1fs", label, elapsed)

    def duration(self, path: Path) -> float:
        cmd = ["ffprobe", "-v", "error", "-show_entries", "format=duration",
               "-of", "default=noprint_wrappers=1:nokey=1", str(path)]
        try:
            raw = subprocess.check_output(
                cmd, stderr=subprocess.STDOUT, text=True, timeout=30
            ).strip()
            value = float(raw)
        except subprocess.TimeoutExpired as error:
            raise FFmpegError("ffprobe duration check timed out", command=cmd,
                              stderr=str(error.stdout or error.stderr or "")) from error
        except subprocess.CalledProcessError as error:
            raise FFmpegError("ffprobe duration check failed", command=cmd,
                              exit_code=error.returncode,
                              stderr=str(error.stdout or error.stderr or "")) from error
        except (OSError, ValueError) as error:
            raise FFmpegError(f"Could not read media duration for {path}: {error}",
                              command=cmd) from error
        if value <= 0:
            raise FFmpegError(f"Invalid media duration for {path}: {value}", command=cmd)
        log.info("ffprobe duration: %.3fs for %s", value, path)
        return value
