"""UI tests for MainWindow and separate LyricsSearchDialog using pytest-qt."""

from __future__ import annotations

from pathlib import Path
import threading

import pytest
from PySide6.QtCore import Qt, QThreadPool
from PySide6.QtWidgets import QPlainTextEdit

from lrcman import __version__
from lrcman.core.models import (
    LyricsCandidate,
    LyricsDocument,
    LyricsLine,
    LyricsWord,
    SyncLevel,
    TrackQuery,
)
from lrcman.core.settings import AppSettings
from lrcman.i18n.translator import Translator
from lrcman.services.audio_metadata import read_audio_metadata
from lrcman.services.lyrics_search import LyricsSearchService, SearchResponse
from lrcman.services.providers.base import LyricsProvider, ProviderCapability
from lrcman.services.providers.registry import ProviderRegistry
from lrcman.ui.main_window import MainWindow
from lrcman.ui.search_dialog import (
    LyricsSearchDialog,
    format_duration_input,
    parse_duration_input,
)
from tests.ui.test_row_table import (
    click_row,
    drag_rows,
    press_key,
    selected_rows,
)
from tests.unit.test_audio_metadata import _create_flac, _create_mp3


class _RecordingProvider(LyricsProvider):
    """Provider returning query-specific results and tracking cache clears."""

    provider_id = "lrclib"
    display_name_key = "provider.lrclib"
    capabilities = ProviderCapability(
        supports_word_sync=True,
        supports_line_sync=True,
        supports_plain=True,
    )

    def __init__(self) -> None:
        self.queries: list[TrackQuery] = []
        self.cache_clears = 0

    def clear_search_cache(self) -> None:
        self.cache_clears += 1

    def search(
        self,
        query: TrackQuery,
        *,
        limit: int = 10,
        target_sync_level: SyncLevel | None = None,
    ) -> list[LyricsCandidate]:
        if target_sync_level not in (None, SyncLevel.WORD):
            return []
        self.queries.append(query)
        return [
            LyricsCandidate(
                provider_id=self.provider_id,
                candidate_id=f"{query.title}|{query.artist}",
                title=query.title or query.artist,
                artist=query.artist,
                album=query.album,
                duration_ms=query.duration_ms,
                sync_level=SyncLevel.WORD,
            )
        ]

    def fetch(self, candidate: LyricsCandidate) -> LyricsDocument:
        return LyricsDocument(
            sync_level=SyncLevel.WORD,
            lines=(
                LyricsLine(
                    text=f"Lyrics for {candidate.title}",
                    start_ms=1000,
                    end_ms=2500,
                    words=(
                        LyricsWord(start_ms=1000, end_ms=1600, text="Lyrics "),
                        LyricsWord(start_ms=1600, end_ms=2000, text="for "),
                        LyricsWord(start_ms=2000, end_ms=2500, text=candidate.title),
                    ),
                ),
            ),
            plain_text=f"Lyrics for {candidate.title}",
            source_provider=self.provider_id,
        )


class _PausedProvider(_RecordingProvider):
    """Provider whose searches wait until the test resumes them."""

    def __init__(self) -> None:
        super().__init__()
        self.resume = threading.Event()

    def search(self, query: TrackQuery, **kwargs) -> list[LyricsCandidate]:
        self.resume.wait(5)
        return super().search(query, **kwargs)


def test_main_window_initializes_word_wrap_and_live_language_sync(
    qtbot, tmp_path: Path
) -> None:
    settings_path = tmp_path / "settings.json"
    service = LyricsSearchService(ProviderRegistry([_RecordingProvider()]))
    window = MainWindow(
        Translator(language="en"),
        search_service=service,
        settings=AppSettings(language="en"),
        settings_path=settings_path,
    )
    qtbot.addWidget(window)

    assert window.windowTitle() == f"LrcMan v{__version__}"
    assert not window.windowIcon().isNull()
    assert window.word_wrap_checkbox.text() == "Word wrap"
    assert window.word_wrap_checkbox.isChecked() is False
    assert window.lrc_text.lineWrapMode() == QPlainTextEdit.LineWrapMode.NoWrap
    assert window.lyrics_player.play_pause_button.text() == ""
    assert not window.lyrics_player.play_pause_button.icon().isNull()
    assert window.lyrics_player.play_pause_button.toolTip() == "Play"
    assert window.lyrics_player.stop_button.text() == ""
    assert not window.lyrics_player.stop_button.icon().isNull()
    assert window.lyrics_player.mute_button.text() == ""
    assert not window.lyrics_player.mute_button.icon().isNull()
    assert window.lyrics_player.mute_button.toolTip() == "Mute"
    assert window.apply_button.isEnabled() is False

    window.lyrics_player.mute_button.click()
    assert window.lyrics_player.mute_button.toolTip() == "Unmute"
    window.lyrics_player.mute_button.click()
    assert window.lyrics_player.mute_button.toolTip() == "Mute"

    # Open search dialog and verify visual-only preview + language sync.
    dialog = window.open_search_dialog()
    assert dialog.isVisible() is True
    assert dialog.free_query_checkbox.text() == "Free-text query"
    assert dialog.load_button.text() == "Load"
    assert not hasattr(dialog, "play_pause_button")

    window.word_wrap_checkbox.setChecked(True)
    assert window.lrc_text.lineWrapMode() == QPlainTextEdit.LineWrapMode.WidgetWidth
    assert AppSettings.load(settings_path).preview_word_wrap is True

    window.set_language_preference("ko")
    assert window.windowTitle() == f"LrcMan v{__version__}"
    assert window.word_wrap_checkbox.text() == "자동 줄바꿈"
    assert window.lyrics_player.play_pause_button.toolTip() == "재생"
    assert window.lyrics_player.stop_button.toolTip() == "정지"
    assert window.lyrics_player.mute_button.toolTip() == "음소거"
    assert dialog.free_query_checkbox.text() == "자유 검색 쿼리"
    assert dialog.load_button.text() == "불러오기"
    assert AppSettings.load(settings_path).language == "ko"


