"""Musixmatch lyrics provider supporting RichSync (word), Subtitles (line), and plain."""

from __future__ import annotations

import re
import threading
import time
import uuid
from typing import Any

import httpx

from lrcman.core.models import (
    LyricsCandidate,
    LyricsDocument,
    SyncLevel,
    TrackQuery,
)
from lrcman.services.lyrics_parsers import parse_lrc, parse_plain, parse_richsync
from lrcman.services.providers.base import (
    LyricsProvider,
    ProviderCapability,
    ProviderError,
    ProviderRateLimitError,
)

MUSIXMATCH_BASE_URL = "https://apic-appmobile.musixmatch.com/ws/1.1"
MUSIXMATCH_APP_ID = "mac-ios-v2.0"

_TOKEN_WORD_RE = re.compile(r"[\w\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]+")


def _tokens(text: str) -> set[str]:
    """Split text into lowercase alphanumeric/CJK tokens for decoy detection."""
    return {m.group(0).lower() for m in _TOKEN_WORD_RE.finditer(text)}


def _is_plausible_match(query: TrackQuery, track_name: str, artist_name: str) -> bool:
    """Guard against Musixmatch decoy/poisoned responses returning unrelated tracks."""
    expected = _tokens(query.query_text or f"{query.title} {query.artist}")
    if not expected:
        return True
    actual = _tokens(f"{track_name} {artist_name}")
    return bool(expected & actual)


