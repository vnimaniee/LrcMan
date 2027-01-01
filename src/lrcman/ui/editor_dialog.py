"""Separate lyrics editor window with Visual (primary) and Source Text (advanced) tabs."""

from __future__ import annotations

from collections.abc import Callable, Collection, Sequence
from dataclasses import replace
import logging
from pathlib import Path
import time

from PySide6.QtCore import (
    QItemSelectionModel,
    QModelIndex,
    QPersistentModelIndex,
    QRect,
    Qt,
    QTimer,
    QUrl,
    Signal,
)
from PySide6.QtGui import (
    QColor,
    QKeySequence,
    QPainter,
    QShortcut,
    QShowEvent,
    QWheelEvent,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSlider,
    QSpinBox,
    QSplitter,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from lrcman.core.models import (
    AudioTrack,
    LyricsDocument,
    LyricsLine,
    LyricsWord,
    SyncLevel,
)
from lrcman.core.settings import AppSettings
from lrcman.i18n.translator import Translator
from lrcman.services.alignment.word_sync import WordSyncResult, WordSyncService
from lrcman.services.lyrics_editor import (
    clear_document_romanizations,
    clear_document_translations,
    compact_ttml_p_spans,
    format_editable_timestamp,
    format_source_text,
    parse_editable_timestamp,
    parse_source_text,
    rebuild_document,
    set_line_start_ms,
    shift_document_timestamps,
    sort_document_lines,
    split_line_into_words,
)
from lrcman.ui.lyrics_preview import ClickSeekSlider, _make_player_icon
from lrcman.ui.row_table import RowTable
from lrcman.ui.styles import apply_window_titlebar_theme, get_theme_palette
from lrcman.ui.word_sync_dialog import WordSyncDialog

try:
    from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer

    _HAS_MULTIMEDIA = True
except Exception:  # pragma: no cover - optional multimedia backend
    QAudioOutput = None  # type: ignore[assignment]
    QMediaPlayer = None  # type: ignore[assignment]
    _HAS_MULTIMEDIA = False

logger = logging.getLogger(__name__)

# Row order of the word table, where each column is one word.
_WORD_ROW_TEXT, _WORD_ROW_START, _WORD_ROW_END = range(3)


def _format_ms_readout(ms: int) -> str:
    clamped = max(0, int(ms))
    minutes, rem = divmod(clamped, 60_000)
    seconds, millis = divmod(rem, 1000)
    return f"{minutes:02d}:{seconds:02d}.{millis:03d}"


def _format_row_numbers(rows: Sequence[int]) -> str:
    """Return sorted rows as line numbers with ranges, such as "1-3, 8"."""
    ranges: list[list[int]] = []
    for number in (row + 1 for row in rows):
        if ranges and number == ranges[-1][1] + 1:
            ranges[-1][1] = number
        else:
            ranges.append([number, number])
    return ", ".join(
        str(first) if first == last else f"{first}-{last}" for first, last in ranges
    )


class _PlaybackDelegate(QStyledItemDelegate):
    """Highlights the row (or column) at the playback position, not the selection.

    It also tints marked rows. Painting both here instead of changing item data
    avoids itemChanged signals and keeps an open cell editor from being reset while
    audio is playing.
    """

    def __init__(
        self, table: QTableWidget, theme_mode: str, *, by_column: bool = False
    ) -> None:
        super().__init__(table)
        self._table = table
        self._by_column = by_column
        self._section = -1
        self._marked: frozenset[int] = frozenset()
        self.set_theme(theme_mode)

    @property
    def section(self) -> int:
        """Return the highlighted row or column (-1 for none)."""
        return self._section

    def set_section(self, section: int) -> bool:
        """Set the highlighted row or column; return True when it changed."""
        if section == self._section:
            return False
        self._section = section
        self._table.viewport().update()
        return True

    @property
    def marked(self) -> frozenset[int]:
        """Return the rows or columns tinted because they need attention."""
        return self._marked

    def set_marked(self, sections: Collection[int]) -> None:
        """Set the rows or columns tinted because they need attention."""
        self._marked = frozenset(sections)
        self._table.viewport().update()

    def set_theme(self, theme_mode: str) -> None:
        palette = get_theme_palette(theme_mode)
        self._fill = QColor(palette.lyric_word_current_bg)
        self._marked_fill = QColor(palette.warning_bg)
        self._accent = QColor(palette.accent)
        self._table.viewport().update()

    def paint(
        self,
        painter: QPainter,
        option: QStyleOptionViewItem,
        index: QModelIndex | QPersistentModelIndex,
    ) -> None:
        section, offset = index.row(), index.column()
        if self._by_column:
            section, offset = offset, section
        if section != self._section:
            if section in self._marked:
                painter.fillRect(option.rect, self._marked_fill)
            super().paint(painter, option, index)
            return
        painter.fillRect(option.rect, self._fill)
        super().paint(painter, option, index)
        if offset == 0:
            # Drawn last so it stays visible when the section is also selected.
            bar = QRect(option.rect)
            if self._by_column:
                bar.setHeight(3)
            else:
                bar.setWidth(3)
            painter.fillRect(bar, self._accent)


class _WordsTable(QTableWidget):
    """Word grid with one column per word, scrolled sideways by the mouse wheel."""

    def wheelEvent(self, event: QWheelEvent) -> None:
        delta = event.angleDelta()
        bar = self.horizontalScrollBar()
        if delta.x() == 0 and bar.maximum() > 0:
            bar.setValue(bar.value() - delta.y())
            event.accept()
            return
        super().wheelEvent(event)


class LyricsEditorDialog(QDialog):
    """Dedicated window for editing a LyricsDocument visually or via TTML/ELRC/LRC text."""

    lyrics_saved = Signal(object, object)  # track_path: Path | None, LyricsDocument

    def __init__(
        self,
        translator: Translator,
        document: LyricsDocument,
        *,
        track: AudioTrack | None = None,
        title: str = "",
        artist: str = "",
        album: str = "",
        theme_mode: str = "light",
        word_sync: WordSyncService | None = None,
        settings: AppSettings | None = None,
        save_settings_fn: Callable[[], None] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._translator = translator
        self._word_sync = word_sync if word_sync is not None else WordSyncService()
        self._settings = settings if settings is not None else AppSettings()
        self._save_settings_fn = save_settings_fn
        self._word_sync_dialog: WordSyncDialog | None = None
        self._word_sync_result: WordSyncResult | None = None
        self._track = track
        self._theme_mode = theme_mode
        self._meta_title = title or (track.title if track is not None else "")
        self._meta_artist = artist or (track.artist if track is not None else "")
        self._meta_album = album or (track.album if track is not None else "")

        self._original_document: LyricsDocument = document
        self._document: LyricsDocument = document
        self._undo_stack: list[LyricsDocument] = []
        self._redo_stack: list[LyricsDocument] = []

        self._populating_lines = False
        self._populating_words = False
        self._populating_source = False
        self._source_dirty = False
        self._current_source_format = "ttml"
        self._last_tab_index = 0

        # Lightweight lazy audio playback state for tap-to-sync editing
        self._audio_path: Path | None = track.path if track is not None else None
        self._duration_ms: int = max(0, track.duration_ms or 0) if track is not None else 0
        if self._duration_ms <= 0:
            self._duration_ms = self._estimate_doc_duration_ms(document)
        self._position_ms: int = 0
        self._is_playing: bool = False
        self._slider_dragging: bool = False
        self._sim_playing: bool = False
        self._sim_origin_ms: int = 0
        self._sim_started_monotonic: float = 0.0
        self._player: object | None = None
        self._audio_output: object | None = None
        self._media_loaded_path: Path | None = None
        self._pending_seek_ms: int | None = None

        self._tick_timer = QTimer(self)
        self._tick_timer.setInterval(33)
        self._tick_timer.timeout.connect(self._on_tick)

        self.setWindowFlag(Qt.WindowType.Window, True)
        self.resize(1020, 720)
        self.setMinimumSize(760, 520)

        self._build_ui()
        self._build_shortcuts()
        self.retranslate_ui()
        self._populate_lines_table(select_row=0 if self._document.lines else -1)
        self._refresh_source_editor()
        self._update_undo_redo_states()
        self._update_summary_label()
        self._update_transport_ui()

    # ------------------------------------------------------------------
    # Properties
    # ------------------------------------------------------------------
    @property
    def track(self) -> AudioTrack | None:
        """Return the audio track associated with this editor session, if any."""
        return self._track

    @property
    def document(self) -> LyricsDocument:
        """Return the current in-memory edited LyricsDocument."""
        return self._document

    @property
    def has_unsaved_edits(self) -> bool:
        """Return True when closing the window without saving would lose edits."""
        return self._source_dirty or self._document != self._original_document

    @property
    def position_ms(self) -> int:
        """Return the current audio playback/sync cursor position in milliseconds."""
        return self._position_ms

    @property
    def word_sync_dialog(self) -> WordSyncDialog | None:
        """Return the active WordSyncDialog instance, if open."""
        return self._word_sync_dialog

    def apply_theme(self, theme_mode: str) -> None:
        """Apply light or dark theme styling to editor icons and titlebar."""
        self._theme_mode = theme_mode
        apply_window_titlebar_theme(self, theme_mode)
        icon_color = get_theme_palette(theme_mode).player_icon
        self.stop_button.setIcon(_make_player_icon("stop", color=icon_color))
        self._line_highlight.set_theme(theme_mode)
        self._word_highlight.set_theme(theme_mode)
        self._update_transport_ui()
        if self._word_sync_dialog is not None:
            self._word_sync_dialog.apply_theme(theme_mode)

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        apply_window_titlebar_theme(self, self._theme_mode)

    # ------------------------------------------------------------------
    # UI Construction
    # ------------------------------------------------------------------
    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(10, 10, 10, 10)
        root.setSpacing(8)

        # Top audio transport + undo/redo bar
        top_bar = QHBoxLayout()
        top_bar.setSpacing(6)

        self.play_button = QToolButton(self)
        self.play_button.setFixedSize(30, 28)
        self.play_button.clicked.connect(self.toggle_play)

        self.stop_button = QToolButton(self)
        self.stop_button.setFixedSize(30, 28)
        self.stop_button.setIcon(
            _make_player_icon(
                "stop", color=get_theme_palette(self._theme_mode).player_icon
            )
        )
        self.stop_button.clicked.connect(self.stop_playback)

        self.seek_slider = ClickSeekSlider(Qt.Orientation.Horizontal, self)
        self.seek_slider.setRange(0, max(1000, self._duration_ms))
        self.seek_slider.sliderPressed.connect(self._on_slider_pressed)
        self.seek_slider.sliderReleased.connect(self._on_slider_released)
        self.seek_slider.sliderMoved.connect(self._on_slider_moved)

        self.time_label = QLabel(self)
        self.time_label.setObjectName("monoLabel")
        self.time_label.setMinimumWidth(145)

        self.undo_button = QPushButton(self)
        self.undo_button.clicked.connect(self.undo)
        self.redo_button = QPushButton(self)
        self.redo_button.clicked.connect(self.redo)

        top_bar.addWidget(self.play_button)
        top_bar.addWidget(self.stop_button)
        top_bar.addWidget(self.seek_slider, stretch=1)
        top_bar.addWidget(self.time_label)
        self.follow_checkbox = QCheckBox(self)
        self.follow_checkbox.setChecked(True)
        self.follow_checkbox.toggled.connect(self._on_follow_toggled)
        top_bar.addWidget(self.follow_checkbox)
        self.select_playing_checkbox = QCheckBox(self)
        self.select_playing_checkbox.toggled.connect(self._on_select_playing_toggled)
        top_bar.addWidget(self.select_playing_checkbox)
        top_bar.addWidget(self.undo_button)
        top_bar.addWidget(self.redo_button)
        root.addLayout(top_bar)

        # Main editor tabs: Visual (primary) + Source Text (advanced)
        self.editor_tabs = QTabWidget(self)
        self.editor_tabs.setDocumentMode(True)
        self.editor_tabs.currentChanged.connect(self._on_tab_changed)

        self._visual_tab = QWidget(self)
        self._build_visual_tab(self._visual_tab)
        self.editor_tabs.addTab(self._visual_tab, "")

        self._source_tab = QWidget(self)
        self._build_source_tab(self._source_tab)
        self.editor_tabs.addTab(self._source_tab, "")

        root.addWidget(self.editor_tabs, stretch=1)

        # Bottom summary & Save/Cancel row
        bottom_row = QHBoxLayout()
        self.summary_label = QLabel(self)
        self.summary_label.setObjectName("mutedLabel")

        self.cancel_button = QPushButton(self)
        self.cancel_button.clicked.connect(self.reject)

        self.save_button = QPushButton(self)
        self.save_button.setObjectName("primaryButton")
        self.save_button.clicked.connect(self.save_and_close)

        bottom_row.addWidget(self.summary_label, stretch=1)
        bottom_row.addWidget(self.cancel_button)
        bottom_row.addWidget(self.save_button)
        root.addLayout(bottom_row)

        # Prevent QDialog autoDefault from firing Undo or other buttons on Return.
        for btn in self.findChildren(QPushButton):
            btn.setAutoDefault(False)
            btn.setDefault(False)

    def _build_visual_tab(self, parent: QWidget) -> None:
        layout = QVBoxLayout(parent)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.setSpacing(6)

        # Visual editor global tools: offset shift, sort, line actions
        tools_row = QHBoxLayout()
        tools_row.setSpacing(6)

        self._offset_label = QLabel(parent)
        self.offset_spin = QSpinBox(parent)
        self.offset_spin.setRange(-600_000, 600_000)
        self.offset_spin.setSingleStep(100)
        self.offset_spin.setSuffix(" ms")
        self.offset_spin.setFixedWidth(110)

        self.shift_apply_button = QPushButton(parent)
        self.shift_apply_button.clicked.connect(self._on_shift_offset_clicked)

        self.nudge_back_button = QPushButton("-100ms", parent)
        self.nudge_back_button.clicked.connect(lambda: self.shift_all_timestamps(-100))

        self.nudge_fwd_button = QPushButton("+100ms", parent)
        self.nudge_fwd_button.clicked.connect(lambda: self.shift_all_timestamps(100))

        self.auto_sync_lines_button = QPushButton(parent)
        self.auto_sync_lines_button.clicked.connect(
            lambda: self.open_word_sync_dialog(SyncLevel.LINE)
        )

        self.sort_button = QPushButton(parent)
        self.sort_button.clicked.connect(self.sort_lines_by_time)

        tools_row.addWidget(self._offset_label)
        tools_row.addWidget(self.offset_spin)
        tools_row.addWidget(self.shift_apply_button)
        tools_row.addWidget(self.nudge_back_button)
        tools_row.addWidget(self.nudge_fwd_button)
        tools_row.addStretch(1)
        tools_row.addWidget(self.auto_sync_lines_button)
        tools_row.addWidget(self.sort_button)
        layout.addLayout(tools_row)

        # Outcome of the last automatic sync, until dismissed or undone.
        self._word_sync_bar = QWidget(parent)
        word_sync_row = QHBoxLayout(self._word_sync_bar)
        word_sync_row.setContentsMargins(0, 0, 0, 0)
        word_sync_row.setSpacing(6)
        self.word_sync_banner = QLabel(self._word_sync_bar)
        self.word_sync_banner.setObjectName("infoBanner")
        self.word_sync_banner.setWordWrap(True)
        self.dismiss_word_sync_button = QPushButton(self._word_sync_bar)
        self.dismiss_word_sync_button.clicked.connect(self.dismiss_word_sync_result)
        word_sync_row.addWidget(self.word_sync_banner, stretch=1)
        word_sync_row.addWidget(self.dismiss_word_sync_button)
        layout.addWidget(self._word_sync_bar)

        splitter = QSplitter(Qt.Orientation.Vertical, parent)
        splitter.setChildrenCollapsible(False)

        # Upper pane: Lines table
        self._lines_group = QGroupBox(parent)
        lines_layout = QVBoxLayout(self._lines_group)
        lines_layout.setSpacing(6)

        line_actions = QHBoxLayout()
        self.add_line_button = QPushButton(self._lines_group)
        self.add_line_button.clicked.connect(self.add_line)

        self.delete_line_button = QPushButton(self._lines_group)
        self.delete_line_button.clicked.connect(self.delete_selected_lines)

        self.stamp_time_button = QPushButton(self._lines_group)
        self.stamp_time_button.clicked.connect(self.stamp_current_time_to_selected_line)

        self.jump_line_button = QPushButton(self._lines_group)
        self.jump_line_button.clicked.connect(self.seek_to_selected_line)

        self.clear_translations_button = QPushButton(self._lines_group)
        self.clear_translations_button.clicked.connect(self.clear_all_translations)

        self.clear_romanizations_button = QPushButton(self._lines_group)
        self.clear_romanizations_button.clicked.connect(self.clear_all_romanizations)

        line_actions.addWidget(self.add_line_button)
        line_actions.addWidget(self.delete_line_button)
        line_actions.addWidget(self.stamp_time_button)
        line_actions.addWidget(self.jump_line_button)
        line_actions.addStretch(1)
        line_actions.addWidget(self.clear_translations_button)
        line_actions.addWidget(self.clear_romanizations_button)
        lines_layout.addLayout(line_actions)

        self.lines_table = RowTable(0, 6, self._lines_group)
        self.lines_table.setObjectName("borderedTable")
        self.lines_table.setShowGrid(False)
        self.lines_table.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows
        )
        self.lines_table.setSelectionMode(
            QAbstractItemView.SelectionMode.ExtendedSelection
        )
        self.lines_table.verticalHeader().setVisible(False)
        self.lines_table.verticalHeader().setDefaultSectionSize(28)
        lines_header = self.lines_table.horizontalHeader()
        lines_header.setHighlightSections(False)
        lines_header.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        lines_header.setSectionResizeMode(1, QHeaderView.ResizeMode.Interactive)
        lines_header.setSectionResizeMode(2, QHeaderView.ResizeMode.Interactive)
        lines_header.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        lines_header.setSectionResizeMode(4, QHeaderView.ResizeMode.Interactive)
        lines_header.setSectionResizeMode(5, QHeaderView.ResizeMode.Interactive)
        self.lines_table.setColumnWidth(0, 38)
        self.lines_table.setColumnWidth(1, 96)
        self.lines_table.setColumnWidth(2, 96)
        self.lines_table.setColumnWidth(4, 150)
        self.lines_table.setColumnWidth(5, 130)
        self.lines_table.itemChanged.connect(self._on_line_item_changed)
        self.lines_table.current_row_changed.connect(self._on_line_selection_changed)
        self._line_highlight = _PlaybackDelegate(self.lines_table, self._theme_mode)
        self.lines_table.setItemDelegate(self._line_highlight)
        lines_layout.addWidget(self.lines_table)
        splitter.addWidget(self._lines_group)

        # Lower pane: Word-level sync editor for the selected line
        self._words_group = QGroupBox(parent)
        words_layout = QVBoxLayout(self._words_group)
        words_layout.setSpacing(6)

        word_actions = QHBoxLayout()
        self.add_word_button = QPushButton(self._words_group)
        self.add_word_button.clicked.connect(self.add_word)

        self.delete_word_button = QPushButton(self._words_group)
        self.delete_word_button.clicked.connect(self.delete_selected_words)

        self.split_words_button = QPushButton(self._words_group)
        self.split_words_button.clicked.connect(self.split_selected_line_into_words)

        self.auto_sync_words_button = QPushButton(self._words_group)
        self.auto_sync_words_button.clicked.connect(
            lambda: self.open_word_sync_dialog(SyncLevel.WORD)
        )

        self.clear_words_button = QPushButton(self._words_group)
        self.clear_words_button.clicked.connect(self.clear_selected_line_words)

        word_actions.addWidget(self.add_word_button)
        word_actions.addWidget(self.delete_word_button)
        word_actions.addWidget(self.split_words_button)
        word_actions.addWidget(self.auto_sync_words_button)
        word_actions.addWidget(self.clear_words_button)
        word_actions.addStretch(1)
        words_layout.addLayout(word_actions)

        # One column per word so that a whole line fits in the wide, short pane.
        self.words_table = _WordsTable(3, 0, self._words_group)
        self.words_table.setObjectName("borderedTable")
        self.words_table.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectColumns
        )
        self.words_table.setSelectionMode(
            QAbstractItemView.SelectionMode.ExtendedSelection
        )
        self.words_table.setHorizontalScrollMode(
            QAbstractItemView.ScrollMode.ScrollPerPixel
        )
        self.words_table.horizontalHeader().setVisible(False)
        self.words_table.horizontalHeader().setMinimumSectionSize(84)
        words_header = self.words_table.verticalHeader()
        words_header.setHighlightSections(False)
        words_header.setSectionsClickable(False)
        words_header.setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        words_header.setDefaultSectionSize(28)
        # Keep all three rows visible above the horizontal scroll bar.
        self.words_table.setMinimumHeight(3 * 28 + 16)
        self.words_table.itemChanged.connect(self._on_word_item_changed)
        self._word_highlight = _PlaybackDelegate(
            self.words_table, self._theme_mode, by_column=True
        )
        self.words_table.setItemDelegate(self._word_highlight)
        words_layout.addWidget(self.words_table)
        splitter.addWidget(self._words_group)

        splitter.setSizes([360, 180])
        layout.addWidget(splitter, stretch=1)

    def _build_source_tab(self, parent: QWidget) -> None:
        layout = QVBoxLayout(parent)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.setSpacing(6)

        bar = QHBoxLayout()
        self._source_fmt_label = QLabel(parent)
        self.source_format_combo = QComboBox(parent)
        for fmt in ("ttml", "elrc", "lrc"):
            self.source_format_combo.addItem("", fmt)
        self.source_format_combo.currentIndexChanged.connect(
            self._on_source_format_changed
        )

        self.compact_ttml_spans_button = QPushButton(parent)
        self.compact_ttml_spans_button.clicked.connect(self.compact_ttml_spans)

        self.apply_source_button = QPushButton(parent)
        self.apply_source_button.clicked.connect(self.apply_source_text)

        self.reload_source_button = QPushButton(parent)
        self.reload_source_button.clicked.connect(self._on_reload_source_clicked)

        bar.addWidget(self._source_fmt_label)
        bar.addWidget(self.source_format_combo)
        bar.addWidget(self.compact_ttml_spans_button)
        bar.addStretch(1)
        bar.addWidget(self.reload_source_button)
        bar.addWidget(self.apply_source_button)
        layout.addLayout(bar)

        self.source_hint_label = QLabel(parent)
        self.source_hint_label.setObjectName("mutedLabel")
        self.source_hint_label.setWordWrap(True)
        layout.addWidget(self.source_hint_label)

        self.source_error_banner = QLabel(parent)
        self.source_error_banner.setObjectName("warningBanner")
        self.source_error_banner.setWordWrap(True)
        self.source_error_banner.setVisible(False)
        layout.addWidget(self.source_error_banner)

        self.source_text_edit = QPlainTextEdit(parent)
        self.source_text_edit.setObjectName("borderedEditor")
        self.source_text_edit.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.source_text_edit.textChanged.connect(self._on_source_text_changed)
        layout.addWidget(self.source_text_edit, stretch=1)

    def _build_shortcuts(self) -> None:
        self._undo_shortcut = QShortcut(QKeySequence.StandardKey.Undo, self)
        self._undo_shortcut.activated.connect(self.undo)
        self._redo_shortcut = QShortcut(QKeySequence.StandardKey.Redo, self)
        self._redo_shortcut.activated.connect(self.redo)

        self._play_pause_shortcut = QShortcut(QKeySequence("Ctrl+Space"), self)
        self._play_pause_shortcut.setContext(Qt.ShortcutContext.WindowShortcut)
        self._play_pause_shortcut.activated.connect(self.toggle_play)

        self._add_line_shortcut = QShortcut(QKeySequence("Ctrl+R"), self)
        self._add_line_shortcut.setContext(Qt.ShortcutContext.WindowShortcut)
        self._add_line_shortcut.activated.connect(self._shortcut_add_line)

        self._delete_line_shortcut = QShortcut(QKeySequence("Ctrl+D"), self)
        self._delete_line_shortcut.setContext(Qt.ShortcutContext.WindowShortcut)
        self._delete_line_shortcut.activated.connect(self._shortcut_delete_line)

        self._jump_line_shortcut = QShortcut(QKeySequence("F3"), self)
        self._jump_line_shortcut.setContext(Qt.ShortcutContext.WindowShortcut)
        self._jump_line_shortcut.activated.connect(self._shortcut_jump_line)

        self._stamp_time_shortcut = QShortcut(QKeySequence("F4"), self)
        self._stamp_time_shortcut.setContext(Qt.ShortcutContext.WindowShortcut)
        self._stamp_time_shortcut.activated.connect(self._shortcut_stamp_time)

    def _shortcut_add_line(self) -> None:
        if self.editor_tabs.currentIndex() == 0:
            self.add_line()

    def _shortcut_delete_line(self) -> None:
        if self.editor_tabs.currentIndex() == 0:
            self.delete_selected_lines()

    def _shortcut_jump_line(self) -> None:
        if self.editor_tabs.currentIndex() == 0:
            self.seek_to_selected_line()

    def _shortcut_stamp_time(self) -> None:
        if self.editor_tabs.currentIndex() == 0:
            self.stamp_current_time_to_selected_line()

    # ------------------------------------------------------------------
    # Localization
    # ------------------------------------------------------------------
    def _t(self, key: str, **kwargs: object) -> str:
        return self._translator.t(key, **kwargs)

    def retranslate_ui(self) -> None:
        """Apply active translator strings across the editor window."""
        if self._meta_title:
            self.setWindowTitle(
                self._t("dialog.editor.title_track", title=self._meta_title)
            )
        else:
            self.setWindowTitle(self._t("dialog.editor.title"))

        self.stop_button.setToolTip(self._t("player.stop"))
        self.undo_button.setText(self._t("editor.undo"))
        self.redo_button.setText(self._t("editor.redo"))

        self.editor_tabs.setTabText(0, self._t("editor.tab.visual"))
        self.editor_tabs.setTabText(1, self._t("editor.tab.source"))

        self._offset_label.setText(self._t("editor.offset"))
        self.shift_apply_button.setText(self._t("editor.shift_apply"))
        self.auto_sync_lines_button.setText(self._t("editor.auto_sync_lines"))
        self.sort_button.setText(self._t("editor.sort_by_time"))

        self._lines_group.setTitle(self._t("editor.section.lines"))
        add_line_label = f"{self._t('editor.add_line')} (Ctrl+R)"
        delete_line_label = f"{self._t('editor.delete_line')} (Ctrl+D)"
        stamp_time_label = f"{self._t('editor.stamp_time')} (F4)"
        jump_line_label = f"{self._t('editor.jump_to_line')} (F3)"
        self.add_line_button.setText(add_line_label)
        self.add_line_button.setToolTip(add_line_label)
        self.delete_line_button.setText(delete_line_label)
        self.delete_line_button.setToolTip(delete_line_label)
        self.stamp_time_button.setText(stamp_time_label)
        self.stamp_time_button.setToolTip(stamp_time_label)
        self.jump_line_button.setText(jump_line_label)
        self.jump_line_button.setToolTip(jump_line_label)
        self.follow_checkbox.setText(self._t("editor.follow_playback"))
        self.follow_checkbox.setToolTip(self._t("editor.follow_playback.tooltip"))
        self.select_playing_checkbox.setText(self._t("editor.select_playing"))
        self.select_playing_checkbox.setToolTip(
            self._t("editor.select_playing.tooltip")
        )
        self.clear_translations_button.setText(
            self._t("editor.clear_translations")
        )
        self.clear_romanizations_button.setText(
            self._t("editor.clear_romanizations")
        )
        self.lines_table.setHorizontalHeaderLabels(
            [
                "#",
                self._t("editor.col.start"),
                self._t("editor.col.end"),
                self._t("editor.col.text"),
                self._t("editor.col.translation"),
                self._t("editor.col.romanization"),
            ]
        )

        self._words_group.setTitle(self._t("editor.section.words"))
        self.add_word_button.setText(self._t("editor.add_word"))
        self.delete_word_button.setText(self._t("editor.delete_word"))
        self.split_words_button.setText(self._t("editor.split_words"))
        self.auto_sync_words_button.setText(self._t("editor.auto_sync_words"))
        self.dismiss_word_sync_button.setText(self._t("editor.word_sync.dismiss"))
        self.clear_words_button.setText(self._t("editor.clear_words"))
        self.words_table.setVerticalHeaderLabels(
            [
                self._t("editor.col.word_text"),
                self._t("editor.col.start"),
                self._t("editor.col.end"),
            ]
        )

        self._source_fmt_label.setText(self._t("editor.source.format"))
        fmt_keys = (
            "editor.source.format.ttml",
            "editor.source.format.elrc",
            "editor.source.format.lrc",
        )
        for idx, key in enumerate(fmt_keys):
            self.source_format_combo.setItemText(idx, self._t(key))
        self.compact_ttml_spans_button.setText(
            self._t("editor.source.compact_ttml_spans")
        )
        self.apply_source_button.setText(self._t("editor.source.apply"))
        self.reload_source_button.setText(self._t("editor.source.reload"))
        self.source_hint_label.setText(self._t("editor.source.hint"))

        self.cancel_button.setText(self._t("button.cancel"))
        self.save_button.setText(self._t("editor.save_to_preview"))

        self._update_transport_ui()
        self._update_summary_label()
        self._update_word_sync_marks()
        self._update_visual_button_states()
        if self._word_sync_dialog is not None:
            self._word_sync_dialog.retranslate_ui()

    # ------------------------------------------------------------------
    # Document State, Undo/Redo, and Visual Editing Actions
    # ------------------------------------------------------------------
    def _commit_document(
        self,
        new_doc: LyricsDocument,
        *,
        record_undo: bool = True,
        refresh_lines: bool = True,
        select_row: int | None = None,
    ) -> None:
        if record_undo:
            self._undo_stack.append(self._document)
            if len(self._undo_stack) > 50:
                self._undo_stack.pop(0)
            self._redo_stack.clear()

        self._document = new_doc
        if refresh_lines:
            target_row = (
                select_row
                if select_row is not None
                else self.lines_table.currentRow()
            )
            if self._document.lines:
                target_row = max(0, min(target_row, len(self._document.lines) - 1))
            else:
                target_row = -1
            self._populate_lines_table(select_row=target_row)

        if self.editor_tabs.currentIndex() == 0:
            self._refresh_source_editor()
        self._update_undo_redo_states()
        self._update_summary_label()

    def undo(self) -> None:
        """Revert to the previous LyricsDocument snapshot."""
        if not self._undo_stack:
            return
        self._redo_stack.append(self._document)
        previous = self._undo_stack.pop()
        self._document = previous
        self._populate_lines_table(
            select_row=min(
                max(0, self.lines_table.currentRow()),
                len(self._document.lines) - 1,
            )
            if self._document.lines
            else -1
        )
        self._refresh_source_editor()
        self._update_undo_redo_states()
        self._update_summary_label()

    def redo(self) -> None:
        """Re-apply an undone LyricsDocument snapshot."""
        if not self._redo_stack:
            return
        self._undo_stack.append(self._document)
        nxt = self._redo_stack.pop()
        self._document = nxt
        self._populate_lines_table(
            select_row=min(
                max(0, self.lines_table.currentRow()),
                len(self._document.lines) - 1,
            )
            if self._document.lines
            else -1
        )
        self._refresh_source_editor()
        self._update_undo_redo_states()
        self._update_summary_label()

    def shift_all_timestamps(self, delta_ms: int) -> None:
        """Shift all line and word timestamps by delta_ms."""
        if delta_ms == 0 or not self._document.lines:
            return
        shifted = shift_document_timestamps(self._document, delta_ms)
        self._commit_document(shifted)

    def _on_shift_offset_clicked(self) -> None:
        delta = self.offset_spin.value()
        if delta != 0:
            self.shift_all_timestamps(delta)

    def sort_lines_by_time(self) -> None:
        """Sort lines chronologically by start timestamp."""
        if len(self._document.lines) < 2:
            return
        self._commit_document(sort_document_lines(self._document))

    def add_line(self) -> None:
        """Insert a new lyrics line after the selected row (or at the end)."""
        lines = list(self._document.lines)
        current = self.lines_table.currentRow()
        insert_at = current + 1 if 0 <= current < len(lines) else len(lines)

        default_start: int | None = None
        if self._position_ms > 0:
            default_start = self._position_ms
        elif insert_at > 0 and lines[insert_at - 1].start_ms is not None:
            prev = lines[insert_at - 1]
            default_start = (
                prev.end_ms if prev.end_ms is not None else (prev.start_ms or 0) + 2000
            )

        lines.insert(insert_at, LyricsLine(text="", start_ms=default_start))
        self._commit_document(
            rebuild_document(lines, base=self._document),
            select_row=insert_at,
        )

    def delete_selected_lines(self) -> None:
        """Delete all currently selected line rows."""
        rows = sorted(
            {idx.row() for idx in self.lines_table.selectionModel().selectedRows()},
            reverse=True,
        )
        if not rows:
            cur = self.lines_table.currentRow()
            if 0 <= cur < len(self._document.lines):
                rows = [cur]
        if not rows:
            return

        lines = list(self._document.lines)
        for row in rows:
            if 0 <= row < len(lines):
                lines.pop(row)

        next_row = min(rows[-1], len(lines) - 1) if lines else -1
        self._commit_document(
            rebuild_document(lines, base=self._document),
            select_row=next_row,
        )

    def stamp_current_time_to_selected_line(self) -> None:
        """Stamp current playback position onto the selected line and advance."""
        row = self.lines_table.currentRow()
        if not (0 <= row < len(self._document.lines)):
            return
        lines = list(self._document.lines)
        lines[row] = set_line_start_ms(lines[row], self._position_ms)
        next_row = min(row + 1, len(lines) - 1)
        self._commit_document(
            rebuild_document(lines, base=self._document),
            select_row=next_row,
        )

    def seek_to_selected_line(self) -> None:
        """Seek playback to the selected line's start timestamp."""
        row = self.lines_table.currentRow()
        if 0 <= row < len(self._document.lines):
            start_ms = self._document.lines[row].start_ms
            if start_ms is not None:
                self.seek_ms(start_ms)

    def clear_all_translations(self) -> None:
        """Remove translation text from all lines in one undoable action."""
        updated = clear_document_translations(self._document)
        if updated is not self._document:
            self._commit_document(updated)

    def clear_all_romanizations(self) -> None:
        """Remove romanization text from all lines in one undoable action."""
        updated = clear_document_romanizations(self._document)
        if updated is not self._document:
            self._commit_document(updated)

    # ------------------------------------------------------------------
    # Word-level Editing Actions (for selected line)
    # ------------------------------------------------------------------
    def add_word(self) -> None:
        """Append a timed word token to the currently selected line."""
        row = self.lines_table.currentRow()
        if not (0 <= row < len(self._document.lines)):
            return
        lines = list(self._document.lines)
        line = lines[row]
        words = list(line.words)
        if words:
            last = words[-1]
            w_start = last.end_ms if last.end_ms is not None else last.start_ms + 300
        else:
            w_start = line.start_ms if line.start_ms is not None else self._position_ms
        words.append(LyricsWord(start_ms=w_start, end_ms=w_start + 300, text="word "))
        new_text = "".join(w.text for w in words).strip() or line.text
        lines[row] = replace(
            line,
            start_ms=line.start_ms if line.start_ms is not None else w_start,
            text=new_text,
            words=tuple(words),
        )
        self._commit_document(
            rebuild_document(lines, base=self._document),
            select_row=row,
        )

    def delete_selected_words(self) -> None:
        """Remove selected word tokens from the currently selected line."""
        line_row = self.lines_table.currentRow()
        if not (0 <= line_row < len(self._document.lines)):
            return
        word_columns = sorted(
            {
                idx.column()
                for idx in self.words_table.selectionModel().selectedColumns()
            },
            reverse=True,
        )
        if not word_columns:
            cur = self.words_table.currentColumn()
            if cur >= 0:
                word_columns = [cur]
        if not word_columns:
            return

        lines = list(self._document.lines)
        line = lines[line_row]
        words = list(line.words)
        for col in word_columns:
            if 0 <= col < len(words):
                words.pop(col)

        new_text = "".join(w.text for w in words).strip() if words else line.text
        lines[line_row] = replace(line, text=new_text, words=tuple(words))
        self._commit_document(
            rebuild_document(lines, base=self._document),
            select_row=line_row,
        )

    def split_selected_line_into_words(self) -> None:
        """Split the selected line's text into evenly timed words for word editing."""
        row = self.lines_table.currentRow()
        if not (0 <= row < len(self._document.lines)):
            return
        lines = list(self._document.lines)
        default_dur = 3000
        if (
            row + 1 < len(lines)
            and lines[row].start_ms is not None
            and lines[row + 1].start_ms is not None
            and lines[row + 1].start_ms > lines[row].start_ms
        ):
            default_dur = lines[row + 1].start_ms - lines[row].start_ms

        lines[row] = split_line_into_words(
            lines[row], default_line_duration_ms=default_dur
        )
        self._commit_document(
            rebuild_document(lines, base=self._document),
            select_row=row,
        )

    def clear_selected_line_words(self) -> None:
        """Remove word-level timestamps from the selected line while preserving text."""
        row = self.lines_table.currentRow()
        if not (0 <= row < len(self._document.lines)):
            return
        lines = list(self._document.lines)
        if not lines[row].words:
            return
        lines[row] = replace(lines[row], words=())
        self._commit_document(
            rebuild_document(lines, base=self._document),
            select_row=row,
        )

    # ------------------------------------------------------------------
    # Automatic Line and Word Sync
    # ------------------------------------------------------------------
    def _can_auto_sync(self) -> bool:
        return self._audio_path is not None and any(
            line.text.strip() for line in self._document.lines
        )

    def open_word_sync_dialog(self, level: SyncLevel) -> WordSyncDialog | None:
        """Open the dialog that finds the time of every line or word in the audio."""
        if self._word_sync_dialog is not None or not self._can_auto_sync():
            return self._word_sync_dialog
        self.release_media()
        self._update_transport_ui()

        selected = self.lines_table.selectionModel().selectedRows()
        dialog = WordSyncDialog(
            self._translator,
            self._word_sync,
            self._document,
            self._audio_path,
            level=level,
            selected_rows={index.row() for index in selected},
            engine_id=self._settings.word_sync_engine,
            theme_mode=self._theme_mode,
            parent=self,
        )
        dialog.synced.connect(self._on_auto_synced)
        dialog.engine_selected.connect(self._on_word_sync_engine_selected)
        dialog.finished.connect(self._on_word_sync_dialog_closed)
        self._word_sync_dialog = dialog
        dialog.open()
        return dialog

    def _on_auto_synced(self, result: WordSyncResult) -> None:
        self._word_sync_result = result
        self._commit_document(result.document)

    def _on_word_sync_engine_selected(self, engine_id: str) -> None:
        self._settings.word_sync_engine = engine_id
        if self._save_settings_fn is not None:
            self._save_settings_fn()

    def _on_word_sync_dialog_closed(self, _result: int) -> None:
        if self._word_sync_dialog is not None:
            self._word_sync_dialog.deleteLater()
            self._word_sync_dialog = None

    def dismiss_word_sync_result(self) -> None:
        """Hide the outcome of the last automatic sync and its marks."""
        self._word_sync_result = None
        self._update_word_sync_marks()

    def _update_word_sync_marks(self) -> None:
        """Show the outcome of the last automatic sync and mark its doubtful lines."""
        review, guessed, unsynced = self._rows_needing_attention()
        messages: list[str] = []
        result = self._word_sync_result
        if result is not None and self._document is result.document:
            line_level = result.level == SyncLevel.LINE
            key = "editor.line_sync.done" if line_level else "editor.word_sync.done"
            messages.append(self._t(key, count=len(result.synced_rows)))
        for key, rows in (
            ("editor.word_sync.review", review),
            ("editor.word_sync.guessed", guessed),
            ("editor.word_sync.unsynced", unsynced),
        ):
            if rows:
                messages.append(self._t(key, rows=_format_row_numbers(rows)))

        self._line_highlight.set_marked([*review, *guessed])
        banner = self.word_sync_banner
        banner.setText("\n".join(messages))
        attention = review or guessed or unsynced
        banner.setObjectName("warningBanner" if attention else "infoBanner")
        # Style rules are matched against the new name only when polished again.
        banner.style().unpolish(banner)
        banner.style().polish(banner)
        self._word_sync_bar.setVisible(bool(messages))

    def _rows_needing_attention(self) -> tuple[list[int], list[int], list[int]]:
        """Return the doubtful, guessed, and unsynced rows of the last automatic sync.

        Lines are recognized by their content. So this follows lines that move, and
        leaves out lines once they are corrected and everything once it is undone.
        """
        result = self._word_sync_result
        if result is None:
            return [], [], []

        def content(line: LyricsLine) -> tuple:
            return line.text, line.start_ms, line.words

        def current(rows: Collection[int]) -> list[int]:
            contents = {content(result.document.lines[row]) for row in rows}
            return [
                row
                for row, line in enumerate(self._document.lines)
                if content(line) in contents
            ]

        if not current(result.synced_rows):
            return [], [], []
        return (
            current(result.review_rows),
            current(result.guessed_rows),
            current(result.unsynced_rows),
        )

    # ------------------------------------------------------------------
    # Table Population & Inline Cell Edits
    # ------------------------------------------------------------------
    def _populate_lines_table(self, *, select_row: int = -1) -> None:
        self._populating_lines = True
        self.lines_table.setRowCount(len(self._document.lines))
        for row, line in enumerate(self._document.lines):
            idx_item = QTableWidgetItem(str(row + 1))
            idx_item.setFlags(idx_item.flags() & ~Qt.ItemFlag.ItemIsEditable)
            idx_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)

            self.lines_table.setItem(row, 0, idx_item)
            self.lines_table.setItem(
                row, 1, QTableWidgetItem(format_editable_timestamp(line.start_ms))
            )
            self.lines_table.setItem(
                row, 2, QTableWidgetItem(format_editable_timestamp(line.end_ms))
            )
            self.lines_table.setItem(row, 3, QTableWidgetItem(line.text))
            self.lines_table.setItem(
                row, 4, QTableWidgetItem(line.translation or "")
            )
            self.lines_table.setItem(
                row, 5, QTableWidgetItem(line.romanization or "")
            )
        self._populating_lines = False

        if 0 <= select_row < len(self._document.lines):
            self._select_only_line(select_row)
            self._populate_words_table(select_row)
        else:
            self._populate_words_table(-1)
        self._update_word_sync_marks()
        self._update_playback_highlight(follow=False)
        self._update_visual_button_states()

    def _select_only_line(self, row: int) -> None:
        self.lines_table.selectRow(row)
        # While Ctrl or Shift is held, as after a shortcut, selectRow() keeps
        # other rows selected, and the next Ctrl+D would delete them as well.
        self.lines_table.selectionModel().select(
            self.lines_table.currentIndex(),
            QItemSelectionModel.SelectionFlag.ClearAndSelect
            | QItemSelectionModel.SelectionFlag.Rows,
        )

    def _populate_words_table(self, line_row: int) -> None:
        self._populating_words = True
        if not (0 <= line_row < len(self._document.lines)):
            self.words_table.setColumnCount(0)
            self._populating_words = False
            return

        words = self._document.lines[line_row].words
        self.words_table.setColumnCount(len(words))
        for col, word in enumerate(words):
            for row, value in (
                (_WORD_ROW_TEXT, word.text),
                (_WORD_ROW_START, format_editable_timestamp(word.start_ms)),
                (_WORD_ROW_END, format_editable_timestamp(word.end_ms)),
            ):
                self.words_table.setItem(row, col, QTableWidgetItem(value))
        self.words_table.resizeColumnsToContents()
        self._populating_words = False

    def _on_line_selection_changed(self) -> None:
        if self._populating_lines:
            return
        self._populate_words_table(self.lines_table.currentRow())
        self.words_table.horizontalScrollBar().setValue(0)
        self._update_playback_highlight(follow=False)
        self._update_visual_button_states()

    def _on_line_item_changed(self, item: QTableWidgetItem) -> None:
        if self._populating_lines:
            return
        row = item.row()
        col = item.column()
        if not (0 <= row < len(self._document.lines)):
            return

        lines = list(self._document.lines)
        line = lines[row]
        raw = item.text()

        try:
            if col == 1:
                new_start = parse_editable_timestamp(raw)
                updated = set_line_start_ms(line, new_start)
            elif col == 2:
                new_end = parse_editable_timestamp(raw)
                updated = replace(line, end_ms=new_end)
            elif col == 3:
                # Clear word tokens when line text changes directly so they never desync.
                if raw != line.text:
                    updated = replace(line, text=raw, words=())
                else:
                    return
            elif col == 4:
                updated = replace(line, translation=raw.strip() or None)
            elif col == 5:
                updated = replace(line, romanization=raw.strip() or None)
            else:
                return
        except ValueError:
            self._populate_lines_table(select_row=row)
            return

        if updated == line:
            return

        lines[row] = updated
        self._commit_document(
            rebuild_document(lines, base=self._document),
            refresh_lines=True,
            select_row=row,
        )

    def _on_word_item_changed(self, item: QTableWidgetItem) -> None:
        if self._populating_words:
            return
        line_row = self.lines_table.currentRow()
        if not (0 <= line_row < len(self._document.lines)):
            return
        w_col = item.column()
        field = item.row()
        lines = list(self._document.lines)
        line = lines[line_row]
        words = list(line.words)
        if not (0 <= w_col < len(words)):
            return

        word = words[w_col]
        raw = item.text()
        try:
            if field == _WORD_ROW_START:
                parsed = parse_editable_timestamp(raw)
                if parsed is None:
                    raise ValueError("Word start timestamp is required.")
                new_end = word.end_ms
                if new_end is not None and new_end < parsed:
                    new_end = parsed
                updated_word = replace(word, start_ms=parsed, end_ms=new_end)
            elif field == _WORD_ROW_END:
                parsed_end = parse_editable_timestamp(raw)
                if parsed_end is not None and parsed_end < word.start_ms:
                    parsed_end = word.start_ms
                updated_word = replace(word, end_ms=parsed_end)
            elif field == _WORD_ROW_TEXT:
                updated_word = replace(word, text=raw)
            else:
                return
        except ValueError:
            self._populate_words_table(line_row)
            return

        if updated_word == word:
            return

        words[w_col] = updated_word
        joined = "".join(w.text for w in words).strip()
        new_line_start = (
            min(line.start_ms, words[0].start_ms)
            if line.start_ms is not None
            else words[0].start_ms
        )
        lines[line_row] = replace(
            line,
            start_ms=new_line_start,
            text=joined,
            words=tuple(words),
        )
        self._commit_document(
            rebuild_document(lines, base=self._document),
            refresh_lines=True,
            select_row=line_row,
        )

    # ------------------------------------------------------------------
    # Advanced Source Text Editor (TTML / ELRC / LRC)
    # ------------------------------------------------------------------
    def _refresh_source_editor(self) -> None:
        fmt = str(self.source_format_combo.currentData() or "ttml")
        self._current_source_format = fmt
        self.compact_ttml_spans_button.setVisible(fmt == "ttml")
        rendered = format_source_text(
            self._document,
            fmt,
            title=self._meta_title,
            artist=self._meta_artist,
            album=self._meta_album,
        )
        self._populating_source = True
        self.source_text_edit.setPlainText(rendered)
        self._populating_source = False
        self._source_dirty = False
        self.source_error_banner.setVisible(False)

    def _on_source_text_changed(self) -> None:
        if not self._populating_source:
            self._source_dirty = True

    def _on_source_format_changed(self, _index: int) -> None:
        new_fmt = str(self.source_format_combo.currentData() or "ttml")
        if new_fmt == self._current_source_format:
            return
        if self._source_dirty:
            if not self.apply_source_text(fmt_override=self._current_source_format):
                # Revert combo back to previous format when current text is invalid.
                self.source_format_combo.blockSignals(True)
                idx = self.source_format_combo.findData(self._current_source_format)
                if idx >= 0:
                    self.source_format_combo.setCurrentIndex(idx)
                self.source_format_combo.blockSignals(False)
                return
        self._current_source_format = new_fmt
        self._refresh_source_editor()

    def _on_reload_source_clicked(self) -> None:
        self._refresh_source_editor()

    def compact_ttml_spans(self) -> bool:
        """Strip formatting newlines between child <span> nodes inside <p> tags."""
        raw_text = self.source_text_edit.toPlainText()
        try:
            compacted = compact_ttml_p_spans(raw_text)
        except ValueError as exc:
            self.source_error_banner.setText(str(exc))
            self.source_error_banner.setVisible(True)
            logger.warning("LyricsEditorDialog compact TTML failed: %s", exc)
            return False

        self.source_error_banner.setVisible(False)
        if compacted != raw_text:
            self._populating_source = True
            self.source_text_edit.setPlainText(compacted)
            self._populating_source = False
            self._source_dirty = True
        return True

    def apply_source_text(self, *, fmt_override: str | None = None) -> bool:
        """Parse edited source text into the active LyricsDocument."""
        fmt = fmt_override or str(self.source_format_combo.currentData() or "ttml")
        raw_text = self.source_text_edit.toPlainText()
        try:
            parsed = parse_source_text(raw_text, fmt, base=self._document)
        except ValueError as exc:
            self.source_error_banner.setText(str(exc))
            self.source_error_banner.setVisible(True)
            logger.warning("LyricsEditorDialog source parse failed (%s): %s", fmt, exc)
            return False

        self.source_error_banner.setVisible(False)
        self._source_dirty = False
        self._commit_document(parsed, refresh_lines=True, select_row=0 if parsed.lines else -1)
        return True

    def _on_tab_changed(self, index: int) -> None:
        if self._last_tab_index == 1 and index == 0 and self._source_dirty:
            if not self.apply_source_text():
                self.editor_tabs.blockSignals(True)
                self.editor_tabs.setCurrentIndex(1)
                self.editor_tabs.blockSignals(False)
                return
        elif index == 1 and not self._source_dirty:
            self._refresh_source_editor()
        self._last_tab_index = index

    # ------------------------------------------------------------------
    # Save & Close
    # ------------------------------------------------------------------
    def save_and_close(self) -> None:
        """Validate pending text edits, emit lyrics_saved, and accept the dialog."""
        if self.editor_tabs.currentIndex() == 1 and self._source_dirty:
            if not self.apply_source_text():
                return
        self.release_media()
        track_path = self._track.path if self._track is not None else None
        logger.info(
            "Saved edited lyrics: track=%s sync=%s lines=%d",
            track_path,
            self._document.sync_level.name,
            len(self._document.lines),
        )
        self.lyrics_saved.emit(track_path, self._document)
        self.accept()

    def discard_and_close(self) -> None:
        """Close the window without asking about unsaved edits."""
        self.done(QDialog.DialogCode.Rejected)

    def reject(self) -> None:
        """Close the window, or keep it open if the user wants to keep unsaved edits."""
        self._commit_typed_text()
        if self.has_unsaved_edits:
            answer = self._ask_about_unsaved_edits()
            if answer == QMessageBox.StandardButton.Save:
                self.save_and_close()
                return
            if answer != QMessageBox.StandardButton.Discard:
                return
        super().reject()

    def done(self, result: int) -> None:
        """Stop a running sync and release the audio file when the window really closes."""
        if self._word_sync_dialog is not None:
            self._word_sync_dialog.reject()
        self.release_media()
        super().done(result)

    def _commit_typed_text(self) -> None:
        """Take over text still being typed in a table cell or composed by an IME."""
        focused = self.focusWidget()
        if focused is None:
            return
        focused.clearFocus()
        # Committing closes the input of a table cell, so go back to its table.
        (focused if focused.isVisible() else focused.parentWidget()).setFocus()

    def _ask_about_unsaved_edits(self) -> QMessageBox.StandardButton:
        """Ask whether to save or discard the unsaved edits, or to keep editing."""
        standard = QMessageBox.StandardButton
        box = QMessageBox(
            QMessageBox.Icon.Question,
            self._t("dialog.unsaved.title"),
            self._t("dialog.unsaved.message"),
            standard.Save | standard.Discard | standard.Cancel,
            self,
        )
        box.button(standard.Save).setText(self._t("editor.save_to_preview"))
        box.button(standard.Discard).setText(self._t("dialog.unsaved.discard"))
        box.button(standard.Cancel).setText(self._t("button.cancel"))
        box.setDefaultButton(standard.Save)
        answer = standard(box.exec())
        box.deleteLater()
        return answer

    # ------------------------------------------------------------------
    # Lightweight Audio Playback Controls (Lazy QMediaPlayer)
    # ------------------------------------------------------------------
    def toggle_play(self) -> None:
        """Start or pause audio playback (or simulation clock if no audio file)."""
        if self._is_playing:
            self.pause_playback()
        else:
            self.play_playback()

    def play_playback(self) -> None:
        """Begin playing associated audio or fall back to simulation clock."""
        if self._audio_path is not None and self._audio_path.is_file() and _HAS_MULTIMEDIA:
            was_loaded = self._media_loaded_path == self._audio_path
            if self._ensure_media_loaded():
                self._sim_playing = False
                self._is_playing = True
                is_stopped = (
                    self._player.playbackState()  # type: ignore[union-attr]
                    == QMediaPlayer.PlaybackState.StoppedState
                )
                if (not was_loaded or is_stopped) and self._position_ms > 0:
                    self._pending_seek_ms = self._position_ms
                self._player.play()  # type: ignore[union-attr]
                self._apply_pending_seek()
                self._tick_timer.start()
                self._update_transport_ui()
                return

        self._sim_playing = True
        self._is_playing = True
        self._sim_origin_ms = self._position_ms
        self._sim_started_monotonic = time.monotonic()
        self._tick_timer.start()
        self._update_transport_ui()

    def pause_playback(self) -> None:
        """Pause playback at the current timestamp."""
        if self._sim_playing:
            self._position_ms = self._current_sim_ms()
            self._sim_playing = False
        elif self._player is not None:
            if self._pending_seek_ms is not None:
                self._position_ms = self._pending_seek_ms
                self._pending_seek_ms = None
            else:
                self._position_ms = int(self._player.position())  # type: ignore[union-attr]
            self._player.pause()  # type: ignore[union-attr]
        self._is_playing = False
        self._tick_timer.stop()
        self._update_transport_ui()

    def stop_playback(self) -> None:
        """Stop playback and reset cursor to 0."""
        self._sim_playing = False
        self._pending_seek_ms = None
        if self._player is not None:
            self._player.stop()  # type: ignore[union-attr]
        self._is_playing = False
        self._tick_timer.stop()
        self._position_ms = 0
        self._update_transport_ui()

    def seek_ms(self, ms: int) -> None:
        """Jump playback cursor to ms."""
        clamped = max(0, int(ms))
        self._position_ms = clamped
        if self._sim_playing:
            self._sim_origin_ms = clamped
            self._sim_started_monotonic = time.monotonic()
        elif self._player is not None and self._media_loaded_path is not None:
            if (
                _HAS_MULTIMEDIA
                and self._player.playbackState()  # type: ignore[union-attr]
                != QMediaPlayer.PlaybackState.StoppedState
                and self._can_seek_media_now()
            ):
                self._pending_seek_ms = None
                self._player.setPosition(clamped)  # type: ignore[union-attr]
            elif self._pending_seek_ms is not None:
                self._pending_seek_ms = clamped
        self._update_transport_ui()

    def release_media(self) -> None:
        """Stop playback and release any OS file lock held by QMediaPlayer."""
        self._sim_playing = False
        self._is_playing = False
        self._pending_seek_ms = None
        self._tick_timer.stop()
        if self._player is not None:
            self._player.stop()  # type: ignore[union-attr]
            self._player.setSource(QUrl())  # type: ignore[union-attr]
            self._media_loaded_path = None

    def _can_seek_media_now(self) -> bool:
        if (
            not _HAS_MULTIMEDIA
            or self._player is None
            or self._media_loaded_path is None
        ):
            return False
        if not self._player.isSeekable():  # type: ignore[union-attr]
            return False
        return self._player.mediaStatus() in (  # type: ignore[union-attr]
            QMediaPlayer.MediaStatus.LoadedMedia,
            QMediaPlayer.MediaStatus.BufferingMedia,
            QMediaPlayer.MediaStatus.BufferedMedia,
        )

    def _apply_pending_seek(self) -> None:
        if self._pending_seek_ms is None or self._player is None:
            return
        if not self._can_seek_media_now():
            return
        target = self._pending_seek_ms
        if self._duration_ms > 0:
            target = min(target, self._duration_ms)
        self._pending_seek_ms = None
        self._position_ms = target
        self._player.setPosition(target)  # type: ignore[union-attr]
        self._update_transport_ui()

    def _ensure_media_loaded(self) -> bool:
        if not _HAS_MULTIMEDIA or self._audio_path is None:
            return False
        if self._player is None:
            self._audio_output = QAudioOutput(self)
            self._audio_output.setVolume(1.0)
            self._player = QMediaPlayer(self)
            self._player.setAudioOutput(self._audio_output)
            self._player.durationChanged.connect(self._on_media_duration_changed)
            self._player.mediaStatusChanged.connect(self._on_media_status_changed)
            self._player.seekableChanged.connect(self._on_media_seekable_changed)
            self._player.playbackStateChanged.connect(self._on_media_state_changed)
        if self._media_loaded_path != self._audio_path:
            self._player.setSource(QUrl.fromLocalFile(str(self._audio_path)))
            self._media_loaded_path = self._audio_path
        return True

    def _on_media_duration_changed(self, duration_ms: int) -> None:
        if duration_ms > 0:
            self._duration_ms = int(duration_ms)
            self.seek_slider.setRange(0, max(1000, self._duration_ms))
            self._apply_pending_seek()
            self._update_transport_ui()

    def _on_media_status_changed(self, _status: object) -> None:
        self._apply_pending_seek()

    def _on_media_seekable_changed(self, seekable: bool) -> None:
        if seekable:
            self._apply_pending_seek()

    def _on_media_state_changed(self, state: object) -> None:
        if _HAS_MULTIMEDIA and state == QMediaPlayer.PlaybackState.PlayingState:
            self._apply_pending_seek()
        elif _HAS_MULTIMEDIA and state == QMediaPlayer.PlaybackState.StoppedState:
            if not self._sim_playing:
                self._is_playing = False
                self._tick_timer.stop()
                self._update_transport_ui()

    def _current_sim_ms(self) -> int:
        elapsed = int((time.monotonic() - self._sim_started_monotonic) * 1000)
        return self._sim_origin_ms + max(0, elapsed)

    def _on_tick(self) -> None:
        if self._slider_dragging:
            return
        if self._sim_playing:
            pos = self._current_sim_ms()
            if self._duration_ms > 0 and pos >= self._duration_ms:
                self.stop_playback()
                return
            self._position_ms = pos
        elif self._pending_seek_ms is not None:
            self._position_ms = self._pending_seek_ms
        elif self._player is not None:
            self._position_ms = int(self._player.position())  # type: ignore[union-attr]
        self._update_transport_ui()

    def _on_slider_pressed(self) -> None:
        self._slider_dragging = True

    def _on_slider_released(self) -> None:
        self._slider_dragging = False
        self.seek_ms(self.seek_slider.value())

    def _on_slider_moved(self, value: int) -> None:
        self._position_ms = int(value)
        self.time_label.setText(
            f"{_format_ms_readout(self._position_ms)} / {_format_ms_readout(self._duration_ms)}"
        )
        self._update_playback_highlight()

    # ------------------------------------------------------------------
    # Playback Position Highlight
    # ------------------------------------------------------------------
    @staticmethod
    def _index_at_position(starts: list[int | None], position_ms: int) -> int:
        """Return the index of the latest start at or before position_ms, or -1."""
        best = -1
        best_start = -1
        # Entries may be unsorted or untimed while editing, so check all of them.
        for idx, start in enumerate(starts):
            if start is not None and best_start <= start <= position_ms:
                best, best_start = idx, start
        return best

    def _update_playback_highlight(self, *, follow: bool = True) -> None:
        """Mark the line and word at the playback position.

        The selection is the target of editing actions such as stamping the
        current time, so it only moves along when the user has asked for that.
        With follow=False, as after an edit, nothing is scrolled or selected.
        """
        lines = self._document.lines
        line_row = self._index_at_position(
            [line.start_ms for line in lines], self._position_ms
        )
        line_changed = self._line_highlight.set_section(line_row)
        selected = follow and line_changed and self._select_playing_line()

        # The words table shows the selected line, so look at it after selecting.
        word_index = -1
        if line_row >= 0 and line_row == self.lines_table.currentRow():
            word_index = self._index_at_position(
                [word.start_ms for word in lines[line_row].words], self._position_ms
            )

        word_changed = self._word_highlight.set_section(word_index)
        if follow and line_changed:
            self._follow_section(
                self.lines_table,
                line_row,
                QAbstractItemView.ScrollHint.PositionAtCenter,
            )
        if selected:
            # The words were just replaced; without a layout they cannot be scrolled.
            self.words_table.doItemsLayout()
        if follow and (word_changed or selected):
            self._follow_section(
                self.words_table,
                word_index,
                QAbstractItemView.ScrollHint.EnsureVisible,
            )

    def _follow_section(
        self, table: QTableWidget, index: int, hint: QAbstractItemView.ScrollHint
    ) -> None:
        by_column = table is self.words_table
        item = table.item(0, index) if by_column else table.item(index, 0)
        if item is None or not self.follow_checkbox.isChecked():
            return
        # Do not scroll a cell away while the user is typing in it.
        if self._is_typing_in(table):
            return
        horizontal = table.horizontalScrollBar().value()
        table.scrollToItem(item, hint)
        if not by_column:
            table.horizontalScrollBar().setValue(horizontal)

    @staticmethod
    def _is_typing_in(table: QTableWidget) -> bool:
        focused = QApplication.focusWidget()
        return focused is not None and table.viewport().isAncestorOf(focused)

    def _select_playing_line(self) -> bool:
        """Select the highlighted line if the user wants that; return True if done."""
        table = self.lines_table
        row = self._line_highlight.section
        if row < 0 or not self.select_playing_checkbox.isChecked():
            return False
        # Selecting another line would end the input in either table.
        if self._is_typing_in(table) or self._is_typing_in(self.words_table):
            return False
        column = max(0, table.currentColumn())
        # Scrolling has its own option, so do not let Qt scroll to the selection.
        table.setAutoScroll(False)
        self._select_only_line(row)
        table.selectionModel().setCurrentIndex(
            table.model().index(row, column),
            QItemSelectionModel.SelectionFlag.NoUpdate,
        )
        table.setAutoScroll(True)
        return True

    def _on_follow_toggled(self, enabled: bool) -> None:
        if enabled:
            self._follow_section(
                self.lines_table,
                self._line_highlight.section,
                QAbstractItemView.ScrollHint.PositionAtCenter,
            )

    def _on_select_playing_toggled(self, enabled: bool) -> None:
        if enabled:
            self._select_playing_line()

    def _update_transport_ui(self) -> None:
        icon_color = get_theme_palette(self._theme_mode).player_icon
        if self._is_playing:
            self.play_button.setIcon(_make_player_icon("pause", color=icon_color))
            self.play_button.setToolTip(f"{self._t('player.pause')} (Ctrl+Space)")
        else:
            self.play_button.setIcon(_make_player_icon("play", color=icon_color))
            self.play_button.setToolTip(f"{self._t('player.play')} (Ctrl+Space)")

        if not self._slider_dragging:
            if self._position_ms > self.seek_slider.maximum():
                self.seek_slider.setMaximum(self._position_ms + 5000)
            self.seek_slider.blockSignals(True)
            self.seek_slider.setValue(self._position_ms)
            self.seek_slider.blockSignals(False)

        self.time_label.setText(
            f"{_format_ms_readout(self._position_ms)} / {_format_ms_readout(self._duration_ms)}"
        )
        self._update_playback_highlight()

    # ------------------------------------------------------------------
    # Helper UI States
    # ------------------------------------------------------------------
    def _update_undo_redo_states(self) -> None:
        self.undo_button.setEnabled(len(self._undo_stack) > 0)
        self.redo_button.setEnabled(len(self._redo_stack) > 0)

    def _update_visual_button_states(self) -> None:
        row = self.lines_table.currentRow()
        has_line = 0 <= row < len(self._document.lines)
        self.delete_line_button.setEnabled(has_line)
        self.stamp_time_button.setEnabled(has_line)
        self.jump_line_button.setEnabled(
            has_line and self._document.lines[row].start_ms is not None
        )
        self.clear_translations_button.setEnabled(
            any(bool(line.translation) for line in self._document.lines)
        )
        self.clear_romanizations_button.setEnabled(
            any(bool(line.romanization) for line in self._document.lines)
        )
        self.add_word_button.setEnabled(has_line)
        has_words = has_line and len(self._document.lines[row].words) > 0
        self.delete_word_button.setEnabled(has_words)
        self.clear_words_button.setEnabled(has_words)
        self.split_words_button.setEnabled(
            has_line and bool(self._document.lines[row].text.strip())
        )
        can_auto_sync = self._can_auto_sync()
        for button, tooltip_key in (
            (self.auto_sync_lines_button, "editor.auto_sync_lines.tooltip"),
            (self.auto_sync_words_button, "editor.auto_sync_words.tooltip"),
        ):
            button.setEnabled(can_auto_sync)
            button.setToolTip(
                self._t(tooltip_key if can_auto_sync else "editor.auto_sync.unavailable")
            )

    def _update_summary_label(self) -> None:
        sync_key_map = {
            SyncLevel.WORD: "sync.word",
            SyncLevel.LINE: "sync.line",
            SyncLevel.PLAIN: "sync.plain",
            SyncLevel.NONE: "sync.none",
        }
        level_label = self._t(sync_key_map.get(self._document.sync_level, "sync.none"))
        word_lines = sum(1 for line in self._document.lines if line.words)
        self.summary_label.setText(
            self._t(
                "editor.summary",
                level=level_label,
                lines=len(self._document.lines),
                word_lines=word_lines,
            )
        )

    @staticmethod
    def _estimate_doc_duration_ms(doc: LyricsDocument) -> int:
        max_ms = 0
        for line in doc.lines:
            if line.end_ms is not None:
                max_ms = max(max_ms, line.end_ms)
            elif line.start_ms is not None:
                max_ms = max(max_ms, line.start_ms + 3000)
        return max(max_ms, 60_000)