def test_double_click_opens_search_window_and_load_displays_in_main_window(
    qtbot, tmp_path: Path, monkeypatch
) -> None:
    flac_path = tmp_path / "idol.flac"
    _create_flac(flac_path)

    provider = _RecordingProvider()
    service = LyricsSearchService(ProviderRegistry([provider]))
    settings_path = tmp_path / "settings.json"
    window = MainWindow(
        Translator(language="en"),
        search_service=service,
        settings=AppSettings(
            language="en",
            apply_sidecar=True,
            sidecar_format="elrc",
            apply_embed=True,
            embed_format="elrc",
            enabled_providers=["lrclib"],
        ),
        settings_path=settings_path,
    )
    qtbot.addWidget(window)

    window.preview_tabs.setCurrentWidget(window.existing_text)
    assert window.add_paths([flac_path]) == 1
    assert window.preview_tabs.currentWidget() is window.existing_text
    assert window.search_dialog is None
    assert window.current_document is None

    # Double-clicking the audio track opens the separate Lyrics Search window.
    window.tracks_table.cellDoubleClicked.emit(0, 0)
    dialog = window.search_dialog
    assert dialog is not None
    assert dialog.isVisible() is True
    assert dialog.free_query_checkbox.isChecked() is False
    assert dialog.artist_input.text() == "YOASOBI"
    assert dialog.title_input.text() == "Idol"
    assert dialog.album_input.text() == "THE BOOK 3"
    assert dialog.duration_input.text() == "3:20"
    assert dialog.isrc_input.text() == "JPU902301234"
    assert dialog.candidates_table.rowCount() == 0
    assert dialog.load_button.isEnabled() is False

    # Search with default structured metadata inside the search dialog.
    dialog.search_button.click()
    qtbot.waitUntil(lambda: dialog.selected_document is not None, timeout=5000)
    assert "Lyrics for Idol" in dialog.lyrics_preview.plain_preview_text()
    assert dialog.lyrics_preview.line_count == 1
    assert provider.queries[-1].duration_ms == 200_000
    assert provider.queries[-1].isrc == "JPU902301234"
    assert dialog.load_button.isEnabled() is True

    # Edit all structured fields (artist, title, album, duration, ISRC) and search.
    dialog.artist_input.setText("The Weeknd")
    dialog.title_input.setText("Blinding Lights")
    dialog.album_input.setText("After Hours")
    dialog.duration_input.setText("3:35")
    dialog.isrc_input.setText("USUG11904206")
    dialog.search_button.click()
    qtbot.waitUntil(
        lambda: "Lyrics for Blinding Lights"
        in dialog.lyrics_preview.plain_preview_text(),
        timeout=5000,
    )
    assert provider.queries[-1].title == "Blinding Lights"
    assert provider.queries[-1].artist == "The Weeknd"
    assert provider.queries[-1].album == "After Hours"
    assert provider.queries[-1].duration_ms == 215_000
    assert provider.queries[-1].isrc == "USUG11904206"

    # Reset restores all 5 structured boxes back to extracted track metadata.
    dialog.reset_query_button.click()
    assert dialog.artist_input.text() == "YOASOBI"
    assert dialog.title_input.text() == "Idol"
    assert dialog.album_input.text() == "THE BOOK 3"
    assert dialog.duration_input.text() == "3:20"
    assert dialog.isrc_input.text() == "JPU902301234"

    # Switch to free-text mode: hides all structured inputs and searches strictly by free text.
    dialog.free_query_checkbox.setChecked(True)
    assert dialog._structured_query_widget.isHidden() is True
    assert dialog._free_query_widget.isHidden() is False
    assert dialog.query_input.text() == "YOASOBI - Idol"
    dialog.query_input.setText("Yoru ni Kakeru YOASOBI")
    dialog.search_button.click()
    qtbot.waitUntil(
        lambda: "Lyrics for Yoru ni Kakeru YOASOBI"
        in dialog.lyrics_preview.plain_preview_text(),
        timeout=5000,
    )
    assert provider.queries[-1].query_text == "Yoru ni Kakeru YOASOBI"
    assert provider.queries[-1].duration_ms is None
    assert provider.queries[-1].isrc is None

    # Search dialog also supports interactive playback and live karaoke sync highlighting.
    dialog.lyrics_player.seek_ms(1700)
    assert dialog.lyrics_player.lyrics_view.active_line_index == 0
    dialog_active_html = dialog.lyrics_player.lyrics_view.active_line_html()
    assert "#1d4ed8" in dialog_active_html  # Sung word ("Lyrics ")
    assert "#dbeafe" in dialog_active_html  # Currently active word ("for ")
    assert "#94a3b8" in dialog_active_html  # Upcoming word

    # Clicking 'Load' sends the selected lyrics to the main window's player preview.
    assert window.preview_tabs.currentWidget() is window.existing_text
    dialog.load_button.click()
    assert window.preview_tabs.currentWidget() is window.lyrics_player
    assert window.current_document is not None
    assert (
        "Lyrics for Yoru ni Kakeru YOASOBI"
        in window.lyrics_player.lyrics_view.plain_preview_text()
    )
    assert "<00:01.00>Lyrics " in window.elrc_text.toPlainText()
    assert "<tt" in window.ttml_text.toPlainText()
    assert window.apply_button.isEnabled() is True

    # Seeking updates active line and highlights word-by-word karaoke spans.
    window.lyrics_player.seek_ms(1700)
    assert window.lyrics_player.lyrics_view.active_line_index == 0
    active_html = window.lyrics_player.lyrics_view.active_line_html()
    assert "#1d4ed8" in active_html  # Sung word ("Lyrics ")
    assert "#dbeafe" in active_html  # Currently active word ("for ")
    assert "#94a3b8" in active_html  # Upcoming word

    # Applying prompts overwrite confirmation because the FLAC already has embedded lyrics.
    from PySide6.QtWidgets import QMessageBox

    prompts: list[str] = []

    def _confirm_yes(_parent, _title, text, *_args):
        prompts.append(text)
        return QMessageBox.StandardButton.Yes

    monkeypatch.setattr(QMessageBox, "warning", _confirm_yes)
    assert window.apply_current_lyrics() is True
    assert len(prompts) == 1
    assert "idol.flac" in prompts[0]
    status_item = window.tracks_table.item(0, 4)
    assert status_item is not None
    assert status_item.text() == "OK"
    assert not status_item.icon().isNull()
    assert status_item.toolTip() == "Applied"

    sidecar_elrc = flac_path.with_suffix(".elrc")
    assert sidecar_elrc.is_file()
    assert "Yoru ni Kakeru YOASOBI" in sidecar_elrc.read_text(encoding="utf-8")

    reloaded = read_audio_metadata(flac_path)
    assert reloaded.has_embedded_lyrics is True
    assert reloaded.embedded_lyrics_sync_level == SyncLevel.WORD


