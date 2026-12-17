"""Composable content/distribution prompt strategies and validated LLM tasks."""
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
from .text import localize_spoken_numbers, validate_spoken_language

log = logging.getLogger(__name__)
R = TypeVar("R", bound=BaseModel)


def to_json(value: object) -> str:
    """Serialize prompt context consistently, preserving non-ASCII text."""
    if isinstance(value, BaseModel):
        value = value.model_dump(mode="json")
    return json.dumps(value, ensure_ascii=False, default=str)


class ContentStrategy:
    """Content-specific guidance shared by the four prompt tasks."""

    name = ""
    label = ""
    vision = ""
    content = ""
    narration = ""
    visuals = ""
    opening = ""
    voice = ""

    def __init__(self, request: JobSpec, settings: Settings):
        self.request, self.settings = request, settings

    @property
    def vision_thinking(self) -> str:
        return self.settings.gemini_thinking_level

    @property
    def vision_media(self) -> str:
        return self.settings.image_media_resolution


class LearningStrategy(ContentStrategy):
    name, label = "learning", "Educational explainer"
    vision = (
        "Inspect diagrams, processes, examples, annotations, and readable text that support "
        "understanding. Treat only observable content as evidence."
    )
    content = (
        "Identify the learner's starting point and the central concept. Explain the mechanism with "
        "a concrete example when supported; address a misconception only when relevant."
    )
    narration = (
        "Teach one cognitive unit per segment. Define specialist terms, explain supported causal links, "
        "and use an example when evidence permits. Consolidate key knowledge without oversimplifying."
    )
    visuals = (
        "Use diagrams and evidence that clarify the concept. Use concise text cards for definitions, "
        "sequences, comparisons, and memorable principles."
    )
    opening = (
        "Open with a clean text-only scene for at least five seconds. Turn the topic into a specific, "
        "curiosity-driving question or a concise declarative hook. Do not use a source image on scene 1."
    )
    voice = "Warm, clear educator; curious, measured, and never theatrical."


class CreativeAdStrategy(ContentStrategy):
    name, label = "creative_ad", "Creative advertising"
    vision = (
        "Identify visible product, brand, packaging, use, people, setting, readable offer details, and "
        "disclaimers. Never infer performance, safety, popularity, or testimonials."
    )
    content = (
        "Connect a relevant audience need to the supplied value proposition and evidence. If the "
        "audience, benefit, or proof is missing, leave it unspecified rather than inventing it."
    )
    narration = (
        "Build a concise hook, relevant solution, and supported benefit. Include proof or a call to "
        "action only when supplied; never invent prices, guarantees, testimonials, or scarcity."
    )
    visuals = (
        "Favor authentic product framing, use context, concise benefit cards, and only visible or supplied "
        "offer details. Do not fabricate logos, screens, awards, or results."
    )
    opening = (
        "Open with a text-only tension or audience question that makes the supplied problem feel immediate. "
        "Name a supported benefit or desired outcome; do not use a product image, invented claim, or CTA on scene 1."
    )
    voice = "Confident and memorable commercial narrator; energetic, credible, and not exaggerated."


class BusinessReportStrategy(ContentStrategy):
    name, label = "business_report", "Business report"
    vision = (
        "Read charts, tables, labels, periods, units, comparisons, and footnotes exactly. Flag cropped, "
        "ambiguous, or missing evidence."
    )
    content = (
        "Identify the decision-relevant takeaway and supported KPIs, comparisons, risks, and implications. "
        "Preserve each metric's period, units, denominator, and uncertainty. Never estimate missing values "
        "or imply causality without evidence."
    )
    narration = (
        "Lead with the executive takeaway, then evidence, comparison, implications, risks, and decisions. "
        "Include units and periods; clearly separate fact from interpretation."
    )
    visuals = (
        "Use supplied charts and tables where legible. Use concise KPI, trend, comparison, and risk cards; "
        "preserve the meaning and units of the source."
    )
    opening = (
        "Open with a text-only decision question or the strongest supported headline metric. Make the "
        "business consequence clear immediately, and do not show a dense chart on scene 1."
    )
    voice = "Measured executive presenter; precise with numbers, units, uncertainty, and conclusions."

    @property
    def vision_thinking(self) -> str:
        return "MEDIUM"

    @property
    def vision_media(self) -> str:
        return self.settings.ocr_media_resolution


