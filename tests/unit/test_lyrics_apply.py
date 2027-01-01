"""Unit tests for lyrics serialization (TTML, ELRC, LRC) and 5-format embedding."""

from __future__ import annotations

from pathlib import Path

from mutagen.id3 import ID3

from lrcman.core.models import (
    LyricsDocument,
    LyricsLine,
    LyricsWord,
    SyncLevel,
)
from lrcman.services import (
    apply_lyrics,
    format_elrc,
    format_lrc,
    format_ttml,
    read_audio_metadata,
    read_existing_lyrics_text,
)
from lrcman.services.lyrics_apply import compact_ttml_p_spans
from lrcman.services.lyrics_parsers import parse_lrc, parse_ttml
from tests.unit.test_audio_metadata import (
    _create_flac,
    _create_m4a,
    _create_mp3,
    _create_ogg_opus,
    _create_ogg_vorbis,
)


def _sample_word_doc() -> LyricsDocument:
    return LyricsDocument(
        sync_level=SyncLevel.WORD,
        lines=(
            LyricsLine(
                text="Hello world",
                start_ms=1000,
                end_ms=2500,
                words=(
                    LyricsWord(start_ms=1000, end_ms=1500, text="Hello "),
                    LyricsWord(start_ms=1500, end_ms=2500, text="world"),
                ),
                translation="안녕 세상",
            ),
            LyricsLine(
                text="Second line",
                start_ms=3000,
                end_ms=4200,
                words=(
                    LyricsWord(start_ms=3000, end_ms=3500, text="Second "),
                    LyricsWord(start_ms=3500, end_ms=4200, text="line"),
                ),
            ),
        ),
        plain_text="Hello world\nSecond line",
        source_provider="lrclib",
    )


def test_format_serializers_round_trip() -> None:
    doc = _sample_word_doc()

    lrc = format_lrc(doc, title="Song", artist="Artist")
    assert "[00:01.00]Hello world" in lrc
    assert parse_lrc(lrc).sync_level == SyncLevel.LINE

    elrc = format_elrc(doc, title="Song", artist="Artist")
    assert "[00:01.00] <00:01.00>Hello <00:01.50>world" in elrc
    parsed_elrc = parse_lrc(elrc)
    assert parsed_elrc.sync_level == SyncLevel.WORD
    assert len(parsed_elrc.lines[0].words) == 2

    ttml = format_ttml(doc, title="Song", artist="Artist", album="Album")
    # Newly generated TTML keeps <p> child <span> elements inline by default.
    assert (
        '<p begin="00:01.000" end="00:02.500">'
        '<span begin="00:01.000" end="00:01.500">Hello </span>'
        '<span begin="00:01.500" end="00:02.500">world</span>'
        '<span ttm:role="x-translation">안녕 세상</span></p>'
    ) in ttml
    parsed_ttml = parse_ttml(ttml)
    assert parsed_ttml.sync_level == SyncLevel.WORD
    assert parsed_ttml.lines[0].text == "Hello world"
    assert parsed_ttml.lines[0].translation == "안녕 세상"
    # Loaded TTML documents preserve their raw XML formatting verbatim.
    assert format_ttml(parsed_ttml) == ttml


def test_ttml_invents_no_end_for_lines_without_a_start() -> None:
    doc = LyricsDocument(
        sync_level=SyncLevel.LINE,
        lines=(
            LyricsLine(text="[Chorus]"),
            LyricsLine(text="Hello", start_ms=1000),
            LyricsLine(text="world", start_ms=3000),
        ),
    )
    ttml = format_ttml(doc)
    assert "<p>[Chorus]</p>" in ttml
    assert '<p begin="00:01.000" end="00:03.000">Hello</p>' in ttml
    assert '<p begin="00:03.000" end="00:06.000">world</p>' in ttml


def test_compact_ttml_p_spans_removes_newlines_and_keeps_inline_spaces() -> None:
    pretty_ttml = (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<tt xmlns="http://www.w3.org/ns/ttml" '
        'xmlns:ttm="http://www.w3.org/ns/ttml#metadata">\n'
        "  <body>\n"
        "    <div>\n"
        '      <p begin="00:01.000" end="00:02.500">\n'
        '        <span begin="00:01.000" end="00:01.500">Hello </span>\n'
        '        <span begin="00:01.500" end="00:02.500">world</span>\n'
        '        <span ttm:role="x-translation">안녕 세상</span>\n'
        "      </p>\n"
        '      <p begin="00:03.000" end="00:04.000">'
        '<span begin="00:03.000" end="00:03.500">Foo</span> '
        '<span begin="00:03.500" end="00:04.000">bar</span></p>\n'
        "    </div>\n"
        "  </body>\n"
        "</tt>"
    )
    # Loading pretty TTML does not auto-compact it.
    loaded_doc = parse_ttml(pretty_ttml)
    assert format_ttml(loaded_doc) == pretty_ttml

    compacted = compact_ttml_p_spans(pretty_ttml)
    assert (
        '<p begin="00:01.000" end="00:02.500">'
        '<span begin="00:01.000" end="00:01.500">Hello </span>'
        '<span begin="00:01.500" end="00:02.500">world</span>'
        '<span ttm:role="x-translation">안녕 세상</span></p>'
    ) in compacted
    # Intentional single inline space without newline is preserved.
    assert (
        '<span begin="00:03.000" end="00:03.500">Foo</span> '
        '<span begin="00:03.500" end="00:04.000">bar</span>'
    ) in compacted


def test_apply_lyrics_sidecar_and_embedding_all_five_formats(
    tmp_path: Path,
) -> None:
    doc = _sample_word_doc()
    builders = [
        ("song.mp3", lambda p: _create_mp3(p, with_tags=False), "ttml"),
        ("song.flac", _create_flac, "elrc"),
        ("song.m4a", _create_m4a, "lrc"),
        ("song.ogg", _create_ogg_vorbis, "auto"),
        ("song.opus", _create_ogg_opus, "auto"),
    ]

    for filename, builder, sidecar_fmt in builders:
        audio_path = tmp_path / filename
        builder(audio_path)
        track = read_audio_metadata(audio_path)

        res = apply_lyrics(
            track,
            doc,
            save_sidecar=True,
            sidecar_format=sidecar_fmt,
            embed_tags=True,
            embed_format="auto",
        )
        assert res.sidecar_path is not None and res.sidecar_path.is_file()
        assert res.embedded_audio_path == audio_path.resolve()

        reloaded = read_audio_metadata(audio_path)
        assert reloaded.has_embedded_lyrics is True
        assert reloaded.embedded_lyrics_sync_level == SyncLevel.WORD
        assert res.sidecar_path in reloaded.sidecar_paths
        assert "Hello" in read_existing_lyrics_text(reloaded)

        if filename.endswith(".mp3"):
            tags = ID3(audio_path)
            assert len(tags.getall("USLT")) == 1
            sylt = tags.getall("SYLT")
            assert len(sylt) == 1
            assert sylt[0].text[0] == ("Hello world", 1000)