def test_reopening_search_and_editor_windows_replaces_the_open_ones(
    qtbot, tmp_path: Path
) -> None:
    flac_path = tmp_path / "a_idol.flac"
    mp3_path = tmp_path / "b_untagged.mp3"
    _create_flac(flac_path)
    _create_mp3(mp3_path, with_tags=False)

    provider = _PausedProvider()
    window = MainWindow(
        Translator(language="en"),
        search_service=LyricsSearchService(ProviderRegistry([provider])),
        settings=AppSettings(language="en", enabled_providers=["lrclib"]),
        settings_path=tmp_path / "settings.json",
    )
    qtbot.addWidget(window)
    assert window.add_paths([flac_path, mp3_path]) == 2

    # Choose another track while the open search window is still searching.
    first_search = window.open_search_dialog(window.tracks[0])
    first_search.search_button.click()
    window.tracks_table.cellDoubleClicked.emit(1, 0)
    second_search = window.search_dialog
    assert second_search is not None
    assert second_search is not first_search
    assert second_search.isVisible() is True
    assert second_search.track == window.tracks[1]

    # The abandoned search is recorded for its track without touching the new window.
    with qtbot.waitSignal(first_search.destroyed):
        provider.resume.set()
    assert window.tracks_table.item(0, 4).text() == "W1"
    assert window.search_dialog is second_search
    assert second_search.candidates_table.rowCount() == 0

    first_editor = window.open_editor_dialog()
    assert first_editor is not None
    with qtbot.waitSignal(first_editor.destroyed):
        window.edit_lyrics_button.click()
    assert window.editor_dialog is not None
    assert window.editor_dialog.isVisible() is True


def test_closed_windows_are_deleted(qtbot, tmp_path: Path, monkeypatch) -> None:
    flac_path = tmp_path / "idol.flac"
    _create_flac(flac_path)

    provider = _PausedProvider()
    service = LyricsSearchService(ProviderRegistry([provider]))
    window = MainWindow(
        Translator(language="en"),
        search_service=service,
        settings=AppSettings(language="en", enabled_providers=["lrclib"]),
        settings_path=tmp_path / "settings.json",
        log_file=tmp_path / "lrcman-test.log",
    )
    qtbot.addWidget(window)
    assert window.add_paths([flac_path]) == 1

    for open_window in (
        window.open_search_dialog_for_selected,
        window.open_editor_dialog,
        window.open_debug_log_dialog,
    ):
        dialog = open_window()
        with qtbot.waitSignal(dialog.destroyed):
            dialog.close()

    # A running search still reports its result first, but loads no lyrics.
    fetched: list[LyricsCandidate] = []
    monkeypatch.setattr(provider, "fetch", fetched.append)
    dialog = window.open_search_dialog_for_selected()
    dialog.search_button.click()
    dialog.close()
    with qtbot.waitSignal(dialog.destroyed):
        provider.resume.set()
    assert window.tracks_table.item(0, 4).text() == "W1"
    assert QThreadPool.globalInstance().waitForDone(5000)
    assert fetched == []

    def _fail(*_args, **_kwargs) -> None:
        raise RuntimeError("search failed")

    monkeypatch.setattr(service, "search", _fail)
    dialog = window.open_search_dialog_for_selected()
    dialog.search_button.click()
    with qtbot.waitSignal(dialog.destroyed):
        dialog.close()


def test_track_status_badges_and_individual_removal(
    qtbot, tmp_path: Path
) -> None:
    flac_path = tmp_path / "a_idol.flac"
    mp3_path = tmp_path / "b_untagged.mp3"
    _create_flac(flac_path)
    _create_mp3(mp3_path, with_tags=False)

    service = LyricsSearchService(ProviderRegistry([_RecordingProvider()]))
    window = MainWindow(
        Translator(language="en"),
        search_service=service,
        settings=AppSettings(language="en", enabled_providers=["lrclib"]),
        settings_path=tmp_path / "settings.json",
    )
    qtbot.addWidget(window)

    no_track_text = "Select a track to view its existing lyrics."
    no_lyrics_text = "No existing embedded or sidecar lyrics found for this track."
    assert window.existing_text.placeholderText() == no_track_text

    assert window.add_paths([flac_path, mp3_path]) == 2
    assert window.tracks_table.rowCount() == 2

    # The empty state differs between a track without lyrics and no selection.
    window.tracks_table.selectRow(1)
    assert window.existing_text.toPlainText() == ""
    assert window.existing_text.placeholderText() == no_lyrics_text
    window.tracks_table.clearSelection()
    assert window.existing_text.placeholderText() == no_track_text

    # Compact initial badges with colored dot icons and full translated tooltips.
    assert window.tracks_table.iconSize().width() == 10
    assert window.tracks_table.columnWidth(4) >= 76
    flac_status = window.tracks_table.item(0, 4)
    mp3_status = window.tracks_table.item(1, 4)
    assert flac_status is not None and flac_status.text() == "E:L"
    assert not flac_status.icon().isNull()
    assert flac_status.toolTip() == "Embedded (Line-synced)"
    assert mp3_status is not None and mp3_status.text() == "-"
    assert mp3_status.toolTip() == "No lyrics"

    # Remove only the first selected track while keeping the second intact.
    window.tracks_table.selectRow(0)
    assert window.act_remove_selected.isEnabled() is True
    assert window.remove_selected_tracks() == 1
    assert window.tracks_table.rowCount() == 1
    assert len(window.tracks) == 1
    assert window.tracks[0].path == mp3_path.resolve()

    # Removing the last remaining track clears preview and disables remove action.
    assert window.remove_selected_tracks() == 1
    assert window.tracks_table.rowCount() == 0
    assert window.act_remove_selected.isEnabled() is False
    assert window.existing_text.placeholderText() == no_track_text


