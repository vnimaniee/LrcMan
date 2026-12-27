"""Factory assembling the default primary lyrics providers into a registry."""

from __future__ import annotations

from lrcman.services.providers.amll_ttml import AmllTtmlProvider
from lrcman.services.providers.lrclib import LrclibProvider
from lrcman.services.providers.musixmatch import MusixmatchProvider
from lrcman.services.providers.netease import NetEaseProvider
from lrcman.services.providers.qqmusic import QQMusicProvider
from lrcman.services.providers.registry import ProviderRegistry


def create_default_registry(*, timeout: float = 10.0) -> ProviderRegistry:
    """Create a ProviderRegistry populated with the 5 primary lyrics providers."""
    return ProviderRegistry(
        [
            LrclibProvider(timeout=timeout),
            AmllTtmlProvider(timeout=max(timeout, 15.0)),
            NetEaseProvider(timeout=timeout),
            QQMusicProvider(timeout=timeout),
            MusixmatchProvider(timeout=timeout),
        ]
    )
