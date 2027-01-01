"""Unit tests for giving lyrics line or word timestamps that follow the audio."""

from __future__ import annotations

from dataclasses import replace
import json
import os
from pathlib import Path
import re
import subprocess
import sys

import numpy as np
import pytest

import lrcman.services.alignment as alignment_package
from lrcman.core.models import LyricsDocument, LyricsLine, LyricsWord, SyncLevel
from lrcman.core.paths import get_resource_path
from lrcman.services.alignment.base import (
    AlignmentCancelled,
    AlignmentError,
    AlignmentTask,
)
from lrcman.services.alignment.registry import (
    AlignmentEngineRegistry,
    create_default_engine_registry,
)
from lrcman.services.alignment.word_sync import WordSyncResult, WordSyncService
from lrcman.services.lyrics_editor import rebuild_document
from tests.alignment_fakes import LetterEngine, LetterModel, Song


def _document(*lines: tuple[int | None, str]) -> LyricsDocument:
    document = rebuild_document(
        [LyricsLine(text=text, start_ms=start) for start, text in lines]
    )
    return replace(document, source_provider="lrclib")


def _sync(
    song_file: Path,
    song: Song,
    document: LyricsDocument,
    rows: list[int] | None = None,
    level: SyncLevel = SyncLevel.WORD,
) -> WordSyncResult:
    engine = LetterEngine(LetterModel(song))
    service = WordSyncService(AlignmentEngineRegistry([engine]))
    if rows is None:
        rows = service.alignable_rows(engine, document)
    return service.sync(engine, document, song_file, rows, AlignmentTask(), level)


def _starts(result: WordSyncResult) -> list[list[int]]:
    return [[word.start_ms for word in line.words] for line in result.document.lines]


def test_lines_get_words_that_follow_the_audio(song_file: Path) -> None:
    song = [(2.0, "hello"), (2.5, "my"), (3.2, "friend"), (6.0, "goodbye")]
    document = _document((1900, "  Hello my -  friend!"), (5900, "Goodbye ♪"))
    result = _sync(song_file, song, document)

    first, second = result.document.lines
    assert result.document.sync_level is SyncLevel.WORD
    assert result.document.source_provider == "lrclib"
    assert _starts(result) == [[2000, 2500, 3200], [6000]]
    # The words spell the line exactly, including what cannot be pronounced.
    assert [word.text for word in first.words] == ["  Hello ", "my -  ", "friend!"]
    assert [word.text for word in second.words] == ["Goodbye ♪"]
    assert (first.text, first.start_ms) == (document.lines[0].text, 2000)
    assert first.end_ms == first.words[-1].end_ms
    for word, following in zip(first.words, first.words[1:]):
        assert word.start_ms < word.end_ms <= following.start_ms
    assert result.synced_rows == (0, 1)
    assert result.review_rows == result.unsynced_rows == ()


def test_only_requested_lines_change(song_file: Path) -> None:
    song = [(2.0, "one"), (4.0, "two"), (6.0, "three")]
    document = _document((2000, "one"), (4000, "two"), (6000, "three"))
    result = _sync(song_file, song, document, rows=[1])
    assert _starts(result) == [[], [4000], []]
    assert result.document.lines[0] is document.lines[0]
    assert result.document.lines[2] is document.lines[2]


@pytest.mark.parametrize("shifts", [(3000, 3000), (-2500, -2500), (0, 7000)])
def test_lyrics_of_another_release_are_shifted_into_place(
    song_file: Path, shifts: tuple[int, int]
) -> None:
    # A chorus repeats, so that wrong line times could select the wrong one.
    verses = ["chorus", "alpha", "bravo", "charlie", "delta", "echo"]
    song = [(5.0 + 4 * i, word) for i, word in enumerate(verses * 2)]
    document = _document(
        *(
            (round(time * 1000) + shifts[i >= len(verses)], word)
            for i, (time, word) in enumerate(song)
        )
    )
    result = _sync(song_file, song, document)
    assert _starts(result) == [[round(time * 1000)] for time, _ in song]


