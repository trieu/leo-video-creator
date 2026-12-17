"""Fakes for Gemini and TTS: no credentials, no network."""
import io
import math
import os
import shutil
import struct
import uuid
import wave
from dataclasses import dataclass

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from PIL import Image

from storage import InMemoryJobStore, LocalArtifactStore
from video_pipeline.ai import LLMProvider, LLMResponse, TTSProvider
from video_pipeline.config import Settings
from video_pipeline.jobs import JobSpec
from video_pipeline.models import (
    ContentResult,
    ImageFact,
    NarrationPlan,
    NarrationSegment,
    VisionResult,
    VisualPlan,
    VisualScene,
)
from video_pipeline.service import VideoService

RATE = 24000


def wav_bytes(seconds: float, rate: int = RATE) -> bytes:
    frames = b"".join(struct.pack("<h", int(6000 * math.sin(2 * math.pi * 220 * i / rate)))
                      for i in range(round(seconds * rate)))
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(frames)
    return buffer.getvalue()


class FakeTTS(TTSProvider):
    """Deterministic speech provider used by offline tests."""
    name = "fake"

    def __init__(self, seconds: float = 0.5):
        super().__init__("tts")
        self.seconds, self.calls = seconds, []

    @classmethod
    def from_settings(cls, settings):
        return cls()

    def resolve_voice(self, locale: str, requested: str) -> str:
        return requested

    def _speak(self, text, locale, voice, style):
        self.calls.append(text)
        return wav_bytes(self.seconds)


def segment(i: int) -> NarrationSegment:
    ordinal = ("one", "two", "three")[i - 1]
    return NarrationSegment(segment_id=i, section="s", purpose="hook" if i == 1 else "explain", key_idea="k",
                            narration=f"Customer three sixty unifies data. This is part {ordinal}.",
                            emphasis_words=["Customer three sixty"],
                            source_image_index=None if i == 1 else i - 2)


def scene(i: int, kind: str = "text_card", index=None, motion: str = "static") -> VisualScene:
    return VisualScene(segment_id=i, visual_type=kind, image_index=index, title="Unified profile",
                       caption="One view of every customer", highlight="Customer 360",
                       motion=motion, visual_reason="This visual clarifies the narration's central point.")


def responses() -> dict:
    return {
        VisionResult: VisionResult(overall_visual_context="c", image_facts=[
            ImageFact(
                i=0, content_type="infographic", description="d",
                readable_text=[], evidence=[], concepts=[], quality="good",
            ),
            ImageFact(
                i=1, content_type="infographic", description="d2",
                readable_text=[], evidence=[], concepts=[], quality="good",
            ),
        ]),
        ContentResult: ContentResult(central_topic="t", learning_objective="o", key_messages=[], verified_facts=[],
                                     interpretations=[], missing_evidence=[], narrative_arc=[], closing_takeaway="c"),
        NarrationPlan: NarrationPlan(title="t", thesis="t", language="en", final_recap="r",
                                     segments=[segment(1), segment(2), segment(3)]),
        VisualPlan: VisualPlan(style="s", scenes=[scene(1), scene(2, "image", 0),
                                                  scene(3, "image", 1, "pan_left")]),
    }


class FakeLLM(LLMProvider):
    """Returns canned JSON, so the base class's parsing runs for real."""

    name = "fake"

    def __init__(self, table=None):
        super().__init__("llm")
        self.table, self.prompts = table or responses(), []

    @classmethod
    def from_settings(cls, settings):
        return cls()

    def _complete(self, request):
        self.prompts.append(request.prompt)
        answer = self.table[request.schema]
        if isinstance(answer, list):
            answer = answer.pop(0)
        return LLMResponse(answer if isinstance(answer, str) else answer.model_dump_json(), total_tokens=1)


@pytest.fixture
def small_settings():
    return Settings(width=270, height=480, fps=15, supersample=1, video_preset="ultrafast",
                    subtitle_margin_v=120)


@pytest.fixture
def request_factory():
    def make(**overrides):
        return JobSpec(**{"topic": "CDP", "language": "en", **overrides})

    return make


def png_bytes(colour: str = "steelblue") -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (640, 360), colour).save(buffer, "PNG")
    return buffer.getvalue()


@dataclass
class Env:
    """One deployment fixture that survives simulated worker restarts."""

    jobs: object
    store: object
    saver: object
    llm: FakeLLM
    tts: FakeTTS
    settings: Settings

    def service(self) -> VideoService:  # a fresh service is a fresh process
        return VideoService(self.settings, self.jobs, self.store, self.saver, lambda _: (self.llm, self.tts))

    def submit(self, **fields):
        fields = {
            "images": [("1.png", png_bytes()), ("2.png", png_bytes("indianred"))],
            "topic": f"CDP {self.tag}",
            "language": "en",
            **fields,
        }
        return self.service().submit(**fields)

    tag: str = ""


@pytest.fixture(params=["memory", "sqlite", "postgres"])
def env(request, tmp_path, small_settings):
    llm, tts = FakeLLM(), FakeTTS(0.6)
    if request.param == "memory":
        yield Env(InMemoryJobStore(), LocalArtifactStore(tmp_path / "store"), InMemorySaver(),
                  llm, tts, small_settings)
        return
    if request.param == "sqlite":
        from storage.sqlite import SqliteJobStore, sqlite_checkpointer
        jobs = SqliteJobStore(tmp_path / "state.sqlite3")
        jobs.setup()
        with sqlite_checkpointer(jobs.checkpoint_path) as saver:
            yield Env(jobs, LocalArtifactStore(tmp_path / "store"), saver, llm, tts, small_settings, "sqlite")
        return
    url = os.getenv("TEST_DATABASE_URL")
    if not url:
        pytest.skip("set TEST_DATABASE_URL")
    from storage.postgres import PostgresJobStore, postgres_checkpointer
    jobs = PostgresJobStore(url)
    jobs.setup()
    tag = uuid.uuid4().hex
    store = LocalArtifactStore(tmp_path / tag)
    with postgres_checkpointer(url) as saver:
        yield Env(jobs, store, saver, llm, tts, small_settings, tag)


def pytest_collection_modifyitems(items):
    if not shutil.which("ffmpeg"):
        skip = pytest.mark.skip(reason="ffmpeg not installed")
        for item in items:
            if "integration" in item.keywords:
                item.add_marker(skip)
