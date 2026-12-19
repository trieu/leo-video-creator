import pytest

from leo_video_pipeline.text import display_width, localize_spoken_numbers, split_sentences, vietnamese_integer, wrap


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


@pytest.mark.parametrize("value,spoken", [
    (0, "không"),
    (15, "mười lăm"),
    (21, "hai mươi mốt"),
    (100, "một trăm"),
    (1001, "một nghìn không trăm lẻ một"),
    (1_000_001, "một triệu không trăm lẻ một"),
])
def test_vietnamese_integer_uses_natural_speech(value, spoken):
    assert vietnamese_integer(value) == spoken


def test_localize_spoken_numbers_only_changes_supported_locale():
    text = "100 người đạt 25%."
    assert localize_spoken_numbers(text, "vi") == "một trăm người đạt hai mươi lăm phần trăm."
    assert localize_spoken_numbers(text, "en") == text


@pytest.mark.parametrize("text,expected", [
    ("Tăng 7.7 điểm", "Tăng bảy phẩy bảy điểm"),
    ("Khoảng 3,5 lần", "Khoảng ba phẩy năm lần"),
    ("Giai đoạn 2027-2032", "Giai đoạn hai nghìn không trăm hai mươi bảy đến hai nghìn không trăm ba mươi hai"),
    ("Có tám-mươi-hai phần trăm", "Có tám mươi hai phần trăm"),
])
def test_localize_vietnamese_numbers_in_common_metric_forms(text, expected):
    assert localize_spoken_numbers(text, "vi") == expected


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
