"""VocaLRC align v1: a phone CTC head on inner layers of the Whisper encoder.

The encoder runs on OpenVINO and the small head in plain numpy, so PyTorch is not
needed. The head's structure follows VocaLRC (https://github.com/Backas03/VocaLRC),
Copyright (c) 2026 Backas03, MIT License; see THIRD_PARTY_NOTICES.md.
"""

from __future__ import annotations

import collections
from collections.abc import Mapping, Sequence
from functools import lru_cache
import io
import json
import math
from pathlib import Path
import pickle
from typing import Any
import zipfile

import numpy as np

from lrcman.services.alignment import phonemes
from lrcman.services.alignment.base import SAMPLE_RATE, AlignmentTask
from lrcman.services.alignment.ctc import CtcModel
from lrcman.services.alignment.japanese import JapaneseReader, has_kana
from lrcman.services.alignment.openvino_runtime import create_core
from lrcman.services.alignment.vocalrc import (
    DICTIONARY,
    JAPANESE_DICTIONARY,
    ENCODER_GRAPH,
    ENCODER_WEIGHTS,
    HEAD_CONFIG,
    HEAD_WEIGHTS,
)

_WINDOW = 30 * SAMPLE_RATE  # Whisper always sees 30 seconds.
_FRAME = 320  # samples per encoder frame (20 ms)
_HOP = 160
_FFT = 400
_MELS = 128
# Encoder layers mixed by the head; the last one is the regular encoder output.
_INNER_LAYERS = (8, 12, 16, 20, 24, 28)
_HEADS = 8
_VOWELS = frozenset("aeiouæəɚɯʌ")
# Sounds that a singer can hold: vowels, nasals, liquids, and glides.
_HELD = _VOWELS | frozenset("mnŋɴlɹɾjw")


class VocaLrcModel(CtcModel):
    """Phone log-probabilities every 20 ms, for Korean, Japanese, and English lyrics."""

    frame_s = _FRAME / SAMPLE_RATE
    blank = 0
    filler = -1.0
    # Chosen on 20 English songs and 12 Korean children's songs. About 5% of the
    # correctly aligned lines are doubtful, along with half of the wrong ones.
    doubtful_below = -3.0
    # Leaves out about 90% of credit lines, and up to 2% of the lines that are sung.
    unsung_below = -5.0

    def __init__(self, files: Mapping[str, Path]) -> None:
        self._files = files
        config = json.loads(files[HEAD_CONFIG].read_text(encoding="utf-8"))
        self._label_ids = {phone: i for i, phone in enumerate(config["chars"], start=1)}
        self._phones = dict(enumerate(config["chars"], start=1))
        self._dictionary = phonemes.load_dictionary(files[DICTIONARY])
        self._japanese = JapaneseReader(files[JAPANESE_DICTIONARY])

    def split(self, lines: Sequence[str]) -> list[tuple[str, ...]]:
        if not any(map(has_kana, lines)):
            return super().split(lines)
        return [self._japanese.split(line) for line in lines]

    def tokens(self, lines: Sequence[Sequence[str]]) -> list[list[list[int]]]:
        japanese = any(has_kana(word) for words in lines for word in words)
        result = []
        for words, digits in zip(lines, phonemes.digit_languages(lines)):
            readings = self._japanese.phones(words) if japanese else [None] * len(words)
            spoken = [
                phonemes.phones(word, self._dictionary, digits=digits)
                if reading is None
                else reading
                for word, reading in zip(words, readings)
            ]
            result.append(
                [[self._label_ids[p] for p in word if p in self._label_ids] for word in spoken]
            )
        return result

    def can_pause(self, before: int, after: int) -> bool:
        # The vowel after a consonant such as "k" follows at once.
        return self._phones[before] in _HELD or self._phones[after] not in _VOWELS

    def score(self, samples: np.ndarray, task: AlignmentTask) -> np.ndarray:
        task.report("load")
        weights = load_tensors(self._files[HEAD_WEIGHTS])
        request = self._create_encoder()

        starts = range(0, max(1, len(samples)), _WINDOW)
        parts = []
        for index, start in enumerate(starts):
            task.report("score", index, len(starts))
            window = samples[start : start + _WINDOW]
            request.start_async({0: log_mel(window)[None]})
            while not request.wait_for(100):
                if task.cancelled:
                    request.cancel()
                    task.check()
            states = [request.get_output_tensor(i).data[0] for i in range(7)]
            # The head expects the inner layers first, then the encoder output.
            logits = phone_logits(weights, [*states[1:], states[0]])
            parts.append(log_softmax(logits)[: math.ceil(len(window) / _FRAME)])
        # Half precision is plenty for alignment and keeps cached songs small.
        return np.concatenate(parts).astype(np.float16)

    def _create_encoder(self) -> Any:
        """Compile the encoder with its inner layers exposed as extra outputs."""
        core = create_core()
        model = core.read_model(self._files[ENCODER_GRAPH], self._files[ENCODER_WEIGHTS])
        nodes = {node.get_friendly_name(): node for node in model.get_ops()}
        model.add_outputs(
            [
                nodes[f"__module.layers.{layer - 1}/aten::add/Add_1"].output(0)
                for layer in _INNER_LAYERS
            ]
        )
        compiled = core.compile_model(model, "CPU", {"PERFORMANCE_HINT": "LATENCY"})
        return compiled.create_infer_request()


