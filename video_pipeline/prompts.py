"""One class per LLM task: what to ask, how to call, and how to judge the answer."""
from __future__ import annotations

import json
import logging
import re
from abc import ABC, abstractmethod
from collections.abc import Sequence
from pathlib import Path
from typing import Generic, TypeVar

from pydantic import BaseModel

from .ai import InvalidResponse, LLMProvider
from .config import Settings
from .jobs import JobSpec
from .models import ContentResult, ImageAsset, NarrationPlan, VisionResult, VisualPlan

log = logging.getLogger(__name__)
R = TypeVar("R", bound=BaseModel)


def to_json(value) -> str:
    return json.dumps(value, ensure_ascii=False)


class PromptTask(ABC, Generic[R]):
    """Validated prompt workflow for one structured LLM result."""
    schema: type[R]
    label: str

    def __init__(self, request: JobSpec, settings: Settings):
        self.request, self.settings = request, settings

    @abstractmethod
    def render(self) -> str:
        """The prompt text."""

    def validate(self, result: R) -> None:
        """Raise ValueError to reject an answer."""

    def shortcut(self) -> R | None:
        """An answer that needs no model call."""
        return None

    @property
    def thinking(self) -> str:
        return self.settings.gemini_thinking_level

    @property
    def media(self) -> str:
        return self.settings.image_media_resolution

    @property
    def images(self) -> Sequence[Path]:
        return ()


class PromptRunner:
    """Executes prompt tasks with retries, validation, and usage capture."""
    """Executes tasks; a rejected answer gets one corrective retry."""

    def __init__(self, llm: LLMProvider, usage: list[dict]):
        self.llm, self.usage = llm, usage

    def run(self, task: PromptTask[R]) -> R:
        if (ready := task.shortcut()) is not None:
            return ready
        prompt = base = task.render()
        for attempt in (1, 2):
            try:
                result, usage = self.llm.generate(
                    prompt, task.schema, images=task.images, media=task.media,
                    thinking=task.thinking, label=task.label)
                self.usage.append(usage)
                task.validate(result)
                return result
            except ValueError as error:
                if isinstance(error, InvalidResponse):
                    self.usage.append(error.usage)
                if attempt == 2:
                    raise
                log.warning("Rejected %s: %s. Retrying.", task.schema.__name__, error)
                prompt = f"{base}\n\nYour previous answer was rejected: {error}. Fix this."
        raise AssertionError("unreachable")


class VisionPrompt(PromptTask[VisionResult]):
    """Extracts observable facts and visual context from input images."""
    schema, label = VisionResult, "vision"

    def __init__(self, request, settings, images: Sequence[ImageAsset]):
        super().__init__(request, settings)
        self.assets = list(images)

    @property
    def _is_report(self) -> bool:
        return self.request.video_type == "business_report"

    @property
    def thinking(self):
        return "MEDIUM" if self._is_report else self.settings.gemini_thinking_level

    @property
    def media(self):
        return self.settings.ocr_media_resolution if self._is_report else self.settings.image_media_resolution

    @property
    def images(self):
        return [a.api_path for a in self.assets]

    def shortcut(self):
        if self.assets:
            return None
        return VisionResult(image_facts=[], overall_visual_context="No images supplied.")

    def validate(self, result):
        ids = sorted(f.i for f in result.image_facts)
        if ids != list(range(len(self.assets))):
            raise ValueError(f"Vision image index mismatch: {ids}")

    def render(self):
        return f"""Analyze the attached images as evidence for a narrated explainer. Topic: {self.request.topic}. Keywords: {list(self.request.keywords)}.
Return one fact record per image in input order. Describe only visible content; transcribe legible text exactly; do not infer unseen facts. Identify concepts the image can genuinely illustrate. Manifest: {to_json([a.manifest() for a in self.assets])}"""


class ContentPrompt(PromptTask[ContentResult]):
    """Builds fact-grounded content from source vision output."""
    schema, label = ContentResult, "content_enrichment"

    def __init__(self, request, settings, vision: VisionResult):
        super().__init__(request, settings)
        self.vision = vision

    @property
    def thinking(self):
        return self.settings.narration_thinking_level

    def render(self):
        r = self.request
        return f"""Develop accurate content for an audio-first video.
Topic: {r.topic}
Keywords: {list(r.keywords)}
User source notes (highest priority): {r.source_notes or '(none)'}
Video objective: {r.profile.goal}
Image evidence: {to_json(self.vision.model_dump())}
Create a coherent learning path. Separate verified facts from interpretations. Do not fabricate statistics, citations, quotations or source claims. If evidence is insufficient, state the gap and keep the explanation conceptual. Focus on what a listener should understand and remember."""


