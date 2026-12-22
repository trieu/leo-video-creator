"""Image preparation, text overlays, camera motion and per-scene rendering."""

from __future__ import annotations

import logging
import re
import shutil
import subprocess
from abc import ABC, abstractmethod
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from urllib.parse import unquote, urlsplit

from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont, ImageOps

from .config import SUPPORTED_EXTENSIONS, Settings
from .jobs import SourceMetadata
from .media import FFmpeg
from .models import ImageAsset, ImageContentType, VisualScene
from .text import wrap

log: logging.Logger = logging.getLogger(__name__)
CARD_TOP, CARD_BOTTOM = (18, 22, 30), (32, 42, 62)
# A character every usable font for that language must have.
GLYPH_SAMPLES: dict[str, str] = {
    "ja": "あ",
    "ko": "한",
    "zh": "中",
    "th": "ก",
    "vi": "ệ",
}

TextColor = str | tuple[int, int, int] | tuple[int, int, int, int]
TextBlock = tuple[list[str], ImageFont.FreeTypeFont, TextColor]
CardLayout = tuple[list[TextBlock], int, int, float]


def natural_key(path: Path) -> list[int | str]:
    return [int(x) if x.isdigit() else x.lower() for x in re.split(r"(\d+)", path.name)]


def open_upright(path: Path) -> Image.Image:
    """RGB image with EXIF rotation applied (phone photos)."""
    with Image.open(path) as im:
        return ImageOps.exif_transpose(im).convert("RGB")


