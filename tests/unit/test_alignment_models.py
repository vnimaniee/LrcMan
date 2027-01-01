"""Unit tests for pronunciation, CTC alignment, and the VocaLRC model's numerics."""

from __future__ import annotations

import json
import math
import os
from pathlib import Path
import pickle
import sys
import types
import zipfile

import numpy as np
import pytest

from lrcman.services.alignment import (
    japanese,
    openvino_runtime,
    phonemes,
    vocalrc_model,
)
from lrcman.services.alignment.base import (
    AlignmentCancelled,
    AlignmentError,
    AlignmentTask,
    LineRequest,
)
from lrcman.services.alignment.vocalrc import VocaLrcEngine
from tests.alignment_fakes import LetterModel

_DICTIONARY = {
    "every": "EH1 V ER0 IY0",
    "that's": "DH AE1 T S",
    "singing": "S IH1 NG IH0 NG",
    "oh": "OW1",
    "two": "T UW1",
    "four": "F AO1 R",
    "love": "L AH1 V # comment",
}


# ----------------------------------------------------------------------
# Pronunciation
# ----------------------------------------------------------------------
@pytest.mark.parametrize(
    ("word", "expected"),
    [
        ("국물", "kuŋmul"),  # nasalization
        ("독립", "toŋnip"),
        ("신라", "silla"),  # lateralization
        ("같이", "katʃi"),  # palatalization
        ("닭이", "talki"),  # liaison of a consonant cluster
        ("축하", "tʃuka"),  # aspiration
        ("좋아", "tʃoa"),  # silent h
        ("24", "isipsa"),
        ("1004", "tʃʌnsa"),
        ("사랑해~", "saɾaŋhe"),
    ],
)
def test_korean_words_follow_sound_changes(word: str, expected: str) -> None:
    assert phonemes.phones(word, {}, digits="ko") == expected


@pytest.mark.parametrize(
    ("word", "expected"),
    [
        ("Every", "evɚi"),
        ("thats", "ðæts"),
        ("singin\u2019", "siŋiŋ"),
        ("ohhhh!", "ou"),
        ("(love-love)", "ləvləv"),
        ("24", "tufoɹ"),
        ("zyx", "ziks"),  # not in the dictionary
        ("♪", ""),
    ],
)
def test_english_words_use_the_dictionary_loosely(word: str, expected: str) -> None:
    assert phonemes.phones(word, _DICTIONARY, digits="en") == expected


def test_readable_scripts_and_digit_language() -> None:
    for text in ("사랑", "café", "7", "さよなら"):
        assert phonemes.can_read(text, text)
    assert not phonemes.can_read("~ ♪ ~", "~ ♪ ~")
    assert phonemes.can_read("桜", "桜\nさよなら")
    assert not phonemes.can_read("我愛你", "我愛你\nlove")  # Chinese
    lines = [["사랑해", "2"], ["love", "2"], ["2", "3"]]
    assert phonemes.digit_languages(lines) == ["ko", "en", "ko"]
    assert phonemes.digit_languages(lines[1:]) == ["en", "en"]
    assert phonemes.digit_languages([["24時"], ["夜に"], ["7"]]) == ["ja", "ja", "ja"]


@pytest.mark.parametrize(
    ("reading", "expected"),
    [
        ("キョウ", "kjoo"),
        ("トウキョウ", "tookjoo"),
        ("キレイ", "kiɾee"),
        ("ズット", "zuʔto"),
        ("シャシン", "ʃaʃiɴ"),
        ("ジュウ", "dʒuu"),
        ("ファンタジー", "faɴtadʒii"),
        ("ウィンター", "wiɴtaa"),
        ("ティー", "tii"),
        ("ネェ", "nee"),
        ("ヴァイオリン", "vaioɾiɴ"),
    ],
)
def test_kana_become_phones(reading: str, expected: str) -> None:
    assert japanese.kana_phones(reading) == expected


def test_japanese_numbers() -> None:
    numbers = {"24": "nidʒuujoɴ", "300": "saɴbjaku", "1810": "seɴhaʔpjakudʒuu"}
    assert {n: japanese.number_phones(n) for n in numbers} == numbers
    assert japanese.number_phones("007") == "zeɾozeɾonana"


