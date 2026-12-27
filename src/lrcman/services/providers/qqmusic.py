"""QQ Music lyrics provider supporting QRC word sync (3DES decrypted) and LRC."""

from __future__ import annotations

import base64
import threading
from typing import Any

import httpx

from lrcman.core.models import (
    LyricsCandidate,
    LyricsDocument,
    SyncLevel,
    TrackQuery,
)
from lrcman.services.lyrics_parsers import parse_lrc, parse_plain, parse_qrc
from lrcman.services.providers.base import (
    LyricsProvider,
    ProviderCapability,
    ProviderError,
    ProviderRateLimitError,
)
from lrcman.services.providers.qrc_crypto import decrypt_qrc_hex

QQ_MUSICU_URL = "https://u.y.qq.com/cgi-bin/musicu.fcg"
QQ_SMARTBOX_URL = "https://c.y.qq.com/splcloud/fcgi-bin/smartbox_new.fcg"
QQ_LRC_URL = "https://c.y.qq.com/lyric/fcgi-bin/fcg_query_lyric_new.fcg"
QQ_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
    ),
    "Referer": "https://y.qq.com/",
}


def _decode_qq_text(raw: str) -> str:
    """Decode either an encrypted QRC hex payload or a base64-encoded lyric string."""
    cleaned = raw.strip()
    if not cleaned:
        return ""

    # Encrypted QRC payloads are uppercase/lowercase hex strings of 8-byte blocks.
    if len(cleaned) >= 16 and len(cleaned) % 16 == 0:
        try:
            return decrypt_qrc_hex(cleaned)
        except Exception:
            pass

    # Fallback: legacy base64-encoded text.
    try:
        decoded = base64.b64decode(cleaned, validate=True).decode(
            "utf-8-sig", errors="replace"
        )
        if decoded.strip():
            return decoded
    except Exception:
        pass

    return cleaned


