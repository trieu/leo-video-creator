"""Maintain AI-generated topic images alongside local user-supplied images."""
from __future__ import annotations

import base64
import binascii
import hashlib
import io
import json
import logging
import re
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageOps, UnidentifiedImageError

from .ai.base import with_retry
from .ai.google import _ensure_adc, _require_project
from .ai_prompts import render_prompt
from .config import (
    DEFAULT_TOTAL_GENERATED_IMAGES,
    LANGUAGES,
    PROFILES,
    SUPPORTED_EXTENSIONS,
    ContentType,
    Settings,
    normalize_language,
)

log = logging.getLogger(__name__)
GENERATED_IMAGE_NAME = "generated-topic.png"
GENERATED_IMAGE_METADATA_NAME = "generated-topic.metadata.json"
IMAGE_ASPECT_RATIO = "3:4"
OPENAI_IMAGE_SIZE = "1024x1536"
_RATIO_WIDTH, _RATIO_HEIGHT = (int(value) for value in IMAGE_ASPECT_RATIO.split(":"))
_MANAGED_IMAGE_NAME = re.compile(r"generated-topic(?:-\d+)?\.png")
_SCENE_IMAGE_NAME = re.compile(r"generated-scene-\d+\.png")
SCENE_IMAGE_METADATA_NAME = "generated-scenes.metadata.json"


def _source_images(input_dir: Path) -> list[Path]:
    if not input_dir.is_dir():
        raise FileNotFoundError(f"Input directory not found: {input_dir}")
    return sorted(
        path
        for path in input_dir.iterdir()
        if path.is_file() and path.suffix.lower() in SUPPORTED_EXTENSIONS
    )


def _google_image(prompt: str, settings: Settings) -> bytes:
    from google import genai
    from google.genai import types

    if settings.gemini_api_key:
        client = genai.Client(api_key=settings.gemini_api_key)
    else:
        project = _require_project(settings)
        _ensure_adc(project)
        client = genai.Client(
            vertexai=True,
            project=project,
            location=settings.gemini_location,
        )
    try:
        response = with_retry(
            lambda: client.models.generate_content(
                model=settings.gemini_image_model_id,
                contents=prompt,
                config=types.GenerateContentConfig(
                    response_modalities=["IMAGE"],
                    image_config=types.ImageConfig(aspect_ratio=IMAGE_ASPECT_RATIO),
                ),
            ),
            settings.max_retries,
        )
    finally:
        client.close()

    for candidate in response.candidates or ():
        content = candidate.content
        for part in (content.parts if content else ()) or ():
            inline = part.inline_data
            if inline and inline.data:
                return inline.data
    raise RuntimeError("Google image model returned no image data")


def _openai_image(prompt: str, settings: Settings) -> bytes:
    from openai import OpenAI

    provider = settings.image_provider or settings.ai_provider
    if provider == "openrouter":
        if not settings.openrouter_api_key:
            raise RuntimeError("Set OPENROUTER_API_KEY in .env to generate an image")
        client = OpenAI(
            api_key=settings.openrouter_api_key,
            base_url=settings.openrouter_base_url,
            timeout=settings.http_timeout,
            max_retries=0,
        )
        model = settings.openrouter_image_model
    else:
        if not settings.openai_api_key:
            raise RuntimeError("Set OPENAI_API_KEY in .env to generate an image")
        options = {
            "api_key": settings.openai_api_key,
            "timeout": settings.http_timeout,
            "max_retries": 0,
        }
        if settings.openai_base_url:
            options["base_url"] = settings.openai_base_url
        client = OpenAI(**options)
        model = settings.openai_image_model

    try:
        response = with_retry(
            lambda: client.images.generate(
                model=model,
                prompt=prompt,
                n=1,
                size=OPENAI_IMAGE_SIZE,
                output_format="png",
                response_format="b64_json",
            ),
            settings.max_retries,
        )
    finally:
        client.close()

    if not response.data or not response.data[0].b64_json:
        raise RuntimeError(f"{provider} image model returned no image data")
    try:
        return base64.b64decode(response.data[0].b64_json, validate=True)
    except (binascii.Error, ValueError) as error:
        raise RuntimeError(f"{provider} image model returned invalid base64 data") from error


def generate_topic_image(prompt: str, settings: Settings) -> bytes:
    """Call the configured text-to-image provider and return encoded image bytes."""
    provider = settings.image_provider or settings.ai_provider
    if provider == "google":
        return _google_image(prompt, settings)
    if provider in {"openai", "openrouter"}:
        return _openai_image(prompt, settings)
    raise RuntimeError(
        f"Image provider {provider!r} cannot generate images; "
        "set IMAGE_PROVIDER to google, openai, or openrouter"
    )