class MusixmatchProvider(LyricsProvider):
    """Musixmatch mobile macro API provider with decoy and rate-limit isolation."""

    provider_id = "musixmatch"
    display_name_key = "provider.musixmatch"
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
        base_url: str = MUSIXMATCH_BASE_URL,
        app_id: str = MUSIXMATCH_APP_ID,
        timeout: float = 10.0,
    ) -> None:
        self._guid = str(uuid.uuid4())
        self._headers = {
            "User-Agent": "Musixmatch/2024050101 CFNetwork/1496.0.7 Darwin/23.5.0",
            "Accept": "application/json",
            "Cookie": f"x-mxm-token-guid={self._guid}",
            "X-Cookie": f"x-mxm-token-guid={self._guid}",
        }
        self._owns_client = http_client is None
        self._client = http_client or httpx.Client(
            timeout=timeout,
            headers=self._headers,
            follow_redirects=True,
        )
        self._base_url = base_url.rstrip("/")
        self._app_id = app_id
        self._lock = threading.Lock()
        self._token: str | None = None
        self._macro_cache: dict[tuple[str, str, str], dict[str, Any]] = {}

    def clear_search_cache(self) -> None:
        with self._lock:
            self._macro_cache.clear()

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
        macro_calls = self._fetch_macro(query)
        if not macro_calls:
            return []

        track = self._extract_call_body(macro_calls, "matcher.track.get").get("track")
        if not isinstance(track, dict):
            return []

        track_name = str(track.get("track_name") or "")
        artist_name = str(track.get("artist_name") or "")
        if not _is_plausible_match(query, track_name, artist_name):
            raise ProviderRateLimitError(
                "Musixmatch returned a decoy/mismatched track payload."
            )

        doc = self._extract_document(macro_calls, track, target_sync_level)
        if doc is None or doc.sync_level == SyncLevel.NONE:
            return []
        if target_sync_level is not None and doc.sync_level != target_sync_level:
            return []

        track_id = track.get("commontrack_id") or track.get("track_id")
        if track_id is None:
            return []

        track_length = track.get("track_length")
        duration_ms = int(track_length) * 1000 if track_length else None

        candidate = LyricsCandidate(
            provider_id=self.provider_id,
            candidate_id=str(track_id),
            title=track_name,
            artist=artist_name,
            album=str(track.get("album_name") or ""),
            duration_ms=duration_ms,
            sync_level=doc.sync_level,
            document=doc,
        )
        return [candidate][:limit]

    def fetch(self, candidate: LyricsCandidate) -> LyricsDocument:
        if candidate.document is not None:
            return candidate.document
        return LyricsDocument(
            sync_level=SyncLevel.NONE,
            source_provider=self.provider_id,
        )

    def _get_token(self) -> str:
        with self._lock:
            if self._token:
                return self._token

        body = self._api_get(
            "token.get",
            params={"t": str(int(time.time() * 1000))},
            include_token=False,
        )
        token = str(body.get("user_token") or "").strip()
        # Reject empty, all-zero decoy, or UpgradeOnly rate-limited tokens.
        if (
            not token
            or not token.strip("0")
            or "UpgradeOnly" in token
        ):
            raise ProviderRateLimitError(
                "Musixmatch did not issue a valid user token (rate-limited or blocked)."
            )

        with self._lock:
            self._token = token
        return token

    def _fetch_macro(self, query: TrackQuery) -> dict[str, Any]:
        cache_key = (
            query.title.strip().lower(),
            query.artist.strip().lower(),
            query.album.strip().lower(),
            (query.query_text or "").strip().lower(),
        )
        with self._lock:
            cached = self._macro_cache.get(cache_key)
        if cached is not None:
            return cached

        params: dict[str, Any] = {
            "namespace": "lyrics_richsynched",
            "subtitle_format": "lrc",
            "optional_calls": "track.richsync",
            "t": str(int(time.time() * 1000)),
        }
        if query.query_text and not query.artist.strip():
            # macro.subtitles.get ignores generic 'q' and requires q_track.
            params["q_track"] = query.query_text.strip()
        else:
            if query.title.strip():
                params["q_track"] = query.title.strip()
            if query.artist.strip():
                params["q_artist"] = query.artist.strip()
            if query.album.strip():
                params["q_album"] = query.album.strip()
        if query.duration_ms is not None:
            params["q_duration"] = round(query.duration_ms / 1000.0, 2)

        body = self._api_get("macro.subtitles.get", params=params)
        macro_calls = body.get("macro_calls")
        result = macro_calls if isinstance(macro_calls, dict) else {}

        with self._lock:
            if len(self._macro_cache) >= 64:
                self._macro_cache.clear()
            self._macro_cache[cache_key] = result
        return result

    def _extract_document(
        self,
        macro_calls: dict[str, Any],
        track: dict[str, Any],
        target_sync_level: SyncLevel | None,
    ) -> LyricsDocument | None:
        if target_sync_level == SyncLevel.WORD:
            return self._extract_richsync(macro_calls, track)
        if target_sync_level == SyncLevel.LINE:
            return self._extract_subtitles(macro_calls)
        if target_sync_level == SyncLevel.PLAIN:
            return self._extract_plain(macro_calls)

        for extractor in (
            lambda: self._extract_richsync(macro_calls, track),
            lambda: self._extract_subtitles(macro_calls),
            lambda: self._extract_plain(macro_calls),
        ):
            doc = extractor()
            if doc is not None and doc.sync_level != SyncLevel.NONE:
                return doc
        return None

    def _extract_richsync(
        self, macro_calls: dict[str, Any], track: dict[str, Any]
    ) -> LyricsDocument | None:
        rich_body = self._extract_call_body(macro_calls, "track.richsync.get")
        richsync = rich_body.get("richsync") if isinstance(rich_body, dict) else None
        if not isinstance(richsync, dict) and track.get("has_richsync"):
            # Try dedicated richsync endpoint if macro did not inline it.
            track_id = track.get("track_id")
            if track_id is not None:
                fetched = self._api_get(
                    "track.richsync.get",
                    params={"track_id": int(track_id)},
                    allow_not_found=True,
                )
                richsync = fetched.get("richsync")
        if not isinstance(richsync, dict):
            return None
        payload = richsync.get("richsync_body")
        if not payload:
            return None
        doc = parse_richsync(payload, source_provider=self.provider_id)
        return doc if doc.sync_level == SyncLevel.WORD else None

    def _extract_subtitles(
        self, macro_calls: dict[str, Any]
    ) -> LyricsDocument | None:
        sub_body = self._extract_call_body(macro_calls, "track.subtitles.get")
        subtitle_list = sub_body.get("subtitle_list")
        if isinstance(subtitle_list, list):
            for entry in subtitle_list:
                if not isinstance(entry, dict):
                    continue
                sub = entry.get("subtitle")
                if not isinstance(sub, dict):
                    continue
                body_text = str(sub.get("subtitle_body") or "")
                if body_text.strip():
                    doc = parse_lrc(body_text, source_provider=self.provider_id)
                    if doc.sync_level == SyncLevel.LINE:
                        return doc
        return None

    def _extract_plain(
        self, macro_calls: dict[str, Any]
    ) -> LyricsDocument | None:
        lyrics_body = self._extract_call_body(macro_calls, "track.lyrics.get")
        lyrics = lyrics_body.get("lyrics")
        if not isinstance(lyrics, dict):
            return None
        text = str(lyrics.get("lyrics_body") or "")
        if not text.strip():
            return None
        return parse_plain(text, source_provider=self.provider_id)

    @staticmethod
    def _extract_call_body(
        macro_calls: dict[str, Any], call_name: str
    ) -> dict[str, Any]:
        call = macro_calls.get(call_name)
        if not isinstance(call, dict):
            return {}
        message = call.get("message")
        if not isinstance(message, dict):
            return {}
        header = message.get("header") or {}
        if header.get("status_code") != 200:
            return {}
        body = message.get("body")
        return body if isinstance(body, dict) else {}

    def _api_get(
        self,
        endpoint: str,
        *,
        params: dict[str, Any],
        include_token: bool = True,
        allow_not_found: bool = False,
    ) -> dict[str, Any]:
        query_params: dict[str, Any] = {
            "app_id": self._app_id,
            "format": "json",
            **params,
        }
        if include_token:
            query_params["usertoken"] = self._get_token()

        url = f"{self._base_url}/{endpoint}"
        try:
            response = self._client.get(
                url, params=query_params, headers=self._headers
            )
        except httpx.HTTPError as exc:
            raise ProviderError(f"Musixmatch request failed: {exc}") from exc

        if response.status_code in (401, 402, 403, 429):
            with self._lock:
                self._token = None
            raise ProviderRateLimitError(
                f"Musixmatch rejected request with HTTP {response.status_code}."
            )
        if response.status_code == 404 and allow_not_found:
            return {}
        if response.status_code != 200:
            raise ProviderError(
                f"Musixmatch {endpoint} returned HTTP {response.status_code}."
            )

        data = response.json()
        message = data.get("message") if isinstance(data, dict) else None
        if not isinstance(message, dict):
            raise ProviderError("Musixmatch returned malformed JSON envelope.")

        header = message.get("header") or {}
        status_code = header.get("status_code")
        hint = str(header.get("hint") or "")

        if status_code in (401, 402, 429) or "captcha" in hint.lower():
            with self._lock:
                self._token = None
            raise ProviderRateLimitError(
                f"Musixmatch rate limited (status={status_code}, hint={hint or 'none'})."
            )
        if status_code == 404:
            return {}
        if status_code != 200:
            raise ProviderError(
                f"Musixmatch {endpoint} returned API status {status_code}."
            )

        body = message.get("body")
        return body if isinstance(body, dict) else {}
