"""Composable content/distribution prompt strategies and validated LLM tasks."""

from __future__ import annotations

import json
import logging
import re
import unicodedata
from abc import ABC, abstractmethod
from collections.abc import Sequence
from pathlib import Path
from typing import Generic, TypeVar

from pydantic import BaseModel

from .ai import InvalidResponse, LLMProvider
from .ai_prompts import render_prompt
from .config import Settings
from .jobs import JobSpec
from .models import (
    ContentResult,
    ImageAsset,
    KeyTakeaway,
    KeyTakeawayResult,
    NarrationPlan,
    SummaryPlan,
    VisionResult,
    VisualPlan,
)
from .text import bullet_lines, localize_spoken_numbers, split_sentences, validate_spoken_language

log = logging.getLogger(__name__)
R = TypeVar("R", bound=BaseModel)
SUMMARY_TEXT_WORD_LIMIT = 20

SUMMARY_OVERVIEW_TITLES = {
    "de": "Kernaussagen",
    "en": "Key Takeaways",
    "es": "Ideas clave",
    "fr": "Points clés",
    "id": "Poin utama",
    "ja": "重要なポイント",
    "ko": "핵심 요약",
    "th": "ประเด็นสำคัญ",
    "vi": "Điểm chính",
    "zh": "重点摘要",
}
SUMMARY_RECAP_TITLES = {
    "de": "Zusammenfassung in einem Satz",
    "en": "One-line recap",
    "es": "Resumen en una frase",
    "fr": "Récapitulatif en une phrase",
    "id": "Rekap satu kalimat",
    "ja": "一文要約",
    "ko": "한 줄 요약",
    "th": "สรุปหนึ่งบรรทัด",
    "vi": "Tóm tắt một câu",
    "zh": "一句话总结",
}
_INSIGNIFICANT_TERMS = {
    "about",
    "and",
    "are",
    "can",
    "các",
    "cho",
    "của",
    "does",
    "for",
    "from",
    "giúp",
    "has",
    "have",
    "into",
    "là",
    "more",
    "một",
    "những",
    "one",
    "that",
    "the",
    "this",
    "và",
    "with",
}


def to_json(value: object) -> str:
    """Serialize prompt context consistently, preserving non-ASCII text."""
    if isinstance(value, BaseModel):
        value = value.model_dump(mode="json")
    return json.dumps(value, ensure_ascii=False, default=str)


def _presentation_metadata(request: JobSpec) -> str:
    """Serialize closing-frame context without treating it as source evidence."""
    return to_json(
        {
            "final_title": request.source_metadata.final_title,
            "call_to_action": request.source_metadata.call_to_action,
        }
    )


def _meaningful_terms(value: str) -> set[str]:
    normalized = unicodedata.normalize("NFC", value).casefold()
    return {
        term
        for term in re.findall(r"[^\W_]+", normalized, flags=re.UNICODE)
        if len(term) >= 3 and term not in _INSIGNIFICANT_TERMS
    }


def _supports(base: str, evidence: str, *, minimum: int = 2) -> bool:
    base_terms = _meaningful_terms(base)
    evidence_terms = _meaningful_terms(evidence)
    return len(base_terms & evidence_terms) >= minimum


def _same_displayed_meaning(spoken: str, displayed: str) -> bool:
    spoken = _displayed_text(spoken)
    displayed = _displayed_text(displayed)
    if spoken == displayed:
        return True
    displayed_terms = _meaningful_terms(displayed)
    return bool(displayed_terms) and _supports(
        spoken,
        displayed,
        minimum=min(2, len(displayed_terms)),
    )


def _displayed_text(text: str) -> str:
    return text.rstrip(":.!?。！？").strip().casefold()


def _with_sentence_terminal(text: str, language: str) -> str:
    value = text.strip()
    if not value:
        return value
    if value.endswith((".", "。", "!", "！", "?", "？")):
        return value
    return value + ("。" if language in {"ja", "zh"} else ".")


def _normalize_generated_language(value: str, request: JobSpec) -> str:
    """Accept equivalent code/name/locale combinations and return the canonical code."""
    accepted = {
        request.language.casefold(),
        request.language_name.casefold(),
        request.locale.casefold(),
    }
    tokens = [
        token.strip(" ()").casefold()
        for token in re.split(r"[/,|]+", value.replace("(", "/").replace(")", ""))
        if token.strip(" ()")
    ]
    if tokens and all(token in accepted for token in tokens):
        return request.language
    return value.strip().casefold()


