import pytest

from video_pipeline.text import display_width, split_sentences, wrap


@pytest.mark.parametrize("text,count", [
    ("One. Two! Three?", 3),
    ("データは重要です。顧客を理解します。", 2),       # no space after 。
    ("他说：「好。」然后走了。", 2),
    ("Use tools, e.g. a CDP. Then act.", 2),
    ("Version 3.5 is out.", 1),
    ("   ", 0),
])
def test_split_sentences(text, count):
    assert len(split_sentences(text)) == count


def test_oversized_sentence_is_split_under_the_tts_byte_limit():
    parts = split_sentences("từ " * 3000)
    assert len(parts) > 1 and all(len(p.encode()) <= 3800 for p in parts)


@pytest.mark.parametrize("text", [
    "データは重要です。顧客を理解して、体験を改善します。" * 3,
    "ข้อมูลลูกค้าช่วยให้เราเข้าใจความต้องการและปรับปรุงประสบการณ์",
    "Customer data platforms unify profiles across every channel you use",
])
def test_wrap_respects_width_and_keeps_every_character(text):
    lines = wrap(text, 20)
    assert len(lines) > 1
    assert all(display_width(line) <= 22 for line in lines)  # punctuation may hang
    assert "".join(lines).replace(" ", "") == text.replace(" ", "")


def test_wrap_never_starts_a_line_with_punctuation_or_a_thai_mark():
    for line in wrap("データは重要です。顧客を理解します。" * 4 + "ที่นี่ดีมากครับผม" * 4, 8):
        assert line[0] not in "。、ิีึืุู่้๊๋"
