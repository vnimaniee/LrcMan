"""Audio file metadata extraction and directory scanning via mutagen."""

from __future__ import annotations

from collections.abc import Iterable
import logging
from pathlib import Path
import re

from mutagen.flac import FLAC
from mutagen.id3 import ID3NoHeaderError
from mutagen.mp3 import MP3
from mutagen.mp4 import MP4
from mutagen.oggopus import OggOpus
from mutagen.oggvorbis import OggVorbis

from lrcman.core.models import AudioTrack, SyncLevel
from lrcman.services.lyrics_parsers import parse_lrc

SUPPORTED_AUDIO_EXTENSIONS: tuple[str, ...] = (
    ".mp3",
    ".flac",
    ".m4a",
    ".ogg",
    ".opus",
)
SIDECAR_EXTENSIONS: tuple[str, ...] = (".ttml", ".elrc", ".lrc")

_LEADING_TRACK_NUM_RE = re.compile(r"^\s*(?:\d{1,2}\s*-\s*)?\d{1,3}[\.\-\s]+")

logger = logging.getLogger(__name__)


class AudioMetadataError(Exception):
    """Base error raised when an audio file cannot be read or parsed."""


class UnsupportedAudioFormatError(AudioMetadataError):
    """Raised when an audio file does not have a supported extension."""


def is_supported_audio_file(path: str | Path) -> bool:
    """Return True if path has one of the 5 supported audio extensions."""
    return Path(path).suffix.lower() in SUPPORTED_AUDIO_EXTENSIONS


def scan_audio_files(
    paths: Iterable[str | Path],
    *,
    recursive: bool = True,
) -> list[Path]:
    """Collect supported audio files from a mix of file and directory paths."""
    found: list[Path] = []
    seen: set[Path] = set()

    for raw in paths:
        target = Path(raw)
        if not target.exists():
            continue
        if target.is_file():
            resolved = target.resolve()
            if is_supported_audio_file(resolved) and resolved not in seen:
                seen.add(resolved)
                found.append(resolved)
            continue
        if target.is_dir():
            iterator = target.rglob("*") if recursive else target.glob("*")
            for candidate in iterator:
                if not candidate.is_file():
                    continue
                if not is_supported_audio_file(candidate):
                    continue
                resolved = candidate.resolve()
                if resolved not in seen:
                    seen.add(resolved)
                    found.append(resolved)

    found.sort(key=lambda p: str(p).lower())
    return found


def find_sidecar_lyrics(audio_path: Path) -> tuple[Path, ...]:
    """Find existing sidecar lyrics files sharing the audio file's stem."""
    matches: list[Path] = []
    for ext in SIDECAR_EXTENSIONS:
        candidate = audio_path.with_suffix(ext)
        if candidate.is_file():
            matches.append(candidate)
    return tuple(matches)


def parse_filename_fallback(stem: str) -> tuple[str, str]:
    """Infer (artist, title) from a filename stem when audio tags are missing."""
    cleaned = _LEADING_TRACK_NUM_RE.sub("", stem).strip()
    if not cleaned:
        cleaned = stem.strip()
    if " - " in cleaned:
        artist_part, title_part = cleaned.split(" - ", 1)
        artist = artist_part.strip()
        title = title_part.strip()
        if title:
            return artist, title
    return "", cleaned


def read_audio_metadata(audio_path: str | Path) -> AudioTrack:
    """Extract normalized track metadata and lyrics status from an audio file."""
    path = Path(audio_path)
    if not path.is_file():
        raise AudioMetadataError(f"Audio file does not exist: {path}")

    ext = path.suffix.lower()
    if ext not in SUPPORTED_AUDIO_EXTENSIONS:
        raise UnsupportedAudioFormatError(
            f"Unsupported audio format '{ext}'. Supported: {', '.join(SUPPORTED_AUDIO_EXTENSIONS)}"
        )

    try:
        if ext == ".mp3":
            title, artist, album, duration_ms, isrc, has_lyr, lyr_sync = _read_mp3(path)
        elif ext == ".flac":
            title, artist, album, duration_ms, isrc, has_lyr, lyr_sync = _read_vorbis(
                FLAC(path)
            )
        elif ext == ".m4a":
            title, artist, album, duration_ms, isrc, has_lyr, lyr_sync = _read_mp4(path)
        elif ext == ".ogg":
            title, artist, album, duration_ms, isrc, has_lyr, lyr_sync = _read_vorbis(
                OggVorbis(path)
            )
        else:
            title, artist, album, duration_ms, isrc, has_lyr, lyr_sync = _read_vorbis(
                OggOpus(path)
            )
    except AudioMetadataError:
        raise
    except Exception as exc:
        logger.warning("Failed to read audio metadata from '%s': %s", path, exc)
        raise AudioMetadataError(
            f"Failed to read audio metadata from '{path}': {exc}"
        ) from exc

    # Fall back to filename parsing when tags are empty.
    if not title:
        inferred_artist, inferred_title = parse_filename_fallback(path.stem)
        title = inferred_title
        if not artist and inferred_artist:
            artist = inferred_artist

    sidecars = find_sidecar_lyrics(path)

    track = AudioTrack(
        path=path.resolve(),
        audio_format=ext.lstrip("."),
        title=title,
        artist=artist,
        album=album,
        duration_ms=duration_ms,
        isrc=isrc or None,
        has_embedded_lyrics=has_lyr,
        embedded_lyrics_sync_level=lyr_sync,
        sidecar_paths=sidecars,
    )
    logger.debug(
        "Loaded track metadata: path=%s format=%s title=%r artist=%r duration_ms=%s embedded=%s(%s) sidecars=%d",
        track.path,
        track.audio_format,
        track.title,
        track.artist,
        track.duration_ms,
        track.has_embedded_lyrics,
        track.embedded_lyrics_sync_level.name,
        len(track.sidecar_paths),
    )
    return track


