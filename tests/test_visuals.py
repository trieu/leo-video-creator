from datetime import datetime, timezone
from pathlib import Path

import pytest
from PIL import Image, ImageDraw

from leo_video_pipeline.config import Settings
from leo_video_pipeline.jobs import SourceMetadata
from leo_video_pipeline.media import FFmpeg
from leo_video_pipeline.models import ImageAsset, VisualScene
from leo_video_pipeline.visuals import (
    FIT_STRATEGIES,
    MOTIONS,
    FontProvider,
    FrameBox,
    FrameComposer,
    ImageLibrary,
    SceneRenderer,
)


def test_wide_image_is_contained_not_cropped(tmp_path):
    image = Image.new("RGB", (1600, 900), "white")
    image.paste((255, 0, 0), (0, 0, 100, 900))  # left edge marker
    image.paste((0, 0, 255), (1500, 0, 1600, 900))
    image.save(tmp_path / "wide.png")
    settings = Settings(width=540, height=960, supersample=1)
    frame = FrameComposer(settings, FontProvider("en")).image_background(tmp_path / "wide.png")
    colours = {c for _, c in frame.getcolors(frame.width * frame.height)}
    assert frame.size == (540, 960)
    assert (255, 0, 0) in colours and (0, 0, 255) in colours


@pytest.mark.parametrize("size", [(1600, 900), (900, 1600), (1000, 1000)])
@pytest.mark.parametrize("content_type", ["infographic", "chart", "screenshot", "document"])
def test_content_rich_images_are_fully_contained(tmp_path, size, content_type):
    image = Image.new("RGB", size, "white")
    draw = ImageDraw.Draw(image)
    draw.rectangle((0, 0, max(1, size[0] // 20), size[1]), fill=(255, 0, 0))
    draw.rectangle((size[0] - max(1, size[0] // 20), 0, size[0], size[1]), fill=(0, 0, 255))
    path = tmp_path / "content.png"
    image.save(path)
    settings = Settings(width=540, height=960, supersample=1)
    composer = FrameComposer(settings, FontProvider("en"))

    frame = composer.image_background(path, content_type)
    layout = composer.detail_layout(content_type)
    crop = frame.crop((layout.source.left, layout.source.top, layout.source.right, layout.source.bottom))
    colours = {colour for _, colour in crop.getcolors(crop.width * crop.height)}

    assert frame.size == composer.size
    assert (255, 0, 0) in colours and (0, 0, 255) in colours


@pytest.mark.parametrize(
    "content_type",
    [
        "infographic",
        "chart",
        "screenshot",
        "photography",
        "illustration",
        "document",
    ],
)
def test_detail_layout_has_non_overlapping_title_source_and_subtitle_zones(
    content_type,
):
    settings = Settings(width=540, height=960)
    layout = FrameComposer(settings, FontProvider("en")).detail_layout(
        content_type
    )

    assert layout.title.bottom <= layout.source.top
    assert layout.source.bottom <= layout.subtitle.top
    if content_type == "photography":
        assert layout.source.left == 0 and layout.source.right == settings.width
    else:
        assert layout.source.left > 0 and layout.source.right < settings.width
    assert layout.subtitle.top >= int(settings.height * 0.75)


def test_photography_layout_keeps_full_width_without_entering_title_zone():
    settings = Settings(
        width=540,
        height=960,
        detail_title_zone=0.35,
        detail_image_bottom=0.80,
    )

    layout = FrameComposer(
        settings,
        FontProvider("en"),
    ).detail_layout("photography")

    assert layout.source == FrameBox(
        0,
        int(settings.height * settings.detail_title_zone),
        settings.width,
        int(settings.height * settings.detail_image_bottom),
    )
    assert layout.title.bottom == layout.source.top


def test_long_vietnamese_detail_text_stays_in_title_zone():
    settings = Settings(width=540, height=960, supersample=1)
    composer = FrameComposer(settings, FontProvider("vi"))
    scene = VisualScene(
        segment_id=2,
        visual_type="image",
        image_index=0,
        title=("Bảy trong mười kỹ năng hàng đầu là phi kỹ thuật và con người vẫn giữ vai trò trung tâm"),
        caption=("AI literacy phải đi cùng tư duy phản biện, khả năng thích nghi và hợp tác để tạo giá trị bền vững."),
        highlight="phi kỹ thuật",
        motion="static",
        visual_reason="Long translated text must fit without covering the source image.",
    )

    overlay = composer.title_overlay(scene)
    layout = composer.detail_layout("infographic")

    assert overlay.getbbox() is not None
    assert overlay.getbbox()[3] <= layout.title.bottom


def test_photography_uses_cover_but_information_types_use_contain():
    image = Image.new("RGB", (1600, 900), "white")

    photo = FIT_STRATEGIES["photography"].place(image, (400, 500))
    infographic = FIT_STRATEGIES["infographic"].place(image, (400, 500))

    assert photo.size == (400, 500)
    assert infographic.size == (400, 225)


@pytest.mark.integration
def test_rendered_detail_video_frame_preserves_chart_edges(tmp_path):
    settings = Settings(
        width=540,
        height=960,
        supersample=1,
        overlay_fade=0,
        fps=10,
    )
    source = tmp_path / "chart.png"
    image = Image.new("RGB", (1200, 1000), "white")
    image.paste((255, 0, 0), (0, 0, 80, 1000))
    image.paste((0, 0, 255), (1120, 0, 1200, 1000))
    image.save(source)
    asset = ImageAsset(0, source.name, source, source, 1200, 1000, "chart")
    scene = VisualScene(
        segment_id=2,
        visual_type="image",
        image_index=0,
        title="Biểu đồ kỹ năng năm 2032",
        caption="Toàn bộ giá trị và nhãn được giữ nguyên.",
        highlight="77 điểm",
        motion="zoom_in",
        visual_reason="The chart directly supports the spoken values and labels.",
    )
    ffmpeg = FFmpeg()
    ffmpeg.require()
    video = SceneRenderer(
        settings,
        FrameComposer(settings, FontProvider("vi")),
        ffmpeg,
        SourceMetadata.load(),
    ).render(scene, [asset], 20, 2, tmp_path)
    frame_path = tmp_path / "frame.png"
    ffmpeg.run(
        ["-ss", "1", "-i", str(video), "-frames:v", "1", "-y", str(frame_path)], label="extract detail regression frame"
    )
    frame = Image.open(frame_path).convert("RGB").resize((108, 192))
    pixels = list(frame.get_flattened_data())

    assert any(red > 150 and green < 80 and blue < 80 for red, green, blue in pixels)
    assert any(blue > 150 and red < 80 and green < 80 for red, green, blue in pixels)
    assert frame.size == (108, 192)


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
    avif = root / "sample/input1/growing_and_declining_jobs.avif"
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
        draw,
        scene,
        int(settings.width * 0.8),
        int(settings.height * 0.54),
        min(settings.height, settings.width * 16 // 9),
    )

    assert "".join(blocks[1][0]).replace(" ", "") == scene.title.replace(" ", "")
    assert all("…" not in line for lines, _, _ in blocks for line in lines)
    assert scale <= 1


def test_mobile_summary_card_keeps_text_out_of_subtitle_zone():
    settings = Settings(width=270, height=480, supersample=1)
    composer = FrameComposer(settings, FontProvider("en"))
    scene = VisualScene(
        segment_id=4,
        visual_type="text_card",
        image_index=None,
        title="Three key ideas",
        caption="Unify context, improve decisions, then act.",
        highlight="Customer 360",
        motion="static",
        visual_reason="A mobile-first summary card with one dominant headline.",
    )

    overlay = composer.card_overlay(scene)

    assert overlay.getbbox() is not None
    assert overlay.getbbox()[3] <= int(settings.height * 0.64)


def test_card_layout_does_not_repeat_highlight_as_caption():
    settings = Settings(width=270, height=480, supersample=1)
    composer = FrameComposer(settings, FontProvider("en"))
    scene = VisualScene(
        segment_id=4,
        visual_type="text_card",
        image_index=None,
        title="One-line recap",
        caption="Unified customer context improves decisions.",
        highlight="Unified customer context improves decisions.",
        motion="static",
        visual_reason="A one-line recap reinforces the central supported idea.",
    )
    draw = ImageDraw.Draw(Image.new("RGB", composer.size))

    blocks, _, _, _ = composer._card_layout(
        draw,
        scene,
        int(settings.width * 0.8),
        int(settings.height * 0.54),
        min(settings.height, settings.width * 16 // 9),
    )

    assert len(blocks) == 2
    assert sum(
        " ".join(lines).casefold().rstrip(".") == scene.caption.casefold().rstrip(".")
        for lines, _, _ in blocks
    ) == 1


def test_key_takeaways_card_renders_three_separate_bullet_rows():
    settings = Settings(width=270, height=480, supersample=1)
    composer = FrameComposer(settings, FontProvider("en"))
    scene = VisualScene(
        segment_id=4,
        visual_type="text_card",
        image_index=None,
        title="Key Takeaways",
        caption=(
            "In summary, there are three important ideas to remember.\n"
            "• Unified customer context improves decisions\n"
            "• Shared context supports consistent customer decisions\n"
            "• A trusted profile provides a practical starting point"
        ),
        highlight="Key Takeaways",
        motion="static",
        visual_reason="Overview of the three supported summary ideas.",
    )

    overlay = composer.card_overlay(scene)
    row_top = int(settings.height * 0.25)
    row_height = int(settings.height * 0.115)

    assert all(
        overlay.crop(
            (
                0,
                row_top + index * row_height,
                settings.width,
                row_top + (index + 1) * row_height,
            )
        ).getbbox()
        is not None
        for index in range(3)
    )
    assert overlay.getbbox()[3] <= int(settings.height * 0.64)


def test_key_takeaways_card_renders_supported_bullets_and_evidence_note():
    settings = Settings(width=270, height=480, supersample=1)
    composer = FrameComposer(settings, FontProvider("en"))
    scene = VisualScene(
        segment_id=4,
        visual_type="text_card",
        image_index=None,
        title="Key Takeaways",
        caption=(
            "In summary, there are three important ideas to remember.\n"
            "• Unified customer context improves decisions\n"
            "• A trusted profile supports practical action\n"
            "• Consistent context helps every customer interaction"
        ),
        highlight="Key Takeaways",
        motion="static",
        visual_reason="Supported ideas with an explicit evidence gap.",
    )

    overlay = composer.card_overlay(scene)

    assert overlay.getbbox() is not None
    assert overlay.getbbox()[3] <= int(settings.height * 0.64)


def test_editorial_bullet_card_uses_standard_layout():
    settings = Settings(width=270, height=480, supersample=1)
    composer = FrameComposer(settings, FontProvider("en"))
    scene = VisualScene(
        segment_id=3,
        visual_type="text_card",
        image_index=None,
        title="Three practical implications",
        caption="• First supported implication\n• Second supported implication\n• Third supported implication",
        highlight="Practical implications",
        motion="static",
        visual_reason="Editorial context uses a short three-item list.",
    )

    overlay = composer.card_overlay(scene)

    assert overlay.getbbox() is not None
    assert overlay.getbbox()[3] <= int(settings.height * 0.64)


@pytest.mark.parametrize("bullet_count", [0, 4])
def test_key_takeaways_card_rejects_invalid_bullet_count(bullet_count):
    settings = Settings(width=270, height=480, supersample=1)
    composer = FrameComposer(settings, FontProvider("en"))
    caption = "\n".join(f"• Bullet {index}" for index in range(1, bullet_count + 1))
    scene = VisualScene(
        segment_id=4,
        visual_type="text_card",
        image_index=None,
        title="Key Takeaways",
        caption=caption,
        highlight="Key Takeaways",
        motion="static",
        visual_reason="Invalid bullet count.",
    )

    with pytest.raises(ValueError, match="exactly three bullets|one intro"):
        composer.summary_overview_overlay(scene)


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


def test_opening_credit_displays_readable_source_url_not_website(monkeypatch):
    settings = Settings(width=270, height=480, supersample=1)
    composer = FrameComposer(settings, FontProvider("en"))
    overlay = Image.new("RGBA", composer.size, (0, 0, 0, 0))
    metadata = SourceMetadata(
        author="Bethinking",
        website="https://bethinking.org",
        source_url=(
            "https://www.bethinking.org/human-life/"
            "sapiens-review?utm_source=newsletter#analysis"
        ),
        final_title="Sapiens review",
        call_to_action="Learn more",
    )
    drawn_text: list[str] = []
    delegate = ImageDraw.Draw(overlay)
    original_draw = ImageDraw.Draw

    class RecordingDraw:
        def text(self, xy, text, *args, **kwargs):
            drawn_text.append(str(text))
            return delegate.text(xy, text, *args, **kwargs)

        def __getattr__(self, name):
            return getattr(delegate, name)

    monkeypatch.setattr(ImageDraw, "Draw", lambda image: RecordingDraw())
    result = composer.opening_credit(overlay, metadata)
    monkeypatch.setattr(ImageDraw, "Draw", original_draw)

    assert "SOURCE URL" in drawn_text
    assert "WEBSITE" not in drawn_text
    assert "https://" not in " ".join(drawn_text)
    assert "utm_source" not in " ".join(drawn_text)
    source_index = drawn_text.index("SOURCE URL")
    displayed = "".join(drawn_text[source_index + 1:])
    assert "bethinking.org/human-life/sapiens-review" == "".join(
        displayed.split()
    )
    assert overlay.getbbox()[3] <= int(settings.height * 0.83)
    assert result is overlay


def test_opening_credit_omits_empty_optional_contact_rows(monkeypatch):
    settings = Settings(width=270, height=480, supersample=1)
    composer = FrameComposer(settings, FontProvider("en"))
    overlay = Image.new("RGBA", (settings.width, settings.height), (0, 0, 0, 0))
    metadata = SourceMetadata(
        author="Trieu",
        email=None,
        website="",
        final_title="Title",
        call_to_action="Learn more",
    )
    drawn_text = []
    delegate = ImageDraw.Draw(overlay)
    original_draw = ImageDraw.Draw

    class RecordingDraw:
        def text(self, xy, text, *args, **kwargs):
            drawn_text.append(text)
            return delegate.text(xy, text, *args, **kwargs)

        def __getattr__(self, name):
            return getattr(delegate, name)

    monkeypatch.setattr(ImageDraw, "Draw", lambda image: RecordingDraw())
    result = composer.opening_credit(overlay, metadata)
    monkeypatch.setattr(ImageDraw, "Draw", original_draw)

    assert "AUTHOR" in drawn_text
    assert "EMAIL" not in drawn_text
    assert "SOURCE URL" not in drawn_text
    assert result is overlay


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