def test_debug_logging_toggle_and_log_viewer_dialog(
    qtbot, tmp_path: Path
) -> None:
    from lrcman.core.logging_config import (
        is_debug_logging_enabled,
        shutdown_logging,
    )

    log_file = tmp_path / "lrcman-test.log"
    settings_path = tmp_path / "settings.json"
    service = LyricsSearchService(ProviderRegistry([_RecordingProvider()]))
    window = MainWindow(
        Translator(language="en"),
        search_service=service,
        settings=AppSettings(language="en", enabled_providers=["lrclib"]),
        settings_path=settings_path,
        debug_logging_active=False,
        log_file=log_file,
    )
    qtbot.addWidget(window)

    try:
        assert window.act_debug_logging.isChecked() is False
        window.act_debug_logging.setChecked(True)
        assert is_debug_logging_enabled() is True
        assert AppSettings.load(settings_path).debug_logging is True
        assert log_file.is_file()

        dialog = window.open_debug_log_dialog()
        qtbot.addWidget(dialog)
        assert "Debug logging enabled" in dialog.log_text.toPlainText()
        assert dialog.windowTitle() == "Debug Log"

        # Live language switching updates the open Debug Log viewer too.
        window.set_language_preference("ko")
        assert dialog.windowTitle() == "디버그 로그"

        dialog.clear_log()
        assert "Debug logging toggled ON" not in dialog.log_text.toPlainText()

        window.act_debug_logging.setChecked(False)
        assert is_debug_logging_enabled() is False
        assert AppSettings.load(settings_path).debug_logging is False
    finally:
        shutdown_logging()


def test_load_existing_and_local_lyrics_without_search(
    qtbot, tmp_path: Path
) -> None:
    flac_path = tmp_path / "a_with_lyrics.flac"
    mp3_path = tmp_path / "b_no_lyrics.mp3"
    _create_flac(flac_path)
    _create_mp3(mp3_path, with_tags=False)

    external_elrc = tmp_path / "external.elrc"
    external_elrc.write_text(
        "[00:02.00] <00:02.00>Word <00:02.50>sync", encoding="utf-8"
    )

    service = LyricsSearchService(ProviderRegistry([_RecordingProvider()]))
    window = MainWindow(
        Translator(language="en"),
        search_service=service,
        settings=AppSettings(language="en", enabled_providers=["lrclib"]),
        settings_path=tmp_path / "settings.json",
    )
    qtbot.addWidget(window)

    assert window.add_paths([flac_path, mp3_path]) == 2

    # Row 0 has embedded lyrics -> 'Load Existing' is enabled and loads directly into preview.
    window.tracks_table.selectRow(0)
    assert window.load_existing_button.isEnabled() is True
    assert window.load_file_button.isEnabled() is True
    window.load_existing_button.click()
    assert window.current_document is not None
    assert window.current_document.sync_level == SyncLevel.LINE
    assert "Line synced" in window.lyrics_player.lyrics_view.plain_preview_text()
    assert "[00:01.00]Line synced" in window.lrc_text.toPlainText()
    assert window.tracks_table.item(0, 4).text() == "LD"
    assert "Existing Lyrics" in window.loaded_source_label.text()

    # Row 1 has no existing lyrics -> 'Load Existing' is disabled, but 'Load File...' works.
    window.tracks_table.selectRow(1)
    assert window.load_existing_button.isEnabled() is False
    assert window.load_file_button.isEnabled() is True
    assert window.load_lyrics_from_file(external_elrc) is True
    assert window.current_document is not None
    assert window.current_document.sync_level == SyncLevel.WORD
    assert "<00:02.00>Word " in window.elrc_text.toPlainText()
    assert "Local File" in window.loaded_source_label.text()


def test_apply_overwrite_warning_for_embedded_and_sidecar_and_cancel(
    qtbot, tmp_path: Path, monkeypatch
) -> None:
    from PySide6.QtWidgets import QMessageBox

    flac_path = tmp_path / "track.flac"
    _create_flac(flac_path)
    existing_sidecar = flac_path.with_suffix(".lrc")
    existing_sidecar.write_text("[00:01.00]Original sidecar", encoding="utf-8")

    service = LyricsSearchService(ProviderRegistry([_RecordingProvider()]))
    window = MainWindow(
        Translator(language="en"),
        search_service=service,
        settings=AppSettings(
            language="en",
            apply_sidecar=True,
            sidecar_format="lrc",
            apply_embed=True,
            enabled_providers=["lrclib"],
        ),
        settings_path=tmp_path / "settings.json",
    )
    qtbot.addWidget(window)
    assert window.add_paths([flac_path]) == 1

    new_lrc = tmp_path / "new.lrc"
    new_lrc.write_text("[00:02.00]Replaced lyrics", encoding="utf-8")
    assert window.load_lyrics_from_file(new_lrc) is True

    # Choosing No cancels apply and leaves both existing sidecar and embedded tag untouched.
    seen_messages: list[str] = []

    def _reply_no(_parent, _title, text, *_args):
        seen_messages.append(text)
        return QMessageBox.StandardButton.No

    monkeypatch.setattr(QMessageBox, "warning", _reply_no)
    assert window.apply_current_lyrics() is False
    assert len(seen_messages) == 1
    assert "track.flac" in seen_messages[0]
    assert "track.lrc" in seen_messages[0]
    assert existing_sidecar.read_text(encoding="utf-8") == "[00:01.00]Original sidecar"

    # Choosing Yes overwrites both sidecar and embedded lyrics.
    monkeypatch.setattr(
        QMessageBox,
        "warning",
        lambda *_args: QMessageBox.StandardButton.Yes,
    )
    assert window.apply_current_lyrics() is True
    assert "Replaced lyrics" in existing_sidecar.read_text(encoding="utf-8")

    # Track with neither embedded lyrics nor existing target sidecar applies without prompting.
    clean_mp3 = tmp_path / "clean.mp3"
    _create_mp3(clean_mp3, with_tags=False)
    assert window.add_paths([clean_mp3]) == 1
    window.tracks_table.selectRow(1)
    assert window.load_lyrics_from_file(new_lrc) is True

    unexpected_calls: list[str] = []
    monkeypatch.setattr(
        QMessageBox,
        "warning",
        lambda _p, _t, text, *_a: unexpected_calls.append(text)
        or QMessageBox.StandardButton.Yes,
    )
    assert window.apply_current_lyrics() is True
    assert unexpected_calls == []


