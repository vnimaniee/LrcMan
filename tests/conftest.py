"""Shared pytest fixtures for lrcman tests."""

from __future__ import annotations

from pathlib import Path

import pytest
from PySide6.QtWidgets import QMessageBox

from lrcman.ui import styles
from lrcman.ui.editor_dialog import LyricsEditorDialog


@pytest.fixture(autouse=True)
def _discard_unsaved_edits(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep the editor's prompt from blocking when qtbot closes an edited editor."""
    monkeypatch.setattr(
        LyricsEditorDialog,
        "_ask_about_unsaved_edits",
        lambda _self: QMessageBox.StandardButton.Discard,
    )


@pytest.fixture(autouse=True)
def _default_accent(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep colors independent of the host accent and of other tests."""
    monkeypatch.setattr(styles, "detect_system_accent", lambda _app=None: None)
    styles.set_accent_color(styles.DEFAULT_ACCENT)


@pytest.fixture
def song_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Return an audio file that alignment engines get without decoding it."""
    monkeypatch.setattr(
        "lrcman.services.alignment.audio.load_audio", lambda path, task: path
    )
    path = tmp_path / "song.mp3"
    path.write_bytes(b"audio")
    return path
