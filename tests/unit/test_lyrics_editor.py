"""Unit tests for pure lyrics editor document operations and text round-trips."""

from __future__ import annotations

import pytest

from lrcman.core.models import LyricsDocument, LyricsLine, LyricsWord, SyncLevel
from lrcman.services.lyrics_editor import (
    clear_document_romanizations,
    clear_document_translations,
    document_from_existing_text,
    format_editable_timestamp,
    format_source_text,
    parse_editable_timestamp,
    parse_source_text,
    rebuild_document,
    set_line_start_ms,
    shift_document_timestamps,
    sort_document_lines,
    split_line_into_words,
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
                    LyricsWord(start_ms=1000, end_ms=1600, text="Hello "),
                    LyricsWord(start_ms=1600, end_ms=2500, text="world"),
                ),
                translation="안녕 세상",
                romanization="annyeong",
            ),
            LyricsLine(
                text="Second line",
                start_ms=4000,
                end_ms=5500,
            ),
        ),
        plain_text="Hello world\nSecond line",
        source_provider="lrclib",
    )


def test_timestamp_format_and_parse_round_trip() -> None:
    assert format_editable_timestamp(None) == ""
    assert format_editable_timestamp(1250) == "00:01.250"
    assert format_editable_timestamp(3_723_456) == "01:02:03.456"

    assert parse_editable_timestamp("") is None
    assert parse_editable_timestamp("00:01.250") == 1250
    assert parse_editable_timestamp("01:02.50") == 62500
    assert parse_editable_timestamp("12.5s") == 12500
    with pytest.raises(ValueError):
        parse_editable_timestamp("not-a-time")


def test_shift_and_set_line_start_preserve_word_alignment_and_clamp_zero() -> None:
    doc = _sample_word_doc()
    shifted = shift_document_timestamps(doc, 500)
    assert shifted.lines[0].start_ms == 1500
    assert shifted.lines[0].end_ms == 3000
    assert shifted.lines[0].words[0].start_ms == 1500
    assert shifted.lines[0].words[1].end_ms == 3000
    assert shifted.lines[1].start_ms == 4500

    clamped = shift_document_timestamps(doc, -5000)
    assert clamped.lines[0].start_ms == 0
    assert clamped.lines[0].words[0].start_ms == 0

    moved = set_line_start_ms(doc.lines[0], 3000)
    assert moved.start_ms == 3000
    assert moved.end_ms == 4500
    assert moved.words[0].start_ms == 3000
    assert moved.words[1].start_ms == 3600


def test_split_line_into_words_and_sort_lines() -> None:
    line = LyricsLine(text="One two three", start_ms=2000, end_ms=5000)
    split = split_line_into_words(line)
    assert len(split.words) == 3
    assert "".join(w.text for w in split.words) == "One two three"
    assert split.words[0].start_ms == 2000
    assert split.words[-1].end_ms == 5000

    unsorted = rebuild_document(
        [
            LyricsLine(text="Later", start_ms=5000),
            LyricsLine(text="Untimed"),
            LyricsLine(text="Earlier", start_ms=1000),
        ]
    )
    ordered = sort_document_lines(unsorted)
    assert [l.text for l in ordered.lines] == ["Earlier", "Later", "Untimed"]


def test_ttml_source_text_round_trip_and_invalid_xml_rejection() -> None:
    doc = _sample_word_doc()
    ttml = format_source_text(doc, "ttml", title="Song", artist="Artist")
    reparsed = parse_source_text(ttml, "ttml", base=doc)
    assert reparsed.sync_level == SyncLevel.WORD
    assert len(reparsed.lines) == 2
    assert reparsed.lines[0].translation == "안녕 세상"
    assert reparsed.lines[0].romanization == "annyeong"
    assert reparsed.lines[0].words[0].start_ms == 1000
    assert reparsed.source_provider == "lrclib"

    with pytest.raises(ValueError, match="Invalid TTML XML"):
        parse_source_text("<tt><body><p>unclosed", "ttml", base=doc)

    elrc = format_source_text(doc, "elrc")
    reparsed_elrc = parse_source_text(elrc, "elrc", base=doc)
    assert reparsed_elrc.sync_level == SyncLevel.WORD
    assert len(reparsed_elrc.lines) == 2


def test_document_from_existing_text_detects_formats() -> None:
    lrc_doc = document_from_existing_text("[00:01.00]Hello\n[00:03.00]World")
    assert lrc_doc.sync_level == SyncLevel.LINE
    assert len(lrc_doc.lines) == 2

    plain_doc = document_from_existing_text("Just plain text")
    assert plain_doc.sync_level == SyncLevel.PLAIN
    assert plain_doc.lines[0].text == "Just plain text"

    empty_doc = document_from_existing_text("")
    assert empty_doc.sync_level == SyncLevel.NONE


def test_clear_document_translations_and_romanizations() -> None:
    doc = _sample_word_doc()
    no_trans = clear_document_translations(doc)
    assert all(line.translation is None for line in no_trans.lines)
    assert no_trans.lines[0].romanization == "annyeong"
    assert clear_document_translations(no_trans) is no_trans

    no_roma = clear_document_romanizations(no_trans)
    assert all(line.romanization is None for line in no_roma.lines)
    assert clear_document_romanizations(no_roma) is no_roma
