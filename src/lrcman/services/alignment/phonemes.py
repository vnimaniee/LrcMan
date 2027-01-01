"""Korean and English pronunciation in the phone set of the VocaLRC model.

The phone tables and the Korean sound-change rules are ported from VocaLRC
(https://github.com/Backas03/VocaLRC), Copyright (c) 2026 Backas03, MIT License.
The full license text is in THIRD_PARTY_NOTICES.md.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
from pathlib import Path
import re
import unicodedata

from lrcman.services.alignment.japanese import has_han, has_kana, number_phones

_HANGUL = re.compile("[가-힣]")
_READABLE = re.compile("[가-힣A-Za-z0-9]")
# Runs of one script; a hyphen or apostrophe may join Latin letters.
_RUNS = re.compile(r"[가-힣]+|'?[A-Za-z]+(?:['\-][A-Za-z]+)*'?|[0-9]+")
_QUOTES = str.maketrans("\u2018\u2019", "''")

# ----------------------------------------------------------------------
# Korean: indexes follow the Unicode composition of Hangul syllables
# ----------------------------------------------------------------------
_ONSETS = "k k n t t ɾ m p p s s - tʃ tʃ tʃ k t p h".replace("-", "").split(" ")
_NUCLEI = (
    "a e ja je ʌ e jʌ je o wa we we jo u wʌ we wi ju ɯ ɯi i".split(" ")
)
_CODAS = "- k k k n n n t l k m l l l p l m p p t t ŋ t t k t p t".replace(
    "-", ""
).split(" ")
# What remains in the syllable and what moves on before a following vowel.
_LIAISON = (
    ("", ""), ("", "k"), ("", "k"), ("k", "s"), ("", "n"), ("n", "tʃ"), ("", "n"),
    ("", "t"), ("", "ɾ"), ("l", "k"), ("l", "m"), ("l", "p"), ("l", "s"), ("l", "t"),
    ("l", "p"), ("", "ɾ"), ("", "m"), ("", "p"), ("p", "s"), ("", "s"), ("", "s"),
    ("ŋ", ""), ("", "tʃ"), ("", "tʃ"), ("", "k"), ("", "t"), ("", "p"), ("", ""),
)  # fmt: skip
_NASALIZED = {"k": "ŋ", "t": "n", "p": "m"}
_NIEUN, _RIEUL, _MIEUM, _IEUNG, _HIEUH = 2, 5, 6, 11, 18  # onset indexes
_TAIL_NJ, _TAIL_D, _TAIL_J, _TAIL_CH, _TAIL_TH, _TAIL_H = 5, 7, 22, 23, 25, 27
_SINO_DIGITS = "영일이삼사오육칠팔구"
_SINO_UNITS = ((1000, "천"), (100, "백"), (10, "십"))

# ----------------------------------------------------------------------
# English: ARPABET symbols of the CMU dictionary
# ----------------------------------------------------------------------
_ARPABET = {
    "AA": "a", "AE": "æ", "AH": "ə", "AO": "o", "AW": "au", "AY": "ai", "EH": "e",
    "ER": "ɚ", "EY": "ei", "IH": "i", "IY": "i", "OW": "ou", "OY": "oi", "UH": "u",
    "UW": "u", "B": "b", "CH": "tʃ", "D": "d", "DH": "ð", "F": "f", "G": "g",
    "HH": "h", "JH": "dʒ", "K": "k", "L": "l", "M": "m", "N": "n", "NG": "ŋ",
    "P": "p", "R": "ɹ", "S": "s", "SH": "ʃ", "T": "t", "TH": "θ", "V": "v",
    "W": "w", "Y": "j", "Z": "z", "ZH": "ʒ",
}  # fmt: skip
# Rough letter sounds for words outside the dictionary; other letters are phones.
_GRAPHEMES = {
    "sh": "ʃ", "ch": "tʃ", "th": "θ", "ph": "f", "ng": "ŋ", "ee": "i", "ea": "i",
    "oo": "u", "a": "æ", "c": "k", "j": "dʒ", "q": "k", "r": "ɹ", "u": "ə",
    "x": "ks", "y": "i",
}  # fmt: skip
_GRAPHEME = re.compile("|".join([*_GRAPHEMES, "."]))
_DIGITS = "zero one two three four five six seven eight nine".split()


def can_read(text: str, lyrics: str) -> bool:
    """Return True if any part of a text from the lyrics can be converted to phones."""
    if _READABLE.search(_fold(text)) is not None or has_kana(text):
        return True
    return has_han(text) and has_kana(lyrics)  # Otherwise it is Chinese.


def has_hangul(text: str) -> bool:
    """Return True if the text contains Korean syllables."""
    return _HANGUL.search(unicodedata.normalize("NFC", text)) is not None


def load_dictionary(path: Path) -> dict[str, str]:
    """Read the CMU pronouncing dictionary, keeping each word's first entry."""
    entries: dict[str, str] = {}
    for row in path.read_text(encoding="utf-8").splitlines():
        word, _, sounds = row.partition(" ")
        if not word.endswith(")"):  # "word(2)" is an alternative pronunciation.
            entries[word] = sounds
    return entries


def phones(text: str, dictionary: Mapping[str, str], *, digits: str) -> str:
    """Convert a Korean or English word to phones; other characters are dropped.

    ``digits`` is the language that numbers are read in: "ko", "ja", or "en".
    """
    out: list[str] = []
    for run in _RUNS.findall(_fold(text)):
        if _HANGUL.match(run):
            out.append(_korean(run))
        elif not run.isdigit():
            out.append(_english(run, dictionary))
        elif digits == "ko":
            out.append(_korean(_sino_korean(run)))
        elif digits == "ja":
            out.append(number_phones(run))
        else:
            out.extend(_english(_DIGITS[int(digit)], dictionary) for digit in run)
    return "".join(out)


