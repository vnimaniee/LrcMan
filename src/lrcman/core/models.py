"""Core domain models for tracks, lyrics, and provider search results."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import IntEnum
from pathlib import Path


class SyncLevel(IntEnum):
    """Granularity of lyrics synchronization, ordered by preference."""

    NONE = 0
    PLAIN = 1
    LINE = 2
    WORD = 3


@dataclass(frozen=True)
class TrackQuery:
    """Metadata query used to search lyrics across providers."""

    title: str
    artist: str = ""
    album: str = ""
    duration_ms: int | None = None
    query_text: str | None = None
    isrc: str | None = None

    @classmethod
    def from_search_text(
        cls,
        text: str,
        *,
        duration_ms: int | None = None,
        isrc: str | None = None,
    ) -> TrackQuery:
        """Build a TrackQuery from a single editable search query string.

        When the string contains ' - ', it is split into 'artist - title' so
        structured providers (LRCLIB, AMLL, Musixmatch) receive both fields.
        Otherwise it is treated as a free-text query across all providers.
        """
        cleaned = text.strip()
        if " - " in cleaned:
            artist_part, title_part = cleaned.split(" - ", 1)
            artist = artist_part.strip()
            title = title_part.strip()
            if title:
                return cls(
                    title=title,
                    artist=artist,
                    duration_ms=duration_ms,
                    isrc=isrc,
                )
        return cls(
            title=cleaned,
            artist="",
            duration_ms=duration_ms,
            query_text=cleaned,
            isrc=isrc,
        )


@dataclass(frozen=True)
class AudioTrack:
    """Audio file metadata and existing lyrics status extracted from disk."""

    path: Path
    audio_format: str
    title: str
    artist: str = ""
    album: str = ""
    duration_ms: int | None = None
    isrc: str | None = None
    has_embedded_lyrics: bool = False
    embedded_lyrics_sync_level: SyncLevel = SyncLevel.NONE
    sidecar_paths: tuple[Path, ...] = ()

    def default_search_text(self) -> str:
        """Generate a human-editable default search query string from track metadata."""
        artist = self.artist.strip()
        title = self.title.strip()
        if artist and title:
            return f"{artist} - {title}"
        return title or artist

    def to_query(self) -> TrackQuery:
        """Build a TrackQuery suitable for LyricsSearchService."""
        return TrackQuery(
            title=self.title,
            artist=self.artist,
            album=self.album,
            duration_ms=self.duration_ms,
            isrc=self.isrc,
        )


@dataclass(frozen=True)
class LyricsWord:
    """Single timed word or syllable within a synchronized lyrics line."""

    start_ms: int
    text: str
    end_ms: int | None = None


@dataclass(frozen=True)
class LyricsLine:
    """Single lyrics line supporting plain, line-synced, and word-synced data."""

    text: str
    start_ms: int | None = None
    end_ms: int | None = None
    words: tuple[LyricsWord, ...] = ()
    translation: str | None = None
    romanization: str | None = None

    @property
    def has_word_sync(self) -> bool:
        """Return True when this line contains word-level timestamps."""
        return len(self.words) > 0


@dataclass(frozen=True)
class LyricsDocument:
    """Normalized lyrics payload returned by any lyrics provider."""

    sync_level: SyncLevel
    lines: tuple[LyricsLine, ...] = ()
    plain_text: str = ""
    raw_content: str = ""
    raw_format: str = ""
    source_provider: str = ""
    language: str | None = None


@dataclass(frozen=True)
class LyricsCandidate:
    """Search result entry returned before or alongside full lyrics retrieval."""

    provider_id: str
    candidate_id: str
    title: str
    artist: str
    album: str = ""
    duration_ms: int | None = None
    sync_level: SyncLevel = SyncLevel.PLAIN
    metadata: dict[str, str] = field(default_factory=dict)
    document: LyricsDocument | None = None