class NarrationPrompt(PromptTask[NarrationPlan]):
    """Writes a timed, evidence-based narration plan."""
    schema, label = NarrationPlan, "audio_first_narration"

    def __init__(self, request, settings, content: ContentResult):
        super().__init__(request, settings)
        self.content = content

    @property
    def thinking(self):
        return self.settings.narration_thinking_level

    def validate(self, result):
        if not 3 <= len(result.segments) <= 16:
            raise ValueError(f"Narration should have 3-16 segments, got {len(result.segments)}")
        if [s.segment_id for s in result.segments] != list(range(1, len(result.segments) + 1)):
            raise ValueError("Narration segment IDs must be sequential from 1")
        if any(not s.narration.strip() for s in result.segments):
            raise ValueError("Empty narration segment")

    def render(self):
        r = self.request
        return f"""Write the PRIMARY MEDIA: a complete spoken narration. Images are secondary visual aids, not the structure of the story.
Topic: {r.topic}
Keywords: {list(r.keywords)}
Language: {r.language_name}
Style: {r.profile.voice}
Objective: {r.profile.goal}
Content brief: {to_json(self.content.model_dump())}
Source notes: {r.source_notes or '(none)'}
Create 6-12 coherent narration segments (adapt to topic complexity), each focused on ONE cognitive unit. Structure: hook/context, explain the core idea, mechanism/causal chain, concrete example or analogy, contrast/common misconception, practical implication, recap. Do not force every step if irrelevant.
The first sentence must earn attention within three seconds: a concrete question, tension or surprising supported fact, never a greeting or "today we will".
Each segment should normally take 8-22 seconds when spoken. Keep sentences short (ideally under 20 words) so subtitles stay readable. Use transitions between segments. The narration must stand alone with eyes closed: never refer to an image. Use natural spoken prose. Repeat key terms for retention without redundancy. Do not add facts absent from the content brief.
For each segment choose 1-3 emphasis_words or short phrases that appear verbatim in its narration; they are highlighted in the subtitles. Return segments in exact playback order."""


class VisualPlanPrompt(PromptTask[VisualPlan]):
    """Maps narration segments to supported visual treatments."""
    schema, label = VisualPlan, "visual_alignment"

    def __init__(self, request, settings, narration: NarrationPlan, vision: VisionResult,
                 images: Sequence[ImageAsset]):
        super().__init__(request, settings)
        self.narration, self.vision, self.assets = narration, vision, list(images)

    def validate(self, result):
        if [s.segment_id for s in result.scenes] != [s.segment_id for s in self.narration.segments]:
            raise ValueError("Visual plan must map one-to-one to narration segments")
        for scene in result.scenes:
            fields = " ".join((scene.title, scene.caption, scene.highlight))
            lowered = fields.casefold()
            if (any(marker in lowered for marker in ("author:", "email:", "website:"))
                    or re.search(r"\b[\w.+-]+@[\w.-]+\.[a-z]{2,}\b", fields, re.IGNORECASE)
                    or re.search(r"https?://", fields, re.IGNORECASE)):
                raise ValueError(
                    f"Segment {scene.segment_id} duplicates author attribution; "
                    "leave source credits for the renderer"
                )
            index = scene.image_index
            if scene.visual_type == "text_card":
                scene.image_index = None  # harmless model slip
            elif index is None or not 0 <= index < len(self.assets):
                raise ValueError(f"Invalid image index in segment {scene.segment_id}")

    def render(self):
        return f"""Create a visual support plan aligned to this narration.
Narration is the main medium. Visuals should clarify, not compete with listening.
Use an input image only when it genuinely illustrates the segment. Reuse an image if useful; do not force all images into the video. If no image fits, choose text_card. Use text cards for definitions, short frameworks, sequences, contrasts or key numbers. Keep on-screen text short and phone-readable, in {self.request.language_name}; never place the full narration on screen. Do not invent information. For text_card, image_index must be null. For image, image_index must be a valid zero-based index from the manifest.
Vary motion between consecutive scenes; use static for screenshots, tables and dense text.
Narration: {to_json(self.narration.model_dump())}
Image evidence: {to_json(self.vision.model_dump())}
Image manifest: {to_json([a.manifest() for a in self.assets])}
The opening credit (author, email and website) is rendered automatically in a dedicated lower-third card. Never include source attribution, contact details, credit labels, email addresses, or website URLs in title, caption or highlight for any scene. For the first scene, use a strong topic title, one short framing sentence, and a distinct hook highlight. Avoid long captions because the lower third and subtitles reserve their own safe areas.
Return exactly one visual scene for every narration segment, preserving segment_id and order. Keep title <= 7 words and caption <= 14 words. Do not repeat the same idea or text across highlight, title and caption; each field must add distinct information or remain concise."""
