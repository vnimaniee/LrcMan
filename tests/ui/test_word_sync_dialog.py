"""UI tests for automatic line and word sync in the lyrics editor."""

from __future__ import annotations

from pathlib import Path
import time

import pytest
from PySide6.QtCore import QThreadPool
from PySide6.QtWidgets import QMessageBox

from lrcman.core.models import AudioTrack, LyricsDocument, LyricsLine, LyricsWord, SyncLevel
from lrcman.core.settings import AppSettings
from lrcman.i18n.translator import Translator
from lrcman.services.alignment.base import AlignmentTask
from lrcman.services.alignment.model_store import ModelStore
from lrcman.services.alignment.registry import AlignmentEngineRegistry
from lrcman.services.alignment.word_sync import WordSyncService
from lrcman.ui.editor_dialog import LyricsEditorDialog, _format_row_numbers
from lrcman.ui.main_window import MainWindow
from lrcman.ui.word_sync_dialog import WordSyncDialog
from tests.alignment_fakes import LetterEngine, LetterModel
from tests.ui.test_main_window import _create_flac

_SONG = [(3.0, "hello"), (3.5, "world"), (6.0, "abcdefgxyz")]


class _EndlessModel(LetterModel):
    """Analyzes the song until the job is cancelled."""

    def score(self, samples: object, task: AlignmentTask) -> object:
        task.report("score", 1, 4)
        while True:
            task.check()
            time.sleep(0.005)


def _document() -> LyricsDocument:
    return LyricsDocument(
        sync_level=SyncLevel.LINE,
        lines=(
            LyricsLine(text="Lyrics by somebody", start_ms=0),
            LyricsLine(text="Hello world", start_ms=2900, translation="안녕 세상"),
            LyricsLine(text="abcdefgqqq", start_ms=5900),
            LyricsLine(text="さよなら", start_ms=9000),
        ),
    )


def _service(tmp_path: Path, *engines: LetterEngine) -> WordSyncService:
    return WordSyncService(AlignmentEngineRegistry(engines), ModelStore(tmp_path / "models"))


def _plain_document() -> LyricsDocument:
    texts = ["Lyrics by somebody", "[Verse]", "Hello world", "", "abcdefgqqq"]
    return LyricsDocument(
        sync_level=SyncLevel.PLAIN, lines=tuple(LyricsLine(text=text) for text in texts)
    )


def _editor(
    qtbot,
    song_file: Path,
    service: WordSyncService,
    document: LyricsDocument | None = None,
) -> LyricsEditorDialog:
    track = AudioTrack(path=song_file, audio_format="mp3", title="Song")
    editor = LyricsEditorDialog(
        Translator(language="en"), document or _document(), track=track, word_sync=service
    )
    qtbot.addWidget(editor)
    return editor


def _open(editor: LyricsEditorDialog, level: SyncLevel = SyncLevel.WORD) -> WordSyncDialog:
    line_level = level == SyncLevel.LINE
    button = editor.auto_sync_lines_button if line_level else editor.auto_sync_words_button
    button.click()
    dialog = editor.word_sync_dialog
    assert dialog is not None and dialog.isVisible()
    return dialog


def test_words_are_synced_in_one_undoable_step(
    qtbot, tmp_path: Path, song_file: Path
) -> None:
    editor = _editor(qtbot, song_file, _service(tmp_path, LetterEngine(LetterModel(_SONG))))
    before = editor.document
    dialog = _open(editor)
    assert dialog.scope_buttons["missing"].isChecked()
    assert dialog.scope_buttons["missing"].text() == "Lines without word sync (3)"
    assert dialog.scope_buttons["selected"].text() == "Selected lines (1)"
    assert dialog.skipped_label.text().startswith("1 line(s)")  # Japanese
    assert dialog.start_button.text() == "Start"

    dialog.start_button.click()
    qtbot.waitUntil(lambda: editor.word_sync_dialog is None)
    hello = editor.document.lines[1]
    assert [(word.text, word.start_ms) for word in hello.words] == [
        ("Hello ", 3000),
        ("world", 3500),
    ]
    assert hello.translation == "안녕 세상"
    assert editor.document.lines[0] == before.lines[0]
    assert editor.word_sync_banner.text().splitlines() == [
        "Synced the words of 2 line(s).",
        "Check these highlighted lines by ear: 3",
        "Not found in the song and left unchanged: 1",
    ]
    assert editor._line_highlight.marked == {2}

    # Marks follow their line, and go away once the line was corrected.
    editor.lines_table.selectRow(0)
    editor.delete_line_button.click()
    assert editor._line_highlight.marked == {1}
    assert editor.word_sync_banner.text() == "Check these highlighted lines by ear: 2"
    editor.lines_table.item(1, 1).setText("00:06.100")
    assert editor._line_highlight.marked == set()
    assert editor._word_sync_bar.isHidden()

    for _ in range(2):
        editor.undo_button.click()
    assert editor._line_highlight.marked == {2}
    editor.dismiss_word_sync_button.click()
    assert editor._line_highlight.marked == set()
    assert editor._word_sync_bar.isHidden()
    editor.undo_button.click()
    assert editor.document is before


