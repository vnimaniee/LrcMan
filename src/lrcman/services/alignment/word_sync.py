"""Turns line-synced lyrics into word-synced lyrics with an alignment engine."""

from __future__ import annotations

from collections import OrderedDict
from collections.abc import Collection, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, replace
import logging
import math
from pathlib import Path
import re
import statistics
import threading
from typing import Any

from lrcman.core.models import LyricsDocument, LyricsLine, LyricsWord
from lrcman.services.alignment.base import (
    AlignmentEngine,
    AlignmentError,
    AlignmentModel,
    AlignmentTask,
    LineAlignment,
    LineRequest,
)
from lrcman.services.alignment.model_store import ModelStore
from lrcman.services.alignment.registry import (
    AlignmentEngineRegistry,
    create_default_engine_registry,
)
from lrcman.services.lyrics_editor import rebuild_document

logger = logging.getLogger(__name__)

# A word is held a little longer than the last sound the model detects.
_WORD_TAIL_S = 0.2
_MIN_WORD_S = 0.02
# Lyrics for another release are shifted, sometimes differently in each part of
# the song, so the shift is estimated from this many lines on either side.
_OFFSET_NEIGHBOURS = 4
_OFFSET_TOLERANCE_S = 0.3
_MAX_PASSES = 4
_CACHED_SONGS = 16


@dataclass(frozen=True)
class WordSyncResult:
    """Lyrics with new word timestamps, and how each requested line fared."""

    document: LyricsDocument
    synced_rows: tuple[int, ...]
    review_rows: tuple[int, ...]  # synced, but the words fit the audio poorly
    unsynced_rows: tuple[int, ...]  # unchanged, as they do not seem to be sung


class WordSyncService:
    """Aligns lyrics documents to audio, remembering the analysis of each song."""

    def __init__(
        self,
        engines: AlignmentEngineRegistry | None = None,
        store: ModelStore | None = None,
    ) -> None:
        self.engines = engines if engines is not None else create_default_engine_registry()
        self.store = store if store is not None else ModelStore()
        self._scores: OrderedDict[tuple, Any] = OrderedDict()
        self._lock = threading.Lock()

    def alignable_rows(
        self, engine: AlignmentEngine, document: LyricsDocument
    ) -> list[int]:
        """Return the rows whose words the engine can pronounce."""
        return [
            row
            for row, line in enumerate(document.lines)
            if _is_readable(engine, line.text)
        ]

    def sync(
        self,
        engine: AlignmentEngine,
        document: LyricsDocument,
        audio_path: Path,
        rows: Collection[int],
        task: AlignmentTask,
    ) -> WordSyncResult:
        """Give the lines in ``rows`` word timestamps that follow the audio.

        Missing model files are downloaded first. All lines take part in the
        alignment because they keep each other in place, but only the requested
        ones are changed.
        """
        with self._exclusive(task):
            try:
                engine.check_runtime()
            except Exception as exc:
                raise AlignmentError("word_sync.error.runtime", str(exc)) from exc
            self.store.install(engine, task)
            model = engine.load(self.store.paths(engine))
            scores = self._analyze(engine, model, audio_path, task)

        task.report("align")
        readable = set(self.alignable_rows(engine, document))
        order = _sung_order(document.lines)
        words = [
            _split_words(document.lines[row].text) if row in readable else ()
            for row in order
        ]
        starts = [document.lines[row].start_ms for row in order]
        alignments = _align(model, scores, words, starts, task)

        lines = list(document.lines)
        synced: list[int] = []
        review: list[int] = []
        following = math.inf
        for row, texts, alignment in reversed(list(zip(order, words, alignments))):
            timed = _timed_words(texts, alignment.spans, following)
            if not timed:
                continue
            following = timed[0].start_ms / 1000
            if row not in rows:
                continue
            lines[row] = replace(
                lines[row],
                start_ms=timed[0].start_ms,
                end_ms=timed[-1].end_ms,
                words=timed,
            )
            synced.append(row)
            if alignment.confidence < model.doubtful_below:
                review.append(row)
        logger.info(
            "Word sync of %s with %s: %d of %d lines, %d to review",
            audio_path,
            engine.engine_id,
            len(synced),
            len(rows),
            len(review),
        )
        if not synced:
            raise AlignmentError("word_sync.error.no_match")
        return WordSyncResult(
            document=rebuild_document(lines, base=document),
            synced_rows=tuple(sorted(synced)),
            review_rows=tuple(sorted(review)),
            unsynced_rows=tuple(sorted(set(rows) - set(synced))),
        )

    @contextmanager
    def _exclusive(self, task: AlignmentTask) -> Iterator[None]:
        """Wait for an earlier job, which was cancelled but may still be stopping."""
        while not self._lock.acquire(timeout=0.1):
            task.check()
        try:
            yield
        finally:
            self._lock.release()

    def _analyze(
        self,
        engine: AlignmentEngine,
        model: AlignmentModel,
        audio_path: Path,
        task: AlignmentTask,
    ) -> Any:
        """Return the engine's scores for the song, computing them only once."""
        from lrcman.services.alignment.audio import load_audio

        try:
            stat = audio_path.stat()
        except OSError as exc:
            raise AlignmentError("word_sync.error.decode", str(exc)) from exc
        key = (engine.engine_id, audio_path, stat.st_mtime_ns, stat.st_size)
        if key not in self._scores:
            self._scores[key] = model.score(load_audio(audio_path, task), task)
            while len(self._scores) > _CACHED_SONGS:
                self._scores.popitem(last=False)
        self._scores.move_to_end(key)
        return self._scores[key]