# Words as Sudachi returns them: text, reading, part of speech, and verb form.
_SUDACHI = [
    ("私", "ワタクシ", "代名詞", "*", "*"),
    ("は", "ハ", "助詞", "係助詞", "*"),
    ("何", "ナン", "代名詞", "*", "*"),
    ("を", "ヲ", "助詞", "格助詞", "*"),
    ("思う", "オモウ", "動詞", "一般", "連体形-一般"),
    ("行こう", "イコウ", "動詞", "一般", "意志推量形"),
    ("溶け", "トケ", "動詞", "一般", "連用形-一般"),
    ("て", "テ", "助詞", "接続助詞", "*"),
    ("2人", "フタリ", "名詞", "普通名詞", "*"),
    ("24", "ニヨン", "名詞", "数詞", "*"),
    ("100万", "イチレイレイマン", "名詞", "数詞", "*"),
    ("時", "ジ", "名詞", "助数詞", "*"),
    ("き", "キ", "動詞", "一般", "連用形-一般"),
    ("ゃりー", "ャリー", "名詞", "*", "*"),
    ("愛", "アイ", "名詞", "*", "*"),
]


class _Tokenizer:
    def tokenize(self, text: str) -> list[types.SimpleNamespace]:
        tokens = []
        while text:
            word = next(word for word in _SUDACHI if text.startswith(word[0]))
            surface, reading, kind, detail, form = word
            tokens.append(
                types.SimpleNamespace(
                    surface=lambda s=surface: s,
                    reading_form=lambda r=reading: r,
                    part_of_speech=lambda p=(kind, detail, "*", "*", "*", form): p,
                )
            )
            text = text[len(surface) :]
        return tokens


@pytest.fixture
def reader() -> japanese.JapaneseReader:
    reader = japanese.JapaneseReader(Path("missing.dic"))
    reader._tokenizer = _Tokenizer()
    return reader


@pytest.mark.parametrize(
    ("words", "phones"),
    [
        # Particles are pronounced differently, and some words have a sung reading.
        (("私", "は", "何", "を", "思う"), ["wataʃi", "wa", "nani", "o", "omou"]),
        # Endings belong to the word before them; "ou" is long in "let's go".
        (("溶けて", "行こう"), ["tokete", "ikoo"]),
        # A syllable is never torn apart.
        (("きゃりー", "は"), ["kjaɾii", "wa"]),
        # Spaces, brackets, full-width digits, and other scripts.
        (("  私　", "「愛」 ", "２４", "時"), ["wataʃi", "ai", "nidʒuujoɴ", "dʒi"]),
        (("100万", "2人", "愛"), ["hjakumaɴ", "futaɾi", "ai"]),
        (("愛", "(love) ", "you", "私"), ["ai", None, None, "wataʃi"]),
        (("♪ ", "愛", "사랑"), [None, "ai", None]),
    ],
)
def test_japanese_lines_are_split_and_read(
    reader: japanese.JapaneseReader, words: tuple[str, ...], phones: list[str | None]
) -> None:
    assert reader.split("".join(words)) == words
    assert reader.phones(words) == phones


def _vocalrc_model(
    folder: Path, labels: list[str], dictionary: str = ""
) -> vocalrc_model.VocaLrcModel:
    (folder / "joint.json").write_text(json.dumps({"chars": labels}), "utf-8")
    (folder / "cmudict.dict").write_text(dictionary, "utf-8")
    names = [file.name for file in VocaLrcEngine.files]
    return vocalrc_model.VocaLrcModel({name: folder / name for name in names})


def test_model_reads_each_part_of_mixed_lyrics(
    tmp_path: Path, reader: japanese.JapaneseReader
) -> None:
    labels = sorted(set("aiueoəɴkstnhmjɾwgzdbplvð"))
    model = _vocalrc_model(tmp_path, labels, "love L AH1 V\ntwo T UW1\n")
    model._japanese = reader

    def read(lines: list[str]) -> list[list[str]]:
        tokens = model.tokens(model.split(lines))
        return [["".join(labels[i - 1] for i in word) for word in line] for line in tokens]

    assert read(["私はlove", "愛", "사랑 2"]) == [["watai", "wa", "ləv"], ["ai"], ["saɾa", "i"]]
    # Without kana, the characters are Chinese, and words are split at spaces only.
    assert read(["愛 love", "2"]) == [["", "ləv"], ["tu"]]


def test_only_vowels_follow_short_consonants_at_once(tmp_path: Path) -> None:
    model = _vocalrc_model(tmp_path, list("kans"))
    k, a, n, s = range(1, 5)
    assert all(model.can_pause(*pair) for pair in [(a, k), (a, n), (n, a), (s, k)])
    assert not any(model.can_pause(*pair) for pair in [(k, a), (s, a)])


def test_blank_lines_have_no_words(reader: japanese.JapaneseReader) -> None:
    assert reader.split("") == reader.split("  ") == ()


# ----------------------------------------------------------------------
# CTC alignment
# ----------------------------------------------------------------------
def _align(model: LetterModel, *lines: LineRequest) -> list:
    task = AlignmentTask()
    return model.align(model.score(None, task), lines, task)