@pytest.mark.parametrize(
    ("gestures", "row"),
    [
        ([press_key(Qt.Key.Key_Down, Qt.KeyboardModifier.ControlModifier)], 1),
        ([drag_rows(0, 3)], 3),
        (
            [
                click_row(3, Qt.KeyboardModifier.ShiftModifier),
                click_row(1, button=Qt.MouseButton.RightButton),
            ],
            1,
        ),
        ([click_row(2, Qt.KeyboardModifier.ControlModifier)] * 2, 0),
    ],
    ids=["ctrl_down", "drag", "right_click_in_range", "ctrl_click_off"],
)
def test_shown_lyrics_are_applied_to_the_highlighted_track(
    qtbot, tmp_path: Path, gestures, row: int
) -> None:
    window = MainWindow(
        Translator(language="en"),
        search_service=LyricsSearchService(ProviderRegistry([_RecordingProvider()])),
        settings=AppSettings(language="en"),
        settings_path=tmp_path / "settings.json",
        confirm_on_close=False,
    )
    qtbot.addWidget(window)
    tracks = [tmp_path / f"track{i}.flac" for i in range(4)]
    for path in tracks:
        _create_flac(path)
    window.add_paths(tracks)
    table = window.tracks_table
    for i in range(4):
        lyrics_path = tmp_path / f"lyrics{i}.txt"
        lyrics_path.write_text(f"[00:01.00]Lyrics {i}", encoding="utf-8")
        table.selectRow(i)
        assert window.load_lyrics_from_file(lyrics_path) is True
    window.sidecar_checkbox.setChecked(True)
    window.embed_checkbox.setChecked(False)
    window.show()
    qtbot.waitExposed(window)

    table.selectRow(0)
    for gesture in gestures:
        gesture(table)
    # Qt remembers the modifiers of the last key event, also in later tests.
    qtbot.keyRelease(table, Qt.Key.Key_Control)

    assert row in selected_rows(table)
    assert f"Lyrics {row}" in window.lrc_text.toPlainText()
    assert window.apply_current_lyrics() is True
    written = list(tmp_path.glob("*.lrc"))
    assert [path.name for path in written] == [f"track{row}.lrc"]
    assert f"Lyrics {row}" in written[0].read_text(encoding="utf-8")


def test_sliding_to_another_search_result_loads_the_highlighted_one(qtbot) -> None:
    documents = [
        LyricsDocument(
            sync_level=SyncLevel.LINE,
            lines=(LyricsLine(text=f"Lyrics {i}", start_ms=1000),),
        )
        for i in range(3)
    ]
    candidates = tuple(
        LyricsCandidate(
            provider_id="lrclib",
            candidate_id=str(i),
            title=f"Result {i}",
            artist="Artist",
            sync_level=SyncLevel.LINE,
            document=document,
        )
        for i, document in enumerate(documents)
    )
    dialog = LyricsSearchDialog(
        Translator(language="en"),
        LyricsSearchService(ProviderRegistry([_RecordingProvider()])),
        AppSettings(language="en"),
        enabled_providers_fn=lambda: ["lrclib"],
        save_settings_fn=lambda: None,
        cached_response=SearchResponse(candidates=candidates, errors=()),
    )
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitExposed(dialog)
    assert dialog.selected_candidate is candidates[0]

    # The mouse moves on to the next result before the button is released.
    drag_rows(0, 1)(dialog.candidates_table)
    assert selected_rows(dialog.candidates_table) == [1]
    assert "Lyrics 1" in dialog.lyrics_player.lyrics_view.plain_preview_text()
    with qtbot.waitSignal(dialog.lyrics_loaded) as loaded:
        dialog.load_selected_lyrics()
    assert loaded.args[1:] == [candidates[1], documents[1]]


def test_search_dialog_return_key_preserves_edited_query_without_resetting(
    qtbot, tmp_path: Path
) -> None:
    from PySide6.QtCore import Qt

    flac_path = tmp_path / "idol.flac"
    _create_flac(flac_path)

    provider = _RecordingProvider()
    service = LyricsSearchService(ProviderRegistry([provider]))
    window = MainWindow(
        Translator(language="en"),
        search_service=service,
        settings=AppSettings(language="en", enabled_providers=["lrclib"]),
        settings_path=tmp_path / "settings.json",
    )
    qtbot.addWidget(window)
    assert window.add_paths([flac_path]) == 1

    dialog = window.open_search_dialog_for_selected()
    qtbot.addWidget(dialog)

    # Structured mode: edit title and press Return inside the QLineEdit.
    dialog.title_input.setText("Manual Edited Title")
    dialog.title_input.setFocus()
    qtbot.keyClick(dialog.title_input, Qt.Key.Key_Return)
    qtbot.waitUntil(lambda: len(provider.queries) >= 1, timeout=3000)
    qtbot.wait(50)
    assert dialog.title_input.text() == "Manual Edited Title"
    assert len(provider.queries) == 1
    assert provider.queries[0].title == "Manual Edited Title"

    # Free-text mode: edit query_input and press Return inside the QLineEdit.
    dialog.free_query_checkbox.setChecked(True)
    dialog.query_input.setText("Custom Free Query")
    dialog.query_input.setFocus()
    qtbot.keyClick(dialog.query_input, Qt.Key.Key_Return)
    qtbot.waitUntil(lambda: len(provider.queries) >= 2, timeout=3000)
    qtbot.wait(50)
    assert dialog.query_input.text() == "Custom Free Query"
    assert len(provider.queries) == 2
    assert provider.queries[1].query_text == "Custom Free Query"


