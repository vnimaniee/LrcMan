"""Modeless dialog for inspecting, refreshing, and clearing debug log output."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices, QShowEvent, QTextCursor
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from lrcman.core.logging_config import clear_log_file, get_active_log_file
from lrcman.i18n.translator import Translator
from lrcman.ui.styles import apply_window_titlebar_theme


class DebugLogDialog(QDialog):
    """Displays the active debug log file with Refresh, Clear, and Open Folder actions."""

    def __init__(
        self,
        translator: Translator,
        *,
        log_file_fn: Callable[[], Path] = get_active_log_file,
        theme_mode: str = "light",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._translator = translator
        self._log_file_fn = log_file_fn
        self._theme_mode = theme_mode

        self.setWindowFlag(Qt.WindowType.Window, True)
        self.resize(820, 520)
        self.setMinimumSize(560, 340)

        self._build_ui()
        self.retranslate_ui()
        self.refresh_log()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(10, 10, 10, 10)
        root.setSpacing(8)

        self.path_label = QLabel(self)
        self.path_label.setObjectName("mutedLabel")
        self.path_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        root.addWidget(self.path_label)

        self.log_text = QPlainTextEdit(self)
        self.log_text.setObjectName("borderedEditor")
        self.log_text.setReadOnly(True)
        self.log_text.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        root.addWidget(self.log_text, stretch=1)

        btn_row = QHBoxLayout()
        self.refresh_button = QPushButton(self)
        self.refresh_button.clicked.connect(self.refresh_log)

        self.clear_button = QPushButton(self)
        self.clear_button.clicked.connect(self.clear_log)

        self.open_folder_button = QPushButton(self)
        self.open_folder_button.clicked.connect(self.open_log_folder)

        self.close_button = QPushButton(self)
        self.close_button.clicked.connect(self.close)

        btn_row.addWidget(self.refresh_button)
        btn_row.addWidget(self.clear_button)
        btn_row.addWidget(self.open_folder_button)
        btn_row.addStretch(1)
        btn_row.addWidget(self.close_button)
        root.addLayout(btn_row)

    def _t(self, key: str, **kwargs: object) -> str:
        return self._translator.t(key, **kwargs)

    def apply_theme(self, theme_mode: str) -> None:
        """Apply light or dark window titlebar styling."""
        self._theme_mode = theme_mode
        apply_window_titlebar_theme(self, theme_mode)

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        apply_window_titlebar_theme(self, self._theme_mode)

    def retranslate_ui(self) -> None:
        """Apply active translator strings to the dialog."""
        self.setWindowTitle(self._t("dialog.debug_log.title"))
        self.path_label.setText(
            self._t("label.log_file_path", path=str(self._log_file_fn()))
        )
        self.log_text.setPlaceholderText(self._t("placeholder.no_debug_log"))
        self.refresh_button.setText(self._t("button.refresh"))
        self.clear_button.setText(self._t("button.clear_log"))
        self.open_folder_button.setText(self._t("action.open_log_folder"))
        self.close_button.setText(self._t("button.close"))

    def refresh_log(self) -> None:
        """Reload the current log file content into the viewer."""
        log_path = self._log_file_fn()
        self.path_label.setText(
            self._t("label.log_file_path", path=str(log_path))
        )
        if not log_path.is_file():
            self.log_text.clear()
            return
        try:
            content = log_path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            content = ""
        self.log_text.setPlainText(content)
        cursor = self.log_text.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.End)
        self.log_text.setTextCursor(cursor)

    def clear_log(self) -> None:
        """Clear the active log file and refresh the view."""
        clear_log_file(self._log_file_fn())
        self.refresh_log()

    def open_log_folder(self) -> None:
        """Open the folder containing the active log file in the OS file manager."""
        log_dir = self._log_file_fn().parent
        log_dir.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(log_dir)))
