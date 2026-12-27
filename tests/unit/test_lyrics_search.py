"""Unit tests for the extensible lyrics provider registry and tiered fallback API."""

from __future__ import annotations

import pytest

from lrcman.core.models import (
    LyricsCandidate,
    LyricsDocument,
    LyricsLine,
    LyricsWord,
    SyncLevel,
    TrackQuery,
)
from lrcman.services.lyrics_search import LyricsSearchService
from lrcman.services.providers.base import (
    LyricsProvider,
    ProviderCapability,
    ProviderError,
    ProviderRateLimitError,
)
from lrcman.services.providers.registry import ProviderRegistry


class _StubProvider(LyricsProvider):
    """Minimal in-memory provider tracking queried sync levels."""

    def __init__(
        self,
        provider_id: str,
        candidates: list[LyricsCandidate] | None = None,
        document: LyricsDocument | None = None,
        error: Exception | None = None,
        *,
        supports_word_sync: bool = True,
        supports_line_sync: bool = True,
        supports_plain: bool = True,
        requires_credentials: bool = False,
        configured: bool = True,
    ) -> None:
        self.provider_id = provider_id
        self.display_name_key = f"provider.{provider_id}"
        self.capabilities = ProviderCapability(
            supports_word_sync=supports_word_sync,
            supports_line_sync=supports_line_sync,
            supports_plain=supports_plain,
            requires_credentials=requires_credentials,
        )
        self._candidates = candidates or []
        self._document = document
        self._error = error
        self._configured = configured
        self.fetch_calls = 0
        self.searched_levels: list[SyncLevel | None] = []

    def is_configured(self) -> bool:
        return self._configured

    def search(
        self,
        query: TrackQuery,
        *,
        limit: int = 10,
        target_sync_level: SyncLevel | None = None,
    ) -> list[LyricsCandidate]:
        self.searched_levels.append(target_sync_level)
        if self._error is not None:
            raise self._error
        if target_sync_level is None:
            return self._candidates[:limit]
        return [
            c for c in self._candidates if c.sync_level == target_sync_level
        ][:limit]

    def fetch(self, candidate: LyricsCandidate) -> LyricsDocument:
        self.fetch_calls += 1
        if self._document is None:
            raise ProviderError("No document configured.")
        return self._document


def test_registry_supports_dynamic_provider_registration_and_filtering() -> None:
    p1 = _StubProvider("lrclib")
    p2 = _StubProvider("apple_music", requires_credentials=True, configured=False)
    p3 = _StubProvider("custom_future")

    registry = ProviderRegistry([p1, p2])
    registry.register(p3)

    assert [p.provider_id for p in registry.list_providers()] == [
        "lrclib",
        "custom_future",
    ]
    assert [
        p.provider_id for p in registry.list_providers(only_configured=False)
    ] == ["lrclib", "apple_music", "custom_future"]
    assert [
        p.provider_id for p in registry.list_providers(["custom_future", "lrclib"])
    ] == ["custom_future", "lrclib"]

    with pytest.raises(ValueError):
        registry.register(_StubProvider("lrclib"))

    registry.unregister("custom_future")
    assert registry.get("custom_future") is None


def test_tiered_fallback_stops_at_word_when_found() -> None:
    word_qq = LyricsCandidate(
        provider_id="qqmusic",
        candidate_id="q1",
        title="Song",
        artist="Artist",
        duration_ms=200_100,
        sync_level=SyncLevel.WORD,
    )
    word_netease = LyricsCandidate(
        provider_id="netease",
        candidate_id="n1",
        title="Song (Live)",
        artist="Artist",
        duration_ms=240_000,
        sync_level=SyncLevel.WORD,
    )
    line_lrclib = LyricsCandidate(
        provider_id="lrclib",
        candidate_id="l1",
        title="Song",
        artist="Artist",
        duration_ms=200_000,
        sync_level=SyncLevel.LINE,
    )

    p_lrclib = _StubProvider("lrclib", candidates=[line_lrclib])
    p_amll = _StubProvider(
        "amll_ttml",
        supports_word_sync=True,
        supports_line_sync=False,
        supports_plain=False,
    )
    p_netease = _StubProvider("netease", candidates=[word_netease])
    p_qq = _StubProvider("qqmusic", candidates=[word_qq])
    p_mxm = _StubProvider(
        "musixmatch", error=ProviderRateLimitError("HTTP 401 captcha")
    )

    service = LyricsSearchService(
        ProviderRegistry([p_lrclib, p_amll, p_netease, p_qq, p_mxm])
    )
    response = service.search(
        TrackQuery(title="Song", artist="Artist", duration_ms=200_000)
    )

    assert response.matched_sync_level == SyncLevel.WORD
    assert response.attempted_levels == (SyncLevel.WORD,)
    # Closest duration match ranks first among WORD candidates.
    assert [c.candidate_id for c in response.candidates] == ["q1", "n1"]
    # All 5 providers were probed for WORD, and none were probed for LINE/PLAIN.
    for provider in (p_lrclib, p_amll, p_netease, p_qq, p_mxm):
        assert provider.searched_levels == [SyncLevel.WORD]
    assert len(response.errors) == 1
    assert response.errors[0].provider_id == "musixmatch"
    assert response.errors[0].is_rate_limited is True


