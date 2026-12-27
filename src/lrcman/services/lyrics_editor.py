"""Pure document editing and text round-trip helpers for the lyrics editor."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace
import xml.etree.ElementTree as ET

from lrcman.core.models import (
    AudioTrack,
    LyricsDocument,
    LyricsLine,
    LyricsWord,
    SyncLevel,
)
from lrcman.services.lyrics_apply import (
    compact_ttml_p_spans,
    format_elrc,
    format_lrc,
    format_ttml,
    format_ttml_timestamp,
)
from lrcman.services.lyrics_parsers import (
    parse_lrc,
    parse_plain,
    parse_timestamp_ms,
    parse_ttml,
)


def rebuild_document(
    lines: Sequence[LyricsLine],
    *,
    base: LyricsDocument | None = None,
) -> LyricsDocument:
    """Construct a normalized LyricsDocument from edited lines."""
    normalized = tuple(lines)
    any_word = any(len(line.words) > 0 for line in normalized)
    any_line = any(line.start_ms is not None for line in normalized)
    any_text = any(line.text.strip() for line in normalized)

    if any_word:
        sync_level = SyncLevel.WORD
    elif any_line:
        sync_level = SyncLevel.LINE
    elif any_text:
        sync_level = SyncLevel.PLAIN
    else:
        sync_level = SyncLevel.NONE

    plain_text = "\n".join(line.text for line in normalized if line.text)
    source_provider = (
        base.source_provider if base is not None and base.source_provider else "manual"
    )
    language = base.language if base is not None else None
    return LyricsDocument(
        sync_level=sync_level,
        lines=normalized,
        plain_text=plain_text,
        raw_content="",
        raw_format="edited",
        source_provider=source_provider,
        language=language,
    )


def format_editable_timestamp(ms: int | None) -> str:
    """Format milliseconds as mm:ss.fff (or hh:mm:ss.fff), or empty string for None."""
    if ms is None:
        return ""
    return format_ttml_timestamp(ms)


def parse_editable_timestamp(text: str) -> int | None:
    """Parse user-entered timestamp text into milliseconds, raising ValueError if invalid."""
    cleaned = text.strip()
    if not cleaned:
        return None
    parsed = parse_timestamp_ms(cleaned)
    if parsed is None or parsed < 0:
        raise ValueError(f"Invalid timestamp: '{text}'")
    return parsed


def shift_line_timestamps(line: LyricsLine, delta_ms: int) -> LyricsLine:
    """Shift a single line and its word timestamps by delta_ms, clamping at 0."""
    if delta_ms == 0:
        return line

    new_start = (
        max(0, line.start_ms + delta_ms) if line.start_ms is not None else None
    )
    new_end = max(0, line.end_ms + delta_ms) if line.end_ms is not None else None
    if new_start is not None and new_end is not None and new_end < new_start:
        new_end = new_start

    new_words: list[LyricsWord] = []
    for word in line.words:
        w_start = max(0, word.start_ms + delta_ms)
        w_end = max(w_start, word.end_ms + delta_ms) if word.end_ms is not None else None
        new_words.append(LyricsWord(start_ms=w_start, end_ms=w_end, text=word.text))

    return replace(
        line,
        start_ms=new_start,
        end_ms=new_end,
        words=tuple(new_words),
    )


def shift_document_timestamps(doc: LyricsDocument, delta_ms: int) -> LyricsDocument:
    """Shift every line and word timestamp in a LyricsDocument by delta_ms."""
    if delta_ms == 0:
        return doc
    shifted = [shift_line_timestamps(line, delta_ms) for line in doc.lines]
    return rebuild_document(shifted, base=doc)


def set_line_start_ms(line: LyricsLine, new_start_ms: int | None) -> LyricsLine:
    """Update a line's start timestamp and shift its word timestamps proportionally."""
    if new_start_ms is None:
        return replace(line, start_ms=None, words=())

    clamped = max(0, int(new_start_ms))
    if line.start_ms is not None and line.words:
        return shift_line_timestamps(line, clamped - line.start_ms)

    new_end = line.end_ms
    if new_end is not None and new_end < clamped:
        new_end = clamped
    return replace(line, start_ms=clamped, end_ms=new_end)


