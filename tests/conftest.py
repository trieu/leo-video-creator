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

from leo_video_pipeline.ai import LLMProvider, LLMResponse, TTSProvider
from leo_video_pipeline.config import Settings
from leo_video_pipeline.jobs import JobSpec
from leo_video_pipeline.models import (
    ContentResult,
    ImageFact,
    KeyTakeaway,
    KeyTakeawayResult,
    NarrationPlan,
    NarrationSegment,
    SummaryPlan,
    SummaryScene,
    VisionResult,
    VisualPlan,
    VisualScene,
)
from leo_video_pipeline.service import VideoService
from storage import InMemoryJobStore, LocalArtifactStore

RATE = 24000


def wav_bytes(seconds: float, rate: int = RATE) -> bytes:
    frames = b"".join(
        struct.pack("<h", int(6000 * math.sin(2 * math.pi * 220 * i / rate))) for i in range(round(seconds * rate))
    )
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
    return NarrationSegment(
        segment_id=i,
        section="s",
        purpose="hook" if i == 1 else "explain",
        key_idea="k",
        narration=f"Customer three sixty unifies data. This is part {ordinal}.",
        emphasis_words=["Customer three sixty"],
        duration=None,
        source_image_index=None if i == 1 else i - 2,
    )


def scene(i: int, kind: str = "text_card", index=None, motion: str = "static") -> VisualScene:
    return VisualScene(
        segment_id=i,
        visual_type=kind,
        image_index=index,
        title="Unified profile",
        caption="One view of every customer",
        highlight="Unified customer context",
        motion=motion,
        visual_reason="This visual clarifies the narration's central point.",
    )


def responses() -> dict:
    takeaways = KeyTakeawayResult(
        ideas=[
            KeyTakeaway(
                rank=1,
                title="Unified customer context",
                explanation="A shared profile connects the supplied customer data.",
                highlight="Unified customer context improves decisions",
                evidence=["The supplied brief states that customer data becomes one shared view."],
                claim_type="fact",
            ),
            KeyTakeaway(
                rank=2,
                title="Context improves decisions",
                explanation="The shared view supports more consistent customer decisions.",
                highlight="Shared context supports consistent customer decisions",
                evidence=["The supplied brief links unified context to decision consistency."],
                claim_type="interpretation",
            ),
            KeyTakeaway(
                rank=3,
                title="Start with one trusted view",
                explanation="A practical starting point is a trusted customer profile.",
                highlight="A trusted profile provides a practical starting point",
                evidence=["The supplied learning objective emphasizes a unified profile."],
                claim_type="interpretation",
            ),
        ],
        evidence_gaps=[],
    )
    summary = SummaryPlan(
        enabled=True,
        language="en",
        scenes=[
            SummaryScene(
                scene_number=1,
                title="Key Takeaways",
                caption=(
                    "• Unified customer context improves decisions\n"
                    "• Shared context supports consistent customer decisions\n"
                    "• A trusted profile provides a practical starting point"
                ),
                highlight="Key Takeaways",
                visual_prompt="A centered three-part vertical hierarchy with one large headline and clear icon space.",
                narration="Unified context supports clearer and more consistent customer decisions.",
                duration=8.0,
                takeaway_rank=None,
                evidence_gap=False,
            ),
            SummaryScene(
                scene_number=2,
                title="Unified customer context",
                caption="A shared profile connects the supplied customer data.",
                highlight="Unified customer context improves decisions",
                visual_prompt="A large profile node connects small evidence cards in a clean 9:16 composition.",
                narration="Customer three sixty creates one trusted view of the supplied customer data.",
                duration=8.0,
                takeaway_rank=1,
                evidence_gap=False,
            ),
            SummaryScene(
                scene_number=3,
                title="Context improves decisions",
                caption="The shared view supports more consistent customer decisions.",
                highlight="Shared context supports consistent customer decisions",
                visual_prompt="A balanced comparison shows shared context leading to aligned decisions.",
                narration="A shared customer context supports more consistent decisions.",
                duration=8.0,
                takeaway_rank=2,
                evidence_gap=False,
            ),
            SummaryScene(
                scene_number=4,
                title="Start with one trusted view",
                caption="A practical starting point is a trusted customer profile.",
                highlight="A trusted profile provides a practical starting point",
                visual_prompt="A single verified profile card anchors the mobile frame without dense detail.",
                narration="Start with one trusted customer profile as the practical next step.",
                duration=8.0,
                takeaway_rank=3,
                evidence_gap=False,
            ),
        ],
    )
    return {
        VisionResult: VisionResult(
            overall_visual_context="c",
            image_facts=[
                ImageFact(
                    i=0,
                    content_type="infographic",
                    description="d",
                    readable_text=[],
                    evidence=[],
                    concepts=[],
                    quality="good",
                ),
                ImageFact(
                    i=1,
                    content_type="infographic",
                    description="d2",
                    readable_text=[],
                    evidence=[],
                    concepts=[],
                    quality="good",
                ),
            ],
        ),
        ContentResult: ContentResult(
            central_topic="t",
            learning_objective="o",
            key_messages=[
                "Unified customer context supports consistent decisions.",
                "A trusted profile is a practical starting point.",
            ],
            verified_facts=["The supplied content describes a shared customer view."],
            interpretations=["A shared view can improve decision consistency."],
            missing_evidence=[],
            narrative_arc=["Unify context.", "Improve decisions."],
            closing_takeaway="Build a trusted customer profile.",
        ),
        NarrationPlan: NarrationPlan(
            title="t", thesis="t", language="en", final_recap="r", segments=[segment(1), segment(2), segment(3)]
        ),
        KeyTakeawayResult: takeaways,
        SummaryPlan: summary,
        VisualPlan: VisualPlan(style="s", scenes=[scene(1), scene(2, "image", 0), scene(3, "image", 1, "pan_left")]),
    }


class FakeLLM(LLMProvider):
    """Returns canned JSON, so the base class's parsing runs for real."""

    name = "fake"

    def __init__(self, table=None):
        super().__init__("llm")
        self.table, self.prompts, self.requests = table or responses(), [], []

    @classmethod
    def from_settings(cls, settings):
        return cls()

    def _complete(self, request):
        self.prompts.append(request.prompt)
        self.requests.append(request)
        answer = self.table[request.schema]
        if isinstance(answer, list):
            answer = answer.pop(0)
        if request.schema is VisionResult and len(request.images) == 1:
            index = int(request.images[0].stem.rsplit("_", 1)[-1])
            answer = answer.model_copy(deep=True)
            answer.image_facts = [fact.model_copy(update={"i": index}) for fact in answer.image_facts[:1]]
        return LLMResponse(answer if isinstance(answer, str) else answer.model_dump_json(), total_tokens=1)


@pytest.fixture
def small_settings():
    return Settings(width=270, height=480, fps=15, supersample=1, video_preset="ultrafast", subtitle_margin_v=120)


@pytest.fixture
def request_factory():
    def make(**overrides):
        return JobSpec(
            **{
                "topic": "CDP",
                "language": "en",
                "distribution_type": "short_form",
                **overrides,
            }
        )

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
            "distribution_type": "short_form",
            **fields,
        }
        return self.service().submit(**fields)

    tag: str = ""


@pytest.fixture(params=["memory", "sqlite", "postgres"])
def env(request, tmp_path, small_settings):
    llm, tts = FakeLLM(), FakeTTS(0.6)
    if request.param == "memory":
        yield Env(InMemoryJobStore(), LocalArtifactStore(tmp_path / "store"), InMemorySaver(), llm, tts, small_settings)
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
