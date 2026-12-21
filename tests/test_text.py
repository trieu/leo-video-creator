import pytest

from leo_video_pipeline.config import LANGUAGE_ALIASES, LANGUAGES
from leo_video_pipeline.text import (
    SPOKEN_LANGUAGES,
    display_width,
    english_integer,
    localize_spoken_numbers,
    split_sentences,
    validate_spoken_language,
    vietnamese_integer,
    wrap,
)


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


def test_localize_spoken_numbers_supports_vietnamese_and_english():
    text = "100 người đạt 25%."
    assert localize_spoken_numbers(text, "vi") == "một trăm người đạt hai mươi lăm phần trăm."
    assert localize_spoken_numbers(text, "en") == "one hundred người đạt twenty-five percent."


@pytest.mark.parametrize("value,spoken", [
    (0, "zero"),
    (15, "fifteen"),
    (21, "twenty-one"),
    (100, "one hundred"),
    (1001, "one thousand one"),
    (1_000_001, "one million one"),
])
def test_english_integer_uses_natural_speech(value, spoken):
    assert english_integer(value) == spoken


@pytest.mark.parametrize("text,expected", [
    ("The workflow has 10 stages.", "The workflow has ten stages."),
    ("Verify with SHA-256 and MP3 audio.", "Verify with SHA-two hundred fifty-six and MP three audio."),
    ("Stages 1-3 are checked.", "Stages one to three are checked."),
    ("Latency is 2.5 percent.", "Latency is two point five percent."),
])
def test_localize_english_numbers_in_common_technical_forms(text, expected):
    assert localize_spoken_numbers(text, "en") == expected


@pytest.mark.parametrize("text,expected", [
    ("Tăng 7.7 điểm", "Tăng bảy phẩy bảy điểm"),
    ("Khoảng 3,5 lần", "Khoảng ba phẩy năm lần"),
    ("Giai đoạn 2027-2032", "Giai đoạn hai nghìn không trăm hai mươi bảy đến hai nghìn không trăm ba mươi hai"),
    ("Có tám-mươi-hai phần trăm", "Có tám mươi hai phần trăm"),
])
def test_localize_vietnamese_numbers_in_common_metric_forms(text, expected):
    assert localize_spoken_numbers(text, "vi") == expected


@pytest.mark.parametrize(
    "language,expected",
    [
        ("vi", "tám mươi hai phần trăm"),
        ("en", "eighty-two percent"),
        ("ja", "八十二 パーセント"),
        ("ko", "팔십이 퍼센트"),
        ("zh", "八十二 百分比"),
        ("fr", "quatre-vingt-deux pour cent"),
        ("de", "zweiundachtzig Prozent"),
        ("es", "ochenta y dos por ciento"),
        ("th", "แปดสิบสอง เปอร์เซ็นต์"),
        ("id", "delapan puluh dua persen"),
    ],
)
def test_localize_numbers_in_every_supported_language(language, expected):
    assert localize_spoken_numbers("82%", language) == expected


@pytest.mark.parametrize("language", [*LANGUAGES, *LANGUAGE_ALIASES])
def test_number_localization_never_leaves_digits_in_speech(language):
    spoken = localize_spoken_numbers("82%, 2027-2032, SHA-256, MP3.", language)

    assert not any(character.isdigit() for character in spoken)


def test_text_strategy_registry_matches_readme_languages():
    assert set(SPOKEN_LANGUAGES.strategies) == set(LANGUAGES)
    assert localize_spoken_numbers("10", "vn") == localize_spoken_numbers("10", "vi")


@pytest.mark.parametrize(
    "language,text",
    [
        ("ja", "English-only narration"),
        ("ko", "English-only narration"),
        ("zh", "English-only narration"),
        ("th", "English-only narration"),
    ],
)
def test_script_languages_reject_untranslated_narration(language, text):
    with pytest.raises(ValueError, match="must contain"):
        validate_spoken_language(text, language)


def test_text_strategy_rejects_unknown_language():
    with pytest.raises(ValueError, match="Unsupported language"):
        localize_spoken_numbers("10", "xx")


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
