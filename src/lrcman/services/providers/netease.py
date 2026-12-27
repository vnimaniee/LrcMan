"""NetEase Cloud Music lyrics provider supporting YRC word sync and LRC."""

from __future__ import annotations

import threading
from typing import Any

import httpx

from lrcman.core.models import (
    LyricsCandidate,
    LyricsDocument,
    SyncLevel,
    TrackQuery,
)
from lrcman.services.lyrics_parsers import parse_lrc, parse_plain, parse_yrc
from lrcman.services.providers.base import (
    LyricsProvider,
    ProviderCapability,
    ProviderError,
    ProviderRateLimitError,
)

NETEASE_SEARCH_URL = "https://music.163.com/api/cloudsearch/pc"
NETEASE_LYRIC_URL = "https://music.163.com/api/song/lyric/v1"
NETEASE_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
    ),
    "Referer": "https://music.163.com/",
}


class NetEaseProvider(LyricsProvider):
    """NetEase Cloud Music provider supporting YRC (word), LRC (line), and plain."""

    provider_id = "netease"
    display_name_key = "provider.netease"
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
        timeout: float = 10.0,
        max_lyric_probes: int = 5,
    ) -> None:
        self._owns_client = http_client is None
        self._client = http_client or httpx.Client(
            timeout=timeout,
            headers=NETEASE_HEADERS,
            follow_redirects=True,
        )
        self._max_lyric_probes = max(1, max_lyric_probes)
        self._lock = threading.Lock()
        self._track_cache: dict[str, list[dict[str, Any]]] = {}
        self._lyric_cache: dict[str, dict[str, Any]] = {}

    def clear_search_cache(self) -> None:
        with self._lock:
            self._track_cache.clear()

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
        keyword = (
            query.query_text.strip()
            if query.query_text
            else f"{query.title} {query.artist}".strip() or query.album.strip()
        )
        if not keyword:
            return []

        songs = self._search_tracks(keyword, limit=max(limit, self._max_lyric_probes))
        candidates: list[LyricsCandidate] = []
        probe_limit = min(limit, self._max_lyric_probes)

        for song in songs[:probe_limit]:
            song_id = song.get("id")
            if song_id is None:
                continue
            song_id_str = str(song_id)
            lyric_payload = self._fetch_lyric_json(song_id_str)
            doc = self._extract_document(lyric_payload, target_sync_level)
            if doc is None or doc.sync_level == SyncLevel.NONE:
                continue
            if target_sync_level is not None and doc.sync_level != target_sync_level:
                continue

            artists = ", ".join(
                str(a.get("name", ""))
                for a in (song.get("ar") or song.get("artists") or [])
                if isinstance(a, dict) and a.get("name")
            )
            album_obj = song.get("al") or song.get("album") or {}
            album = str(album_obj.get("name", "")) if isinstance(album_obj, dict) else ""
            raw_dur = song.get("dt") if song.get("dt") is not None else song.get("duration")
            duration_ms = int(raw_dur) if raw_dur is not None else None

            candidates.append(
                LyricsCandidate(
                    provider_id=self.provider_id,
                    candidate_id=song_id_str,
                    title=str(song.get("name") or ""),
                    artist=artists,
                    album=album,
                    duration_ms=duration_ms,
                    sync_level=doc.sync_level,
                    document=doc,
                )
            )
            if len(candidates) >= limit:
                break

        return candidates

    def fetch(self, candidate: LyricsCandidate) -> LyricsDocument:
        if candidate.document is not None:
            return candidate.document
        payload = self._fetch_lyric_json(candidate.candidate_id)
        doc = self._extract_document(payload, candidate.sync_level)
        if doc is not None:
            return doc
        return LyricsDocument(
            sync_level=SyncLevel.NONE,
            source_provider=self.provider_id,
        )

    def _search_tracks(self, keyword: str, *, limit: int) -> list[dict[str, Any]]:
        cache_key = keyword.lower()
        with self._lock:
            cached = self._track_cache.get(cache_key)
        if cached is not None:
            return cached

        try:
            response = self._client.post(
                NETEASE_SEARCH_URL,
                data={"s": keyword, "type": "1", "limit": str(limit), "offset": "0"},
                headers=NETEASE_HEADERS,
            )
        except httpx.HTTPError as exc:
            raise ProviderError(f"NetEase search failed: {exc}") from exc

        if response.status_code == 429:
            raise ProviderRateLimitError("NetEase rate limit exceeded (HTTP 429).")
        if response.status_code != 200:
            raise ProviderError(
                f"NetEase search returned HTTP {response.status_code}."
            )

        data = response.json()
        if not isinstance(data, dict):
            return []
        if data.get("code") in (-460, 405, 429):
            raise ProviderRateLimitError(
                f"NetEase rejected search request (code={data.get('code')})."
            )

        songs = (data.get("result") or {}).get("songs") or []
        parsed = [s for s in songs if isinstance(s, dict)]

        with self._lock:
            if len(self._track_cache) >= 64:
                self._track_cache.clear()
            self._track_cache[cache_key] = parsed
        return parsed

    def _fetch_lyric_json(self, song_id: str) -> dict[str, Any]:
        with self._lock:
            cached = self._lyric_cache.get(song_id)
        if cached is not None:
            return cached

        try:
            response = self._client.get(
                NETEASE_LYRIC_URL,
                params={
                    "id": song_id,
                    "lv": -1,
                    "yv": -1,
                    "tv": -1,
                    "rv": -1,
                },
                headers=NETEASE_HEADERS,
            )
        except httpx.HTTPError as exc:
            raise ProviderError(f"NetEase lyric fetch failed: {exc}") from exc

        if response.status_code == 429:
            raise ProviderRateLimitError("NetEase rate limit exceeded (HTTP 429).")
        if response.status_code != 200:
            raise ProviderError(
                f"NetEase lyric endpoint returned HTTP {response.status_code}."
            )

        data = response.json()
        if not isinstance(data, dict):
            return {}
        if data.get("code") in (-460, 405, 429):
            raise ProviderRateLimitError(
                f"NetEase rejected lyric request (code={data.get('code')})."
            )

        with self._lock:
            if len(self._lyric_cache) >= 128:
                self._lyric_cache.clear()
            self._lyric_cache[song_id] = data
        return data

    def _extract_document(
        self,
        payload: dict[str, Any],
        target_sync_level: SyncLevel | None,
    ) -> LyricsDocument | None:
        if payload.get("nolyric") or payload.get("pureMusic"):
            return None

        yrc_raw = str((payload.get("yrc") or {}).get("lyric") or "")
        lrc_raw = str((payload.get("lrc") or {}).get("lyric") or "")
        tlyric_raw = str((payload.get("tlyric") or {}).get("lyric") or "")
        romalrc_raw = str((payload.get("romalrc") or {}).get("lyric") or "")

        if target_sync_level == SyncLevel.WORD:
            if not yrc_raw.strip():
                return None
            doc = parse_yrc(
                yrc_raw,
                translation_lrc=tlyric_raw,
                romanization_lrc=romalrc_raw,
                source_provider=self.provider_id,
            )
            return doc if doc.sync_level == SyncLevel.WORD else None

        if target_sync_level == SyncLevel.LINE:
            if not lrc_raw.strip():
                return None
            doc = parse_lrc(
                lrc_raw,
                translation_lrc=tlyric_raw,
                romanization_lrc=romalrc_raw,
                source_provider=self.provider_id,
            )
            return doc if doc.sync_level == SyncLevel.LINE else None

        if target_sync_level == SyncLevel.PLAIN:
            if not lrc_raw.strip():
                return None
            parsed = parse_lrc(lrc_raw, source_provider=self.provider_id)
            if parsed.sync_level == SyncLevel.PLAIN:
                return parsed
            if parsed.plain_text:
                return parse_plain(
                    parsed.plain_text,
                    source_provider=self.provider_id,
                )
            return None

        # Unconstrained mode: prefer YRC (WORD) > LRC (LINE) > PLAIN.
        if yrc_raw.strip():
            yrc_doc = parse_yrc(
                yrc_raw,
                translation_lrc=tlyric_raw,
                romanization_lrc=romalrc_raw,
                source_provider=self.provider_id,
            )
            if yrc_doc.sync_level == SyncLevel.WORD:
                return yrc_doc

        if lrc_raw.strip():
            lrc_doc = parse_lrc(
                lrc_raw,
                translation_lrc=tlyric_raw,
                romanization_lrc=romalrc_raw,
                source_provider=self.provider_id,
            )
            if lrc_doc.sync_level != SyncLevel.NONE:
                return lrc_doc

        return None
