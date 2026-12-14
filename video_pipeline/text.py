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

Span = tuple[int, int]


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
                or (not unspaced and not previous_unspaced))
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
        if lines and measure(text[lines[-1][0]:end]) <= max_width:
            lines[-1] = (lines[-1][0], end)
        else:
            lines.append((start, end))
    return lines


def wrap(text: str, max_width: float, measure: Callable[[str], float] = display_width) -> list[str]:
    text = normalize(text)
    return [text[a:b] for a, b in wrap_spans(text, max_width, measure)]
