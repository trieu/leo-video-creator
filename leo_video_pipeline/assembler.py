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

    def audio_filter(
        self,
        duration: float,
        with_music: bool,
        *,
        voice_input: int = 1,
        music_input: int = 2,
    ) -> str:
        s = self.settings
        master = f"loudnorm=I={s.loudness_lufs}:TP=-1.5:LRA=11,aresample=48000[a]"
        if not with_music:
            return f"[{voice_input}:a]volume={s.voice_volume},{master}"
        fade_start = max(0.0, duration - 2)
        audio_format = "aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=mono"
        return (f"[{voice_input}:a]volume={s.voice_volume},aresample=48000,{audio_format},"
                "asplit=2[voice][key];"
                f"[{music_input}:a]aresample=48000,{audio_format},volume={s.music_volume},"
                f"atrim=duration={duration:.3f},"
                f"afade=t=in:d=1,afade=t=out:st={fade_start:.3f}:d=2[bed];"
                # Duck the music under speech.
                "[bed][key]sidechaincompress=threshold=0.03:ratio=6:attack=20:release=400[ducked];"
                f"[voice][ducked]amix=inputs=2:duration=first:normalize=0,"
                f"atrim=duration={duration:.3f},asetpts=PTS-STARTPTS,{master}")

    def transition_filter(self, scene_durations: Sequence[float], subtitles: Path) -> str:
        """Crossfade scene boundaries without shortening the final timeline."""
        s = self.settings
        scene_frames = [max(1, round(value * s.fps)) for value in scene_durations]
        maximum = round(s.scene_transition_seconds * s.fps)
        transitions = [
            max(0, min(maximum, scene_frames[i] - 1, scene_frames[i + 1] - 1))
            for i in range(len(scene_frames) - 1)
        ]
        parts = []
        for i in range(len(scene_frames)):
            filters = f"[{i}:v]settb=AVTB,setpts=PTS-STARTPTS,fps={s.fps}"
            if i:
                frames = transitions[i - 1]
                if frames:
                    filters += f",tpad=stop_mode=clone:stop={frames}"
            parts.append(f"{filters}[v{i}]")

        current = "v0"
        cumulative_frames = scene_frames[0]
        for i, frames in enumerate(transitions, 1):
            output = "scene_video" if i == len(transitions) else f"joined{i}"
            if frames:
                duration = frames / s.fps
                offset = (cumulative_frames - frames) / s.fps
                parts.append(
                    f"[{current}][v{i}]xfade=transition=fade:"
                    f"duration={duration:.6f}:offset={offset:.6f}[{output}]"
                )
            else:
                parts.append(f"[{current}][v{i}]concat=n=2:v=1:a=0[{output}]")
            cumulative_frames += scene_frames[i]
            current = output
        parts.append(f"[{current}]subtitles={subtitles.name},format=yuv420p[v]")
        return ";".join(parts)

    def assemble(self, scenes: Sequence[Path], subtitles: Path, voice: Path, duration: float,
                 output: Path, music: Path | None = None) -> Path:
        s = self.settings
        work_dir = subtitles.parent
        crossfade = s.scene_transition_seconds > 0 and len(scenes) > 1
        if crossfade:
            scene_durations = self.ffmpeg.map_concurrent(
                [lambda path=path: self.ffmpeg.duration(path) for path in scenes],
                "probe scene durations",
            )
            args = [value for path in scenes for value in ("-i", str(path.resolve()))]
            args += ["-i", str(voice.resolve())]
            video_filter = self.transition_filter(scene_durations, subtitles)
        else:
            concat = work_dir / "render" / "scenes.txt"
            # Names are relative to the list file, so user paths never need escaping.
            concat.write_text("".join(f"file '{p.name}'\n" for p in scenes), encoding="utf-8")
            args = ["-f", "concat", "-safe", "0", "-i", "render/scenes.txt", "-i", str(voice.resolve())]
            video_filter = f"[0:v]subtitles={subtitles.name},format=yuv420p[v]"
        voice_input = len(scenes) if crossfade else 1
        if music:
            args += ["-stream_loop", "-1", "-i", str(music.resolve())]
        audio_filter = self.audio_filter(
            duration,
            bool(music),
            voice_input=voice_input,
            music_input=voice_input + 1,
        )
        graph = f"{video_filter};{audio_filter}"
        args += ["-filter_complex", graph, "-map", "[v]", "-map", "[a]",
                 "-c:v", "libx264", "-preset", s.video_preset, "-crf", str(s.video_crf), "-r", str(s.fps),
                 "-c:a", "aac", "-b:a", "192k", "-t", f"{duration:.3f}",
                 "-movflags", "+faststart", str(output.resolve())]
        self.ffmpeg.run(args, cwd=work_dir, label="assemble final MP4")
        return output
