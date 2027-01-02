"""Runtime settings, request validation, language and profile tables."""

from __future__ import annotations

import math
import os
from collections.abc import Mapping
from dataclasses import dataclass, field, fields
from typing import Literal, get_args

SUPPORTED_EXTENSIONS = frozenset({".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff", ".avif"})
THINKING_LEVELS = ("LOW", "MEDIUM", "HIGH")
DEFAULT_TOTAL_GENERATED_IMAGES = 1

LANGUAGES = {
    "vi": ("Vietnamese", "vi-VN"),
    "en": ("English", "en-US"),
    "ja": ("Japanese", "ja-JP"),
    "ko": ("Korean", "ko-KR"),
    "zh": ("Chinese", "cmn-CN"),
    "fr": ("French", "fr-FR"),
    "de": ("German", "de-DE"),
    "es": ("Spanish", "es-ES"),
    "th": ("Thai", "th-TH"),
    "id": ("Indonesian", "id-ID"),
}

LANGUAGE_ALIASES = {
    "vn": "vi",
}


def normalize_language(value: str) -> str:
    """Normalize supported language aliases to canonical job language codes."""
    normalized = value.strip().lower()
    return LANGUAGE_ALIASES.get(normalized, normalized)


@dataclass(frozen=True)
class Profile:
    """Narrative goal and voice direction for one content strategy."""

    label: str
    goal: str
    voice: str


PROFILES = {
    "learning": Profile(
        "Educational explainer",
        "Explain concepts progressively using plain language, concrete examples, causal links and memorable takeaways.",
        "A clear, warm educator. Natural pauses. Emphasize key concepts without sounding theatrical.",
    ),
    "creative_ad": Profile(
        "Creative advertising",
        "Build a persuasive narrative with a strong hook, audience need, value, evidence and CTA. Never invent claims or product specifications.",
        "Confident, expressive commercial narrator. Energetic but credible.",
    ),
    "business_report": Profile(
        "Business report",
        "Explain verified context, metrics, findings, implications, risks and next steps. Never invent or estimate KPIs.",
        "Measured executive presenter. Enunciate numbers and units carefully.",
    ),
    "book_summary": Profile(
        "Book summary",
        "Explain thesis, concepts, relationships, applications and takeaways using only supplied source evidence. Do not infer contents from a cover.",
        "Thoughtful educator. Calm pace, clear conceptual emphasis.",
    ),
    "promotional": Profile(
        "Promotional video",
        "Communicate a clear value proposition, audience-relevant benefits, brand positioning and one credible next action.",
        "Confident, audience-focused presenter. Clear and persuasive without exaggerated claims.",
    ),
    "documentary": Profile(
        "Documentary",
        "Explain a real-world subject through accurate context, credible evidence, multiple perspectives and meaningful narrative progression.",
        "Measured documentary narrator. Curious, grounded and attentive to uncertainty and chronology.",
    ),
    "news_analysis": Profile(
        "News analysis",
        "Explain a current development with verified context, source attribution, causes, competing interpretations and audience implications.",
        "Calm, precise analyst. Distinguish verified reporting from interpretation and avoid speculation.",
    ),
}

ContentType = Literal[
    "learning",
    "creative_ad",
    "business_report",
    "book_summary",
    "promotional",
    "documentary",
    "news_analysis",
]
DistributionType = Literal["long_form", "short_form"]
CONTENT_TYPES = get_args(ContentType)
DISTRIBUTION_TYPES = get_args(DistributionType)
AIProviderName = Literal["anthropic", "google", "openai", "openrouter"]
TTSProviderName = Literal["google", "openai", "openrouter"]
AI_PROVIDER_NAMES = get_args(AIProviderName)
TTS_PROVIDER_NAMES = get_args(TTSProviderName)

if set(CONTENT_TYPES) != set(PROFILES):
    raise RuntimeError("Content type contract and profile registry are out of sync")

# Field name -> environment variable, where it differs from the upper-cased field name.
_ENV_NAMES = {
    "project_id": "GOOGLE_CLOUD_PROJECT",
    "tts_region": "GOOGLE_CLOUD_REGION",
    "width": "VIDEO_WIDTH",
    "height": "VIDEO_HEIGHT",
    "fps": "VIDEO_FPS",
    "scene_tail": "SCENE_TAIL_SECONDS",
    "min_scene": "MIN_SCENE_SECONDS",
    "sentence_pause": "SENTENCE_PAUSE_SECONDS",
    "tts_concurrency": "TTS_CONCURRENCY",
    "gemini_api_key": "GEMINI_API_KEY",
    "gemini_text_model_id": "GEMINI_TEXT_MODEL_ID",
}


