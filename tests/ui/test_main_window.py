"""UI tests for MainWindow and separate LyricsSearchDialog using pytest-qt."""

from __future__ import annotations

from pathlib import Path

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
from lrcman.services.lyrics_search import LyricsSearchService
from lrcman.services.providers.base import LyricsProvider, ProviderCapability
from lrcman.services.providers.registry import ProviderRegistry
from lrcman.ui.main_window import MainWindow
from lrcman.ui.search_dialog import format_duration_input, parse_duration_input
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

    assert window.add_paths([flac_path]) == 1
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
    dialog.load_button.click()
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

    assert window.add_paths([flac_path, mp3_path]) == 2
    assert window.tracks_table.rowCount() == 2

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
