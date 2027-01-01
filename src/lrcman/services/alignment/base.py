"""Contracts implemented by every interchangeable word alignment engine.

This module must stay importable without numpy or the inference runtime, which
are loaded only when an alignment actually runs.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
import re
import threading
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    import numpy as np

# Engines receive mono float32 audio at this rate.
SAMPLE_RATE = 16_000


class AlignmentError(Exception):
    """Raised when alignment cannot continue; ``key`` is the translation to show."""

    def __init__(self, key: str, detail: str = "") -> None:
        super().__init__(f"{key}: {detail}" if detail else key)
        self.key = key
        self.detail = detail


class AlignmentCancelled(Exception):
    """Raised inside a running task after the user cancelled it."""


class AlignmentTask:
    """Progress and cancellation channel between a running job and its caller."""

    def __init__(
        self, on_progress: Callable[[str, int, int], None] | None = None
    ) -> None:
        self._on_progress = on_progress
        self._cancelled = threading.Event()

    def cancel(self) -> None:
        """Ask the running job to stop at its next check."""
        self._cancelled.set()

    @property
    def cancelled(self) -> bool:
        """Return True once cancellation was requested."""
        return self._cancelled.is_set()

    def check(self) -> None:
        """Raise AlignmentCancelled when cancellation was requested."""
        if self._cancelled.is_set():
            raise AlignmentCancelled

    def report(self, stage: str, done: int = 0, total: int = 0) -> None:
        """Report progress of a stage; a total of 0 means an unknown duration."""
        self.check()
        if self._on_progress is not None:
            self._on_progress(stage, done, total)


@dataclass(frozen=True)
class ModelFile:
    """One downloadable model file, pinned to an exact revision and checksum.

    If the file is published only inside a zip archive, ``url``, ``size``, and
    ``sha256`` describe the archive, and just ``archive_member`` is kept.
    """

    name: str
    url: str
    size: int
    sha256: str
    archive_member: str = ""
    unpacked_size: int = 0

    @property
    def stored_size(self) -> int:
        """Return the size in the model folder in bytes."""
        return self.unpacked_size if self.archive_member else self.size


@dataclass(frozen=True)
class LineRequest:
    """Words of one sung line and the loose time window it is expected in."""

    words: tuple[str, ...]
    window: tuple[float, float] | None = None  # seconds


@dataclass(frozen=True)
class LineAlignment:
    """Start and end of each word in seconds, and how well the line fits.

    Words the engine cannot pronounce have no span, nor have the words of a line
    that does not seem to be sung. The confidence is the mean log-probability of
    the line's sounds: 0 is perfect, lower is worse.
    """

    spans: tuple[tuple[float, float] | None, ...]
    confidence: float


class AlignmentModel(ABC):
    """A loaded engine: scores audio once, then aligns any lyrics against it."""

    # Line confidence, on the model's own scale, below which a line should be
    # checked by ear.
    doubtful_below: float

    def split(self, lines: Sequence[str]) -> list[tuple[str, ...]]:
        """Split each line into the words to time; joining them restores the line."""
        return [tuple(re.findall(r"\s*\S+\s*", line)) for line in lines]

    @abstractmethod
    def score(self, samples: np.ndarray, task: AlignmentTask) -> Any:
        """Run the acoustic model over 16 kHz mono samples.

        This is the slow part. The result is opaque to callers, which keep it so
        that edited lyrics can be aligned again without running the model.
        """

    @abstractmethod
    def align(
        self, scores: Any, lines: Sequence[LineRequest], task: AlignmentTask
    ) -> list[LineAlignment]:
        """Place every word of the lines, in order, on the scored audio."""


class AlignmentEngine(ABC):
    """One interchangeable alignment model and the files it needs.

    To add or replace a model, subclass this, register an instance in
    ``create_default_engine_registry`` and add its ``display_name_key``
    translation. Downloading, caching, the editor and the settings stay as is.
    """

    engine_id: str
    display_name_key: str
    info_url: str  # web page about the model and its license
    files: tuple[ModelFile, ...] = ()

    @property
    def download_size(self) -> int:
        """Return the total size of the model files in bytes."""
        return sum(file.size for file in self.files)

    @abstractmethod
    def can_read(self, text: str, lyrics: str) -> bool:
        """Return True if the engine knows how any part of the text is pronounced.

        ``lyrics`` is the whole song, which may tell the language of the text.

        Called before the model files are downloaded, so it must not need them.
        """

    @abstractmethod
    def check_runtime(self) -> None:
        """Raise an exception if the libraries the engine runs on do not work.

        Called before the download, and by the smoke test of the packaged app.
        """

    @abstractmethod
    def load(self, files: Mapping[str, Path]) -> AlignmentModel:
        """Create the model from its downloaded files, keyed by file name."""