@dataclass(frozen=True)
class Settings:
    """Validated runtime and generation settings loaded from environment values."""

    ai_provider: str = "google"  # anthropic | google | openai | openrouter
    tts_provider: str = ""  # empty = same as ai_provider
    openrouter_api_key: str = field(default="", repr=False)
    openrouter_base_url: str = "https://openrouter.ai/api/v1"
    openrouter_model: str = "~deepseek/deepseek-flash-latest"
    openrouter_tts_model: str = "qwen/qwen-audio-3.1-tts-flash"
    openrouter_pcm_rate: int = 24000
    openrouter_reasoning: bool = True
    openai_api_key: str = field(default="", repr=False)
    openai_base_url: str = ""
    openai_model: str = "gpt-5-mini"
    openai_reasoning: bool = True
    openai_tts_model: str = "gpt-4o-mini-tts"
    openai_tts_voice: str = "coral"
    anthropic_api_key: str = field(default="", repr=False)
    anthropic_base_url: str = ""
    anthropic_model: str = "claude-sonnet-4-5"
    anthropic_max_tokens: int = 16384
    anthropic_thinking: bool = True
    http_timeout: float = 180.0
    project_id: str = ""
    gemini_api_key: str = field(default="", repr=False)
    gemini_location: str = "global"
    gemini_model: str = "gemini-3.5-flash-lite"
    gemini_text_model_id: str = "gemini-3.5-flash-lite"
    gemini_image_model_id: str = "gemini-2.5-flash-image"
    gemini_thinking_level: str = "LOW"  # vision + visual planning
    narration_thinking_level: str = "MEDIUM"  # content + narration
    image_provider: str = ""  # empty = same as ai_provider
    openai_image_model: str = "gpt-image-1"
    openrouter_image_model: str = "meta/muse-image-2"
    openrouter_image_size: str = "768"
    openrouter_image_aspect_ratio: str = "3:4"
    tts_model: str = "gemini-3.1-flash-tts-preview"
    tts_region: str = "global"
    tts_voice: str = "Kore"
    tts_concurrency: int = 2
    width: int = 1080
    height: int = 1920
    fps: int = 30
    image_max_edge: int = 1400
    image_media_resolution: str = "LOW"
    ocr_media_resolution: str = "HIGH"
    max_images: int = 40
    voice_volume: float = 1.0
    music_volume: float = 0.18
    loudness_lufs: float = -14.0
    sentence_pause: float = 0.12
    scene_tail: float = 0.18
    min_scene: float = 1.0
    final_scene_seconds: float = 3.0
    subtitle_font: str = "DejaVu Sans"
    subtitle_font_size: int = 72
    subtitle_margin_v: int = 120
    subtitle_outline: int = 5
    detail_title_zone: float = 0.22
    detail_image_bottom: float = 0.80
    detail_image_padding: float = 0.055
    card_font_path: str = ""
    supersample: int = 2
    overlay_fade: float = 0.35
    scene_transition_seconds: float = 0.35
    video_preset: str = "medium"
    video_crf: int = 18
    render_workers: int = 0  # 0 = automatic, bounded by available CPU
    render_cpu_threads: int = 0  # 0 = use all available CPUs for this job
    max_retries: int = 3

    def __post_init__(self) -> None:
        if self.width < 64 or self.height < 64 or self.width % 2 or self.height % 2:
            raise ValueError("VIDEO_WIDTH and VIDEO_HEIGHT must be even numbers >= 64")
        if not (
            0.12 <= self.detail_title_zone < self.detail_image_bottom <= 0.90 and 0 <= self.detail_image_padding <= 0.15
        ):
            raise ValueError(
                "Detail layout requires 0.12 <= detail_title_zone < detail_image_bottom "
                "<= 0.90 and detail_image_padding between 0 and 0.15"
            )
        if (
            self.fps < 1
            or self.supersample < 1
            or self.tts_concurrency < 1
            or self.max_retries < 1
            or self.anthropic_max_tokens < 1
            or self.final_scene_seconds <= 0
            or not math.isfinite(self.scene_transition_seconds)
            or self.scene_transition_seconds < 0
            or self.render_workers < 0
            or self.render_cpu_threads < 0
        ):
            raise ValueError(
                "fps, supersample, tts_concurrency, max_retries and anthropic_max_tokens "
                "must be >= 1; "
                "final_scene_seconds must be > 0; scene_transition_seconds and "
                "render concurrency limits must be >= 0"
            )
        if self.image_provider not in ("", "google", "openai", "openrouter"):
            raise ValueError("Image provider must be google, openai, openrouter, or blank to use AI_PROVIDER")
        if not self.openrouter_image_model.strip():
            raise ValueError("OPENROUTER_IMAGE_MODEL must not be empty")
        if not self.openrouter_image_size.strip():
            raise ValueError("OPENROUTER_IMAGE_SIZE must not be empty")
        if not self.openrouter_image_aspect_ratio.strip():
            raise ValueError("OPENROUTER_IMAGE_ASPECT_RATIO must not be empty")
        for level in (self.gemini_thinking_level, self.narration_thinking_level):
            if level not in THINKING_LEVELS:
                raise ValueError(f"Thinking level must be one of {THINKING_LEVELS}, got {level!r}")
        for res in (self.image_media_resolution, self.ocr_media_resolution):
            if res not in THINKING_LEVELS:
                raise ValueError(f"Invalid media resolution: {res}")

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> Settings:
        env = os.environ if env is None else env
        values = {}
        for f in fields(cls):
            raw = env.get(_ENV_NAMES.get(f.name, f.name.upper()))
            if raw is None or raw == "":
                continue
            kind = type(f.default)
            value = raw.strip().lower() in ("1", "true", "yes", "on") if kind is bool else kind(raw)
            if f.name.endswith("_provider"):
                if not isinstance(value, str):
                    raise TypeError(f"{f.name} must have a string default")
                value = value.lower()
            if f.name.endswith(("thinking_level", "media_resolution")):
                if not isinstance(value, str):
                    raise TypeError(f"{f.name} must have a string default")
                value = value.upper()
            values[f.name] = value
        return cls(**values)