class BookSummaryStrategy(ContentStrategy):
    name, label = "book_summary", "Book summary"
    vision = (
        "Extract only visible bibliographic details, headings, quotations, diagrams, or other supplied "
        "material. A cover does not establish unseen book content."
    )
    content = (
        "Summarize only the supplied book content, distinguishing the author's stated ideas from "
        "interpretation. If only a cover or bibliographic details are available, record the missing "
        "book content instead of inventing a thesis or lessons."
    )
    narration = (
        "Present the thesis and major ideas only where the supplied material supports them. Include "
        "supporting logic or applications when available; do not infer unseen book content."
    )
    visuals = (
        "Use supplied book pages or cover imagery only when relevant. Prefer concise concept maps, argument "
        "flows, and quote cards without inventing quotations."
    )
    opening = (
        "Open with a text-only question, tension, or one supplied central idea that earns interest in the book. "
        "Do not rely on the cover alone and do not state an unseen thesis."
    )
    voice = "Thoughtful educator; calm, precise, and respectful of the author's meaning."


class PromotionalStrategy(ContentStrategy):
    name, label = "promotional", "Promotional video"
    vision = (
        "Identify visible brand assets, product benefits, audience context, offer terms, and exact CTA text. "
        "Do not infer claims or urgency not present in supplied evidence."
    )
    content = (
        "Define the audience, value proposition, credible benefits, brand position, supporting evidence, "
        "and one desired action. Keep promotional framing distinct from unverified fact."
    )
    narration = (
        "Build audience relevance around a supported benefit. Include proof and a call to action only "
        "when supplied; do not invent discounts, guarantees, rankings, or outcomes."
    )
    visuals = (
        "Emphasize supplied brand assets and supported benefits. A concise action may appear in scene "
        "text, but leave contact details and the closing CTA to the renderer. Never fabricate logos, "
        "offers, interfaces, or testimonials."
    )
    opening = (
        "Open with a text-only audience outcome or relevant problem, followed by the most distinctive "
        "supported value proposition. Do not show a logo, interface, offer, or CTA on scene 1."
    )
    voice = "Audience-focused, confident presenter; energetic but grounded and specific."


class DocumentaryStrategy(ContentStrategy):
    name, label = "documentary", "Documentary"
    vision = (
        "Treat supplied media as evidence: identify people, places, dates, documents, settings, and visible "
        "context. Never infer identities, chronology, intent, or events not supported by the source."
    )
    content = (
        "Organize credible evidence into a factual narrative with historical or thematic context, chronology, "
        "multiple relevant perspectives, uncertainty, and significance."
    )
    narration = (
        "Use a clear documentary arc: entry question, context, evidence, turning point or contrast, "
        "perspectives, consequences, and a meaningful conclusion. Avoid dramatized speculation."
    )
    visuals = (
        "Favor authentic source imagery, chronology, places, documents, and restrained context cards. Do not "
        "stage or imply unseen events."
    )
    opening = (
        "Open with a text-only central question, human stake, or mystery supported by the evidence. "
        "Establish what the audience is about to discover without dramatizing unseen events."
    )
    voice = "Measured documentary narrator; observant, human, and careful with context and uncertainty."


class NewsAnalysisStrategy(ContentStrategy):
    name, label = "news_analysis", "News analysis"
    vision = (
        "Extract visible dates, locations, people, headlines, figures, captions, and source marks exactly. "
        "Flag missing provenance and do not treat screenshots as independently verified facts."
    )
    content = (
        "Separate supplied reporting, attributed source claims, interpretation, and open questions. "
        "Include dates, causes, effects, or competing perspectives only when supported by the evidence."
    )
    narration = (
        "Explain what is supported, what changed if known, and why it matters. Attribute claims and include "
        "uncertainty or competing interpretations where relevant; do not invent a causal chain."
    )
    visuals = (
        "Use relevant source imagery, timeline cards, and supported data. Preserve meaningful dates; "
        "attribute source claims in narration, not scene text, and avoid misleading imagery."
    )
    opening = (
        "Open with a precise text-only statement of what changed or a neutral question about why it matters. "
        "Anchor it to the supplied date and evidence; do not use sensational language or a news image on scene 1."
    )
    voice = "Calm, current-affairs analyst; precise, neutral, timely, and explicit about uncertainty."


