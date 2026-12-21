"""LLM response schemas and internal timeline objects."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .text import bullet_lines

ImageContentType = Literal[
    "infographic",
    "chart",
    "screenshot",
    "photography",
    "illustration",
    "document",
]


class Schema(BaseModel):
    """Strict base schema shared by persisted LLM responses."""
    model_config = ConfigDict(extra="forbid")


class ImageFact(Schema):
    """Facts and text observed in one source image."""
    i: int = Field(description="Zero-based source image index")
    content_type: ImageContentType = Field(
        description="Visual content category used to choose a lossless fitting strategy",
    )
    description: str = Field(description="Only visible content")
    readable_text: list[str] = Field(description="Exact readable text, empty when none")
    evidence: list[str] = Field(description="Verifiable facts visible in this image")
    concepts: list[str] = Field(description="Topics or concepts this image could illustrate")
    quality: str


class VisionResult(Schema):
    """Structured image inventory and overall visual context."""
    image_facts: list[ImageFact]
    overall_visual_context: str

    @model_validator(mode="before")
    @classmethod
    def migrate_legacy_content_types(cls, value: object) -> object:
        if not isinstance(value, dict):
            return value
        facts = value.get("image_facts")
        if not isinstance(facts, list):
            return value
        migrated = []
        for fact in facts:
            if isinstance(fact, dict) and "content_type" not in fact:
                fact = {**fact, "content_type": "infographic"}
            migrated.append(fact)
        return {**value, "image_facts": migrated}


class ContentResult(Schema):
    """Fact-grounded narrative evidence and storyline."""
    central_topic: str
    learning_objective: str
    key_messages: list[str]
    verified_facts: list[str]
    interpretations: list[str]
    missing_evidence: list[str]
    narrative_arc: list[str]
    closing_takeaway: str


class KeyTakeaway(Schema):
    """One ranked idea supported by the complete supplied evidence."""
    rank: int = Field(description="Importance rank from 1 through 3")
    title: str
    explanation: str
    highlight: str
    evidence: list[str] = Field(
        description="Concrete facts or supplied statements that support the idea",
    )
    claim_type: Literal["fact", "attributed_claim", "interpretation"]

    @model_validator(mode="after")
    def valid_rank(self):
        if self.rank not in (1, 2, 3):
            raise ValueError("Key takeaway rank must be 1, 2, or 3")
        return self


class KeyTakeawayResult(Schema):
    """Three ranked takeaways, or an empty result when summaries are disabled."""
    ideas: list[KeyTakeaway] = Field(max_length=3)
    evidence_gaps: list[str]

    @model_validator(mode="after")
    def valid_ranks(self):
        expected = list(range(1, len(self.ideas) + 1))
        if [idea.rank for idea in self.ideas] != expected:
            raise ValueError(f"Key takeaway ranks must be sequential: {expected}")
        if len(self.ideas) < 3 and not self.evidence_gaps:
            raise ValueError("Fewer than three takeaways requires an explicit evidence gap")
        return self


class SummaryScene(Schema):
    """One of two mobile-first summary scenes."""
    scene_number: int = Field(description="Summary scene number 1 or 2")
    title: str
    intro: str = Field(
        description=(
            "Scene 1 introductory sentence, or scene 2 attention question ending in a question mark"
        )
    )
    caption: str
    highlight: str
    visual_prompt: str
    narration: str
    duration: float = Field(
        ge=0.01,
        description="Planned display duration in seconds; must be at least 0.01",
    )
    takeaway_rank: int | None = Field(
        description=(
            "Ranked takeaway reference for legacy plans; synthesized summary scenes use null"
        ),
    )
    evidence_gap: bool
    evidence_note: str

    @model_validator(mode="after")
    def positive_duration(self):
        if self.scene_number not in (1, 2):
            raise ValueError("Summary scene number must be 1 or 2")
        if self.scene_number == 1 and self.takeaway_rank is not None:
            raise ValueError("Key Takeaways scene cannot carry a takeaway rank")
        if self.scene_number == 2 and self.takeaway_rank not in (None, 1):
            raise ValueError("One-line recap can only carry rank 1 or no rank")
        if self.duration <= 0:
            raise ValueError("Summary scene duration must be greater than zero")
        return self


class SummaryPlan(Schema):
    """Complete two-scene summary, independent from editorial narration."""
    enabled: bool
    language: str
    scenes: list[SummaryScene] = Field(max_length=2)

    @model_validator(mode="after")
    def valid_scene_count(self):
        if self.enabled and [scene.scene_number for scene in self.scenes] != [1, 2]:
            raise ValueError("An enabled summary plan requires exactly two sequential scenes")
        if not self.enabled and self.scenes:
            raise ValueError("A disabled summary plan cannot contain scenes")
        return self


class NarrationSegment(Schema):
    """One independently rendered narration section."""
    segment_id: int = Field(description="One-based narration segment ID")
    section: str = Field(description="Short section label")
    purpose: str = Field(description="Cognitive purpose: hook, explain, example, contrast, recap, action")
    key_idea: str = Field(description="One central idea the listener should retain")
    narration: str = Field(description="Complete spoken narration. No stage directions or visual directions.")
    emphasis_words: list[str] = Field(description="One to three important terms, if applicable")
    duration: float | None = Field(
        description="Requested minimum scene duration, when a presentation scene requires one",
    )
    source_image_index: int | None = Field(
        description="Input image explained by this segment; null only for an opening or image-free request.",
    )

    @model_validator(mode="after")
    def positive_duration(self):
        if self.duration is not None and self.duration <= 0:
            raise ValueError("Narration segment duration must be greater than zero")
        return self


class NarrationPlan(Schema):
    """Complete speech plan for a video."""
    title: str = Field(
        description=(
            "Exact concise, engaging, human-facing title for opening scene 1; "
            "must not copy the closing title"
        )
    )
    thesis: str
    language: str
    segments: list[NarrationSegment]
    final_recap: str
    closing_title: str = Field(
        default="",
        description="Closing title translated into the narration language.",
    )
    closing_call_to_action: str = Field(
        default="",
        description="Closing call to action translated into the narration language.",
    )

    @classmethod
    def __get_pydantic_json_schema__(cls, core_schema, handler):
        schema = handler(core_schema)
        schema["required"] = list(schema["properties"])
        return schema

    @model_validator(mode="before")
    @classmethod
    def migrate_legacy_segments(cls, value: object) -> object:
        """Load older plans without weakening the strict provider response schema."""
        if not isinstance(value, dict):
            return value
        segments = value.get("segments")
        if not isinstance(segments, list):
            return value
        migrated = []
        for segment in segments:
            if isinstance(segment, dict):
                segment = {
                    **segment,
                    "duration": segment.get("duration"),
                    "source_image_index": segment.get("source_image_index"),
                }
            migrated.append(segment)
        return {**value, "segments": migrated}


class VisualScene(Schema):
    """Visual treatment attached to one narration segment."""
    segment_id: int
    visual_type: Literal["image", "text_card"]
    image_index: int | None = Field(description="Zero-based input image index for image visual; null for text_card")
    title: str
    caption: str
    highlight: str = Field(description="Short key phrase to emphasize on screen")
    motion: Literal["zoom_in", "zoom_out", "pan_left", "pan_right", "static"]
    visual_reason: str = Field(description="Why this visual helps comprehension")

    @model_validator(mode="after")
    def valid_image_reference(self) -> VisualScene:
        if self.visual_type == "image" and self.image_index is None:
            raise ValueError("Image visuals require image_index")
        if self.visual_type == "text_card" and self.image_index is not None:
            raise ValueError("Text cards must not set image_index")
        return self


class VisualPlan(Schema):
    """Ordered visual treatment for all narration segments."""
    style: str
    scenes: list[VisualScene]


def summary_narration_plan(
    narration: NarrationPlan,
    summary: SummaryPlan,
) -> tuple[NarrationPlan, list[NarrationSegment], list[VisualScene]]:
    """Merge a summary after editorial segments while preserving editorial IDs and contracts."""
    summary_segments = [
        NarrationSegment(
            segment_id=len(narration.segments) + scene.scene_number,
            section=f"summary_{scene.scene_number}",
            purpose="recap",
            key_idea=scene.highlight,
            narration=scene.narration,
            emphasis_words=(
                [*bullet_lines(scene.caption)]
                if scene.scene_number == 1
                else [scene.highlight] if scene.highlight else []
            ),
            source_image_index=None,
            duration=scene.duration,
        )
        for scene in summary.scenes
    ]
    summary_visuals = [
        VisualScene(
            segment_id=len(narration.segments) + scene.scene_number,
            visual_type="text_card",
            image_index=None,
            title=scene.title,
            caption=(
                f"{scene.intro}\n{scene.caption}"
                if scene.scene_number == 1
                else scene.caption
            ),
            highlight=(
                scene.highlight
                if scene.scene_number == 1
                else scene.intro
            ),
            motion="static",
            visual_reason=scene.visual_prompt,
        )
        for scene in summary.scenes
    ]
    segments = [*narration.segments, *summary_segments]
    return (
        narration.model_copy(update={"segments": segments}),
        summary_segments,
        summary_visuals,
    )


@dataclass(frozen=True)
class ImageAsset:
    """Loaded source image and its normalized processing path."""
    index: int
    name: str
    path: Path
    api_path: Path
    width: int
    height: int
    content_type: ImageContentType = "infographic"

    def manifest(self) -> dict:
        return {
            "i": self.index,
            "name": self.name,
            "width": self.width,
            "height": self.height,
            "content_type": self.content_type,
        }


@dataclass(frozen=True)
class SentenceClip:
    """Timed sentence on the global narration timeline."""
    text: str
    start: float      # seconds on the global timeline
    duration: float

    @property
    def end(self) -> float:
        return self.start + self.duration


@dataclass(frozen=True)
class SegmentAudio:
    """Rendered audio segment with synchronized sentence timing."""
    segment_id: int
    path: Path
    start: float
    duration: float
    sentences: tuple[SentenceClip, ...]
    emphasis_words: tuple[str, ...] = ()

    @property
    def end(self) -> float:
        return self.start + self.duration

    def frame_count(self, fps: int) -> int:
        """Frames from cumulative boundaries, so rounding error never accumulates."""
        return max(1, round(self.end * fps) - round(self.start * fps))