def test_tiered_fallback_falls_back_to_line_then_stops() -> None:
    line_lrclib = LyricsCandidate(
        provider_id="lrclib",
        candidate_id="l1",
        title="Song",
        artist="Artist",
        sync_level=SyncLevel.LINE,
    )
    plain_netease = LyricsCandidate(
        provider_id="netease",
        candidate_id="n1",
        title="Song",
        artist="Artist",
        sync_level=SyncLevel.PLAIN,
    )

    p_lrclib = _StubProvider("lrclib", candidates=[line_lrclib])
    p_amll = _StubProvider(
        "amll_ttml",
        supports_word_sync=True,
        supports_line_sync=False,
        supports_plain=False,
    )
    p_netease = _StubProvider("netease", candidates=[plain_netease])

    service = LyricsSearchService(ProviderRegistry([p_lrclib, p_amll, p_netease]))
    response = service.search(TrackQuery(title="Song", artist="Artist"))

    assert response.matched_sync_level == SyncLevel.LINE
    assert response.attempted_levels == (SyncLevel.WORD, SyncLevel.LINE)
    assert [c.candidate_id for c in response.candidates] == ["l1"]
    # Word-only provider is skipped during LINE tier.
    assert p_amll.searched_levels == [SyncLevel.WORD]
    assert p_lrclib.searched_levels == [SyncLevel.WORD, SyncLevel.LINE]
    assert p_netease.searched_levels == [SyncLevel.WORD, SyncLevel.LINE]


def test_tiered_fallback_reaches_plain_when_no_synced_lyrics_exist() -> None:
    plain_candidate = LyricsCandidate(
        provider_id="lrclib",
        candidate_id="p1",
        title="Rare Song",
        artist="Indie Artist",
        sync_level=SyncLevel.PLAIN,
    )
    p_lrclib = _StubProvider("lrclib", candidates=[plain_candidate])
    p_netease = _StubProvider("netease", candidates=[])

    service = LyricsSearchService(ProviderRegistry([p_lrclib, p_netease]))
    response = service.search(TrackQuery(title="Rare Song", artist="Indie Artist"))

    assert response.matched_sync_level == SyncLevel.PLAIN
    assert response.attempted_levels == (
        SyncLevel.WORD,
        SyncLevel.LINE,
        SyncLevel.PLAIN,
    )
    assert [c.candidate_id for c in response.candidates] == ["p1"]


def test_loose_word_candidate_does_not_block_fallback_to_exact_line_or_plain() -> None:
    unrelated_word = LyricsCandidate(
        provider_id="netease",
        candidate_id="wrong-word",
        title="Completely Different Song",
        artist="Other Singer",
        duration_ms=200_000,
        sync_level=SyncLevel.WORD,
    )
    mismatched_duration_word = LyricsCandidate(
        provider_id="qqmusic",
        candidate_id="wrong-dur-word",
        title="Target Song",
        artist="Target Artist",
        duration_ms=260_000,  # 60s off from 200s query duration
        sync_level=SyncLevel.WORD,
    )
    exact_line = LyricsCandidate(
        provider_id="lrclib",
        candidate_id="exact-line",
        title="Target Song",
        artist="Target Artist",
        duration_ms=200_500,
        sync_level=SyncLevel.LINE,
    )

    p_lrclib = _StubProvider("lrclib", candidates=[exact_line])
    p_netease = _StubProvider("netease", candidates=[unrelated_word])
    p_qq = _StubProvider("qqmusic", candidates=[mismatched_duration_word])

    service = LyricsSearchService(ProviderRegistry([p_lrclib, p_netease, p_qq]))
    response = service.search(
        TrackQuery(title="Target Song", artist="Target Artist", duration_ms=200_000)
    )

    # WORD had no strong match, so fallback continued to LINE and stopped there.
    assert response.attempted_levels == (SyncLevel.WORD, SyncLevel.LINE)
    assert response.matched_sync_level == SyncLevel.LINE
    # Exact LINE match ranks first, followed by partial WORD, then unrelated WORD.
    assert [c.candidate_id for c in response.candidates] == [
        "exact-line",
        "wrong-dur-word",
        "wrong-word",
    ]