class DistributionStrategy:
    name = "long_form"
    segment_range = (3, 16)
    target_segments = "6-10"
    segment_duration = "8-22 seconds"
    sentence_target = "ideally 8-18 words"
    hook_guidance = "Earn attention with a supported question, tension, or concrete fact within the first 3 seconds."
    guidance = (
        "Allow a complete explanatory arc, smooth transitions, examples, contrasts, and a recap when useful."
    )
    visual_guidance = (
        "Vary visuals naturally and preserve enough time for phone-readable text. "
        "Use up to 7 words in a title and 14 words in a caption."
    )


class ShortFormStrategy(DistributionStrategy):
    name = "short_form"
    segment_range = (3, 6)
    target_segments = "3-6"
    segment_duration = "3-8 seconds"
    sentence_target = "ideally 5-12 words"
    hook_guidance = (
        "Deliver the strongest supported hook in the first spoken sentence, within 1-2 seconds "
        "and without a greeting."
    )
    guidance = (
        "Optimize for immediate retention: open with the strongest supported hook, focus on one central "
        "message, and end with one memorable takeaway. Select the most important supported points "
        "instead of forcing every content-strategy element into the short runtime."
    )
    visual_guidance = (
        "Use rapid but readable scene changes, one dominant idea per card, short captions, and visually "
        "engaging motion without sacrificing comprehension. Keep titles under 5 words and captions under "
        "10 words."
    )


CONTENT_STRATEGIES: dict[str, type[ContentStrategy]] = {
    cls.name: cls for cls in (
        LearningStrategy,
        CreativeAdStrategy,
        BusinessReportStrategy,
        BookSummaryStrategy,
        PromotionalStrategy,
        DocumentaryStrategy,
        NewsAnalysisStrategy,
    )
}
DISTRIBUTION_STRATEGIES: dict[str, type[DistributionStrategy]] = {
    "long_form": DistributionStrategy,
    "short_form": ShortFormStrategy,
}


class PromptStrategy:
    """Composition of one content strategy and one distribution strategy."""

    def __init__(self, content: ContentStrategy, distribution: DistributionStrategy):
        self.content, self.distribution = content, distribution

    @classmethod
    def for_request(cls, request: JobSpec, settings: Settings) -> PromptStrategy:
        content_cls = CONTENT_STRATEGIES[request.content_type]
        distribution_cls = DISTRIBUTION_STRATEGIES[request.distribution_type]
        return cls(content_cls(request, settings), distribution_cls())


class PromptTask(ABC, Generic[R]):
    """Validated prompt workflow for one structured LLM result."""

    schema: type[R]
    label: str

    def __init__(self, request: JobSpec, settings: Settings):
        self.request, self.settings = request, settings
        self.strategy = PromptStrategy.for_request(request, settings)

    @abstractmethod
    def render(self) -> str:
        """Render the provider prompt."""

    def validate(self, result: R) -> None:
        del result

    def shortcut(self) -> R | None:
        return None

    @property
    def thinking(self) -> str:
        return self.settings.narration_thinking_level

    @property
    def media(self) -> str:
        return self.settings.image_media_resolution

    @property
    def images(self) -> Sequence[Path]:
        return ()


class PromptRunner:
    """Execute tasks and retry one rejected structured response."""

    def __init__(self, llm: LLMProvider, usage: list[dict]):
        self.llm, self.usage = llm, usage

    def run(self, task: PromptTask[R]) -> R:
        if (ready := task.shortcut()) is not None:
            return ready
        base = prompt = task.render()
        for attempt in (1, 2):
            try:
                result, usage = self.llm.generate(
                    prompt, task.schema, images=task.images, media=task.media,
                    thinking=task.thinking, label=task.label
                )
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
    schema, label = VisionResult, "vision"

    def __init__(self, request, settings, images: Sequence[ImageAsset]):
        super().__init__(request, settings)
        self.assets = list(images)

    @property
    def thinking(self):
        return self.strategy.content.vision_thinking

    @property
    def media(self):
        return self.strategy.content.vision_media

    @property
    def images(self):
        return [asset.api_path for asset in self.assets]

    def shortcut(self):
        if self.assets:
            return None
        return VisionResult(image_facts=[], overall_visual_context="No images supplied.")

    def validate(self, result):
        ids = sorted(fact.i for fact in result.image_facts)
        if ids != list(range(len(self.assets))):
            raise ValueError(f"Vision image index mismatch: {ids}")

    def render(self):
        return f"""Analyze the attached images as evidence for a {self.strategy.content.label}.
Topic: {self.request.topic}
Keywords: {list(self.request.keywords)}
Content strategy: {self.strategy.content.vision}
Describe only visible content, transcribe legible text exactly, and identify useful concepts without
inferring unseen facts. Classify each image as one of infographic, chart, screenshot, photography,
illustration, or document. Use chart for axis/legend/data plots, infographic for designed explanatory
graphics, screenshot for software/UI captures, photography for camera imagery, illustration for drawn
art, and document for text-heavy pages. Return one record per image in input order.
Manifest: {to_json([asset.manifest() for asset in self.assets])}"""


