"""CTC forced alignment shared by engines that output per-frame label scores."""

from __future__ import annotations

from abc import abstractmethod
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, replace

import numpy as np

from lrcman.services.alignment.base import (
    AlignmentError,
    AlignmentModel,
    AlignmentTask,
    LineAlignment,
    LineRequest,
)

# Leaving a line's expected window by the margin is free. Beyond it each label
# loses log-probability with the distance, but only up to a limit: line times that
# contradict the audio (another version of the song) must not win over it.
WINDOW_MARGIN_S = 0.8
WINDOW_SLOPE = 8.0
WINDOW_MAX_LOSS = 1.5
# Log-probability lost per second of silence inside a line. Without it, a word that
# hardly fits anywhere may end up in the intro, far away from the rest of its line.
PAUSE_LOSS = 1.0
# Singers do stop for seconds between two words, mostly after the first one, so such
# a pause costs no more than this unless it is longer than the limit. The longest one
# in the songs used for testing takes about 6 seconds.
PAUSE_MAX_LOSS = 2.0
PAUSE_LIMIT_S = 8.0
# Lost per second between sounds that cannot be pulled apart, such as "k" and "a".
BREAK_LOSS = 5.0
# Identical lines are mostly sung alike: in 95% of the pairs in the songs used for
# testing, no word is off by more than the tolerance. A line with another rhythm
# adopts the common one unless the labels to move lose more than the limit on average.
# They may still deviate a little, but lose log-probability with the distance.
RHYTHM_TOLERANCE_S = 0.5
RHYTHM_MAX_LOSS = 2.5
RHYTHM_MARGIN_S = 0.1
RHYTHM_SLOPE = 4.0
# Audio on either side of a line that takes part when its rhythm changes.
_CONTEXT_S = 1.0

# Steps of the best path other than staying or moving on by one or two states.
_LINE_LEFT_OUT = 3
_LONG_PAUSE_BEGINS = 4
_LONG_PAUSE_ENDS = 5


class CtcModel(AlignmentModel):
    """Aligns lyrics to a frames x labels matrix of log-probabilities."""

    frame_s: float
    blank: int = 0
    # Log-probability granted to sound that is not in the lyrics. It is allowed
    # between lines only, so that ad-libs or missing lines do not drag words away.
    filler: float
    # Mean log-probability of its labels below which a line counts as not sung, such
    # as credits or a translation. It is left out instead of displacing other lines.
    unsung_below: float

    @abstractmethod
    def tokens(self, lines: Sequence[Sequence[str]]) -> list[list[list[int]]]:
        """Return the label ids of each word of each line, empty if unreadable."""

    def can_pause(self, before: int, after: int) -> bool:
        """Return False if no singer could pause between these two labels of a word."""
        return True

    def align(
        self, scores: np.ndarray, lines: Sequence[LineRequest], task: AlignmentTask
    ) -> list[LineAlignment]:
        tokens = self.tokens([line.words for line in lines])
        labels = self._flatten(tokens)
        if not len(labels.ids):
            return [_not_found(words) for words in tokens]
        windows = np.array([line.window or (-np.inf, np.inf) for line in lines])
        aligner = _Aligner(self, np.asarray(scores, np.float32), labels, windows, task)
        spans = aligner.match_rhythms(aligner.place_lines())
        fit = aligner.fit(spans)

        result = []
        end = 0
        for words in tokens:
            first = end
            times: list[tuple[float, float] | None] = []
            for ids in words:
                word = spans[end : end + len(ids)] * self.frame_s
                times.append((word[0, 0], word[-1, 1]) if ids else None)
                end += len(ids)
            if first == end or spans[first, 0] < 0:
                result.append(_not_found(words))
            else:
                result.append(LineAlignment(tuple(times), float(fit[first:end].mean())))
        return result

    def _flatten(self, lines: Sequence[Sequence[Sequence[int]]]) -> _Labels:
        """Chain the labels of all words of all lines."""
        labels: list[int] = []
        line_of_label: list[int] = []
        pause_loss: list[float] = []
        next_word: list[bool] = []
        gaps = {0}
        for index, words in enumerate(lines):
            first = len(labels)
            for ids in words:
                if not ids:
                    gaps.add(len(labels))
                for position, label in enumerate(ids):
                    inseparable = position and not self.can_pause(ids[position - 1], label)
                    pause_loss.append(BREAK_LOSS if inseparable else PAUSE_LOSS)
                    next_word.append(position == 0 and len(labels) > first)
                    labels.append(label)
            line_of_label.extend([index] * (len(labels) - first))
            gaps.add(len(labels))
        return _Labels(
            ids=np.array(labels, int),
            line=np.array(line_of_label, int),
            pause_loss=np.array(pause_loss, np.float32) * self.frame_s,
            next_word=np.array(next_word, bool),
            long_pause=np.array(next_word, bool),
            gap=np.isin(np.arange(len(labels) + 1), list(gaps)),
        )