def test_loose_word_and_line_continue_all_the_way_to_plain() -> None:
    unrelated_word = LyricsCandidate(
        provider_id="netease",
        candidate_id="w-loose",
        title="Random Track",
        artist="Someone",
        sync_level=SyncLevel.WORD,
    )
    exact_plain = LyricsCandidate(
        provider_id="lrclib",
        candidate_id="p-exact",
        title="Target Song",
        artist="Target Artist",
        sync_level=SyncLevel.PLAIN,
    )

    service = LyricsSearchService(
        ProviderRegistry(
            [
                _StubProvider("lrclib", candidates=[exact_plain]),
                _StubProvider("netease", candidates=[unrelated_word]),
            ]
        )
    )
    response = service.search(
        TrackQuery(title="Target Song", artist="Target Artist")
    )

    assert response.attempted_levels == (
        SyncLevel.WORD,
        SyncLevel.LINE,
        SyncLevel.PLAIN,
    )
    assert response.matched_sync_level == SyncLevel.PLAIN
    assert [c.candidate_id for c in response.candidates] == ["p-exact", "w-loose"]


def test_single_pass_mode_returns_all_levels_sorted() -> None:
    plain_c = LyricsCandidate(
        provider_id="lrclib",
        candidate_id="1",
        title="Song",
        artist="Artist",
        sync_level=SyncLevel.PLAIN,
    )
    line_c = LyricsCandidate(
        provider_id="lrclib",
        candidate_id="2",
        title="Song",
        artist="Artist",
        sync_level=SyncLevel.LINE,
    )
    word_c = LyricsCandidate(
        provider_id="qqmusic",
        candidate_id="3",
        title="Song",
        artist="Artist",
        sync_level=SyncLevel.WORD,
    )

    service = LyricsSearchService(
        ProviderRegistry(
            [
                _StubProvider("lrclib", candidates=[plain_c, line_c]),
                _StubProvider("qqmusic", candidates=[word_c]),
            ]
        )
    )
    response = service.search(
        TrackQuery(title="Song", artist="Artist"),
        fallback_tiers=None,
    )
    assert [c.candidate_id for c in response.candidates] == ["3", "2", "1"]
    assert response.matched_sync_level == SyncLevel.WORD


def test_fetch_returns_inline_document_or_fetches_lazily() -> None:
    word_doc = LyricsDocument(
        sync_level=SyncLevel.WORD,
        lines=(
            LyricsLine(
                text="Hello world",
                start_ms=1000,
                end_ms=2000,
                words=(
                    LyricsWord(start_ms=1000, end_ms=1500, text="Hello"),
                    LyricsWord(start_ms=1500, end_ms=2000, text="world"),
                ),
            ),
        ),
        source_provider="amll_ttml",
        raw_format="ttml",
    )
    provider = _StubProvider("amll_ttml", document=word_doc)
    service = LyricsSearchService(ProviderRegistry([provider]))

    inline_candidate = LyricsCandidate(
        provider_id="amll_ttml",
        candidate_id="inline-1",
        title="Song",
        artist="Artist",
        sync_level=SyncLevel.WORD,
        document=word_doc,
    )
    assert service.fetch(inline_candidate) is word_doc
    assert provider.fetch_calls == 0

    lazy_candidate = LyricsCandidate(
        provider_id="amll_ttml",
        candidate_id="lazy-1",
        title="Song",
        artist="Artist",
        sync_level=SyncLevel.WORD,
    )
    fetched = service.fetch(lazy_candidate)
    assert fetched is word_doc
    assert fetched.lines[0].has_word_sync is True
    assert provider.fetch_calls == 1
