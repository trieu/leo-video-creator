"""Language-aware sentence splitting and line wrapping (Latin, Vietnamese, CJK, Thai)."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable

# Scripts written without spaces between words: Thai, Kana, CJK ideographs, full-width forms.
_UNSPACED = re.compile(r"[\u0e00-\u0e7f\u3000-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\uff00-\uffef]")
_NO_LINE_START = set("。、，．！？：；）」』】〉》ゝゞーぁぃぅぇぉっゃゅょァィゥェォッャュョ.,!?:;)]}%ๆฯ")
_NO_LINE_END = set("（「『【〈《([{เแโใไ")
_SENTENCE_END = re.compile(r"(?<=[.!?…])\s+|(?<=[。！？])(?![」』”’）。！？])\s*|(?<=[。！？][」』”’）])\s*")
_ABBREVIATIONS = ("e.g.", "i.e.", "vs.", "dr.", "mr.", "mrs.", "ms.", "prof.", "ts.", "ths.", "pgs.", "tp.")
_VIETNAMESE_MARK = re.compile(
    r"[ăâđêôơưĂÂĐÊÔƠƯáàảãạấầẩẫậắằẳẵặéèẻẽẹếềểễệíìỉĩịóòỏõọốồổỗộớờởỡợ"
    r"úùủũụứừửữựýỳỷỹỵ]"
)
_SCRIPT_MARKERS = {
    "ja": re.compile(r"[\u3040-\u30ff\u3400-\u9fff]"),
    "ko": re.compile(r"[\uac00-\ud7af]"),
    "th": re.compile(r"[\u0e00-\u0e7f]"),
    "zh": re.compile(r"[\u3400-\u9fff]"),
}

Span = tuple[int, int]
_NUMBER_TOKEN = re.compile(r"(?<!\w)([+-]?\d+(?:[.,]\d+)?)(%?)(?!\w)")
_VI_DIGITS = ("không", "một", "hai", "ba", "bốn", "năm", "sáu", "bảy", "tám", "chín")
_VI_NUMBER_WORD = "không|một|mốt|hai|ba|bốn|năm|lăm|sáu|bảy|tám|chín|mười|mươi|trăm|nghìn|triệu|tỷ|lẻ|phẩy"
_VI_HYPHENATED_NUMBER = re.compile(rf"\b(?:{_VI_NUMBER_WORD})(?:-(?:{_VI_NUMBER_WORD}))+\b")


def _vietnamese_below_thousand(value: int) -> str:
    hundreds, remainder = divmod(value, 100)
    tens, units = divmod(remainder, 10)
    words: list[str] = []
    if hundreds:
        words.extend((_VI_DIGITS[hundreds], "trăm"))
    if tens:
        if tens == 1:
            words.append("mười")
        else:
            words.extend((_VI_DIGITS[tens], "mươi"))
        if units:
            words.append("lăm" if units == 5 else ("mốt" if units == 1 and tens > 1 else _VI_DIGITS[units]))
    elif units:
        if hundreds:
            words.append("lẻ")
        words.append(_VI_DIGITS[units])
    return " ".join(words)


def _vietnamese_integer(value: int) -> str:
    if value == 0:
        return _VI_DIGITS[0]
    if value < 0:
        return f"âm {vietnamese_integer(-value)}"

    units = ("", "nghìn", "triệu", "tỷ", "nghìn tỷ")
    groups: list[int] = []
    remaining = value
    while remaining:
        remaining, group = divmod(remaining, 1000)
        groups.append(group)
    if len(groups) > len(units):
        raise ValueError("Vietnamese number is too large to localize")

    words: list[str] = []
    skipped_group = False
    for index in range(len(groups) - 1, -1, -1):
        group = groups[index]
        if not group:
            if words:
                skipped_group = True
            continue
        if skipped_group or (words and group < 100):
            words.append("không trăm")
            if group < 10:
                words.append("lẻ")
        words.append(_vietnamese_below_thousand(group))
        if units[index]:
            words.append(units[index])
        skipped_group = False
    return " ".join(words)


def vietnamese_integer(value: int) -> str:
    """Render an integer as Vietnamese cardinal words for speech."""
    return _vietnamese_integer(value)


def bullet_lines(text: str) -> list[str]:
    """Return non-empty bullet text while accepting common plain-text markers."""
    lines = []
    for raw in text.splitlines():
        line = raw.strip()
        if line[:1] in {"•", "-", "*"}:
            line = line[1:].strip()
        if line:
            lines.append(line)
    return lines


def localize_spoken_numbers(text: str, language: str) -> str:
    """Replace locale-sensitive integer tokens before they reach TTS.

    Narration prompts already require numbers to be written as words. This conversion is a
    defensive boundary for restored jobs, public callers, and older persisted narration plans.
    """
    if language.casefold() != "vi":
        return text

    text = re.sub(
        r"(?<!\w)([+-]?\d+(?:[.,]\d+)?)\s*[-–—]\s*([+-]?\d+(?:[.,]\d+)?)(?!\w)",
        r"\1 đến \2",
        text,
    )

    def replace(match: re.Match[str]) -> str:
        raw = match.group(1).replace(",", ".")
        whole, separator, fraction = raw.partition(".")
        spoken = vietnamese_integer(int(whole))
        if separator:
            decimal_words = " ".join(_VI_DIGITS[int(digit)] for digit in fraction)
            spoken = f"{spoken} phẩy {decimal_words}"
        return f"{spoken} phần trăm" if match.group(2) else spoken

    text = _NUMBER_TOKEN.sub(replace, text)
    return _VI_HYPHENATED_NUMBER.sub(lambda match: match.group().replace("-", " "), text)


def normalize(text: str) -> str:
    return re.sub(r"\s+", " ", unicodedata.normalize("NFC", text)).strip()


def display_width(text: str) -> int:
    """Approximate width in Latin-character units."""
    width = 0
    for ch in text:
        if unicodedata.category(ch) in ("Mn", "Me", "Cf"):
            continue
        width += 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1
    return width


def split_sentences(text: str, max_bytes: int = 3800) -> list[str]:
    sentences: list[str] = []
    for part in filter(None, (p.strip() for p in _SENTENCE_END.split(normalize(text)))):
        if sentences and sentences[-1].lower().split(" ")[-1] in _ABBREVIATIONS:
            sentences[-1] = f"{sentences[-1]} {part}"
        else:
            sentences.append(part)
    bounded: list[str] = []
    for sentence in sentences:  # TTS limits the text field to 4000 bytes
        if len(sentence.encode()) <= max_bytes:
            bounded.append(sentence)
        else:
            spans = wrap_spans(sentence, max_bytes, lambda s: len(s.encode()))
            bounded.extend(sentence[a:b] for a, b in spans)
    return bounded


def validate_spoken_language(text: str, language: str) -> None:
    """Reject narration that clearly remains in a detectable source-language script."""
    marker = _SCRIPT_MARKERS.get(language)
    if marker is not None and text.strip() and not marker.search(text):
        raise ValueError(f"Narration must contain {language} script")
    if language != "vi":
        return
    for sentence in split_sentences(text):
        latin_words = re.findall(r"\b[A-Za-zÀ-ỹ]+\b", sentence)
        if len(latin_words) >= 3 and not _VIETNAMESE_MARK.search(sentence):
            raise ValueError("Vietnamese narration contains a source-language sentence instead of translated speech")


def token_spans(text: str) -> list[Span]:
    """Unbreakable (start, end) units. Unspaced scripts break per grapheme-like cluster."""
    spans: list[Span] = []
    for word in re.finditer(r"\S+", text):
        pieces: list[Span] = []
        previous_unspaced = False
        for offset, ch in enumerate(word.group(), word.start()):
            unspaced = bool(_UNSPACED.match(ch))
            attach = bool(pieces) and (
                unicodedata.category(ch).startswith("M")
                or ch in "ะาำๅ"
                or ch in _NO_LINE_START
                or text[offset - 1] in _NO_LINE_END
                or (not unspaced and not previous_unspaced)
            )
            if attach:
                pieces[-1] = (pieces[-1][0], offset + 1)
            else:
                pieces.append((offset, offset + 1))
            previous_unspaced = unspaced
        spans.extend(pieces)
    return spans


def wrap_spans(text: str, max_width: float, measure: Callable[[str], float] = display_width) -> list[Span]:
    lines: list[Span] = []
    for start, end in token_spans(text):
        if lines and measure(text[lines[-1][0] : end]) <= max_width:
            lines[-1] = (lines[-1][0], end)
        else:
            lines.append((start, end))
    return lines


def wrap(text: str, max_width: float, measure: Callable[[str], float] = display_width) -> list[str]:
    text = normalize(text)
    return [text[a:b] for a, b in wrap_spans(text, max_width, measure)]
