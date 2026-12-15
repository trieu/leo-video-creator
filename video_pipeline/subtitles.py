"""Burned-in ASS subtitles with phrase highlighting."""
from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from pathlib import Path

from .config import Settings
from .models import SegmentAudio
from .text import Span, display_width, normalize, wrap_spans

HIGHLIGHT_ON = r"{\c&H0000D7FF&}"   # ASS colours are BGR: warm yellow
HIGHLIGHT_OFF = r"{\c&H00FFFFFF&}"
SIDE_MARGIN = 65


def ass_time(seconds: float) -> str:
    cs = int(round(max(0.0, seconds) * 100))
    h, rem = divmod(cs, 360000)
    m, rem = divmod(rem, 6000)
    s, cent = divmod(rem, 100)
    return f"{h}:{m:02d}:{s:02d}.{cent:02d}"


def ass_escape(text: str) -> str:
    # ASS has no escape for a backslash, so substitute a look-alike.
    return text.replace("\\", "＼").replace("{", r"\{").replace("}", r"\}")


def highlight_mask(text: str, terms: Iterable[str]) -> list[bool]:
    mask = [False] * len(text)
    for term in filter(None, (normalize(t) for t in terms)):
        pattern = re.escape(term)
        # Word boundaries only make sense for scripts that separate words with spaces.
        if display_width(term[0]) == 1 and term[0].isalnum() and not "\u0e00" <= term[0] <= "\u0e7f":
            pattern = r"(?<!\w)" + pattern
        if display_width(term[-1]) == 1 and term[-1].isalnum() and not "\u0e00" <= term[-1] <= "\u0e7f":
            pattern += r"(?!\w)"
        for m in re.finditer(pattern, text, re.IGNORECASE):
            mask[m.start():m.end()] = [True] * (m.end() - m.start())
    return mask


def render_line(text: str, mask: Sequence[bool], span: Span) -> str:
    out, i, end = [], span[0], span[1]
    while i < end:
        j = i
        while j < end and mask[j] == mask[i]:
            j += 1
        chunk = ass_escape(text[i:j])
        out.append(f"{HIGHLIGHT_ON}{chunk}{HIGHLIGHT_OFF}" if mask[i] else chunk)
        i = j
    return "".join(out)


class AssSubtitleWriter:
    """Writes timed ASS subtitles with emphasis and sentence timing."""
    def __init__(self, settings: Settings):
        s = settings
        scale = min(s.width, s.height) / 1080
        self.width, self.height, self.font = s.width, s.height, s.subtitle_font
        self.font_size = max(12, round(s.subtitle_font_size * scale))
        self.outline = max(1, round(s.subtitle_outline * scale))
        # MarginV is distance from the bottom edge. Keep it low so the
        # burned-in subtitles sit near the bottom instead of overlapping credits.
        self.margin_v = round(s.subtitle_margin_v * s.height / 1920)
        self.margin_h = round(SIDE_MARGIN * s.width / 1080)
        self.line_units = max(8, int((s.width - 2 * self.margin_h) / (self.font_size * 0.55)))

    def cards(self, text: str) -> list[list[Span]]:
        """Group a sentence into cards of at most two balanced lines."""
        lines = wrap_spans(text, self.line_units)
        cards = [lines[i:i + 2] for i in range(0, len(lines), 2)]
        return [self._balance(text, card) for card in cards]

    def _balance(self, text: str, card: list[Span]) -> list[Span]:
        if len(card) != 2:
            return card
        start, end = card[0][0], card[1][1]
        best = card
        for limit in range(self.line_units - 1, self.line_units // 2, -1):
            candidate = wrap_spans(text[start:end], limit)
            if len(candidate) != 2:
                break
            best = [(a + start, b + start) for a, b in candidate]
        return best

    def events(self, segments: Iterable[SegmentAudio]) -> list[tuple[float, float, str]]:
        events = []
        for segment in segments:
            for n, sentence in enumerate(segment.sentences):
                text = normalize(sentence.text)
                mask = highlight_mask(text, segment.emphasis_words)
                cards = self.cards(text)
                weights = [sum(display_width(text[a:b]) for a, b in card) or 1 for card in cards]
                # Hold the last card through the pause to avoid flicker between sentences.
                following = segment.sentences[n + 1:n + 2]
                last_end = following[0].start if following else sentence.end
                cursor = sentence.start
                for k, (card, weight) in enumerate(zip(cards, weights)):
                    end = cursor + sentence.duration * weight / sum(weights)
                    body = r"\N".join(render_line(text, mask, line) for line in card)
                    events.append((cursor, last_end if k == len(cards) - 1 else end, body))
                    cursor = end
        return events

    def header(self) -> str:
        return f"""[Script Info]
ScriptType: v4.00+
WrapStyle: 0
ScaledBorderAndShadow: yes
PlayResX: {self.width}
PlayResY: {self.height}

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Main,{self.font},{self.font_size},&H00FFFFFF,&H0000D7FF,&H00000000,&H96000000,-1,0,1,{self.outline},2,2,{self.margin_h},{self.margin_h},{self.margin_v},1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""

    def write(self, segments: Iterable[SegmentAudio], path: Path) -> Path:
        rows = [f"Dialogue: 0,{ass_time(a)},{ass_time(b)},Main,,0,0,0,,{body}\n"
                for a, b, body in self.events(segments)]
        path.write_text(self.header() + "".join(rows), encoding="utf-8-sig")
        return path
