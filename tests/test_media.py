import json
import subprocess
import threading

import pytest

from video_pipeline.media import FFmpeg, FFmpegError


def test_ffmpeg_error_contains_operation_context(tmp_path):
    error = FFmpegError(
        "FFmpeg failed during render",
        command=["ffmpeg", "-i", "input.mp4"],
        exit_code=8,
        stderr="filter output format is unsupported",
        cwd=tmp_path,
    )

    assert "FFmpeg failed during render" in str(error)
    assert "exit_code=8" in str(error)
    assert "filter output format is unsupported" in str(error)
    assert str(tmp_path) in str(error)


def test_ffmpeg_run_reports_process_failure(monkeypatch, tmp_path):
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda *args, **kwargs: subprocess.CompletedProcess(
            args=["ffmpeg"], returncode=1, stdout="", stderr="invalid filter graph",
        ),
    )

    with pytest.raises(FFmpegError, match="invalid filter graph") as caught:
        FFmpeg().run(["-f", "null", "-"], cwd=tmp_path, label="test render")

    assert caught.value.exit_code == 1
    assert caught.value.cwd == tmp_path


def test_ffprobe_rejects_zero_duration(monkeypatch, tmp_path):
    monkeypatch.setattr(
        subprocess,
        "check_output",
        lambda *args, **kwargs: "0",
    )
    video = tmp_path / "video.mp4"

    with pytest.raises(FFmpegError, match="Invalid media duration"):
        FFmpeg().duration(video)


def test_ffprobe_validation_rejects_non_finite_duration(monkeypatch, tmp_path):
    monkeypatch.setattr(
        subprocess,
        "check_output",
        lambda *args, **kwargs: json.dumps({
            "streams": [{"codec_type": "audio"}, {"codec_type": None}],
            "format": {"duration": "NaN"},
        }),
    )

    with pytest.raises(FFmpegError, match="Invalid ffprobe duration"):
        FFmpeg().validate_audio(tmp_path / "audio.wav", expected_duration=1.0)


def test_ffmpeg_allocates_cpu_threads_per_worker(monkeypatch):
    monkeypatch.setattr(FFmpeg, "available_cpus", staticmethod(lambda: 12))
    ffmpeg = FFmpeg(max_workers=3, cpu_limit=8)

    assert ffmpeg.allocation(2) == (2, 4)
    assert ffmpeg.allocation(10) == (3, 2)


def test_ffmpeg_runs_independent_jobs_concurrently(monkeypatch):
    monkeypatch.setattr(FFmpeg, "available_cpus", staticmethod(lambda: 8))
    ffmpeg = FFmpeg(max_workers=2)
    seen = []
    barrier = threading.Barrier(2)

    def job(index):
        def run():
            barrier.wait(timeout=2)
            seen.append(index)
            return index
        return run

    assert ffmpeg.map_concurrent([job(1), job(2)], "test render") == [1, 2]
    assert sorted(seen) == [1, 2]


def test_ffmpeg_run_applies_cpu_thread_limit(monkeypatch):
    commands = []

    def run(command, **kwargs):
        commands.append(command)
        return subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setattr(subprocess, "run", run)
    FFmpeg(cpu_limit=3).run(["-f", "lavfi", "-i", "color", "output.mp4"])

    command = commands[0]
    assert command[command.index("-filter_threads") + 1] == "3"
    assert command[command.index("-threads") + 1] == "3"
