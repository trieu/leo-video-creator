"""Create a topic image when a local video input has no source images."""
from __future__ import annotations

import base64
import binascii
import hashlib
import io
import json
import logging
import uuid
from pathlib import Path

from PIL import Image, ImageOps, UnidentifiedImageError

from .ai.base import with_retry
from .ai.google import _ensure_adc, _require_project
from .ai_prompts import render_prompt
from .config import SUPPORTED_EXTENSIONS, Settings

log = logging.getLogger(__name__)
GENERATED_IMAGE_NAME = "generated-topic.png"
GENERATED_IMAGE_METADATA_NAME = "generated-topic.metadata.json"
IMAGE_ASPECT_RATIO = "3:4"
OPENAI_IMAGE_SIZE = "1024x1536"
_RATIO_WIDTH, _RATIO_HEIGHT = (int(value) for value in IMAGE_ASPECT_RATIO.split(":"))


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


def _fingerprint(prompt: str, settings: Settings) -> str:
    provider = settings.image_provider or settings.ai_provider
    model = {
        "google": settings.gemini_image_model_id,
        "openai": settings.openai_image_model,
        "openrouter": settings.openrouter_image_model,
    }.get(provider, "")
    identity = {
        "aspect_ratio": IMAGE_ASPECT_RATIO,
        "model": model,
        "prompt": prompt,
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


def _managed_image_is_current(image: Path, metadata: Path, fingerprint: str) -> bool:
    if not metadata.is_file():
        return True
    try:
        payload = json.loads(metadata.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise ValueError(f"Invalid generated image metadata: {metadata}") from error
    recorded = payload.get("fingerprint") if isinstance(payload, dict) else None
    if not isinstance(recorded, str):
        raise ValueError(f"Invalid generated image metadata: {metadata}")
    return recorded == fingerprint and image.is_file()


def ensure_topic_image(input_dir: Path, topic: str, settings: Settings) -> Path | None:
    """Generate and save one PNG only when ``input_dir`` contains no images."""
    directory = Path(input_dir).expanduser().resolve()
    existing = _source_images(directory)
    normalized_topic = topic.strip()
    if not normalized_topic:
        raise ValueError("topic must not be empty")

    prompt = render_prompt("image_creation.txt", topic=normalized_topic)
    target = directory / GENERATED_IMAGE_NAME
    metadata = directory / GENERATED_IMAGE_METADATA_NAME
    fingerprint = _fingerprint(prompt, settings)
    if existing:
        if len(existing) != 1 or existing[0] != target:
            return None
        if _managed_image_is_current(target, metadata, fingerprint):
            return None
        log.info("Generated topic image is stale; regenerating %s", target.name)
    else:
        log.info("No source images found in %s; generating %s", directory, target.name)
    _save_image(generate_topic_image(prompt, settings), target)
    _write_metadata(metadata, fingerprint)
    return target