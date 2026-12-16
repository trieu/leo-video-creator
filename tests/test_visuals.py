from datetime import datetime, timezone
from pathlib import Path

import pytest
from PIL import Image, ImageDraw

from video_pipeline.config import Settings
from video_pipeline.jobs import SourceMetadata
from video_pipeline.models import VisualScene
from video_pipeline.visuals import MOTIONS, FontProvider, FrameComposer, ImageLibrary


def test_wide_image_is_contained_not_cropped(tmp_path):
    image = Image.new("RGB", (1600, 900), "white")
    image.paste((255, 0, 0), (0, 0, 100, 900))   # left edge marker
    image.paste((0, 0, 255), (1500, 0, 1600, 900))
    image.save(tmp_path / "wide.png")
    settings = Settings(width=540, height=960, supersample=1)
    frame = FrameComposer(settings, FontProvider("en")).image_background(tmp_path / "wide.png")
    colours = {c for _, c in frame.getcolors(frame.width * frame.height)}
    assert frame.size == (540, 960)
    assert (255, 0, 0) in colours and (0, 0, 255) in colours


def test_exif_rotation_and_natural_order(tmp_path):
    exif = Image.Exif()
    exif[0x0112] = 6  # rotate 90 degrees
    Image.new("RGB", (80, 40)).save(tmp_path / "img10.jpg", exif=exif)
    Image.new("RGB", (80, 40)).save(tmp_path / "img2.jpg")
    assets = ImageLibrary(Settings()).load(tmp_path, tmp_path / "work")
    assert [a.name for a in assets] == ["img2.jpg", "img10.jpg"]
    assert (assets[1].width, assets[1].height) == (40, 80)


def test_avif_sample_asset_is_loaded(tmp_path):
    root = Path(__file__).resolve().parents[1]
    avif = root / "sample/input/growing_and_declining_jobs.avif"
    assert avif.is_file()

    assets = ImageLibrary(Settings()).load(avif.parent, tmp_path)

    assert avif.name in {asset.name for asset in assets}


def test_zoom_spans_the_whole_scene_however_long():
    assert "(on/599)" in MOTIONS["zoom_in"].filter(600, 1080, 1920, 30)


def test_japanese_prefers_a_cjk_font():
    assert "CJK" in FontProvider("ja").candidates(True)[0][0]


def test_missing_glyphs_fail_loudly_instead_of_drawing_boxes(monkeypatch):
    provider = FontProvider("th")
    monkeypatch.setattr(provider, "supports", lambda font: False)
    with pytest.raises(RuntimeError, match="CARD_FONT_PATH"):
        provider.get(20)


def test_card_layout_preserves_full_long_title():
    settings = Settings(width=540, height=960, supersample=1)
    composer = FrameComposer(settings, FontProvider("en"))
    scene = VisualScene(
        segment_id=1,
        visual_type="text_card",
        image_index=None,
        title="Automation changes work but does not remove every human role",
        caption="A complete caption remains visible with the title",
        highlight="The future of work",
        motion="static",
        visual_reason="test",
    )
    draw = ImageDraw.Draw(Image.new("RGB", composer.size))

    blocks, _, _, scale = composer._card_layout(
        draw, scene, int(settings.width * 0.8), int(settings.height * 0.54),
        min(settings.height, settings.width * 16 // 9),
    )

    assert "".join(blocks[1][0]).replace(" ", "") == scene.title.replace(" ", "")
    assert all("…" not in line for lines, _, _ in blocks for line in lines)
    assert scale <= 1


def test_card_layout_rejects_unrenderable_text():
    settings = Settings(width=120, height=240, supersample=1)
    composer = FrameComposer(settings, FontProvider("en"))
    scene = VisualScene(
        segment_id=1,
        visual_type="text_card",
        image_index=None,
        title=" ".join(["long"] * 200),
        caption=" ".join(["caption"] * 200),
        highlight=" ".join(["highlight"] * 50),
        motion="static",
        visual_reason="test",
    )
    draw = ImageDraw.Draw(Image.new("RGB", composer.size))

    with pytest.raises(ValueError, match="cannot fit"):
        composer._card_layout(draw, scene, 80, 40, 213)


def test_opening_credit_adds_visible_source_metadata():
    settings = Settings(width=270, height=480, supersample=1)
    composer = FrameComposer(settings, FontProvider("en"))
    overlay = Image.new("RGBA", (settings.width, settings.height), (0, 0, 0, 0))
    result = composer.opening_credit(overlay, SourceMetadata.load())
    credit_area = result.crop((0, int(settings.height * 0.67), settings.width, int(settings.height * 0.82)))
    assert credit_area.getbbox() is not None
    assert result.getbbox()[1] >= int(settings.height * 0.66)


def test_closing_overlay_brands_title_cta_and_timestamp():
    settings = Settings(width=270, height=480, supersample=1)
    composer = FrameComposer(settings, FontProvider("en"))
    result = composer.closing_overlay(
        SourceMetadata.load(),
        datetime(2026, 12, 14, 12, 30, tzinfo=timezone.utc),  # noqa: UP017
    )

    assert result.getbbox() is not None
    bottom = result.crop((0, int(settings.height * 0.9), settings.width, settings.height))
    assert bottom.getbbox() is not None


def test_closing_overlay_fits_complete_long_title():
    settings = Settings(width=270, height=480, supersample=1)
    composer = FrameComposer(settings, FontProvider("vi"))
    metadata = SourceMetadata(
        author="Trieu",
        email="trieu@leocdp.com",
        website="https://leocdp.com",
        final_title="TOP 10 KỸ NĂNG LÊN NGÔI ĐẾN 2032 | WEF 2027",
        call_to_action="Theo dõi Big Data Vietnam và cập nhật AI",
    )
    draw = ImageDraw.Draw(Image.new("RGBA", composer.size))

    lines, _ = composer._fit_closing_lines(
        draw,
        metadata.final_title,
        settings.width - int(settings.width * 0.20),
        4,
        int(settings.height * 0.28),
        max(18, int(min(settings.height, settings.width * 16 // 9) * 0.058)),
        18,
        bold=True,
        leading=1.18,
    )

    fitted = " ".join(lines)
    assert "".join(fitted.split()).replace("…", "") == "".join(metadata.final_title.split()).replace("…", "")