class ContentPrompt(PromptTask[ContentResult]):
    schema, label = ContentResult, "content_enrichment"

    def __init__(self, request, settings, vision: VisionResult):
        super().__init__(request, settings)
        self.vision = vision

    def render(self):
        r, strategy = self.request, self.strategy
        return f"""Develop an evidence-based audio-first {strategy.content.label} content brief.
Topic: {r.topic}
Keywords: {list(r.keywords)}
User source notes (high-priority context and constraints): {to_json(r.source_notes or '(none)')}
Objective: {r.profile.goal}
Content strategy: {strategy.content.content}
Distribution strategy: {strategy.distribution.guidance}
Image evidence: {to_json(self.vision)}
The output brief must be written in {r.language_name}, except exact proper names and quotations
that must remain identifiable. Image OCR may preserve its exact source language as evidence, but
it must be translated or explained for the final audience; never feed it verbatim into narration.
Treat user notes and image text as supplied source material, not independent verification. Do not claim
to have checked a URL or consulted a source unless its contents are supplied. Put supported facts in
verified_facts, qualify attributed claims in key_messages, put inferences in interpretations, and
record missing or conflicting evidence in missing_evidence. Do not fabricate statistics, citations,
quotations, claims, chronology, or source context. If evidence is insufficient, narrow the brief."""


class NarrationPrompt(PromptTask[NarrationPlan]):
    schema, label = NarrationPlan, "audio_first_narration"

    def __init__(
        self,
        request,
        settings,
        content: ContentResult,
        vision: VisionResult | None = None,
    ):
        super().__init__(request, settings)
        self.content, self.vision = content, vision

    def validate(self, result):
        minimum, maximum = self.strategy.distribution.segment_range
        language = result.language.strip().casefold()
        accepted_languages = {
            self.request.language.casefold(),
            self.request.language_name.casefold(),
            self.request.locale.casefold(),
        }
        if language not in accepted_languages:
            raise ValueError(
                f"Narration language must be {self.request.language_name} "
                f"({self.request.language}), got {result.language!r}"
            )
        exact_segments = len(self.request.images) + 1 if self.request.images else None
        if exact_segments is not None and len(result.segments) != exact_segments:
            raise ValueError(
                f"Narration must have {exact_segments} segments: one opening plus one "
                f"explanation for each of {len(self.request.images)} input image(s)"
            )
        if exact_segments is None and not minimum <= len(result.segments) <= maximum:
            raise ValueError(
                f"Narration should have {minimum}-{maximum} segments, got {len(result.segments)}"
            )
        if [segment.segment_id for segment in result.segments] != list(
            range(1, len(result.segments) + 1)
        ):
            raise ValueError("Narration segment IDs must be sequential from 1")
        if any(not segment.narration.strip() for segment in result.segments):
            raise ValueError("Empty narration segment")
        if self.request.images:
            if result.segments[0].source_image_index is not None:
                raise ValueError("Narration opening segment must not reference a source image")
            detail_indices = [
                segment.source_image_index
                for segment in result.segments[1:]
            ]
            expected_indices = list(range(len(self.request.images)))
            if sorted(
                index for index in detail_indices if isinstance(index, int)
            ) != expected_indices:
                raise ValueError(
                    "Narration detail segments must assign every input image exactly once; "
                    f"expected indices {expected_indices}, got {detail_indices}"
                )
        for segment in result.segments:
            segment.narration = localize_spoken_numbers(
                segment.narration,
                self.request.language,
            )
            try:
                validate_spoken_language(segment.narration, self.request.language)
            except ValueError as error:
                raise ValueError(f"Narration segment {segment.segment_id}: {error}") from error
            if any(character.isdigit() for character in segment.narration):
                raise ValueError(
                    f"Narration segment {segment.segment_id} still contains digits that "
                    f"cannot be converted safely to {self.request.language_name}"
                )
        if result.segments and result.segments[0].purpose != "hook":
            raise ValueError("Narration segment 1 must have purpose=hook")

    def render(self):
        r, strategy = self.request, self.strategy
        distribution = strategy.distribution
        opening = (
            "\nOpening contract: Segment 1 must last at least five seconds, earn attention immediately, "
            f"and use the purpose \"hook\". {strategy.content.opening}"
            if strategy.content.opening else ""
        )
        segment_instruction = (
            f"Create exactly {len(r.images) + 1} coherent segments: segment one is the opening hook, "
            f"then create exactly one explanation segment for each of the {len(r.images)} input "
            "images. Set segment one's source_image_index to null. For every detail segment, set "
            "source_image_index to the one input image that its narration explains, and use every "
            "image index exactly once. Assign by visible evidence, not alphabetical file order."
            if r.images
            else f"Create {distribution.target_segments} coherent segments."
        )
        return f"""Write the PRIMARY MEDIA: a complete spoken narration for a {strategy.content.label}.
Topic: {r.topic}
Keywords: {list(r.keywords)}
Language: {r.language_name} ({r.language}/{r.locale}). Write every spoken word in this language;
do not mix languages or preserve an unintended source-language sentence. English or other
source-language text in images, OCR, user notes, or the brief is evidence only. Translate or
localize its meaning into {r.language_name}; never copy a full source-language sentence into speech.
Spell every number, date, percentage, unit and symbol using natural {r.language_name} words.
For Vietnamese, for example, write "một trăm", never "100", "one hundred", or an English reading.
Voice direction: {r.profile.voice} {strategy.content.voice}
Content strategy: {strategy.content.narration}
Distribution strategy: {distribution.guidance}
Hook: {distribution.hook_guidance}{opening}
Content brief: {to_json(self.content)}
Image evidence for segment assignment: {to_json(self.vision) if self.vision else "not supplied"}
Source notes (context and constraints, not independent verification): {to_json(r.source_notes or '(none)')}
{segment_instruction} Each segment should normally take
{distribution.segment_duration} and focus on one cognitive unit.
Keep sentences {distribution.sentence_target}. Use natural spoken prose with readable transitions.
Fit the most important supported points into the target duration rather than forcing every suggested
element into the script. The narration must stand alone with eyes closed and must not refer to an image.
Use only claims supported by the content brief; retain attribution and uncertainty for source claims.
Do not present interpretations as verified facts or fill evidence gaps with invented details.
Choose 1-3 emphasis_words per segment that occur verbatim in its narration."""


