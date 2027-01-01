"""Background Qt thread-pool workers keeping the GUI responsive during long jobs."""

from __future__ import annotations

from collections.abc import Sequence
import logging
from pathlib import Path

from PySide6.QtCore import QObject, QRunnable, Signal

from lrcman.core.models import (
    AudioTrack,
    LyricsCandidate,
    LyricsDocument,
    SyncLevel,
    TrackQuery,
)
from lrcman.services.alignment.base import (
    AlignmentCancelled,
    AlignmentEngine,
    AlignmentError,
    AlignmentTask,
)
from lrcman.services.alignment.word_sync import WordSyncService
from lrcman.services.lyrics_search import (
    DEFAULT_FALLBACK_TIERS,
    LyricsSearchService,
    SearchResponse,
)

logger = logging.getLogger(__name__)


class _SearchSignals(QObject):
    finished = Signal(int, object, object)  # request_id, track_path, SearchResponse
    failed = Signal(int, object, str)  # request_id, track_path, error_message


class SearchWorker(QRunnable):
    """Runs a tiered lyrics search for a single track query off the UI thread."""

    def __init__(
        self,
        request_id: int,
        track_path: Path | None,
        service: LyricsSearchService,
        query: TrackQuery,
        provider_ids: Sequence[str],
        *,
        fallback_tiers: Sequence[SyncLevel] | None = DEFAULT_FALLBACK_TIERS,
        clear_cache: bool = True,
    ) -> None:
        super().__init__()
        self._request_id = request_id
        self._track_path = track_path
        self._service = service
        self._query = query
        self._provider_ids = list(provider_ids)
        self._fallback_tiers = fallback_tiers
        self._clear_cache = clear_cache
        self.signals = _SearchSignals()

    def run(self) -> None:
        try:
            if self._clear_cache:
                self._service.clear_search_cache()
            response: SearchResponse = self._service.search(
                self._query,
                provider_ids=self._provider_ids,
                fallback_tiers=self._fallback_tiers,
            )
            self.signals.finished.emit(self._request_id, self._track_path, response)
        except Exception as exc:
            logger.exception(
                "SearchWorker failed (req_id=%d, track=%s)",
                self._request_id,
                self._track_path,
            )
            self.signals.failed.emit(self._request_id, self._track_path, str(exc))


class _BatchSignals(QObject):
    progress = Signal(int, int, int, str)  # request_id, current, total, title
    track_done = Signal(int, object, object)  # request_id, track_path, SearchResponse
    track_failed = Signal(int, object, str)  # request_id, track_path, error_message
    finished = Signal(int, int)  # request_id, total


class BatchSearchWorker(QRunnable):
    """Searches lyrics sequentially across multiple tracks off the UI thread."""

    def __init__(
        self,
        request_id: int,
        track_queries: Sequence[tuple[AudioTrack, TrackQuery]],
        service: LyricsSearchService,
        provider_ids: Sequence[str],
        *,
        clear_cache: bool = True,
    ) -> None:
        super().__init__()
        self._request_id = request_id
        self._track_queries = list(track_queries)
        self._service = service
        self._provider_ids = list(provider_ids)
        self._clear_cache = clear_cache
        self.signals = _BatchSignals()

    def run(self) -> None:
        if self._clear_cache:
            self._service.clear_search_cache()
        total = len(self._track_queries)
        for index, (track, query) in enumerate(self._track_queries, start=1):
            label = query.title or query.artist or query.album or track.title
            self.signals.progress.emit(self._request_id, index, total, label)
            try:
                response = self._service.search(
                    query,
                    provider_ids=self._provider_ids,
                )
                self.signals.track_done.emit(self._request_id, track.path, response)
            except Exception as exc:
                logger.exception(
                    "BatchSearchWorker failed (req_id=%d, track=%s)",
                    self._request_id,
                    track.path,
                )
                self.signals.track_failed.emit(self._request_id, track.path, str(exc))
        self.signals.finished.emit(self._request_id, total)


class _FetchSignals(QObject):
    finished = Signal(int, object, object)  # request_id, candidate, LyricsDocument
    failed = Signal(int, object, str)  # request_id, candidate, error_message


class FetchCandidateWorker(QRunnable):
    """Fetches a candidate's full LyricsDocument off the UI thread."""

    def __init__(
        self,
        request_id: int,
        service: LyricsSearchService,
        candidate: LyricsCandidate,
    ) -> None:
        super().__init__()
        self._request_id = request_id
        self._service = service
        self._candidate = candidate
        self.signals = _FetchSignals()

    def run(self) -> None:
        try:
            doc: LyricsDocument = self._service.fetch(self._candidate)
            self.signals.finished.emit(self._request_id, self._candidate, doc)
        except Exception as exc:
            logger.exception(
                "FetchCandidateWorker failed (req_id=%d, provider=%s, id=%s)",
                self._request_id,
                self._candidate.provider_id,
                self._candidate.candidate_id,
            )
            self.signals.failed.emit(self._request_id, self._candidate, str(exc))


class _WordSyncSignals(QObject):
    # stage, done, total; objects because byte counts can exceed 32 bits
    progress = Signal(str, object, object)
    finished = Signal(object)  # WordSyncResult
    failed = Signal(str, str)  # translation key, detail
    cancelled = Signal()


class WordSyncWorker(QRunnable):
    """Aligns a lyrics document to its audio off the UI thread."""

    def __init__(
        self,
        service: WordSyncService,
        engine: AlignmentEngine,
        document: LyricsDocument,
        audio_path: Path,
        rows: Sequence[int],
        level: SyncLevel,
    ) -> None:
        super().__init__()
        self._service = service
        self._engine = engine
        self._document = document
        self._audio_path = audio_path
        self._rows = list(rows)
        self._level = level
        self.signals = _WordSyncSignals()
        self._task = AlignmentTask(self.signals.progress.emit)

    @property
    def cancelled(self) -> bool:
        """Return True once cancel() was called."""
        return self._task.cancelled

    def cancel(self) -> None:
        """Ask the job to stop; one of the closing signals still follows."""
        self._task.cancel()

    def run(self) -> None:
        try:
            result = self._service.sync(
                self._engine,
                self._document,
                self._audio_path,
                self._rows,
                self._task,
                self._level,
            )
        except AlignmentCancelled:
            logger.info("Automatic sync of %s was cancelled", self._audio_path)
            self.signals.cancelled.emit()
        except AlignmentError as exc:
            logger.warning("Automatic sync of %s failed: %s", self._audio_path, exc)
            self.signals.failed.emit(exc.key, exc.detail)
        except Exception as exc:
            logger.exception("WordSyncWorker failed (track=%s)", self._audio_path)
            self.signals.failed.emit(
                "word_sync.error.unexpected", str(exc) or type(exc).__name__
            )
        else:
            self.signals.finished.emit(result)
