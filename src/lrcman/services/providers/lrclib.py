"""LRCLIB lyrics provider supporting v2 word sync, line sync, and plain text."""

from __future__ import annotations

import threading
from typing import Any

import httpx

from lrcman import __version__
from lrcman.core.models import (
    LyricsCandidate,
    LyricsDocument,
    SyncLevel,
    TrackQuery,
)
from lrcman.services.lyrics_parsers import (
    parse_lrc,
    parse_lyricsfile_yaml,
    parse_plain,
)
from lrcman.services.providers.base import (
    LyricsProvider,
    ProviderCapability,
    ProviderError,
    ProviderRateLimitError,
)

LRCLIB_BASE_URL = "https://lrclib.net/api"
LRCLIB_USER_AGENT = f"lrcman/{__version__} (https://github.com/lrcman)"


class LrclibProvider(LyricsProvider):
    """Official LRCLIB REST API provider with API v2 word-sync detection."""

    provider_id = "lrclib"
    display_name_key = "provider.lrclib"
    capabilities = ProviderCapability(
        supports_word_sync=True,
        supports_line_sync=True,
        supports_plain=True,
        requires_credentials=False,
    )

    def __init__(
        self,
        *,
        http_client: httpx.Client | None = None,
        base_url: str = LRCLIB_BASE_URL,
        timeout: float = 10.0,
    ) -> None:
        self._owns_client = http_client is None
        self._client = http_client or httpx.Client(
            timeout=timeout,
            headers={"User-Agent": LRCLIB_USER_AGENT},
            follow_redirects=True,
        )
        self._base_url = base_url.rstrip("/")
        self._lock = threading.Lock()
        self._search_cache: dict[tuple[str, str, str, str], list[dict[str, Any]]] = {}

    def clear_search_cache(self) -> None:
        with self._lock:
            self._search_cache.clear()

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def search(
        self,
        query: TrackQuery,
        *,
        limit: int = 10,
        target_sync_level: SyncLevel | None = None,
    ) -> list[LyricsCandidate]:
        items = self._search_raw(query)
        candidates: list[LyricsCandidate] = []

        for item in items:
            if item.get("instrumental"):
                continue

            has_word = bool(item.get("hasWordSync"))
            has_line = bool(item.get("hasSyncedLyrics"))
            has_plain = bool(item.get("hasPlainLyrics"))

            if target_sync_level == SyncLevel.WORD:
                if not has_word:
                    continue
                sync_level = SyncLevel.WORD
            elif target_sync_level == SyncLevel.LINE:
                if not has_line:
                    continue
                sync_level = SyncLevel.LINE
            elif target_sync_level == SyncLevel.PLAIN:
                if not has_plain:
                    continue
                sync_level = SyncLevel.PLAIN
            else:
                if has_word:
                    sync_level = SyncLevel.WORD
                elif has_line:
                    sync_level = SyncLevel.LINE
                elif has_plain:
                    sync_level = SyncLevel.PLAIN
                else:
                    continue

            record_id = item.get("id")
            if record_id is None:
                continue

            duration_sec = item.get("duration")
            duration_ms = (
                int(round(float(duration_sec) * 1000))
                if duration_sec is not None
                else None
            )

            candidates.append(
                LyricsCandidate(
                    provider_id=self.provider_id,
                    candidate_id=str(record_id),
                    title=str(item.get("trackName") or item.get("name") or ""),
                    artist=str(item.get("artistName") or ""),
                    album=str(item.get("albumName") or ""),
                    duration_ms=duration_ms,
                    sync_level=sync_level,
                    metadata={
                        "has_lyricsfile": str(bool(item.get("hasLyricsfile"))),
                    },
                )
            )
            if len(candidates) >= limit:
                break

        return candidates

    def fetch(self, candidate: LyricsCandidate) -> LyricsDocument:
        if candidate.document is not None:
            return candidate.document

        url = f"{self._base_url}/get/{candidate.candidate_id}"
        try:
            response = self._client.get(
                url, headers={"User-Agent": LRCLIB_USER_AGENT}
            )
        except httpx.HTTPError as exc:
            raise ProviderError(f"LRCLIB request failed: {exc}") from exc

        if response.status_code == 429:
            raise ProviderRateLimitError("LRCLIB rate limit exceeded (HTTP 429).")
        if response.status_code != 200:
            raise ProviderError(
                f"LRCLIB get/{candidate.candidate_id} returned HTTP {response.status_code}."
            )

        data = response.json()
        if not isinstance(data, dict):
            raise ProviderError("LRCLIB returned an unexpected response payload.")

        lyricsfile = data.get("lyricsfile")
        if isinstance(lyricsfile, str) and lyricsfile.strip():
            doc = parse_lyricsfile_yaml(lyricsfile, source_provider=self.provider_id)
            if doc.sync_level != SyncLevel.NONE:
                if candidate.sync_level == SyncLevel.PLAIN and doc.plain_text:
                    return parse_plain(
                        doc.plain_text,
                        source_provider=self.provider_id,
                        raw_format="lyricsfile",
                    )
                return doc

        synced = data.get("syncedLyrics")
        if (
            isinstance(synced, str)
            and synced.strip()
            and candidate.sync_level != SyncLevel.PLAIN
        ):
            doc = parse_lrc(synced, source_provider=self.provider_id)
            if doc.sync_level != SyncLevel.NONE:
                return doc

        plain = data.get("plainLyrics")
        if isinstance(plain, str) and plain.strip():
            return parse_plain(plain, source_provider=self.provider_id)

        return LyricsDocument(
            sync_level=SyncLevel.NONE,
            source_provider=self.provider_id,
        )

    def _search_raw(self, query: TrackQuery) -> list[dict[str, Any]]:
        cache_key = (
            query.title.strip().lower(),
            query.artist.strip().lower(),
            query.album.strip().lower(),
            (query.query_text or "").strip().lower(),
        )
        with self._lock:
            cached = self._search_cache.get(cache_key)
        if cached is not None:
            return cached

        params: dict[str, str] = {}
        if query.query_text:
            params["q"] = query.query_text.strip()
        else:
            if query.title.strip():
                params["track_name"] = query.title.strip()
            if query.artist.strip():
                params["artist_name"] = query.artist.strip()
            if query.album.strip():
                params["album_name"] = query.album.strip()

        if not params:
            return []

        items = self._request_v2_search(params)
        # Retry with a combined free-text query if strict field matching returned nothing.
        if not items and "q" not in params:
            combined = " ".join(
                part
                for part in (
                    query.title.strip(),
                    query.artist.strip(),
                    query.album.strip() if not query.title.strip() else "",
                )
                if part
            )
            if combined:
                items = self._request_v2_search({"q": combined})

        with self._lock:
            if len(self._search_cache) >= 64:
                self._search_cache.clear()
            self._search_cache[cache_key] = items
        return items

    def _request_v2_search(self, params: dict[str, str]) -> list[dict[str, Any]]:
        url = f"{self._base_url}/v2/search"
        try:
            response = self._client.get(
                url,
                params=params,
                headers={"User-Agent": LRCLIB_USER_AGENT},
            )
        except httpx.HTTPError as exc:
            raise ProviderError(f"LRCLIB search failed: {exc}") from exc

        if response.status_code == 429:
            raise ProviderRateLimitError("LRCLIB rate limit exceeded (HTTP 429).")
        if response.status_code != 200:
            raise ProviderError(
                f"LRCLIB v2 search returned HTTP {response.status_code}."
            )

        data = response.json()
        if not isinstance(data, list):
            return []
        return [item for item in data if isinstance(item, dict)]