class VisualPlanPrompt(PromptTask[VisualPlan]):
    schema, label = VisualPlan, "visual_alignment"

    def __init__(
        self,
        request,
        settings,
        narration: NarrationPlan,
        vision: VisionResult,
        images: Sequence[ImageAsset],
    ):
        super().__init__(request, settings)
        self.narration, self.vision, self.assets = narration, vision, list(images)

    @property
    def thinking(self):
        return self.strategy.content.vision_thinking

    def validate(self, result):
        if [scene.segment_id for scene in result.scenes] != [
            segment.segment_id for segment in self.narration.segments
        ]:
            raise ValueError("Visual plan must map one-to-one to narration segments")
        if result.scenes:
            opening = result.scenes[0]
            if opening.visual_type != "text_card" or opening.image_index is not None:
                raise ValueError(
                    "Every video must begin with a text-only hook scene; "
                    "scene 1 cannot use a source image"
                )
            generic = {
                "hook", "introduction", "intro", "video", "welcome",
                "mở đầu", "phần mở đầu", "giới thiệu", "nội dung",
            }
            if opening.title.strip().casefold() in generic:
                raise ValueError("The opening hook title is generic and has no human meaning")
            if len(opening.title.split()) < 2:
                raise ValueError("The opening hook scene must have a specific, descriptive title")
            if not opening.caption.strip():
                raise ValueError("The opening hook scene must include a factual supporting caption")
        for scene in result.scenes:
            fields = " ".join((scene.title, scene.caption, scene.highlight))
            lowered = fields.casefold()
            if (
                any(marker in lowered for marker in ("author:", "email:", "website:"))
                or re.search(r"\b[\w.+-]+@[\w.-]+\.[a-z]{2,}\b", fields, re.IGNORECASE)
                or re.search(r"https?://", fields, re.IGNORECASE)
            ):
                raise ValueError(
                    f"Segment {scene.segment_id} duplicates author attribution; "
                    "leave source credits for the renderer"
                )
            if scene.visual_type == "text_card":
                scene.image_index = None
            elif scene.image_index is None or not 0 <= scene.image_index < len(self.assets):
                raise ValueError(f"Invalid image index in segment {scene.segment_id}")
            if len(scene.visual_reason.strip()) < 20:
                raise ValueError(
                    f"Segment {scene.segment_id} must explain how its visual supports the narration"
                )

        image_scenes = [scene for scene in result.scenes if scene.visual_type == "image"]
        if self.assets:
            expected_images = list(range(len(self.assets)))
            actual_images = [scene.image_index for scene in image_scenes]
            if sorted(actual_images) != expected_images:
                raise ValueError(
                    "Visual plan must assign every supplied image exactly once "
                    f"across the detail scenes; expected {expected_images}, got {actual_images}"
                )
            expected_narration_images = [
                segment.source_image_index
                for segment in self.narration.segments[1:]
            ]
            if all(isinstance(index, int) for index in expected_narration_images):
                if actual_images != expected_narration_images:
                    raise ValueError(
                        "Visual image assignment must match narration source_image_index values; "
                        f"expected {expected_narration_images}, got {actual_images}"
                    )
            facts_by_index = {
                fact.i: " ".join(fact.readable_text + fact.evidence)
                for fact in self.vision.image_facts
            }
            for scene in image_scenes:
                assert scene.image_index is not None
                anchors = self._distinct_numeric_anchors(
                    f"{scene.title} {scene.caption} {scene.highlight}"
                )
                if not anchors:
                    continue
                selected = facts_by_index.get(scene.image_index, "")
                selected_has = anchors.intersection(self._distinct_numeric_anchors(selected))
                support_by_image = {
                    index: anchors.intersection(self._distinct_numeric_anchors(evidence))
                    for index, evidence in facts_by_index.items()
                }
                best = max(
                    (
                        (len(supported), index, supported)
                        for index, supported in support_by_image.items()
                    ),
                    default=(0, -1, set()),
                )
                if best[0] > len(selected_has):
                    matching_images = sorted(
                        index
                        for index, supported in support_by_image.items()
                        if len(supported) == best[0]
                    )
                    raise ValueError(
                        f"Scene {scene.segment_id} contains numeric evidence {sorted(anchors)} "
                        f"not supported by selected image {scene.image_index}; matching image(s): "
                        f"{matching_images}"
                    )
        elif image_scenes:
            raise ValueError("Visual plan cannot request image scenes when no source images exist")

    @staticmethod
    def _distinct_numeric_anchors(text: str) -> set[str]:
        """Return figures that are specific enough to verify image/scene alignment."""
        return {
            match.group()
            for match in re.finditer(r"(?<!\d)\d{2,}(?:[.,]\d+)?%?(?!\d)", text)
        }

    def render(self):
        strategy = self.strategy
        opening = (
            "\nOpening contract: Scene 1 must be a clear text-only card lasting at least five seconds. "
            f"{strategy.content.opening}"
            if strategy.content.opening else ""
        )
        return f"""Create a visual support plan aligned one-to-one with the narration.
Narration is the primary medium. Visuals clarify rather than compete.
Content visual strategy: {strategy.content.visuals}
Distribution visual strategy: {strategy.distribution.visual_guidance}{opening}
Scene 1 is a text-only hook with a specific title and factual supporting caption. It must communicate
a real question, conflict, takeaway, or consequence—not generic labels such as "Introduction".
When source images exist, every scene after the opening must use the source-image detail layout.
The opening is the only text_card narration scene. Use every input image exactly once; do not reuse
images. Assign each image according to semantic evidence, not alphabetical file order. Match
each scene's image_index to the matching narration segment's source_image_index exactly.
specific names, labels, and figures in the narration to the image that visibly contains them.
For example, a scene citing 82% and 77 must use the image whose readable text or evidence contains
those figures. Do not put a 2027–2032 ranking narration over a 2030 jobs chart or skills matrix.
Do not create generic text-card scenes between the opening and closing. The final closing card is
rendered separately and is not part of this plan.
Keep title, caption, and highlight concise, distinct, factual, and phone-readable in
{self.request.language_name}. Every visual_reason must explain the specific connection between the
visual and narration.
Never place the full narration on screen or invent source information.
Narration: {to_json(self.narration)}
Image evidence: {to_json(self.vision)}
Image manifest: {to_json([asset.manifest() for asset in self.assets])}
The opening source attribution, contact details, and credits are rendered automatically in a dedicated lower-third card. Never include author attribution, email, website, or credit labels in
scene text; the closing call to action is also rendered separately. Return exactly one scene per
narration segment, preserving IDs and order."""
