"""Japanese words and their pronunciation in the phone set of the VocaLRC model.

Japanese is written without spaces, and kanji do not show how they are read, so both
come from the Sudachi dictionary. The phones of each syllable follow VocaLRC
(https://github.com/Backas03/VocaLRC), Copyright (c) 2026 Backas03, MIT License.
"""

from __future__ import annotations

from bisect import bisect_right
from collections.abc import Sequence
from dataclasses import dataclass
from functools import cached_property
from itertools import accumulate
from pathlib import Path
import re
from typing import Any
import unicodedata

_KANA = "ぁ-ゖァ-ヺー"
_HAN = "々〆\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff"
# Numbers belong to the Japanese text next to them, as their reading depends on it.
_JAPANESE_RUN = re.compile(f"[0-9]*[{_KANA}{_HAN}][0-9{_KANA}{_HAN}]*")
_HAS_KANA = re.compile("[ぁ-ゖァ-ヺ]")
_HAS_HAN = re.compile(f"[{_HAN}]")
_TO_KATAKANA = {code: code + 0x60 for code in range(ord("ぁ"), ord("ゖ") + 1)}

_VOWELS = "aiueo"
_ROWS = {
    "": "アイウエオ", "k": "カキクケコ", "s": "サ-スセソ", "t": "タ--テト", "n": "ナニヌネノ",
    "h": "ハヒ-ヘホ", "m": "マミムメモ", "j": "ヤ-ユ-ヨ", "ɾ": "ラリルレロ", "w": "ワ----",
    "g": "ガギグゲゴ", "z": "ザ-ズゼゾ", "d": "ダ--デド", "b": "バビブベボ", "p": "パピプペポ",
}  # fmt: skip
_SYLLABLES = {
    kana: consonant + vowel
    for consonant, row in _ROWS.items()
    for kana, vowel in zip(row, _VOWELS)
    if kana != "-"
} | {
    "シ": "ʃi", "チ": "tʃi", "ツ": "tsu", "フ": "fu", "ジ": "dʒi", "ヂ": "dʒi", "ヅ": "zu",
    "ヴ": "vu", "ヰ": "i", "ヱ": "e", "ヲ": "o", "ヵ": "ka", "ヶ": "ke", "ヮ": "wa",
    "ン": "ɴ", "ッ": "ʔ",
}  # fmt: skip
_SMALL_Y = dict(zip("ャュョ", "auo"))
_SMALL_VOWELS = dict(zip("ァィゥェォ", _VOWELS))
_JOINS_PREVIOUS = {*_SMALL_Y, *_SMALL_VOWELS, "ー"}
# Usual in songs, where the dictionary has the formal reading.
_SUNG_READINGS = {"私": "ワタシ", "明日": "アシタ"}

_DIGITS = ("", "イチ", "ニ", "サン", "ヨン", "ゴ", "ロク", "ナナ", "ハチ", "キュー")
_SPELLED_DIGITS = ("レイ", *_DIGITS[1:9], "キュウ")
_UNITS = ((1000, "セン"), (100, "ヒャク"), (10, "ジュー"))
_IRREGULAR = {
    "サンセン": "サンゼン", "ハチセン": "ハッセン", "サンヒャク": "サンビャク",
    "ロクヒャク": "ロッピャク", "ハチヒャク": "ハッピャク",
}  # fmt: skip


@dataclass(frozen=True)
class _Morpheme:
    """A dictionary word: its length in characters and how it is pronounced."""

    length: int
    phones: str
    continues: bool  # An ending, which is sung as one word with what precedes it.


class JapaneseReader:
    """Splits Japanese lyrics into words and looks up how they are read."""

    def __init__(self, dictionary: Path) -> None:
        self._path = dictionary

    @cached_property
    def _tokenizer(self) -> Any:
        # Loaded only for Japanese lyrics.
        from sudachipy import Config, Dictionary

        return Dictionary(config=Config(system=str(self._path))).create()

    def split(self, line: str) -> tuple[str, ...]:
        """Split a line into words; joining them restores the line."""
        cuts = {match.start() for match in re.finditer(r"(?<!\S)\S", line)}
        for run in _JAPANESE_RUN.finditer(_widened(line)):
            position = run.start()
            for morpheme in self._read(run.group()):
                if position == run.start() or not morpheme.continues:
                    cuts.add(_before_brackets(line, position))
                position += morpheme.length
            # Another script may go on without a space.
            following = re.compile(r"[^\W_]").search(line, position)
            if following:
                cuts.add(_before_brackets(line, following.start()))
        if not cuts:
            return ()
        edges = [0, *sorted(cuts - {0, min(cuts)}), len(line)]
        return tuple(line[a:b] for a, b in zip(edges, edges[1:]))

    def phones(self, words: Sequence[str]) -> list[str | None]:
        """Return the phones of each word of a line, or None if it is not Japanese."""
        ends = list(accumulate(map(len, words)))
        result: list[str | None] = [None] * len(words)
        for run in _JAPANESE_RUN.finditer(_widened("".join(words))):
            position = run.start()
            for morpheme in self._read(run.group()):
                index = bisect_right(ends, position)
                result[index] = (result[index] or "") + morpheme.phones
                position += morpheme.length
        return result

    def _read(self, text: str) -> list[_Morpheme]:
        tokens = list(self._tokenizer.tokenize(text))
        result: list[_Morpheme] = []
        reading = ""
        for token, following in zip(tokens, [*tokens[1:], None]):
            surface, kind = token.surface(), token.part_of_speech()
            sound = _reading(token, following.surface() if following else "")
            # Rare words written in kana may be torn apart inside a syllable.
            torn = None
            if result and surface[0].translate(_TO_KATAKANA) in _JOINS_PREVIOUS:
                torn = result.pop()
            reading = reading + sound if torn else sound
            # "omou" and "nageita" keep both vowels, other than "ikoo" and "kiree".
            plain = kind[0] == "動詞" and not kind[5].startswith("意志推量形")
            ending = kind[0] in ("助動詞", "接尾辞") or kind[1] == "接続助詞"
            result.append(
                _Morpheme(
                    length=len(surface) + (torn.length if torn else 0),
                    phones=kana_phones(reading, keep_last=plain),
                    continues=torn.continues if torn else ending,
                )
            )
        return result


