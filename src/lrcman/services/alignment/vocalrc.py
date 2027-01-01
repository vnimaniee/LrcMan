"""VocaLRC engine declaration: what to download and which scripts it can read."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path

from lrcman.services.alignment import phonemes
from lrcman.services.alignment.base import AlignmentEngine, AlignmentModel, ModelFile

_WHISPER = (
    "https://huggingface.co/OpenVINO/whisper-large-v3-turbo-int8-ov/resolve/"
    "b568445dd5dc8c695bde596f8acbb4694fd6ba64"
)
_VOCALRC = (
    "https://huggingface.co/Backas03/vocalrc-align-v1/resolve/"
    "84989fec577acb3cdf68e7e261a991a3caea0f27"
)
_CMUDICT = (
    "https://raw.githubusercontent.com/cmusphinx/cmudict/"
    "74790861f652b15e4ac49015a90074ad62a27690"
)

ENCODER_GRAPH = "openvino_encoder_model.xml"
ENCODER_WEIGHTS = "openvino_encoder_model.bin"
HEAD_WEIGHTS = "weights.pt"
HEAD_CONFIG = "joint.json"
DICTIONARY = "cmudict.dict"


class VocaLrcEngine(AlignmentEngine):
    """Korean and English phone alignment on the Whisper large-v3-turbo encoder."""

    engine_id = "vocalrc"
    display_name_key = "word_sync.engine.vocalrc"
    info_url = "https://huggingface.co/Backas03/vocalrc-align-v1"
    files = (
        ModelFile(
            name=ENCODER_GRAPH,
            url=f"{_WHISPER}/{ENCODER_GRAPH}",
            size=1_518_660,
            sha256="60713d4ed3a8ac8ee020e11c4737ec276d14cabc6a082537bddf2c00ba6ce070",
        ),
        ModelFile(
            name=ENCODER_WEIGHTS,
            url=f"{_WHISPER}/{ENCODER_WEIGHTS}",
            size=645_332_592,
            sha256="0590a8f35f96d57801c55990028d917821ac721026e34b7f3f59d7561fc908e6",
        ),
        ModelFile(
            name=HEAD_WEIGHTS,
            url=f"{_VOCALRC}/{HEAD_WEIGHTS}",
            size=24_790_389,
            sha256="3feace4b021802d875bacd8071a43af5a65959d7e6d08fd09dc5ba3b45587605",
        ),
        ModelFile(
            name=HEAD_CONFIG,
            url=f"{_VOCALRC}/{HEAD_CONFIG}",
            size=1_551,
            sha256="fdcf2b2f69049518e919d7272115cf23303fca5ca9b4e44257482b571c4cf282",
        ),
        ModelFile(
            name=DICTIONARY,
            url=f"{_CMUDICT}/{DICTIONARY}",
            size=3_618_488,
            sha256="81917843c7f44ce2b094ac63873c2c7a4cf802040792c455ba3ca406891c3d22",
        ),
    )

    def can_read(self, text: str) -> bool:
        """Return True for text with Hangul, Latin letters, or digits."""
        return phonemes.can_read(text)

    # numpy and OpenVINO are slow to import, so they are loaded only when needed.
    def check_runtime(self) -> None:
        from lrcman.services.alignment import openvino_runtime, vocalrc_model  # noqa: F401

        openvino_runtime.check_runtime()

    def load(self, files: Mapping[str, Path]) -> AlignmentModel:
        from lrcman.services.alignment.vocalrc_model import VocaLrcModel

        return VocaLrcModel(files)
