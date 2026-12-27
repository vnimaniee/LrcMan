"""Registry managing active and extensible lyrics providers."""

from __future__ import annotations

from collections.abc import Iterable

from lrcman.services.providers.base import LyricsProvider


class ProviderRegistry:
    """Stores lyrics providers in priority order and supports dynamic registration."""

    def __init__(self, providers: Iterable[LyricsProvider] = ()) -> None:
        self._providers: dict[str, LyricsProvider] = {}
        for provider in providers:
            self.register(provider)

    def register(self, provider: LyricsProvider) -> None:
        """Register a provider instance using its unique provider_id."""
        provider_id = provider.provider_id.strip()
        if not provider_id:
            raise ValueError("Provider must define a non-empty provider_id.")
        if provider_id in self._providers:
            raise ValueError(f"Provider '{provider_id}' is already registered.")
        self._providers[provider_id] = provider

    def unregister(self, provider_id: str) -> None:
        """Remove a provider from the registry if present."""
        self._providers.pop(provider_id, None)

    def get(self, provider_id: str) -> LyricsProvider | None:
        """Look up a registered provider by its provider_id."""
        return self._providers.get(provider_id)

    def list_providers(
        self,
        provider_ids: Iterable[str] | None = None,
        *,
        only_configured: bool = True,
    ) -> list[LyricsProvider]:
        """Return providers in requested or registration priority order."""
        if provider_ids is None:
            selected = list(self._providers.values())
        else:
            selected = []
            seen: set[str] = set()
            for pid in provider_ids:
                if pid in seen:
                    continue
                provider = self._providers.get(pid)
                if provider is not None:
                    selected.append(provider)
                    seen.add(pid)

        if only_configured:
            return [p for p in selected if p.is_configured()]
        return selected