def test_words_get_the_time_at_which_they_are_sung() -> None:
    song = [(1.0, "hello"), (1.5, "world"), (2.0, "????"), (3.0, "bye")]
    first, second = _align(
        LetterModel(song, seconds=5),
        LineRequest(("Hello ", "- ", "world")),
        LineRequest(("bye",)),
    )
    hello, dash, world = first.spans
    assert hello == pytest.approx((1.0, 1.28))
    assert dash is None  # nothing to pronounce
    assert world == pytest.approx((1.5, 1.78))
    assert second.spans[0] == pytest.approx((3.0, 3.16))
    assert first.confidence == pytest.approx(-0.05, abs=1e-3)


def test_expected_window_picks_the_repetition_but_cannot_overrule_the_audio() -> None:
    model = LetterModel([(1.0, "love"), (5.0, "love")], seconds=40)
    for expected in (1.0, 5.0):
        window = (expected - 0.5, expected + 2)
        [line] = _align(model, LineRequest(("love",), window))
        assert line.spans[0][0] == pytest.approx(expected)

    model = LetterModel([(1.0, "love")], seconds=40)
    [line] = _align(model, LineRequest(("love",), (30.0, 32.0)))
    assert line.spans[0][0] == pytest.approx(1.0, abs=0.03)


def test_lines_that_are_not_sung_do_not_displace_the_others() -> None:
    sung = [(1.0, "hello"), (1.5, "world"), (2.0, "love"), (2.5, "you")]
    first, *unsung, second, last = _align(
        LetterModel(sung, seconds=5),
        LineRequest(("hello ", "world")),
        LineRequest(("credits ", "- ", "xyz")),
        LineRequest(("zzz",)),
        LineRequest(("love ", "you")),
        LineRequest(("bye",)),
    )
    assert [span[0] for span in first.spans] == pytest.approx([1.0, 1.5])
    assert [span[0] for span in second.spans] == pytest.approx([2.0, 2.5])
    assert [line.spans for line in unsung] == [(None, None, None), (None,)]
    assert last.spans == (None,)
    assert {line.confidence for line in (*unsung, last)} == {-np.inf}


def test_words_of_a_line_stay_together() -> None:
    # The model hears "oh" in the intro only, half a minute before the line is sung.
    model = LetterModel([(1.0, "oh"), (31.0, "you")])
    [line] = _align(model, LineRequest(("oh ", "you")))
    assert [span[0] for span in line.spans] == pytest.approx([31.0, 31.0], abs=0.1)


def test_a_singer_may_pause_for_seconds_after_a_word() -> None:
    model = LetterModel([(1.0, "oh"), (8.5, "you")], faint=[(8.3, "oh")])
    [line] = _align(model, LineRequest(("oh ", "you")))
    assert [span[0] for span in line.spans] == pytest.approx([1.0, 8.5])


def test_a_consonant_is_not_torn_from_its_vowel() -> None:
    class SyllableModel(LetterModel):
        def can_pause(self, before: int, after: int) -> bool:
            return after != self.tokens([["a"]])[0][0][0]

    song = [(3.0, "k"), (5.0, "atie")]
    for model, start in ((LetterModel, 3.0), (SyllableModel, 4.94)):
        [line] = _align(model(song, faint=[(4.94, "k")]), LineRequest(("katie",)))
        assert line.spans[0][0] == pytest.approx(start, abs=0.03)


def test_identical_lines_share_a_rhythm_unless_they_are_sung_differently() -> None:
    words = ("oh ", "you ", "love")
    expected = [[4.5, 5, 6], [11, 14, 15], [21, 24, 25], [31, 34, 35]]
    song = [pair for starts in expected for pair in zip(starts, ("oh", "you", "love"))]
    # In the last line, "oh" is hard to hear and seems to be closer to "you".
    song.remove((31, "oh"))
    model = LetterModel(song, faint=[(31.0, "oh"), (33.8, "oh")])

    [alone] = _align(model, LineRequest(words, (31.0, 36.0)))
    assert alone.spans[0][0] == pytest.approx(33.8, abs=0.03)
    for line, starts in zip(_align(model, *[LineRequest(words)] * 4), expected):
        assert [span[0] for span in line.spans] == pytest.approx(starts, abs=0.03)


def test_audio_wins_over_the_rhythm_of_an_identical_line() -> None:
    song = [(1.0, "oh"), (4.0, "you"), (14.0, "you")]
    model = LetterModel(song, faint=[(13.5, "oh")])
    first, second = _align(model, *[LineRequest(("oh ", "you"))] * 2)
    assert first.spans[0][0] == pytest.approx(1.0)
    assert second.spans[0][0] == pytest.approx(13.5, abs=0.03)


