"""A miniature alignment engine for tests, without model files or audio decoding.

Songs are written as (seconds, word) pairs. Every letter is a label of its own and
lasts 60 ms: two frames of sound and one of silence. A "?" is a sound that no
lyrics contain. Faint words are unlikely to have been sung, but not impossible.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
from pathlib import Path
import string

import numpy as np

from lrcman.services.alignment.base import (
    AlignmentEngine,
    AlignmentModel,
    AlignmentTask,
    ModelFile,
)
from lrcman.services.alignment.ctc import CtcModel

Song = Sequence[tuple[float, str]]

_LABELS = {letter: i for i, letter in enumerate(string.ascii_lowercase + "?", start=1)}
_LETTER_FRAMES = 3


class LetterModel(CtcModel):
    """Scores a made-up song instead of real audio."""

    frame_s = 0.02
    blank = 0
    filler = -1.0
    doubtful_below = -2.0
    unsung_below = -4.0

    def __init__(
        self, song: Song = (), seconds: float = 60.0, faint: Song = ()
    ) -> None:
        self.song = song
        self.faint = faint
        self.seconds = seconds
        self.score_calls = 0

    def tokens(self, lines: Sequence[Sequence[str]]) -> list[list[list[int]]]:
        return [
            [[_LABELS[ch] for ch in word.lower() if ch in _LABELS] for word in words]
            for words in lines
        ]

    def score(self, samples: object, task: AlignmentTask) -> np.ndarray:
        task.report("score", 0, 1)
        self.score_calls += 1
        sounds = np.zeros(round(self.seconds / self.frame_s), int)
        for frames, label in self._letters(self.song):
            sounds[frames] = label
        scores = np.full((len(sounds), len(_LABELS) + 1), -8.0, np.float32)
        for frames, label in self._letters(self.faint):
            scores[frames, label] = -1.5
        scores[np.arange(len(sounds)), sounds] = -0.05
        return scores

    def _letters(self, song: Song) -> Iterator[tuple[slice, int]]:
        for start, word in song:
            first = round(start / self.frame_s)
            for at, letter in enumerate(word):
                begin = first + at * _LETTER_FRAMES
                yield slice(begin, begin + _LETTER_FRAMES - 1), _LABELS[letter]


class LetterEngine(AlignmentEngine):
    """Engine around LetterModel that is ready without a download."""

    engine_id = "letters"
    display_name_key = "word_sync.engine.vocalrc"
    info_url = "https://example.com/letters"
    files: tuple[ModelFile, ...] = ()

    def __init__(self, model: AlignmentModel | None = None) -> None:
        self.model = model if model is not None else LetterModel()

    def can_read(self, text: str, lyrics: str) -> bool:
        return any(ch in _LABELS for ch in text.lower())

    def check_runtime(self) -> None:
        pass

    def load(self, files: Mapping[str, Path]) -> AlignmentModel:
        return self.model