def split_line_into_words(
    line: LyricsLine,
    *,
    default_line_duration_ms: int = 3000,
) -> LyricsLine:
    """Split a line's text into evenly timed word tokens for word-sync editing."""
    text = line.text.strip()
    if not text:
        return line

    tokens = text.split()
    if not tokens:
        return line

    start_ms = line.start_ms if line.start_ms is not None else 0
    end_ms = (
        line.end_ms
        if line.end_ms is not None and line.end_ms > start_ms
        else start_ms + max(500, default_line_duration_ms)
    )
    span = max(len(tokens) * 100, end_ms - start_ms)
    step = span / len(tokens)

    words: list[LyricsWord] = []
    for idx, token in enumerate(tokens):
        w_start = start_ms + int(round(idx * step))
        w_end = start_ms + int(round((idx + 1) * step))
        segment = token + (" " if idx < len(tokens) - 1 else "")
        words.append(
            LyricsWord(start_ms=w_start, end_ms=max(w_start, w_end), text=segment)
        )

    return replace(
        line,
        start_ms=start_ms,
        end_ms=words[-1].end_ms,
        words=tuple(words),
    )


def sort_document_lines(doc: LyricsDocument) -> LyricsDocument:
    """Stable-sort timed lines chronologically while keeping untimed lines at the end."""
    indexed = list(enumerate(doc.lines))
    indexed.sort(
        key=lambda pair: (
            pair[1].start_ms is None,
            pair[1].start_ms if pair[1].start_ms is not None else 0,
            pair[0],
        )
    )
    return rebuild_document([line for _, line in indexed], base=doc)


def clear_document_translations(doc: LyricsDocument) -> LyricsDocument:
    """Remove translation text from every line in the document."""
    if not any(line.translation for line in doc.lines):
        return doc
    cleared = [replace(line, translation=None) for line in doc.lines]
    return rebuild_document(cleared, base=doc)


def clear_document_romanizations(doc: LyricsDocument) -> LyricsDocument:
    """Remove romanization text from every line in the document."""
    if not any(line.romanization for line in doc.lines):
        return doc
    cleared = [replace(line, romanization=None) for line in doc.lines]
    return rebuild_document(cleared, base=doc)


def format_source_text(
    doc: LyricsDocument,
    fmt: str,
    *,
    title: str = "",
    artist: str = "",
    album: str = "",
) -> str:
    """Serialize a LyricsDocument into the selected editable source format."""
    norm = fmt.lower().strip()
    if norm == "ttml":
        return format_ttml(doc, title=title, artist=artist, album=album)
    if norm == "elrc":
        return format_elrc(doc, title=title, artist=artist, album=album)
    return format_lrc(doc, title=title, artist=artist, album=album)


def parse_source_text(
    text: str,
    fmt: str,
    *,
    base: LyricsDocument | None = None,
) -> LyricsDocument:
    """Parse edited TTML, ELRC, or LRC source text back into a LyricsDocument.

    Raises ValueError with a descriptive message when TTML XML is malformed.
    """
    norm = fmt.lower().strip()
    source_provider = (
        base.source_provider if base is not None and base.source_provider else "manual"
    )
    language = base.language if base is not None else None

    if not text.strip():
        return rebuild_document((), base=base)

    if norm == "ttml":
        try:
            ET.fromstring(text)
        except ET.ParseError as exc:
            raise ValueError(f"Invalid TTML XML: {exc}") from exc
        parsed = parse_ttml(text, source_provider=source_provider)
        return replace(
            parsed,
            source_provider=source_provider,
            language=language or parsed.language,
        )

    parsed = parse_lrc(text, source_provider=source_provider)
    return replace(
        parsed,
        source_provider=source_provider,
        language=language or parsed.language,
    )


def document_from_existing_text(
    raw_text: str,
    track: AudioTrack | None = None,
) -> LyricsDocument:
    """Parse existing sidecar/embedded lyrics text (TTML, ELRC, LRC, or plain)."""
    cleaned = raw_text.strip()
    if not cleaned:
        return LyricsDocument(sync_level=SyncLevel.NONE, source_provider="manual")
    if cleaned.startswith("<"):
        parsed = parse_ttml(raw_text, source_provider="existing")
        if parsed.sync_level != SyncLevel.NONE:
            return parsed
    parsed_lrc = parse_lrc(cleaned, source_provider="existing")
    if parsed_lrc.sync_level != SyncLevel.NONE:
        return parsed_lrc
    return parse_plain(cleaned, source_provider="existing")
