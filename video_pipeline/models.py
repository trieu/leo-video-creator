"""LLM response schemas and internal timeline objects."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class Schema(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ImageFact(Schema):
    i: int = Field(description="Zero-based source image index")
    description: str = Field(description="Only visible content")
    readable_text: list[str] = Field(description="Exact readable text, empty when none")
    evidence: list[str] = Field(description="Verifiable facts visible in this image")
    concepts: list[str] = Field(description="Topics or concepts this image could illustrate")
    quality: str


class VisionResult(Schema):
    image_facts: list[ImageFact]
    overall_visual_context: str


class ContentResult(Schema):
    central_topic: str
    learning_objective: str
    key_messages: list[str]
    verified_facts: list[str]
    interpretations: list[str]
    missing_evidence: list[str]
    narrative_arc: list[str]
    closing_takeaway: str


class NarrationSegment(Schema):
    segment_id: int = Field(description="One-based narration segment ID")
    section: str = Field(description="Short section label")
    purpose: str = Field(description="Cognitive purpose: hook, explain, example, contrast, recap, action")
    key_idea: str = Field(description="One central idea the listener should retain")
    narration: str = Field(description="Complete spoken narration. No stage directions or visual directions.")
    emphasis_words: list[str] = Field(description="One to three important terms, if applicable")


class NarrationPlan(Schema):
    title: str
    thesis: str
    language: str
    segments: list[NarrationSegment]
    final_recap: str


class VisualScene(Schema):
    segment_id: int
    visual_type: Literal["image", "text_card"]
    image_index: int | None = Field(description="Zero-based input image index for image visual; null for text_card")
    title: str
    caption: str
    highlight: str = Field(description="Short key phrase to emphasize on screen")
    motion: Literal["zoom_in", "zoom_out", "pan_left", "pan_right", "static"]
    visual_reason: str = Field(description="Why this visual helps comprehension")


class VisualPlan(Schema):
    style: str
    scenes: list[VisualScene]


@dataclass(frozen=True)
class ImageAsset:
    index: int
    name: str
    path: Path
    api_path: Path
    width: int
    height: int

    def manifest(self) -> dict:
        return {"i": self.index, "name": self.name, "width": self.width, "height": self.height}


@dataclass(frozen=True)
class SentenceClip:
    text: str
    start: float      # seconds on the global timeline
    duration: float

    @property
    def end(self) -> float:
        return self.start + self.duration


@dataclass(frozen=True)
class SegmentAudio:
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
