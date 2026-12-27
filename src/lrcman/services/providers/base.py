"""Abstract contract and exception hierarchy for lyrics providers."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass

from lrcman.core.models import LyricsCandidate, LyricsDocument, SyncLevel, TrackQuery


class ProviderError(Exception):
    """Base error raised when a lyrics provider fails to fulfill a request."""


class ProviderRateLimitError(ProviderError):
    """Raised when a provider rejects a request due to rate limiting or anti-bot checks."""


class ProviderAuthError(ProviderError):
    """Raised when a provider requires valid user credentials or tokens."""


@dataclass(frozen=True)
class ProviderCapability:
    """Declares synchronization and configuration capabilities of a provider."""

    supports_word_sync: bool = False
    supports_line_sync: bool = False
    supports_plain: bool = True
    requires_credentials: bool = False

    def supports(self, level: SyncLevel) -> bool:
        """Return True if this capability supports the given sync granularity."""
        if level == SyncLevel.WORD:
            return self.supports_word_sync
        if level == SyncLevel.LINE:
            return self.supports_line_sync
        if level == SyncLevel.PLAIN:
            return self.supports_plain
        return False


class LyricsProvider(ABC):
    """Base interface implemented by every lyrics search source.

    New lyrics sources can be added by subclassing this interface and
    registering an instance with ProviderRegistry.
    """

    provider_id: str
    display_name_key: str
    capabilities: ProviderCapability

    def is_configured(self) -> bool:
        """Return True if the provider has all required configuration to run."""
        return not self.capabilities.requires_credentials

    def supports_sync_level(self, level: SyncLevel) -> bool:
        """Return True if this provider can return lyrics at the given sync level."""
        return self.capabilities.supports(level)

    def clear_search_cache(self) -> None:
        """Clear any per-query in-memory search caches."""

    def close(self) -> None:
        """Release any underlying network or file resources."""

    @abstractmethod
    def search(
        self,
        query: TrackQuery,
        *,
        limit: int = 10,
        target_sync_level: SyncLevel | None = None,
    ) -> list[LyricsCandidate]:
        """Search for candidate lyrics matching the given track query.

        When target_sync_level is provided, providers should return candidates
        matching that synchronization tier (e.g. WORD, LINE, or PLAIN).
        """

    @abstractmethod
    def fetch(self, candidate: LyricsCandidate) -> LyricsDocument:
        """Fetch and normalize the full lyrics document for a candidate."""
