"""Unit tests for multi-format lyrics parsers and QRC 3DES crypto."""

from __future__ import annotations

from lrcman.core.models import SyncLevel
from lrcman.services.lyrics_parsers import (
    parse_lrc,
    parse_lyricsfile_yaml,
    parse_plain,
    parse_qrc,
    parse_richsync,
    parse_timestamp_ms,
    parse_ttml,
    parse_yrc,
)
from lrcman.services.providers.qrc_crypto import decrypt_qrc_hex, encrypt_qrc_hex


def test_parse_timestamp_ms_variants() -> None:
    assert parse_timestamp_ms("01:02.345") == 62_345
    assert parse_timestamp_ms("00:05.50") == 5_500
    assert parse_timestamp_ms("1:02:03.4") == 3_723_400
    assert parse_timestamp_ms("12.5s") == 12_500
    assert parse_timestamp_ms("850ms") == 850
    assert parse_timestamp_ms("invalid") is None


def test_parse_lrc_standard_and_enhanced() -> None:
    lrc = "[00:10.00]First line\n[00:15.50]Second line"
    doc = parse_lrc(lrc, source_provider="lrclib")
    assert doc.sync_level == SyncLevel.LINE
    assert len(doc.lines) == 2
    assert doc.lines[0].start_ms == 10_000
    assert doc.lines[0].end_ms == 15_500
    assert doc.lines[1].text == "Second line"

    elrc = "[00:12.30] <00:12.30>Hello <00:12.80>world"
    word_doc = parse_lrc(elrc, source_provider="lrclib")
    assert word_doc.sync_level == SyncLevel.WORD
    assert word_doc.raw_format == "elrc"
    assert len(word_doc.lines[0].words) == 2
    assert word_doc.lines[0].words[0].text == "Hello "
    assert word_doc.lines[0].words[0].start_ms == 12_300
    assert word_doc.lines[0].words[0].end_ms == 12_800


def test_parse_lyricsfile_yaml_word_and_plain() -> None:
    yaml_text = """
version: '1.0'
metadata:
  title: Blinding Lights
  language: en
lines:
  - text: I been tryna call
    start_ms: 29470
    end_ms: 32330
    words:
      - text: 'I '
        start_ms: 29470
      - text: 'been '
        start_ms: 29843
      - text: 'tryna '
        start_ms: 30020
      - text: call
        start_ms: 30414
"""
    doc = parse_lyricsfile_yaml(yaml_text)
    assert doc.sync_level == SyncLevel.WORD
    assert doc.language == "en"
    assert len(doc.lines) == 1
    assert len(doc.lines[0].words) == 4
    assert doc.lines[0].words[0].end_ms == 29_843
    assert doc.lines[0].words[-1].end_ms == 32_330


def test_parse_ttml_with_words_translation_and_romanization() -> None:
    ttml = """<tt xmlns="http://www.w3.org/ns/ttml" xmlns:ttm="http://www.w3.org/ns/ttml#metadata">
<body><div>
  <p begin="00:01.000" end="00:03.000">
    <span begin="00:01.000" end="00:01.500">Hello</span> <span begin="00:01.600" end="00:02.500">world</span>
    <span ttm:role="x-translation">안녕 세상</span>
    <span ttm:role="x-roman">annyeong sesang</span>
  </p>
</div></body></tt>"""
    doc = parse_ttml(ttml)
    assert doc.sync_level == SyncLevel.WORD
    assert len(doc.lines) == 1
    line = doc.lines[0]
    assert line.text == "Hello world"
    assert len(line.words) == 2
    assert line.words[0].text == "Hello "
    assert line.words[1].text == "world"
    assert line.translation == "안녕 세상"
    assert line.romanization == "annyeong sesang"


def test_parse_yrc_with_translation_alignment() -> None:
    yrc = '{"t":0,"c":[{"tx":"Credit"}]}\n[1000,2000](1000,500,0)Hel(1500,500,0)lo'
    tlyric = "[00:01.05]안녕"
    doc = parse_yrc(yrc, translation_lrc=tlyric)
    assert doc.sync_level == SyncLevel.WORD
    assert len(doc.lines) == 1
    assert doc.lines[0].text == "Hello"
    assert doc.lines[0].start_ms == 1000
    assert doc.lines[0].end_ms == 3000
    assert len(doc.lines[0].words) == 2
    assert doc.lines[0].translation == "안녕"


def test_parse_qrc_and_crypto_round_trip() -> None:
    raw_xml = (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<QrcInfos><LyricInfo><Lyric_1 LyricType="1" '
        'LyricContent="[1000,2000]Hello (1000,500)world(1500,1500)\n'
        '[3000,1000]Say "hi" (Remix)(3000,1000)"/>'
        "</LyricInfo></QrcInfos>"
    )
    encrypted_hex = encrypt_qrc_hex(raw_xml)
    decrypted = decrypt_qrc_hex(encrypted_hex)
    assert decrypted == raw_xml

    doc = parse_qrc(decrypted)
    assert doc.sync_level == SyncLevel.WORD
    assert len(doc.lines) == 2
    assert doc.lines[0].text == "Hello world"
    assert len(doc.lines[0].words) == 2
    assert doc.lines[0].words[0].start_ms == 1000
    assert doc.lines[0].words[1].end_ms == 3000
    assert doc.lines[1].text == 'Say "hi" (Remix)'


def test_parse_richsync_and_plain() -> None:
    richsync = [
        {
            "ts": 10.0,
            "te": 12.0,
            "l": [
                {"c": "Hello", "o": 0.0},
                {"c": " ", "o": 0.5},
                {"c": "world", "o": 0.6},
            ],
            "x": "Hello world",
        }
    ]
    doc = parse_richsync(richsync)
    assert doc.sync_level == SyncLevel.WORD
    assert doc.lines[0].start_ms == 10_000
    assert doc.lines[0].words[0].start_ms == 10_000
    assert doc.lines[0].words[0].end_ms == 10_500
    assert doc.lines[0].words[2].start_ms == 10_600
    assert doc.lines[0].words[2].end_ms == 12_000

    plain = parse_plain("Line 1\nLine 2")
    assert plain.sync_level == SyncLevel.PLAIN
    assert len(plain.lines) == 2
