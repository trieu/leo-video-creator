"""Language-aware sentence splitting and line wrapping (Latin, Vietnamese, CJK, Thai)."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import ClassVar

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
_EN_ONES = (
    "zero",
    "one",
    "two",
    "three",
    "four",
    "five",
    "six",
    "seven",
    "eight",
    "nine",
    "ten",
    "eleven",
    "twelve",
    "thirteen",
    "fourteen",
    "fifteen",
    "sixteen",
    "seventeen",
    "eighteen",
    "nineteen",
)
_EN_TENS = ("", "", "twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety")
_EN_SCALES = ("", "thousand", "million", "billion", "trillion", "quadrillion")


@dataclass(frozen=True)
class NumberSpeechStrategy:
    """Localized number pronunciation and technical-token normalization."""

    language: str
    digits: tuple[str, ...]
    decimal_word: str
    percent_word: str
    range_word: str
    negative_word: str
    digit_separator: str = " "

    def integer(self, value: int) -> str:
        if value < 0:
            return f"{self.negative_word} {self.integer(-value)}"
        return self.digit_separator.join(self.digits[int(digit)] for digit in str(value))

    def postprocess(self, text: str) -> str:
        return text


@dataclass(frozen=True)
class EnglishNumberSpeechStrategy(NumberSpeechStrategy):
    def integer(self, value: int) -> str:
        return english_integer(value)


@dataclass(frozen=True)
class VietnameseNumberSpeechStrategy(NumberSpeechStrategy):
    def integer(self, value: int) -> str:
        return vietnamese_integer(value)

    def postprocess(self, text: str) -> str:
        return _VI_HYPHENATED_NUMBER.sub(lambda match: match.group().replace("-", " "), text)


@dataclass(frozen=True)
class EastAsianNumberSpeechStrategy(NumberSpeechStrategy):
    """Cardinal strategy for Japanese, Korean, and Chinese place values."""

    places: tuple[str, ...] = ()
    groups: tuple[str, ...] = ()

    def _below_group(self, value: int) -> str:
        digits = [int(digit) for digit in f"{value:0>{len(self.places)}}"][-len(self.places):]
        words = []
        for digit, place in zip(digits, self.places):
            if not digit:
                continue
            prefix = "" if digit == 1 and place else self.digits[digit]
            words.append(f"{prefix}{place}")
        return "".join(words)

    def integer(self, value: int) -> str:
        if value == 0:
            return self.digits[0]
        if value < 0:
            return f"{self.negative_word} {self.integer(-value)}"
        chunks = []
        remaining = value
        group_size = 10 ** len(self.places)
        while remaining:
            remaining, chunk = divmod(remaining, group_size)
            chunks.append(chunk)
        if len(chunks) > len(self.groups):
            return super().integer(value)
        words = []
        for index in range(len(chunks) - 1, -1, -1):
            if chunks[index]:
                words.append(f"{self._below_group(chunks[index])}{self.groups[index]}")
        return "".join(words)


@dataclass(frozen=True)
class FrenchNumberSpeechStrategy(NumberSpeechStrategy):
    def _below_hundred(self, value: int) -> str:
        if value < 17:
            return tuple(self.digits + ("dix", "onze", "douze", "treize", "quatorze", "quinze", "seize"))[value]
        if value < 20:
            return ("dix-sept", "dix-huit", "dix-neuf")[value - 17]
        tens, units = divmod(value, 10)
        if tens == 7:
            return f"soixante-{self._below_hundred(10 + units)}"
        if tens == 9:
            return f"quatre-vingt-{self._below_hundred(10 + units)}"
        tens_word = {
            2: "vingt",
            3: "trente",
            4: "quarante",
            5: "cinquante",
            6: "soixante",
            8: "quatre-vingt",
        }[tens]
        if not units:
            return f"{tens_word}s" if tens == 8 else tens_word
        joiner = " et " if units == 1 and tens != 8 else "-"
        return f"{tens_word}{joiner}{self.digits[units]}"

    def _below_thousand(self, value: int) -> str:
        hundreds, remainder = divmod(value, 100)
        words = []
        if hundreds:
            words.append("cent" if hundreds == 1 else f"{self.digits[hundreds]} cent")
            if not remainder and hundreds > 1:
                words[-1] += "s"
        if remainder:
            words.append(self._below_hundred(remainder))
        return " ".join(words)

    def integer(self, value: int) -> str:
        if value == 0:
            return self.digits[0]
        if value < 0:
            return f"{self.negative_word} {self.integer(-value)}"
        words = []
        remaining = value
        for scale, singular in enumerate(("", "mille", "million", "milliard", "billion")):
            remaining, group = divmod(remaining, 1000)
            if not group:
                continue
            if scale == 0:
                words.append(self._below_thousand(group))
            elif scale == 1:
                words.append(singular if group == 1 else f"{self._below_thousand(group)} {singular}")
            else:
                suffix = "" if group == 1 else "s"
                words.append(f"{self._below_thousand(group)} {singular}{suffix}")
            if remaining == 0:
                break
        if remaining:
            return super().integer(value)
        return " ".join(reversed(words))


@dataclass(frozen=True)
class GermanNumberSpeechStrategy(NumberSpeechStrategy):
    _tens: ClassVar[dict[int, str]] = {
        2: "zwanzig",
        3: "dreißig",
        4: "vierzig",
        5: "fünfzig",
        6: "sechzig",
        7: "siebzig",
        8: "achtzig",
        9: "neunzig",
    }

    def _below_hundred(self, value: int) -> str:
        special = {0: "null", 10: "zehn", 11: "elf", 12: "zwölf", 13: "dreizehn",
                   14: "vierzehn", 15: "fünfzehn", 16: "sechzehn", 17: "siebzehn",
                   18: "achtzehn", 19: "neunzehn"}
        if value in special:
            return special[value]
        if value < 10:
            return self.digits[value]
        tens, units = divmod(value, 10)
        if not units:
            return self._tens[tens]
        unit = "ein" if units == 1 else self.digits[units]
        return f"{unit}und{self._tens[tens]}"

    def _below_thousand(self, value: int) -> str:
        hundreds, remainder = divmod(value, 100)
        result = ""
        if hundreds:
            unit = "ein" if hundreds == 1 else self.digits[hundreds]
            result = f"{unit}hundert"
        return f"{result}{self._below_hundred(remainder)}" if remainder else result

    def integer(self, value: int) -> str:
        if value == 0:
            return self.digits[0]
        if value < 0:
            return f"{self.negative_word} {self.integer(-value)}"
        remaining = value
        words = []
        scales = ("", "tausend", " Millionen", " Milliarden")
        for scale in scales:
            remaining, group = divmod(remaining, 1000)
            if group:
                if not scale:
                    words.append(self._below_thousand(group))
                elif scale == "tausend":
                    words.append(f"{'ein' if group == 1 else self._below_thousand(group)}tausend")
                else:
                    words.append(f"{'eine' if group == 1 else self._below_thousand(group)}{scale}")
            if not remaining:
                return "".join(reversed(words))
        return super().integer(value)


@dataclass(frozen=True)
class SpanishNumberSpeechStrategy(NumberSpeechStrategy):
    def _below_hundred(self, value: int) -> str:
        under_30 = (
            *self.digits, "diez", "once", "doce", "trece", "catorce", "quince",
            "dieciséis", "diecisiete", "dieciocho", "diecinueve", "veinte",
            "veintiuno", "veintidós", "veintitrés", "veinticuatro", "veinticinco",
            "veintiséis", "veintisiete", "veintiocho", "veintinueve",
        )
        if value < 30:
            return under_30[value]
        tens, units = divmod(value, 10)
        tens_word = ("", "", "", "treinta", "cuarenta", "cincuenta",
                     "sesenta", "setenta", "ochenta", "noventa")[tens]
        return tens_word if not units else f"{tens_word} y {self.digits[units]}"

    def _below_thousand(self, value: int) -> str:
        if value == 100:
            return "cien"
        hundreds, remainder = divmod(value, 100)
        hundreds_words = ("", "ciento", "doscientos", "trescientos", "cuatrocientos",
                          "quinientos", "seiscientos", "setecientos", "ochocientos", "novecientos")
        words = [hundreds_words[hundreds]] if hundreds else []
        if remainder:
            words.append(self._below_hundred(remainder))
        return " ".join(words)

    def integer(self, value: int) -> str:
        if value == 0:
            return self.digits[0]
        if value < 0:
            return f"{self.negative_word} {self.integer(-value)}"
        words = []
        remaining = value
        for scale in ("", "mil", "millones"):
            remaining, group = divmod(remaining, 1000)
            if group:
                if not scale:
                    words.append(self._below_thousand(group))
                elif scale == "mil":
                    words.append("mil" if group == 1 else f"{self._below_thousand(group)} mil")
                else:
                    number = "un millón" if group == 1 else f"{self._below_thousand(group)} millones"
                    words.append(number)
            if not remaining:
                return " ".join(reversed(words))
        return super().integer(value)


@dataclass(frozen=True)
class ThaiNumberSpeechStrategy(NumberSpeechStrategy):
    _places: ClassVar[tuple[str, ...]] = ("", "สิบ", "ร้อย", "พัน", "หมื่น", "แสน")

    def _below_million(self, value: int) -> str:
        words = []
        for place, digit in enumerate(reversed(tuple(map(int, str(value))))):
            if not digit:
                continue
            spoken = self.digits[digit]
            if place == 0 and len(str(value)) > 1 and digit == 1:
                spoken = "เอ็ด"
            elif place == 1 and digit == 1:
                spoken = ""
            elif place == 1 and digit == 2:
                spoken = "ยี่"
            words.append(f"{spoken}{self._places[place]}")
        return "".join(reversed(words))

    def integer(self, value: int) -> str:
        if value == 0:
            return self.digits[0]
        if value < 0:
            return f"{self.negative_word} {self.integer(-value)}"
        millions, remainder = divmod(value, 1_000_000)
        parts = []
        if millions:
            parts.append(f"{self.integer(millions)}ล้าน")
        if remainder:
            parts.append(self._below_million(remainder))
        return "".join(parts)


@dataclass(frozen=True)
class IndonesianNumberSpeechStrategy(NumberSpeechStrategy):
    def _below_thousand(self, value: int) -> str:
        hundreds, remainder = divmod(value, 100)
        words = []
        if hundreds:
            words.append("seratus" if hundreds == 1 else f"{self.digits[hundreds]} ratus")
        if remainder:
            if remainder < 10:
                words.append(self.digits[remainder])
            elif remainder < 12:
                words.append("sepuluh" if remainder == 10 else "sebelas")
            elif remainder < 20:
                words.append(f"{self.digits[remainder - 10]} belas")
            else:
                tens, units = divmod(remainder, 10)
                words.append(f"{self.digits[tens]} puluh")
                if units:
                    words.append(self.digits[units])
        return " ".join(words)

    def integer(self, value: int) -> str:
        if value == 0:
            return self.digits[0]
        if value < 0:
            return f"{self.negative_word} {self.integer(-value)}"
        words = []
        remaining = value
        for scale in ("", "ribu", "juta", "miliar", "triliun"):
            remaining, group = divmod(remaining, 1000)
            if group:
                if not scale:
                    words.append(self._below_thousand(group))
                elif scale == "ribu" and group == 1:
                    words.append("seribu")
                else:
                    words.append(f"{self._below_thousand(group)} {scale}")
            if not remaining:
                return " ".join(reversed(words))
        return super().integer(value)


@dataclass(frozen=True)
class SpokenLanguageStrategy:
    """Speech validation and number conversion for one configured language."""

    numbers: NumberSpeechStrategy
    script_marker: re.Pattern[str] | None = None
    reject_untranslated_source: bool = False

    number_token: ClassVar[re.Pattern[str]] = _NUMBER_TOKEN
    range_pattern: ClassVar[re.Pattern[str]] = re.compile(
        r"(?<!\w)([+-]?\d+(?:[.,]\d+)?)\s*[-–—]\s*"
        r"([+-]?\d+(?:[.,]\d+)?)(?!\w)"
    )

    def localize_numbers(self, text: str) -> str:
        range_replacement = rf"\1 {self.numbers.range_word} \2"
        text = self.range_pattern.sub(range_replacement, text)

        def replace(match: re.Match[str]) -> str:
            raw = match.group(1).replace(",", ".")
            whole, separator, fraction = raw.partition(".")
            spoken = self.numbers.integer(int(whole))
            if separator:
                decimal_digits = self.numbers.digit_separator.join(
                    self.numbers.digits[int(digit)] for digit in fraction
                )
                spoken = f"{spoken} {self.numbers.decimal_word} {decimal_digits}"
            if match.group(2):
                spoken = f"{spoken} {self.numbers.percent_word}"
            return spoken

        text = self.number_token.sub(replace, text)

        def replace_attached_digits(match: re.Match[str]) -> str:
            spoken = self.numbers.digit_separator.join(
                self.numbers.digits[int(digit)] for digit in match.group()
            )
            start, end = match.span()
            prefix = " " if start and text[start - 1].isalnum() and self.numbers.digit_separator else ""
            suffix = (
                " "
                if end < len(text) and text[end].isalnum() and self.numbers.digit_separator
                else ""
            )
            return f"{prefix}{spoken}{suffix}"

        return self.numbers.postprocess(re.sub(r"\d+", replace_attached_digits, text))

    def validate(self, text: str) -> None:
        if self.script_marker is not None and text.strip() and not self.script_marker.search(text):
            raise ValueError(f"Narration must contain {self.numbers.language} script")
        if not self.reject_untranslated_source:
            return
        for sentence in split_sentences(text):
            latin_words = re.findall(r"\b[A-Za-zÀ-ỹ]+\b", sentence)
            if len(latin_words) >= 3 and not _VIETNAMESE_MARK.search(sentence):
                raise ValueError(
                    "Vietnamese narration contains a source-language sentence instead of translated speech"
                )


@dataclass(frozen=True)
class SpokenLanguageRegistry:
    """Resolve configured and aliased language codes to text strategies."""

    strategies: dict[str, SpokenLanguageStrategy] = field(default_factory=dict)
    aliases: ClassVar[dict[str, str]] = {"vn": "vi"}

    def register(self, *strategies: SpokenLanguageStrategy) -> None:
        for strategy in strategies:
            self.strategies[strategy.numbers.language] = strategy

    def for_language(self, language: str) -> SpokenLanguageStrategy:
        code = self.aliases.get(language.strip().casefold(), language.strip().casefold())
        try:
            return self.strategies[code]
        except KeyError:
            raise ValueError(f"Unsupported language: {language!r}") from None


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


def english_integer(value: int) -> str:
    """Render an integer as English cardinal words for speech."""
    if value == 0:
        return _EN_ONES[0]
    if value < 0:
        return f"minus {english_integer(-value)}"

    groups = []
    remaining = value
    while remaining:
        remaining, group = divmod(remaining, 1000)
        groups.append(group)
    if len(groups) > len(_EN_SCALES):
        raise ValueError("English number is too large to localize")

    words = []
    for scale, group in reversed(tuple(enumerate(groups))):
        if not group:
            continue
        hundreds, remainder = divmod(group, 100)
        if hundreds:
            words.extend((_EN_ONES[hundreds], "hundred"))
        if remainder:
            if remainder < 20:
                words.append(_EN_ONES[remainder])
            else:
                tens, units = divmod(remainder, 10)
                words.append(_EN_TENS[tens] if not units else f"{_EN_TENS[tens]}-{_EN_ONES[units]}")
        if _EN_SCALES[scale]:
            words.append(_EN_SCALES[scale])
    return " ".join(words)


SPOKEN_LANGUAGES = SpokenLanguageRegistry()
SPOKEN_LANGUAGES.register(
    SpokenLanguageStrategy(
        EnglishNumberSpeechStrategy(
            language="en",
            digits=_EN_ONES[:10],
            decimal_word="point",
            percent_word="percent",
            range_word="to",
            negative_word="minus",
        )
    ),
    SpokenLanguageStrategy(
        VietnameseNumberSpeechStrategy(
            language="vi",
            digits=_VI_DIGITS,
            decimal_word="phẩy",
            percent_word="phần trăm",
            range_word="đến",
            negative_word="âm",
        ),
        reject_untranslated_source=True,
    ),
    SpokenLanguageStrategy(
        EastAsianNumberSpeechStrategy(
            language="ja",
            digits=("ゼロ", "一", "二", "三", "四", "五", "六", "七", "八", "九"),
            decimal_word="点",
            percent_word="パーセント",
            range_word="から",
            negative_word="マイナス",
            digit_separator="",
            places=("千", "百", "十", ""),
            groups=("", "万", "億", "兆"),
        ),
        script_marker=_SCRIPT_MARKERS["ja"],
    ),
    SpokenLanguageStrategy(
        EastAsianNumberSpeechStrategy(
            language="ko",
            digits=("영", "일", "이", "삼", "사", "오", "육", "칠", "팔", "구"),
            decimal_word="점",
            percent_word="퍼센트",
            range_word="부터",
            negative_word="마이너스",
            places=("천", "백", "십", ""),
            groups=("", "만", "억", "조"),
        ),
        script_marker=_SCRIPT_MARKERS["ko"],
    ),
    SpokenLanguageStrategy(
        EastAsianNumberSpeechStrategy(
            language="zh",
            digits=("零", "一", "二", "三", "四", "五", "六", "七", "八", "九"),
            decimal_word="点",
            percent_word="百分比",
            range_word="到",
            negative_word="负",
            digit_separator="",
            places=("千", "百", "十", ""),
            groups=("", "万", "亿", "万亿"),
        ),
        script_marker=_SCRIPT_MARKERS["zh"],
    ),
    SpokenLanguageStrategy(
        FrenchNumberSpeechStrategy(
            language="fr",
            digits=("zéro", "un", "deux", "trois", "quatre", "cinq", "six", "sept", "huit", "neuf"),
            decimal_word="virgule",
            percent_word="pour cent",
            range_word="à",
            negative_word="moins",
        )
    ),
    SpokenLanguageStrategy(
        GermanNumberSpeechStrategy(
            language="de",
            digits=("null", "eins", "zwei", "drei", "vier", "fünf", "sechs", "sieben", "acht", "neun"),
            decimal_word="Komma",
            percent_word="Prozent",
            range_word="bis",
            negative_word="minus",
        )
    ),
    SpokenLanguageStrategy(
        SpanishNumberSpeechStrategy(
            language="es",
            digits=("cero", "uno", "dos", "tres", "cuatro", "cinco", "seis", "siete", "ocho", "nueve"),
            decimal_word="coma",
            percent_word="por ciento",
            range_word="a",
            negative_word="menos",
        )
    ),
    SpokenLanguageStrategy(
        ThaiNumberSpeechStrategy(
            language="th",
            digits=("ศูนย์", "หนึ่ง", "สอง", "สาม", "สี่", "ห้า", "หก", "เจ็ด", "แปด", "เก้า"),
            decimal_word="จุด",
            percent_word="เปอร์เซ็นต์",
            range_word="ถึง",
            negative_word="ลบ",
        ),
        script_marker=_SCRIPT_MARKERS["th"],
    ),
    SpokenLanguageStrategy(
        IndonesianNumberSpeechStrategy(
            language="id",
            digits=("nol", "satu", "dua", "tiga", "empat", "lima", "enam", "tujuh", "delapan", "sembilan"),
            decimal_word="koma",
            percent_word="persen",
            range_word="sampai",
            negative_word="minus",
        )
    ),
)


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
    return SPOKEN_LANGUAGES.for_language(language).localize_numbers(text)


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
    SPOKEN_LANGUAGES.for_language(language).validate(text)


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