def test_unsung_lines_stay_and_doubtful_lines_are_reported(song_file: Path) -> None:
    song = [(3.0, "hello"), (6.0, "abcdefgxyz"), (9.0, "goodbye")]
    document = _document(
        (0, "lyrics by somebody"),
        (500, "[Chorus]"),
        (3000, "hello"),
        (6000, "abcdefgqqq"),  # the last three letters are sung differently
        (9000, "goodbye"),
    )
    result = _sync(song_file, song, document)
    assert result.synced_rows == (2, 3, 4)
    assert result.review_rows == (3,)
    assert result.unsynced_rows == (0,)
    assert result.document.lines[:2] == document.lines[:2]
    assert _starts(result)[2:] == [[3000], [6000], [9000]]


def test_plain_lyrics_get_line_times(song_file: Path) -> None:
    song = [(8.0, "hello"), (8.5, "world"), (20.0, "abcdefgxyz")]
    document = _document(
        (None, "zzz qqq"),
        (None, "xyxyxy"),
        (None, "[Chorus]"),
        (None, "Hello world"),
        (None, ""),
        (None, "zzz qqq"),
        (None, "xyxyxy"),
        (None, "abcdefgqqq"),  # the last three letters are sung differently
        (None, "zzz qqq"),
        (None, "xyxyxy"),
    )
    assert document.sync_level is SyncLevel.PLAIN
    result = _sync(song_file, song, document, level=SyncLevel.LINE)

    assert result.document.sync_level is result.level is SyncLevel.LINE
    assert [line.text for line in result.document.lines] == [
        line.text for line in document.lines
    ]
    assert not any(line.words for line in result.document.lines)
    hello, last = result.document.lines[3], result.document.lines[7]
    assert 8780 < hello.end_ms < 9000 and 20_580 < last.end_ms < 20_800
    # Lines that are not in the song share the time between the lines around them.
    # Labels and blank lines do not need one.
    assert [line.start_ms for line in result.document.lines] == [
        *(0, 4000, None, 8000, None),
        *(hello.end_ms, (hello.end_ms + 20_000) // 2, 20_000),
        *(last.end_ms, last.end_ms + 3000),
    ]
    assert result.synced_rows == (3, 7)
    assert result.review_rows == (7,)
    assert result.guessed_rows == (0, 1, 5, 6, 8, 9)
    assert result.unsynced_rows == ()


def test_guessed_times_respect_lines_that_stay_unchanged(song_file: Path) -> None:
    song = [(8.0, "hello"), (20.0, "goodbye")]
    document = _document((None, "hello"), (None, "zzz qqq"), (None, "goodbye"))
    result = _sync(song_file, song, document, rows=[1, 2], level=SyncLevel.LINE)
    hello, guessed, goodbye = result.document.lines
    assert hello is document.lines[0]
    assert 8280 < guessed.start_ms < 8500  # right after the line before it
    assert goodbye.start_ms == 20_000
    assert (result.synced_rows, result.guessed_rows) == ((2,), (1,))

    document = _document((2000, "zzz qqq"), (None, "xyxyxy"), (None, "hello"))
    result = _sync(song_file, song, document, level=SyncLevel.LINE)
    assert [line.start_ms for line in result.document.lines] == [2000, 5000, 8000]
    assert (result.guessed_rows, result.unsynced_rows) == ((1,), (0,))


def test_plain_lyrics_get_word_times_in_one_step(song_file: Path) -> None:
    song = [(8.0, "hello"), (8.5, "world"), (20.0, "goodbye")]
    document = _document((None, "Hello world"), (None, "zzz qqq"), (None, "Goodbye"))
    result = _sync(song_file, song, document)
    assert result.document.sync_level is result.level is SyncLevel.WORD
    assert _starts(result) == [[8000, 8500], [], [20_000]]
    assert [line.start_ms for line in result.document.lines][::2] == [8000, 20_000]
    assert result.guessed_rows == (1,)


def test_line_times_are_corrected_without_losing_word_times(song_file: Path) -> None:
    words = (
        LyricsWord(start_ms=3000, text="hello ", end_ms=3400),
        LyricsWord(start_ms=3700, text="world", end_ms=4000),
    )
    document = rebuild_document(
        [
            LyricsLine(text="hello world", start_ms=3000, end_ms=4000, words=words),
            LyricsLine(text="goodbye", start_ms=6000, end_ms=7000),
            LyricsLine(text="again", start_ms=9000),
        ]
    )
    song = [(2.0, "hello"), (2.5, "world"), (5.0, "goodbye"), (8.0, "again")]
    result = _sync(song_file, song, document, rows=[0, 1], level=SyncLevel.LINE)
    hello, goodbye, again = result.document.lines
    assert [word.start_ms for word in hello.words] == [2000, 2700]
    assert (hello.start_ms, hello.end_ms) == (2000, 3000)
    assert goodbye.start_ms == 5000 and 5400 < goodbye.end_ms < 5700
    assert again is document.lines[2]


@pytest.mark.parametrize(("fitting", "accepted"), [(0, False), (1, False), (2, True)])
def test_lyrics_of_another_song_are_rejected(
    song_file: Path, fitting: int, accepted: bool
) -> None:
    # A few lines fit any song by chance, and others fit poorly.
    song = [(2.0 * i, "abcdxyz") for i in range(1, 13)]
    lyrics = ["abcdxyz"] * fitting + ["abcdqqq"] * (12 - fitting)
    document = _document(*((None, text) for text in lyrics))
    if accepted:
        result = _sync(song_file, song, document, level=SyncLevel.LINE)
        assert len(result.review_rows) == 12 - fitting
    else:
        with pytest.raises(AlignmentError) as caught:
            _sync(song_file, song, document, level=SyncLevel.LINE)
        assert caught.value.key == "word_sync.error.no_match"


def test_a_requested_line_must_be_in_the_song(song_file: Path) -> None:
    document = _document((3000, "hello"), (5000, "xyxyxy"))
    with pytest.raises(AlignmentError) as caught:
        _sync(song_file, [(3.0, "hello")], document, rows=[1])
    assert caught.value.key == "word_sync.error.no_match"


def test_lines_may_be_unsorted_or_lack_a_start_time(song_file: Path) -> None:
    song = [(2.0, "one"), (4.0, "two"), (6.0, "three")]
    document = _document((6000, "three"), (2000, "one"), (None, "two"))
    assert _starts(_sync(song_file, song, document)) == [[6000], [2000], [4000]]


def test_song_is_analyzed_again_only_after_it_changed(song_file: Path) -> None:
    model = LetterModel([(2.0, "one")])
    engine = LetterEngine(model)
    service = WordSyncService(AlignmentEngineRegistry([engine]))
    document = _document((2000, "one"))
    for _ in range(2):
        service.sync(engine, document, song_file, [0], AlignmentTask())
    assert model.score_calls == 1
    song_file.write_bytes(b"other audio")
    service.sync(engine, document, song_file, [0], AlignmentTask())
    assert model.score_calls == 2


def test_problems_before_the_analysis(song_file: Path) -> None:
    class BrokenEngine(LetterEngine):
        def check_runtime(self) -> None:
            raise ImportError("DLL load failed")

    service = WordSyncService(AlignmentEngineRegistry([LetterEngine()]))
    document = _document((0, "one"))
    with pytest.raises(AlignmentError, match="DLL load failed") as caught:
        service.sync(BrokenEngine(), document, song_file, [0], AlignmentTask())
    assert caught.value.key == "word_sync.error.runtime"

    with pytest.raises(AlignmentError) as caught:
        missing = song_file.with_name("missing.mp3")
        service.sync(LetterEngine(), document, missing, [0], AlignmentTask())
    assert caught.value.key == "word_sync.error.decode"

    task = AlignmentTask()
    task.cancel()
    with pytest.raises(AlignmentCancelled):
        service.sync(LetterEngine(), document, song_file, [0], task)


# ----------------------------------------------------------------------
# Audio
# ----------------------------------------------------------------------
def test_resampling_keeps_voice_and_removes_what_does_not_fit() -> None:
    from lrcman.services.alignment.audio import resample

    def tone(frequency: float, rate: int) -> np.ndarray:
        return np.sin(2 * np.pi * frequency * np.arange(2 * rate) / rate).astype(np.float32)

    for rate in (44_100, 48_000, 22_050, 8_000):
        result = resample(tone(1000, rate), rate, 16_000)
        assert len(result) == 32_000
        assert np.abs(result - tone(1000, 16_000))[200:-200].max() < 0.01
    assert np.abs(resample(tone(12_000, 44_100), 44_100, 16_000))[200:-200].max() < 0.01


def test_decoding_mixes_channels_and_keeps_time(qapp, tmp_path: Path) -> None:
    import wave

    from PySide6.QtMultimedia import QAudioDecoder

    from lrcman.services.alignment.audio import load_audio

    if not QAudioDecoder().isSupported():
        pytest.skip("This system cannot decode audio.")
    rate = 44_100
    samples = np.zeros((rate, 2), "<i2")
    samples[rate // 2 : rate // 2 + 4410, 0] = 16_384  # left channel, at 0.5 s
    path = tmp_path / "노래.wav"
    with wave.open(str(path), "wb") as out:
        out.setnchannels(2)
        out.setsampwidth(2)
        out.setframerate(rate)
        out.writeframes(samples.tobytes())

    decoded = load_audio(path, AlignmentTask())
    assert len(decoded) == pytest.approx(16_000, abs=2)
    assert decoded[8_100:9_500] == pytest.approx(0.25, abs=0.01)
    assert np.abs(decoded[:7_900]).max() < 0.01
    path.unlink()  # fails on Windows if the file is still open

    broken = tmp_path / "broken.mp3"
    broken.write_bytes(b"not audio" * 100)
    with pytest.raises(AlignmentError) as caught:
        load_audio(broken, AlignmentTask())
    assert caught.value.key == "word_sync.error.decode"


# ----------------------------------------------------------------------
# Engines
# ----------------------------------------------------------------------
def test_engines_can_be_exchanged() -> None:
    first, second = LetterEngine(), LetterEngine()
    second.engine_id = "other"
    registry = AlignmentEngineRegistry([first, second])
    assert registry.resolve("other") is second
    assert registry.resolve("no longer available") is first
    with pytest.raises(ValueError):
        registry.register(LetterEngine())
    assert create_default_engine_registry().resolve("").engine_id == "vocalrc"


def test_built_in_engines_are_pinned_and_translated() -> None:
    catalogs = [
        json.loads(get_resource_path("locales", f"{lang}.json").read_text("utf-8"))
        for lang in ("en", "ko")
    ]
    for engine in create_default_engine_registry().list_engines():
        assert all(engine.display_name_key in catalog for catalog in catalogs)
        assert engine.can_read("사랑", "사랑") and not engine.can_read("♪", "♪")
        for file in engine.files:
            # A branch name instead of a commit could change under our feet. PyPI
            # has the checksum in the path.
            pinned = r"/[0-9a-f]{40}/|^https://files\.pythonhosted\.org/"
            assert re.search(pinned, file.url) and file.url.startswith("https")
            assert re.fullmatch(r"[0-9a-f]{64}", file.sha256) and file.size > 0


def test_every_error_and_stage_has_a_message() -> None:
    sources = [*Path(alignment_package.__file__).parent.glob("*.py")]
    code = "".join(path.read_text(encoding="utf-8") for path in sources)
    keys = set(re.findall(r'"(word_sync\.error\.\w+)"', code))
    keys |= {f"word_sync.stage.{s}" for s in re.findall(r'\.report\(\s*"(\w+)"', code)}
    assert len(keys) > 10
    for lang in ("en", "ko"):
        catalog = json.loads(get_resource_path("locales", f"{lang}.json").read_text("utf-8"))
        assert keys <= catalog.keys()


def test_app_starts_without_loading_the_inference_libraries() -> None:
    code = (
        "import sys, lrcman.ui.main_window\n"
        "assert not {'numpy', 'openvino', 'sudachipy'} & sys.modules.keys()"
    )
    environment = {**os.environ, "PYTHONPATH": os.pathsep.join(sys.path)}
    subprocess.run([sys.executable, "-c", code], check=True, env=environment)