# ----------------------------------------------------------------------
# Input features
# ----------------------------------------------------------------------
def log_mel(samples: np.ndarray) -> np.ndarray:
    """Return Whisper's 128 x 3000 log-mel spectrogram of up to 30 seconds."""
    padded = np.pad(samples, (0, _WINDOW - len(samples)))
    padded = np.pad(padded, _FFT // 2, mode="reflect")
    frames = np.lib.stride_tricks.sliding_window_view(padded, _FFT)[::_HOP][:-1]
    window = np.hanning(_FFT + 1)[:-1].astype(np.float32)
    power = np.abs(np.fft.rfft(frames * window, axis=1)) ** 2
    mel = np.log10(np.maximum(power.astype(np.float32) @ _mel_filters(), 1e-10))
    return ((np.maximum(mel, mel.max() - 8.0) + 4.0) / 4.0).T.astype(np.float32)


@lru_cache(maxsize=1)
def _mel_filters() -> np.ndarray:
    """Return Slaney's area-normalized triangular filters (frequency x mel)."""
    log_step = math.log(6.4) / 27  # above 1 kHz; linear at 200/3 Hz per mel below
    top = 15 + math.log(SAMPLE_RATE / 2 / 1000) / log_step
    mels = np.linspace(0, top, _MELS + 2)
    edges = np.where(mels < 15, mels * 200 / 3, 1000 * np.exp(log_step * (mels - 15)))
    bins = np.linspace(0, SAMPLE_RATE / 2, _FFT // 2 + 1)[:, None]
    rising = (bins - edges[:-2]) / (edges[1:-1] - edges[:-2])
    falling = (edges[2:] - bins) / (edges[2:] - edges[1:-1])
    triangles = np.maximum(0, np.minimum(rising, falling))
    return (triangles * 2 / (edges[2:] - edges[:-2])).astype(np.float32)


# ----------------------------------------------------------------------
# CTC head
# ----------------------------------------------------------------------
def phone_logits(
    weights: Mapping[str, np.ndarray], states: Sequence[np.ndarray]
) -> np.ndarray:
    """Mix the encoder layers, then apply a convolution and two transformer blocks."""

    def linear(name: str, x: np.ndarray) -> np.ndarray:
        return x @ weights[f"{name}.weight"].T + weights[f"{name}.bias"]

    def normalize(name: str, x: np.ndarray) -> np.ndarray:
        centered = x - x.mean(-1, keepdims=True)
        scale = np.sqrt((centered**2).mean(-1, keepdims=True) + 1e-5)
        return centered / scale * weights[f"{name}.weight"] + weights[f"{name}.bias"]

    def attention(name: str, x: np.ndarray) -> np.ndarray:
        projected = x @ weights[f"{name}.in_proj_weight"].T
        projected += weights[f"{name}.in_proj_bias"]
        query, key, value = (
            part.reshape(len(x), _HEADS, -1).transpose(1, 0, 2)
            for part in np.split(projected, 3, axis=-1)
        )
        scores = query @ key.transpose(0, 2, 1) / math.sqrt(query.shape[-1])
        mixed = np.exp(log_softmax(scores)) @ value
        return linear(f"{name}.out_proj", mixed.transpose(1, 0, 2).reshape(x.shape))

    mix = np.exp(log_softmax(weights["ctc_body.mix"]))
    x = sum(share * state for share, state in zip(mix, states, strict=True))
    x = linear("ctc_body.proj", normalize("ctc_body.norm", x))

    kernel = weights["ctc_body.conv.weight"]  # out x in x width
    width = kernel.shape[-1]
    padded = np.pad(x, ((width // 2, width // 2), (0, 0)))
    convolved = sum(
        padded[i : i + len(x)] @ kernel[:, :, i].T for i in range(width)
    )
    x = x + _gelu(convolved + weights["ctc_body.conv.bias"])

    for index in range(2):
        block = f"ctc_body.blocks.layers.{index}"
        x = x + attention(f"{block}.self_attn", normalize(f"{block}.norm1", x))
        hidden = _gelu(linear(f"{block}.linear1", normalize(f"{block}.norm2", x)))
        x = x + linear(f"{block}.linear2", hidden)
    return linear("ctc_head", normalize("ctc_body.out_norm", x))


def log_softmax(x: np.ndarray) -> np.ndarray:
    """Return log-probabilities over the last axis."""
    shifted = x - x.max(-1, keepdims=True)
    return shifted - np.log(np.exp(shifted).sum(-1, keepdims=True))


def _gelu(x: np.ndarray) -> np.ndarray:
    """Return the exact GELU, with erf from Abramowitz and Stegun 7.1.26."""
    z = np.abs(x) / math.sqrt(2)
    t = 1 / (1 + 0.3275911 * z)
    series = 0.0
    for factor in (1.061405429, -1.453152027, 1.421413741, -0.284496736, 0.254829592):
        series = (series + factor) * t
    return 0.5 * x * (1 + np.sign(x) * (1 - series * np.exp(-z * z)))


# ----------------------------------------------------------------------
# Weights
# ----------------------------------------------------------------------
def load_tensors(path: Path) -> dict[str, np.ndarray]:
    """Read a PyTorch checkpoint of plain tensors as float32, without PyTorch.

    Checkpoints are pickles, which can run code. Everything except rebuilding a
    contiguous tensor from the archive is refused.
    """
    storages = {
        "FloatStorage": np.dtype("<f4"),
        "HalfStorage": np.dtype("<f2"),
        "LongStorage": np.dtype("<i8"),
    }

    def rebuild(
        storage: np.ndarray, offset: int, size: tuple, stride: tuple, *_: object
    ) -> np.ndarray:
        count = math.prod(size)
        tensor = storage[offset : offset + count].reshape(size)
        if count and stride != tuple(s // storage.itemsize for s in tensor.strides):
            raise pickle.UnpicklingError("Only contiguous tensors are supported.")
        return tensor

    with zipfile.ZipFile(path) as archive:
        root = archive.namelist()[0].split("/")[0]

        class TensorUnpickler(pickle.Unpickler):
            def find_class(self, module: str, name: str) -> Any:
                if (module, name) == ("collections", "OrderedDict"):
                    return collections.OrderedDict
                if (module, name) == ("torch._utils", "_rebuild_tensor_v2"):
                    return rebuild
                if module == "torch" and name in storages:
                    return storages[name]
                raise pickle.UnpicklingError(f"Refused to load {module}.{name}.")

            def persistent_load(self, pid: tuple) -> np.ndarray:
                _kind, dtype, key, *_rest = pid
                return np.frombuffer(archive.read(f"{root}/data/{key}"), dtype)

        tensors = TensorUnpickler(io.BytesIO(archive.read(f"{root}/data.pkl"))).load()
    return {name: np.asarray(value, np.float32) for name, value in tensors.items()}
