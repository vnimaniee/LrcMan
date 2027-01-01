"""Separate Lyrics Search window opened from an audio track."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
import re

from PySide6.QtCore import Qt, QThreadPool, Signal
from PySide6.QtGui import QCloseEvent, QShowEvent
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QFormLayout,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from lrcman.core.models import (
    AudioTrack,
    LyricsCandidate,
    LyricsDocument,
    SyncLevel,
    TrackQuery,
)
from lrcman.core.settings import AppSettings
from lrcman.i18n.translator import Translator
from lrcman.services.lyrics_apply import format_lrc_timestamp, format_plain
from lrcman.services.lyrics_search import (
    DEFAULT_FALLBACK_TIERS,
    LyricsSearchService,
    SearchResponse,
)
from lrcman.ui.lyrics_preview import LyricsPlayerWidget
from lrcman.ui.styles import apply_window_titlebar_theme
from lrcman.ui.workers import FetchCandidateWorker, SearchWorker

_DURATION_CLOCK_RE = re.compile(
    r"^(?:(?P<h>\d+):)?(?P<m>\d+):(?P<s>\d+(?:\.\d+)?)$"
)


@dataclass(frozen=True)
class StructuredQueryState:
    """Editable structured search fields displayed when free-text mode is off."""

    artist: str = ""
    title: str = ""
    album: str = ""
    duration_text: str = ""
    isrc: str = ""

    @classmethod
    def from_track(cls, track: AudioTrack) -> StructuredQueryState:
        """Create initial structured input values from an AudioTrack."""
        return cls(
            artist=track.artist,
            title=track.title,
            album=track.album,
            duration_text=format_duration_input(track.duration_ms),
            isrc=track.isrc or "",
        )

    def to_track_query(self) -> TrackQuery | None:
        """Convert visible structured fields directly into a TrackQuery."""
        artist = self.artist.strip()
        title = self.title.strip()
        album = self.album.strip()
        duration_ms = parse_duration_input(self.duration_text)
        isrc = self.isrc.strip() or None

        if not any((artist, title, album, isrc)):
            return None

        return TrackQuery(
            title=title,
            artist=artist,
            album=album,
            duration_ms=duration_ms,
            isrc=isrc,
        )


def format_duration_text(duration_ms: int | None) -> str:
    """Format duration in milliseconds as M:SS for table display."""
    if duration_ms is None or duration_ms <= 0:
        return "--:--"
    total_seconds = round(duration_ms / 1000)
    minutes, seconds = divmod(total_seconds, 60)
    return f"{minutes}:{seconds:02d}"


def format_duration_input(duration_ms: int | None) -> str:
    """Format duration in milliseconds as editable M:SS (or blank if unset)."""
    if duration_ms is None or duration_ms <= 0:
        return ""
    total_seconds = round(duration_ms / 1000)
    hours, rem = divmod(total_seconds, 3600)
    minutes, seconds = divmod(rem, 60)
    if hours > 0:
        return f"{hours}:{minutes:02d}:{seconds:02d}"
    return f"{minutes}:{seconds:02d}"


def parse_duration_input(value: str) -> int | None:
    """Parse user-entered duration text ('3:20', '200', '200.5s', '200000ms') to ms."""
    cleaned = value.strip().lower()
    if not cleaned:
        return None
    if cleaned.endswith("ms"):
        try:
            ms = int(round(float(cleaned[:-2].strip())))
            return ms if ms > 0 else None
        except ValueError:
            return None

    match = _DURATION_CLOCK_RE.match(cleaned)
    if match:
        hours = int(match.group("h")) if match.group("h") is not None else 0
        minutes = int(match.group("m"))
        seconds = float(match.group("s"))
        ms = int(round(((hours * 3600) + (minutes * 60) + seconds) * 1000))
        return ms if ms > 0 else None

    numeric = cleaned[:-1].strip() if cleaned.endswith("s") else cleaned
    try:
        seconds = float(numeric)
    except ValueError:
        return None
    ms = int(round(seconds * 1000))
    return ms if ms > 0 else None


def format_preview_document(doc: LyricsDocument) -> str:
    """Build a readable synced preview showing line timestamps and word markers."""
    if doc.sync_level == SyncLevel.PLAIN or not doc.lines:
        return format_plain(doc)

    rendered: list[str] = []
    for line in doc.lines:
        ts = (
            f"[{format_lrc_timestamp(line.start_ms)}] "
            if line.start_ms is not None
            else ""
        )
        if line.words:
            word_view = " | ".join(
                f"{w.text.strip()}({format_lrc_timestamp(w.start_ms)})"
                for w in line.words
                if w.text.strip()
            )
            rendered.append(f"{ts}{line.text}")
            if word_view:
                rendered.append(f"    {word_view}")
        else:
            rendered.append(f"{ts}{line.text}")

        if line.translation:
            rendered.append(f"    [TR] {line.translation}")
        if line.romanization:
            rendered.append(f"    [RM] {line.romanization}")

    return "\n".join(rendered)


class LyricsSearchDialog(QDialog):
    """Independent window for searching, inspecting, and loading lyrics for a track."""

    # Emitted when the user confirms loading lyrics into the main window.
    # Arguments: track_path, candidate, document
    lyrics_loaded = Signal(object, object, object)
    # Emitted when a search finishes so the main window can remember responses.
    # Arguments: track_path, SearchResponse
    search_completed = Signal(object, object)
    # Emitted when the user edits structured or free-text query inputs.
    # Arguments: track_path, StructuredQueryState, free_text
    query_edited = Signal(object, object, str)

    def __init__(
        self,
        translator: Translator,
        search_service: LyricsSearchService,
        settings: AppSettings,
        *,
        enabled_providers_fn: Callable[[], list[str]],
        save_settings_fn: Callable[[], None],
        track: AudioTrack | None = None,
        initial_structured: StructuredQueryState | None = None,
        initial_free_text: str | None = None,
        cached_response: SearchResponse | None = None,
        theme_mode: str = "light",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowFlag(Qt.WindowType.Window, True)

        self._translator = translator
        self._search_service = search_service
        self._settings = settings
        self._enabled_providers_fn = enabled_providers_fn
        self._save_settings_fn = save_settings_fn
        self._track = track
        self._theme_mode = theme_mode

        self._thread_pool = QThreadPool.globalInstance()
        self._active_workers: list[object] = []
        self._search_req_id = 0
        self._fetch_req_id = 0
        self._search_running = False
        self._delete_after_search = False

        self._candidates: list[LyricsCandidate] = []
        self._selected_candidate: LyricsCandidate | None = None
        self._selected_document: LyricsDocument | None = None

        self.resize(940, 640)
        self.setMinimumSize(700, 480)

        self._build_ui()
        if self._track is not None:
            self.lyrics_player.set_audio_path(
                self._track.path, duration_ms=self._track.duration_ms
            )
        self._init_inputs(
            initial_structured=initial_structured,
            initial_free_text=initial_free_text,
        )
        self.retranslate_ui()

        if cached_response is not None:
            self._display_search_response(cached_response)

    @property
    def track(self) -> AudioTrack | None:
        """Return the audio track targeted by this search window."""
        return self._track

    @property
    def selected_candidate(self) -> LyricsCandidate | None:
        """Return the currently selected candidate."""
        return self._selected_candidate

    @property
    def selected_document(self) -> LyricsDocument | None:
        """Return the fetched document for the currently selected candidate."""
        return self._selected_document

    def set_word_wrap(self, enabled: bool) -> None:
        """Sync preview word wrap mode with the main window setting."""
        self.lyrics_player.set_word_wrap(enabled)

    def apply_theme(self, theme_mode: str) -> None:
        """Apply active light or dark theme to the dialog and embedded player."""
        self._theme_mode = theme_mode
        apply_window_titlebar_theme(self, theme_mode)
        self.lyrics_player.apply_theme(theme_mode)

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        apply_window_titlebar_theme(self, self._theme_mode)

    def retranslate_ui(self) -> None:
        """Apply active translator strings across all dialog widgets."""
        if self._track is not None and self._track.title:
            self.setWindowTitle(
                self._t("dialog.search.title_track", title=self._track.title)
            )
        else:
            self.setWindowTitle(self._t("dialog.search.title"))

        self.free_query_checkbox.setText(self._t("search.free_query_mode"))
        for idx, key in enumerate(
            (
                "search.sync_mode.auto",
                "search.sync_mode.all",
                "search.sync_mode.word",
                "search.sync_mode.line",
                "search.sync_mode.plain",
            )
        ):
            if idx < self.sync_mode_combo.count():
                self.sync_mode_combo.setItemText(idx, self._t(key))
        self._artist_label.setText(self._t("field.artist"))
        self._title_label.setText(self._t("field.title"))
        self._album_label.setText(self._t("field.album"))
        self._duration_label.setText(self._t("field.duration"))
        self._isrc_label.setText(self._t("field.isrc"))
        self.duration_input.setPlaceholderText(self._t("placeholder.duration"))
        self.isrc_input.setPlaceholderText(self._t("placeholder.isrc"))
        self._query_label.setText(self._t("field.search_query"))
        self.query_input.setPlaceholderText(self._t("placeholder.search_query"))
        self.reset_query_button.setText(self._t("button.reset_query"))
        self.search_button.setText(self._t("button.search"))
        self.load_button.setText(self._t("button.load"))
        self.cancel_button.setText(self._t("button.cancel"))

        self.candidates_table.setHorizontalHeaderLabels(
            [
                self._t("table.candidates.sync"),
                self._t("table.candidates.provider"),
                self._t("table.candidates.title"),
                self._t("table.candidates.artist"),
                self._t("table.candidates.duration"),
            ]
        )
        self.lyrics_player.retranslate_ui()
        self.lyrics_preview.set_placeholder_text(self._t("tab.preview"))
        self._refresh_candidates_table(preserve_selection=True)

    # ------------------------------------------------------------------
    # UI Construction
    # ------------------------------------------------------------------
    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(12, 10, 12, 10)
        root.setSpacing(8)

        mode_row = QHBoxLayout()
        self.free_query_checkbox = QCheckBox(self)
        self.free_query_checkbox.toggled.connect(self._on_free_query_toggled)
        self.sync_mode_combo = QComboBox(self)
        for mode_id in ("auto", "all", "word", "line", "plain"):
            self.sync_mode_combo.addItem("", mode_id)
        self.reset_query_button = QPushButton(self)
        self.reset_query_button.setEnabled(self._track is not None)
        self.reset_query_button.clicked.connect(self.reset_query)
        self.search_button = QPushButton(self)
        self.search_button.setObjectName("primaryButton")
        self.search_button.clicked.connect(self.trigger_search)

        mode_row.addWidget(self.free_query_checkbox)
        mode_row.addWidget(self.sync_mode_combo)
        mode_row.addStretch(1)
        mode_row.addWidget(self.reset_query_button)
        mode_row.addWidget(self.search_button)

        # Structured query mode exposing every TrackQuery field individually.
        self._structured_query_widget = QWidget(self)
        grid = QGridLayout(self._structured_query_widget)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(6)

        self._artist_label = QLabel(self)
        self._title_label = QLabel(self)
        self._album_label = QLabel(self)
        self._duration_label = QLabel(self)
        self._isrc_label = QLabel(self)

        self.artist_input = QLineEdit(self)
        self.title_input = QLineEdit(self)
        self.album_input = QLineEdit(self)
        self.duration_input = QLineEdit(self)
        self.isrc_input = QLineEdit(self)

        self._structured_inputs = (
            self.artist_input,
            self.title_input,
            self.album_input,
            self.duration_input,
            self.isrc_input,
        )
        for field in self._structured_inputs:
            field.returnPressed.connect(self.trigger_search)
            field.textEdited.connect(self._emit_query_edited)

        grid.addWidget(self._artist_label, 0, 0)
        grid.addWidget(self.artist_input, 0, 1)
        grid.addWidget(self._title_label, 0, 2)
        grid.addWidget(self.title_input, 0, 3)

        grid.addWidget(self._album_label, 1, 0)
        grid.addWidget(self.album_input, 1, 1, 1, 3)

        grid.addWidget(self._duration_label, 2, 0)
        grid.addWidget(self.duration_input, 2, 1)
        grid.addWidget(self._isrc_label, 2, 2)
        grid.addWidget(self.isrc_input, 2, 3)

        grid.setColumnStretch(1, 1)
        grid.setColumnStretch(3, 1)

        # Free-text query mode (single text box)
        self._free_query_widget = QWidget(self)
        free_form = QFormLayout(self._free_query_widget)
        free_form.setContentsMargins(0, 0, 0, 0)
        self._query_label = QLabel(self)
        self.query_input = QLineEdit(self)
        self.query_input.returnPressed.connect(self.trigger_search)
        self.query_input.textEdited.connect(self._emit_query_edited)
        free_form.addRow(self._query_label, self.query_input)

        self.warning_banner = QLabel(self)
        self.warning_banner.setObjectName("warningBanner")
        self.warning_banner.setWordWrap(True)
        self.warning_banner.setVisible(False)

        splitter = QSplitter(Qt.Orientation.Horizontal, self)
        splitter.setChildrenCollapsible(False)

        self.candidates_table = QTableWidget(0, 5, self)
        self.candidates_table.setObjectName("borderedTable")
        self.candidates_table.setShowGrid(False)
        self.candidates_table.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows
        )
        self.candidates_table.setSelectionMode(
            QAbstractItemView.SelectionMode.SingleSelection
        )
        self.candidates_table.setEditTriggers(
            QAbstractItemView.EditTrigger.NoEditTriggers
        )
        self.candidates_table.verticalHeader().setVisible(False)
        self.candidates_table.verticalHeader().setDefaultSectionSize(30)
        cand_header = self.candidates_table.horizontalHeader()
        cand_header.setHighlightSections(False)
        cand_header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        cand_header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        cand_header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        cand_header.setSectionResizeMode(3, QHeaderView.ResizeMode.Interactive)
        cand_header.setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
        self.candidates_table.itemSelectionChanged.connect(
            self._on_candidate_selected
        )
        self.candidates_table.cellDoubleClicked.connect(
            lambda _row, _col: self.load_selected_lyrics()
        )
        splitter.addWidget(self.candidates_table)

        self.lyrics_player = LyricsPlayerWidget(
            self._translator,
            word_wrap=self._settings.preview_word_wrap,
            theme_mode=self._theme_mode,
            parent=self,
        )
        self.lyrics_preview = self.lyrics_player.lyrics_view
        splitter.addWidget(self.lyrics_player)
        splitter.setSizes([470, 440])

        bottom_row = QHBoxLayout()
        self.status_label = QLabel(self)
        self.status_label.setObjectName("mutedLabel")
        self.progress_bar = QProgressBar(self)
        self.progress_bar.setFixedWidth(140)
        self.progress_bar.setMaximumHeight(14)
        self.progress_bar.setTextVisible(False)
        self.progress_bar.setVisible(False)

        self.cancel_button = QPushButton(self)
        self.cancel_button.clicked.connect(self.reject)
        self.load_button = QPushButton(self)
        self.load_button.setObjectName("primaryButton")
        self.load_button.setEnabled(False)
        self.load_button.clicked.connect(self.load_selected_lyrics)

        bottom_row.addWidget(self.status_label, stretch=1)
        bottom_row.addWidget(self.progress_bar)
        bottom_row.addWidget(self.cancel_button)
        bottom_row.addWidget(self.load_button)

        root.addLayout(mode_row)
        root.addWidget(self._structured_query_widget)
        root.addWidget(self._free_query_widget)
        root.addWidget(self.warning_banner)
        root.addWidget(splitter, stretch=1)
        root.addLayout(bottom_row)

        # Prevent QDialog autoDefault from firing Reset (or double-firing Search)
        # when pressing Return inside query QLineEdit fields.
        for btn in self.findChildren(QPushButton):
            btn.setAutoDefault(False)
            btn.setDefault(False)

    def _init_inputs(
        self,
        *,
        initial_structured: StructuredQueryState | None,
        initial_free_text: str | None,
    ) -> None:
        if initial_structured is not None:
            structured = initial_structured
        elif self._track is not None:
            structured = StructuredQueryState.from_track(self._track)
        else:
            structured = StructuredQueryState()

        free_text = (
            initial_free_text
            if initial_free_text is not None
            else (
                self._track.default_search_text()
                if self._track is not None
                else ""
            )
        )
        self._set_inputs(structured=structured, free_text=free_text)

        self.free_query_checkbox.blockSignals(True)
        self.free_query_checkbox.setChecked(self._settings.use_free_query)
        self.free_query_checkbox.blockSignals(False)
        self._apply_query_mode_visibility(self._settings.use_free_query)

    def _set_inputs(
        self, *, structured: StructuredQueryState, free_text: str
    ) -> None:
        for field, value in (
            (self.artist_input, structured.artist),
            (self.title_input, structured.title),
            (self.album_input, structured.album),
            (self.duration_input, structured.duration_text),
            (self.isrc_input, structured.isrc),
            (self.query_input, free_text),
        ):
            field.blockSignals(True)
            field.setText(value)
            field.blockSignals(False)

    def current_structured_state(self) -> StructuredQueryState:
        """Read all 5 structured query text boxes into a StructuredQueryState."""
        return StructuredQueryState(
            artist=self.artist_input.text(),
            title=self.title_input.text(),
            album=self.album_input.text(),
            duration_text=self.duration_input.text(),
            isrc=self.isrc_input.text(),
        )

    # ------------------------------------------------------------------
    # Query Mode & Search
    # ------------------------------------------------------------------
    def _apply_query_mode_visibility(self, use_free_query: bool) -> None:
        self._free_query_widget.setVisible(use_free_query)
        self._structured_query_widget.setVisible(not use_free_query)

    def _on_free_query_toggled(self, enabled: bool) -> None:
        self._settings.use_free_query = enabled
        if enabled:
            artist = self.artist_input.text().strip()
            title = self.title_input.text().strip()
            combined = (
                f"{artist} - {title}"
                if (artist and title)
                else (title or artist)
            )
            if combined:
                self.query_input.blockSignals(True)
                self.query_input.setText(combined)
                self.query_input.blockSignals(False)
        else:
            raw = self.query_input.text().strip()
            if " - " in raw:
                artist_part, title_part = raw.split(" - ", 1)
                self.artist_input.blockSignals(True)
                self.artist_input.setText(artist_part.strip())
                self.artist_input.blockSignals(False)
                self.title_input.blockSignals(True)
                self.title_input.setText(title_part.strip())
                self.title_input.blockSignals(False)

        self._apply_query_mode_visibility(enabled)
        self._save_settings_fn()
        self._emit_query_edited()

    def reset_query(self) -> None:
        """Reset all structured and free-text query boxes back to track metadata."""
        if self._track is None:
            return
        self._set_inputs(
            structured=StructuredQueryState.from_track(self._track),
            free_text=self._track.default_search_text(),
        )
        self._emit_query_edited()

    def _emit_query_edited(self, _text: str = "") -> None:
        if self._track is None:
            return
        self.query_edited.emit(
            self._track.path,
            self.current_structured_state(),
            self.query_input.text(),
        )

    def _commit_active_text_input(self) -> None:
        focused = self.focusWidget()
        if focused is self.query_input or focused in self._structured_inputs:
            focused.clearFocus()

    def _build_query(self) -> tuple[TrackQuery | None, str]:
        if self.free_query_checkbox.isChecked():
            raw = self.query_input.text().strip()
            if not raw:
                return None, ""
            return TrackQuery.from_search_text(raw), raw

        state = self.current_structured_state()
        query = state.to_track_query()
        if query is None:
            return None, ""
        label = query.title or query.artist or query.album or (query.isrc or "")
        return query, label

    def trigger_search(self) -> None:
        """Run an asynchronous tiered lyrics search using only the visible query inputs."""
        self._commit_active_text_input()
        providers = self._enabled_providers_fn()
        if not providers:
            QMessageBox.information(
                self,
                self._t("dialog.warn.title"),
                self._t("dialog.warn.no_providers"),
            )
            return

        query, display_label = self._build_query()
        if query is None:
            QMessageBox.information(
                self,
                self._t("dialog.warn.title"),
                self._t("dialog.warn.no_query"),
            )
            return

        self._emit_query_edited()
        self._search_req_id += 1
        req_id = self._search_req_id
        track_path: Path | None = (
            self._track.path if self._track is not None else None
        )

        self._candidates.clear()
        self._selected_candidate = None
        self._selected_document = None
        self.candidates_table.setRowCount(0)
        self.lyrics_player.clear_document()
        self.warning_banner.setVisible(False)
        self.load_button.setEnabled(False)
        self._set_busy(True)
        self.status_label.setText(
            self._t("status.searching", title=display_label)
        )

        worker = SearchWorker(
            req_id,
            track_path,
            self._search_service,
            query,
            providers,
            fallback_tiers=self._selected_fallback_tiers(),
            clear_cache=True,
        )
        worker.signals.finished.connect(self._on_search_finished)
        worker.signals.failed.connect(self._on_search_failed)
        self._active_workers.append(worker)
        self._search_running = True
        self._thread_pool.start(worker)

    def _on_search_finished(
        self,
        req_id: int,
        track_path: Path | None,
        response: SearchResponse,
    ) -> None:
        if req_id != self._search_req_id:
            return
        self._search_running = False
        self._set_busy(False)
        if track_path is not None:
            self.search_completed.emit(track_path, response)
        if self._delete_after_search:
            self.deleteLater()
            return

        self._display_search_response(response)
        if response.candidates:
            self.status_label.setText(
                self._t(
                    "status.search_found",
                    count=len(response.candidates),
                    level=self._sync_level_label(response.matched_sync_level),
                )
            )
        else:
            self.status_label.setText(self._t("status.search_none"))

    def _on_search_failed(
        self,
        req_id: int,
        _track_path: Path | None,
        error_message: str,
    ) -> None:
        if req_id != self._search_req_id:
            return
        self._search_running = False
        self._set_busy(False)
        self.status_label.setText(error_message)
        if self._delete_after_search:
            self.deleteLater()

    def _display_search_response(self, response: SearchResponse) -> None:
        self._candidates = list(response.candidates)
        self._selected_candidate = None
        self._selected_document = None
        self.lyrics_player.clear_document()
        self.load_button.setEnabled(False)
        self._refresh_candidates_table(preserve_selection=False)

        if response.errors:
            provider_names = ", ".join(
                self._provider_label(err.provider_id) for err in response.errors
            )
            self.warning_banner.setText(
                self._t("status.provider_warnings", providers=provider_names)
            )
            self.warning_banner.setVisible(True)
        else:
            self.warning_banner.setVisible(False)

        if self._candidates:
            self.candidates_table.blockSignals(True)
            self.candidates_table.selectRow(0)
            self.candidates_table.blockSignals(False)
            self._on_candidate_selected()

    def _refresh_candidates_table(self, *, preserve_selection: bool) -> None:
        current_row = (
            self.candidates_table.currentRow() if preserve_selection else -1
        )
        self.candidates_table.blockSignals(True)
        self.candidates_table.clearSelection()
        self.candidates_table.setCurrentCell(-1, -1)
        self.candidates_table.setRowCount(len(self._candidates))
        for row, cand in enumerate(self._candidates):
            self.candidates_table.setItem(
                row, 0, QTableWidgetItem(self._sync_level_label(cand.sync_level))
            )
            self.candidates_table.setItem(
                row, 1, QTableWidgetItem(self._provider_label(cand.provider_id))
            )
            self.candidates_table.setItem(row, 2, QTableWidgetItem(cand.title))
            self.candidates_table.setItem(row, 3, QTableWidgetItem(cand.artist))
            self.candidates_table.setItem(
                row, 4, QTableWidgetItem(format_duration_text(cand.duration_ms))
            )
        if 0 <= current_row < len(self._candidates):
            self.candidates_table.selectRow(current_row)
        self.candidates_table.blockSignals(False)

    def _on_candidate_selected(self) -> None:
        row = self.candidates_table.currentRow()
        if not (0 <= row < len(self._candidates)):
            self._selected_candidate = None
            self._selected_document = None
            self.lyrics_player.clear_document()
            self.load_button.setEnabled(False)
            return

        candidate = self._candidates[row]
        self._selected_candidate = candidate

        if candidate.document is not None:
            self._selected_document = candidate.document
            self.lyrics_player.set_document(candidate.document)
            self.load_button.setEnabled(True)
            return

        self._selected_document = None
        self.lyrics_player.clear_document()
        self.load_button.setEnabled(False)
        self._fetch_req_id += 1
        req_id = self._fetch_req_id
        self._set_busy(True)
        self.status_label.setText(
            self._t(
                "status.fetching_candidate",
                provider=self._provider_label(candidate.provider_id),
            )
        )

        worker = FetchCandidateWorker(req_id, self._search_service, candidate)
        worker.signals.finished.connect(self._on_fetch_finished)
        worker.signals.failed.connect(self._on_fetch_failed)
        self._active_workers.append(worker)
        self._thread_pool.start(worker)

    def _on_fetch_finished(
        self,
        req_id: int,
        candidate: LyricsCandidate,
        doc: LyricsDocument,
    ) -> None:
        if req_id != self._fetch_req_id:
            return
        self._set_busy(False)
        if self._selected_candidate is candidate:
            self._selected_document = doc
            self.lyrics_player.set_document(doc)
            self.load_button.setEnabled(True)
            self.status_label.setText(
                self._t(
                    "status.search_found",
                    count=len(self._candidates),
                    level=self._sync_level_label(doc.sync_level),
                )
            )

    def _on_fetch_failed(
        self,
        req_id: int,
        _candidate: LyricsCandidate,
        error_message: str,
    ) -> None:
        if req_id != self._fetch_req_id:
            return
        self._set_busy(False)
        self.status_label.setText(error_message)

    def load_selected_lyrics(self) -> None:
        """Emit the selected lyrics to the main window and close the dialog."""
        if self._selected_candidate is None or self._selected_document is None:
            QMessageBox.information(
                self,
                self._t("dialog.warn.title"),
                self._t("dialog.warn.no_candidate"),
            )
            return
        self.lyrics_player.release_media()
        track_path = self._track.path if self._track is not None else None
        self.lyrics_loaded.emit(
            track_path,
            self._selected_candidate,
            self._selected_document,
        )
        self.accept()

    def reject(self) -> None:
        self.lyrics_player.release_media()
        super().reject()

    def closeEvent(self, event: QCloseEvent) -> None:
        self.lyrics_player.release_media()
        super().closeEvent(event)

    def delete_when_idle(self) -> None:
        """Delete the closed window once a running search has reported its result."""
        if self._search_running:
            self._delete_after_search = True
        else:
            self.deleteLater()

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------
    def _selected_fallback_tiers(self) -> tuple[SyncLevel, ...] | None:
        mode = str(self.sync_mode_combo.currentData() or "auto")
        if mode == "all":
            return None
        if mode == "word":
            return (SyncLevel.WORD,)
        if mode == "line":
            return (SyncLevel.LINE,)
        if mode == "plain":
            return (SyncLevel.PLAIN,)
        return DEFAULT_FALLBACK_TIERS

    def _set_busy(self, busy: bool) -> None:
        if busy:
            self.progress_bar.setRange(0, 0)
            self.progress_bar.setVisible(True)
        else:
            self.progress_bar.setVisible(False)

    def _t(self, key: str, **kwargs: object) -> str:
        return self._translator.t(key, **kwargs)

    def _sync_level_label(self, level: SyncLevel) -> str:
        key_map = {
            SyncLevel.WORD: "sync.word",
            SyncLevel.LINE: "sync.line",
            SyncLevel.PLAIN: "sync.plain",
            SyncLevel.NONE: "sync.none",
        }
        return self._t(key_map.get(level, "sync.none"))

    def _provider_label(self, provider_id: str) -> str:
        provider = self._search_service.registry.get(provider_id)
        if provider is not None:
            return self._t(provider.display_name_key)
        return self._t(f"provider.{provider_id}")
