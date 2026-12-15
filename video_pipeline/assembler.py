"""One final pass: join scenes, burn subtitles, mix and master audio."""
from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

from .config import Settings
from .media import FFmpeg


class VideoAssembler:
    """Assembles rendered scenes, subtitles, narration, and optional music."""
    def __init__(self, settings: Settings, ffmpeg: FFmpeg):
        self.settings, self.ffmpeg = settings, ffmpeg

    def audio_filter(self, duration: float, with_music: bool) -> str:
        s = self.settings
        master = f"loudnorm=I={s.loudness_lufs}:TP=-1.5:LRA=11,aresample=48000[a]"
        if not with_music:
            return f"[1:a]volume={s.voice_volume},{master}"
        fade_start = max(0.0, duration - 2)
        audio_format = "aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=mono"
        return (f"[1:a]volume={s.voice_volume},aresample=48000,{audio_format},asplit=2[voice][key];"
                f"[2:a]aresample=48000,{audio_format},volume={s.music_volume},atrim=duration={duration:.3f},"
                f"afade=t=in:d=1,afade=t=out:st={fade_start:.3f}:d=2[bed];"
                # Duck the music under speech.
                "[bed][key]sidechaincompress=threshold=0.03:ratio=6:attack=20:release=400[ducked];"
                f"[voice][ducked]amix=inputs=2:duration=first:normalize=0,"
                f"atrim=duration={duration:.3f},asetpts=PTS-STARTPTS,{master}")

    def assemble(self, scenes: Sequence[Path], subtitles: Path, voice: Path, duration: float,
                 output: Path, music: Path | None = None) -> Path:
        s = self.settings
        work_dir = subtitles.parent
        concat = work_dir / "render" / "scenes.txt"
        # Names are relative to the list file, so user paths never need escaping.
        concat.write_text("".join(f"file '{p.name}'\n" for p in scenes), encoding="utf-8")
        args = ["-f", "concat", "-safe", "0", "-i", "render/scenes.txt", "-i", str(voice.resolve())]
        if music:
            args += ["-stream_loop", "-1", "-i", str(music.resolve())]
        graph = f"[0:v]subtitles={subtitles.name},format=yuv420p[v];{self.audio_filter(duration, bool(music))}"
        args += ["-filter_complex", graph, "-map", "[v]", "-map", "[a]",
                 "-c:v", "libx264", "-preset", s.video_preset, "-crf", str(s.video_crf), "-r", str(s.fps),
                 "-c:a", "aac", "-b:a", "192k", "-t", f"{duration:.3f}",
                 "-movflags", "+faststart", str(output.resolve())]
        self.ffmpeg.run(args, cwd=work_dir, label="assemble final MP4")
        return output
