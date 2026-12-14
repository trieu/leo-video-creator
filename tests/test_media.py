import subprocess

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
