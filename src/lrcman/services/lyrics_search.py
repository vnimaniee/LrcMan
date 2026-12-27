"""Concurrent multi-provider lyrics search with tiered sync-level fallback."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
import logging
from pathlib import Path
import re
import time

from lrcman.core.models import (
    AudioTrack,
    LyricsCandidate,
    LyricsDocument,
    SyncLevel,
    TrackQuery,
)
from lrcman.services.audio_metadata import read_audio_metadata, scan_audio_files
from lrcman.services.providers.base import (
    LyricsProvider,
    ProviderError,
    ProviderRateLimitError,
)
from lrcman.services.providers.factory import create_default_registry
from lrcman.services.providers.registry import ProviderRegistry

DEFAULT_FALLBACK_TIERS: tuple[SyncLevel, ...] = (
    SyncLevel.WORD,
    SyncLevel.LINE,
    SyncLevel.PLAIN,
)
STRONG_MATCH_DURATION_TOLERANCE_MS = 15_000

_NORM_RE = re.compile(r"[^\w\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]+")
_TOKEN_RE = re.compile(r"[\w\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]+")
_PAREN_RE = re.compile(r"[\(\[\{（【].*?[\)\]\}）】]")

logger = logging.getLogger(__name__)


def _norm_text(value: str) -> str:
    return _NORM_RE.sub("", value.lower())


def _base_title_norm(value: str) -> str:
    stripped = _PAREN_RE.sub(" ", value)
    return _norm_text(stripped)


def _tokens(value: str) -> set[str]:
    return {m.group(0).lower() for m in _TOKEN_RE.finditer(value)}


def candidate_match_tier(
    candidate: LyricsCandidate,
    query: TrackQuery,
) -> int:
    """Classify candidate relevance against query: 2=strong, 1=partial, 0=loose."""
    duration_ok = True
    if query.duration_ms is not None and candidate.duration_ms is not None:
        duration_ok = (
            abs(query.duration_ms - candidate.duration_ms)
            <= STRONG_MATCH_DURATION_TOLERANCE_MS
        )

    free_text = (query.query_text or "").strip()
    if free_text and not query.artist.strip():
        q_tokens = _tokens(free_text)
        if not q_tokens:
            return 0
        cand_combined = f"{candidate.title} {candidate.artist}"
        c_tokens = _tokens(cand_combined)
        c_norm = _norm_text(cand_combined)
        if all((tok in c_tokens or tok in c_norm) for tok in q_tokens):
            return 2 if duration_ok else 1
        if q_tokens & c_tokens:
            return 1
        return 0

    q_title = query.title.strip()
    q_artist = query.artist.strip()

    q_title_norm = _norm_text(q_title)
    q_title_base = _base_title_norm(q_title)
    c_title_norm = _norm_text(candidate.title)
    c_title_base = _base_title_norm(candidate.title)

    title_exact = bool(
        q_title_norm
        and c_title_norm
        and (
            q_title_norm == c_title_norm
            or (q_title_base and c_title_base and q_title_base == c_title_base)
        )
    )
    title_partial = bool(
        title_exact
        or (
            q_title_norm
            and c_title_norm
            and (
                q_title_norm in c_title_norm
                or c_title_norm in q_title_norm
                or bool(_tokens(q_title) & _tokens(candidate.title))
            )
        )
    )

    q_artist_norm = _norm_text(q_artist)
    c_artist_norm = _norm_text(candidate.artist)
    artist_match = bool(
        q_artist_norm
        and c_artist_norm
        and (
            q_artist_norm == c_artist_norm
            or q_artist_norm in c_artist_norm
            or c_artist_norm in q_artist_norm
            or bool(_tokens(q_artist) & _tokens(candidate.artist))
        )
    )

    if q_title and q_artist:
        if title_exact and artist_match and duration_ok:
            return 2
        if title_partial and artist_match:
            return 1
        if title_exact:
            return 1
        return 0
    if q_title:
        if title_exact and duration_ok:
            return 2
        return 1 if title_partial else 0
    if q_artist:
        return 2 if (artist_match and duration_ok) else 0
    return 1


def is_strong_match(candidate: LyricsCandidate, query: TrackQuery) -> bool:
    """Return True when candidate closely matches query title/artist/duration."""
    return candidate_match_tier(candidate, query) >= 2


@dataclass(frozen=True)
class ProviderSearchError:
    """Non-fatal error captured from an individual provider during search."""

    provider_id: str
    message: str
    is_rate_limited: bool = False
    sync_level: SyncLevel | None = None


@dataclass(frozen=True)
class SearchResponse:
    """Aggregated search output containing ranked candidates and isolated errors."""

    candidates: tuple[LyricsCandidate, ...]
    errors: tuple[ProviderSearchError, ...]
    matched_sync_level: SyncLevel = SyncLevel.NONE
    attempted_levels: tuple[SyncLevel, ...] = ()


@dataclass(frozen=True)
class TrackSearchResult:
    """Combined result of extracting audio metadata and searching for lyrics."""

    track: AudioTrack
    query: TrackQuery
    response: SearchResponse

    @property
    def best_candidate(self) -> LyricsCandidate | None:
        """Return the highest-ranked candidate if any were found."""
        return self.response.candidates[0] if self.response.candidates else None


class LyricsSearchService:
    """Unified multi-provider search API with WORD -> LINE -> PLAIN fallback."""

    def __init__(self, registry: ProviderRegistry, *, max_workers: int = 5) -> None:
        self._registry = registry
        self._max_workers = max(1, max_workers)

    @property
    def registry(self) -> ProviderRegistry:
        """Return the underlying provider registry."""
        return self._registry

    def clear_search_cache(self) -> None:
        """Clear in-memory search caches across all registered providers."""
        for provider in self._registry.list_providers(only_configured=False):
            provider.clear_search_cache()

    def close(self) -> None:
        """Close all registered providers."""
        for provider in self._registry.list_providers(only_configured=False):
            provider.close()

    def __enter__(self) -> LyricsSearchService:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def search(
        self,
        query: TrackQuery,
        *,
        provider_ids: Sequence[str] | None = None,
        per_provider_limit: int = 10,
        fallback_tiers: Sequence[SyncLevel] | None = DEFAULT_FALLBACK_TIERS,
    ) -> SearchResponse:
        """Search enabled providers using tiered fallback by default.

        With default fallback_tiers (WORD, LINE, PLAIN):
        1. Query all word-sync capable providers concurrently.
           If any WORD candidates are found, return them immediately.
        2. Otherwise query all line-sync capable providers concurrently.
           If any LINE candidates are found, return them immediately.
        3. Otherwise query all plain-text capable providers concurrently.

        Passing fallback_tiers=None queries all enabled providers in a single
        pass without filtering by sync tier.
        """
        providers = self._registry.list_providers(
            provider_ids=provider_ids,
            only_configured=True,
        )
        if not providers:
            logger.debug("Search skipped: no configured providers enabled.")
            return SearchResponse(candidates=(), errors=())

        started = time.perf_counter()
        tier_names = (
            [t.name for t in fallback_tiers]
            if fallback_tiers is not None
            else ["ALL"]
        )
        logger.debug(
            "Search start: title=%r artist=%r album=%r duration_ms=%s isrc=%r query_text=%r providers=%s tiers=%s",
            query.title,
            query.artist,
            query.album,
            query.duration_ms,
            query.isrc,
            query.query_text,
            [p.provider_id for p in providers],
            tier_names,
        )

        priority_map = {
            provider.provider_id: index for index, provider in enumerate(providers)
        }

        if fallback_tiers is None:
            collected, errors = self._query_providers(
                providers, query, per_provider_limit, target_sync_level=None
            )
            ranked = self._sort_candidates(collected, query, priority_map)
            matched = ranked[0].sync_level if ranked else SyncLevel.NONE
            errors.sort(key=lambda err: priority_map.get(err.provider_id, 999))
            elapsed_ms = int((time.perf_counter() - started) * 1000)
            logger.debug(
                "Search done (single-pass): candidates=%d matched=%s errors=%d elapsed_ms=%d",
                len(ranked),
                matched.name,
                len(errors),
                elapsed_ms,
            )
            return SearchResponse(
                candidates=tuple(ranked),
                errors=tuple(errors),
                matched_sync_level=matched,
                attempted_levels=(),
            )

        all_errors: list[ProviderSearchError] = []
        attempted: list[SyncLevel] = []
        accumulated: dict[tuple[str, str], LyricsCandidate] = {}

        for tier in fallback_tiers:
            attempted.append(tier)
            tier_providers = [
                p for p in providers if p.supports_sync_level(tier)
            ]
            if not tier_providers:
                logger.debug("Tier %s skipped: no capable providers.", tier.name)
                continue

            collected, tier_errors = self._query_providers(
                tier_providers, query, per_provider_limit, target_sync_level=tier
            )
            all_errors.extend(tier_errors)

            matching = [c for c in collected if c.sync_level == tier]
            strong_hits = 0
            for cand in matching:
                match_tier = candidate_match_tier(cand, query)
                if match_tier >= 2:
                    strong_hits += 1
                logger.debug(
                    "Tier %s candidate: provider=%s id=%s match_tier=%d title=%r artist=%r duration_ms=%s",
                    tier.name,
                    cand.provider_id,
                    cand.candidate_id,
                    match_tier,
                    cand.title,
                    cand.artist,
                    cand.duration_ms,
                )
                key = (cand.provider_id, cand.candidate_id)
                existing = accumulated.get(key)
                if existing is None or cand.sync_level > existing.sync_level:
                    accumulated[key] = cand

            # Stop early only when this tier yields a strong match for the query;
            # otherwise retain loose candidates and continue falling back to lower tiers.
            if strong_hits > 0:
                ranked = self._sort_candidates(
                    list(accumulated.values()), query, priority_map
                )
                deduped_errors = self._dedupe_errors(all_errors, priority_map)
                elapsed_ms = int((time.perf_counter() - started) * 1000)
                logger.debug(
                    "Search early-stop at %s: strong_hits=%d total_candidates=%d errors=%d elapsed_ms=%d",
                    tier.name,
                    strong_hits,
                    len(ranked),
                    len(deduped_errors),
                    elapsed_ms,
                )
                return SearchResponse(
                    candidates=tuple(ranked),
                    errors=tuple(deduped_errors),
                    matched_sync_level=tier,
                    attempted_levels=tuple(attempted),
                )

            logger.debug(
                "Tier %s had no strong match (matching=%d); continuing fallback.",
                tier.name,
                len(matching),
            )

        ranked = self._sort_candidates(
            list(accumulated.values()), query, priority_map
        )
        matched_level = ranked[0].sync_level if ranked else SyncLevel.NONE
        deduped_errors = self._dedupe_errors(all_errors, priority_map)
        elapsed_ms = int((time.perf_counter() - started) * 1000)
        logger.debug(
            "Search done (fallback exhausted): candidates=%d matched=%s attempted=%s errors=%d elapsed_ms=%d",
            len(ranked),
            matched_level.name,
            [t.name for t in attempted],
            len(deduped_errors),
            elapsed_ms,
        )
        return SearchResponse(
            candidates=tuple(ranked),
            errors=tuple(deduped_errors),
            matched_sync_level=matched_level,
            attempted_levels=tuple(attempted),
        )

    def fetch(self, candidate: LyricsCandidate) -> LyricsDocument:
        """Return the candidate's embedded document or fetch it from its provider."""
        if candidate.document is not None:
            logger.debug(
                "Fetch inline document: provider=%s id=%s sync=%s lines=%d",
                candidate.provider_id,
                candidate.candidate_id,
                candidate.document.sync_level.name,
                len(candidate.document.lines),
            )
            return candidate.document
        provider = self._registry.get(candidate.provider_id)
        if provider is None:
            raise ProviderError(
                f"No registered provider found for '{candidate.provider_id}'."
            )
        started = time.perf_counter()
        doc = provider.fetch(candidate)
        elapsed_ms = int((time.perf_counter() - started) * 1000)
        logger.debug(
            "Fetched document: provider=%s id=%s sync=%s lines=%d elapsed_ms=%d",
            candidate.provider_id,
            candidate.candidate_id,
            doc.sync_level.name,
            len(doc.lines),
            elapsed_ms,
        )
        return doc

    def search_for_track(
        self,
        track: AudioTrack,
        *,
        provider_ids: Sequence[str] | None = None,
        per_provider_limit: int = 10,
        fallback_tiers: Sequence[SyncLevel] | None = DEFAULT_FALLBACK_TIERS,
    ) -> TrackSearchResult:
        """Search lyrics automatically from a previously extracted AudioTrack."""
        query = track.to_query()
        response = self.search(
            query,
            provider_ids=provider_ids,
            per_provider_limit=per_provider_limit,
            fallback_tiers=fallback_tiers,
        )
        return TrackSearchResult(track=track, query=query, response=response)

    def search_for_file(
        self,
        audio_path: str | Path,
        *,
        provider_ids: Sequence[str] | None = None,
        per_provider_limit: int = 10,
        fallback_tiers: Sequence[SyncLevel] | None = DEFAULT_FALLBACK_TIERS,
    ) -> TrackSearchResult:
        """Extract metadata from an audio file and automatically search lyrics."""
        track = read_audio_metadata(audio_path)
        return self.search_for_track(
            track,
            provider_ids=provider_ids,
            per_provider_limit=per_provider_limit,
            fallback_tiers=fallback_tiers,
        )

    def search_for_files(
        self,
        paths: Iterable[str | Path],
        *,
        recursive: bool = True,
        provider_ids: Sequence[str] | None = None,
        per_provider_limit: int = 10,
        fallback_tiers: Sequence[SyncLevel] | None = DEFAULT_FALLBACK_TIERS,
    ) -> list[TrackSearchResult]:
        """Scan files/directories for supported audio tracks and search each one."""
        audio_files = scan_audio_files(paths, recursive=recursive)
        return [
            self.search_for_file(
                audio_file,
                provider_ids=provider_ids,
                per_provider_limit=per_provider_limit,
                fallback_tiers=fallback_tiers,
            )
            for audio_file in audio_files
        ]

    def _query_providers(
        self,
        providers: Sequence[LyricsProvider],
        query: TrackQuery,
        per_provider_limit: int,
        *,
        target_sync_level: SyncLevel | None,
    ) -> tuple[list[LyricsCandidate], list[ProviderSearchError]]:
        collected: list[LyricsCandidate] = []
        errors: list[ProviderSearchError] = []

        worker_count = min(self._max_workers, len(providers))
        with ThreadPoolExecutor(max_workers=worker_count) as executor:
            future_to_provider = {
                executor.submit(
                    self._search_single,
                    provider,
                    query,
                    per_provider_limit,
                    target_sync_level,
                ): provider
                for provider in providers
            }
            for future in as_completed(future_to_provider):
                provider = future_to_provider[future]
                try:
                    items, elapsed_ms = future.result()
                    logger.debug(
                        "Provider search ok: provider=%s tier=%s results=%d elapsed_ms=%d",
                        provider.provider_id,
                        target_sync_level.name if target_sync_level else "ALL",
                        len(items),
                        elapsed_ms,
                    )
                    collected.extend(items)
                except ProviderRateLimitError as exc:
                    logger.warning(
                        "Provider rate-limited: provider=%s tier=%s error=%s",
                        provider.provider_id,
                        target_sync_level.name if target_sync_level else "ALL",
                        exc,
                    )
                    errors.append(
                        ProviderSearchError(
                            provider_id=provider.provider_id,
                            message=str(exc),
                            is_rate_limited=True,
                            sync_level=target_sync_level,
                        )
                    )
                except Exception as exc:
                    logger.warning(
                        "Provider search failed: provider=%s tier=%s error=%s",
                        provider.provider_id,
                        target_sync_level.name if target_sync_level else "ALL",
                        exc,
                    )
                    errors.append(
                        ProviderSearchError(
                            provider_id=provider.provider_id,
                            message=str(exc),
                            is_rate_limited=False,
                            sync_level=target_sync_level,
                        )
                    )
        return collected, errors

    @staticmethod
    def _search_single(
        provider: LyricsProvider,
        query: TrackQuery,
        limit: int,
        target_sync_level: SyncLevel | None,
    ) -> tuple[list[LyricsCandidate], int]:
        started = time.perf_counter()
        results = provider.search(
            query,
            limit=limit,
            target_sync_level=target_sync_level,
        )
        elapsed_ms = int((time.perf_counter() - started) * 1000)
        return results, elapsed_ms

    @staticmethod
    def _sort_candidates(
        candidates: list[LyricsCandidate],
        query: TrackQuery,
        priority_map: dict[str, int],
    ) -> list[LyricsCandidate]:
        return sorted(
            candidates,
            key=lambda candidate: LyricsSearchService._rank_key(
                candidate, query, priority_map
            ),
        )

    @staticmethod
    def _dedupe_errors(
        errors: list[ProviderSearchError],
        priority_map: dict[str, int],
    ) -> list[ProviderSearchError]:
        # Keep the first error per provider_id + message to avoid noisy repeats across tiers.
        seen: set[tuple[str, str]] = set()
        unique: list[ProviderSearchError] = []
        for err in errors:
            key = (err.provider_id, err.message)
            if key in seen:
                continue
            seen.add(key)
            unique.append(err)
        unique.sort(key=lambda err: priority_map.get(err.provider_id, 999))
        return unique

    @staticmethod
    def _rank_key(
        candidate: LyricsCandidate,
        query: TrackQuery,
        priority_map: dict[str, int],
    ) -> tuple[int, int, int, int]:
        # Prefer strong/exact query matches above loose/unrelated candidates,
        # then prefer higher sync granularity (WORD > LINE > PLAIN > NONE).
        match_rank = -candidate_match_tier(candidate, query)
        sync_rank = -int(candidate.sync_level)

        # Break ties using duration proximity when both query and candidate provide it.
        if query.duration_ms is not None and candidate.duration_ms is not None:
            duration_diff = abs(query.duration_ms - candidate.duration_ms)
        else:
            duration_diff = 10**9

        provider_rank = priority_map.get(candidate.provider_id, 999)
        return (match_rank, sync_rank, duration_diff, provider_rank)


def create_default_lyrics_service(
    *,
    timeout: float = 10.0,
    max_workers: int = 5,
) -> LyricsSearchService:
    """Create the unified LyricsSearchService backed by all 5 primary providers."""
    registry = create_default_registry(timeout=timeout)
    return LyricsSearchService(registry, max_workers=max_workers)
