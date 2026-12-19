import re
from pathlib import Path

from leo_video_pipeline.config import Settings
from leo_video_pipeline.models import SegmentAudio, SentenceClip
from leo_video_pipeline.subtitles import HIGHLIGHT_ON, AssSubtitleWriter, ass_escape, ass_time, highlight_mask


def marked(text, terms):
    return "".join(c for c, on in zip(text, highlight_mask(text, terms)) if on)


def test_multi_word_and_case_insensitive_highlight():
    assert marked("We build customer 360 now", ["Customer 360"]) == "customer 360"
    assert marked("Cá nhân hóa rất quan trọng", ["cá nhân hóa"]) == "Cá nhân hóa"


def test_highlight_respects_word_boundaries_but_not_for_cjk():
    assert marked("A rainy day", ["AI", "rain"]) == ""
    assert marked("顧客データは重要", ["データ"]) == "データ"


def test_time_and_escape():
    assert ass_time(3661.239) == "1:01:01.24"
    assert ass_escape(r"a\b{c}") == r"a＼b\{c\}"


def test_events_are_ordered_and_cover_sentences():
    segment = SegmentAudio(1, Path("x"), 0, 8, (
        SentenceClip("Customer 360 joins every touchpoint into one profile you can act on today.", 0, 4),
        SentenceClip("Short one.", 4.12, 2)), ("one profile",))
    events = AssSubtitleWriter(Settings()).events([segment])
    assert all(a < b for a, b, _ in events)
    assert all(prev[1] <= nxt[0] + 1e-9 for prev, nxt in zip(events, events[1:]))
    assert events[-1][1] == 6.12
    assert any(HIGHLIGHT_ON in body for *_, body in events)
    assert all(body.count(r"\N") <= 1 for *_, body in events)


def test_japanese_cards_fit_on_screen():
    writer = AssSubtitleWriter(Settings())
    text = "データは重要です" * 8
    for card in writer.cards(text):
        assert len(card) <= 2
        assert all((b - a) * 2 <= writer.line_units + 2 for a, b in card)


def test_style_uses_outline_setting_and_landscape_font(tmp_path):
    writer = AssSubtitleWriter(Settings(width=1920, height=1080, subtitle_outline=8))
    path = writer.write([], tmp_path / "s.ass")
    assert writer.font_size == 72
    assert writer.margin_v == 68
    assert re.search(r"Style: Main,DejaVu Sans,72,.*,1,8,2,2,", path.read_text(encoding="utf-8-sig"))


def test_default_subtitles_use_bottom_margin():
    writer = AssSubtitleWriter(Settings())
    assert writer.margin_v == 120
