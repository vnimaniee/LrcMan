"""Unit tests for turning line-synced lyrics into word-synced lyrics."""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import subprocess
import sys

import numpy as np
import pytest

import lrcman.services.alignment as alignment_package
from lrcman.core.models import LyricsDocument, LyricsLine, SyncLevel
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
from tests.alignment_fakes import LetterEngine, LetterModel, Song


def _document(*lines: tuple[int | None, str]) -> LyricsDocument:
    return LyricsDocument(
        sync_level=SyncLevel.LINE,
        lines=tuple(LyricsLine(text=text, start_ms=start) for start, text in lines),
        source_provider="lrclib",
    )


def _sync(
    song_file: Path, song: Song, document: LyricsDocument, rows: list[int] | None = None
) -> WordSyncResult:
    engine = LetterEngine(LetterModel(song))
    service = WordSyncService(AlignmentEngineRegistry([engine]))
    if rows is None:
        rows = service.alignable_rows(engine, document)
    return service.sync(engine, document, song_file, rows, AlignmentTask())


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


def test_lyrics_of_another_song_are_rejected(song_file: Path) -> None:
    with pytest.raises(AlignmentError) as caught:
        _sync(song_file, [(3.0, "hello")], _document((3000, "zzz qqq"), (5000, "xyxyxy")))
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
        assert engine.can_read("사랑") and not engine.can_read("♪")
        for file in engine.files:
            # A branch name instead of a commit could change under our feet.
            assert re.search(r"/[0-9a-f]{40}/", file.url) and file.url.startswith("https")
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
        "assert not {'numpy', 'openvino'} & sys.modules.keys()"
    )
    environment = {**os.environ, "PYTHONPATH": os.pathsep.join(sys.path)}
    subprocess.run([sys.executable, "-c", code], check=True, env=environment)
