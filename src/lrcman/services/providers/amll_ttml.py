"""AMLL TTML DB open-source syllable/word-level lyrics provider."""

from __future__ import annotations

from dataclasses import dataclass
import json
import re
import threading

import httpx

from lrcman.core.models import (
    LyricsCandidate,
    LyricsDocument,
    SyncLevel,
    TrackQuery,
)
from lrcman.services.lyrics_parsers import parse_ttml
from lrcman.services.providers.base import (
    LyricsProvider,
    ProviderCapability,
    ProviderError,
    ProviderRateLimitError,
)

AMLL_RAW_BASE_URL = (
    "https://raw.githubusercontent.com/amll-dev/amll-ttml-db/refs/heads/main"
)
AMLL_INDEX_URL = f"{AMLL_RAW_BASE_URL}/metadata/raw-lyrics-index.jsonl"
AMLL_LYRICS_PREFIX = f"{AMLL_RAW_BASE_URL}/raw-lyrics"

_NORMALIZE_RE = re.compile(r"[^\w\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]+")


def _normalize_text(value: str) -> str:
    """Lowercase and strip punctuation/whitespace for fuzzy track comparison."""
    return _NORMALIZE_RE.sub("", value.lower())


@dataclass(frozen=True)
class _AmllIndexEntry:
    raw_file: str
    title: str
    artist: str
    album: str
    norm_title: str
    norm_artist: str


class AmllTtmlProvider(LyricsProvider):
    """Word/syllable-synced TTML provider backed by amll-dev/amll-ttml-db."""

    provider_id = "amll_ttml"
    display_name_key = "provider.amll_ttml"
    capabilities = ProviderCapability(
        supports_word_sync=True,
        supports_line_sync=False,
        supports_plain=False,
        requires_credentials=False,
    )

    def __init__(
        self,
        *,
        http_client: httpx.Client | None = None,
        index_url: str = AMLL_INDEX_URL,
        lyrics_base_url: str = AMLL_LYRICS_PREFIX,
        timeout: float = 15.0,
    ) -> None:
        self._owns_client = http_client is None
        self._client = http_client or httpx.Client(
            timeout=timeout,
            follow_redirects=True,
        )
        self._index_url = index_url
        self._lyrics_base_url = lyrics_base_url.rstrip("/")
        self._lock = threading.Lock()
        self._index: list[_AmllIndexEntry] | None = None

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
        # AMLL TTML DB only supplies word/syllable-level synced TTML lyrics.
        if target_sync_level is not None and target_sync_level != SyncLevel.WORD:
            return []

        raw_free = (query.query_text or "").strip()
        norm_title = _normalize_text(query.title)
        norm_artist = _normalize_text(query.artist)
        norm_free = _normalize_text(raw_free)
        if not norm_title and not norm_artist and not norm_free:
            return []

        entries = self._load_index()
        scored: list[tuple[int, int, _AmllIndexEntry]] = []

        for idx, entry in enumerate(entries):
            if norm_free and not norm_artist:
                score = self._score_free_text(entry, norm_free)
            else:
                score = self._score_match(entry, norm_title, norm_artist)
            if score > 0:
                # Higher index in raw-lyrics-index.jsonl means newer submission.
                scored.append((score, idx, entry))

        scored.sort(key=lambda item: (-item[0], -item[1]))

        candidates: list[LyricsCandidate] = []
        seen_files: set[str] = set()
        for _, _, entry in scored:
            if entry.raw_file in seen_files:
                continue
            seen_files.add(entry.raw_file)
            candidates.append(
                LyricsCandidate(
                    provider_id=self.provider_id,
                    candidate_id=entry.raw_file,
                    title=entry.title,
                    artist=entry.artist,
                    album=entry.album,
                    duration_ms=None,
                    sync_level=SyncLevel.WORD,
                    metadata={"raw_lyric_file": entry.raw_file},
                )
            )
            if len(candidates) >= limit:
                break

        return candidates

    def fetch(self, candidate: LyricsCandidate) -> LyricsDocument:
        if candidate.document is not None:
            return candidate.document

        raw_file = candidate.metadata.get("raw_lyric_file") or candidate.candidate_id
        url = f"{self._lyrics_base_url}/{raw_file}"
        try:
            response = self._client.get(url)
        except httpx.HTTPError as exc:
            raise ProviderError(f"AMLL TTML download failed: {exc}") from exc

        if response.status_code == 429:
            raise ProviderRateLimitError("GitHub raw rate limit exceeded (HTTP 429).")
        if response.status_code != 200:
            raise ProviderError(
                f"AMLL TTML fetch failed for '{raw_file}' (HTTP {response.status_code})."
            )

        return parse_ttml(response.text, source_provider=self.provider_id)

    def _load_index(self) -> list[_AmllIndexEntry]:
        with self._lock:
            if self._index is not None:
                return self._index

        try:
            response = self._client.get(self._index_url)
        except httpx.HTTPError as exc:
            raise ProviderError(f"AMLL index fetch failed: {exc}") from exc

        if response.status_code == 429:
            raise ProviderRateLimitError("GitHub raw rate limit exceeded (HTTP 429).")
        if response.status_code != 200:
            raise ProviderError(
                f"AMLL index returned HTTP {response.status_code}."
            )

        parsed: list[_AmllIndexEntry] = []
        for raw_line in response.text.splitlines():
            line = raw_line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(obj, dict):
                continue
            raw_file = str(obj.get("rawLyricFile") or "").strip()
            if not raw_file:
                continue

            meta_map: dict[str, list[str]] = {}
            for pair in obj.get("metadata") or []:
                if (
                    isinstance(pair, list)
                    and len(pair) == 2
                    and isinstance(pair[0], str)
                    and isinstance(pair[1], list)
                ):
                    meta_map[pair[0]] = [str(v) for v in pair[1] if v]

            titles = meta_map.get("musicName", [])
            artists = meta_map.get("artists", [])
            albums = meta_map.get("album", [])
            title = titles[0] if titles else ""
            artist = ", ".join(artists)
            album = albums[0] if albums else ""
            if not title:
                continue

            parsed.append(
                _AmllIndexEntry(
                    raw_file=raw_file,
                    title=title,
                    artist=artist,
                    album=album,
                    norm_title=_normalize_text(title),
                    norm_artist=_normalize_text(artist),
                )
            )

        with self._lock:
            self._index = parsed
        return parsed

    @staticmethod
    def _score_free_text(entry: _AmllIndexEntry, norm_query: str) -> int:
        if not entry.norm_title:
            return 0
        # Exact match on combined artist+title or title+artist.
        if entry.norm_artist:
            if (
                norm_query == f"{entry.norm_artist}{entry.norm_title}"
                or norm_query == f"{entry.norm_title}{entry.norm_artist}"
            ):
                return 220
            if (
                entry.norm_title in norm_query
                and entry.norm_artist in norm_query
            ):
                return 190
        if entry.norm_title == norm_query:
            return 120
        if len(norm_query) >= 2 and norm_query in entry.norm_title:
            return 60
        return 0

    @staticmethod
    def _score_match(
        entry: _AmllIndexEntry,
        norm_title: str,
        norm_artist: str,
    ) -> int:
        if norm_title:
            if entry.norm_title == norm_title:
                title_score = 100
            elif norm_title in entry.norm_title or entry.norm_title in norm_title:
                title_score = 60
            else:
                return 0
        else:
            title_score = 0

        if not norm_artist:
            return title_score

        if entry.norm_artist == norm_artist:
            return title_score + 100
        if norm_artist in entry.norm_artist or entry.norm_artist in norm_artist:
            return title_score + 60
        return 0