def digit_languages(lines: Sequence[Sequence[str]]) -> list[str]:
    """Decide per line in which language digits are read: "ko", "ja", or "en".

    A line with letters follows its own script; a line of digits only follows the
    majority of the song.
    """
    texts = ["".join(words) for words in lines]
    japanese = any(map(has_kana, texts))
    languages = [
        "ko"
        if has_hangul(text)
        else "ja"
        if japanese and (has_kana(text) or has_han(text))
        else "en"
        if any(ch.isalpha() for ch in text)
        else None
        for text in texts
    ]
    song = max(("ko", "ja", "en"), key=languages.count) if any(languages) else "en"
    return [language or song for language in languages]


def _fold(text: str) -> str:
    """Unify quotes and width, and strip accents without splitting Hangul."""
    decomposed = unicodedata.normalize("NFKD", text.translate(_QUOTES))
    plain = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return unicodedata.normalize("NFC", plain)


def _korean(text: str) -> str:
    """Apply liaison, nasalization, aspiration, and palatalization in a word."""
    codes = [ord(ch) - ord("가") for ch in text]
    out: list[str] = []
    carried: str | None = None
    for code, following in zip(codes, [*codes[1:], None]):
        onset_index, nucleus_index, tail = code // 588, code % 588 // 28, code % 28
        following_onset = None if following is None else following // 588
        palatalizing = following_onset in (_IEUNG, _HIEUH) and _NUCLEI[
            following % 588 // 28
        ].startswith(("i", "j"))
        onset = _ONSETS[onset_index] if carried is None else carried
        nucleus = _NUCLEI[nucleus_index]
        if onset == "tʃ":
            nucleus = nucleus.removeprefix("j")
        coda = _CODAS[tail]
        carried = None
        if tail == 0:
            pass
        elif following_onset == _IEUNG:
            coda, carried = _LIAISON[tail]
            if carried == "t" and palatalizing:
                carried = "tʃ"
        elif tail == _TAIL_H and following_onset is not None:
            coda = "n" if following_onset == _NIEUN else ""
        elif following_onset == _RIEUL and coda == "n":
            coda, carried = "l", "l"
        elif following_onset in (_NIEUN, _RIEUL) and coda == "l":
            carried = "l"
        elif following_onset == _RIEUL and coda in ("k", "t", "p", "m", "ŋ"):
            coda, carried = _NASALIZED.get(coda, coda), "n"
        elif following_onset in (_NIEUN, _MIEUM) and coda in _NASALIZED:
            coda = _NASALIZED[coda]
        elif following_onset == _HIEUH and tail in (_TAIL_NJ, _TAIL_J, _TAIL_CH):
            coda, carried = ("n" if tail == _TAIL_NJ else ""), "tʃ"
        elif following_onset == _HIEUH and tail in (_TAIL_D, _TAIL_TH) and palatalizing:
            coda, carried = "", "tʃ"
        elif following_onset == _HIEUH and coda in _NASALIZED:
            coda, carried = "", coda
        out.append(onset + nucleus + coda)
    return "".join(out)


def _sino_korean(digits: str) -> str:
    """Spell a number the way it is read aloud: 24 is i-sip-sa."""
    if len(digits) > 4 or (len(digits) > 1 and digits.startswith("0")):
        return "".join(_SINO_DIGITS[int(digit)] for digit in digits)
    number = int(digits)
    out = ""
    for size, unit in _SINO_UNITS:
        count, number = divmod(number, size)
        if count:
            out += (_SINO_DIGITS[count] if count > 1 else "") + unit
    return out + _SINO_DIGITS[number] if number or not out else out


def _english(word: str, dictionary: Mapping[str, str]) -> str:
    for spelling in _spellings(word.lower()):
        if spelling in dictionary:
            return _arpabet(dictionary[spelling])
    bare = word.strip("'")
    if "-" in bare:
        return "".join(_english(part, dictionary) for part in bare.split("-") if part)
    letters = bare.replace("'", "").lower()
    if bare.isupper() and len(letters) <= 4 and not set(letters) & set("aeiouy"):
        return "".join(_english(letter, dictionary) for letter in letters)
    graphemes = _GRAPHEME.findall(re.sub(r"(.)\1{2,}", r"\1", letters))
    return "".join(_GRAPHEMES.get(grapheme, grapheme) for grapheme in graphemes)


def _spellings(word: str) -> Iterator[str]:
    """Yield the dictionary spellings to try for a lyrics word, literal first."""
    bare = word.strip("'")
    joined = re.sub(r"['\-]", "", bare)
    yield word
    yield bare
    if word.endswith("in'"):
        yield bare + "g"  # singin' -> singing
    yield joined
    yield f"{joined[:-1]}'{joined[-1]}"  # thats -> that's
    for kept in (r"\1\1", r"\1"):
        yield re.sub(r"(.)\1{2,}", kept, joined)  # ohhh -> oh


def _arpabet(sounds: str) -> str:
    """Convert dictionary symbols, ignoring stress digits and "#" comments."""
    symbols = sounds.partition("#")[0].split()
    return "".join(_ARPABET.get(symbol.rstrip("012"), "") for symbol in symbols)
