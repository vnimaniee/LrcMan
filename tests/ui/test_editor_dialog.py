"""UI tests for LyricsEditorDialog (visual + source text tabs) and MainWindow integration."""

from __future__ import annotations

from pathlib import Path

from lrcman.core.models import LyricsDocument, LyricsLine, LyricsWord, SyncLevel
from lrcman.core.settings import AppSettings
from lrcman.i18n.translator import Translator
from lrcman.services.lyrics_search import LyricsSearchService
from lrcman.services.providers.registry import ProviderRegistry
from lrcman.ui.editor_dialog import LyricsEditorDialog
from lrcman.ui.main_window import MainWindow
from tests.ui.test_main_window import _RecordingProvider, _create_flac


def _sample_doc() -> LyricsDocument:
    return LyricsDocument(
        sync_level=SyncLevel.WORD,
        lines=(
            LyricsLine(
                text="Hello world",
                start_ms=1000,
                end_ms=2500,
                words=(
                    LyricsWord(start_ms=1000, end_ms=1600, text="Hello "),
                    LyricsWord(start_ms=1600, end_ms=2500, text="world"),
                ),
                translation="안녕 세상",
                romanization="annyeong sesang",
            ),
            LyricsLine(
                text="Second line",
                start_ms=4000,
                end_ms=5500,
            ),
        ),
        plain_text="Hello world\nSecond line",
        source_provider="lrclib",
    )


def test_editor_visual_edits_undo_redo_and_word_sync(qtbot) -> None:
    dialog = LyricsEditorDialog(
        Translator(language="en"),
        _sample_doc(),
        title="Test Song",
        artist="Test Artist",
    )
    qtbot.addWidget(dialog)

    assert dialog.lines_table.rowCount() == 2
    assert dialog.words_table.rowCount() == 2
    assert dialog.undo_button.isEnabled() is False

    # Shift all timestamps by +500ms using the offset spinbox.
    dialog.offset_spin.setValue(500)
    dialog.shift_apply_button.click()
    assert dialog.document.lines[0].start_ms == 1500
    assert dialog.document.lines[0].words[0].start_ms == 1500
    assert dialog.undo_button.isEnabled() is True

    # Undo restores original timestamps; Redo reapplies shift.
    dialog.undo_button.click()
    assert dialog.document.lines[0].start_ms == 1000
    assert dialog.redo_button.isEnabled() is True
    dialog.redo_button.click()
    assert dialog.document.lines[0].start_ms == 1500

    # Edit word text in the word-sync table and verify line text updates too.
    dialog.lines_table.selectRow(0)
    dialog.words_table.item(1, 2).setText("planet")
    assert dialog.document.lines[0].text == "Hello planet"
    assert dialog.lines_table.item(0, 3).text() == "Hello planet"

    # Split line 2 (which was line-synced) into word-synced tokens.
    dialog.lines_table.selectRow(1)
    dialog.split_words_button.click()
    assert len(dialog.document.lines[1].words) == 2

    # Stamp current playback time onto line 2.
    dialog.seek_ms(6250)
    dialog.lines_table.selectRow(1)
    dialog.stamp_time_button.click()
    assert dialog.document.lines[1].start_ms == 6250

    # Bulk-clear translations and romanizations with undo support.
    assert dialog.clear_translations_button.isEnabled() is True
    assert dialog.clear_romanizations_button.isEnabled() is True
    dialog.clear_translations_button.click()
    assert all(line.translation is None for line in dialog.document.lines)
    assert dialog.clear_translations_button.isEnabled() is False
    assert dialog.document.lines[0].romanization == "annyeong sesang"

    dialog.clear_romanizations_button.click()
    assert all(line.romanization is None for line in dialog.document.lines)
    assert dialog.clear_romanizations_button.isEnabled() is False

    dialog.undo_button.click()
    assert dialog.document.lines[0].romanization == "annyeong sesang"
    assert dialog.clear_romanizations_button.isEnabled() is True