def _duration_from_info(info: object) -> int | None:
    length = getattr(info, "length", None)
    if length is None or length <= 0:
        return None
    return int(round(float(length) * 1000))


def _detect_text_lyrics_sync(text: str) -> tuple[bool, SyncLevel]:
    cleaned = text.strip()
    if not cleaned:
        return False, SyncLevel.NONE
    doc = parse_lrc(cleaned)
    if doc.sync_level != SyncLevel.NONE:
        return True, doc.sync_level
    return True, SyncLevel.PLAIN


def _first_id3_text(tags: object, frame_id: str) -> str:
    if tags is None:
        return ""
    frame = tags.get(frame_id)  # type: ignore[attr-defined]
    if frame is None:
        return ""
    values = getattr(frame, "text", None)
    if isinstance(values, list) and values:
        return str(values[0]).strip()
    return str(frame).strip()


def _read_mp3(
    path: Path,
) -> tuple[str, str, str, int | None, str, bool, SyncLevel]:
    try:
        audio = MP3(path)
    except ID3NoHeaderError:
        audio = MP3(path)

    tags = audio.tags
    title = _first_id3_text(tags, "TIT2")
    artist = _first_id3_text(tags, "TPE1") or _first_id3_text(tags, "TPE2")
    album = _first_id3_text(tags, "TALB")
    isrc = _first_id3_text(tags, "TSRC")
    duration_ms = _duration_from_info(audio.info)

    has_lyrics = False
    best_sync = SyncLevel.NONE

    if tags is not None:
        sylt_frames = tags.getall("SYLT")
        if sylt_frames and any(getattr(f, "text", None) for f in sylt_frames):
            has_lyrics = True
            best_sync = SyncLevel.LINE

        for uslt in tags.getall("USLT"):
            uslt_text = str(getattr(uslt, "text", "") or "")
            found, level = _detect_text_lyrics_sync(uslt_text)
            if found:
                has_lyrics = True
                if level > best_sync:
                    best_sync = level

    return title, artist, album, duration_ms, isrc, has_lyrics, best_sync


def _first_vorbis_text(tags: object, *keys: str) -> str:
    if tags is None:
        return ""
    for key in keys:
        values = tags.get(key)  # type: ignore[attr-defined]
        if values:
            first = str(values[0]).strip()
            if first:
                return first
    return ""


def _read_vorbis(
    audio: FLAC | OggVorbis | OggOpus,
) -> tuple[str, str, str, int | None, str, bool, SyncLevel]:
    tags = audio.tags
    title = _first_vorbis_text(tags, "title")
    artist = _first_vorbis_text(tags, "artist", "albumartist")
    album = _first_vorbis_text(tags, "album")
    isrc = _first_vorbis_text(tags, "isrc")
    duration_ms = _duration_from_info(audio.info)

    has_lyrics = False
    best_sync = SyncLevel.NONE
    for key in ("lyrics", "unsyncedlyrics"):
        raw = _first_vorbis_text(tags, key)
        if raw:
            found, level = _detect_text_lyrics_sync(raw)
            if found:
                has_lyrics = True
                if level > best_sync:
                    best_sync = level

    return title, artist, album, duration_ms, isrc, has_lyrics, best_sync


def _first_mp4_text(tags: object, *keys: str) -> str:
    if tags is None:
        return ""
    for key in keys:
        values = tags.get(key)  # type: ignore[attr-defined]
        if not values:
            continue
        raw = values[0]
        if isinstance(raw, bytes):
            text = raw.decode("utf-8", errors="replace").strip()
        else:
            text = str(raw).strip()
        if text:
            return text
    return ""


def _read_mp4(
    path: Path,
) -> tuple[str, str, str, int | None, str, bool, SyncLevel]:
    audio = MP4(path)
    tags = audio.tags
    title = _first_mp4_text(tags, "\xa9nam")
    artist = _first_mp4_text(tags, "\xa9ART", "aART")
    album = _first_mp4_text(tags, "\xa9alb")
    isrc = _first_mp4_text(tags, "----:com.apple.iTunes:ISRC")
    duration_ms = _duration_from_info(audio.info)

    raw_lyrics = _first_mp4_text(tags, "\xa9lyr")
    has_lyrics, best_sync = _detect_text_lyrics_sync(raw_lyrics)

    return title, artist, album, duration_ms, isrc, has_lyrics, best_sync