def test_alignment_reports_impossible_lyrics_and_stops_when_cancelled() -> None:
    model = LetterModel(seconds=1)
    with pytest.raises(AlignmentError) as caught:
        _align(model, LineRequest(("a" * 30,)))
    assert caught.value.key == "word_sync.error.too_short"

    model = LetterModel(seconds=60)
    task = AlignmentTask()
    scores = model.score(None, task)
    task.cancel()
    with pytest.raises(AlignmentCancelled):
        model.align(scores, [LineRequest(("love",))], task)


# ----------------------------------------------------------------------
# VocaLRC model
# ----------------------------------------------------------------------
def test_log_mel_shows_a_tone_in_its_band() -> None:
    time = np.arange(3 * 16_000) / 16_000
    mel = vocalrc_model.log_mel(np.sin(2 * np.pi * 1000 * time).astype(np.float32))
    assert mel.shape == (128, 3000) and mel.dtype == np.float32
    band = mel[:, 100].argmax()
    # Mels are linear up to 1 kHz, which is mel 15 of about 45 at 8 kHz.
    assert band == pytest.approx(15 / 45.2 * 129, abs=1.5)
    assert mel[band, 100] - mel[band, 2000] > 1  # the rest is padded silence


def test_gelu_and_log_softmax_match_their_definitions() -> None:
    x = np.linspace(-6, 6, 101)
    exact = [0.5 * v * (1 + math.erf(v / math.sqrt(2))) for v in x]
    assert np.allclose(vocalrc_model._gelu(x), exact, atol=1e-6)
    probabilities = np.exp(vocalrc_model.log_softmax(np.array([[1000.0, 1000.0, -5.0]])))
    assert np.allclose(probabilities, [[0.5, 0.5, 0.0]])


@pytest.fixture
def fake_torch(monkeypatch: pytest.MonkeyPatch) -> types.ModuleType:
    """Provide the names that PyTorch checkpoints refer to while writing one."""
    torch = types.ModuleType("torch")
    torch.FloatStorage = type("FloatStorage", (), {"__module__": "torch"})
    utils = types.ModuleType("torch._utils")

    def _rebuild_tensor_v2(*_args: object) -> None: ...

    _rebuild_tensor_v2.__module__ = "torch._utils"
    _rebuild_tensor_v2.__qualname__ = "_rebuild_tensor_v2"
    utils._rebuild_tensor_v2 = _rebuild_tensor_v2
    monkeypatch.setitem(sys.modules, "torch", torch)
    monkeypatch.setitem(sys.modules, "torch._utils", utils)
    return torch


def _write_checkpoint(path: Path, torch: types.ModuleType, stride: tuple) -> None:
    class Storage:
        pass

    class Tensor:
        def __reduce__(self) -> tuple:
            rebuild = sys.modules["torch._utils"]._rebuild_tensor_v2
            return rebuild, (Storage(), 1, (2, 2), stride, False, None)

    class Pickler(pickle.Pickler):
        def persistent_id(self, obj: object) -> tuple | None:
            if isinstance(obj, Storage):
                return ("storage", torch.FloatStorage, "0", "cpu", 5)
            return None

    with zipfile.ZipFile(path, "w") as archive:
        with archive.open("model/data.pkl", "w") as stream:
            Pickler(stream, protocol=2).dump({"weight": Tensor()})
        archive.writestr("model/data/0", np.arange(5, dtype="<f4").tobytes())


def test_checkpoint_tensors_are_read_without_pytorch(
    tmp_path: Path, fake_torch: types.ModuleType
) -> None:
    path = tmp_path / "weights.pt"
    _write_checkpoint(path, fake_torch, stride=(2, 1))
    tensors = vocalrc_model.load_tensors(path)
    assert tensors["weight"].tolist() == [[1.0, 2.0], [3.0, 4.0]]

    _write_checkpoint(path, fake_torch, stride=(1, 2))
    with pytest.raises(pickle.UnpicklingError, match="contiguous"):
        vocalrc_model.load_tensors(path)


def test_checkpoint_cannot_run_code(tmp_path: Path) -> None:
    class Exploit:
        def __reduce__(self) -> tuple:
            return eval, ("1/0",)

    path = tmp_path / "weights.pt"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("model/data.pkl", pickle.dumps({"weight": Exploit()}))
    with pytest.raises(pickle.UnpicklingError, match="eval"):
        vocalrc_model.load_tensors(path)


def test_openvino_runs_on_this_computer_without_reporting_usage(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("OPENVINO_TELEMETRY_OPTOUT", raising=False)
    openvino_runtime.check_runtime()
    assert os.environ["OPENVINO_TELEMETRY_OPTOUT"] == "1"
