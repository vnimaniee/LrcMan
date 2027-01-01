# Third-Party Notices

This file covers the third-party work behind LrcMan's automatic line and word sync.

## Included in the source code

### VocaLRC

`phonemes.py`, `japanese.py`, and `vocalrc_model.py` in
`src/lrcman/services/alignment/` are based on
[VocaLRC](https://github.com/Backas03/VocaLRC).

```text
MIT License

Copyright (c) 2026 Backas03

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

## Included in the packaged application

| Component | License |
| :--- | :--- |
| [OpenVINO Runtime](https://github.com/openvinotoolkit/openvino), including oneDNN and oneTBB | Apache License 2.0 |
| [NumPy](https://github.com/numpy/numpy) | BSD 3-Clause, and others for bundled parts |
| [SudachiPy](https://github.com/WorksApplications/sudachi.rs) | Apache License 2.0 |

Their license texts are packaged with the application in the `licenses` folders of
`openvino-*.dist-info`, `numpy-*.dist-info`, and `sudachipy-*.dist-info`.

## Downloaded on first use

These files are not part of LrcMan. They are downloaded from their original sources
when automatic sync is used for the first time.

| Files | Source | License |
| :--- | :--- | :--- |
| Encoder of OpenAI's Whisper large-v3-turbo, converted to OpenVINO (int8) | [OpenVINO/whisper-large-v3-turbo-int8-ov](https://huggingface.co/OpenVINO/whisper-large-v3-turbo-int8-ov) | MIT |
| VocaLRC align v1 | [Backas03/vocalrc-align-v1](https://huggingface.co/Backas03/vocalrc-align-v1) | MIT (the licenses of the individual songs used for training were not verified by its author) |
| CMU Pronouncing Dictionary | [cmusphinx/cmudict](https://github.com/cmusphinx/cmudict) | BSD 2-Clause |
| SudachiDict (small edition), for Japanese | [WorksApplications/SudachiDict](https://github.com/WorksApplications/SudachiDict) | Apache License 2.0; includes parts of [UniDic](https://clrd.ninjal.ac.jp/unidic/) (BSD 3-Clause) and [NEologd](https://github.com/neologd/mecab-ipadic-neologd) (Apache License 2.0) |