class ContentStrategy:
    """Content-specific guidance shared by validated generation tasks."""

    name = ""
    label = ""
    vision = ""
    content = ""
    narration = ""
    visuals = ""
    opening = ""
    summary = ""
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
    summary = (
        "Rank fundamental concepts, mechanisms, and practical lessons. The final idea must add a distinct "
        "lesson or application supported by the supplied material."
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
    summary = (
        "Rank the audience need, the central creative idea, and a supported benefit. Never elevate an "
        "invented product result, testimonial, price, or offer."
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
    summary = (
        "Rank the decision-relevant KPI or finding, the strongest supported comparison or risk, and the "
        "clearest decision implication. Preserve metric periods, units, denominators, and uncertainty."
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
    summary = (
        "Rank the author's supplied thesis and central arguments. Distinguish the author's claims from "
        "interpretation, and never infer lessons from a cover or missing book pages."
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
    summary = (
        "Rank the value proposition, strongest supported audience benefit, and brand position or desired "
        "action. Keep contact details and the closing CTA out of the summary."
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
    summary = (
        "Rank consequential historical or thematic facts, relevant perspectives, and broader significance. "
        "Preserve chronology and uncertainty without dramatized speculation."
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
    summary = (
        "Rank what changed, why it matters, and the strongest attribution, uncertainty, or remaining question. "
        "Keep claims attributed and do not manufacture a causal chain."
    )
    voice = "Calm, current-affairs analyst; precise, neutral, timely, and explicit about uncertainty."


class DistributionStrategy:
    name = "long_form"
    segment_range = (7, 13)  # one opening hook plus 6-12 explanation scenes
    target_segments = "7-13"
    segment_duration = "8-22 seconds"
    duration_range = (8.0, 22.0)
    title_limit = 7
    caption_limit = 14
    sentence_target = "ideally 8-18 words"
    hook_guidance = "Earn attention with a supported question, tension, or concrete fact within the first 3 seconds."
    guidance = "Allow a complete explanatory arc, smooth transitions, examples, contrasts, and a recap when useful."
    visual_guidance = (
        "Vary visuals naturally and preserve enough time for phone-readable text. "
        "Use up to 7 words in a title and 14 words in a caption."
    )


class ShortFormStrategy(DistributionStrategy):
    name = "short_form"
    segment_range = (2, 6)  # one opening hook plus 1-5 explanation scenes
    target_segments = "2-6"
    segment_duration = "3-8 seconds"
    duration_range = (3.0, 8.0)
    title_limit = 4
    caption_limit = 9
    sentence_target = "ideally 5-12 words"
    hook_guidance = (
        "Deliver the strongest supported hook in the first spoken sentence, within 1-2 seconds and without a greeting."
    )
    guidance = (
        "Optimize for immediate retention: open with the strongest supported hook, focus on one central "
        "message, and end with one memorable takeaway. Select the most important supported points "
        "instead of forcing every content-strategy element into the short runtime."
    )
    visual_guidance = (
        "Use rapid but readable scene changes, one dominant idea per card, short captions, and visually "
        "engaging motion without sacrificing comprehension. Keep titles under 5 words and captions under "
        "10 words (at most 4 and 9 words, respectively)."
    )


CONTENT_STRATEGIES: dict[str, type[ContentStrategy]] = {
    cls.name: cls
    for cls in (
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


class SummaryVisualPlanner:
    """Prompt guidance for summary cards rendered inside the existing 9:16 compositor."""

    @staticmethod
    def guidance(request: JobSpec, strategy: PromptStrategy) -> str:
        distribution = strategy.distribution
        title_limit = f"at most {distribution.title_limit + 4}"
        caption_limit = f"at most {SUMMARY_TEXT_WORD_LIMIT}"
        overview_title = SUMMARY_OVERVIEW_TITLES[request.language]
        recap_title = SUMMARY_RECAP_TITLES[request.language]
        return (
            f"Design for a 9:16 mobile frame with one dominant headline, strong contrast, consistent "
            f"typography and spacing, and clear safe-zone placement. Write every title, caption, "
            f"highlight, and bullet in {request.language_name}; translate English phrases instead of "
            f"mixing source-language copy. The internal visual direction may use established design "
            f"terminology when needed because it is never rendered or narrated. Use {title_limit} words "
            "in titles and "
            f"{caption_limit} words in captions when that length preserves the complete meaning. "
            "Never cut a thought mid-clause just to satisfy brevity. Every visual_prompt must leave "
            f"subtitles clear at the bottom. Scene 1 uses the exact localized header {overview_title!r} "
            "with a natural introductory sentence immediately below it, followed by exactly three "
            f"newline-separated bullets. Generate the intro dynamically in {request.language_name}; "
            'it must naturally communicate "In summary, there are three important ideas to remember." '
            "Tailor the wording to the video when that preserves this complete meaning. The intro and "
            "all bullets use one left-aligned text column. "
            "Each bullet is a complete, human-readable idea, normally 5-12 words. "
            f"Scene 2 uses the exact localized header {recap_title!r}, "
            "with one concise attention question above the exact highest-ranked idea as its answer. "
            "Show the question as the highlighted line and the answer as the main caption. Keep the "
            f"intro, question, answer, and every bullet at no more than {SUMMARY_TEXT_WORD_LIMIT} words."
        )


class SummaryNarrationGenerator:
    """Shared localization and speech guidance for summary-only narration."""

    @staticmethod
    def guidance(request: JobSpec, strategy: PromptStrategy) -> str:
        return (
            f"Write narration in {request.language_name} ({request.locale}) with natural "
            f"{request.language_name} speech. Keep sentences {strategy.distribution.sentence_target}. "
            "Spell numbers, dates, percentages, units, and symbols naturally; never copy unintended OCR "
            "language into speech. Keep narration concise, preserve attribution and uncertainty, and "
            "communicate the same supported meaning as the displayed text without repeating the whole "
            "editorial narration. Scene 1 narration must contain exactly four sentences in visual "
            "order: the introductory subtitle first, then each bullet sentence. The narration intro "
            'must preserve the complete meaning of "In summary, there are three important ideas to '
            'remember." and use the same language and meaning as the displayed introductory subtitle. '
            "Scene 2 narration must contain exactly two sentences in visual order: the attention "
            "question, then the highest-ranked takeaway as the answer."
        )

    @staticmethod
    def normalize(request: JobSpec, scene_number: int, text: str) -> str:
        normalized = localize_spoken_numbers(text, request.language)
        try:
            validate_spoken_language(normalized, request.language)
        except ValueError as error:
            raise ValueError(f"Summary scene {scene_number}: {error}") from error
        if any(character.isdigit() for character in normalized):
            raise ValueError(
                f"Summary scene {scene_number} still contains digits that cannot be converted safely "
                f"to {request.language_name}"
            )
        return normalized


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

    def repair(self, result: R, error: ValueError) -> R | None:
        """Return a safe final-attempt repair for an otherwise rejected result."""
        del result, error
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
            result: R | None = None
            try:
                result, usage = self.llm.generate(
                    prompt, task.schema, images=task.images, media=task.media, thinking=task.thinking, label=task.label
                )
                self.usage.append(usage)
                task.validate(result)
                return result
            except ValueError as error:
                if isinstance(error, InvalidResponse):
                    self.usage.append(error.usage)
                if attempt == 2:
                    repaired = task.repair(result, error) if result is not None else None
                    if repaired is not None:
                        task.validate(repaired)
                        return repaired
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
        if len(self.assets) == 1 and len(result.image_facts) == 1:
            expected_index = self.assets[0].index
            if result.image_facts[0].i != expected_index:
                log.warning(
                    "Vision normalized local image index %s to manifest index %s",
                    result.image_facts[0].i,
                    expected_index,
                )
                result.image_facts[0].i = expected_index
        ids = sorted(fact.i for fact in result.image_facts)
        expected = sorted(asset.index for asset in self.assets)
        if ids != expected:
            raise ValueError(f"Vision image index mismatch: expected {expected}, got {ids}")

    def render(self):
        expected = [asset.index for asset in self.assets]
        count_instruction = (
            f"There is exactly one attached image. Return exactly one image_facts record and use "
            f"manifest index {expected[0]} for its i field; do not omit it or return a different index."
            if len(expected) == 1
            else (
                f"There are exactly {len(expected)} attached images. Return exactly "
                f"{len(expected)} image_facts records using these manifest indices in order: {expected}."
            )
        )
        return render_prompt(
            "vision.txt",
            content_label=self.strategy.content.label,
            topic=self.request.topic,
            keywords=list(self.request.keywords),
            content_vision=self.strategy.content.vision,
            count_instruction=count_instruction,
            manifest=to_json([asset.manifest() for asset in self.assets]),
        )


class ContentPrompt(PromptTask[ContentResult]):
    schema, label = ContentResult, "content_enrichment"

    def __init__(self, request, settings, vision: VisionResult):
        super().__init__(request, settings)
        self.vision = vision

    def render(self):
        r, strategy = self.request, self.strategy
        return render_prompt(
            "content.txt",
            content_label=strategy.content.label,
            topic=r.topic,
            keywords=list(r.keywords),
            source_notes=to_json(r.source_notes or "(none)"),
            objective=r.profile.goal,
            content_strategy=strategy.content.content,
            distribution_strategy=strategy.distribution.guidance,
            vision=to_json(self.vision),
            language_name=r.language_name,
            presentation_metadata=_presentation_metadata(r),
        )


class ContentVerificationPrompt(PromptTask[ContentResult]):
    """Reconcile the enriched brief against the complete supplied evidence."""

    schema, label = ContentResult, "content_verification"

    def __init__(
        self,
        request: JobSpec,
        settings: Settings,
        content: ContentResult,
        vision: VisionResult,
    ):
        super().__init__(request, settings)
        self.content, self.vision = content, vision

    def render(self):
        r = self.request
        return render_prompt(
            "content_verification.txt",
            topic=to_json(r.topic),
            source_notes=to_json(r.source_notes or "(none)"),
            content=to_json(self.content),
            vision=to_json(self.vision),
            language_name=r.language_name,
            language=r.language,
            locale=r.locale,
            presentation_metadata=_presentation_metadata(r),
        )


class KeyTakeawayExtractor(PromptTask[KeyTakeawayResult]):
    """Extract and rank exactly three distinct, supported ideas from all source material."""

    schema, label = KeyTakeawayResult, "key_takeaway_extraction"

    def __init__(
        self,
        request: JobSpec,
        settings: Settings,
        content: ContentResult,
        vision: VisionResult,
        narration: NarrationPlan,
    ):
        super().__init__(request, settings)
        self.content, self.vision, self.narration = content, vision, narration

    def shortcut(self):
        if self.request.summary_enabled:
            return None
        return KeyTakeawayResult(ideas=[], evidence_gaps=["Summary disabled by request."])

    def repair(self, result: KeyTakeawayResult, error: ValueError) -> KeyTakeawayResult | None:
        del error
        if self.request.language != "vi":
            return None
        replacements = (
            (r"\bAI literacy\b", "năng lực trí tuệ nhân tạo"),
            (r"\bKey Takeaways\b", "Điểm chính"),
            (r"\bkey takeaways\b", "điểm chính"),
            (r"\bKey Ideas?\b", "Ý chính"),
            (r"\bkey ideas?\b", "ý chính"),
            (r"\boverview\b", "tổng quan"),
            (r"\binsights?\b", "ý chính"),
            (r"\bsummary\b", "tóm tắt"),
        )
        changed = False
        repaired = result.model_copy(deep=True)
        for idea in repaired.ideas:
            for field in ("title", "highlight", "explanation"):
                original = getattr(idea, field)
                translated = original
                for pattern, replacement in replacements:
                    translated = re.sub(pattern, replacement, translated, flags=re.IGNORECASE)
                if translated != original:
                    setattr(idea, field, translated)
                    changed = True
        if not changed:
            return None
        log.warning("Translated known English takeaway terminology into Vietnamese")
        return repaired

    def validate(self, result):
        if self.request.summary_enabled and len(result.ideas) != 3:
            raise ValueError("Key Takeaways requires exactly three distinct ideas")
        source_statements = [
            *self.content.verified_facts,
            *self.content.key_messages,
            *self.content.interpretations,
            self.content.closing_takeaway,
            *self.content.narrative_arc,
            *[
                text
                for fact in self.vision.image_facts
                for text in (
                    fact.description,
                    *fact.readable_text,
                    *fact.evidence,
                    *fact.concepts,
                )
                if text.strip()
            ],
        ]
        editorial_statements = [
            self.narration.thesis,
            self.narration.final_recap,
            *[segment.key_idea for segment in self.narration.segments],
            *[segment.narration for segment in self.narration.segments],
        ]
        normalized = [
            re.sub(r"\W+", " ", f"{idea.title} {idea.explanation}".casefold()).strip() for idea in result.ideas
        ]
        if len(set(normalized)) != len(normalized):
            raise ValueError("Key takeaways must be distinct and non-overlapping")
        for idea in result.ideas:
            if not idea.evidence:
                raise ValueError(f"Key takeaway {idea.rank} has no supporting evidence")
            if not idea.title.strip() or not idea.explanation.strip() or not idea.highlight.strip():
                raise ValueError(f"Key takeaway {idea.rank} is incomplete")
            highlight_words = len(idea.highlight.split())
            if highlight_words > SUMMARY_TEXT_WORD_LIMIT:
                raise ValueError(
                    f"Key takeaway {idea.rank} highlight exceeds the word limit: "
                    f"{highlight_words} words (maximum {SUMMARY_TEXT_WORD_LIMIT})"
                )
            self._validate_visible_text(idea.title, f"takeaway {idea.rank} title")
            self._validate_visible_text(idea.highlight, f"takeaway {idea.rank} highlight")
            self._validate_visible_text(idea.explanation, f"takeaway {idea.rank} explanation")
            supported_evidence = [
                evidence
                for evidence in idea.evidence
                if any(_supports(source, evidence, minimum=1) for source in source_statements)
            ]
            if not supported_evidence:
                raise ValueError(f"Key takeaway {idea.rank} evidence does not align with the verified content brief")
            idea_text = f"{idea.title} {idea.highlight} {idea.explanation}"
            if not any(_supports(idea_text, evidence, minimum=1) for evidence in supported_evidence):
                raise ValueError(f"Key takeaway {idea.rank} wording is not supported by its evidence")
            if not any(_supports(idea_text, statement, minimum=1) for statement in editorial_statements):
                raise ValueError(f"Key takeaway {idea.rank} is not connected to the approved editorial narration")

    def _validate_visible_text(self, text: str, label: str) -> None:
        try:
            validate_spoken_language(text, self.request.language)
        except ValueError as error:
            raise ValueError(f"{label} must be written in {self.request.language_name}") from error

    def render(self):
        r, strategy = self.request, self.strategy
        return render_prompt(
            "key_takeaways.txt",
            content_label=strategy.content.label,
            content_summary=strategy.content.summary,
            language_name=r.language_name,
            topic=r.topic,
            keywords=list(r.keywords),
            source_notes=to_json(r.source_notes or "(none)"),
            content=to_json(self.content),
            vision=to_json(self.vision),
            narration=to_json(self.narration),
            presentation_metadata=_presentation_metadata(r),
        )


class SummarySceneGenerator(PromptTask[SummaryPlan]):
    """Generate two evidence-grounded summary scenes before the renderer's final CTA."""

    schema, label = SummaryPlan, "key_takeaway_summary"

    def __init__(
        self,
        request: JobSpec,
        settings: Settings,
        takeaways: KeyTakeawayResult,
        content: ContentResult,
        narration: NarrationPlan,
    ):
        super().__init__(request, settings)
        self.takeaways, self.content, self.narration = takeaways, content, narration

    def shortcut(self):
        if self.request.summary_enabled:
            return None
        return SummaryPlan(enabled=False, language=self.request.language, scenes=[])

    def _localized_takeaways(self) -> dict[int, KeyTakeaway]:
        localized = {}
        for idea in self.takeaways.ideas:
            try:
                for text in (idea.title, idea.highlight, idea.explanation):
                    validate_spoken_language(text, self.request.language)
            except ValueError:
                continue
            localized[idea.rank] = idea
        return localized

    def _localized_takeaway_highlights(self) -> dict[int, str]:
        return {rank: idea.highlight.strip() for rank, idea in self._localized_takeaways().items()}

    def repair(self, result: SummaryPlan, error: ValueError) -> SummaryPlan | None:
        del error
        repaired = False
        overview_title = SUMMARY_OVERVIEW_TITLES[self.request.language]
        recap_title = SUMMARY_RECAP_TITLES[self.request.language]
        ranked = self._localized_takeaway_highlights()
        if result.scenes:
            overview = result.scenes[0]
            if overview.title.strip() != overview_title:
                overview.title = overview_title
                repaired = True
            if overview.highlight.strip() != overview_title:
                overview.highlight = overview_title
                repaired = True
            normalized_bullets = [ranked[rank] for rank in sorted(ranked)]
            normalized_caption = "\n".join(f"• {bullet}" for bullet in normalized_bullets)
            if overview.caption != normalized_caption:
                overview.caption = normalized_caption
                repaired = True
            if overview.evidence_note:
                overview.evidence_note = ""
                repaired = True
            overview.takeaway_rank = None
            overview.evidence_gap = False
            if overview.intro.strip():
                canonical_narration = " ".join(
                    sentence.rstrip(".。") + ("。" if self.request.language in {"ja", "zh"} else ".")
                    for sentence in [overview.intro.rstrip(":.：。"), *normalized_bullets]
                )
                if overview.narration != canonical_narration:
                    overview.narration = canonical_narration
                    repaired = True
        if len(result.scenes) == 2:
            recap = result.scenes[1]
            if recap.title.strip() != recap_title:
                recap.title = recap_title
                repaired = True
            strongest = ranked.get(1)
            if strongest and recap.highlight.strip() != strongest:
                recap.highlight = strongest
                repaired = True
            if strongest and _displayed_text(recap.caption) != _displayed_text(strongest):
                recap.caption = strongest
                repaired = True
            if strongest and recap.intro.strip():
                canonical_recap_narration = " ".join(
                    (
                        _with_sentence_terminal(recap.intro, self.request.language),
                        _with_sentence_terminal(strongest, self.request.language),
                    )
                )
                if recap.narration != canonical_recap_narration:
                    recap.narration = canonical_recap_narration
                    repaired = True
                repaired = True
            recap.takeaway_rank = 1 if strongest else None
            recap.evidence_gap = strongest is None
        return result if repaired else None

    def validate(self, result):
        result.language = _normalize_generated_language(result.language, self.request)
        if result.language != self.request.language:
            raise ValueError(
                f"Summary language must be {self.request.language_name} "
                f"({self.request.language}), got {result.language!r}"
            )
        if result.enabled != self.request.summary_enabled:
            raise ValueError(f"Summary enabled state must match the request ({self.request.summary_enabled})")
        if not result.enabled:
            return
        if len(result.scenes) != 2:
            raise ValueError("An enabled summary plan requires exactly two scenes")
        distribution = self.strategy.distribution
        minimum, maximum = distribution.duration_range
        ideas_by_rank = self._localized_takeaways()
        overview = result.scenes[0]
        recap = result.scenes[1]
        if len(ideas_by_rank) != 3 or set(ideas_by_rank) != {1, 2, 3}:
            raise ValueError("Key Takeaways requires exactly three localized ideas")
        bullets = bullet_lines(overview.caption)
        overview_title = SUMMARY_OVERVIEW_TITLES[self.request.language]
        recap_title = SUMMARY_RECAP_TITLES[self.request.language]
        if overview.title.strip() != overview_title:
            log.warning(
                "Summary overview title normalized to %s for %s",
                overview_title,
                self.request.language,
            )
            overview.title = overview_title
        if overview.highlight.strip() != overview_title:
            overview.highlight = overview_title
        if recap.title.strip() != recap_title:
            recap.title = recap_title
        if not recap.intro.strip():
            raise ValueError("One-line recap has no attention question")
        if len(split_sentences(recap.intro)) != 1 or not recap.intro.rstrip().endswith(("?", "？")):
            raise ValueError("One-line recap intro must be exactly one question")
        expected_bullets = [
            ideas_by_rank[rank].highlight.strip()
            for rank in range(1, len(ideas_by_rank) + 1)
        ]
        if bullets != expected_bullets:
            if len(bullets) != 3:
                raise ValueError("Summary scene 1 must contain exactly three bullet points")
            raise ValueError("Summary scene 1 bullets must match ranked takeaways in order")
        canonical_caption = "\n".join(f"• {bullet}" for bullet in expected_bullets)
        if overview.caption != canonical_caption:
            log.warning("Summary overview bullets normalized from ranked takeaways")
            overview.caption = canonical_caption
        if not overview.intro.strip():
            raise ValueError("Summary scene 1 has no introductory subtitle")
        if len(split_sentences(overview.intro)) != 1:
            raise ValueError("Summary scene 1 intro must be one sentence")
        if overview.evidence_note.strip():
            raise ValueError("Summary scene 1 must not contain an evidence note")
        if not overview.narration.strip():
            raise ValueError("Summary scene 1 has empty narration")
        narration_sentences = split_sentences(overview.narration)
        spoken_sequence = [overview.intro.rstrip(":.!?。！？"), *expected_bullets]
        if len(narration_sentences) != len(spoken_sequence) or any(
            sentence.rstrip(":.!?。！？").strip().casefold()
            != expected.rstrip(":.!?。！？").strip().casefold()
            for sentence, expected in zip(narration_sentences, spoken_sequence)
        ):
            raise ValueError(
                "Summary scene 1 narration must follow the intro and all three bullets in visual order"
            )
        if len(split_sentences(recap.caption)) != 1:
            raise ValueError("One-line recap must contain exactly one concise sentence")
        if not recap.narration.strip():
            raise ValueError("Summary scene 2 has empty narration")
        recap_narration = split_sentences(recap.narration)
        if len(recap_narration) != 2 or any(
            spoken.rstrip(":.!?。！？").strip().casefold()
            != displayed.rstrip(":.!?。！？").strip().casefold()
            for spoken, displayed in zip(recap_narration, (recap.intro, recap.caption))
        ):
            raise ValueError(
                "One-line recap narration must follow the attention question and answer in visual order"
            )
        recap_caption_words = len(recap.caption.split())
        if recap_caption_words > SUMMARY_TEXT_WORD_LIMIT:
            raise ValueError(
                "Summary scene 2 caption exceeds the word limit: "
                f"{recap_caption_words} words (maximum {SUMMARY_TEXT_WORD_LIMIT})"
            )
        if expected_bullets:
            if recap.takeaway_rank not in (None, 1):
                recap.takeaway_rank = 1
            recap.takeaway_rank = 1
            recap.evidence_gap = False
            strongest = ideas_by_rank[1]
            if _displayed_text(recap.caption) != _displayed_text(strongest.highlight):
                raise ValueError("One-line recap answer must be the highest-ranked takeaway")
            recap.highlight = strongest.highlight
        else:
            recap.takeaway_rank = None
            recap.evidence_gap = True
        overview.takeaway_rank = None
        overview.evidence_gap = len(expected_bullets) < 3
        for scene in result.scenes:
            visible_items = (
                [scene.intro, *expected_bullets]
                if scene.scene_number == 1
                else [scene.intro, scene.caption]
            )
            caption_words = max((len(item.split()) for item in visible_items), default=0)
            valid_caption = caption_words <= SUMMARY_TEXT_WORD_LIMIT
            if not valid_caption:
                raise ValueError(
                    f"Summary scene {scene.scene_number} visible text exceeds the word limit: "
                    f"{caption_words} words (maximum {SUMMARY_TEXT_WORD_LIMIT})"
                )
            if scene.scene_number == 1:
                for bullet_index, bullet in enumerate(expected_bullets, 1):
                    if self.request.language in {"de", "en", "es", "fr", "id", "vi"} and len(bullet.split()) < 4:
                        raise ValueError(
                            f"Summary overview bullet {bullet_index} is a fragment; write a complete thought"
                        )
            if not minimum <= scene.duration <= maximum:
                raise ValueError(
                    f"Summary scene {scene.scene_number} duration {scene.duration:.1f}s is outside "
                    f"the {minimum:g}-{maximum:g}s {self.request.distribution_type} range"
                )
            if not scene.visual_prompt.strip():
                raise ValueError(f"Summary scene {scene.scene_number} has no visual direction")
            for field_name, value in (
                ("title", scene.title),
                ("intro", scene.intro),
                ("caption", scene.caption),
                ("highlight", scene.highlight),
                ("evidence_note", scene.evidence_note),
            ):
                values = bullet_lines(value) if field_name == "caption" else (value,)
                try:
                    for line in values:
                        validate_spoken_language(line, self.request.language)
                except ValueError as error:
                    raise ValueError(
                        f"Summary scene {scene.scene_number} {field_name} must be written in "
                        f"{self.request.language_name}"
                    ) from error
                if self.request.language == "vi" and re.search(
                    r"\b(?:key takeaways?|key ideas?|overview|insights?|summary)\b",
                    value,
                    re.IGNORECASE,
                ):
                    log.warning(
                        "Summary scene %s %s contains a common English label in localized text",
                        scene.scene_number,
                        field_name,
                    )
            fields = " ".join(
                (
                    scene.title,
                    scene.intro,
                    scene.caption,
                    scene.highlight,
                    scene.visual_prompt,
                    scene.evidence_note,
                )
            )
            protected_closing = {
                self.request.source_metadata.final_title.strip().casefold(),
                self.request.source_metadata.call_to_action.strip().casefold(),
            }
            if (
                re.search(r"\b[\w.+-]+@[\w.-]+\.[a-z]{2,}\b", fields, re.IGNORECASE)
                or re.search(r"https?://", fields, re.IGNORECASE)
                or any(marker in fields.casefold() for marker in ("author:", "email:", "website:"))
                or any(value and value in fields.casefold() for value in protected_closing)
            ):
                raise ValueError(f"Summary scene {scene.scene_number} duplicates attribution or closing CTA content")
            scene.narration = SummaryNarrationGenerator.normalize(
                self.request,
                scene.scene_number,
                scene.narration,
            )

    def render(self):
        r, strategy = self.request, self.strategy
        minimum, maximum = strategy.distribution.duration_range
        return render_prompt(
            "summary_scenes.txt",
            content_label=strategy.content.label,
            content_summary=strategy.content.summary,
            distribution_type=r.distribution_type,
            minimum_duration=f"{minimum:g}",
            maximum_duration=f"{maximum:g}",
            visual_guidance=SummaryVisualPlanner.guidance(r, strategy),
            narration_guidance=SummaryNarrationGenerator.guidance(r, strategy),
            language_name=r.language_name,
            takeaways=to_json(self.takeaways),
            content=to_json(self.content),
            narration=to_json(self.narration),
            presentation_metadata=_presentation_metadata(r),
        )


class SummaryRuntimeRepair(SummarySceneGenerator):
    """Shorten measured-overlong summary narration without changing the approved presentation."""

    label = "summary_runtime_repair"

    def __init__(
        self,
        request,
        settings,
        takeaways,
        content,
        narration,
        summary: SummaryPlan,
        conflicts: list[tuple[int, float, float]],
    ):
        super().__init__(request, settings, takeaways, content, narration)
        self.summary = summary
        self.conflicts = conflicts

    def render(self):
        conflict_text = ", ".join(
            f"scene {scene_number}: measured {duration:.1f}s, hard maximum {maximum:g}s, "
            f"target at or below {maximum * 0.85:.1f}s"
            for scene_number, duration, maximum in self.conflicts
        )
        return render_prompt(
            "summary_runtime_repair.txt",
            base=super().render(),
            conflicts=conflict_text,
            summary=to_json(self.summary),
        )

    def validate(self, result):
        affected = {scene_number for scene_number, _, _ in self.conflicts}
        if len(result.scenes) != len(self.summary.scenes):
            raise ValueError("Runtime repair changed the summary scene count")
        result.language = _normalize_generated_language(result.language, self.request)
        if result.enabled != self.summary.enabled or result.language != self.summary.language:
            raise ValueError("Runtime repair changed the approved summary contract")
        for original, repaired in zip(self.summary.scenes, result.scenes):
            if original.scene_number not in affected:
                if repaired != original:
                    raise ValueError(f"Runtime repair changed unaffected summary scene {original.scene_number}")
                continue
            original_fields = original.model_dump(exclude={"narration"})
            repaired_fields = repaired.model_dump(exclude={"narration"})
            if repaired_fields != original_fields:
                raise ValueError(f"Runtime repair changed presentation metadata for scene {original.scene_number}")
            repaired.narration = SummaryNarrationGenerator.normalize(
                self.request,
                repaired.scene_number,
                repaired.narration,
            )
            if not repaired.narration.strip():
                raise ValueError(f"Summary scene {repaired.scene_number} has empty narration")
            if repaired.scene_number == 1:
                expected = [
                    repaired.intro,
                    *(idea.highlight for idea in sorted(
                        self._localized_takeaways().values(),
                        key=lambda idea: idea.rank,
                    )),
                ]
                actual = split_sentences(repaired.narration)
                if len(actual) != 4 or any(
                    not _same_displayed_meaning(spoken, displayed)
                    for spoken, displayed in zip(actual, expected)
                ):
                    raise ValueError(
                        "Summary scene 1 narration must follow the intro and all three bullets in visual order"
                    )
            else:
                idea = self._localized_takeaways().get(1)
                expected = [repaired.intro, idea.highlight if idea is not None else repaired.caption]
                actual = split_sentences(repaired.narration)
                if len(actual) != 2 or any(
                    not _same_displayed_meaning(spoken, displayed)
                    for spoken, displayed in zip(actual, expected)
                ):
                    raise ValueError(
                        "One-line recap narration must follow the attention question and answer in visual order"
                    )

    def repair(self, result: SummaryPlan, error: ValueError) -> SummaryPlan | None:
        """Keep approved presentation fields while retaining provider-shortened narration."""
        del error
        if len(result.scenes) != len(self.summary.scenes):
            return None

        affected = {scene_number for scene_number, _, _ in self.conflicts}
        repaired = self.summary.model_copy(deep=True)
        generated = {scene.scene_number: scene for scene in result.scenes}
        ranked = self._localized_takeaways()
        for scene in repaired.scenes:
            if scene.scene_number in affected and scene.scene_number in generated:
                if ranked:
                    scene.narration = generated[scene.scene_number].narration
        log.warning(
            "Summary runtime repair restored approved presentation metadata for scenes %s",
            sorted(affected),
        )
        return repaired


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
        maximum_explanations = self.strategy.distribution.segment_range[1] - 1
        if len(request.images) > maximum_explanations:
            raise ValueError(
                f"{request.distribution_type} supports at most {maximum_explanations} "
                f"input images, got {len(request.images)}"
            )
        self.content, self.vision = content, vision

    def validate(self, result):
        minimum, maximum = self.strategy.distribution.segment_range
        result.language = _normalize_generated_language(result.language, self.request)
        if result.language != self.request.language:
            raise ValueError(
                f"Narration language must be {self.request.language_name} "
                f"({self.request.language}), got {result.language!r}"
            )
        if not minimum <= len(result.segments) <= maximum:
            raise ValueError(f"Narration should have {minimum}-{maximum} segments, got {len(result.segments)}")
        if [segment.segment_id for segment in result.segments] != list(range(1, len(result.segments) + 1)):
            raise ValueError("Narration segment IDs must be sequential from 1")
        if any(not segment.narration.strip() for segment in result.segments):
            raise ValueError("Empty narration segment")
        if self.request.images:
            if result.segments[0].source_image_index is not None:
                raise ValueError("Narration opening segment must not reference a source image")
            detail_indices = [segment.source_image_index for segment in result.segments[1:]]
            expected_indices = list(range(len(self.request.images)))
            if sorted(index for index in detail_indices if isinstance(index, int)) != expected_indices:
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
        if any(segment.purpose == "hook" for segment in result.segments[1:]):
            raise ValueError("Only narration segment 1 can have purpose=hook")

    def render(self):
        r, strategy = self.request, self.strategy
        distribution = strategy.distribution
        minimum_explanations = distribution.segment_range[0] - 1
        maximum_explanations = distribution.segment_range[1] - 1
        opening = (
            "\nOpening contract: Segment 1 must last at least five seconds, earn attention immediately, "
            f'and use the purpose "hook". {strategy.content.opening}'
            if strategy.content.opening
            else ""
        )
        segment_instruction = (
            f"Create {distribution.target_segments} coherent segments: exactly one opening hook and "
            f"{minimum_explanations}-{maximum_explanations} explanation scenes. Set segment one's "
            "source_image_index to null. Use every supplied image exactly once across explanation "
            "scenes by assigning its index to the narration segment that explains it. For additional "
            "explanation scenes without a source image, set source_image_index to null and present a "
            "self-contained text-card idea. Assign images by visible evidence, not file order."
            if r.images
            else f"Create {distribution.target_segments} coherent segments."
        )
        return render_prompt(
            "narration.txt",
            content_label=strategy.content.label,
            topic=r.topic,
            keywords=list(r.keywords),
            language_name=r.language_name,
            language=r.language,
            locale=r.locale,
            voice_direction=r.profile.voice,
            content_voice=strategy.content.voice,
            content_narration=strategy.content.narration,
            distribution_strategy=distribution.guidance,
            hook_guidance=distribution.hook_guidance,
            opening=opening,
            content=to_json(self.content),
            vision=to_json(self.vision) if self.vision else "not supplied",
            source_notes=to_json(r.source_notes or "(none)"),
            presentation_metadata=_presentation_metadata(r),
            segment_instruction=segment_instruction,
            minimum_segments=distribution.segment_range[0],
            maximum_segments=distribution.segment_range[1],
            segment_duration=distribution.segment_duration,
            sentence_target=distribution.sentence_target,
        )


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

    def repair(self, result: VisualPlan, error: ValueError) -> VisualPlan | None:
        del error
        if not self.assets or len(result.scenes) != len(self.narration.segments):
            return None
        expected_images = list(range(len(self.assets)))
        narration_images = [segment.source_image_index for segment in self.narration.segments[1:]]
        if sorted(index for index in narration_images if isinstance(index, int)) != expected_images:
            return None

        repaired = result.model_copy(deep=True)
        changed = False
        for scene, image_index in zip(repaired.scenes[1:], narration_images):
            if image_index is None:
                if scene.visual_type != "text_card" or scene.image_index is not None:
                    scene.visual_type = "text_card"
                    scene.image_index = None
                    changed = True
            elif scene.visual_type != "image" or scene.image_index != image_index:
                scene.visual_type = "image"
                scene.image_index = image_index
                changed = True
        if changed:
            log.warning(
                "Visual plan image assignments repaired from narration bindings: %s",
                narration_images,
            )
            return repaired
        return None

    def validate(self, result):
        if [scene.segment_id for scene in result.scenes] != [segment.segment_id for segment in self.narration.segments]:
            raise ValueError("Visual plan must map one-to-one to narration segments")
        if result.scenes:
            opening = result.scenes[0]
            if opening.visual_type != "text_card" or opening.image_index is not None:
                raise ValueError(
                    "Every video must begin with a text-only hook scene; scene 1 cannot use a source image"
                )
            generic = {
                "hook",
                "introduction",
                "intro",
                "video",
                "welcome",
                "mở đầu",
                "phần mở đầu",
                "giới thiệu",
                "nội dung",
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
                    f"Segment {scene.segment_id} duplicates author attribution; leave source credits for the renderer"
                )
            if scene.visual_type == "text_card":
                scene.image_index = None
            elif scene.image_index is None or not 0 <= scene.image_index < len(self.assets):
                raise ValueError(f"Invalid image index in segment {scene.segment_id}")
            if len(scene.visual_reason.strip()) < 20:
                raise ValueError(f"Segment {scene.segment_id} must explain how its visual supports the narration")

        image_scenes = [scene for scene in result.scenes if scene.visual_type == "image"]
        if self.assets:
            expected_images = list(range(len(self.assets)))
            actual_images = []
            for scene in image_scenes:
                if scene.image_index is None:
                    raise ValueError(f"Image scene {scene.segment_id} has no image index")
                actual_images.append(scene.image_index)
            if sorted(actual_images) != expected_images:
                raise ValueError(
                    "Visual plan must assign every supplied image exactly once "
                    f"across the detail scenes; expected {expected_images}, got {actual_images}"
                )
            expected_narration_images = [segment.source_image_index for segment in self.narration.segments[1:]]
            paired_images = []
            for scene, image_index in zip(result.scenes[1:], expected_narration_images):
                if image_index is None:
                    if scene.visual_type != "text_card" or scene.image_index is not None:
                        raise ValueError(
                            f"Scene {scene.segment_id} must be a text card because its narration has no source image"
                        )
                    continue
                paired_images.append(image_index)
                if scene.visual_type != "image" or scene.image_index != image_index:
                    raise ValueError(
                        "Visual image assignment must match narration source_image_index values; "
                        f"expected {paired_images}, got {actual_images}"
                    )
            facts_by_index = {fact.i: " ".join(fact.readable_text + fact.evidence) for fact in self.vision.image_facts}
            for scene in image_scenes:
                assert scene.image_index is not None
                anchors = self._distinct_numeric_anchors(f"{scene.title} {scene.caption} {scene.highlight}")
                if not anchors:
                    continue
                selected = facts_by_index.get(scene.image_index, "")
                selected_has = anchors.intersection(self._distinct_numeric_anchors(selected))
                support_by_image = {
                    index: anchors.intersection(self._distinct_numeric_anchors(evidence))
                    for index, evidence in facts_by_index.items()
                }
                best = max(
                    ((len(supported), index, supported) for index, supported in support_by_image.items()),
                    default=(0, -1, set()),
                )
                if best[0] > len(selected_has):
                    matching_images = sorted(
                        index for index, supported in support_by_image.items() if len(supported) == best[0]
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
        return {match.group() for match in re.finditer(r"(?<!\d)\d{2,}(?:[.,]\d+)?%?(?!\d)", text)}

    def render(self):
        strategy = self.strategy
        narration_images = [segment.source_image_index for segment in self.narration.segments[1:]]
        image_binding_instruction = (
            "For each integer in this segment-ordered mapping, visual_type MUST be image and "
            f"image_index MUST match: {narration_images}. Each null mapping MUST be a text_card "
            "with image_index null."
            if self.assets
            else ""
        )
        opening = (
            "\nOpening contract: Scene 1 must be a clear text-only card lasting at least five seconds. "
            f"{strategy.content.opening}"
            if strategy.content.opening
            else ""
        )
        return render_prompt(
            "visual_plan.txt",
            content_visuals=strategy.content.visuals,
            distribution_visual_strategy=strategy.distribution.visual_guidance,
            opening=opening,
            image_binding_instruction=image_binding_instruction,
            language_name=self.request.language_name,
            narration=to_json(self.narration),
            vision=to_json(self.vision),
            manifest=to_json([asset.manifest() for asset in self.assets]),
            presentation_metadata=_presentation_metadata(self.request),
        )