def check_runtime() -> None:
    """Raise an exception if the Sudachi library does not work."""
    import sudachipy

    # The dictionary cannot be opened yet, as it may not have been downloaded.
    settings = Path(sudachipy.__file__).parent / "resources" / "sudachi.json"
    if not settings.is_file():
        raise FileNotFoundError(settings)


def has_kana(text: str) -> bool:
    """Return True if the text contains a script that only Japanese uses."""
    return _HAS_KANA.search(unicodedata.normalize("NFKC", text)) is not None


def has_han(text: str) -> bool:
    """Return True if the text contains characters shared with Chinese."""
    return _HAS_HAN.search(text) is not None


def number_phones(digits: str) -> str:
    """Return how a number without a counter is read."""
    return kana_phones(_number(digits))


def _reading(token: Any, following: str) -> str:
    """Return how a word is read in katakana, which is not always its dictionary form."""
    surface, kind = token.surface(), token.part_of_speech()[0]
    if surface.isdigit():
        return _number(surface)
    if digits := re.match("[0-9]+", surface):
        # The dictionary spells out the digits of "100万": ichi rei rei man.
        spelled = "".join(_SPELLED_DIGITS[int(digit)] for digit in digits.group())
        reading = token.reading_form()
        if reading.startswith(spelled):
            return _number(digits.group()) + reading.removeprefix(spelled)
        return reading  # Such as "futari" for two people.
    if surface in _SUNG_READINGS:
        return _SUNG_READINGS[surface]
    if surface == "何" and following[:1] in tuple("をがもにはかへ"):
        return "ナニ"
    written = surface.translate(_TO_KATAKANA)
    reading = token.reading_form() if has_han(surface) else written
    # Particles, and the greetings and conjunctions that end with one.
    if kind in ("助詞", "感動詞", "接続詞") and surface.endswith("は"):
        return reading[:-1] + "ワ"
    return "エ" if kind == "助詞" and surface == "へ" else reading


def _widened(text: str) -> str:
    """Unify the width of letters and digits without moving any of them."""
    return "".join(
        wide if len(wide := unicodedata.normalize("NFKC", ch)) == 1 else ch for ch in text
    )


def _before_brackets(line: str, position: int) -> int:
    while position and unicodedata.category(line[position - 1]) in ("Ps", "Pi"):
        position -= 1
    return position


def kana_phones(reading: str, *, keep_last: bool = False) -> str:
    """Convert katakana to phones, with long vowels as they are spoken.

    ``keep_last`` is for verbs, whose last vowel does not lengthen the one before.
    """
    out = ""
    for index, kana in enumerate(reading):
        vowel = out[-1:] if out[-1:] in _VOWELS else ""
        if kana == "ー":
            out += vowel
        elif kana in _SMALL_Y and vowel:
            soft = out[:-1].endswith(("ʃ", "ʒ", "j"))
            out = out[:-1] + ("" if soft else "j") + _SMALL_Y[kana]
        elif kana in _SMALL_VOWELS:
            sound = _SMALL_VOWELS[kana]
            previous = reading[index - 1] if index else ""
            if previous in ("ウ", "イ") and vowel != sound:
                out = out[:-1] + ("w" if previous == "ウ" else "j") + sound
            elif vowel in ("u", "i", "e", "o") and out[-2:-1] not in _VOWELS and vowel != sound:
                out = out[:-1] + sound  # A foreign syllable such as "fa" or "ti".
            else:
                out += sound
        elif (vowel, kana) in (("o", "ウ"), ("e", "イ")) and not (
            keep_last and index == len(reading) - 1
        ):
            out += vowel
        else:
            out += _SYLLABLES.get(kana, "")
    return out


def _number(digits: str) -> str:
    if len(digits) > 4 or digits.startswith("0"):
        return "".join("ゼロ" if digit == "0" else _DIGITS[int(digit)] for digit in digits)
    number, out = int(digits), ""
    for size, unit in _UNITS:
        count, number = divmod(number, size)
        if count:
            part = (_DIGITS[count] if count > 1 else "") + unit
            out += _IRREGULAR.get(part, part)
    return out + _DIGITS[number]