def _is_readable(engine: AlignmentEngine, text: str) -> bool:
    """Return True if the engine can read at least half of the line's words."""
    if re.fullmatch(r"\s*\[.*\]\s*", text):
        return False  # A section label such as [Chorus].
    words = [word for word in text.split() if any(ch.isalnum() for ch in word)]
    return bool(words) and 2 * sum(map(engine.can_read, words)) >= len(words)


def _split_words(text: str) -> tuple[str, ...]:
    """Split a line after its spaces; joining the parts restores the line."""
    return tuple(re.findall(r"\s*\S+\s*", text))


def _sung_order(lines: Sequence[LyricsLine]) -> list[int]:
    """Return the rows by start time; a line without one follows its predecessor."""
    latest = -1
    times = []
    for line in lines:
        latest = line.start_ms if line.start_ms is not None else latest
        times.append(latest)
    return sorted(range(len(lines)), key=times.__getitem__)


def _align(
    model: AlignmentModel,
    scores: Any,
    words: Sequence[tuple[str, ...]],
    starts_ms: Sequence[int | None],
    task: AlignmentTask,
) -> list[LineAlignment]:
    """Align all lines, correcting line times that are shifted against the audio.

    Lines that are not sung, such as credits, are left without any word times.
    """
    starts = [None if start is None else start / 1000 for start in starts_ms]
    offsets = [0.0] * len(starts)
    for _ in range(_MAX_PASSES):
        windows = _expected_windows(starts, offsets)
        alignments = model.align(scores, list(map(LineRequest, words, windows)), task)
        shifts = [
            None if start is None or sung is None else start - sung
            for start, sung in zip(starts, map(_first_start, alignments))
        ]
        previous, offsets = offsets, _smooth(shifts)
        if all(abs(a - b) < _OFFSET_TOLERANCE_S for a, b in zip(previous, offsets)):
            break
        logger.debug("Line times are shifted by up to %.1f s", max(map(abs, offsets)))

    sung = [
        texts if alignment.confidence >= model.unsung_below else ()
        for texts, alignment in zip(words, alignments)
    ]
    if sung != list(words):
        # Unsung lines took time away from their neighbours.
        alignments = model.align(scores, list(map(LineRequest, sung, windows)), task)
    return alignments


def _expected_windows(
    starts: Sequence[float | None], offsets: Sequence[float]
) -> list[tuple[float, float]]:
    """Return when each line should be sung: until the next line starts."""
    corrected = [None if s is None else s - o for s, o in zip(starts, offsets)]
    windows = []
    for index in range(len(corrected)):
        before = (time for time in reversed(corrected[: index + 1]) if time is not None)
        after = (time for time in corrected[index + 1 :] if time is not None)
        begin = next(before, -math.inf)
        windows.append((begin, max(begin, next(after, math.inf))))
    return windows


def _first_start(alignment: LineAlignment) -> float | None:
    return next((span[0] for span in alignment.spans if span is not None), None)


def _smooth(shifts: Sequence[float | None]) -> list[float]:
    """Return the median shift around each line, so that single errors do not count."""
    smoothed = []
    for index in range(len(shifts)):
        nearby = shifts[max(0, index - _OFFSET_NEIGHBOURS) : index + _OFFSET_NEIGHBOURS + 1]
        known = [shift for shift in nearby if shift is not None]
        smoothed.append(statistics.median(known) if known else 0.0)
    return smoothed


def _timed_words(
    texts: Sequence[str],
    spans: Sequence[tuple[float, float] | None],
    following: float,
) -> tuple[LyricsWord, ...]:
    """Build the words of a line, which end before the next word starts.

    Text that cannot be pronounced, such as a dash, is attached to the word before
    it, or to the first word when there is none.
    """
    grouped: list[str] = []
    timed: list[tuple[float, float]] = []
    lead = ""
    for text, span in zip(texts, spans):
        if span is not None:
            grouped.append(lead + text)
            timed.append(span)
            lead = ""
        elif grouped:
            grouped[-1] += text
        else:
            lead += text
    limits = [start for start, _ in timed[1:]] + [following]
    return tuple(
        LyricsWord(
            start_ms=round(start * 1000),
            text=text,
            end_ms=round(max(start + _MIN_WORD_S, min(end + _WORD_TAIL_S, limit)) * 1000),
        )
        for text, (start, end), limit in zip(grouped, timed, limits)
    )