def test_plain_lyrics_get_line_times_and_then_word_times(
    qtbot, tmp_path: Path, song_file: Path
) -> None:
    service = _service(tmp_path, LetterEngine(LetterModel(_SONG)))
    editor = _editor(qtbot, song_file, service, _plain_document())
    before = editor.document
    dialog = _open(editor, SyncLevel.LINE)
    assert dialog.windowTitle() == "Auto-Sync Lines"
    assert "every line" in dialog.intro_label.text()
    assert dialog.scope_buttons["missing"].isChecked()
    assert dialog.scope_buttons["missing"].text() == "Lines without a start time (3)"
    assert dialog.skipped_label.text().startswith("1 line(s)")  # the label

    dialog.start_button.click()
    qtbot.waitUntil(lambda: editor.word_sync_dialog is None)
    assert editor.document.sync_level is SyncLevel.LINE
    starts = [line.start_ms for line in editor.document.lines]
    assert starts == [0, None, 3000, None, 6000]
    assert editor.word_sync_banner.objectName() == "warningBanner"
    assert editor.word_sync_banner.text().splitlines() == [
        "Synced 2 line(s).",
        "Check these highlighted lines by ear: 5",
        "Not found in the song, so their times are guessed from the lines around them: 1",
    ]
    assert editor._line_highlight.marked == {0, 4}

    # A mark goes away once the time of its line was corrected.
    editor.lines_table.item(0, 1).setText("00:01.000")
    assert editor._line_highlight.marked == {4}
    editor.undo_button.click()
    assert editor._line_highlight.marked == {0, 4}

    dialog = _open(editor, SyncLevel.LINE)
    assert dialog.scope_buttons["missing"].text() == "Lines without a start time (0)"
    dialog.close_button.click()
    dialog = _open(editor, SyncLevel.WORD)
    assert dialog.windowTitle() == "Auto-Sync Words"
    assert dialog.scope_buttons["missing"].text() == "Lines without word sync (3)"
    dialog.start_button.click()
    qtbot.waitUntil(lambda: editor.word_sync_dialog is None)
    hello = editor.document.lines[2]
    assert [word.start_ms for word in hello.words] == [3000, 3500]
    assert editor.word_sync_banner.text().splitlines()[0] == "Synced the words of 2 line(s)."

    for _ in range(2):
        editor.undo_button.click()
    assert editor.document is before
    assert editor._line_highlight.marked == set() and editor._word_sync_bar.isHidden()


def test_undoing_the_sync_hides_its_result(
    qtbot, tmp_path: Path, song_file: Path
) -> None:
    editor = _editor(qtbot, song_file, _service(tmp_path, LetterEngine(LetterModel(_SONG))))
    _open(editor).start()
    qtbot.waitUntil(lambda: editor.word_sync_dialog is None)
    assert not editor._word_sync_bar.isHidden()
    editor.undo_button.click()
    assert editor._word_sync_bar.isHidden()
    editor.redo_button.click()
    assert not editor._word_sync_bar.isHidden()


def test_buttons_need_an_audio_file_and_lyrics(qtbot, song_file: Path) -> None:
    track = AudioTrack(path=song_file, audio_format="mp3", title="Song")
    blank = LyricsDocument(sync_level=SyncLevel.NONE, lines=(LyricsLine(text=" "),))
    for document, used_track, enabled in (
        (_document(), track, True),
        (_plain_document(), track, True),
        (_document(), None, False),
        (blank, track, False),
    ):
        editor = LyricsEditorDialog(Translator(language="en"), document, track=used_track)
        qtbot.addWidget(editor)
        for button in (editor.auto_sync_lines_button, editor.auto_sync_words_button):
            assert button.isEnabled() is enabled
            assert ("Needs an audio file" in button.toolTip()) is not enabled
        if not enabled:
            assert editor.open_word_sync_dialog(SyncLevel.LINE) is None


