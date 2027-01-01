"""Decoding of audio files to the mono samples that alignment engines expect."""

from __future__ import annotations

import logging
import math
from pathlib import Path

import numpy as np
from PySide6.QtCore import QEventLoop, QObject, QTimer, QUrl, Slot
from PySide6.QtMultimedia import QAudioBuffer, QAudioDecoder, QAudioFormat

from lrcman.services.alignment.base import SAMPLE_RATE, AlignmentError, AlignmentTask

logger = logging.getLogger(__name__)

_STALL_TIMEOUT_MS = 10_000
_CANCEL_POLL_MS = 100

# Qt sample format -> numpy type, offset, full scale
_SAMPLE_TYPES = {
    QAudioFormat.SampleFormat.UInt8: (np.uint8, 128.0, 128.0),
    QAudioFormat.SampleFormat.Int16: (np.int16, 0.0, 2.0**15),
    QAudioFormat.SampleFormat.Int32: (np.int32, 0.0, 2.0**31),
    QAudioFormat.SampleFormat.Float: (np.float32, 0.0, 1.0),
}


def load_audio(path: Path, task: AlignmentTask) -> np.ndarray:
    """Decode a file to mono float32 samples at SAMPLE_RATE.

    Sample 0 is time 0 of the media player, so aligned times match playback. Call
    this from a worker thread: it runs its own event loop until decoding ends.
    """
    task.report("decode")
    decoder = QAudioDecoder()
    loop = QEventLoop()
    # The decoder keeps the file's own format. Asking Qt to convert to 16 kHz
    # makes it hang forever on some MP3 files.
    reader = _Reader(decoder, loop, task)
    decoder.setSource(QUrl.fromLocalFile(str(path)))
    decoder.start()
    if not reader.done:  # Some errors are reported before start() returns.
        loop.exec()
    reader.drain()
    decoder.stop()
    decoder.setSource(QUrl())  # Release the file handle.
    task.check()
    if reader.error or not reader.parts:
        detail = reader.error or "no audio data"
        logger.warning("Decoding %s failed: %s", path, detail)
        raise AlignmentError("word_sync.error.decode", detail)
    samples = np.concatenate(reader.parts)
    return resample(samples, reader.rate, SAMPLE_RATE)


class _Reader(QObject):
    """Collects decoded buffers and ends the event loop when nothing more comes."""

    def __init__(
        self, decoder: QAudioDecoder, loop: QEventLoop, task: AlignmentTask
    ) -> None:
        super().__init__()
        self.parts: list[np.ndarray] = []
        self.rate = 0
        self.error = ""
        self.done = False
        self._decoder = decoder
        self._loop = loop
        self._task = task
        decoder.bufferReady.connect(self.drain)
        decoder.finished.connect(self._stop)
        decoder.error.connect(self._on_error)

        self._stall_timer = QTimer(self)
        self._stall_timer.setInterval(_STALL_TIMEOUT_MS)
        self._stall_timer.timeout.connect(self._on_stalled)
        self._stall_timer.start()
        self._cancel_timer = QTimer(self)
        self._cancel_timer.setInterval(_CANCEL_POLL_MS)
        self._cancel_timer.timeout.connect(self._on_cancel_poll)
        self._cancel_timer.start()

    @Slot()
    def drain(self) -> None:
        """Read every buffer that is ready."""
        self._stall_timer.start()
        while self._decoder.bufferAvailable():
            self._append(self._decoder.read())

    def _append(self, buffer: QAudioBuffer) -> None:
        audio_format = buffer.format()
        sample_type = _SAMPLE_TYPES.get(audio_format.sampleFormat())
        rate = audio_format.sampleRate()
        if sample_type is None or rate <= 0 or self.rate not in (0, rate):
            self._fail(f"unsupported audio format {audio_format}")
            return
        if not self.rate:
            self.rate = rate
            lead_in = max(0, buffer.startTime()) * rate // 1_000_000
            self.parts.append(np.zeros(lead_in, np.float32))
        dtype, offset, scale = sample_type
        samples = np.frombuffer(buffer.constData(), dtype).astype(np.float32)
        channels = audio_format.channelCount()
        self.parts.append((samples.reshape(-1, channels).mean(axis=1) - offset) / scale)

    @Slot(QAudioDecoder.Error)
    def _on_error(self, _error: QAudioDecoder.Error) -> None:
        self._fail(self._decoder.errorString() or "unknown decoder error")

    @Slot()
    def _on_stalled(self) -> None:
        self._fail("the decoder stopped responding")

    @Slot()
    def _on_cancel_poll(self) -> None:
        if self._task.cancelled:
            self._stop()

    def _fail(self, message: str) -> None:
        self.error = self.error or message
        self._stop()

    @Slot()
    def _stop(self) -> None:
        self.done = True
        self._loop.quit()


def resample(samples: np.ndarray, rate: int, new_rate: int) -> np.ndarray:
    """Change the sample rate with a windowed-sinc polyphase filter."""
    if rate == new_rate or not len(samples):
        return samples
    divisor = math.gcd(rate, new_rate)
    up, down = new_rate // divisor, rate // divisor
    cutoff = 0.95 * min(1.0, new_rate / rate)  # relative to the input's Nyquist
    half = math.ceil(24 / cutoff)
    length = len(samples) * up // down
    padded = np.pad(samples, (half, half + down))
    windows = np.lib.stride_tricks.sliding_window_view(padded, 2 * half + 1)
    result = np.empty(length, np.float32)
    # Output samples a multiple of `up` apart share the same filter.
    for phase in range(min(up, length)):
        position = phase * down / up
        first = int(position)
        distance = np.arange(-half, half + 1) - (position - first)
        taper = np.cos(np.pi * distance / (2 * half + 2)) ** 2
        kernel = (np.sinc(distance * cutoff) * cutoff * taper).astype(np.float32)
        count = len(range(phase, length, up))
        result[phase::up] = windows[first::down][:count] @ kernel
    return result