def _fit_three_four(image: Image.Image) -> Image.Image:
    """Crop to an exact 3:4 ratio without enlarging the provider output."""
    unit = min(image.width // _RATIO_WIDTH, image.height // _RATIO_HEIGHT)
    if unit < 1:
        raise RuntimeError("Text-to-image provider returned an image that is too small")
    return ImageOps.fit(
        image,
        (unit * _RATIO_WIDTH, unit * _RATIO_HEIGHT),
        Image.Resampling.LANCZOS,
    )


def _save_image(data: bytes, target: Path) -> None:
    temporary = target.with_name(f".{target.stem}-{uuid.uuid4().hex}.tmp")
    try:
        try:
            with Image.open(io.BytesIO(data)) as image:
                normalized = _fit_three_four(ImageOps.exif_transpose(image).convert("RGB"))
                normalized.save(temporary, format="PNG", optimize=True)
        except (UnidentifiedImageError, OSError) as error:
            raise RuntimeError("Text-to-image provider returned invalid image bytes") from error
        temporary.replace(target)
    finally:
        temporary.unlink(missing_ok=True)


def _fingerprint(prompts: tuple[str, ...], settings: Settings) -> str:
    provider = settings.image_provider or settings.ai_provider
    model = {
        "google": settings.gemini_image_model_id,
        "openai": settings.openai_image_model,
        "openrouter": settings.openrouter_image_model,
    }.get(provider, "")
    identity = {
        "aspect_ratio": IMAGE_ASPECT_RATIO,
        "model": model,
        "prompts": prompts,
        "provider": provider,
    }
    encoded = json.dumps(identity, sort_keys=True, ensure_ascii=False).encode()
    return hashlib.sha256(encoded).hexdigest()


def _write_metadata(path: Path, fingerprint: str) -> None:
    temporary = path.with_name(f".{path.stem}-{uuid.uuid4().hex}.tmp")
    try:
        temporary.write_text(
            json.dumps({"fingerprint": fingerprint}, sort_keys=True),
            encoding="utf-8",
        )
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def _managed_images_are_current(
    images: list[Path],
    targets: tuple[Path, ...],
    metadata: Path,
    fingerprint: str,
) -> bool:
    recorded = _read_fingerprint(metadata)
    return (
        recorded == fingerprint
        and set(images) == set(targets)
    )


def _generated_image_targets(directory: Path, total: int) -> tuple[Path, ...]:
    if isinstance(total, bool) or not isinstance(total, int) or total < 1:
        raise ValueError("total_generated_images must be an integer of at least 1")
    if total == 1:
        return (directory / GENERATED_IMAGE_NAME,)
    return tuple(
        directory / f"generated-topic-{index}.png"
        for index in range(1, total + 1)
    )


def _topic_image_prompts(
    topic: str,
    content_type: ContentType,
    language: str,
    total_generated_images: int,
) -> tuple[str, ...]:
    if content_type not in PROFILES:
        raise ValueError(f"Unsupported content type: {content_type}")
    normalized_language = normalize_language(language)
    if normalized_language not in LANGUAGES:
        raise ValueError(f"Unsupported language: {language}")

    profile = PROFILES[content_type]
    language_name, _locale = LANGUAGES[normalized_language]
    return tuple(
        render_prompt(
            "image_creation.txt",
            topic=topic,
            content_type=content_type,
            content_purpose=profile.goal,
            language=normalized_language,
            language_name=language_name,
            image_number=index,
            total_images=total_generated_images,
        )
        for index in range(1, total_generated_images + 1)
    )


def _remove_stale_generated_images(existing: list[Path], targets: tuple[Path, ...]) -> None:
    for stale in existing:
        if stale not in targets:
            stale.unlink()


def _managed_source_images(images: list[Path]) -> list[Path]:
    return [
        path
        for path in images
        if _MANAGED_IMAGE_NAME.fullmatch(path.name)
    ]


def _read_fingerprint(metadata: Path) -> str | None:
    if not metadata.is_file():
        return None
    try:
        payload = json.loads(metadata.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise ValueError(f"Invalid generated image metadata: {metadata}") from error
    recorded = payload.get("fingerprint") if isinstance(payload, dict) else None
    if not isinstance(recorded, str):
        raise ValueError(f"Invalid generated image metadata: {metadata}")
    return recorded


@dataclass(frozen=True)
class ManagedImageReconciler:
    """Reconcile one deterministic set of generated images."""

    settings: Settings
    prompts: tuple[str, ...]
    targets: tuple[Path, ...]
    metadata: Path
    fingerprint: str
    existing: tuple[Path, ...]
    managed: tuple[Path, ...]

    def reconcile(self) -> tuple[Path, ...]:
        """Generate missing or changed images and remove stale managed files."""
        recorded = _read_fingerprint(self.metadata)
        if recorded == self.fingerprint and set(self.managed) == set(self.targets):
            return ()
        selected = self._selected_targets(recorded)
        self._generate(selected)
        _remove_stale_generated_images(list(self.managed), self.targets)
        _write_metadata(self.metadata, self.fingerprint)
        return selected

    def _selected_targets(
        self,
        recorded_fingerprint: str | None,
    ) -> tuple[Path, ...]:
        if recorded_fingerprint is not None and recorded_fingerprint != self.fingerprint:
            return self.targets
        return tuple(target for target in self.targets if target not in self.managed)

    def _generate(self, targets: tuple[Path, ...]) -> None:
        prompt_by_target = dict(zip(self.targets, self.prompts, strict=True))
        for target in targets:
            _save_image(
                generate_topic_image(prompt_by_target[target], self.settings),
                target,
            )


@dataclass(frozen=True)
class TopicImageReconciler(ManagedImageReconciler):
    """Reconcile managed topic images with one deterministic request."""

    directory: Path

    @classmethod
    def create(
        cls,
        input_dir: Path,
        topic: str,
        settings: Settings,
        *,
        content_type: ContentType,
        language: str,
        total_generated_images: int,
    ) -> TopicImageReconciler:
        directory = Path(input_dir).expanduser().resolve()
        existing = tuple(_source_images(directory))
        managed = tuple(_managed_source_images(list(existing)))
        normalized_topic = topic.strip()
        if not normalized_topic:
            raise ValueError("topic must not be empty")
        targets = _generated_image_targets(directory, total_generated_images)
        prompts = _topic_image_prompts(
            normalized_topic,
            content_type,
            language,
            total_generated_images,
        )
        if len(existing) > settings.max_images:
            raise ValueError(
                f"Input image count {len(existing)} exceeds MAX_IMAGES={settings.max_images}"
            )
        if (
            len(existing) - len(managed) + total_generated_images
            > settings.max_images
        ):
            raise ValueError(
                "Requested generated image count would exceed "
                f"MAX_IMAGES={settings.max_images}"
            )
        return cls(
            directory=directory,
            settings=settings,
            prompts=prompts,
            targets=targets,
            metadata=directory / GENERATED_IMAGE_METADATA_NAME,
            fingerprint=_fingerprint(prompts, settings),
            existing=existing,
            managed=managed,
        )

    def ensure(self) -> Path | None:
        recorded = _read_fingerprint(self.metadata)
        selected = self.reconcile()
        if not selected:
            return None
        if recorded == self.fingerprint:
            log.info(
                "Completing %d missing generated topic image(s)",
                len(selected),
            )
        elif recorded is None:
            log.info(
                "Adopting %d managed image(s) and generating %d missing image(s)",
                len(self.managed),
                len(selected),
            )
        else:
            log.info(
                "Regenerating %d managed topic image(s)",
                len(selected),
            )
        return selected[0]


@dataclass(frozen=True)
class SceneImageReconciler(ManagedImageReconciler):
    """Create and reuse the image requested by each authored visual direction."""

    image_names: tuple[tuple[int, str], ...]

    @classmethod
    def create(
        cls,
        input_dir: Path,
        settings: Settings,
        prompts: Mapping[int, str],
    ) -> SceneImageReconciler:
        directory = Path(input_dir).expanduser().resolve()
        existing = tuple(_source_images(directory))
        managed = tuple(
            path for path in existing if _SCENE_IMAGE_NAME.fullmatch(path.name)
        )
        image_names = tuple(
            (scene_number, f"generated-scene-{scene_number}.png")
            for scene_number in sorted(prompts)
        )
        targets = tuple(directory / name for _, name in image_names)
        ordered_prompts = tuple(prompts[number] for number in sorted(prompts))
        if any(not prompt.strip() for prompt in ordered_prompts):
            raise ValueError("Visual direction prompts must not be empty")
        if len(existing) - len(managed) + len(targets) > settings.max_images:
            raise ValueError(
                "Authored scene image count would exceed "
                f"MAX_IMAGES={settings.max_images}"
            )
        fingerprint = _fingerprint(ordered_prompts, settings)
        return cls(
            settings=settings,
            prompts=ordered_prompts,
            targets=targets,
            metadata=directory / SCENE_IMAGE_METADATA_NAME,
            fingerprint=fingerprint,
            existing=existing,
            managed=managed,
            image_names=image_names,
        )

    def ensure(self) -> dict[int, str]:
        self.reconcile()
        return dict(self.image_names)


def ensure_scene_images(
    input_dir: Path,
    settings: Settings,
    prompts: Mapping[int, str],
) -> dict[int, str]:
    """Ensure authored-scene images exist and remove images no longer requested."""
    return SceneImageReconciler.create(input_dir, settings, prompts).ensure()


def ensure_topic_image(
    input_dir: Path,
    topic: str,
    settings: Settings,
    *,
    content_type: ContentType = "learning",
    language: str = "vi",
    total_generated_images: int = DEFAULT_TOTAL_GENERATED_IMAGES,
) -> Path | None:
    """Ensure the requested number of managed topic images exists beside source images."""
    return TopicImageReconciler.create(
        input_dir,
        topic,
        settings,
        content_type=content_type,
        language=language,
        total_generated_images=total_generated_images,
    ).ensure()