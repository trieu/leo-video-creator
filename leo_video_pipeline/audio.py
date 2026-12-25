"""Sample-accurate narration timeline built from PCM WAV clips."""
from __future__ import annotations

import io
import logging
import math
import wave
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

from .ai import TTSProvider
from .config import Settings
from .jobs import JobSpec
from .models import NarrationPlan, SegmentAudio, SentenceClip
from .text import localize_spoken_numbers, split_sentences, validate_spoken_language

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Pcm:
    """Immutable signed PCM audio samples with format metadata."""
    data: bytes
    rate: int
    channels: int = 1
    width: int = 2

    def __post_init__(self) -> None:
        if self.rate < 1 or self.channels < 1 or self.width != 2:
            raise ValueError(
                f"PCM must be 16-bit with a positive rate and channel count: {self.format}"
            )
        if len(self.data) % self.frame_size:
            raise ValueError("PCM data does not contain complete frames")

    @property
    def frame_size(self) -> int:
        return self.channels * self.width

    @property
    def duration(self) -> float:
        return len(self.data) / self.frame_size / self.rate

    @property
    def format(self) -> tuple[int, int, int]:
        return self.rate, self.channels, self.width

    @classmethod
    def from_wav(cls, payload: bytes) -> Pcm:
        try:
            with wave.open(io.BytesIO(payload)) as wav:
                if wav.getcomptype() != "NONE":
                    raise ValueError(f"Unsupported WAV compression: {wav.getcomptype()}")
                pcm = cls(
                    wav.readframes(wav.getnframes()),
                    wav.getframerate(),
                    wav.getnchannels(),
                    wav.getsampwidth(),
                )
        except (EOFError, wave.Error) as error:
            raise ValueError("Invalid WAV audio") from error
        if not pcm.data:
            raise ValueError("Audio clip contains no samples")
        return pcm

    def silence(self, seconds: float) -> Pcm:
        requested = seconds * self.rate
        nearest = round(requested)
        frames = (
            nearest
            if math.isclose(requested, nearest, rel_tol=0.0, abs_tol=1e-9)
            else math.ceil(requested)
        )
        frames = max(0, frames)
        return Pcm(bytes(frames * self.frame_size), *self.format)

    def __add__(self, other: Pcm) -> Pcm:
        if self.format != other.format:
            raise ValueError(f"Audio format mismatch: {self.format} vs {other.format}")
        return Pcm(self.data + other.data, *self.format)

    def write(self, path: Path) -> Path:
        with wave.open(str(path), "wb") as w:
            w.setnchannels(self.channels)
            w.setsampwidth(self.width)
            w.setframerate(self.rate)
            w.writeframes(self.data)
        return path


@dataclass(frozen=True)
class Narration:
    """Rendered segment timeline and its full narration WAV path."""
    segments: tuple[SegmentAudio, ...]
    path: Path
    duration: float


class NarrationBuilder:
    """Builds a sample-accurate narration timeline from a narration plan."""
    def __init__(self, engine: TTSProvider, settings: Settings):
        self.engine, self.settings = engine, settings

    @staticmethod
    def _require_plan_language(plan: NarrationPlan, request: JobSpec) -> None:
        """Narration must be spoken in the job language (CLI, source metadata JSON or API)."""
        accepted = {request.language.casefold(), request.language_name.casefold(), request.locale.casefold()}
        if plan.language.strip().casefold() not in accepted:
            raise ValueError(
                f"Narration plan language {plan.language!r} does not match job language "
                f"{request.language_name} ({request.language}/{request.locale})"
            )

    def build(self, plan: NarrationPlan, request: JobSpec, audio_dir: Path) -> Narration:
        self._require_plan_language(plan, request)
        audio_dir.mkdir(parents=True, exist_ok=True)
        texts = []
        for segment in plan.segments:
            spoken = localize_spoken_numbers(segment.narration, request.language)
            try:
                validate_spoken_language(spoken, request.language)
            except ValueError as error:
                raise ValueError(f"Narration segment {segment.segment_id}: {error}") from error
            texts.append(split_sentences(spoken))

        def speak(text: str) -> Pcm:
            clip = Pcm.from_wav(
                self.engine.synthesize(text, request.locale, request.voice, request.profile.voice)
            )
            word_count = len(text.split())
            maximum = max(12.0, word_count * 2.5 + 5.0)
            if clip.duration > maximum:
                raise ValueError(
                    f"TTS clip is implausibly long ({clip.duration:.1f}s for {word_count} words); "
                    f"expected at most {maximum:.1f}s. Text: {text!r}"
                )
            return clip

        sentences = [text for group in texts for text in group]
        unique_sentences = list(dict.fromkeys(sentences))
        workers = (
            1
            if self.engine.name.casefold() == "openrouter"
            else self.settings.tts_concurrency
        )
        log.info(
            "Narration TTS: synthesizing %d unique sentences with %d worker(s)",
            len(unique_sentences),
            workers,
        )
        with ThreadPoolExecutor(
            max_workers=workers,
            thread_name_prefix="tts",
        ) as pool:
            rendered = dict(zip(unique_sentences, pool.map(speak, unique_sentences), strict=True))
        clips = iter(rendered[text] for text in sentences)

        segments: list[SegmentAudio] = []
        full: Pcm | None = None
        cursor = 0.0
        for planned, sentences in zip(plan.segments, texts):
            track: Pcm | None = None
            timed = []
            for text in sentences:
                clip = next(clips)
                if track is not None:
                    track += track.silence(self.settings.sentence_pause)
                offset = track.duration if track is not None else 0.0
                timed.append(SentenceClip(text, cursor + offset, clip.duration))
                track = clip if track is None else track + clip
            if track is None:
                raise ValueError(f"Segment {planned.segment_id} has no speakable text")
            minimum = max(self.settings.min_scene, planned.duration or 0.0)
            if planned.segment_id == 1:
                minimum = max(minimum, 5.0)
            track += track.silence(max(self.settings.scene_tail, minimum - track.duration))
            path = track.write(audio_dir / f"segment_{planned.segment_id:03d}.wav")
            segments.append(SegmentAudio(planned.segment_id, path, cursor, track.duration,
                                         tuple(timed), tuple(planned.emphasis_words)))
            cursor += track.duration
            full = track if full is None else full + track
        if full is None:
            raise ValueError("Narration plan has no segments")
        spoken_frames = round(full.duration * self.settings.fps)
        total_frames = max(
            spoken_frames + 1,
            round((full.duration + self.settings.final_scene_seconds) * self.settings.fps),
        )
        target_duration = total_frames / self.settings.fps
        final = full + full.silence(target_duration - full.duration)
        return Narration(tuple(segments), final.write(audio_dir / "narration_full.wav"), final.duration)
