"""Application services for audio metadata, lyrics discovery, and LRC/tag apply."""

from lrcman.services.audio_metadata import (
    SIDECAR_EXTENSIONS,
    SUPPORTED_AUDIO_EXTENSIONS,
    AudioMetadataError,
    UnsupportedAudioFormatError,
    find_sidecar_lyrics,
    is_supported_audio_file,
    parse_filename_fallback,
    read_audio_metadata,
    scan_audio_files,
)
from lrcman.services.lyrics_apply import (
    ApplyResult,
    apply_lyrics,
    embed_lyrics_in_audio,
    format_elrc,
    format_lrc,
    format_plain,
    format_ttml,
    read_existing_lyrics_text,
    render_lyrics,
    save_sidecar_lyrics,
)
from lrcman.services.lyrics_search import (
    DEFAULT_FALLBACK_TIERS,
    LyricsSearchService,
    ProviderSearchError,
    SearchResponse,
    TrackSearchResult,
    create_default_lyrics_service,
)
from lrcman.services.providers.factory import create_default_registry

__all__ = [
    "ApplyResult",
    "AudioMetadataError",
    "DEFAULT_FALLBACK_TIERS",
    "LyricsSearchService",
    "ProviderSearchError",
    "SIDECAR_EXTENSIONS",
    "SUPPORTED_AUDIO_EXTENSIONS",
    "SearchResponse",
    "TrackSearchResult",
    "UnsupportedAudioFormatError",
    "apply_lyrics",
    "create_default_lyrics_service",
    "create_default_registry",
    "embed_lyrics_in_audio",
    "find_sidecar_lyrics",
    "format_elrc",
    "format_lrc",
    "format_plain",
    "format_ttml",
    "is_supported_audio_file",
    "parse_filename_fallback",
    "read_audio_metadata",
    "read_existing_lyrics_text",
    "render_lyrics",
    "save_sidecar_lyrics",
    "scan_audio_files",
]
