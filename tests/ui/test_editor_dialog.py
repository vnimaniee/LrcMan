"""UI tests for LyricsEditorDialog (visual + source text tabs) and MainWindow integration."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QApplication, QLineEdit, QMessageBox
import pytest

from lrcman.core.models import LyricsDocument, LyricsLine, LyricsWord, SyncLevel
from lrcman.core.settings import AppSettings
from lrcman.i18n.translator import Translator
from lrcman.services.lyrics_editor import parse_editable_timestamp
from lrcman.services.lyrics_search import LyricsSearchService
from lrcman.services.providers.registry import ProviderRegistry
from lrcman.ui.editor_dialog import LyricsEditorDialog
from lrcman.ui.main_window import MainWindow
from tests.ui.test_main_window import _RecordingProvider, _create_flac
from tests.ui.test_row_table import click_row, drag_rows, press_key

# The shared test fixture replaces this method, so keep the real one.
_ask_about_unsaved_edits = LyricsEditorDialog._ask_about_unsaved_edits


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


def _sixty_line_doc() -> LyricsDocument:
    """Return lines that start one second apart, with a second word after 0.5 s."""
    lines = tuple(
        LyricsLine(
            text="one two",
            start_ms=1000 + i * 1000,
            words=(
                LyricsWord(start_ms=1000 + i * 1000, text="one "),
                LyricsWord(start_ms=1500 + i * 1000, text="two"),
            ),
        )
        for i in range(60)
    )
    return LyricsDocument(sync_level=SyncLevel.WORD, lines=lines)


def _open_editor(qtbot) -> LyricsEditorDialog:
    dialog = LyricsEditorDialog(Translator(language="en"), _sample_doc())
    qtbot.addWidget(dialog)
    with qtbot.waitActive(dialog):
        dialog.show()
        dialog.activateWindow()
    return dialog


def _answer_unsaved_prompt(
    monkeypatch: pytest.MonkeyPatch, answer: QMessageBox.StandardButton
) -> list[LyricsEditorDialog]:
    """Answer the prompt about unsaved edits and return the editors that show it."""
    asked: list[LyricsEditorDialog] = []

    def _answer(editor: LyricsEditorDialog) -> QMessageBox.StandardButton:
        asked.append(editor)
        return answer

    monkeypatch.setattr(LyricsEditorDialog, "_ask_about_unsaved_edits", _answer)
    return asked


def test_editor_visual_edits_undo_redo_and_word_sync(qtbot) -> None:
    dialog = LyricsEditorDialog(
        Translator(language="en"),
        _sample_doc(),
        title="Test Song",
        artist="Test Artist",
    )
    qtbot.addWidget(dialog)

    assert dialog.lines_table.rowCount() == 2
    assert dialog.words_table.columnCount() == 2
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
    dialog.words_table.item(0, 1).setText("planet")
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


def test_line_shortcuts_select_one_line_while_modifiers_are_held(qtbot) -> None:
    dialog = LyricsEditorDialog(Translator(language="en"), _sample_doc())
    qtbot.addWidget(dialog)
    with qtbot.waitActive(dialog):
        dialog.show()
        dialog.activateWindow()
    original = dialog.document.lines
    table = dialog.lines_table

    ctrl = Qt.KeyboardModifier.ControlModifier
    shift = Qt.KeyboardModifier.ShiftModifier
    for key, modifiers, line_count in (
        (Qt.Key.Key_R, ctrl, 3),  # Add a line after the first one.
        (Qt.Key.Key_D, ctrl, 2),  # Delete only the added line.
        (Qt.Key.Key_Z, ctrl, 3),  # Undo
        (Qt.Key.Key_Z, ctrl | shift, 2),  # Redo
    ):
        qtbot.keyClick(table, key, modifiers)
        assert len(dialog.document.lines) == line_count
        assert [idx.row() for idx in table.selectionModel().selectedRows()] == [1]
    assert dialog.document.lines == original

    # Qt remembers the modifiers of the last key event, also in later tests.
    qtbot.keyRelease(table, Qt.Key.Key_Control)


def test_editor_highlights_playback_row_without_changing_selection(qtbot) -> None:
    dialog = LyricsEditorDialog(Translator(language="en"), _sixty_line_doc())
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitExposed(dialog)
    table = dialog.lines_table

    def _is_visible(row: int) -> bool:
        rect = table.visualItemRect(table.item(row, 0))
        return table.viewport().rect().contains(rect.center())

    assert dialog._line_highlight.section == -1
    dialog.seek_ms(1600)
    assert dialog._line_highlight.section == 0
    assert dialog._word_highlight.section == 1

    # The highlight and scroll follow playback; the edit target does not move.
    plain = table.grab().toImage()
    dialog.seek_ms(41_000)
    assert dialog._line_highlight.section == 40
    assert _is_visible(40)
    assert table.currentRow() == 0
    assert dialog._word_highlight.section == -1
    assert dialog.undo_button.isEnabled() is False
    assert table.grab().toImage() != plain

    # The highlight is actually painted on the row.
    fill = dialog._line_highlight._fill
    rect = table.visualItemRect(table.item(40, 3))
    image = table.viewport().grab().toImage()
    ratio = image.devicePixelRatio()
    pixel = image.pixelColor(
        int((rect.right() - 6) * ratio), int(rect.center().y() * ratio)
    )
    assert pixel == fill

    # An open cell editor keeps its text and is not scrolled away.
    table.setCurrentCell(40, 3)
    table.editItem(table.item(40, 3))
    editor = table.viewport().findChild(QLineEdit)
    assert editor is not None
    editor.setText("typing")
    editor.setFocus()
    qtbot.waitUntil(editor.hasFocus)
    dialog.seek_ms(1000)
    assert dialog._line_highlight.section == 0
    assert editor.text() == "typing"
    assert _is_visible(40)
    table.setFocus()

    # With following disabled only the highlight moves.
    dialog.follow_checkbox.setChecked(False)
    table.scrollToTop()
    dialog.seek_ms(55_000)
    assert dialog._line_highlight.section == 54
    assert not _is_visible(54)
    dialog.follow_checkbox.setChecked(True)
    assert _is_visible(54)


def _selected_rows(dialog: LyricsEditorDialog) -> list[int]:
    return [idx.row() for idx in dialog.lines_table.selectionModel().selectedRows()]


def _assert_only_line_selected(dialog: LyricsEditorDialog, row: int) -> None:
    assert _selected_rows(dialog) == [row]
    assert dialog.lines_table.currentRow() == row
    start_ms = dialog.document.lines[row].words[0].start_ms
    shown = parse_editable_timestamp(dialog.words_table.item(1, 0).text())
    assert shown == start_ms


def test_editor_can_select_the_line_at_the_playback_position(qtbot) -> None:
    dialog = LyricsEditorDialog(Translator(language="en"), _sixty_line_doc())
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitExposed(dialog)
    table = dialog.lines_table
    option = dialog.select_playing_checkbox

    # Turning the option on selects the line being played at once.
    assert option.isChecked() is False
    table.setCurrentCell(0, 3)
    dialog.seek_ms(5600)
    _assert_only_line_selected(dialog, 0)
    option.setChecked(True)
    _assert_only_line_selected(dialog, 4)
    assert dialog._word_highlight.section == 1

    # After that the selection moves with playback and stays in its column.
    dialog.seek_ms(41_000)
    _assert_only_line_selected(dialog, 40)
    assert dialog._word_highlight.section == 0
    assert table.currentColumn() == 3
    assert dialog.undo_button.isEnabled() is False

    # A line picked by hand stays selected until the next line is played.
    table.selectRow(10)
    dialog.seek_ms(41_500)
    _assert_only_line_selected(dialog, 10)
    dialog.seek_ms(42_000)
    _assert_only_line_selected(dialog, 41)

    # Before the first line there is nothing to select.
    dialog.seek_ms(0)
    _assert_only_line_selected(dialog, 41)

    option.setChecked(False)
    dialog.seek_ms(9000)
    _assert_only_line_selected(dialog, 41)


def test_selecting_the_playing_line_replaces_other_selected_lines(qtbot) -> None:
    dialog = LyricsEditorDialog(Translator(language="en"), _sixty_line_doc())
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitExposed(dialog)
    table = dialog.lines_table
    dialog.select_playing_checkbox.setChecked(True)
    ctrl = Qt.KeyboardModifier.ControlModifier

    def _click(row: int, modifiers: Qt.KeyboardModifier) -> None:
        center = table.visualItemRect(table.item(row, 3)).center()
        qtbot.mouseClick(
            table.viewport(), Qt.MouseButton.LeftButton, modifiers, center
        )

    _click(0, Qt.KeyboardModifier.NoModifier)
    _click(1, ctrl)
    assert _selected_rows(dialog) == [0, 1]

    # A held key must not add the played line to the selection.
    qtbot.keyPress(table, Qt.Key.Key_Control, ctrl)
    dialog.seek_ms(3000)
    _assert_only_line_selected(dialog, 2)
    qtbot.keyRelease(table, Qt.Key.Key_Control)

    # Shift+click extends the selection from the played line.
    _click(3, Qt.KeyboardModifier.ShiftModifier)
    assert sorted(_selected_rows(dialog)) == [2, 3]


@pytest.mark.parametrize(
    ("gestures", "row"),
    [
        ([press_key(Qt.Key.Key_Down, Qt.KeyboardModifier.ControlModifier)], 3),
        ([press_key(Qt.Key.Key_Up, Qt.KeyboardModifier.ControlModifier)], 1),
        ([drag_rows(2, 5)], 5),
        (
            [
                click_row(5, Qt.KeyboardModifier.ShiftModifier),
                click_row(3, button=Qt.MouseButton.RightButton),
            ],
            3,
        ),
        ([click_row(5, Qt.KeyboardModifier.ControlModifier)] * 2, 2),
    ],
    ids=["ctrl_down", "ctrl_up", "drag", "right_click_in_range", "ctrl_click_off"],
)
def test_edits_change_the_highlighted_line_whose_words_are_shown(
    qtbot, gestures, row: int
) -> None:
    dialog = LyricsEditorDialog(Translator(language="en"), _sixty_line_doc())
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitExposed(dialog)
    table = dialog.lines_table

    def _edit_word() -> None:
        dialog.words_table.item(0, 0).setText("edited ")

    def _stamp() -> None:
        dialog.seek_ms(90_000)
        dialog.stamp_current_time_to_selected_line()

    for edit in (_edit_word, _stamp):
        table.selectRow(2)
        for gesture in gestures:
            gesture(table)
        # Qt remembers the modifiers of the last key event, also in later tests.
        qtbot.keyRelease(table, Qt.Key.Key_Control)

        before = dialog.document.lines
        shown = parse_editable_timestamp(dialog.words_table.item(1, 0).text())
        assert shown == before[row].start_ms
        assert row in _selected_rows(dialog)
        edit()
        after = dialog.document.lines
        assert [i for i in range(len(before)) if before[i] != after[i]] == [row]


def test_stamping_moves_on_while_the_playing_line_is_selected(qtbot) -> None:
    dialog = LyricsEditorDialog(Translator(language="en"), _sixty_line_doc())
    qtbot.addWidget(dialog)
    dialog.select_playing_checkbox.setChecked(True)
    dialog.seek_ms(4100)
    _assert_only_line_selected(dialog, 3)

    # The stamped line 10 becomes the playing one, but line 11 is stamped next.
    for row in (3, 10):
        dialog.lines_table.selectRow(row)
        dialog.stamp_current_time_to_selected_line()
        assert dialog.document.lines[row].start_ms == 4100
        assert dialog._line_highlight.section == row
        _assert_only_line_selected(dialog, row + 1)
        dialog.seek_ms(4200)
        _assert_only_line_selected(dialog, row + 1)
        dialog.seek_ms(4100)


def test_selecting_the_playing_line_shows_the_word_being_played(qtbot) -> None:
    words = tuple(
        LyricsWord(start_ms=2000 + i * 100, text=f"word{i} ") for i in range(40)
    )
    lines = (
        LyricsLine(text="first", start_ms=1000),
        LyricsLine(text="".join(w.text for w in words), start_ms=2000, words=words),
    )
    dialog = LyricsEditorDialog(
        Translator(language="en"),
        LyricsDocument(sync_level=SyncLevel.WORD, lines=lines),
    )
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitExposed(dialog)
    dialog.select_playing_checkbox.setChecked(True)

    dialog.seek_ms(5900)
    _assert_only_line_selected(dialog, 1)
    table = dialog.words_table
    assert dialog._word_highlight.section == 39
    rect = table.visualItemRect(table.item(0, 39))
    assert table.viewport().rect().contains(rect.center())


def test_selecting_the_playing_line_is_independent_of_scrolling(qtbot) -> None:
    dialog = LyricsEditorDialog(Translator(language="en"), _sixty_line_doc())
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitExposed(dialog)
    table = dialog.lines_table
    table.setColumnWidth(4, 900)
    vertical, horizontal = table.verticalScrollBar(), table.horizontalScrollBar()
    qtbot.waitUntil(lambda: horizontal.maximum() > 0)
    horizontal.setValue(horizontal.maximum())
    right = horizontal.value()
    dialog.select_playing_checkbox.setChecked(True)

    dialog.seek_ms(41_000)
    _assert_only_line_selected(dialog, 40)
    assert vertical.value() > 0
    assert horizontal.value() == right

    dialog.follow_checkbox.setChecked(False)
    before = vertical.value()
    dialog.seek_ms(3000)
    _assert_only_line_selected(dialog, 2)
    assert (vertical.value(), horizontal.value()) == (before, right)


@pytest.mark.parametrize("table_name", ["lines_table", "words_table"])
def test_selecting_the_playing_line_waits_while_typing(qtbot, table_name) -> None:
    dialog = LyricsEditorDialog(Translator(language="en"), _sixty_line_doc())
    qtbot.addWidget(dialog)
    with qtbot.waitActive(dialog):
        dialog.show()
        dialog.activateWindow()
    dialog.seek_ms(3000)
    dialog.select_playing_checkbox.setChecked(True)
    _assert_only_line_selected(dialog, 2)

    table = getattr(dialog, table_name)
    cell = table.item(2, 3) if table is dialog.lines_table else table.item(0, 1)
    table.setCurrentItem(cell)
    table.editItem(cell)
    editor = table.viewport().findChild(QLineEdit)
    assert editor is not None
    editor.setFocus()
    qtbot.waitUntil(editor.hasFocus)
    editor.setText("typing")

    dialog.seek_ms(4000)
    dialog.select_playing_checkbox.setChecked(False)
    dialog.select_playing_checkbox.setChecked(True)
    assert editor.hasFocus()
    assert editor.text() == "typing"
    assert dialog.lines_table.currentRow() == 2

    # The text goes to the line it was typed for, and following goes on after it.
    qtbot.keyClick(editor, Qt.Key.Key_Return)
    qtbot.waitUntil(lambda: "typing" in dialog.document.lines[2].text)
    assert dialog.lines_table.currentRow() == 2
    dialog.seek_ms(5000)
    assert _selected_rows(dialog) == [4]


def test_editor_words_are_laid_out_horizontally(qtbot) -> None:
    words = tuple(
        LyricsWord(start_ms=1000 + i * 100, end_ms=1100 + i * 100, text=f"w{i} ")
        for i in range(40)
    )
    line = LyricsLine(
        text="".join(w.text for w in words).strip(), start_ms=1000, words=words
    )
    dialog = LyricsEditorDialog(
        Translator(language="en"),
        LyricsDocument(sync_level=SyncLevel.WORD, lines=(line,)),
    )
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitExposed(dialog)
    table = dialog.words_table

    def _is_visible(row: int, col: int) -> bool:
        rect = table.visualItemRect(table.item(row, col))
        return table.viewport().rect().contains(rect)

    assert (table.rowCount(), table.columnCount()) == (3, 40)
    # Every field of several words is visible without vertical scrolling.
    assert all(_is_visible(row, col) for row in range(3) for col in range(4))
    assert table.verticalScrollBar().maximum() == 0

    # Each row edits its own field.
    table.item(1, 2).setText("00:01.210")
    table.item(2, 2).setText("00:01.290")
    edited = dialog.document.lines[0].words[2]
    assert (edited.start_ms, edited.end_ms, edited.text) == (1210, 1290, "w2 ")

    # Playback scrolls sideways to the current word.
    dialog.seek_ms(4950)
    assert dialog._word_highlight.section == 39
    assert _is_visible(0, 39)

    # Deleting removes the selected word columns.
    table.selectColumn(1)
    dialog.delete_word_button.click()
    assert [w.text for w in dialog.document.lines[0].words[:3]] == ["w0 ", "w2 ", "w3 "]


def test_editor_without_unsaved_edits_closes_without_asking(qtbot, monkeypatch) -> None:
    asked = _answer_unsaved_prompt(monkeypatch, QMessageBox.StandardButton.Cancel)

    untouched = _open_editor(qtbot)
    untouched.editor_tabs.setCurrentIndex(1)
    assert untouched.close() is True

    undone = _open_editor(qtbot)
    undone.shift_all_timestamps(500)
    undone.undo_button.click()
    assert undone.close() is True

    saved = _open_editor(qtbot)
    saved.shift_all_timestamps(500)
    saved.save_button.click()
    assert saved.isVisible() is False
    assert asked == []


@pytest.mark.parametrize("way", ["window", "cancel", "escape"])
def test_closing_the_editor_asks_about_unsaved_edits(qtbot, monkeypatch, way: str) -> None:
    def _close(dialog: LyricsEditorDialog) -> None:
        if way == "window":
            dialog.close()
        elif way == "cancel":
            dialog.cancel_button.click()
        else:
            qtbot.keyClick(dialog, Qt.Key.Key_Escape)

    for answer, stays_open, saves in (
        (QMessageBox.StandardButton.Cancel, True, False),
        (QMessageBox.StandardButton.Discard, False, False),
        (QMessageBox.StandardButton.Save, False, True),
    ):
        asked = _answer_unsaved_prompt(monkeypatch, answer)
        dialog = _open_editor(qtbot)
        saved: list[LyricsDocument] = []
        dialog.lyrics_saved.connect(lambda _path, doc, docs=saved: docs.append(doc))
        dialog.shift_all_timestamps(500)
        edited = dialog.document

        _close(dialog)
        assert asked == [dialog]
        assert dialog.isVisible() is stays_open
        assert dialog.document is edited
        assert saved == ([edited] if saves else [])


def test_text_still_being_typed_is_an_unsaved_edit(qtbot, monkeypatch) -> None:
    asked = _answer_unsaved_prompt(monkeypatch, QMessageBox.StandardButton.Cancel)
    dialog = _open_editor(qtbot)

    dialog.lines_table.editItem(dialog.lines_table.item(1, 3))
    qtbot.keyClicks(QApplication.focusWidget(), "Typed line")
    assert dialog.close() is False
    assert asked == [dialog]
    assert dialog.document.lines[1].text == "Typed line"
    assert dialog.lines_table.hasFocus() is True


def test_invalid_source_text_keeps_the_editor_open(qtbot, monkeypatch) -> None:
    asked = _answer_unsaved_prompt(monkeypatch, QMessageBox.StandardButton.Save)
    dialog = _open_editor(qtbot)

    dialog.editor_tabs.setCurrentIndex(1)
    dialog.source_text_edit.setFocus()
    dialog.source_text_edit.setPlainText("<tt>broken")
    assert dialog.close() is False
    assert asked == [dialog]
    assert dialog.source_error_banner.isVisible() is True
    assert dialog.source_text_edit.toPlainText() == "<tt>broken"
    # The user can keep typing right away.
    assert dialog.source_text_edit.hasFocus() is True


def test_unsaved_edits_prompt_offers_save_discard_and_cancel(qtbot) -> None:
    dialog = _open_editor(qtbot)
    labels: list[str] = []

    def _answer(button: QMessageBox.StandardButton | None) -> None:
        box = QApplication.activeModalWidget()
        labels[:] = [b.text() for b in box.buttons()]
        if button is None:
            qtbot.keyClick(box, Qt.Key.Key_Escape)
        else:
            box.button(button).click()

    standard = QMessageBox.StandardButton
    for button, expected in (
        (standard.Save, standard.Save),
        (standard.Discard, standard.Discard),
        (standard.Cancel, standard.Cancel),
        (None, standard.Cancel),
    ):
        QTimer.singleShot(0, lambda button=button: _answer(button))
        assert _ask_about_unsaved_edits(dialog) == expected
        assert sorted(labels) == ["Cancel", "Close Without Saving", "Save to Preview"]


def _open_main_window(qtbot, tmp_path: Path, *, track_count: int) -> MainWindow:
    """Return a main window that lists some tracks and has the first one selected."""
    paths = [tmp_path / f"{number}_idol.flac" for number in range(track_count)]
    for path in paths:
        _create_flac(path)
    window = MainWindow(
        Translator(language="en"),
        search_service=LyricsSearchService(ProviderRegistry([_RecordingProvider()])),
        settings=AppSettings(language="en", enabled_providers=["lrclib"]),
        settings_path=tmp_path / "settings.json",
    )
    qtbot.addWidget(window)
    assert window.add_paths(paths) == track_count
    assert window.tracks_table.currentRow() == 0
    return window


def test_reopening_the_editor_keeps_or_saves_unsaved_edits(
    qtbot, tmp_path: Path, monkeypatch
) -> None:
    window = _open_main_window(qtbot, tmp_path, track_count=2)
    editor = window.open_editor_dialog()
    assert editor is not None
    editor.shift_all_timestamps(500)
    edited = editor.document
    window.tracks_table.selectRow(1)

    # Cancelling keeps the open editor.
    _answer_unsaved_prompt(monkeypatch, QMessageBox.StandardButton.Cancel)
    assert window.open_editor_dialog() is editor
    assert window.editor_dialog is editor
    assert editor.isVisible() is True

    # Saving updates the edited track and still opens the selected one.
    _answer_unsaved_prompt(monkeypatch, QMessageBox.StandardButton.Save)
    editor = window.open_editor_dialog()
    assert editor is not None
    assert editor.track == window.tracks[1]
    assert editor.document.lines[0].start_ms == edited.lines[0].start_ms - 500
    assert window.tracks_table.currentRow() == 1
    window.tracks_table.selectRow(0)
    assert window.current_document is edited

    # Reopening the editor for the same track continues with the saved edits.
    window.tracks_table.selectRow(1)
    editor.shift_all_timestamps(700)
    edited = editor.document
    editor = window.open_editor_dialog()
    assert editor is not None
    assert editor.document is edited


def test_removing_a_track_or_exiting_warns_about_unsaved_edits(
    qtbot, tmp_path: Path, monkeypatch
) -> None:
    asked = _answer_unsaved_prompt(monkeypatch, QMessageBox.StandardButton.Cancel)
    messages: list[str] = []
    answer = QMessageBox.StandardButton.No

    def _reply(_parent, _title, text, *_args) -> QMessageBox.StandardButton:
        messages.append(text)
        return answer

    monkeypatch.setattr(QMessageBox, "question", _reply)
    monkeypatch.setattr(QMessageBox, "warning", _reply)
    window = _open_main_window(qtbot, tmp_path, track_count=4)
    window.show()

    def _open_edited_editor() -> LyricsEditorDialog:
        editor = window.open_editor_dialog()
        assert editor is not None
        editor.shift_all_timestamps(500)
        return editor

    # Nothing is lost when unedited lyrics or other tracks are removed.
    window.open_editor_dialog()
    assert window.remove_tracks_at([0]) == 1
    assert window.editor_dialog is None
    editor = _open_edited_editor()
    assert window.remove_tracks_at([1]) == 1
    assert messages == []

    assert window.remove_tracks_at([0]) == 0
    assert window.close() is False
    assert len(window.tracks) == 2
    assert window.editor_dialog is editor
    assert editor.isVisible() is True

    answer = QMessageBox.StandardButton.Yes
    assert window.remove_tracks_at([0]) == 1
    assert window.editor_dialog is None
    _open_edited_editor()
    assert window.close() is True
    assert window.editor_dialog is None

    assert len(messages) == 4
    assert all("unsaved edits" in message for message in messages)
    # The answer already covers the editor, which must not ask again.
    assert asked == []
