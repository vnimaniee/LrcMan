"""Pluggable lyrics provider interfaces, implementations, and default registry."""

from lrcman.services.providers.amll_ttml import AmllTtmlProvider
from lrcman.services.providers.base import (
    LyricsProvider,
    ProviderAuthError,
    ProviderCapability,
    ProviderError,
    ProviderRateLimitError,
)
from lrcman.services.providers.factory import create_default_registry
from lrcman.services.providers.lrclib import LrclibProvider
from lrcman.services.providers.musixmatch import MusixmatchProvider
from lrcman.services.providers.netease import NetEaseProvider
from lrcman.services.providers.qqmusic import QQMusicProvider
from lrcman.services.providers.registry import ProviderRegistry

__all__ = [
    "AmllTtmlProvider",
    "LrclibProvider",
    "LyricsProvider",
    "MusixmatchProvider",
    "NetEaseProvider",
    "ProviderAuthError",
    "ProviderCapability",
    "ProviderError",
    "ProviderRateLimitError",
    "ProviderRegistry",
    "QQMusicProvider",
    "create_default_registry",
]