class QQMusicProvider(LyricsProvider):
    """QQ Music provider supporting QRC (word), LRC (line), and plain lyrics."""

    provider_id = "qqmusic"
    display_name_key = "provider.qqmusic"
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
            headers=QQ_HEADERS,
            follow_redirects=True,
        )
        self._max_lyric_probes = max(1, max_lyric_probes)
        self._lock = threading.Lock()
        self._track_cache: dict[str, list[dict[str, Any]]] = {}
        self._qrc_cache: dict[str, dict[str, Any]] = {}
        self._lrc_cache: dict[str, dict[str, Any]] = {}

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

        songs = self._search_tracks(
            keyword,
            fallback_title=query.title.strip(),
            limit=max(limit, self._max_lyric_probes),
        )
        candidates: list[LyricsCandidate] = []
        probe_limit = min(limit, self._max_lyric_probes)

        for song in songs[:probe_limit]:
            song_mid = str(song.get("mid") or song.get("songmid") or "").strip()
            song_id = int(song.get("id") or song.get("songid") or 0)
            if not song_mid and not song_id:
                continue

            doc = self._resolve_document(song_mid, song_id, target_sync_level)
            if doc is None or doc.sync_level == SyncLevel.NONE:
                continue
            if target_sync_level is not None and doc.sync_level != target_sync_level:
                continue

            raw_singer = song.get("singer")
            if isinstance(raw_singer, str):
                singers = raw_singer
            elif isinstance(raw_singer, list):
                singers = ", ".join(
                    str(s.get("name", ""))
                    for s in raw_singer
                    if isinstance(s, dict) and s.get("name")
                )
            else:
                singers = ""
            album_obj = song.get("album")
            album = (
                str(album_obj.get("name", ""))
                if isinstance(album_obj, dict)
                else str(song.get("albumname") or "")
            )
            interval = song.get("interval")
            duration_ms = int(interval) * 1000 if interval else None

            candidates.append(
                LyricsCandidate(
                    provider_id=self.provider_id,
                    candidate_id=song_mid or str(song_id),
                    title=str(song.get("name") or song.get("songname") or ""),
                    artist=singers,
                    album=album,
                    duration_ms=duration_ms,
                    sync_level=doc.sync_level,
                    metadata={"song_mid": song_mid, "song_id": str(song_id)},
                    document=doc,
                )
            )
            if len(candidates) >= limit:
                break

        return candidates

    def fetch(self, candidate: LyricsCandidate) -> LyricsDocument:
        if candidate.document is not None:
            return candidate.document
        song_mid = candidate.metadata.get("song_mid") or candidate.candidate_id
        song_id = int(candidate.metadata.get("song_id") or 0)
        doc = self._resolve_document(song_mid, song_id, candidate.sync_level)
        if doc is not None:
            return doc
        return LyricsDocument(
            sync_level=SyncLevel.NONE,
            source_provider=self.provider_id,
        )

    def _search_tracks(
        self,
        keyword: str,
        *,
        fallback_title: str = "",
        limit: int,
    ) -> list[dict[str, Any]]:
        cache_key = f"{keyword.lower()}|{fallback_title.lower()}"
        with self._lock:
            cached = self._track_cache.get(cache_key)
        if cached is not None:
            return cached

        payload = {
            "comm": {"ct": 24, "cv": 0, "format": "json"},
            "req_1": {
                "module": "music.search.SearchCgiService",
                "method": "DoSearchForQQMusicDesktop",
                "param": {
                    "query": keyword,
                    "search_type": 0,
                    "page_num": 1,
                    "num_per_page": limit,
                    "remoteplace": "txt.yqq.song",
                },
            },
        }
        try:
            response = self._client.post(
                QQ_MUSICU_URL, json=payload, headers=QQ_HEADERS
            )
        except httpx.HTTPError as exc:
            raise ProviderError(f"QQ Music search failed: {exc}") from exc

        if response.status_code == 429:
            raise ProviderRateLimitError("QQ Music rate limit exceeded (HTTP 429).")
        if response.status_code != 200:
            raise ProviderError(
                f"QQ Music search returned HTTP {response.status_code}."
            )

        data = response.json()
        body = (
            ((data.get("req_1") or {}).get("data") or {}).get("body")
            if isinstance(data, dict)
            else None
        )
        songs = ((body or {}).get("song") or {}).get("list") or []
        parsed = [s for s in songs if isinstance(s, dict)]

        # Fallback to smartbox endpoint when desktop search returns empty results.
        if not parsed:
            parsed = self._search_smartbox(keyword)
        if not parsed and fallback_title and fallback_title.lower() != keyword.lower():
            parsed = self._search_smartbox(fallback_title)

        with self._lock:
            if len(self._track_cache) >= 64:
                self._track_cache.clear()
            self._track_cache[cache_key] = parsed
        return parsed

    def _search_smartbox(self, key: str) -> list[dict[str, Any]]:
        try:
            response = self._client.get(
                QQ_SMARTBOX_URL,
                params={"key": key, "format": "json"},
                headers=QQ_HEADERS,
            )
        except httpx.HTTPError:
            return []
        if response.status_code != 200:
            return []
        data = response.json()
        items = (
            (((data.get("data") or {}).get("song") or {}).get("itemlist") or [])
            if isinstance(data, dict)
            else []
        )
        return [item for item in items if isinstance(item, dict)]

    def _fetch_qrc_payload(self, song_mid: str, song_id: int) -> dict[str, Any]:
        cache_key = f"{song_mid}:{song_id}"
        with self._lock:
            cached = self._qrc_cache.get(cache_key)
        if cached is not None:
            return cached

        payload = {
            "comm": {
                "cv": 4747474,
                "ct": 24,
                "format": "json",
                "platform": "yqq.json",
                "needNewCode": 1,
            },
            "req_1": {
                "module": "music.musichallSong.PlayLyricInfo",
                "method": "GetPlayLyricInfo",
                "param": {
                    "songMID": song_mid,
                    "songID": song_id,
                    "crypt": 1,
                    "qrc": 1,
                    "trans": 1,
                    "roma": 1,
                },
            },
        }
        try:
            response = self._client.post(
                QQ_MUSICU_URL, json=payload, headers=QQ_HEADERS
            )
        except httpx.HTTPError as exc:
            raise ProviderError(f"QQ Music QRC fetch failed: {exc}") from exc

        if response.status_code == 429:
            raise ProviderRateLimitError("QQ Music rate limit exceeded (HTTP 429).")
        if response.status_code != 200:
            raise ProviderError(
                f"QQ Music QRC endpoint returned HTTP {response.status_code}."
            )

        data = response.json()
        lyric_data = (
            (data.get("req_1") or {}).get("data")
            if isinstance(data, dict)
            else None
        )
        result = lyric_data if isinstance(lyric_data, dict) else {}

        with self._lock:
            if len(self._qrc_cache) >= 128:
                self._qrc_cache.clear()
            self._qrc_cache[cache_key] = result
        return result

    def _fetch_lrc_payload(self, song_mid: str) -> dict[str, Any]:
        if not song_mid:
            return {}
        with self._lock:
            cached = self._lrc_cache.get(song_mid)
        if cached is not None:
            return cached

        try:
            response = self._client.get(
                QQ_LRC_URL,
                params={
                    "songmid": song_mid,
                    "format": "json",
                    "nobase64": 0,
                },
                headers=QQ_HEADERS,
            )
        except httpx.HTTPError as exc:
            raise ProviderError(f"QQ Music LRC fetch failed: {exc}") from exc

        if response.status_code == 429:
            raise ProviderRateLimitError("QQ Music rate limit exceeded (HTTP 429).")
        if response.status_code != 200:
            return {}

        data = response.json()
        result = data if isinstance(data, dict) else {}

        with self._lock:
            if len(self._lrc_cache) >= 128:
                self._lrc_cache.clear()
            self._lrc_cache[song_mid] = result
        return result

    def _resolve_document(
        self,
        song_mid: str,
        song_id: int,
        target_sync_level: SyncLevel | None,
    ) -> LyricsDocument | None:
        qrc_data = self._fetch_qrc_payload(song_mid, song_id)
        raw_lyric = str(qrc_data.get("lyric") or "")
        raw_trans = str(qrc_data.get("trans") or "")
        raw_roma = str(qrc_data.get("roma") or "")

        decoded_lyric = _decode_qq_text(raw_lyric) if raw_lyric else ""
        decoded_trans = _decode_qq_text(raw_trans) if raw_trans else ""
        decoded_roma = _decode_qq_text(raw_roma) if raw_roma else ""

        qrc_doc = (
            parse_qrc(
                decoded_lyric,
                translation_lrc=decoded_trans,
                romanization_lrc=decoded_roma,
                source_provider=self.provider_id,
            )
            if decoded_lyric
            else None
        )

        if target_sync_level == SyncLevel.WORD:
            if qrc_doc is not None and qrc_doc.sync_level == SyncLevel.WORD:
                return qrc_doc
            return None

        if target_sync_level == SyncLevel.LINE:
            if qrc_doc is not None and qrc_doc.sync_level == SyncLevel.LINE:
                return qrc_doc
            lrc_data = self._fetch_lrc_payload(song_mid)
            lrc_text = _decode_qq_text(str(lrc_data.get("lyric") or ""))
            trans_text = _decode_qq_text(str(lrc_data.get("trans") or ""))
            if lrc_text:
                lrc_doc = parse_lrc(
                    lrc_text,
                    translation_lrc=trans_text,
                    source_provider=self.provider_id,
                )
                if lrc_doc.sync_level == SyncLevel.LINE:
                    return lrc_doc
            return None

        if target_sync_level == SyncLevel.PLAIN:
            if qrc_doc is not None and qrc_doc.plain_text:
                return parse_plain(
                    qrc_doc.plain_text, source_provider=self.provider_id
                )
            lrc_data = self._fetch_lrc_payload(song_mid)
            lrc_text = _decode_qq_text(str(lrc_data.get("lyric") or ""))
            if lrc_text:
                parsed = parse_lrc(lrc_text, source_provider=self.provider_id)
                if parsed.plain_text:
                    return parse_plain(
                        parsed.plain_text, source_provider=self.provider_id
                    )
            return None

        # Unconstrained mode: prefer QRC (WORD/LINE) then legacy LRC endpoint.
        if qrc_doc is not None and qrc_doc.sync_level != SyncLevel.NONE:
            return qrc_doc

        lrc_data = self._fetch_lrc_payload(song_mid)
        lrc_text = _decode_qq_text(str(lrc_data.get("lyric") or ""))
        if lrc_text:
            return parse_lrc(lrc_text, source_provider=self.provider_id)
        return None