def test_editor_source_text_ttml_round_trip_and_xml_validation(qtbot) -> None:
    dialog = LyricsEditorDialog(
        Translator(language="en"),
        _sample_doc(),
        title="Test Song",
        artist="Test Artist",
    )
    qtbot.addWidget(dialog)

    # Switch to Source Text tab (defaults to lossless TTML).
    dialog.editor_tabs.setCurrentIndex(1)
    assert dialog.source_format_combo.currentData() == "ttml"
    assert dialog.compact_ttml_spans_button.isHidden() is False

    # Switching to ELRC/LRC hides the TTML-only compact button completely.
    dialog.source_format_combo.setCurrentIndex(1)  # elrc
    assert dialog.compact_ttml_spans_button.isHidden() is True
    dialog.source_format_combo.setCurrentIndex(2)  # lrc
    assert dialog.compact_ttml_spans_button.isHidden() is True
    dialog.source_format_combo.setCurrentIndex(0)  # back to ttml
    assert dialog.compact_ttml_spans_button.isHidden() is False
    initial_ttml = dialog.source_text_edit.toPlainText()
    assert "<tt" in initial_ttml
    assert "안녕 세상" in initial_ttml
    # Newly generated TTML keeps <p> child <span> elements inline by default.
    assert (
        '<p begin="00:01.000" end="00:02.500">'
        '<span begin="00:01.000" end="00:01.600">Hello </span>'
        '<span begin="00:01.600" end="00:02.500">world</span>'
    ) in initial_ttml

    # Pasting multi-line <p><span> TTML and clicking Inline <p> Spans compacts it.
    pretty_ttml = initial_ttml.replace("><span", ">\n          <span").replace(
        "</span></p>", "</span>\n        </p>"
    )
    assert ">\n          <span" in pretty_ttml
    dialog.source_text_edit.setPlainText(pretty_ttml)
    dialog.compact_ttml_spans_button.click()
    compacted_ttml = dialog.source_text_edit.toPlainText()
    assert ">\n          <span" not in compacted_ttml
    assert (
        '<p begin="00:01.000" end="00:02.500">'
        '<span begin="00:01.000" end="00:01.600">Hello </span>'
        '<span begin="00:01.600" end="00:02.500">world</span>'
    ) in compacted_ttml

    # Applying compacted TTML preserves it verbatim in the resulting document.
    assert dialog.apply_source_text() is True
    assert dialog.document.raw_format == "ttml"
    assert dialog.document.raw_content == compacted_ttml

    # Invalid XML blocks applying and displays the error banner without losing edits.
    dialog.source_text_edit.setPlainText("<tt><body><p>broken")
    assert dialog.apply_source_text() is False
    assert dialog.source_error_banner.isHidden() is False
    assert "Invalid TTML XML" in dialog.source_error_banner.text()

    # Valid TTML edit syncs back to the visual editor cleanly.
    edited_ttml = initial_ttml.replace("Second line", "Edited via TTML")
    dialog.source_text_edit.setPlainText(edited_ttml)
    dialog.editor_tabs.setCurrentIndex(0)
    assert dialog.source_error_banner.isHidden() is True
    assert dialog.document.lines[1].text == "Edited via TTML"
    assert dialog.lines_table.item(1, 3).text() == "Edited via TTML"


def test_main_window_edit_lyrics_button_opens_editor_and_updates_preview(
    qtbot, tmp_path: Path
) -> None:
    flac_path = tmp_path / "idol.flac"
    _create_flac(flac_path)

    service = LyricsSearchService(ProviderRegistry([_RecordingProvider()]))
    window = MainWindow(
        Translator(language="en"),
        search_service=service,
        settings=AppSettings(language="en", enabled_providers=["lrclib"]),
        settings_path=tmp_path / "settings.json",
    )
    qtbot.addWidget(window)

    assert window.edit_lyrics_button.isEnabled() is False
    assert window.add_paths([flac_path]) == 1
    assert window.edit_lyrics_button.isEnabled() is True

    # Opening editor without a prior search pre-populates from existing embedded lyrics.
    window.edit_lyrics_button.click()
    editor = window.editor_dialog
    assert editor is not None
    qtbot.addWidget(editor)
    assert editor.lines_table.rowCount() == 1
    assert editor.lines_table.item(0, 3).text() == "Line synced"

    # Edit text, shift offset, save back to MainWindow preview.
    editor.lines_table.item(0, 3).setText("Updated lyric line")
    editor.offset_spin.setValue(500)
    editor.shift_apply_button.click()
    editor.save_button.click()

    assert window.current_document is not None
    assert "Updated lyric line" in window.lyrics_player.lyrics_view.plain_preview_text()
    assert "[00:01.50]Updated lyric line" in window.lrc_text.toPlainText()
    assert "Updated lyric line" in window.ttml_text.toPlainText()
    assert window.tracks_table.item(0, 4).text() == "LD"
    assert window.apply_button.isEnabled() is True


def test_editor_left_hand_shortcuts_and_tab_scoping(qtbot) -> None:
    dialog = LyricsEditorDialog(
        Translator(language="en"),
        _sample_doc(),
        title="Test Song",
        artist="Test Artist",
    )
    qtbot.addWidget(dialog)

    # Labels display assigned shortcuts clearly.
    assert "(Ctrl+R)" in dialog.add_line_button.text()
    assert "(Ctrl+D)" in dialog.delete_line_button.text()
    assert "(F3)" in dialog.jump_line_button.text()
    assert "(F4)" in dialog.stamp_time_button.text()
    assert "(Ctrl+Space)" in dialog.play_button.toolTip()

    # F3 seeks playback cursor to selected line's start_ms.
    dialog.lines_table.selectRow(1)
    dialog._jump_line_shortcut.activated.emit()
    assert dialog.position_ms == 4000

    # F4 stamps current playback time onto the selected line.
    dialog.seek_ms(4500)
    dialog.lines_table.selectRow(1)
    dialog._stamp_time_shortcut.activated.emit()
    assert dialog.document.lines[1].start_ms == 4500

    # Ctrl+R inserts a new line; Ctrl+D deletes it.
    assert len(dialog.document.lines) == 2
    dialog._add_line_shortcut.activated.emit()
    assert len(dialog.document.lines) == 3
    dialog._delete_line_shortcut.activated.emit()
    assert len(dialog.document.lines) == 2

    # Ctrl+Space toggles playback on and off.
    assert dialog._is_playing is False
    dialog._play_pause_shortcut.activated.emit()
    assert dialog._is_playing is True
    dialog._play_pause_shortcut.activated.emit()
    assert dialog._is_playing is False

    # Line shortcuts are ignored while on the Source Text tab, while Ctrl+Space still works.
    dialog.editor_tabs.setCurrentIndex(1)
    dialog._add_line_shortcut.activated.emit()
    dialog._delete_line_shortcut.activated.emit()
    assert len(dialog.document.lines) == 2
    dialog._play_pause_shortcut.activated.emit()
    assert dialog._is_playing is True
    dialog.stop_playback()