@dataclass(frozen=True)
class _Labels:
    """The labels of some lines in a row, and what may happen before each of them."""

    ids: np.ndarray
    line: np.ndarray  # Index of the line that each label belongs to.
    pause_loss: np.ndarray  # Log-probability lost per frame of silence.
    # True for the label that begins a word, except for the first word of a line.
    next_word: np.ndarray
    long_pause: np.ndarray  # True where the loss caused by a pause is limited.
    gap: np.ndarray  # True where unknown sound may occur, including after the end.

    def of(self, line: slice) -> _Labels:
        """Return the labels of one line."""
        return _Labels(
            ids=self.ids[line],
            line=self.line[line],
            pause_loss=self.pause_loss[line],
            next_word=self.next_word[line],
            long_pause=self.long_pause[line],
            gap=self.gap[line.start : line.stop + 1],
        )


class _Aligner:
    """Places labels on one song.

    Spans are the first and one-past-last frame of each label, or -1 if the line
    does not seem to be sung.
    """

    def __init__(
        self,
        model: CtcModel,
        log_probs: np.ndarray,
        labels: _Labels,
        windows: np.ndarray,
        task: AlignmentTask,
    ) -> None:
        self._model = model
        self._log_probs = log_probs
        self._labels = labels
        self._task = task
        outside = self._seconds_outside(windows, 0, len(log_probs)) - WINDOW_MARGIN_S
        window_loss = np.minimum(WINDOW_SLOPE * np.maximum(0, outside), WINDOW_MAX_LOSS)
        self._window_loss = window_loss.astype(np.float32)  # frames x lines

    def _seconds_outside(self, windows: np.ndarray, first: int, end: int) -> np.ndarray:
        """Return how far each frame is outside each window, negative if inside."""
        time = (np.arange(first, end)[:, None] + 0.5) * self._model.frame_s
        return np.maximum(windows[:, 0] - time, time - windows[:, 1])

    def fit(self, spans: np.ndarray) -> np.ndarray:
        """Return the best log-probability of each label within its span."""
        return np.array(
            [
                self._log_probs[first:end, label].max(initial=-np.inf)
                for (first, end), label in zip(spans, self._labels.ids)
            ]
        )

    def place_lines(self) -> np.ndarray:
        """Return the best spans, with the full loss for pauses beyond the limit."""
        labels = self._labels
        while True:
            spans, _ = self._best_path(
                self._log_probs,
                labels,
                self._window_loss,
                labels.line,
                self._model.unsung_below,
            )
            silence = np.zeros(len(spans))
            silence[1:] = (spans[1:, 0] - spans[:-1, 1]) * self._model.frame_s
            too_long = labels.long_pause & (silence > PAUSE_LIMIT_S)
            if not too_long.any():
                return spans
            labels = replace(labels, long_pause=labels.long_pause & ~too_long)

    def match_rhythms(self, spans: np.ndarray) -> np.ndarray:
        """Return the spans after giving identical lines the same rhythm if possible.

        A word that is hard to hear in one line may be clear in its repetition. The
        others follow the line whose rhythm suits all of them best.
        """
        fit = self.fit(spans)
        for lines in _identical_lines(self._labels, spans):
            words = [0, *np.flatnonzero(self._labels.next_word[lines[0]])]
            starts = np.array([spans[line, 0][words] for line in lines])
            differences = np.ptp(starts[:, None] - starts, axis=2) * self._model.frame_s
            unlike = differences > RHYTHM_TOLERANCE_S
            lowest, best = np.inf, spans
            tried = np.zeros(len(lines), bool)
            for leader in np.argsort([-fit[line].mean() for line in lines], kind="stable"):
                if tried[leader]:
                    continue  # Much the same rhythm as that of a clearer line.
                tried |= ~unlike[leader]
                changed = spans.copy()
                loss = 0.0
                for index in np.flatnonzero(unlike[leader]):
                    self._task.check()
                    loss += self._follow(changed, lines[index], spans[lines[leader]], fit)
                if loss < lowest:
                    lowest, best = loss, changed
            spans = best
        return spans

    def _follow(
        self, spans: np.ndarray, line: slice, leader: np.ndarray, fit: np.ndarray
    ) -> float:
        """Give a line the rhythm of the leader's spans unless the audio contradicts it.

        Return the log-probability that this costs. It is limited, so that a line which
        is really sung differently does not decide about the others.
        """
        # The clear labels that are in the right place already tell where to begin.
        frame_s = self._model.frame_s
        shifts = spans[line, 0] - leader[:, 0]
        alike = np.abs(shifts[:, None] - shifts) * frame_s < RHYTHM_TOLERANCE_S / 2
        votes = alike @ np.exp(fit[line])
        expected = leader + shifts[votes.argmax()]
        limit = RHYTHM_MAX_LOSS * np.count_nonzero(~alike[votes.argmax()])

        # The line moves alone, between its neighbours.
        context = round(_CONTEXT_S / frame_s)
        following = spans[line.stop :, 0]
        first = max(
            spans[: line.start, 1].max(initial=0),
            min(spans[line.start, 0], expected[0, 0]) - context,
        )
        end = min(
            following[following >= 0].min(initial=len(self._log_probs)),
            max(spans[line.stop - 1, 1], expected[-1, 1]) + context,
        )
        labels = self._labels.of(line)
        outside = self._seconds_outside(expected * frame_s, first, end) - RHYTHM_MARGIN_S
        window_loss = self._window_loss[first:end, labels.line]  # frames x labels
        rhythm_loss = RHYTHM_SLOPE * np.maximum(0, outside)

        log_probs = self._log_probs[first:end]
        each = np.arange(len(labels.ids))
        _, own_score = self._best_path(log_probs, labels, window_loss, each, -np.inf)
        moved, score = self._best_path(
            log_probs, labels, window_loss + rhythm_loss, each, -np.inf
        )
        if own_score - score <= limit:
            spans[line] = moved + first
        return min(own_score - score, limit)

    def _best_path(
        self,
        log_probs: np.ndarray,
        labels: _Labels,
        loss: np.ndarray,
        column: np.ndarray,
        unsung: float,
    ) -> tuple[np.ndarray, float]:
        """Return the spans of the labels with the highest score, and that score.

        Each label loses what ``loss`` has in the row of the frame and in its ``column``.
        Leaving out a line adds ``unsung`` for each of its labels instead.

        States alternate blank, label, blank, label, ..., blank. They are followed by
        another blank state for each long pause, which is paid for when it begins.
        """
        frames = len(log_probs)
        blank = self._model.blank
        ids = labels.ids
        repeated = ids[1:] == ids[:-1]  # Equal neighbours need a blank in between.
        if frames < len(ids) + np.count_nonzero(repeated):
            raise AlignmentError("word_sync.error.too_short")

        regular = 2 * len(ids) + 1
        after_pause = 2 * np.flatnonzero(labels.long_pause) + 1
        state_label = np.full(regular + len(after_pause), blank)
        state_label[1:regular:2] = ids
        gaps = 2 * np.flatnonzero(labels.gap)
        skippable = 2 * np.flatnonzero(~repeated) + 3  # Enterable from two states before.
        borders = 2 * _borders(labels.line)  # Blank states around the lines.
        left_out = unsung * np.diff(borders) / 2
        state_loss = np.zeros(len(state_label), np.float32)
        state_loss[: regular - 1 : 2] = labels.pause_loss
        state_loss[borders] = 0

        def emission(frame: int) -> np.ndarray:
            values = log_probs[frame][state_label]
            values[gaps] = max(log_probs[frame, blank], self._model.filler)
            values -= state_loss
            values[1:regular:2] -= loss[frame][column]
            return values

        back = np.zeros((frames, len(state_label)), np.int8)
        score = np.full(len(state_label), -np.inf, np.float32)
        score[:2] = emission(0)[:2]
        for frame in range(1, frames):
            if frame % 500 == 0:
                self._task.check()
            best = score.copy()
            np.maximum(score[1:regular], score[: regular - 1], out=best[1:regular])
            back[frame, 1:regular] = score[: regular - 1] > score[1:regular]
            skipped = skippable[score[skippable - 2] > best[skippable]]
            best[skipped] = score[skipped - 2]
            back[frame, skipped] = 2

            without_line = score[borders[:-1]] + left_out
            better = without_line > best[borders[1:]]
            best[borders[1:][better]] = without_line[better]
            back[frame, borders[1:][better]] = _LINE_LEFT_OUT

            pausing = score[regular:]
            over = pausing > best[after_pause]
            best[after_pause[over]] = pausing[over]
            back[frame, after_pause[over]] = _LONG_PAUSE_ENDS
            begun = score[after_pause - 2] - PAUSE_MAX_LOSS
            np.maximum(pausing, begun, out=best[regular:])
            back[frame, regular:][begun > pausing] = _LONG_PAUSE_BEGINS
            score = best + emission(frame)

        state = regular - 1 if score[regular - 1] >= score[regular - 2] else regular - 2
        total = float(score[state])
        pauses = range(regular, len(state_label))
        origins = {
            _LINE_LEFT_OUT: dict(zip(borders[1:].tolist(), borders[:-1].tolist())),
            _LONG_PAUSE_BEGINS: dict(zip(pauses, (after_pause - 2).tolist())),
            _LONG_PAUSE_ENDS: dict(zip(after_pause.tolist(), pauses)),
        }
        path = np.empty(frames, int)
        for frame in range(frames - 1, -1, -1):
            path[frame] = state
            step = int(back[frame, state])
            state = origins[step][state] if step in origins else state - step

        on_label = np.flatnonzero((path < regular) & (path % 2 == 1))
        position = path[on_label] // 2
        spans = np.full((len(ids), 2), -1)
        # A label lasts several frames, and the last assignment wins.
        spans[position[::-1], 0] = on_label[::-1]
        spans[position, 1] = on_label + 1
        return spans, total


def _not_found(words: Sequence[object]) -> LineAlignment:
    return LineAlignment((None,) * len(words), -np.inf)


def _borders(line: np.ndarray) -> np.ndarray:
    """Return the position of the first label of each line, and the end."""
    return np.flatnonzero(np.diff(line, prepend=-1, append=-1))


def _identical_lines(labels: _Labels, spans: np.ndarray) -> list[list[slice]]:
    """Group the lines found in the song that consist of the same two or more words."""
    groups = defaultdict(list)
    borders = _borders(labels.line)
    for line in map(slice, borders[:-1], borders[1:]):
        next_word = labels.next_word[line]
        if spans[line.start, 0] >= 0 and next_word.any():
            groups[labels.ids[line].tobytes(), next_word.tobytes()].append(line)
    return [lines for lines in groups.values() if len(lines) > 1]
