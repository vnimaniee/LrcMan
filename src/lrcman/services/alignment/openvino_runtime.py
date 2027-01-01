"""Access to the OpenVINO inference runtime, with its usage reporting disabled."""

from __future__ import annotations

import os
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import openvino

# y = max(x, 0): enough to load the model reader and the CPU plugin.
_TINY_MODEL = b"""<net name="check" version="11">
<layers>
<layer id="0" name="x" type="Parameter" version="opset1">
<data shape="1" element_type="f32"/>
<output><port id="0" precision="FP32"><dim>1</dim></port></output>
</layer>
<layer id="1" name="y" type="ReLU" version="opset1">
<input><port id="0" precision="FP32"><dim>1</dim></port></input>
<output><port id="1" precision="FP32"><dim>1</dim></port></output>
</layer>
<layer id="2" name="z" type="Result" version="opset1">
<input><port id="0" precision="FP32"><dim>1</dim></port></input>
</layer>
</layers>
<edges>
<edge from-layer="0" from-port="0" to-layer="1" to-port="0"/>
<edge from-layer="1" from-port="1" to-layer="2" to-port="0"/>
</edges>
</net>"""


def create_core() -> openvino.Core:
    """Return an OpenVINO runtime that does not report its usage."""
    # Importing openvino contacts Google Analytics unless this is set beforehand.
    os.environ["OPENVINO_TELEMETRY_OPTOUT"] = "1"
    import openvino

    return openvino.Core()


def check_runtime() -> None:
    """Raise an exception if models cannot be read and run on this computer."""
    core = create_core()
    core.compile_model(core.read_model(_TINY_MODEL, b""), "CPU")