def test_exit_confirmation_dialog_cancel_and_accept(
    qtbot, tmp_path: Path, monkeypatch
) -> None:
    from PySide6.QtWidgets import QMessageBox

    service = LyricsSearchService(ProviderRegistry([_RecordingProvider()]))
    window = MainWindow(
        Translator(language="en"),
        search_service=service,
        settings=AppSettings(language="en", enabled_providers=["lrclib"]),
        settings_path=tmp_path / "settings.json",
    )
    qtbot.addWidget(window)
    window.show()

    prompts: list[tuple[str, str]] = []

    def _reply_no(_parent, title, text, *_args):
        prompts.append((title, text))
        return QMessageBox.StandardButton.No

    monkeypatch.setattr(QMessageBox, "question", _reply_no)
    assert window.close() is False
    assert window.isVisible() is True
    assert prompts == [("Exit LrcMan", "Are you sure you want to exit LrcMan?")]

    monkeypatch.setattr(
        QMessageBox,
        "question",
        lambda *_args: QMessageBox.StandardButton.Yes,
    )
    assert window.close() is True
    assert window.isVisible() is False


def test_theme_switching_persists_and_propagates_to_dialogs(
    qtbot, tmp_path: Path
) -> None:
    flac_path = tmp_path / "idol.flac"
    _create_flac(flac_path)

    settings_path = tmp_path / "settings.json"
    service = LyricsSearchService(ProviderRegistry([_RecordingProvider()]))
    window = MainWindow(
        Translator(language="en"),
        search_service=service,
        settings=AppSettings(language="en", theme="light"),
        settings_path=settings_path,
    )
    qtbot.addWidget(window)

    assert window.active_theme == "light"
    assert window.act_theme_light.isChecked() is True
    assert window.act_theme_dark.isChecked() is False
    assert window.nav_rail.isVisibleTo(window) is True
    assert not window.theme_toggle_button.icon().isNull()

    assert window.add_paths([flac_path]) == 1
    assert "1 track(s)" in window._tracks_summary_label.text()

    # Load synced lyrics into main window, then keep both dialogs open while toggling theme.
    dialog = window.open_search_dialog_for_selected()
    qtbot.addWidget(dialog)
    dialog.search_button.click()
    qtbot.waitUntil(lambda: dialog.selected_document is not None, timeout=5000)
    dialog.load_button.click()

    live_search = window.open_search_dialog_for_selected()
    qtbot.addWidget(live_search)
    editor = window.open_editor_dialog()
    assert editor is not None
    qtbot.addWidget(editor)

    # Toggle to dark mode via the navigation rail button.
    window.theme_toggle_button.click()
    assert window.active_theme == "dark"
    assert window.act_theme_dark.isChecked() is True
    assert AppSettings.load(settings_path).theme == "dark"
    assert live_search._theme_mode == "dark"
    assert editor._theme_mode == "dark"

    # Active karaoke spans reflect dark theme colors live.
    window.lyrics_player.seek_ms(1700)
    dark_html = window.lyrics_player.lyrics_view.active_line_html()
    assert "#60a5fa" in dark_html
    assert "#1e3a5f" in dark_html

    # Switch back to light mode via set_theme_preference and verify live update.
    window.set_theme_preference("light")
    assert window.active_theme == "light"
    assert window.act_theme_light.isChecked() is True
    assert AppSettings.load(settings_path).theme == "light"
    light_html = window.lyrics_player.lyrics_view.active_line_html()
    assert "#1d4ed8" in light_html
    assert "#dbeafe" in light_html


