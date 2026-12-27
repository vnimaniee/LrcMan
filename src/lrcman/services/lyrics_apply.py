"""Lyrics format serialization (TTML, ELRC, LRC, plain) and file/tag application."""

from __future__ import annotations

from dataclasses import dataclass
import logging
from pathlib import Path
import re
import xml.etree.ElementTree as ET

from mutagen.flac import FLAC
from mutagen.id3 import ID3, ID3NoHeaderError, Encoding, SYLT, USLT
from mutagen.mp4 import MP4
from mutagen.oggopus import OggOpus
from mutagen.oggvorbis import OggVorbis

from lrcman.core.models import AudioTrack, LyricsDocument, LyricsLine, SyncLevel
from lrcman.services.audio_metadata import (
    SUPPORTED_AUDIO_EXTENSIONS,
    AudioMetadataError,
    UnsupportedAudioFormatError,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ApplyResult:
    """Summary of artifacts written when applying lyrics to an audio file."""

    sidecar_path: Path | None = None
    embedded_audio_path: Path | None = None


def format_lrc_timestamp(ms: int) -> str:
    """Format milliseconds as standard LRC mm:ss.xx (centiseconds)."""
    clamped = max(0, int(ms))
    total_cs = round(clamped / 10)
    minutes, rem_cs = divmod(total_cs, 6000)
    seconds, centis = divmod(rem_cs, 100)
    return f"{minutes:02d}:{seconds:02d}.{centis:02d}"


def format_ttml_timestamp(ms: int) -> str:
    """Format milliseconds as TTML mm:ss.fff or hh:mm:ss.fff."""
    clamped = max(0, int(ms))
    hours, rem = divmod(clamped, 3_600_000)
    minutes, rem = divmod(rem, 60_000)
    seconds, millis = divmod(rem, 1000)
    if hours > 0:
        return f"{hours:02d}:{minutes:02d}:{seconds:02d}.{millis:03d}"
    return f"{minutes:02d}:{seconds:02d}.{millis:03d}"


def format_plain(doc: LyricsDocument) -> str:
    """Render a LyricsDocument as unsynchronized plain text."""
    if doc.plain_text.strip():
        return doc.plain_text.strip()
    return "\n".join(line.text for line in doc.lines if line.text)


def format_lrc(
    doc: LyricsDocument,
    *,
    title: str = "",
    artist: str = "",
    album: str = "",
) -> str:
    """Render a LyricsDocument as standard line-synced LRC text."""
    if doc.sync_level == SyncLevel.PLAIN or not any(
        line.start_ms is not None for line in doc.lines
    ):
        return format_plain(doc)

    rows: list[str] = []
    if title:
        rows.append(f"[ti:{title}]")
    if artist:
        rows.append(f"[ar:{artist}]")
    if album:
        rows.append(f"[al:{album}]")

    for line in doc.lines:
        if line.start_ms is None:
            continue
        rows.append(f"[{format_lrc_timestamp(line.start_ms)}]{line.text}")
    return "\n".join(rows)


def format_elrc(
    doc: LyricsDocument,
    *,
    title: str = "",
    artist: str = "",
    album: str = "",
) -> str:
    """Render a LyricsDocument as Enhanced LRC with <mm:ss.xx> word timestamps."""
    if doc.sync_level != SyncLevel.WORD:
        return format_lrc(doc, title=title, artist=artist, album=album)

    rows: list[str] = []
    if title:
        rows.append(f"[ti:{title}]")
    if artist:
        rows.append(f"[ar:{artist}]")
    if album:
        rows.append(f"[al:{album}]")

    for line in doc.lines:
        if line.start_ms is None:
            continue
        prefix = f"[{format_lrc_timestamp(line.start_ms)}]"
        if line.words:
            segments = "".join(
                f"<{format_lrc_timestamp(w.start_ms)}>{w.text}"
                for w in line.words
            )
            rows.append(f"{prefix} {segments}")
        else:
            rows.append(f"{prefix}{line.text}")
    return "\n".join(rows)


def format_ttml(
    doc: LyricsDocument,
    *,
    title: str = "",
    artist: str = "",
    album: str = "",
) -> str:
    """Render a LyricsDocument as W3C/AMLL-compatible TTML XML.

    When the document already carries raw TTML source text (loaded as-is from a
    provider, local file, or source editor), returns it verbatim so original
    formatting is preserved until the user explicitly edits or compacts it.
    """
    if doc.raw_format == "ttml" and doc.raw_content.strip():
        return doc.raw_content

    ns_ttml = "http://www.w3.org/ns/ttml"
    ns_ttm = "http://www.w3.org/ns/ttml#metadata"
    ns_amll = "http://www.example.com/ns/amll"

    ET.register_namespace("", ns_ttml)
    ET.register_namespace("ttm", ns_ttm)
    ET.register_namespace("amll", ns_amll)

    root = ET.Element(f"{{{ns_ttml}}}tt")
    head = ET.SubElement(root, f"{{{ns_ttml}}}head")
    metadata = ET.SubElement(head, f"{{{ns_ttml}}}metadata")
    if title:
        ET.SubElement(
            metadata, f"{{{ns_amll}}}meta", {"key": "musicName", "value": title}
        )
    if artist:
        ET.SubElement(
            metadata, f"{{{ns_amll}}}meta", {"key": "artists", "value": artist}
        )
    if album:
        ET.SubElement(
            metadata, f"{{{ns_amll}}}meta", {"key": "album", "value": album}
        )

    body = ET.SubElement(root, f"{{{ns_ttml}}}body")
    div = ET.SubElement(body, f"{{{ns_ttml}}}div")

    for idx, line in enumerate(doc.lines):
        p_attrib: dict[str, str] = {}
        start_ms = line.start_ms
        end_ms = _infer_line_end_ms(doc.lines, idx)
        if start_ms is not None:
            p_attrib["begin"] = format_ttml_timestamp(start_ms)
        if end_ms is not None:
            p_attrib["end"] = format_ttml_timestamp(end_ms)

        p_elem = ET.SubElement(div, f"{{{ns_ttml}}}p", p_attrib)
        if line.words:
            for w_idx, word in enumerate(line.words):
                w_end = word.end_ms
                if w_end is None:
                    if w_idx + 1 < len(line.words):
                        w_end = line.words[w_idx + 1].start_ms
                    else:
                        w_end = end_ms or word.start_ms
                span_attrib = {
                    "begin": format_ttml_timestamp(word.start_ms),
                    "end": format_ttml_timestamp(max(word.start_ms, w_end)),
                }
                span = ET.SubElement(p_elem, f"{{{ns_ttml}}}span", span_attrib)
                span.text = word.text
        else:
            p_elem.text = line.text

        if line.translation:
            tr = ET.SubElement(
                p_elem,
                f"{{{ns_ttml}}}span",
                {f"{{{ns_ttm}}}role": "x-translation"},
            )
            tr.text = line.translation
        if line.romanization:
            rm = ET.SubElement(
                p_elem,
                f"{{{ns_ttml}}}span",
                {f"{{{ns_ttm}}}role": "x-roman"},
            )
            rm.text = line.romanization

    ET.indent(root, space="  ")
    _inline_ttml_p_elements(root)
    return ET.tostring(root, encoding="unicode", xml_declaration=True)


_XMLNS_DECL_RE = re.compile(
    r"""xmlns(?::([A-Za-z_][\w.-]*))?\s*=\s*(?:"([^"]*)"|'([^']*)')"""
)


def _local_tag_name(tag: str) -> str:
    return tag.rsplit("}", 1)[1] if "}" in tag else tag


def _strip_element_internal_newlines(elem: ET.Element) -> None:
    if elem.text and elem.text.strip() == "" and ("\n" in elem.text or "\r" in elem.text):
        elem.text = None
    for child in elem:
        _strip_element_internal_newlines(child)
        if (
            child.tail
            and child.tail.strip() == ""
            and ("\n" in child.tail or "\r" in child.tail)
        ):
            child.tail = None


def _inline_ttml_p_elements(root: ET.Element) -> None:
    """Keep all child <span> nodes inside every <p> on a single line without newlines."""
    for elem in root.iter():
        if _local_tag_name(elem.tag) != "p":
            continue
        if len(elem) == 0:
            continue
        _strip_element_internal_newlines(elem)


def compact_ttml_p_spans(xml_text: str) -> str:
    """Remove formatting newlines between child <span> elements inside TTML <p> tags.

    Preserves XML namespace prefixes, intentional inline spaces without newlines,
    and clean indentation for outer elements (<tt>, <head>, <body>, <div>, <p>).
    Raises ValueError if xml_text is not well-formed XML.
    """
    if not xml_text.strip():
        return xml_text

    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError as exc:
        raise ValueError(f"Invalid TTML XML: {exc}") from exc

    # Register standard TTML namespaces plus any prefixes declared in the input.
    ET.register_namespace("", "http://www.w3.org/ns/ttml")
    ET.register_namespace("ttm", "http://www.w3.org/ns/ttml#metadata")
    ET.register_namespace("amll", "http://www.example.com/ns/amll")
    for match in _XMLNS_DECL_RE.finditer(xml_text):
        prefix = match.group(1) or ""
        uri = match.group(2) if match.group(2) is not None else (match.group(3) or "")
        if uri:
            ET.register_namespace(prefix, uri)

    # Preserve intentional inline spaces between <span> elements before re-indenting.
    _inline_ttml_p_elements(root)

    # Save exact <p> inner text/tails so ET.indent only formats outer container tags.
    saved_p_whitespace: list[
        tuple[ET.Element, str | None, list[tuple[ET.Element, str | None, str | None]]]
    ] = []
    for elem in root.iter():
        if _local_tag_name(elem.tag) == "p" and len(elem) > 0:
            descendants = [
                (child, child.text, child.tail)
                for child in elem.iter()
                if child is not elem
            ]
            saved_p_whitespace.append((elem, elem.text, descendants))

    ET.indent(root, space="  ")

    for elem, p_text, descendants in saved_p_whitespace:
        elem.text = p_text
        for child, text, tail in descendants:
            child.text = text
            child.tail = tail

    has_decl = xml_text.lstrip().startswith("<?xml")
    return ET.tostring(root, encoding="unicode", xml_declaration=has_decl)


def _infer_line_end_ms(lines: tuple[LyricsLine, ...], index: int) -> int | None:
    line = lines[index]
    if line.end_ms is not None:
        return line.end_ms
    if line.words and line.words[-1].end_ms is not None:
        return line.words[-1].end_ms
    if index + 1 < len(lines) and lines[index + 1].start_ms is not None:
        return lines[index + 1].start_ms
    if line.start_ms is not None:
        return line.start_ms + 3000
    return None


def resolve_sidecar_format(doc: LyricsDocument, preference: str = "auto") -> str:
    """Resolve 'auto' sidecar format based on the document's sync level."""
    pref = preference.lower().strip()
    if pref in ("ttml", "elrc", "lrc"):
        return pref
    if doc.sync_level == SyncLevel.WORD:
        return "elrc"
    return "lrc"


def resolve_embed_format(doc: LyricsDocument, preference: str = "auto") -> str:
    """Resolve 'auto' embedded tag text format based on sync level."""
    pref = preference.lower().strip()
    if pref in ("elrc", "lrc", "plain"):
        return pref
    if doc.sync_level == SyncLevel.WORD:
        return "elrc"
    if doc.sync_level == SyncLevel.LINE:
        return "lrc"
    return "plain"


def render_lyrics(
    doc: LyricsDocument,
    fmt: str,
    *,
    title: str = "",
    artist: str = "",
    album: str = "",
) -> str:
    """Serialize a LyricsDocument into the requested format string."""
    normalized = fmt.lower().strip()
    if normalized == "ttml":
        return format_ttml(doc, title=title, artist=artist, album=album)
    if normalized == "elrc":
        return format_elrc(doc, title=title, artist=artist, album=album)
    if normalized == "lrc":
        return format_lrc(doc, title=title, artist=artist, album=album)
    return format_plain(doc)


def save_sidecar_lyrics(
    audio_path: str | Path,
    doc: LyricsDocument,
    *,
    sidecar_format: str = "auto",
    title: str = "",
    artist: str = "",
    album: str = "",
) -> Path:
    """Write a UTF-8 sidecar lyrics file (.ttml, .elrc, or .lrc) next to the audio file."""
    target_audio = Path(audio_path)
    resolved_fmt = resolve_sidecar_format(doc, sidecar_format)
    content = render_lyrics(
        doc, resolved_fmt, title=title, artist=artist, album=album
    )
    out_path = target_audio.with_suffix(f".{resolved_fmt}")
    out_path.write_text(content, encoding="utf-8")
    return out_path


def embed_lyrics_in_audio(
    audio_path: str | Path,
    doc: LyricsDocument,
    *,
    embed_format: str = "auto",
    title: str = "",
    artist: str = "",
    album: str = "",
) -> Path:
    """Embed lyrics into the audio file's native metadata tags via mutagen."""
    path = Path(audio_path)
    if not path.is_file():
        raise AudioMetadataError(f"Audio file does not exist: {path}")

    ext = path.suffix.lower()
    if ext not in SUPPORTED_AUDIO_EXTENSIONS:
        raise UnsupportedAudioFormatError(f"Unsupported audio format '{ext}'.")

    resolved_fmt = resolve_embed_format(doc, embed_format)
    lyrics_text = render_lyrics(
        doc, resolved_fmt, title=title, artist=artist, album=album
    )

    try:
        if ext == ".mp3":
            _embed_mp3(path, doc, lyrics_text)
        elif ext == ".flac":
            audio = FLAC(path)
            audio["lyrics"] = [lyrics_text]
            audio.save()
        elif ext == ".m4a":
            audio = MP4(path)
            audio["\xa9lyr"] = [lyrics_text]
            audio.save()
        elif ext == ".ogg":
            audio = OggVorbis(path)
            audio["lyrics"] = [lyrics_text]
            audio.save()
        elif ext == ".opus":
            audio = OggOpus(path)
            audio["lyrics"] = [lyrics_text]
            audio.save()
    except AudioMetadataError:
        raise
    except Exception as exc:
        raise AudioMetadataError(
            f"Failed to embed lyrics into '{path}': {exc}"
        ) from exc

    return path


def _embed_mp3(path: Path, doc: LyricsDocument, lyrics_text: str) -> None:
    try:
        tags = ID3(path)
    except ID3NoHeaderError:
        tags = ID3()

    tags.delall("USLT")
    tags.add(
        USLT(
            encoding=Encoding.UTF8,
            lang="eng",
            desc="",
            text=lyrics_text,
        )
    )

    tags.delall("SYLT")
    sylt_entries: list[tuple[str, int]] = []
    if doc.sync_level in (SyncLevel.WORD, SyncLevel.LINE):
        for line in doc.lines:
            if line.start_ms is not None and line.text:
                sylt_entries.append((line.text, int(line.start_ms)))
    if sylt_entries:
        tags.add(
            SYLT(
                encoding=Encoding.UTF8,
                lang="eng",
                format=2,  # Milliseconds
                type=1,  # Lyrics
                desc="",
                text=sylt_entries,
            )
        )

    tags.save(path)


def apply_lyrics(
    track: AudioTrack,
    doc: LyricsDocument,
    *,
    save_sidecar: bool = True,
    sidecar_format: str = "auto",
    embed_tags: bool = True,
    embed_format: str = "auto",
) -> ApplyResult:
    """Apply lyrics via sidecar file and/or embedded audio tags."""
    sidecar_path: Path | None = None
    embedded_path: Path | None = None

    if save_sidecar:
        sidecar_path = save_sidecar_lyrics(
            track.path,
            doc,
            sidecar_format=sidecar_format,
            title=track.title,
            artist=track.artist,
            album=track.album,
        )
        logger.info(
            "Saved sidecar lyrics: path=%s format=%s sync=%s",
            sidecar_path,
            sidecar_format,
            doc.sync_level.name,
        )
    if embed_tags:
        embedded_path = embed_lyrics_in_audio(
            track.path,
            doc,
            embed_format=embed_format,
            title=track.title,
            artist=track.artist,
            album=track.album,
        )
        logger.info(
            "Embedded lyrics into audio tag: path=%s format=%s sync=%s",
            embedded_path,
            embed_format,
            doc.sync_level.name,
        )

    return ApplyResult(
        sidecar_path=sidecar_path,
        embedded_audio_path=embedded_path,
    )


def read_existing_lyrics_text(track: AudioTrack) -> str:
    """Read existing sidecar or embedded lyrics text for preview inspection."""
    for sidecar in track.sidecar_paths:
        if sidecar.is_file():
            try:
                content = sidecar.read_text(encoding="utf-8", errors="replace").strip()
                if content:
                    return content
            except OSError:
                continue

    ext = track.path.suffix.lower()
    try:
        if ext == ".mp3":
            tags = ID3(track.path)
            for uslt in tags.getall("USLT"):
                text = str(getattr(uslt, "text", "") or "").strip()
                if text:
                    return text
            for sylt in tags.getall("SYLT"):
                entries = getattr(sylt, "text", None) or []
                lines_out = [
                    f"[{format_lrc_timestamp(int(ts))}]{str(txt).strip()}"
                    for txt, ts in entries
                    if str(txt).strip()
                ]
                if lines_out:
                    return "\n".join(lines_out)
        elif ext == ".flac":
            audio = FLAC(track.path)
            for key in ("lyrics", "unsyncedlyrics"):
                vals = audio.get(key)
                if vals and str(vals[0]).strip():
                    return str(vals[0]).strip()
        elif ext == ".m4a":
            audio = MP4(track.path)
            vals = audio.get("\xa9lyr")
            if vals and str(vals[0]).strip():
                return str(vals[0]).strip()
        elif ext == ".ogg":
            audio = OggVorbis(track.path)
            for key in ("lyrics", "unsyncedlyrics"):
                vals = audio.get(key)
                if vals and str(vals[0]).strip():
                    return str(vals[0]).strip()
        elif ext == ".opus":
            audio = OggOpus(track.path)
            for key in ("lyrics", "unsyncedlyrics"):
                vals = audio.get(key)
                if vals and str(vals[0]).strip():
                    return str(vals[0]).strip()
    except Exception:
        return ""

    return ""
