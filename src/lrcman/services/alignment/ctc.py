"""CTC forced alignment shared by engines that output per-frame label scores."""

from __future__ import annotations

from abc import abstractmethod
from collections.abc import Iterable, Sequence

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
WINDOW_MAX_PENALTY = 1.5
# Log-probability lost per second of silence inside a line. Without it, a word that
# hardly fits anywhere may end up in the intro, far away from the rest of its line.
PAUSE_PENALTY = 1.0

# Marks the states that the best path enters by leaving out the line before them.
_LINE_LEFT_OUT = 3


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

    def align(
        self, scores: np.ndarray, lines: Sequence[LineRequest], task: AlignmentTask
    ) -> list[LineAlignment]:
        labels: list[int] = []
        line_of_label: list[int] = []
        ranges: list[list[tuple[int, int]]] = []
        gaps = {0}  # Label positions where unknown sound may occur.
        for index, words in enumerate(self.tokens([line.words for line in lines])):
            ranges.append([])
            for ids in words:
                ranges[-1].append((len(labels), len(labels) + len(ids)))
                if not ids:
                    gaps.add(len(labels))
                labels.extend(ids)
            line_of_label.extend([index] * (len(labels) - len(line_of_label)))
            gaps.add(len(labels))
        if not labels:
            return [_not_found(words) for words in ranges]

        log_probs = np.asarray(scores, np.float32)
        spans = viterbi(
            log_probs,
            labels,
            blank=self.blank,
            gaps=gaps,
            filler=self.filler,
            pause=-PAUSE_PENALTY * self.frame_s,
            unsung=self.unsung_below,
            line_of_label=line_of_label,
            line_penalty=self._window_penalty(len(log_probs), lines),
            task=task,
        )
        result = []
        for words in ranges:
            first, end = (words[0][0], words[-1][1]) if words else (0, 0)
            if first == end or spans[first, 0] < 0:
                result.append(_not_found(words))
                continue
            fit = [
                log_probs[a:b, label].max()
                for (a, b), label in zip(spans[first:end], labels[first:end])
            ]
            times = tuple(
                (spans[a, 0] * self.frame_s, spans[b - 1, 1] * self.frame_s)
                if b > a
                else None
                for a, b in words
            )
            result.append(LineAlignment(times, float(np.mean(fit))))
        return result

    def _window_penalty(
        self, frames: int, lines: Sequence[LineRequest]
    ) -> np.ndarray | None:
        """Return the frames x lines penalty for leaving the expected windows."""
        if all(line.window is None for line in lines):
            return None
        windows = np.array([line.window or (-np.inf, np.inf) for line in lines])
        time = (np.arange(frames)[:, None] + 0.5) * self.frame_s
        outside = np.maximum(windows[:, 0] - time, time - windows[:, 1])
        penalty = WINDOW_SLOPE * np.maximum(0, outside - WINDOW_MARGIN_S)
        return -np.minimum(penalty, WINDOW_MAX_PENALTY).astype(np.float32)


def _not_found(words: Sequence[object]) -> LineAlignment:
    return LineAlignment((None,) * len(words), -np.inf)


def viterbi(
    log_probs: np.ndarray,
    labels: Sequence[int],
    *,
    blank: int,
    gaps: Iterable[int],
    filler: float,
    pause: float,
    unsung: float,
    line_of_label: Sequence[int],
    line_penalty: np.ndarray | None,
    task: AlignmentTask,
) -> np.ndarray:
    """Return the first and one-past-last frame of each label on the best path.

    States alternate blank, label, blank, label, ..., blank. ``gaps`` lists label
    positions whose preceding blank state also accepts unknown sound. Silence inside
    a line costs ``pause`` per frame. Leaving out a line costs ``unsung`` per label,
    and its labels are returned as -1.
    """
    frames = len(log_probs)
    ids = np.asarray(labels)
    repeated = ids[1:] == ids[:-1]  # Equal neighbours need a blank in between.
    if frames < len(ids) + np.count_nonzero(repeated):
        raise AlignmentError("word_sync.error.too_short")

    state_label = np.full(2 * len(ids) + 1, blank)
    state_label[1::2] = ids
    gap_states = 2 * np.fromiter(gaps, int)
    skippable = 2 * np.nonzero(~repeated)[0] + 3  # Label states enterable from s-2.
    line_index = np.asarray(line_of_label)
    # Blank states before, between, and after the lines.
    borders = 2 * np.append(np.flatnonzero(np.diff(line_index, prepend=-1)), len(ids))
    pauses = np.setdiff1d(np.arange(0, len(state_label), 2), borders)
    unsung_line = unsung * np.diff(borders) / 2

    def emission(frame: int) -> np.ndarray:
        values = log_probs[frame][state_label]
        values[gap_states] = max(log_probs[frame, blank], filler)
        values[pauses] += pause
        if line_penalty is not None:
            values[1::2] += line_penalty[frame][line_index]
        return values

    back = np.zeros((frames, len(state_label)), np.int8)
    score = np.full(len(state_label), -np.inf, np.float32)
    score[:2] = emission(0)[:2]
    for frame in range(1, frames):
        if frame % 500 == 0:
            task.check()
        best = score.copy()
        np.maximum(score[1:], score[:-1], out=best[1:])
        back[frame, 1:] = score[:-1] > score[1:]
        skipped = skippable[score[skippable - 2] > best[skippable]]
        best[skipped] = score[skipped - 2]
        back[frame, skipped] = 2
        without_line = score[borders[:-1]] + unsung_line
        better = without_line > best[borders[1:]]
        best[borders[1:][better]] = without_line[better]
        back[frame, borders[1:][better]] = _LINE_LEFT_OUT
        score = best + emission(frame)

    state = len(score) - 1 if score[-1] >= score[-2] else len(score) - 2
    previous_border = dict(zip(borders[1:].tolist(), borders[:-1].tolist()))
    path = np.empty(frames, int)
    for frame in range(frames - 1, -1, -1):
        path[frame] = state
        step = int(back[frame, state])
        state = previous_border[state] if step == _LINE_LEFT_OUT else state - step

    on_label = np.flatnonzero(path % 2 == 1)
    position = path[on_label] // 2
    spans = np.full((len(ids), 2), -1)
    # A label lasts several frames, and the last assignment wins.
    spans[position[::-1], 0] = on_label[::-1]
    spans[position, 1] = on_label + 1
    return spans