def test_accent_color_applies_live_and_persists(
    qtbot, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtGui import QColor
    from PySide6.QtWidgets import (
        QApplication,
        QColorDialog,
        QGridLayout,
        QToolButton,
    )

    from lrcman.ui.styles import get_theme_palette

    settings_path = tmp_path / "settings.json"
    window = MainWindow(
        Translator(language="en"),
        search_service=LyricsSearchService(ProviderRegistry([_RecordingProvider()])),
        settings=AppSettings(language="en", theme="light"),
        settings_path=settings_path,
        confirm_on_close=False,
    )
    qtbot.addWidget(window)
    actions = window._accent_actions
    assert actions["auto"].isChecked() is True

    # Presets are icon-only swatches in rows of four, named by their tooltips.
    swatches = window._accent_menu.findChildren(QToolButton, "accentSwatch")
    assert len(swatches) == 8
    assert all(
        b.toolButtonStyle() == Qt.ToolButtonStyle.ToolButtonIconOnly for b in swatches
    )
    grid = swatches[0].parentWidget().layout()
    assert isinstance(grid, QGridLayout) and grid.columnCount() == 4
    teal_button = next(b for b in swatches if b.toolTip() == "Teal")

    window._show_loaded_lyrics(
        LyricsCandidate(provider_id="lrclib", candidate_id="1", title="T", artist="A"),
        LyricsDocument(
            sync_level=SyncLevel.WORD,
            lines=(
                LyricsLine(
                    text="one two",
                    start_ms=0,
                    words=(
                        LyricsWord(text="one ", start_ms=0, end_ms=500),
                        LyricsWord(text="two", start_ms=500, end_ms=1000),
                    ),
                ),
            ),
        ),
        track=None,
    )
    window.lyrics_player.seek_ms(600)

    # Choosing a swatch applies it and closes the menu.
    window.show()
    qtbot.waitExposed(window)
    window._accent_menu.popup(window.mapToGlobal(QPoint(20, 20)))
    qtbot.mouseClick(teal_button, Qt.MouseButton.LeftButton)
    assert window._accent_menu.isVisible() is False
    assert actions["teal"].isChecked() is True
    teal = get_theme_palette("light")
    assert teal.accent != "#2563eb"
    app = QApplication.instance()
    assert isinstance(app, QApplication) and teal.accent in app.styleSheet()
    assert teal.lyric_word_sung in window.lyrics_player.lyrics_view.active_line_html()
    assert AppSettings.load(settings_path).accent_color == "teal"

    # Cancelling the custom picker keeps the previous choice and check mark.
    monkeypatch.setattr(QColorDialog, "getColor", lambda *_args: QColor())
    actions["custom"].trigger()
    assert actions["teal"].isChecked() is True
    assert AppSettings.load(settings_path).accent_color == "teal"

    monkeypatch.setattr(QColorDialog, "getColor", lambda *_args: QColor("#aa5500"))
    actions["custom"].trigger()
    assert actions["custom"].isChecked() is True
    assert AppSettings.load(settings_path).accent_color == "#aa5500"


def test_lyrics_player_preserves_seek_position_on_first_play_and_after_stop(
    qtbot, tmp_path: Path
) -> None:
    import wave

    from lrcman.ui.lyrics_preview import LyricsPlayerWidget

    wav_path = tmp_path / "sample.wav"
    with wave.open(str(wav_path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(22050)
        wf.writeframes(b"\x00\x00" * (22050 * 5))

    doc = LyricsDocument(
        sync_level=SyncLevel.LINE,
        lines=(
            LyricsLine(text="First line", start_ms=500, end_ms=2000),
            LyricsLine(text="Target line", start_ms=3000, end_ms=4500),
        ),
        source_provider="lrclib",
    )

    player = LyricsPlayerWidget(Translator(language="en"))
    qtbot.addWidget(player)
    player.volume_slider.setValue(0)
    player.set_audio_path(wav_path, duration_ms=5000)
    player.set_document(doc)

    try:
        # Click the second lyric line before playback has ever started.
        player.lyrics_view.line_clicked.emit(3000)
        assert player.position_ms == 3000
        assert player.position_slider.value() == 3000
        assert player.lyrics_view.active_line_index == 1

        # First play must resume from 3000ms instead of resetting back to 0.
        player.play()
        qtbot.waitUntil(
            lambda: player._pending_seek_ms is None and player.is_playing,
            timeout=3000,
        )
        qtbot.wait(120)
        assert player.position_ms >= 2900
        assert player.position_slider.value() >= 2900
        assert player.lyrics_view.active_line_index == 1

        # After stop, seeking again and pressing play must also preserve the position.
        player.stop()
        assert player.position_ms == 0
        player.lyrics_view.line_clicked.emit(2500)
        assert player.position_ms == 2500
        player.play()
        qtbot.waitUntil(
            lambda: player._pending_seek_ms is None and player.is_playing,
            timeout=3000,
        )
        qtbot.wait(120)
        assert player.position_ms >= 2400
    finally:
        player.release_media()


def test_seek_slider_click_to_jump_and_drag_prioritizes_preview_without_flicker(
    qtbot,
) -> None:
    from PySide6.QtCore import QPoint, Qt

    from lrcman.ui.lyrics_preview import LyricsPlayerWidget

    doc = LyricsDocument(
        sync_level=SyncLevel.LINE,
        lines=(
            LyricsLine(text="Line 1", start_ms=0, end_ms=2000),
            LyricsLine(text="Line 2", start_ms=3000, end_ms=5000),
            LyricsLine(text="Line 3", start_ms=7000, end_ms=9000),
        ),
        source_provider="lrclib",
    )

    player = LyricsPlayerWidget(Translator(language="en"))
    qtbot.addWidget(player)
    player.resize(480, 320)
    player.set_audio_path(None, duration_ms=10_000)
    player.set_document(doc)
    player.show()

    # 1. Clicking directly on the seek bar groove jumps to that position.
    slider = player.position_slider
    press_count = 0
    release_count = 0

    def _on_press() -> None:
        nonlocal press_count
        press_count += 1

    def _on_release() -> None:
        nonlocal release_count
        release_count += 1

    slider.sliderPressed.connect(_on_press)
    slider.sliderReleased.connect(_on_release)

    target_x = int(slider.width() * 0.75)
    target_pt = QPoint(target_x, slider.height() // 2)
    qtbot.mouseClick(slider, Qt.MouseButton.LeftButton, pos=target_pt)
    assert press_count == 1
    assert release_count == 1
    assert 6500 <= player.position_ms <= 8500
    assert player.lyrics_view.active_line_index == 2

    # 2. While playing near the start, dragging the slider holds lyrics preview
    # strictly on the dragged position without flickering back on timer ticks.
    player.seek_ms(500)
    player.play()
    assert player.is_playing is True
    assert player.lyrics_view.active_line_index == 0

    player._on_slider_pressed()
    player.position_slider.setValue(7500)
    player._on_slider_moved(7500)
    assert player.lyrics_view.active_line_index == 2

    # Simulate multiple playback timer ticks while still dragging.
    for _ in range(5):
        player._on_tick()
        assert player.lyrics_view.active_line_index == 2
        assert player.time_label.text().startswith("0:07")

    # Releasing commits playback to the dragged position.
    player._on_slider_released()
    assert player.position_ms == 7500
    assert player.lyrics_view.active_line_index == 2
    player.stop()


@pytest.mark.parametrize("word_wrap", [False, True])
def test_clicking_word_seeks_to_word_start(qtbot, word_wrap: bool) -> None:
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtGui import QColor

    from lrcman.ui.lyrics_preview import LyricsPlayerWidget
    from lrcman.ui.styles import get_theme_palette

    def _line(start: int) -> LyricsLine:
        words = tuple(
            LyricsWord(
                text=f"word{i} ",
                start_ms=start + 200 + i * 500,
                end_ms=start + 700 + i * 500,
            )
            for i in range(12)
        )
        return LyricsLine(
            text="".join(w.text for w in words).strip(),
            start_ms=start,
            end_ms=start + 7000,
            words=words,
            translation="Translation",
        )

    doc = LyricsDocument(
        sync_level=SyncLevel.WORD,
        lines=(_line(1000), _line(10_000)),
        source_provider="lrclib",
    )
    player = LyricsPlayerWidget(Translator(language="en"), word_wrap=word_wrap)
    qtbot.addWidget(player)
    player.resize(420 if word_wrap else 1600, 500)
    player.set_audio_path(None, duration_ms=30_000)
    player.set_document(doc)
    player.show()
    qtbot.waitExposed(player)

    highlight = QColor(get_theme_palette("light").lyric_word_current_bg).rgb()
    card = player.lyrics_view._cards[0]
    label = card.main_label
    rows: set[int] = set()
    for word in doc.lines[0].words:
        # Locate the word from its rendered karaoke highlight, then click there.
        player.seek_ms(word.start_ms)
        qtbot.wait(5)
        image = label.grab().toImage()
        ratio = image.devicePixelRatio()
        hits = [
            (x, y)
            for y in range(image.height())
            for x in range(image.width())
            if image.pixel(x, y) == highlight
        ]
        xs = [x for x, _ in hits]
        ys = [y for _, y in hits]
        center = QPoint(
            int((min(xs) + max(xs)) / 2 / ratio),
            int((min(ys) + max(ys)) / 2 / ratio),
        )
        rows.add(center.y())
        player.seek_ms(1000)
        qtbot.mouseClick(label, Qt.MouseButton.LeftButton, pos=center)
        assert player.position_ms == word.start_ms
    assert (len(rows) > 1) is word_wrap

    # Words of an inactive line are clickable too.
    other = player.lyrics_view._cards[1]
    qtbot.mouseClick(
        other.main_label,
        Qt.MouseButton.LeftButton,
        pos=QPoint(5, other.main_label.fontMetrics().height() // 2),
    )
    assert player.position_ms == 10_200

    # Outside the words (timestamp, translation) the line start is used.
    for target in (card._ts_label, card._tr_label):
        player.seek_ms(5000)
        qtbot.mouseClick(target, Qt.MouseButton.LeftButton, pos=QPoint(5, 5))
        assert player.position_ms == 1000


@pytest.mark.parametrize("mode", ["light", "dark"])
def test_hovering_lyric_line_tints_the_whole_line(qtbot, mode: str) -> None:
    from PySide6.QtCore import QEvent, QPointF, Qt
    from PySide6.QtGui import QHoverEvent
    from PySide6.QtWidgets import QApplication

    from lrcman.ui.lyrics_preview import LyricsPlayerWidget
    from lrcman.ui.styles import get_theme_palette

    player = LyricsPlayerWidget(Translator(language="en"), theme_mode=mode)
    qtbot.addWidget(player)
    player.resize(600, 320)
    player.set_document(
        LyricsDocument(
            sync_level=SyncLevel.LINE,
            lines=(
                LyricsLine(text="Line 1", start_ms=1000, translation="T1"),
                LyricsLine(text="Line 2", start_ms=2000, translation="T2"),
            ),
        )
    )
    player.show()
    qtbot.waitExposed(player)
    player.seek_ms(1000)
    palette = get_theme_palette(mode)
    active, other = player.lyrics_view._cards

    def _colors(card) -> tuple[str, str]:
        """Return colors in the card's empty area and its translation label."""
        # Grab through the canvas because the card itself can be transparent.
        content = player.lyrics_view.widget()
        image = content.grab(card.geometry()).toImage()
        ratio = image.devicePixelRatio()
        label = card._tr_label.geometry()
        return tuple(
            image.pixelColor(int(x * ratio), int(y * ratio)).name()
            for x, y in (
                (card.width() - 4, card.height() // 2),
                (label.right() - 4, label.center().y()),
            )
        )

    def _hover(card, kind: QEvent.Type) -> None:
        inside = kind == QEvent.Type.HoverEnter
        card.setAttribute(Qt.WidgetAttribute.WA_UnderMouse, inside)
        pos = QPointF(5, 5) if inside else QPointF(-1, -1)
        QApplication.sendEvent(card, QHoverEvent(kind, pos, pos, QPointF(-1, -1)))

    assert palette.lyric_hover_bg not in (palette.lyric_active_bg, palette.bg)
    assert _colors(other) == (palette.lyric_canvas_bg,) * 2
    _hover(other, QEvent.Type.HoverEnter)
    assert _colors(other) == (palette.lyric_hover_bg,) * 2
    _hover(other, QEvent.Type.HoverLeave)
    assert _colors(other) == (palette.lyric_canvas_bg,) * 2

    # The line being sung keeps its stronger highlight.
    _hover(active, QEvent.Type.HoverEnter)
    assert _colors(active) == (palette.lyric_active_bg,) * 2


def test_space_toggles_playback_when_lyrics_have_focus(qtbot) -> None:
    from PySide6.QtCore import QPoint, Qt

    from lrcman.ui.lyrics_preview import LyricsPlayerWidget

    player = LyricsPlayerWidget(Translator(language="en"))
    qtbot.addWidget(player)
    player.resize(480, 320)
    player.set_audio_path(None, duration_ms=10_000)
    player.set_document(
        LyricsDocument(
            sync_level=SyncLevel.LINE,
            lines=(LyricsLine(text="Line 1", start_ms=1000),),
        )
    )
    player.show()
    player.activateWindow()
    qtbot.waitExposed(player)
    player.play_pause_button.setFocus()

    # Clicking a lyric line focuses the lyrics area.
    view = player.lyrics_view
    qtbot.mouseClick(
        view._cards[0].main_label, Qt.MouseButton.LeftButton, pos=QPoint(5, 5)
    )
    qtbot.waitUntil(view.hasFocus)

    qtbot.keyClick(view, Qt.Key.Key_Space)
    assert player.is_playing is True
    qtbot.keyClick(view, Qt.Key.Key_Space)
    assert player.is_playing is False
    assert player.position_ms >= 1000

    # Space does nothing while there is nothing to play.
    player.play_pause_button.setEnabled(False)
    qtbot.keyClick(view, Qt.Key.Key_Space)
    assert player.is_playing is False
    player.play_pause_button.setEnabled(True)

    # Modified Space is left to other handlers.
    qtbot.keyClick(view, Qt.Key.Key_Space, Qt.KeyboardModifier.ControlModifier)
    assert player.is_playing is False


def test_duration_input_format_and_parse() -> None:
    assert format_duration_input(200_000) == "3:20"
    assert format_duration_input(3_723_000) == "1:02:03"
    assert format_duration_input(None) == ""

    assert parse_duration_input("3:20") == 200_000
    assert parse_duration_input("1:02:03") == 3_723_000
    assert parse_duration_input("200") == 200_000
    assert parse_duration_input("200.5s") == 200_500
    assert parse_duration_input("200000ms") == 200_000
    assert parse_duration_input("") is None
    assert parse_duration_input("invalid") is None
