"""LLM response schemas and internal timeline objects."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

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


class NarrationSegment(Schema):
    """One independently rendered narration section."""
    segment_id: int = Field(description="One-based narration segment ID")
    section: str = Field(description="Short section label")
    purpose: str = Field(description="Cognitive purpose: hook, explain, example, contrast, recap, action")
    key_idea: str = Field(description="One central idea the listener should retain")
    narration: str = Field(description="Complete spoken narration. No stage directions or visual directions.")
    emphasis_words: list[str] = Field(description="One to three important terms, if applicable")
    source_image_index: int | None = Field(
        description="Input image explained by this segment; null only for an opening or image-free request.",
    )


class NarrationPlan(Schema):
    """Complete speech plan for a video."""
    title: str
    thesis: str
    language: str
    segments: list[NarrationSegment]
    final_recap: str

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
            if isinstance(segment, dict) and "source_image_index" not in segment:
                segment = {**segment, "source_image_index": None}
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
