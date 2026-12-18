"""Thin FFmpeg wrapper with readable failures and processing logs."""
from __future__ import annotations

import json
import logging
import math
import os
import shlex
import shutil
import subprocess
import threading
import time
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import TypeVar

log = logging.getLogger(__name__)
T = TypeVar("T")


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
    """Bounded FFmpeg process runner with contextual failures."""

    def __init__(self, max_workers: int = 0, cpu_limit: int = 0):
        if max_workers < 0 or cpu_limit < 0:
            raise ValueError("FFmpeg worker and CPU limits must be >= 0")
        self.max_workers = max_workers
        self.cpu_limit = cpu_limit
        self._thread_context = threading.local()

    @staticmethod
    def available_cpus() -> int:
        try:
            return max(1, len(os.sched_getaffinity(0)))
        except (AttributeError, OSError):
            return max(1, os.cpu_count() or 1)

    def allocation(self, job_count: int) -> tuple[int, int]:
        """Return worker count and FFmpeg threads per worker within the job CPU budget."""
        cpus = self.available_cpus()
        cpu_budget = min(cpus, self.cpu_limit) if self.cpu_limit else cpus
        requested_workers = self.max_workers or min(4, cpu_budget)
        workers = max(1, min(job_count, requested_workers, cpu_budget))
        threads = max(1, cpu_budget // workers)
        return workers, threads

    def map_concurrent(self, jobs: Sequence[Callable[[], T]], label: str) -> list[T]:
        """Run independent FFmpeg jobs with bounded workers and per-worker CPU threads."""
        if not jobs:
            return []
        workers, threads = self.allocation(len(jobs))
        log.info("%s: starting %d jobs with %d workers × %d CPU threads",
                 label, len(jobs), workers, threads)

        def run_job(job: Callable[[], T]) -> T:
            self._thread_context.threads = threads
            try:
                return job()
            finally:
                self._thread_context.threads = 1

        with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="ffmpeg") as pool:
            results = list(pool.map(run_job, jobs))
        log.info("%s: completed %d jobs", label, len(jobs))
        return results

    def _cpu_threads(self) -> int:
        override = getattr(self._thread_context, "threads", 0)
        if override:
            return override
        return min(self.available_cpus(), self.cpu_limit) if self.cpu_limit else self.available_cpus()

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
        required = ("subtitles", "xfade")
        missing = [name for name in required if f" {name} " not in result.stdout]
        if missing:
            raise FFmpegError(
                f"FFmpeg is missing required filters: {', '.join(missing)}",
                command=cmd,
                exit_code=result.returncode,
            )
        log.info("FFmpeg filters verified: %s", ", ".join(required))

    def run(self, args: list[str], cwd: Path | None = None, timeout: float = 3600,
            label: str = "media operation") -> None:
        cpu_threads = self._cpu_threads()
        output = args[-1:]
        output_args = args[:-1]
        cmd = [
            "ffmpeg", "-hide_banner", "-nostdin", "-loglevel", "error",
            "-filter_threads", str(cpu_threads), "-filter_complex_threads", str(cpu_threads),
            "-y", *output_args,
            "-threads", str(cpu_threads), *output,
        ]
        started = time.monotonic()
        log.info("FFmpeg started: %s (CPU threads=%d)", label, cpu_threads)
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

    def _probe_streams(self, path: Path) -> tuple[set[str], float]:
        cmd = [
            "ffprobe", "-v", "error", "-show_entries",
            "format=duration:stream=codec_type", "-of", "json", str(path),
        ]
        try:
            probe = json.loads(subprocess.check_output(
                cmd, stderr=subprocess.STDOUT, text=True, timeout=30
            ))
            streams = {
                codec_type
                for stream in probe.get("streams", [])
                if isinstance(stream, dict)
                and isinstance((codec_type := stream.get("codec_type")), str)
            }
            actual = float(probe["format"]["duration"])
        except subprocess.TimeoutExpired as error:
            raise FFmpegError("ffprobe validation timed out", command=cmd,
                              stderr=str(error.stdout or error.stderr or "")) from error
        except subprocess.CalledProcessError as error:
            raise FFmpegError("ffprobe could not validate output", command=cmd,
                              exit_code=error.returncode, stderr=str(error.stdout or error.stderr or "")) from error
        except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError) as error:
            raise FFmpegError(f"Invalid ffprobe result for {path}: {error}", command=cmd) from error
        if not math.isfinite(actual):
            raise FFmpegError(f"Invalid ffprobe duration for {path}: {actual}", command=cmd)
        return streams, actual

    def validate_audio(self, path: Path, expected_duration: float, tolerance: float = 0.25) -> float:
        """Verify that an encoded narration file is readable and has the expected duration."""
        streams, actual = self._probe_streams(path)
        if "audio" not in streams:
            raise FFmpegError(f"Encoded narration contains no audio stream: {path}")
        if actual <= 0:
            raise FFmpegError(f"Invalid media duration for {path}: {actual}")
        if abs(actual - expected_duration) > tolerance:
            raise FFmpegError(
                f"Audio duration mismatch for {path}: expected {expected_duration:.3f}s, got {actual:.3f}s"
            )
        return actual

    def validate_video(self, path: Path, expected_duration: float, tolerance: float = 0.25) -> float:
        """Verify that the deliverable is readable and contains synchronized audio and video."""
        streams, actual = self._probe_streams(path)
        if not {"audio", "video"}.issubset(streams):
            raise FFmpegError(
                f"Final video must contain one or more audio and video streams; found {sorted(streams)}",
            )
        if actual <= 0:
            raise FFmpegError(f"Invalid media duration for {path}: {actual}")
        delta = actual - expected_duration
        if abs(delta) > tolerance:
            raise FFmpegError(
                f"A/V duration mismatch for {path}: expected {expected_duration:.3f}s, "
                f"got {actual:.3f}s (delta {delta:+.3f}s)",
            )
        return actual