def test_default_scope_follows_the_selection_and_existing_sync(
    qtbot, tmp_path: Path, song_file: Path
) -> None:
    service = _service(tmp_path, LetterEngine())
    document = _document()

    def default_scope(document: LyricsDocument, selected: set[int]) -> str:
        dialog = WordSyncDialog(
            Translator(language="en"), service, document, song_file, selected_rows=selected
        )
        qtbot.addWidget(dialog)
        return dialog._selected_scope()

    assert default_scope(document, {1}) == "missing"
    assert default_scope(document, {1, 2}) == "selected"
    assert default_scope(document, {3}) == "missing"
    word = (LyricsWord(start_ms=0, text="x"),)
    done = LyricsDocument(
        sync_level=SyncLevel.WORD,
        lines=tuple(LyricsLine(text="x", start_ms=0, words=word) for _ in range(3)),
    )
    assert default_scope(done, {1}) == "selected"

    unreadable = LyricsDocument(sync_level=SyncLevel.LINE, lines=(document.lines[3],))
    dialog = WordSyncDialog(Translator(language="en"), service, unreadable, song_file)
    qtbot.addWidget(dialog)
    assert not dialog.start_button.isEnabled()
    dialog.start()
    assert not dialog.is_running


def test_running_job_can_be_cancelled_and_ends_with_the_editor(
    qtbot, tmp_path: Path, song_file: Path
) -> None:
    editor = _editor(qtbot, song_file, _service(tmp_path, LetterEngine(_EndlessModel())))
    before = editor.document
    dialog = _open(editor)
    dialog.start_button.click()
    qtbot.waitUntil(lambda: dialog.progress_label.text() == "Analyzing the song... 25%")
    assert dialog.progress_bar.value() == 25
    assert not dialog.start_button.isEnabled() and not dialog.engine_combo.isEnabled()

    dialog.close_button.click()
    assert dialog.progress_label.text() == "Stopping..."
    qtbot.waitUntil(lambda: not dialog.is_running)
    assert dialog.isVisible() and dialog.start_button.isEnabled()
    assert dialog.error_banner.isHidden() and dialog.progress_bar.isHidden()

    dialog.start_button.click()
    qtbot.waitUntil(lambda: dialog.progress_bar.value() == 25)
    editor.show()
    editor.close()
    assert not dialog.isVisible() and editor.word_sync_dialog is None
    assert QThreadPool.globalInstance().waitForDone(3000)
    assert editor.document is before


def test_failure_is_explained_in_the_active_language(
    qtbot, tmp_path: Path, song_file: Path
) -> None:
    class BrokenEngine(LetterEngine):
        def load(self, files: object) -> LetterModel:
            raise RuntimeError("unsupported CPU")

    translator = Translator(language="en")
    dialog = WordSyncDialog(
        translator, _service(tmp_path, BrokenEngine()), _document(), song_file
    )
    qtbot.addWidget(dialog)
    dialog.start()
    qtbot.waitUntil(lambda: not dialog.is_running)
    assert dialog.error_banner.text() == "Something went wrong: unsupported CPU"
    translator.set_language("ko")
    dialog.retranslate_ui()
    assert dialog.error_banner.text() == "오류가 발생했습니다: unsupported CPU"
    assert dialog.windowTitle() == "단어 싱크 자동 맞춤"


def test_downloaded_model_can_be_deleted(
    qtbot, tmp_path: Path, song_file: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    engine = LetterEngine()
    service = _service(tmp_path, engine)
    folder = service.store.folder(engine)
    folder.mkdir(parents=True)
    (folder / "model.bin").write_bytes(b"model")
    dialog = WordSyncDialog(Translator(language="en"), service, _document(), song_file)
    qtbot.addWidget(dialog)
    assert not dialog.remove_button.isHidden()

    answers = [QMessageBox.StandardButton.No, QMessageBox.StandardButton.Yes]
    monkeypatch.setattr(QMessageBox, "question", lambda *_args: answers.pop(0))
    dialog.remove_button.click()
    assert folder.exists()
    dialog.remove_button.click()
    assert not folder.exists() and dialog.remove_button.isHidden()


def test_chosen_engine_is_remembered(qtbot, tmp_path: Path) -> None:
    other = LetterEngine()
    other.engine_id = "other"
    service = _service(tmp_path, LetterEngine(), other)
    settings_path = tmp_path / "settings.json"
    window = MainWindow(
        Translator(language="en"),
        word_sync_service=service,
        settings=AppSettings(language="en"),
        settings_path=settings_path,
        confirm_on_close=False,
    )
    qtbot.addWidget(window)
    flac = tmp_path / "song.flac"
    _create_flac(flac)
    flac.with_suffix(".lrc").write_text("[00:01.00]Hello world\n", encoding="utf-8")
    window.add_paths([flac])
    window.tracks_table.selectRow(0)

    for _ in range(2):  # The second editor uses what was chosen in the first one.
        editor = window.open_editor_dialog()
        dialog = _open(editor)
        chosen = dialog.engine_combo.currentData()
        dialog.engine_combo.setCurrentIndex(1)
        editor.close()
    assert chosen == "other"
    assert AppSettings.load(settings_path).word_sync_engine == "other"


def test_row_numbers_are_collapsed_to_ranges() -> None:
    assert _format_row_numbers([0, 1, 2, 7, 11, 12]) == "1-3, 8, 12-13"
    assert _format_row_numbers([]) == ""
