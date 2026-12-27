"""Unit tests for debug logging configuration, file output, and cleanup."""

from __future__ import annotations

import logging
from pathlib import Path

from lrcman.core.logging_config import (
    clear_log_file,
    configure_logging,
    get_active_log_file,
    is_debug_logging_enabled,
    shutdown_logging,
)
from lrcman.core.models import LyricsCandidate, SyncLevel, TrackQuery
from lrcman.services.lyrics_search import LyricsSearchService
from lrcman.services.providers.base import LyricsProvider, ProviderCapability
from lrcman.services.providers.registry import ProviderRegistry


class _StubProvider(LyricsProvider):
    provider_id = "stub"
    display_name_key = "provider.lrclib"
    capabilities = ProviderCapability(
        supports_word_sync=True,
        supports_line_sync=True,
        supports_plain=True,
    )

    def search(
        self,
        query: TrackQuery,
        *,
        limit: int = 10,
        target_sync_level: SyncLevel | None = None,
    ) -> list[LyricsCandidate]:
        return [
            LyricsCandidate(
                provider_id=self.provider_id,
                candidate_id="1",
                title=query.title or "Demo",
                artist=query.artist or "Artist",
                sync_level=target_sync_level or SyncLevel.WORD,
            )
        ]

    def fetch(self, candidate: LyricsCandidate):
        raise NotImplementedError


def test_configure_logging_writes_search_debug_records_and_clears(
    tmp_path: Path,
) -> None:
    log_path = tmp_path / "logs" / "debug.log"
    try:
        written = configure_logging(True, log_file=log_path, console=False)
        assert written == log_path
        assert is_debug_logging_enabled() is True
        assert get_active_log_file() == log_path

        service = LyricsSearchService(ProviderRegistry([_StubProvider()]))
        service.search(TrackQuery(title="Idol", artist="YOASOBI"))

        content = log_path.read_text(encoding="utf-8")
        assert "Debug logging enabled" in content
        assert "Search start:" in content
        assert "Tier WORD candidate:" in content
        assert "Search early-stop at WORD:" in content

        clear_log_file(log_path)
        cleared = log_path.read_text(encoding="utf-8")
        assert "Search start:" not in cleared
        assert "Debug logging enabled" in cleared

        assert configure_logging(False, log_file=log_path) is None
        assert is_debug_logging_enabled() is False
        assert logging.getLogger("lrcman").level == logging.WARNING
    finally:
        shutdown_logging()