class ImageLibrary:
    """Loads and normalizes source images for scene rendering."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def load(self, input_dir: Path, work_dir: Path) -> list[ImageAsset]:
        files = self._source_files(input_dir)
        work_dir.mkdir(parents=True, exist_ok=True)
        assets = [self._normalize(source, index, work_dir) for index, source in enumerate(files)]
        if not assets:
            log.warning("No images supplied: visuals will be concept cards only")
        return assets

    def _source_files(self, input_dir: Path) -> list[Path]:
        if not input_dir.is_dir():
            raise FileNotFoundError(f"Input directory not found: {input_dir}")
        files = sorted(
            (path for path in input_dir.iterdir() if path.is_file() and path.suffix.lower() in SUPPORTED_EXTENSIONS),
            key=natural_key,
        )
        if len(files) > self.settings.max_images:
            raise ValueError(f"Image count {len(files)} exceeds MAX_IMAGES={self.settings.max_images}")
        return files

    def _normalize(self, source: Path, index: int, work_dir: Path) -> ImageAsset:
        image = open_upright(source)
        image.thumbnail(
            (self.settings.image_max_edge, self.settings.image_max_edge),
            Image.Resampling.LANCZOS,
        )
        target = work_dir / f"image_{index:03d}.jpg"
        image.save(target, "JPEG", quality=90, optimize=True)
        return ImageAsset(
            index,
            source.name,
            source.resolve(),
            target.resolve(),
            image.width,
            image.height,
        )


@dataclass(frozen=True)
class FrameBox:
    """Pixel rectangle within a rendered frame."""

    left: int
    top: int
    right: int
    bottom: int

    @property
    def size(self) -> tuple[int, int]:
        return self.right - self.left, self.bottom - self.top


@dataclass(frozen=True)
class DetailLayout:
    """Non-overlapping title, source image, and subtitle safe zones."""

    frame_size: tuple[int, int]
    title: FrameBox
    source: FrameBox
    subtitle: FrameBox


class ImageFitStrategy(ABC):
    """Places one source image inside a constrained target box."""

    @abstractmethod
    def place(self, image: Image.Image, size: tuple[int, int]) -> Image.Image: ...


class ContainFitStrategy(ImageFitStrategy):
    """Preserve every source edge and the original aspect ratio."""

    def place(self, image: Image.Image, size: tuple[int, int]) -> Image.Image:
        fitted = ImageOps.contain(image, size, Image.Resampling.LANCZOS)
        if fitted.width < 1 or fitted.height < 1:
            raise ValueError("Image cannot fit into the requested safe zone")
        return fitted


class CoverFitStrategy(ImageFitStrategy):
    """Controlled crop for decorative or photographic imagery."""

    def place(self, image: Image.Image, size: tuple[int, int]) -> Image.Image:
        fitted = ImageOps.fit(image, size, Image.Resampling.LANCZOS)
        if fitted.width < 1 or fitted.height < 1:
            raise ValueError("Image cannot fit into the requested safe zone")
        return fitted


FIT_STRATEGIES: dict[ImageContentType, ImageFitStrategy] = {
    "infographic": ContainFitStrategy(),
    "chart": ContainFitStrategy(),
    "screenshot": ContainFitStrategy(),
    "photography": CoverFitStrategy(),
    "illustration": ContainFitStrategy(),
    "document": ContainFitStrategy(),
}


class FontProvider:
    """Pick a font that can draw the configured narration language."""

    _CJK_INDEX: dict[str, int] = {
        "ja": 0,
        "ko": 1,
        "zh": 2,
    }  # face order inside NotoSansCJK-*.ttc

    def __init__(self, language: str, override: str = "") -> None:
        self.language, self.override = language, override

    def candidates(self, bold: bool) -> list[tuple[str, int]]:
        weight = "Bold" if bold else "Regular"
        found = [(self.override, 0)] if self.override else []
        if self.language in self._CJK_INDEX:
            index = self._CJK_INDEX[self.language]
            found += [
                (f"/usr/share/fonts/opentype/noto/NotoSansCJK-{weight}.ttc", index),
                ("/System/Library/Fonts/PingFang.ttc", 0),
                ("C:/Windows/Fonts/msyh.ttc", 0),
            ]
        if self.language == "th":
            found += [
                (f"/usr/share/fonts/truetype/noto/NotoSansThai-{weight}.ttf", 0),
                ("/usr/share/fonts/truetype/tlwg/Garuda-Bold.ttf", 0),
                ("C:/Windows/Fonts/leelawui.ttf", 0),
            ]
        dejavu = "DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf"
        return found + [
            (f"/usr/share/fonts/truetype/dejavu/{dejavu}", 0),
            (f"/usr/share/fonts/truetype/noto/NotoSans-{weight}.ttf", 0),
            ("/System/Library/Fonts/Supplemental/Arial Unicode.ttf", 0),
            ("C:/Windows/Fonts/arial.ttf", 0),
        ]

    def system_match(self) -> list[tuple[str, int]]:
        """Ask fontconfig for any installed font covering this language."""
        if not shutil.which("fc-match"):
            return []
        lang = "zh-cn" if self.language == "zh" else self.language
        out = subprocess.run(
            ["fc-match", "-f", "%{file}\n%{index}", f"sans:lang={lang}:weight=bold"], capture_output=True, text=True
        ).stdout.split("\n")
        return [(out[0], int(out[1]))] if len(out) == 2 and out[0] else []

    def supports(self, font: ImageFont.FreeTypeFont) -> bool:
        sample = GLYPH_SAMPLES.get(self.language)
        if not sample:
            return True
        missing = font.getmask("\U0010ffff")
        glyph = font.getmask(sample)
        return (glyph.size, bytes(glyph)) != (missing.size, bytes(missing))

    def get(self, size: int, bold: bool = True) -> ImageFont.FreeTypeFont:
        for source in (self.candidates(bold), self.system_match()):
            for path, index in source:
                if Path(path).exists():
                    font = ImageFont.truetype(path, size, index=index)
                    if self.supports(font):
                        return font
        raise RuntimeError(
            f"No installed font can draw {self.language!r} text. Install a Noto font for it or set CARD_FONT_PATH."
        )


class Typography:
    """Wraps, fits, and draws text while keeping font selection in one place."""

    def __init__(self, fonts: FontProvider) -> None:
        self.fonts = fonts

    @staticmethod
    def lines(
        draw: ImageDraw.ImageDraw,
        text: str,
        font: ImageFont.FreeTypeFont,
        max_width: int,
        limit: int,
    ) -> list[str]:
        lines = wrap(text, max_width, lambda value: draw.textlength(value, font=font))
        if len(lines) > limit:
            lines = lines[:limit]
            lines[-1] = lines[-1].rstrip(".,;:") + "…"
        return lines

    @staticmethod
    def block(
        draw: ImageDraw.ImageDraw,
        lines: Sequence[str],
        font: ImageFont.FreeTypeFont,
        x: int,
        y: int,
        fill: TextColor,
        leading: float = 1.25,
    ) -> int:
        for line in lines:
            draw.text(
                (x, y),
                line,
                font=font,
                fill=fill,
                stroke_width=2,
                stroke_fill=(0, 0, 0, 180),
            )
            y += int(font.size * leading)
        return y

    def fit_lines(
        self,
        draw: ImageDraw.ImageDraw,
        text: str,
        max_width: int,
        max_lines: int,
        max_height: int,
        initial_size: int,
        min_size: int,
        *,
        bold: bool,
        leading: float,
    ) -> tuple[list[str], ImageFont.FreeTypeFont]:
        size = max(initial_size, min_size)
        while size >= min_size:
            font = self.fonts.get(size, bold)
            lines = wrap(
                text,
                max_width,
                lambda value, current_font=font: draw.textlength(value, font=current_font),
            )
            height = len(lines) * int(font.size * leading)
            if len(lines) <= max_lines and height <= max_height:
                return lines, font
            if size == min_size:
                break
            size = max(min_size, size - 2)
        raise ValueError("Scene text cannot fit the safe area; shorten the title or caption")

    def card_layout(
        self,
        draw: ImageDraw.ImageDraw,
        scene: VisualScene,
        max_width: int,
        available_height: int,
        unit: int,
    ) -> CardLayout:
        raw_specs = (
            (scene.highlight, 0.032, True, (255, 210, 110, 255)),
            (scene.title, 0.048, True, "white"),
            (scene.caption, 0.028, False, (205, 215, 225, 255)),
        )
        specs = []
        seen: set[str] = set()
        for spec in raw_specs:
            key = spec[0].strip().rstrip(".!?。！？").casefold()
            if not key or key in seen:
                continue
            seen.add(key)
            specs.append(spec)
        scale = 1.0
        while True:
            blocks = []
            for text, size, bold, color in specs:
                font = self.fonts.get(max(8, int(unit * size * scale)), bold)
                lines = wrap(
                    text,
                    max_width,
                    lambda value, current_font=font: draw.textlength(
                        value,
                        font=current_font,
                    ),
                )
                if lines:
                    blocks.append((lines, font, color))
            gap = max(8, int(unit * 0.022 * scale))
            height = self._blocks_height(blocks, gap)
            if height <= available_height:
                return blocks, gap, height, scale
            if scale <= 0.3:
                raise ValueError(
                    "Scene text cannot fit the title-card safe area; shorten the title, highlight, or caption"
                )
            scale = max(0.3, scale - 0.05)

    @staticmethod
    def _blocks_height(blocks: Sequence[TextBlock], gap: int) -> int:
        line_height = [len(lines) * max(1, int(font.size * 1.2)) for lines, font, _ in blocks]
        return sum(line_height) + max(0, len(blocks) - 1) * gap


class FrameComposer:
    """Composes source imagery, typography, overlays, and transitions."""

    def __init__(self, settings: Settings, fonts: FontProvider) -> None:
        self.settings, self.fonts = settings, fonts
        self.typography = Typography(fonts)
        self.size = (settings.width, settings.height)

    def detail_layout(self, content_type: ImageContentType) -> DetailLayout:
        """Calculate separate, non-overlapping detail-scene safe zones."""
        width, height = self.size
        padding = int(width * self.settings.detail_image_padding)
        title_bottom = int(height * self.settings.detail_title_zone)
        source_bottom = int(height * self.settings.detail_image_bottom)
        source = FrameBox(padding, title_bottom, width - padding, source_bottom)
        subtitle = FrameBox(
            padding,
            source_bottom,
            width - padding,
            height,
        )
        title = FrameBox(padding, int(height * 0.035), width - padding, source.top)
        if content_type == "photography":
            source = FrameBox(
                0,
                title_bottom,
                width,
                source_bottom,
            )
        if not (title.bottom <= source.top and source.bottom <= subtitle.top):
            raise ValueError("Detail layout zones overlap")
        return DetailLayout(self.size, title, source, subtitle)

    def image_background(
        self,
        source: Path,
        content_type: ImageContentType = "infographic",
    ) -> Image.Image:
        """Fit classified content into dedicated safe zones without distortion."""
        s = self.settings
        w, h = s.width * s.supersample, s.height * s.supersample
        image = open_upright(source)
        layout = self.detail_layout(content_type)
        scale_x, scale_y = w / s.width, h / s.height
        box = FrameBox(
            round(layout.source.left * scale_x),
            round(layout.source.top * scale_y),
            round(layout.source.right * scale_x),
            round(layout.source.bottom * scale_y),
        )
        small = ImageOps.fit(image, (max(2, w // 8), max(2, h // 8)))
        backdrop = small.filter(ImageFilter.GaussianBlur(6)).resize((w, h), Image.Resampling.BICUBIC)
        backdrop = ImageEnhance.Brightness(backdrop).enhance(0.32)
        front = FIT_STRATEGIES[content_type].place(image, box.size)
        backdrop.paste(
            front,
            (
                box.left + (box.size[0] - front.width) // 2,
                box.top + (box.size[1] - front.height) // 2,
            ),
        )
        return backdrop

    def card_background(self) -> Image.Image:
        gradient = Image.new("RGB", (1, 2))
        gradient.putpixel((0, 0), CARD_TOP)
        gradient.putpixel((0, 1), CARD_BOTTOM)
        return gradient.resize(self.size, Image.Resampling.BILINEAR)

    def _lines(
        self,
        draw: ImageDraw.ImageDraw,
        text: str,
        font: ImageFont.FreeTypeFont,
        max_width: int,
        limit: int,
    ) -> list[str]:
        return self.typography.lines(draw, text, font, max_width, limit)

    def _block(
        self,
        draw: ImageDraw.ImageDraw,
        lines: Sequence[str],
        font: ImageFont.FreeTypeFont,
        x: int,
        y: int,
        fill: TextColor,
        leading: float = 1.25,
    ) -> int:
        return self.typography.block(draw, lines, font, x, y, fill, leading)

    def _fit_closing_lines(
        self,
        draw: ImageDraw.ImageDraw,
        text: str,
        max_width: int,
        max_lines: int,
        max_height: int,
        initial_size: int,
        min_size: int,
        *,
        bold: bool,
        leading: float,
    ) -> tuple[list[str], ImageFont.FreeTypeFont]:
        return self.typography.fit_lines(
            draw,
            text,
            max_width,
            max_lines,
            max_height,
            initial_size,
            min_size,
            bold=bold,
            leading=leading,
        )

    def _card_layout(
        self,
        draw: ImageDraw.ImageDraw,
        scene: VisualScene,
        max_width: int,
        available_height: int,
        unit: int,
    ) -> CardLayout:
        return self.typography.card_layout(draw, scene, max_width, available_height, unit)

    def title_overlay(self, scene: VisualScene) -> Image.Image:
        w, h = self.size
        unit = min(h, w * 16 // 9)
        overlay = Image.new("RGBA", self.size, (0, 0, 0, 0))
        draw = ImageDraw.Draw(overlay)
        panel = int(h * self.settings.detail_title_zone)
        for y in range(panel):
            draw.line((0, y, w, y), fill=(0, 0, 0, int(200 * (1 - y / panel))))
        margin, y = int(w * self.settings.detail_image_padding), int(h * 0.035)
        if scene.highlight:
            font = self.fonts.get(max(10, int(unit * 0.018)))
            text = self._lines(draw, scene.highlight, font, w - 2 * margin - 24, 1)
            if text:
                box = draw.textbbox((margin + 12, y), text[0], font=font)
                draw.rounded_rectangle(
                    (margin, box[1] - 10, box[2] + 12, box[3] + 10), radius=12, fill=(255, 255, 255, 40)
                )
                draw.text((margin + 12, y), text[0], font=font, fill=(255, 230, 130, 255))
                y = box[3] + int(unit * 0.012)
        for text, size, bold, color, lines in (
            (scene.title, 0.036, True, "white", 2),
            (scene.caption, 0.018, False, (240, 240, 240, 255), 1),
        ):
            font = self.fonts.get(max(10, int(unit * size)), bold)
            y = self._block(
                draw,
                self._lines(draw, text, font, w - 2 * margin, lines),
                font,
                margin,
                y,
                color,
            )
        return overlay

    def card_overlay(self, scene: VisualScene) -> Image.Image:
        caption_lines = [line.strip() for line in scene.caption.splitlines() if line.strip()]
        bullet_count = sum(line[:1] in {"•", "-", "*"} for line in caption_lines)
        if (
            bullet_count == 3
            and len(caption_lines) == 4
            and caption_lines[0][:1] not in {"•", "-", "*"}
        ):
            return self.summary_overview_overlay(scene)

        w, h = self.size
        unit = min(h, w * 16 // 9)
        overlay = Image.new("RGBA", self.size, (0, 0, 0, 0))
        draw = ImageDraw.Draw(overlay)
        margin = int(w * 0.10)
        top, bottom = int(h * 0.10), int(h * 0.64)
        blocks, gap, height, _ = self._card_layout(draw, scene, w - 2 * margin, bottom - top, unit)
        y = top + max(0, (bottom - top - height) // 2)
        draw.rectangle(
            (margin, y - max(6, gap // 2), margin + int(w * 0.12), y - max(6, gap // 2) + max(3, h // 240)),
            fill=(255, 210, 110, 255),
        )
        for index, (lines, font, color) in enumerate(blocks):
            y = self._block(draw, lines, font, margin, y, color, leading=1.2)
            if index < len(blocks) - 1:
                y += gap
        return overlay

    def summary_overview_overlay(self, scene: VisualScene) -> Image.Image:
        """Render a title, introductory sentence, and exactly three bullet rows."""
        w, h = self.size
        unit = min(h, w * 16 // 9)
        margin = int(w * 0.10)
        overlay = Image.new("RGBA", self.size, (0, 0, 0, 0))
        draw = ImageDraw.Draw(overlay)
        lines = [line.strip() for line in scene.caption.splitlines() if line.strip()]
        bullets = [line[1:].strip() for line in lines if line[:1] in {"•", "-", "*"}]
        non_bullets = [line for line in lines if line[:1] not in {"•", "-", "*"}]
        if len(bullets) != 3:
            raise ValueError("Key Takeaways overview requires exactly three bullets")
        if len(non_bullets) != 1 or lines[0] != non_bullets[0]:
            raise ValueError("Key Takeaways overview requires one intro before the bullets")
        intro = non_bullets[0]

        header_lines, header_font = self.typography.fit_lines(
            draw,
            scene.title,
            w - 2 * margin,
            2,
            int(h * 0.09),
            max(18, int(unit * 0.050)),
            16,
            bold=True,
            leading=1.1,
        )
        header_y = int(h * 0.12)
        for line in header_lines:
            header_width = draw.textlength(line, font=header_font)
            draw.text(
                ((w - int(header_width)) // 2, header_y),
                line,
                font=header_font,
                fill="white",
                stroke_width=2,
                stroke_fill=(0, 0, 0, 180),
            )
            header_y += int(header_font.size * 1.1)

        intro_top = int(h * 0.22)
        intro_lines, intro_font = self.typography.fit_lines(
            draw,
            intro,
            w - 2 * margin,
            2,
            int(h * 0.085),
            max(12, int(unit * 0.024)),
            10,
            bold=False,
            leading=1.2,
        )
        intro_bottom = intro_top + self._block(
            draw,
            intro_lines,
            intro_font,
            margin,
            intro_top,
            (210, 220, 230, 255),
            leading=1.2,
        ) - intro_top

        row_top = max(int(h * 0.33), intro_bottom + int(h * 0.025))
        row_bottom = int(h * 0.64)
        available_height = row_bottom - row_top
        if available_height <= 0:
            raise ValueError("Key Takeaways intro and bullets do not fit the safe area")
        row_height = available_height // len(bullets)
        bullet_size = max(4, int(unit * 0.009))
        text_x = margin + bullet_size * 4
        max_width = w - margin - text_x
        for index, text in enumerate(bullets):
            y = row_top + index * row_height
            lines, font = self.typography.fit_lines(
                draw,
                text,
                max_width,
                2,
                row_height - int(unit * 0.012),
                max(13, int(unit * 0.027)),
                12,
                bold=False,
                leading=1.25,
            )
            center_y = y + min(row_height // 2, int(font.size * 0.7))
            draw.ellipse(
                (
                    margin,
                    center_y - bullet_size,
                    margin + bullet_size * 2,
                    center_y + bullet_size,
                ),
                fill=(255, 210, 110, 255),
            )
            self._block(
                draw,
                lines,
                font,
                text_x,
                y,
                (235, 240, 245, 255),
                leading=1.25,
            )
        return overlay

    def opening_credit(self, overlay: Image.Image, metadata: SourceMetadata) -> Image.Image:
        """Add source attribution in a compact card between content and subtitles."""
        w, h = self.size
        unit = min(h, w * 16 // 9)
        draw = ImageDraw.Draw(overlay)
        margin = int(w * 0.10)
        label_font = self.fonts.get(max(8, int(unit * 0.016)))
        value_font = self.fonts.get(max(9, int(unit * 0.020)))
        author_font = self.fonts.get(max(9, int(unit * 0.020)), bold=True)
        rows: list[tuple[str, list[str], bool, ImageFont.FreeTypeFont]] = [
            ("AUTHOR", [metadata.author], True, author_font)
        ]
        if metadata.email:
            rows.append(("EMAIL", [metadata.email], False, value_font))
        labels = [label for label, _, _, _ in rows]
        if metadata.source_url:
            labels.append("SOURCE URL")
        label_width = max(
            draw.textlength(label, font=label_font)
            for label in labels
        )
        padding = max(12, int(unit * 0.014))
        value_x = margin + padding + int(label_width) + max(12, int(unit * 0.018))
        value_width = w - margin - padding - value_x
        if metadata.source_url:
            url_lines, url_font = self._fit_source_url(
                draw,
                metadata.source_url,
                value_width,
                unit,
            )
            rows.append(("SOURCE URL", url_lines, False, url_font))

        row_heights = [
            max(font.size, len(lines) * int(font.size * 1.28))
            for _, lines, _, font in rows
        ]
        panel_height = padding * 2 + sum(row_heights)
        top = int(h * 0.67)
        draw.rounded_rectangle(
            (margin, top, w - margin, top + panel_height),
            radius=max(8, int(unit * 0.012)),
            fill=(8, 12, 20, 215),
            outline=(255, 210, 110, 180),
            width=max(1, int(unit * 0.002)),
        )
        y = top + padding
        for (label, lines, _bold, text_font), row_height in zip(
            rows,
            row_heights,
            strict=True,
        ):
            draw.text(
                (margin + padding, y + max(0, (row_height - label_font.size) // 2)),
                label,
                font=label_font,
                fill=(255, 210, 110, 255),
            )
            line_y = y
            if len(lines) > 1:
                line_y = y
            else:
                line_y = y + max(0, (row_height - text_font.size) // 2)
            for line in lines:
                draw.text(
                    (value_x, line_y),
                    line,
                    font=text_font,
                    fill=(245, 245, 245, 255),
                    stroke_width=1,
                    stroke_fill=(0, 0, 0, 180),
                )
                line_y += int(text_font.size * 1.28)
            y += row_height
        return overlay

    @staticmethod
    def _display_source_url(source_url: str) -> str:
        parsed = urlsplit(source_url.strip())
        host = parsed.hostname or ""
        if host.casefold().startswith("www."):
            host = host[4:]
        if parsed.port:
            host = f"{host}:{parsed.port}"
        path = unquote(parsed.path).strip()
        if path == "/":
            path = ""
        return f"{host}{path}" or source_url

    def _fit_source_url(
        self,
        draw: ImageDraw.ImageDraw,
        source_url: str,
        max_width: int,
        unit: int,
    ) -> tuple[list[str], ImageFont.FreeTypeFont]:
        display_url = self._display_source_url(source_url)
        size = max(10, int(unit * 0.018))
        minimum = max(8, int(unit * 0.012))
        while size >= minimum:
            font = self.fonts.get(size)
            lines = self._wrap_url(
                display_url,
                max_width,
                lambda value, current_font=font: draw.textlength(
                    value,
                    font=current_font,
                ),
            )
            if len(lines) <= 3:
                return lines, font
            if size == minimum:
                break
            size = max(minimum, size - 1)
        font = self.fonts.get(minimum)
        return (
            self._wrap_url(
                display_url,
                max_width,
                lambda value: draw.textlength(value, font=font),
            ),
            font,
        )

    @staticmethod
    def _wrap_url(
        url: str,
        max_width: int,
        measure: Callable[[str], float],
    ) -> list[str]:
        chunks = re.split(r"([/?&=_-])", url)
        chunks = [chunk for chunk in chunks if chunk]
        lines: list[str] = []
        current = ""
        for chunk in chunks:
            if measure(current + chunk) <= max_width:
                current += chunk
                continue
            if current:
                lines.append(current)
                current = ""
            if measure(chunk) <= max_width:
                current = chunk
                continue
            for character in chunk:
                if current and measure(current + character) > max_width:
                    lines.append(current)
                    current = ""
                current += character
        if current:
            lines.append(current)
        return lines or [url]

    def closing_overlay(self, metadata: SourceMetadata, generated_at: datetime) -> Image.Image:
        """Render a branded closing card with the CTA and generation timestamp."""
        w, h = self.size
        unit = min(h, w * 16 // 9)
        overlay = Image.new("RGBA", self.size, (0, 0, 0, 0))
        draw = ImageDraw.Draw(overlay)
        margin = int(w * 0.10)
        top = int(h * 0.24)
        timestamp_font = self.fonts.get(max(8, int(unit * 0.014)))

        title_lines, title_font = self._fit_closing_lines(
            draw,
            metadata.final_title,
            w - 2 * margin,
            4,
            int(h * 0.28),
            max(18, int(unit * 0.058)),
            18,
            bold=True,
            leading=1.18,
        )
        title_y = top
        for line in title_lines:
            text_width = draw.textlength(line, font=title_font)
            draw.text(
                ((w - int(text_width)) // 2, title_y),
                line,
                font=title_font,
                fill=(255, 255, 255, 255),
                stroke_width=2,
                stroke_fill=(0, 0, 0, 180),
            )
            title_y += int(title_font.size * 1.18)
        rule_y = title_y + int(unit * 0.025)
        rule_width = int(w * 0.14)
        draw.rounded_rectangle(
            ((w - rule_width) // 2, rule_y, (w + rule_width) // 2, rule_y + max(3, h // 300)),
            radius=max(2, h // 600),
            fill=(255, 210, 110, 255),
        )

        cta_y = rule_y + int(unit * 0.06)
        cta_available_height = max(1, int(h * 0.86) - cta_y)
        cta_lines, cta_font = self._fit_closing_lines(
            draw,
            metadata.call_to_action,
            w - 2 * margin,
            6,
            cta_available_height,
            max(12, int(unit * 0.025)),
            12,
            bold=True,
            leading=1.3,
        )
        for line in cta_lines:
            text_width = draw.textlength(line, font=cta_font)
            draw.text(
                ((w - int(text_width)) // 2, cta_y),
                line,
                font=cta_font,
                fill=(255, 210, 110, 255),
                stroke_width=1,
                stroke_fill=(0, 0, 0, 180),
            )
            cta_y += int(cta_font.size * 1.3)
        timestamp = f"Generated {generated_at.strftime('%Y-%m-%d %H:%M %Z').strip()}"
        timestamp_width = draw.textlength(timestamp, font=timestamp_font)
        draw.text(
            (max(margin, (w - int(timestamp_width)) // 2), h - int(h * 0.07)),
            timestamp,
            font=timestamp_font,
            fill=(185, 195, 210, 255),
        )
        return overlay


@dataclass(frozen=True)
class Motion:
    """Applies supported camera motion to a composed frame."""

    """zoompan expressions; `{p}` is eased progress 0..1 spanning the whole scene."""
    zoom: str = "1"
    x: str = "iw/2-iw/zoom/2"
    y: str = "ih/2-ih/zoom/2"

    def filter(self, frames: int, width: int, height: int, fps: int) -> str:
        t = f"(on/{max(1, frames - 1)})"
        p = f"({t}*{t}*(3-2*{t}))"
        z, x, y = (e.replace("{p}", p) for e in (self.zoom, self.x, self.y))
        return f"zoompan=z='{z}':x='{x}':y='{y}':d={frames}:s={width}x{height}:fps={fps}"


MOTIONS: dict[str, Motion] = {
    "static": Motion(),
    "zoom_in": Motion(zoom="1+0.08*{p}"),
    "zoom_out": Motion(zoom="1.08-0.08*{p}"),
    "pan_left": Motion(zoom="1.08", x="(iw-iw/zoom)*(1-{p})"),
    "pan_right": Motion(zoom="1.08", x="(iw-iw/zoom)*{p}"),
}


@dataclass(frozen=True)
class SceneComposition:
    """Still layers and motion needed to render one video scene."""

    background: Image.Image
    overlay: Image.Image
    motion: Motion | None


class SceneRenderer:
    """Renders narration scenes and the closing call-to-action scene."""

    def __init__(
        self,
        settings: Settings,
        composer: FrameComposer,
        ffmpeg: FFmpeg,
        source_metadata: SourceMetadata,
    ) -> None:
        self.settings, self.composer, self.ffmpeg = settings, composer, ffmpeg
        self.source_metadata = source_metadata

    def render(
        self,
        scene: VisualScene,
        images: Sequence[ImageAsset],
        frames: int,
        index: int,
        render_dir: Path,
    ) -> Path:
        composition = self._compose(scene, images, index)
        return self._encode(
            composition,
            frames,
            index,
            render_dir,
            label=f"render scene {index}",
            fade_overlay=True,
        )

    def render_closing(
        self,
        frames: int,
        generated_at: datetime,
        index: int,
        render_dir: Path,
    ) -> Path:
        composition = SceneComposition(
            self.composer.card_background(),
            self.composer.closing_overlay(self.source_metadata, generated_at),
            motion=None,
        )
        return self._encode(
            composition,
            frames,
            index,
            render_dir,
            label=f"render closing scene {index}",
            fade_overlay=False,
        )

    def _compose(
        self,
        scene: VisualScene,
        images: Sequence[ImageAsset],
        index: int,
    ) -> SceneComposition:
        if scene.visual_type == "image":
            if scene.image_index is None:
                raise ValueError("Image visuals require image_index")
            asset = images[scene.image_index]
            background = self.composer.image_background(
                asset.path,
                asset.content_type,
            )
            motion = MOTIONS["static"] if asset.content_type != "photography" else MOTIONS[scene.motion]
            overlay = self.composer.title_overlay(scene)
        else:
            background = self.composer.card_background()
            overlay, motion = self.composer.card_overlay(scene), MOTIONS["static"]
        if index == 1:
            overlay = self.composer.opening_credit(overlay, self.source_metadata)
        return SceneComposition(background, overlay, motion)

    def _encode(
        self,
        composition: SceneComposition,
        frames: int,
        index: int,
        render_dir: Path,
        *,
        label: str,
        fade_overlay: bool,
    ) -> Path:
        bg_path, overlay_path = self._save_layers(composition, index, render_dir)
        output = render_dir / f"visual_{index:03d}.mp4"
        self.ffmpeg.run(
            [
                "-i",
                str(bg_path),
                "-loop",
                "1",
                "-framerate",
                str(self.settings.fps),
                "-i",
                str(overlay_path),
                "-filter_complex",
                self._filter_graph(composition, frames, fade_overlay=fade_overlay),
                "-map",
                "[v]",
                "-frames:v",
                str(frames),
                "-an",
                # Near-lossless intermediate: the final pass does the only lossy delivery encode.
                "-c:v",
                "libx264",
                "-preset",
                "veryfast",
                "-crf",
                "12",
                "-r",
                str(self.settings.fps),
                str(output),
            ],
            label=label,
        )
        return output

    @staticmethod
    def _save_layers(
        composition: SceneComposition,
        index: int,
        render_dir: Path,
    ) -> tuple[Path, Path]:
        bg_path = render_dir / f"background_{index:03d}.png"
        overlay_path = render_dir / f"overlay_{index:03d}.png"
        composition.background.save(bg_path, compress_level=1)
        composition.overlay.save(overlay_path, compress_level=1)
        return bg_path, overlay_path

    def _filter_graph(
        self,
        composition: SceneComposition,
        frames: int,
        *,
        fade_overlay: bool,
    ) -> str:
        s = self.settings
        if composition.motion is None:
            background = f"scale={s.width}:{s.height},setsar=1"
        else:
            background = f"{composition.motion.filter(frames, s.width, s.height, s.fps)},setsar=1"
        fade = ""
        if fade_overlay and s.overlay_fade > 0:
            fade = f",fade=t=in:st=0:d={s.overlay_fade}:alpha=1"
        return f"[0:v]{background}[bg];[1:v]format=rgba{fade}[fg];[bg][fg]overlay=0:0:format=auto,format=yuv420p[v]"
