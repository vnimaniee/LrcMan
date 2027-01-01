"""Main application window for lrcman."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import replace
import logging
from pathlib import Path

from PySide6.QtCore import QPoint, QSize, Qt, QThreadPool, QUrl
from PySide6.QtGui import (
    QAction,
    QActionGroup,
    QCloseEvent,
    QColor,
    QDesktopServices,
    QDragEnterEvent,
    QDropEvent,
    QIcon,
    QKeySequence,
    QPainter,
    QPen,
    QPixmap,
    QShowEvent,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QColorDialog,
    QComboBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QSplitter,
    QStatusBar,
    QTableWidgetItem,
    QTabWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
    QWidgetAction,
)

from lrcman import __version__
from lrcman.core.logging_config import (
    configure_logging,
    get_active_log_file,
    is_debug_logging_enabled,
)
from lrcman.core.paths import get_resource_path
from lrcman.core.models import (
    AudioTrack,
    LyricsCandidate,
    LyricsDocument,
    SyncLevel,
    TrackQuery,
)
from lrcman.core.settings import (
    ACCENT_PRESETS,
    AppSettings,
    normalize_accent_preference,
)
from lrcman.i18n.translator import Translator, detect_system_language
from lrcman.services.alignment.word_sync import WordSyncService
from lrcman.services.audio_metadata import (
    AudioMetadataError,
    read_audio_metadata,
    scan_audio_files,
)
from lrcman.services.lyrics_apply import (
    apply_lyrics,
    format_elrc,
    format_lrc,
    format_ttml,
    read_existing_lyrics_text,
    resolve_sidecar_format,
)
from lrcman.services.lyrics_editor import document_from_existing_text
from lrcman.services.lyrics_search import (
    LyricsSearchService,
    SearchResponse,
    create_default_lyrics_service,
)
from lrcman.ui.editor_dialog import LyricsEditorDialog
from lrcman.ui.icons import make_mono_icon
from lrcman.ui.log_dialog import DebugLogDialog
from lrcman.ui.lyrics_preview import LyricsPlayerWidget
from lrcman.ui.row_table import RowTable
from lrcman.ui.search_dialog import (
    LyricsSearchDialog,
    StructuredQueryState,
    format_duration_text,
)
from lrcman.ui.styles import (
    ThemeMode,
    apply_app_theme,
    apply_window_titlebar_theme,
    contrast_ratio,
    get_theme_palette,
    resolve_accent_color,
    resolve_theme_mode,
    set_accent_color,
)
from lrcman.ui.workers import BatchSearchWorker

logger = logging.getLogger(__name__)


def load_app_icon() -> QIcon:
    """Load the bundled LrcMan application icon for both dev and PyInstaller runs."""
    for filename in ("lrcman.ico", "lrcman.png"):
        icon_path = get_resource_path("icons", filename)
        if icon_path.is_file():
            icon = QIcon(str(icon_path))
            if not icon.isNull():
                return icon
    return QIcon()


def _make_status_dot_icon(color_hex: str) -> QIcon:
    """Create a small crisp colored circle icon for track status indicators."""
    size = 20
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(color_hex))
    painter.drawEllipse(4, 4, 12, 12)
    painter.end()
    pixmap.setDevicePixelRatio(2.0)
    return QIcon(pixmap)


class MainWindow(QMainWindow):
    """Top-level two-pane window for managing tracks, previewing, and applying lyrics."""

    def __init__(
        self,
        translator: Translator,
        *,
        search_service: LyricsSearchService | None = None,
        word_sync_service: WordSyncService | None = None,
        settings: AppSettings | None = None,
        settings_path: Path | None = None,
        debug_logging_active: bool | None = None,
        log_file: Path | None = None,
        confirm_on_close: bool = True,
    ) -> None:
        super().__init__()
        self._translator = translator
        self._owns_service = search_service is None
        self._search_service = (
            search_service
            if search_service is not None
            else create_default_lyrics_service()
        )
        self._word_sync_service = (
            word_sync_service if word_sync_service is not None else WordSyncService()
        )
        self._settings = settings if settings is not None else AppSettings()
        self._settings_path = settings_path
        self._log_file = log_file
        self._confirm_on_close = confirm_on_close
        self._debug_logging_active = (
            debug_logging_active
            if debug_logging_active is not None
            else (self._settings.debug_logging or is_debug_logging_enabled())
        )

        self._thread_pool = QThreadPool.globalInstance()
        self._active_workers: list[object] = []
        self._batch_req_id = 0

        self._tracks: list[AudioTrack] = []
        self._track_index_by_path: dict[Path, int] = {}
        self._track_structured_queries: dict[Path, StructuredQueryState] = {}
        self._track_free_queries: dict[Path, str] = {}
        self._track_responses: dict[Path, SearchResponse] = {}
        self._track_loaded_lyrics: dict[Path, tuple[LyricsCandidate, LyricsDocument]] = {}
        self._track_status_override: dict[Path, tuple[str, dict[str, object]]] = {}

        self._current_candidate: LyricsCandidate | None = None
        self._current_document: LyricsDocument | None = None
        self._provider_actions: dict[str, QAction] = {}
        self._search_dialog: LyricsSearchDialog | None = None
        self._editor_dialog: LyricsEditorDialog | None = None
        self._log_dialog: DebugLogDialog | None = None
        self._status_icons: dict[str, QIcon] = {}
        self._active_theme: ThemeMode = resolve_theme_mode(self._settings.theme)

        self.setAcceptDrops(True)
        self.setWindowIcon(load_app_icon())
        self.resize(1160, 740)
        self.setMinimumSize(820, 520)

        self._build_actions()
        self._build_menus()
        self._build_central_ui()
        self._build_status_bar()
        self._apply_settings_to_controls()
        self._apply_theme(self._active_theme)
        self.retranslate_ui()
        self._update_action_states()

    # ------------------------------------------------------------------
    # Public helpers
    # ------------------------------------------------------------------
    @property
    def tracks(self) -> list[AudioTrack]:
        """Return currently loaded audio tracks."""
        return list(self._tracks)

    @property
    def current_document(self) -> LyricsDocument | None:
        """Return the currently loaded/previewed lyrics document, if any."""
        return self._current_document

    @property
    def search_dialog(self) -> LyricsSearchDialog | None:
        """Return the active LyricsSearchDialog instance, if open."""
        return self._search_dialog

    @property
    def editor_dialog(self) -> LyricsEditorDialog | None:
        """Return the active LyricsEditorDialog instance, if open."""
        return self._editor_dialog

    @property
    def active_theme(self) -> ThemeMode:
        """Return the currently resolved theme mode ('light' or 'dark')."""
        return self._active_theme

    def set_theme_preference(self, preference: str) -> None:
        """Switch UI theme ('auto', 'light', or 'dark'), apply live, and persist."""
        if preference not in ("auto", "light", "dark"):
            preference = "auto"
        self._settings.theme = preference
        self._active_theme = resolve_theme_mode(preference)
        self._sync_theme_menu_checks()
        self._apply_theme(self._active_theme)
        self._save_settings()

    def toggle_theme(self) -> None:
        """Toggle between light and dark themes directly."""
        next_mode = "light" if self._active_theme == "dark" else "dark"
        self.set_theme_preference(next_mode)

    def _sync_theme_menu_checks(self) -> None:
        pref = self._settings.theme
        self.act_theme_auto.setChecked(pref == "auto")
        self.act_theme_light.setChecked(pref == "light")
        self.act_theme_dark.setChecked(pref == "dark")

    def set_accent_preference(self, preference: str) -> None:
        """Switch accent ('auto', a preset id, or '#rrggbb'), apply live, and persist."""
        self._settings.accent_color = normalize_accent_preference(preference)
        self._sync_accent_menu()
        self._apply_theme(self._active_theme)
        self._save_settings()

    def _choose_custom_accent(self) -> None:
        color = QColorDialog.getColor(
            QColor(resolve_accent_color(self._settings.accent_color)),
            self,
            self._t("accent.custom.title"),
        )
        if color.isValid():
            self.set_accent_preference(color.name())
        else:
            # The menu already moved the check mark to the custom entry.
            self._sync_accent_menu()

    def _sync_accent_menu(self) -> None:
        pref = self._settings.accent_color
        is_custom = pref.startswith("#")
        self._accent_actions["custom" if is_custom else pref].setChecked(True)
        for key, action in self._accent_actions.items():
            if key != "custom":
                action.setIcon(self._accent_swatch(resolve_accent_color(key)))
            elif is_custom:
                action.setIcon(self._accent_swatch(pref))
            else:
                action.setIcon(QIcon())

    def _accent_swatch(self, color: str) -> QIcon:
        """Return a round swatch icon, with a check mark for the checked state."""
        icon = QIcon()
        for state in (QIcon.State.Off, QIcon.State.On):
            pixmap = QPixmap(32, 32)
            pixmap.setDevicePixelRatio(2.0)
            pixmap.fill(Qt.GlobalColor.transparent)
            painter = QPainter(pixmap)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(color))
            painter.drawEllipse(1, 1, 14, 14)
            if state == QIcon.State.On:
                mark = max(
                    ("#ffffff", "#000000"), key=lambda c: contrast_ratio(c, color)
                )
                pen = QPen(QColor(mark), 1.8)
                pen.setCapStyle(Qt.PenCapStyle.RoundCap)
                pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
                painter.setPen(pen)
                painter.drawPolyline([QPoint(5, 8), QPoint(7, 10), QPoint(11, 6)])
            painter.end()
            icon.addPixmap(pixmap, QIcon.Mode.Normal, state)
        return icon

    def _apply_theme(self, mode: ThemeMode) -> None:
        """Apply the theme mode and accent color to the app and child dialogs."""
        set_accent_color(resolve_accent_color(self._settings.accent_color))
        app = QApplication.instance()
        if isinstance(app, QApplication):
            apply_app_theme(app, mode)
        apply_window_titlebar_theme(self, mode)

        palette = get_theme_palette(mode)
        icon_color = palette.text_muted
        disabled_color = palette.text_faint

        self.act_add_files.setIcon(
            make_mono_icon("add_files", color=icon_color, disabled_color=disabled_color)
        )
        self.act_add_folder.setIcon(
            make_mono_icon("add_folder", color=icon_color, disabled_color=disabled_color)
        )
        self.act_search_selected.setIcon(
            make_mono_icon("search", color=icon_color, disabled_color=disabled_color)
        )
        self.act_search_all.setIcon(
            make_mono_icon("search_all", color=icon_color, disabled_color=disabled_color)
        )
        self.act_load_existing.setIcon(
            make_mono_icon(
                "load_existing", color=icon_color, disabled_color=disabled_color
            )
        )
        self.act_load_lyrics_file.setIcon(
            make_mono_icon("load_file", color=icon_color, disabled_color=disabled_color)
        )
        self.act_remove_selected.setIcon(
            make_mono_icon("remove", color=icon_color, disabled_color=disabled_color)
        )
        self.theme_toggle_button.setIcon(
            make_mono_icon(
                "sun" if mode == "dark" else "moon",
                color=icon_color,
                disabled_color=disabled_color,
            )
        )
        self.rail_settings_button.setIcon(
            make_mono_icon("settings", color=icon_color, disabled_color=disabled_color)
        )

        self.lyrics_player.apply_theme(mode)
        if self._search_dialog is not None:
            self._search_dialog.apply_theme(mode)
        if self._editor_dialog is not None:
            self._editor_dialog.apply_theme(mode)
        if self._log_dialog is not None:
            self._log_dialog.apply_theme(mode)

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        apply_window_titlebar_theme(self, self._active_theme)

    def open_editor_dialog(self) -> LyricsEditorDialog | None:
        """Open the separate Lyrics Editor window for the current or existing lyrics.

        An open editor is replaced, unless the user keeps it for its unsaved edits.
        """
        track = self._selected_track()
        if track is None and self._current_document is None:
            return None

        previous = self._editor_dialog
        if previous is not None:
            if not previous.close():  # Also resets self._editor_dialog.
                return previous
            # Saving the previous edits selects their track, so switch back.
            if track is not None and self._selected_track() != track:
                self.tracks_table.selectRow(self._track_index_by_path[track.path])

        doc = self._current_document
        if doc is None:
            existing_raw = read_existing_lyrics_text(track)
            doc = document_from_existing_text(existing_raw, track)

        # Pause/release main preview audio before opening editor transport.
        self.lyrics_player.release_media()

        title = (
            track.title
            if track is not None
            else (self._current_candidate.title if self._current_candidate else "")
        )
        artist = (
            track.artist
            if track is not None
            else (self._current_candidate.artist if self._current_candidate else "")
        )
        album = (
            track.album
            if track is not None
            else (self._current_candidate.album if self._current_candidate else "")
        )

        dialog = LyricsEditorDialog(
            self._translator,
            doc,
            track=track,
            title=title,
            artist=artist,
            album=album,
            theme_mode=self._active_theme,
            word_sync=self._word_sync_service,
            settings=self._settings,
            save_settings_fn=self._save_settings,
            parent=self,
        )
        dialog.lyrics_saved.connect(self._on_editor_lyrics_saved)
        dialog.finished.connect(self._on_editor_dialog_closed)

        self._editor_dialog = dialog
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()
        return dialog

    def _on_editor_lyrics_saved(
        self, track_path: Path | None, edited_doc: LyricsDocument
    ) -> None:
        target_track: AudioTrack | None = None
        if track_path is not None:
            row = self._track_index_by_path.get(track_path)
            if row is not None and 0 <= row < len(self._tracks):
                target_track = self._tracks[row]
        else:
            target_track = self._selected_track()

        base_candidate: LyricsCandidate | None = None
        if track_path is not None and track_path in self._track_loaded_lyrics:
            base_candidate = self._track_loaded_lyrics[track_path][0]
        elif self._current_candidate is not None:
            base_candidate = self._current_candidate

        if base_candidate is not None:
            candidate = replace(
                base_candidate,
                sync_level=edited_doc.sync_level,
                document=edited_doc,
            )
        else:
            provider_id = edited_doc.source_provider or "manual"
            candidate = LyricsCandidate(
                provider_id=provider_id,
                candidate_id="edited",
                title=target_track.title if target_track is not None else "",
                artist=target_track.artist if target_track is not None else "",
                album=target_track.album if target_track is not None else "",
                duration_ms=(
                    target_track.duration_ms if target_track is not None else None
                ),
                sync_level=edited_doc.sync_level,
                document=edited_doc,
            )

        if track_path is not None:
            self._track_loaded_lyrics[track_path] = (candidate, edited_doc)
            self._track_status_override[track_path] = (
                "status.track.loaded",
                {"level": self._sync_level_label(edited_doc.sync_level)},
            )
            self._refresh_track_row_status(track_path)
            row = self._track_index_by_path.get(track_path)
            if row is not None and self.tracks_table.currentRow() != row:
                self.tracks_table.blockSignals(True)
                self.tracks_table.selectRow(row)
                self.tracks_table.blockSignals(False)

        if target_track is not None:
            self.lyrics_player.set_audio_path(
                target_track.path, duration_ms=target_track.duration_ms
            )
        self._show_loaded_lyrics(candidate, edited_doc, track=target_track)
        self._set_status(
            self._t(
                "status.editor_saved",
                level=self._sync_level_label(edited_doc.sync_level),
            )
        )

    def _on_editor_dialog_closed(self, _result: int) -> None:
        if self._editor_dialog is not None:
            self._editor_dialog.deleteLater()
            self._editor_dialog = None
        track = self._selected_track()
        if track is not None:
            self.lyrics_player.set_audio_path(
                track.path, duration_ms=track.duration_ms
            )

    @property
    def log_dialog(self) -> DebugLogDialog | None:
        """Return the active DebugLogDialog instance, if open."""
        return self._log_dialog

    def open_debug_log_dialog(self) -> DebugLogDialog:
        """Open (or raise and refresh) the modeless Debug Log viewer dialog."""
        if self._log_dialog is None:
            self._log_dialog = DebugLogDialog(
                self._translator,
                log_file_fn=self._resolve_log_file,
                theme_mode=self._active_theme,
                parent=self,
            )
            self._log_dialog.finished.connect(self._on_log_dialog_closed)
        else:
            self._log_dialog.refresh_log()
        self._log_dialog.show()
        self._log_dialog.raise_()
        self._log_dialog.activateWindow()
        return self._log_dialog

    def open_log_folder(self) -> None:
        """Open the directory containing the debug log file in the OS file manager."""
        log_dir = self._resolve_log_file().parent
        log_dir.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(log_dir)))

    def _resolve_log_file(self) -> Path:
        return self._log_file if self._log_file is not None else get_active_log_file()

    def _on_log_dialog_closed(self, _result: int) -> None:
        if self._log_dialog is not None:
            self._log_dialog.deleteLater()
            self._log_dialog = None

    def add_paths(self, paths: Iterable[str | Path]) -> int:
        """Scan and load supported audio files from paths, returning added count."""
        audio_paths = scan_audio_files(paths, recursive=True)
        added = 0
        errors: list[str] = []

        for audio_path in audio_paths:
            if audio_path in self._track_index_by_path:
                continue
            try:
                track = read_audio_metadata(audio_path)
            except AudioMetadataError as exc:
                errors.append(str(exc))
                continue

            row = len(self._tracks)
            self._tracks.append(track)
            self._track_index_by_path[track.path] = row
            self._insert_track_row(row, track)
            added += 1

        if added > 0:
            self._set_status(self._t("status.tracks_loaded", count=added))
            if self.tracks_table.currentRow() < 0:
                self.tracks_table.selectRow(0)
        elif errors:
            QMessageBox.warning(self, self._t("dialog.error.title"), errors[0])

        self._update_action_states()
        return added

    def open_search_dialog_for_selected(self) -> LyricsSearchDialog:
        """Open the separate Lyrics Search window for the currently selected track."""
        return self.open_search_dialog(self._selected_track())

    def open_search_dialog(
        self, track: AudioTrack | None = None
    ) -> LyricsSearchDialog:
        """Open (or replace) the separate Lyrics Search window for a given track."""
        if self._search_dialog is not None:
            self._search_dialog.close()  # Also resets self._search_dialog.

        # Pause/release main preview audio so search dialog playback does not overlap.
        self.lyrics_player.release_media()

        initial_structured: StructuredQueryState | None = None
        initial_free: str | None = None
        cached_response: SearchResponse | None = None

        if track is not None:
            initial_structured = self._track_structured_queries.get(track.path)
            initial_free = self._track_free_queries.get(track.path)
            cached_response = self._track_responses.get(track.path)

        dialog = LyricsSearchDialog(
            self._translator,
            self._search_service,
            self._settings,
            enabled_providers_fn=self._enabled_provider_ids,
            save_settings_fn=self._save_settings,
            track=track,
            initial_structured=initial_structured,
            initial_free_text=initial_free,
            cached_response=cached_response,
            theme_mode=self._active_theme,
            parent=self,
        )
        dialog.lyrics_loaded.connect(self._on_dialog_lyrics_loaded)
        dialog.search_completed.connect(self._on_dialog_search_completed)
        dialog.query_edited.connect(self._on_dialog_query_edited)
        dialog.finished.connect(self._on_search_dialog_closed)

        self._search_dialog = dialog
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()
        return dialog

    def set_language_preference(self, preference: str) -> None:
        """Switch UI language ('auto', 'en', or 'ko'), retranslate, and persist."""
        if preference not in ("auto", "en", "ko"):
            preference = "auto"
        self._settings.language = preference
        resolved = (
            detect_system_language() if preference == "auto" else preference
        )
        self._translator.set_language(resolved)
        self._save_settings()
        self.retranslate_ui()

    def retranslate_ui(self) -> None:
        """Apply active translator strings across every visible widget and menu."""
        self.setWindowTitle(self._t("app.title", version=__version__))

        self._file_menu.setTitle(self._t("menu.file"))
        self._view_menu.setTitle(self._t("menu.view"))
        self._theme_menu.setTitle(self._t("menu.theme"))
        self._accent_menu.setTitle(self._t("menu.accent"))
        for key, action in self._accent_actions.items():
            action.setText(self._t(f"accent.{key}"))
        self._providers_menu.setTitle(self._t("menu.providers"))
        self._language_menu.setTitle(self._t("menu.language"))
        self._debug_menu.setTitle(self._t("menu.debug"))

        self.act_add_files.setText(self._t("action.add_files"))
        self.act_add_folder.setText(self._t("action.add_folder"))
        self.act_search_selected.setText(self._t("action.search_selected"))
        self.act_search_all.setText(self._t("action.search_all"))
        self.act_load_existing.setText(self._t("action.load_existing"))
        self.act_load_lyrics_file.setText(self._t("action.load_lyrics_file"))
        self.act_remove_selected.setText(self._t("action.remove_selected"))
        self.act_clear_tracks.setText(self._t("action.clear_tracks"))
        self.act_exit.setText(self._t("action.exit"))

        self.act_theme_auto.setText(self._t("theme.auto"))
        self.act_theme_light.setText(self._t("theme.light"))
        self.act_theme_dark.setText(self._t("theme.dark"))
        self.theme_toggle_button.setToolTip(self._t("action.toggle_theme"))
        self.rail_settings_button.setToolTip(self._t("rail.settings"))

        self.act_debug_logging.setText(self._t("action.debug_logging"))
        self.act_view_debug_log.setText(self._t("action.view_debug_log"))
        self.act_open_log_folder.setText(self._t("action.open_log_folder"))

        self.act_lang_auto.setText(self._t("lang.auto"))
        self.act_lang_en.setText(self._t("lang.en"))
        self.act_lang_ko.setText(self._t("lang.ko"))

        for provider in self._search_service.registry.list_providers(
            only_configured=False
        ):
            action = self._provider_actions.get(provider.provider_id)
            if action is not None:
                action.setText(self._t(provider.display_name_key))

        self._tracks_title_label.setText(self._t("section.tracks"))
        self._preview_title_label.setText(self._t("section.preview"))
        self._update_tracks_summary()

        self.tracks_table.setHorizontalHeaderLabels(
            [
                self._t("table.tracks.title"),
                self._t("table.tracks.artist"),
                self._t("table.tracks.format"),
                self._t("table.tracks.duration"),
                self._t("table.tracks.status"),
            ]
        )

        self.load_existing_button.setText(self._t("button.load_existing"))
        self.load_file_button.setText(self._t("button.load_file"))
        self.edit_lyrics_button.setText(self._t("button.edit_lyrics"))
        self.apply_button.setText(self._t("button.apply"))

        self.preview_tabs.setTabText(0, self._t("tab.preview"))
        self.preview_tabs.setTabText(1, self._t("tab.lrc"))
        self.preview_tabs.setTabText(2, self._t("tab.elrc"))
        self.preview_tabs.setTabText(3, self._t("tab.ttml"))
        self.preview_tabs.setTabText(4, self._t("tab.existing"))
        self.word_wrap_checkbox.setText(self._t("preview.word_wrap"))

        self.sidecar_checkbox.setText(self._t("apply.sidecar"))
        self.embed_checkbox.setText(self._t("apply.embed"))

        self._retranslate_combo(
            self.sidecar_format_combo,
            [
                ("auto", "apply.format.auto"),
                ("ttml", "apply.format.ttml"),
                ("elrc", "apply.format.elrc"),
                ("lrc", "apply.format.lrc"),
            ],
        )
        self._retranslate_combo(
            self.embed_format_combo,
            [
                ("auto", "apply.embed.auto"),
                ("elrc", "apply.embed.elrc"),
                ("lrc", "apply.embed.lrc"),
                ("plain", "apply.embed.plain"),
            ],
        )

        self.lyrics_player.retranslate_ui()
        self._update_existing_placeholder()

        self._update_loaded_source_label()
        self._refresh_all_track_statuses()
        if not self._status_label.text():
            self._set_status(self._t("status.ready"))

        if self._search_dialog is not None:
            self._search_dialog.retranslate_ui()
        if self._editor_dialog is not None:
            self._editor_dialog.retranslate_ui()
        if self._log_dialog is not None:
            self._log_dialog.retranslate_ui()

    # ------------------------------------------------------------------
    # UI Construction
    # ------------------------------------------------------------------
    def _build_actions(self) -> None:
        self.act_add_files = QAction(self)
        self.act_add_files.triggered.connect(self._on_add_files)

        self.act_add_folder = QAction(self)
        self.act_add_folder.triggered.connect(self._on_add_folder)

        self.act_search_selected = QAction(self)
        self.act_search_selected.triggered.connect(
            self.open_search_dialog_for_selected
        )

        self.act_search_all = QAction(self)
        self.act_search_all.triggered.connect(self.trigger_search_all)

        self.act_load_existing = QAction(self)
        self.act_load_existing.triggered.connect(
            self.load_existing_lyrics_for_selected
        )

        self.act_load_lyrics_file = QAction(self)
        self.act_load_lyrics_file.triggered.connect(
            self._on_load_lyrics_file_clicked
        )

        self.act_remove_selected = QAction(self)
        self.act_remove_selected.setShortcut(QKeySequence.StandardKey.Delete)
        self.act_remove_selected.setShortcutContext(
            Qt.ShortcutContext.WidgetWithChildrenShortcut
        )
        self.act_remove_selected.triggered.connect(self.remove_selected_tracks)

        self.act_clear_tracks = QAction(self)
        self.act_clear_tracks.triggered.connect(self._on_clear_tracks)

        self.act_exit = QAction(self)
        self.act_exit.triggered.connect(self.close)

        self._lang_group = QActionGroup(self)
        self._lang_group.setExclusive(True)

        self.act_lang_auto = QAction(self, checkable=True)
        self.act_lang_en = QAction(self, checkable=True)
        self.act_lang_ko = QAction(self, checkable=True)

        self.act_lang_auto.triggered.connect(
            lambda: self.set_language_preference("auto")
        )
        self.act_lang_en.triggered.connect(
            lambda: self.set_language_preference("en")
        )
        self.act_lang_ko.triggered.connect(
            lambda: self.set_language_preference("ko")
        )

        for act in (self.act_lang_auto, self.act_lang_en, self.act_lang_ko):
            self._lang_group.addAction(act)

        self._theme_group = QActionGroup(self)
        self._theme_group.setExclusive(True)

        self.act_theme_auto = QAction(self, checkable=True)
        self.act_theme_light = QAction(self, checkable=True)
        self.act_theme_dark = QAction(self, checkable=True)

        self.act_theme_auto.triggered.connect(
            lambda: self.set_theme_preference("auto")
        )
        self.act_theme_light.triggered.connect(
            lambda: self.set_theme_preference("light")
        )
        self.act_theme_dark.triggered.connect(
            lambda: self.set_theme_preference("dark")
        )

        for act in (self.act_theme_auto, self.act_theme_light, self.act_theme_dark):
            self._theme_group.addAction(act)

        self._accent_group = QActionGroup(self)
        self._accent_group.setExclusive(True)
        self._accent_actions: dict[str, QAction] = {}
        for key in ("auto", *ACCENT_PRESETS, "custom"):
            action = QAction(self, checkable=True)
            if key == "custom":
                action.triggered.connect(self._choose_custom_accent)
            else:
                action.triggered.connect(
                    lambda _checked=False, pref=key: self.set_accent_preference(pref)
                )
            self._accent_group.addAction(action)
            self._accent_actions[key] = action

        self.act_debug_logging = QAction(self, checkable=True)
        self.act_debug_logging.toggled.connect(self._on_debug_logging_toggled)

        self.act_view_debug_log = QAction(self)
        self.act_view_debug_log.triggered.connect(self.open_debug_log_dialog)

        self.act_open_log_folder = QAction(self)
        self.act_open_log_folder.triggered.connect(self.open_log_folder)

    def _build_menus(self) -> None:
        menu_bar = self.menuBar()
        self._file_menu = menu_bar.addMenu("")
        self._file_menu.addAction(self.act_add_files)
        self._file_menu.addAction(self.act_add_folder)
        self._file_menu.addSeparator()
        self._file_menu.addAction(self.act_search_selected)
        self._file_menu.addAction(self.act_search_all)
        self._file_menu.addAction(self.act_load_existing)
        self._file_menu.addAction(self.act_load_lyrics_file)
        self._file_menu.addSeparator()
        self._file_menu.addAction(self.act_remove_selected)
        self._file_menu.addAction(self.act_clear_tracks)
        self._file_menu.addSeparator()
        self._file_menu.addAction(self.act_exit)

        self._view_menu = menu_bar.addMenu("")
        self._theme_menu = self._view_menu.addMenu("")
        self._theme_menu.addAction(self.act_theme_auto)
        self._theme_menu.addAction(self.act_theme_light)
        self._theme_menu.addAction(self.act_theme_dark)
        self._accent_menu = self._view_menu.addMenu("")
        self._accent_menu.addAction(self._accent_actions["auto"])
        self._accent_menu.addSeparator()
        self._accent_menu.addAction(self._build_accent_grid_action())
        self._accent_menu.addSeparator()
        self._accent_menu.addAction(self._accent_actions["custom"])

        self._providers_menu = menu_bar.addMenu("")
        for provider in self._search_service.registry.list_providers(
            only_configured=False
        ):
            action = QAction(self, checkable=True)
            action.setData(provider.provider_id)
            action.toggled.connect(self._on_provider_toggled)
            self._providers_menu.addAction(action)
            self._provider_actions[provider.provider_id] = action

        self._language_menu = menu_bar.addMenu("")
        self._language_menu.addAction(self.act_lang_auto)
        self._language_menu.addAction(self.act_lang_en)
        self._language_menu.addAction(self.act_lang_ko)

        self._debug_menu = menu_bar.addMenu("")
        self._debug_menu.addAction(self.act_debug_logging)
        self._debug_menu.addSeparator()
        self._debug_menu.addAction(self.act_view_debug_log)
        self._debug_menu.addAction(self.act_open_log_folder)

    def _build_accent_grid_action(self) -> QWidgetAction:
        """Return a menu entry showing the accent presets as a grid of swatches."""
        columns = 4
        container = QWidget(self._accent_menu)
        grid = QGridLayout(container)
        grid.setContentsMargins(4, 2, 4, 2)
        grid.setSpacing(4)
        for idx, key in enumerate(ACCENT_PRESETS):
            # The default action supplies the icon, and its text as the tooltip.
            button = QToolButton(container)
            button.setObjectName("accentSwatch")
            button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)
            button.setIconSize(QSize(16, 16))
            button.setFixedSize(32, 28)
            button.setDefaultAction(self._accent_actions[key])
            button.clicked.connect(self._close_open_menus)
            grid.addWidget(button, idx // columns, idx % columns)
        grid_action = QWidgetAction(self._accent_menu)
        grid_action.setDefaultWidget(container)
        return grid_action

    @staticmethod
    def _close_open_menus() -> None:
        """Close the whole menu chain, as choosing a regular menu entry does."""
        while isinstance(popup := QApplication.activePopupWidget(), QMenu):
            if not popup.close():
                break

    def _make_rail_button(self, action: QAction | None = None) -> QToolButton:
        btn = QToolButton(self)
        btn.setObjectName("railButton")
        btn.setFixedSize(32, 32)
        btn.setIconSize(QSize(18, 18))
        btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)
        if action is not None:
            btn.setDefaultAction(action)
        return btn

    def _make_rail_separator(self) -> QFrame:
        sep = QFrame(self)
        sep.setObjectName("railSeparator")
        sep.setFixedWidth(22)
        return sep

    def _build_nav_rail(self) -> QFrame:
        rail = QFrame(self)
        rail.setObjectName("navRail")
        rail.setFixedWidth(46)

        rail_layout = QVBoxLayout(rail)
        rail_layout.setContentsMargins(7, 10, 7, 10)
        rail_layout.setSpacing(6)
        rail_layout.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignHCenter)

        rail_layout.addWidget(self._make_rail_button(self.act_add_files))
        rail_layout.addWidget(self._make_rail_button(self.act_add_folder))
        rail_layout.addWidget(self._make_rail_separator(), alignment=Qt.AlignmentFlag.AlignHCenter)
        rail_layout.addWidget(self._make_rail_button(self.act_search_selected))
        rail_layout.addWidget(self._make_rail_button(self.act_search_all))
        rail_layout.addWidget(self._make_rail_separator(), alignment=Qt.AlignmentFlag.AlignHCenter)
        rail_layout.addWidget(self._make_rail_button(self.act_load_existing))
        rail_layout.addWidget(self._make_rail_button(self.act_load_lyrics_file))
        rail_layout.addWidget(self._make_rail_button(self.act_remove_selected))
        rail_layout.addStretch(1)

        self.theme_toggle_button = self._make_rail_button()
        self.theme_toggle_button.clicked.connect(self.toggle_theme)
        rail_layout.addWidget(self.theme_toggle_button)

        self.rail_settings_button = self._make_rail_button()
        self.rail_settings_button.clicked.connect(self._on_rail_settings_clicked)
        rail_layout.addWidget(self.rail_settings_button)

        return rail

    def _on_rail_settings_clicked(self) -> None:
        menu = QMenu(self)
        menu.addMenu(self._theme_menu)
        menu.addMenu(self._accent_menu)
        menu.addMenu(self._providers_menu)
        menu.addMenu(self._language_menu)
        menu.addSeparator()
        menu.addMenu(self._debug_menu)
        pos = self.rail_settings_button.mapToGlobal(
            QPoint(self.rail_settings_button.width() + 4, 0)
        )
        menu.exec(pos)

    def _build_central_ui(self) -> None:
        splitter = QSplitter(Qt.Orientation.Horizontal, self)
        splitter.setChildrenCollapsible(False)
        splitter.setHandleWidth(1)

        # Left pane: loaded audio tracks (double-click to open Lyrics Search window)
        tracks_pane = QWidget(self)
        tracks_layout = QVBoxLayout(tracks_pane)
        tracks_layout.setContentsMargins(0, 0, 0, 0)
        tracks_layout.setSpacing(0)

        tracks_header_bar = QFrame(tracks_pane)
        tracks_header_bar.setObjectName("paneHeader")
        tracks_header_bar.setFixedHeight(36)
        tracks_header_layout = QHBoxLayout(tracks_header_bar)
        tracks_header_layout.setContentsMargins(12, 0, 12, 0)
        tracks_header_layout.setSpacing(8)
        self._tracks_title_label = QLabel(tracks_header_bar)
        self._tracks_title_label.setObjectName("paneTitle")
        self._tracks_summary_label = QLabel(tracks_header_bar)
        self._tracks_summary_label.setObjectName("paneMeta")
        tracks_header_layout.addWidget(self._tracks_title_label)
        tracks_header_layout.addStretch(1)
        tracks_header_layout.addWidget(self._tracks_summary_label)
        tracks_layout.addWidget(tracks_header_bar)

        self.tracks_table = RowTable(0, 5, tracks_pane)
        self.tracks_table.setShowGrid(False)
        self.tracks_table.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows
        )
        self.tracks_table.setSelectionMode(
            QAbstractItemView.SelectionMode.ExtendedSelection
        )
        self.tracks_table.setEditTriggers(
            QAbstractItemView.EditTrigger.NoEditTriggers
        )
        self.tracks_table.setContextMenuPolicy(
            Qt.ContextMenuPolicy.CustomContextMenu
        )
        self.tracks_table.customContextMenuRequested.connect(
            self._on_tracks_context_menu
        )
        self.tracks_table.addAction(self.act_remove_selected)
        self.tracks_table.verticalHeader().setVisible(False)
        self.tracks_table.verticalHeader().setDefaultSectionSize(32)
        self.tracks_table.setIconSize(QSize(10, 10))
        tracks_header = self.tracks_table.horizontalHeader()
        tracks_header.setHighlightSections(False)
        tracks_header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        tracks_header.setSectionResizeMode(1, QHeaderView.ResizeMode.Interactive)
        tracks_header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        tracks_header.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        tracks_header.setSectionResizeMode(4, QHeaderView.ResizeMode.Interactive)
        fm = self.tracks_table.fontMetrics()
        status_col_width = max(
            76,
            fm.horizontalAdvance("E+S") + 44,
            fm.horizontalAdvance("Status") + 28,
        )
        self.tracks_table.setColumnWidth(4, status_col_width)
        self.tracks_table.current_row_changed.connect(self._on_track_selected)
        # Clearing the selection does not change the current row.
        self.tracks_table.itemSelectionChanged.connect(self._update_action_states)
        self.tracks_table.cellDoubleClicked.connect(self._on_track_double_clicked)
        tracks_layout.addWidget(self.tracks_table, stretch=1)
        splitter.addWidget(tracks_pane)

        # Right pane: loaded lyrics preview and apply controls
        preview_pane = QWidget(self)
        preview_layout = QVBoxLayout(preview_pane)
        preview_layout.setContentsMargins(0, 0, 0, 0)
        preview_layout.setSpacing(0)

        preview_header_bar = QFrame(preview_pane)
        preview_header_bar.setObjectName("paneHeader")
        preview_header_bar.setFixedHeight(36)
        preview_header_layout = QHBoxLayout(preview_header_bar)
        preview_header_layout.setContentsMargins(12, 0, 12, 0)
        preview_header_layout.setSpacing(8)

        self._preview_title_label = QLabel(preview_header_bar)
        self._preview_title_label.setObjectName("paneTitle")
        self.loaded_source_label = QLabel(preview_header_bar)
        self.loaded_source_label.setObjectName("sourceBadge")
        self.loaded_source_label.setSizePolicy(
            QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed
        )
        self.loaded_source_label.setVisible(False)
        self.word_wrap_checkbox = QCheckBox(preview_header_bar)
        self.word_wrap_checkbox.toggled.connect(self._on_word_wrap_toggled)

        preview_header_layout.addWidget(self._preview_title_label)
        preview_header_layout.addWidget(
            self.loaded_source_label, alignment=Qt.AlignmentFlag.AlignVCenter
        )
        preview_header_layout.addStretch(1)
        preview_header_layout.addWidget(self.word_wrap_checkbox)
        preview_layout.addWidget(preview_header_bar)

        self.preview_tabs = QTabWidget(preview_pane)
        self.preview_tabs.setDocumentMode(True)
        self.lyrics_player = LyricsPlayerWidget(
            self._translator,
            word_wrap=self._settings.preview_word_wrap,
            theme_mode=self._active_theme,
            parent=self,
        )
        self.lrc_text = QPlainTextEdit(self)
        self.elrc_text = QPlainTextEdit(self)
        self.ttml_text = QPlainTextEdit(self)
        self.existing_text = QPlainTextEdit(self)
        self._preview_editors = (
            self.lrc_text,
            self.elrc_text,
            self.ttml_text,
            self.existing_text,
        )
        for editor in self._preview_editors:
            editor.setReadOnly(True)
            editor.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)

        self.preview_tabs.addTab(self.lyrics_player, "")
        self.preview_tabs.addTab(self.lrc_text, "")
        self.preview_tabs.addTab(self.elrc_text, "")
        self.preview_tabs.addTab(self.ttml_text, "")
        self.preview_tabs.addTab(self.existing_text, "")
        preview_layout.addWidget(self.preview_tabs, stretch=1)

        apply_footer = QFrame(preview_pane)
        apply_footer.setObjectName("applyFooter")
        apply_controls = QVBoxLayout(apply_footer)
        apply_controls.setContentsMargins(12, 8, 12, 10)
        apply_controls.setSpacing(6)

        sidecar_row = QHBoxLayout()
        sidecar_row.setSpacing(8)
        self.sidecar_checkbox = QCheckBox(apply_footer)
        self.sidecar_format_combo = QComboBox(apply_footer)
        self.sidecar_format_combo.setMinimumWidth(160)
        for value in ("auto", "ttml", "elrc", "lrc"):
            self.sidecar_format_combo.addItem("", value)
        self.sidecar_checkbox.toggled.connect(self._on_apply_options_changed)
        self.sidecar_format_combo.currentIndexChanged.connect(
            self._on_apply_options_changed
        )
        sidecar_row.addWidget(self.sidecar_checkbox)
        sidecar_row.addStretch(1)
        sidecar_row.addWidget(self.sidecar_format_combo)

        embed_row = QHBoxLayout()
        embed_row.setSpacing(8)
        self.embed_checkbox = QCheckBox(apply_footer)
        self.embed_format_combo = QComboBox(apply_footer)
        self.embed_format_combo.setMinimumWidth(160)
        for value in ("auto", "elrc", "lrc", "plain"):
            self.embed_format_combo.addItem("", value)
        self.embed_checkbox.toggled.connect(self._on_apply_options_changed)
        self.embed_format_combo.currentIndexChanged.connect(
            self._on_apply_options_changed
        )
        embed_row.addWidget(self.embed_checkbox)
        embed_row.addStretch(1)
        embed_row.addWidget(self.embed_format_combo)

        apply_btn_row = QHBoxLayout()
        apply_btn_row.setSpacing(6)
        self.load_existing_button = QPushButton(apply_footer)
        self.load_existing_button.clicked.connect(
            self.load_existing_lyrics_for_selected
        )
        self.load_file_button = QPushButton(apply_footer)
        self.load_file_button.clicked.connect(self._on_load_lyrics_file_clicked)
        apply_btn_row.addWidget(self.load_existing_button)
        apply_btn_row.addWidget(self.load_file_button)
        apply_btn_row.addStretch(1)
        self.edit_lyrics_button = QPushButton(apply_footer)
        self.edit_lyrics_button.clicked.connect(self.open_editor_dialog)
        self.apply_button = QPushButton(apply_footer)
        self.apply_button.setObjectName("primaryButton")
        self.apply_button.clicked.connect(self.apply_current_lyrics)
        apply_btn_row.addWidget(self.edit_lyrics_button)
        apply_btn_row.addWidget(self.apply_button)

        apply_controls.addLayout(sidecar_row)
        apply_controls.addLayout(embed_row)
        apply_controls.addLayout(apply_btn_row)
        preview_layout.addWidget(apply_footer)

        splitter.addWidget(preview_pane)
        splitter.setSizes([520, 580])

        container = QWidget(self)
        root_layout = QHBoxLayout(container)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(0)
        self.nav_rail = self._build_nav_rail()
        root_layout.addWidget(self.nav_rail)
        root_layout.addWidget(splitter, stretch=1)
        self.setCentralWidget(container)

    def _build_status_bar(self) -> None:
        bar = QStatusBar(self)
        self._status_label = QLabel(self)
        self._progress_bar = QProgressBar(self)
        self._progress_bar.setFixedWidth(180)
        self._progress_bar.setMaximumHeight(14)
        self._progress_bar.setTextVisible(False)
        self._progress_bar.setVisible(False)
        bar.addWidget(self._status_label, stretch=1)
        bar.addPermanentWidget(self._progress_bar)
        self.setStatusBar(bar)

    def _apply_settings_to_controls(self) -> None:
        if self._settings.language == "en":
            self.act_lang_en.setChecked(True)
        elif self._settings.language == "ko":
            self.act_lang_ko.setChecked(True)
        else:
            self.act_lang_auto.setChecked(True)

        self._sync_theme_menu_checks()
        self._sync_accent_menu()

        enabled_set = set(self._settings.enabled_providers)
        for pid, action in self._provider_actions.items():
            action.blockSignals(True)
            action.setChecked(pid in enabled_set)
            action.blockSignals(False)

        self.sidecar_checkbox.blockSignals(True)
        self.sidecar_checkbox.setChecked(self._settings.apply_sidecar)
        self.sidecar_checkbox.blockSignals(False)
        self._select_combo_data(
            self.sidecar_format_combo, self._settings.sidecar_format
        )
        self.sidecar_format_combo.setEnabled(self._settings.apply_sidecar)

        self.embed_checkbox.blockSignals(True)
        self.embed_checkbox.setChecked(self._settings.apply_embed)
        self.embed_checkbox.blockSignals(False)
        self._select_combo_data(
            self.embed_format_combo, self._settings.embed_format
        )
        self.embed_format_combo.setEnabled(self._settings.apply_embed)

        self.word_wrap_checkbox.blockSignals(True)
        self.word_wrap_checkbox.setChecked(self._settings.preview_word_wrap)
        self.word_wrap_checkbox.blockSignals(False)
        self._apply_preview_word_wrap(self._settings.preview_word_wrap)

        self.act_debug_logging.blockSignals(True)
        self.act_debug_logging.setChecked(self._debug_logging_active)
        self.act_debug_logging.blockSignals(False)

    # ------------------------------------------------------------------
    # Drag & Drop and File Actions
    # ------------------------------------------------------------------
    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
            return
        super().dragEnterEvent(event)

    def dropEvent(self, event: QDropEvent) -> None:
        urls = event.mimeData().urls()
        local_paths = [url.toLocalFile() for url in urls if url.isLocalFile()]
        if local_paths:
            self.add_paths(local_paths)
            event.acceptProposedAction()
            return
        super().dropEvent(event)

    def _on_add_files(self) -> None:
        start_dir = self._settings.last_open_dir or str(Path.home())
        files, _ = QFileDialog.getOpenFileNames(
            self,
            self._t("dialog.add_files.title"),
            start_dir,
            self._t("dialog.add_files.filter"),
        )
        if files:
            self._settings.last_open_dir = str(Path(files[0]).parent)
            self._save_settings()
            self.add_paths(files)

    def _on_add_folder(self) -> None:
        start_dir = self._settings.last_open_dir or str(Path.home())
        folder = QFileDialog.getExistingDirectory(
            self,
            self._t("dialog.add_folder.title"),
            start_dir,
        )
        if folder:
            self._settings.last_open_dir = folder
            self._save_settings()
            self.add_paths([folder])

    def remove_selected_tracks(self) -> int:
        """Remove all currently selected rows from the audio track list."""
        selected_rows = sorted(
            {idx.row() for idx in self.tracks_table.selectionModel().selectedRows()},
            reverse=True,
        )
        if not selected_rows:
            current = self.tracks_table.currentRow()
            if 0 <= current < len(self._tracks):
                selected_rows = [current]
        if not selected_rows:
            return 0
        return self.remove_tracks_at(selected_rows)

    def remove_tracks_at(self, rows: Iterable[int]) -> int:
        """Remove tracks at the given row indices and update dependent state.

        Returns 0 if the user declines to lose unsaved edits of a removed track.
        """
        unique_rows = sorted(
            {r for r in rows if 0 <= r < len(self._tracks)}, reverse=True
        )
        if not unique_rows:
            return 0

        removed_paths = {self._tracks[row].path for row in unique_rows}
        editor = self._editor_dialog
        if editor is not None and (
            editor.track is None or editor.track.path not in removed_paths
        ):
            editor = None  # It edits other lyrics and stays open.
        if editor is not None and editor.has_unsaved_edits:
            reply = QMessageBox.warning(
                self,
                self._t("dialog.unsaved.title"),
                self._t("dialog.unsaved.remove_message"),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if reply != QMessageBox.StandardButton.Yes:
                return 0

        self.tracks_table.blockSignals(True)
        for row in unique_rows:
            track = self._tracks.pop(row)
            self._track_structured_queries.pop(track.path, None)
            self._track_free_queries.pop(track.path, None)
            self._track_responses.pop(track.path, None)
            self._track_loaded_lyrics.pop(track.path, None)
            self._track_status_override.pop(track.path, None)
            self.tracks_table.removeRow(row)

        self._track_index_by_path = {
            track.path: idx for idx, track in enumerate(self._tracks)
        }

        if self._tracks:
            next_row = min(unique_rows[-1], len(self._tracks) - 1)
            self.tracks_table.selectRow(next_row)
        self.tracks_table.blockSignals(False)

        if (
            self._search_dialog is not None
            and self._search_dialog.track is not None
            and self._search_dialog.track.path in removed_paths
        ):
            self._search_dialog.close()

        if editor is not None:
            editor.discard_and_close()

        self._on_track_selected()
        self._set_status(
            self._t("status.tracks_removed", count=len(unique_rows))
        )
        return len(unique_rows)

    def _on_tracks_context_menu(self, pos: QPoint) -> None:
        item = self.tracks_table.itemAt(pos)
        if item is None:
            return
        if not item.isSelected():
            self.tracks_table.selectRow(item.row())

        menu = QMenu(self)
        menu.addAction(self.act_search_selected)
        menu.addAction(self.act_load_existing)
        menu.addAction(self.act_load_lyrics_file)
        menu.addSeparator()
        menu.addAction(self.act_remove_selected)
        menu.exec(self.tracks_table.viewport().mapToGlobal(pos))

    def _on_clear_tracks(self) -> None:
        self._tracks.clear()
        self._track_index_by_path.clear()
        self._track_structured_queries.clear()
        self._track_free_queries.clear()
        self._track_responses.clear()
        self._track_loaded_lyrics.clear()
        self._track_status_override.clear()
        self.tracks_table.setRowCount(0)
        self.lyrics_player.set_audio_path(None)
        self._clear_preview()
        self.existing_text.clear()
        self._set_status(self._t("status.ready"))
        self._update_action_states()

    # ------------------------------------------------------------------
    # Track Selection, Search Window Callbacks, and Batch Search
    # ------------------------------------------------------------------
    def _selected_track(self) -> AudioTrack | None:
        row = self.tracks_table.currentRow()
        if 0 <= row < len(self._tracks):
            return self._tracks[row]
        return None

    def _on_track_selected(self) -> None:
        track = self._selected_track()
        if track is None:
            self.lyrics_player.set_audio_path(None)
            self._clear_preview()
            self.existing_text.clear()
            self._update_action_states()
            return

        self.lyrics_player.set_audio_path(
            track.path, duration_ms=track.duration_ms
        )
        existing = read_existing_lyrics_text(track)
        self.existing_text.setPlainText(existing)

        loaded = self._track_loaded_lyrics.get(track.path)
        if loaded is not None:
            candidate, doc = loaded
            self._show_loaded_lyrics(candidate, doc, track=track)
        else:
            self._clear_preview()

        self._update_action_states()

    def _on_track_double_clicked(self, row: int, _col: int) -> None:
        if 0 <= row < len(self._tracks):
            self.tracks_table.selectRow(row)
            self.open_search_dialog(self._tracks[row])

    def _on_dialog_query_edited(
        self,
        track_path: Path | None,
        structured: StructuredQueryState,
        free_text: str,
    ) -> None:
        if track_path is None:
            return
        self._track_structured_queries[track_path] = structured
        self._track_free_queries[track_path] = free_text

    def _on_dialog_search_completed(
        self, track_path: Path | None, response: SearchResponse
    ) -> None:
        if track_path is not None:
            self._record_track_search_response(track_path, response)

    def _on_dialog_lyrics_loaded(
        self,
        track_path: Path | None,
        candidate: LyricsCandidate,
        doc: LyricsDocument,
    ) -> None:
        target_track: AudioTrack | None = None
        if track_path is not None:
            self._track_loaded_lyrics[track_path] = (candidate, doc)
            self._track_status_override[track_path] = (
                "status.track.loaded",
                {"level": self._sync_level_label(doc.sync_level)},
            )
            self._refresh_track_row_status(track_path)
            row = self._track_index_by_path.get(track_path)
            if row is not None and 0 <= row < len(self._tracks):
                target_track = self._tracks[row]
                if self.tracks_table.currentRow() != row:
                    self.tracks_table.blockSignals(True)
                    self.tracks_table.selectRow(row)
                    self.tracks_table.blockSignals(False)
                    self.lyrics_player.set_audio_path(
                        target_track.path, duration_ms=target_track.duration_ms
                    )
                    self.existing_text.setPlainText(
                        read_existing_lyrics_text(target_track)
                    )
        else:
            target_track = self._selected_track()

        self._show_loaded_lyrics(candidate, doc, track=target_track)
        self.preview_tabs.setCurrentWidget(self.lyrics_player)
        self._set_status(
            self._t(
                "status.loaded_lyrics",
                provider=self._provider_label(candidate.provider_id),
                level=self._sync_level_label(doc.sync_level),
            )
        )

    def _on_search_dialog_closed(self, _result: int) -> None:
        if self._search_dialog is not None:
            self._search_dialog.delete_when_idle()
            self._search_dialog = None
        track = self._selected_track()
        if track is not None:
            self.lyrics_player.set_audio_path(
                track.path, duration_ms=track.duration_ms
            )

    def _enabled_provider_ids(self) -> list[str]:
        return [
            pid
            for pid, action in self._provider_actions.items()
            if action.isChecked()
        ]

    def trigger_search_all(self) -> None:
        """Search lyrics across all loaded audio tracks in the background."""
        if not self._tracks:
            return
        providers = self._enabled_provider_ids()
        if not providers:
            QMessageBox.information(
                self,
                self._t("dialog.warn.title"),
                self._t("dialog.warn.no_providers"),
            )
            return

        track_queries: list[tuple[AudioTrack, TrackQuery]] = []
        for track in self._tracks:
            if self._settings.use_free_query and track.path in self._track_free_queries:
                raw_text = self._track_free_queries[track.path].strip()
                query = (
                    TrackQuery.from_search_text(raw_text)
                    if raw_text
                    else track.to_query()
                )
            elif track.path in self._track_structured_queries:
                query = (
                    self._track_structured_queries[track.path].to_track_query()
                    or track.to_query()
                )
            else:
                query = track.to_query()
            track_queries.append((track, query))

        self._batch_req_id += 1
        req_id = self._batch_req_id
        for track, _ in track_queries:
            self._track_status_override[track.path] = ("status.track.searching", {})
        self._refresh_all_track_statuses()

        self._progress_bar.setRange(0, len(track_queries))
        self._progress_bar.setValue(0)
        self._progress_bar.setVisible(True)

        worker = BatchSearchWorker(
            req_id,
            track_queries,
            self._search_service,
            providers,
            clear_cache=True,
        )
        worker.signals.progress.connect(self._on_batch_progress)
        worker.signals.track_done.connect(self._on_batch_track_done)
        worker.signals.track_failed.connect(self._on_batch_track_failed)
        worker.signals.finished.connect(self._on_batch_finished)
        self._active_workers.append(worker)
        self._thread_pool.start(worker)

    def _on_batch_progress(
        self, req_id: int, current: int, total: int, title: str
    ) -> None:
        if req_id != self._batch_req_id:
            return
        self._progress_bar.setValue(current - 1)
        self._set_status(
            self._t(
                "status.searching_batch",
                current=current,
                total=total,
                title=title,
            )
        )

    def _on_batch_track_done(
        self, req_id: int, track_path: Path, response: SearchResponse
    ) -> None:
        if req_id != self._batch_req_id:
            return
        self._record_track_search_response(track_path, response)

    def _on_batch_track_failed(
        self, req_id: int, track_path: Path, _error_message: str
    ) -> None:
        if req_id != self._batch_req_id:
            return
        self._track_status_override[track_path] = ("status.track.error", {})
        self._refresh_track_row_status(track_path)

    def _on_batch_finished(self, req_id: int, total: int) -> None:
        if req_id != self._batch_req_id:
            return
        self._progress_bar.setVisible(False)
        self._set_status(self._t("status.batch_done", total=total))

    def _record_track_search_response(
        self, track_path: Path, response: SearchResponse
    ) -> None:
        self._track_responses[track_path] = response
        if response.candidates:
            self._track_status_override[track_path] = (
                "status.track.found",
                {
                    "level": self._sync_level_label(response.matched_sync_level),
                    "count": len(response.candidates),
                },
            )
        else:
            self._track_status_override[track_path] = (
                "status.track.not_found",
                {},
            )
        self._refresh_track_row_status(track_path)

    # ------------------------------------------------------------------
    # Preview & Apply
    # ------------------------------------------------------------------
    def load_existing_lyrics_for_selected(self) -> bool:
        """Load the selected track's existing sidecar or embedded lyrics into preview."""
        track = self._selected_track()
        if track is None:
            return False

        raw_text = read_existing_lyrics_text(track)
        doc = document_from_existing_text(raw_text, track)
        if doc.sync_level == SyncLevel.NONE:
            QMessageBox.information(
                self,
                self._t("dialog.warn.title"),
                self._t("dialog.warn.no_existing_lyrics"),
            )
            return False

        candidate = LyricsCandidate(
            provider_id="existing",
            candidate_id="existing",
            title=track.title,
            artist=track.artist,
            album=track.album,
            duration_ms=track.duration_ms,
            sync_level=doc.sync_level,
            document=doc,
        )
        self._track_loaded_lyrics[track.path] = (candidate, doc)
        self._track_status_override[track.path] = (
            "status.track.loaded",
            {"level": self._sync_level_label(doc.sync_level)},
        )
        self._refresh_track_row_status(track.path)
        self._show_loaded_lyrics(candidate, doc, track=track)
        self.preview_tabs.setCurrentIndex(0)
        self._set_status(
            self._t(
                "status.loaded_existing",
                title=track.title,
                level=self._sync_level_label(doc.sync_level),
            )
        )
        logger.info(
            "Loaded existing lyrics for track=%s sync=%s lines=%d",
            track.path,
            doc.sync_level.name,
            len(doc.lines),
        )
        return True

    def load_lyrics_from_file(self, lyrics_path: str | Path) -> bool:
        """Load a local .ttml/.elrc/.lrc/.txt lyrics file into the selected track's preview."""
        track = self._selected_track()
        if track is None:
            return False

        path = Path(lyrics_path)
        try:
            raw_text = path.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            QMessageBox.critical(
                self,
                self._t("dialog.error.title"),
                str(exc),
            )
            return False

        doc = replace(
            document_from_existing_text(raw_text, track),
            source_provider="local_file",
        )
        if doc.sync_level == SyncLevel.NONE:
            QMessageBox.information(
                self,
                self._t("dialog.warn.title"),
                self._t("dialog.warn.no_existing_lyrics"),
            )
            return False

        candidate = LyricsCandidate(
            provider_id="local_file",
            candidate_id=str(path),
            title=track.title,
            artist=track.artist,
            album=track.album,
            duration_ms=track.duration_ms,
            sync_level=doc.sync_level,
            document=doc,
        )
        self._track_loaded_lyrics[track.path] = (candidate, doc)
        self._track_status_override[track.path] = (
            "status.track.loaded",
            {"level": self._sync_level_label(doc.sync_level)},
        )
        self._refresh_track_row_status(track.path)
        self._show_loaded_lyrics(candidate, doc, track=track)
        self.preview_tabs.setCurrentIndex(0)
        self._set_status(
            self._t(
                "status.loaded_local_file",
                name=path.name,
                level=self._sync_level_label(doc.sync_level),
            )
        )
        logger.info(
            "Loaded local lyrics file=%s for track=%s sync=%s lines=%d",
            path,
            track.path,
            doc.sync_level.name,
            len(doc.lines),
        )
        return True

    def _on_load_lyrics_file_clicked(self) -> None:
        track = self._selected_track()
        if track is None:
            return
        start_dir = str(track.path.parent) if track.path.parent.is_dir() else (
            self._settings.last_open_dir or str(Path.home())
        )
        file_path, _ = QFileDialog.getOpenFileName(
            self,
            self._t("dialog.load_lyrics.title"),
            start_dir,
            self._t("dialog.load_lyrics.filter"),
        )
        if file_path:
            self.load_lyrics_from_file(file_path)

    def _show_loaded_lyrics(
        self,
        candidate: LyricsCandidate,
        doc: LyricsDocument,
        *,
        track: AudioTrack | None,
    ) -> None:
        self._current_candidate = candidate
        self._current_document = doc
        title = track.title if track is not None else candidate.title
        artist = track.artist if track is not None else candidate.artist
        album = track.album if track is not None else candidate.album

        self.lyrics_player.set_document(doc)
        self.lrc_text.setPlainText(
            format_lrc(doc, title=title, artist=artist, album=album)
        )
        self.elrc_text.setPlainText(
            format_elrc(doc, title=title, artist=artist, album=album)
        )
        self.ttml_text.setPlainText(
            format_ttml(doc, title=title, artist=artist, album=album)
        )
        self._update_loaded_source_label()
        self._update_action_states()

    def _clear_preview(self) -> None:
        self._current_candidate = None
        self._current_document = None
        self.lyrics_player.clear_document()
        self.lrc_text.clear()
        self.elrc_text.clear()
        self.ttml_text.clear()
        self.loaded_source_label.setVisible(False)
        self._update_action_states()

    def _update_loaded_source_label(self) -> None:
        if self._current_candidate is None or self._current_document is None:
            self.loaded_source_label.setVisible(False)
            return
        self.loaded_source_label.setText(
            self._t(
                "label.loaded_source",
                provider=self._provider_label(self._current_candidate.provider_id),
                level=self._sync_level_label(self._current_document.sync_level),
            )
        )
        self.loaded_source_label.setVisible(True)

    def apply_current_lyrics(self) -> bool:
        """Apply the loaded LyricsDocument to the currently selected audio track."""
        track = self._selected_track()
        if track is None or self._current_document is None:
            QMessageBox.information(
                self,
                self._t("dialog.warn.title"),
                self._t("dialog.warn.no_candidate"),
            )
            return False

        save_sidecar = self.sidecar_checkbox.isChecked()
        embed_tags = self.embed_checkbox.isChecked()
        if not save_sidecar and not embed_tags:
            QMessageBox.information(
                self,
                self._t("dialog.warn.title"),
                self._t("dialog.warn.no_apply_target"),
            )
            return False

        sidecar_fmt = str(self.sidecar_format_combo.currentData() or "auto")
        embed_fmt = str(self.embed_format_combo.currentData() or "auto")

        conflicts = self._collect_overwrite_conflicts(
            track,
            self._current_document,
            save_sidecar=save_sidecar,
            sidecar_fmt=sidecar_fmt,
            embed_tags=embed_tags,
        )
        if conflicts:
            reply = QMessageBox.warning(
                self,
                self._t("dialog.overwrite.title"),
                self._t(
                    "dialog.overwrite.message",
                    items="\n".join(conflicts),
                ),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if reply != QMessageBox.StandardButton.Yes:
                self._set_status(self._t("status.apply_cancelled"))
                return False

        # Release any OS file handle held by QMediaPlayer before writing tags.
        self.lyrics_player.release_media()
        try:
            result = apply_lyrics(
                track,
                self._current_document,
                save_sidecar=save_sidecar,
                sidecar_format=sidecar_fmt,
                embed_tags=embed_tags,
                embed_format=embed_fmt,
            )
        except Exception as exc:
            self.lyrics_player.set_audio_path(
                track.path, duration_ms=track.duration_ms
            )
            QMessageBox.critical(
                self,
                self._t("dialog.error.title"),
                str(exc),
            )
            return False

        self.lyrics_player.set_audio_path(
            track.path, duration_ms=track.duration_ms
        )

        try:
            updated_track = read_audio_metadata(track.path)
            row = self._track_index_by_path.get(track.path)
            if row is not None:
                self._tracks[row] = updated_track
                self.existing_text.setPlainText(
                    read_existing_lyrics_text(updated_track)
                )
        except AudioMetadataError:
            pass

        self._track_status_override[track.path] = ("status.track.applied", {})
        self._refresh_track_row_status(track.path)

        targets: list[str] = []
        if result.sidecar_path is not None:
            targets.append(result.sidecar_path.name)
        if result.embedded_audio_path is not None:
            targets.append(result.embedded_audio_path.suffix.upper().lstrip("."))

        self._set_status(
            self._t(
                "status.applied",
                title=track.title,
                targets=", ".join(targets),
            )
        )
        return True

    def _collect_overwrite_conflicts(
        self,
        track: AudioTrack,
        doc: LyricsDocument,
        *,
        save_sidecar: bool,
        sidecar_fmt: str,
        embed_tags: bool,
    ) -> list[str]:
        """Return localized descriptions of existing targets that would be overwritten."""
        conflicts: list[str] = []
        if embed_tags and track.has_embedded_lyrics:
            conflicts.append(
                self._t(
                    "dialog.overwrite.item.embedded",
                    filename=track.path.name,
                )
            )
        if save_sidecar:
            resolved_ext = resolve_sidecar_format(doc, sidecar_fmt)
            target_sidecar = track.path.with_suffix(f".{resolved_ext}")
            if target_sidecar.is_file():
                conflicts.append(
                    self._t(
                        "dialog.overwrite.item.sidecar",
                        filename=target_sidecar.name,
                    )
                )
        return conflicts

    # ------------------------------------------------------------------
    # Settings persistence and internal helpers
    # ------------------------------------------------------------------
    def _on_provider_toggled(self) -> None:
        self._settings.enabled_providers = self._enabled_provider_ids()
        self._save_settings()

    def _on_debug_logging_toggled(self, enabled: bool) -> None:
        self._debug_logging_active = enabled
        self._settings.debug_logging = enabled
        self._save_settings()
        log_path = configure_logging(enabled, log_file=self._log_file)
        if enabled and log_path is not None:
            self._set_status(
                self._t("status.debug_logging_enabled", path=str(log_path))
            )
            logger.debug(
                "Debug logging toggled ON from GUI (tracks=%d, providers=%s)",
                len(self._tracks),
                self._enabled_provider_ids(),
            )
        else:
            self._set_status(self._t("status.debug_logging_disabled"))
        if self._log_dialog is not None:
            self._log_dialog.refresh_log()

    def _on_word_wrap_toggled(self, enabled: bool) -> None:
        self._settings.preview_word_wrap = enabled
        self._apply_preview_word_wrap(enabled)
        if self._search_dialog is not None:
            self._search_dialog.set_word_wrap(enabled)
        self._save_settings()

    def _apply_preview_word_wrap(self, enabled: bool) -> None:
        self.lyrics_player.set_word_wrap(enabled)
        mode = (
            QPlainTextEdit.LineWrapMode.WidgetWidth
            if enabled
            else QPlainTextEdit.LineWrapMode.NoWrap
        )
        for editor in self._preview_editors:
            editor.setLineWrapMode(mode)

    def _on_apply_options_changed(self) -> None:
        self._settings.apply_sidecar = self.sidecar_checkbox.isChecked()
        self._settings.sidecar_format = str(
            self.sidecar_format_combo.currentData() or "auto"
        )
        self._settings.apply_embed = self.embed_checkbox.isChecked()
        self._settings.embed_format = str(
            self.embed_format_combo.currentData() or "auto"
        )
        self.sidecar_format_combo.setEnabled(self._settings.apply_sidecar)
        self.embed_format_combo.setEnabled(self._settings.apply_embed)
        self._save_settings()
        self._update_action_states()

    def _save_settings(self) -> None:
        try:
            self._settings.save(self._settings_path)
        except OSError:
            pass

    def _insert_track_row(self, row: int, track: AudioTrack) -> None:
        self.tracks_table.insertRow(row)
        self.tracks_table.setItem(row, 0, QTableWidgetItem(track.title))
        self.tracks_table.setItem(row, 1, QTableWidgetItem(track.artist))
        self.tracks_table.setItem(
            row, 2, QTableWidgetItem(track.audio_format.upper())
        )
        self.tracks_table.setItem(
            row, 3, QTableWidgetItem(format_duration_text(track.duration_ms))
        )
        self.tracks_table.setItem(row, 4, self._make_status_item(track))

    def _refresh_track_row_status(self, track_path: Path) -> None:
        row = self._track_index_by_path.get(track_path)
        if row is None or not (0 <= row < len(self._tracks)):
            return
        self.tracks_table.setItem(
            row, 4, self._make_status_item(self._tracks[row])
        )
        self._update_tracks_summary()

    def _refresh_all_track_statuses(self) -> None:
        for track in self._tracks:
            self._refresh_track_row_status(track.path)
        self._update_tracks_summary()

    def _update_tracks_summary(self) -> None:
        total = len(self._tracks)
        applied = sum(
            1
            for track in self._tracks
            if track.has_embedded_lyrics
            or bool(track.sidecar_paths)
            or (
                self._track_status_override.get(track.path, ("", {}))[0]
                == "status.track.applied"
            )
        )
        self._tracks_summary_label.setText(
            self._t("tracks.summary", total=total, applied=applied)
        )

    def _get_status_icon(self, color_hex: str) -> QIcon:
        icon = self._status_icons.get(color_hex)
        if icon is None:
            icon = _make_status_dot_icon(color_hex)
            self._status_icons[color_hex] = icon
        return icon

    def _make_status_item(self, track: AudioTrack) -> QTableWidgetItem:
        code, color_hex, tooltip = self._track_status_badge(track)
        item = QTableWidgetItem(self._get_status_icon(color_hex), code)
        item.setToolTip(tooltip)
        item.setTextAlignment(
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft
        )
        return item

    @staticmethod
    def _sync_initial(level: SyncLevel) -> str:
        if level == SyncLevel.WORD:
            return "W"
        if level == SyncLevel.LINE:
            return "L"
        if level == SyncLevel.PLAIN:
            return "P"
        return "-"

    def _track_status_badge(self, track: AudioTrack) -> tuple[str, str, str]:
        """Return (short_code, dot_color_hex, full_translated_tooltip) for a track."""
        override = self._track_status_override.get(track.path)
        if override is not None:
            key, params = override
            if key == "status.track.searching":
                return "...", "#d97706", self._t(key)
            if key == "status.track.applied":
                return "OK", "#16a34a", self._t(key)
            if key == "status.track.not_found":
                return "NF", "#64748b", self._t(key)
            if key == "status.track.error":
                return "!", "#dc2626", self._t(key)
            if key == "status.track.found":
                response = self._track_responses.get(track.path)
                if response is not None:
                    initial = self._sync_initial(response.matched_sync_level)
                    count = len(response.candidates)
                    tooltip = self._t(
                        key,
                        level=self._sync_level_label(response.matched_sync_level),
                        count=count,
                    )
                    return f"{initial}{count}", "#4f46e5", tooltip
            if key == "status.track.loaded":
                loaded = self._track_loaded_lyrics.get(track.path)
                if loaded is not None:
                    tooltip = self._t(
                        key,
                        level=self._sync_level_label(loaded[1].sync_level),
                    )
                    return "LD", "#7c3aed", tooltip
            return "-", "#94a3b8", self._t(key, **params)

        if track.has_embedded_lyrics and track.sidecar_paths:
            return "E+S", "#059669", self._t("status.track.both")
        if track.has_embedded_lyrics:
            initial = self._sync_initial(track.embedded_lyrics_sync_level)
            tooltip = self._t(
                "status.track.embedded",
                level=self._sync_level_label(track.embedded_lyrics_sync_level),
            )
            return f"E:{initial}", "#2563eb", tooltip
        if track.sidecar_paths:
            exts = ", ".join(p.suffix for p in track.sidecar_paths)
            return "S", "#0d9488", self._t("status.track.sidecar", ext=exts)
        return "-", "#94a3b8", self._t("status.track.none")

    def _update_existing_placeholder(self) -> None:
        """Distinguish "no track selected" from "selected track has no lyrics"."""
        # The current row can outlive the selection (e.g. Ctrl+click deselect),
        # so check the highlighted rows rather than _selected_track().
        has_selection = self.tracks_table.selectionModel().hasSelection()
        key = "placeholder.no_existing" if has_selection else "placeholder.no_track"
        self.existing_text.setPlaceholderText(self._t(key))

    def _update_action_states(self) -> None:
        self._update_tracks_summary()
        self._update_existing_placeholder()
        has_tracks = len(self._tracks) > 0
        selected_track = self._selected_track()
        has_selected_track = selected_track is not None
        has_existing = bool(
            selected_track is not None
            and (selected_track.has_embedded_lyrics or selected_track.sidecar_paths)
        )
        has_doc = self._current_document is not None
        has_target = (
            self.sidecar_checkbox.isChecked() or self.embed_checkbox.isChecked()
        )
        self.act_search_all.setEnabled(has_tracks)
        self.act_load_existing.setEnabled(has_existing)
        self.act_load_lyrics_file.setEnabled(has_selected_track)
        self.act_remove_selected.setEnabled(has_selected_track)
        self.act_clear_tracks.setEnabled(has_tracks)
        self.load_existing_button.setEnabled(has_existing)
        self.load_file_button.setEnabled(has_selected_track)
        self.edit_lyrics_button.setEnabled(has_selected_track or has_doc)
        self.apply_button.setEnabled(has_selected_track and has_doc and has_target)

    def _set_status(self, message: str) -> None:
        self._status_label.setText(message)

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

    def _retranslate_combo(
        self, combo: QComboBox, entries: list[tuple[str, str]]
    ) -> None:
        combo.blockSignals(True)
        for idx, (_value, key) in enumerate(entries):
            if idx < combo.count():
                combo.setItemText(idx, self._t(key))
        combo.blockSignals(False)

    @staticmethod
    def _select_combo_data(combo: QComboBox, value: str) -> None:
        combo.blockSignals(True)
        idx = combo.findData(value)
        if idx >= 0:
            combo.setCurrentIndex(idx)
        combo.blockSignals(False)

    def closeEvent(self, event: QCloseEvent) -> None:
        if self._confirm_on_close and self.isVisible():
            loses_edits = (
                self._editor_dialog is not None
                and self._editor_dialog.has_unsaved_edits
            )
            reply = QMessageBox.question(
                self,
                self._t("dialog.exit.title"),
                self._t(
                    "dialog.unsaved.exit_message"
                    if loses_edits
                    else "dialog.exit.message"
                ),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if reply != QMessageBox.StandardButton.Yes:
                event.ignore()
                return

        self.lyrics_player.release_media()
        if self._search_dialog is not None:
            self._search_dialog.close()
        if self._editor_dialog is not None:
            self._editor_dialog.discard_and_close()
        if self._log_dialog is not None:
            self._log_dialog.close()
        self._thread_pool.waitForDone(3000)
        if self._owns_service:
            self._search_service.close()
        super().closeEvent(event)
