"""Dialog that finds line or word timestamps for lyrics by analyzing the audio."""

from __future__ import annotations

from collections.abc import Collection
from pathlib import Path

from PySide6.QtCore import QThreadPool, Signal
from PySide6.QtGui import QShowEvent
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QComboBox,
    QDialog,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QRadioButton,
    QVBoxLayout,
    QWidget,
)

from lrcman.core.models import LyricsDocument, SyncLevel
from lrcman.i18n.translator import Translator
from lrcman.services.alignment.base import AlignmentEngine, AlignmentError
from lrcman.services.alignment.word_sync import WordSyncResult, WordSyncService
from lrcman.ui.styles import apply_window_titlebar_theme
from lrcman.ui.workers import WordSyncWorker

_WIDTH = 500
_SCOPES = ("missing", "selected", "all")


def _format_megabytes(size: int) -> str:
    return f"{size / 1e6:.0f} MB"


class WordSyncDialog(QDialog):
    """Lets the user pick lines and a model, then runs the alignment.

    Depending on ``level``, whole lines or all of their words get timestamps.
    """

    synced = Signal(object)  # WordSyncResult
    engine_selected = Signal(str)  # engine_id

    def __init__(
        self,
        translator: Translator,
        service: WordSyncService,
        document: LyricsDocument,
        audio_path: Path,
        *,
        level: SyncLevel = SyncLevel.WORD,
        selected_rows: Collection[int] = (),
        engine_id: str = "",
        theme_mode: str = "light",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._translator = translator
        self._service = service
        self._document = document
        self._audio_path = audio_path
        self._level = level
        self._selected_rows = frozenset(selected_rows)
        self._theme_mode = theme_mode
        self._engine: AlignmentEngine = service.engines.resolve(engine_id)
        self._worker: WordSyncWorker | None = None  # set while a job is running
        self._progress = ("prepare", 0, 0)  # stage, done, total
        self._error: tuple[str, str] | None = None  # translation key, detail

        self._build_ui()
        self._select_default_scope()
        self.retranslate_ui()

    @property
    def is_running(self) -> bool:
        """Return True while a job is running or still stopping."""
        return self._worker is not None

    # ------------------------------------------------------------------
    # UI construction
    # ------------------------------------------------------------------
    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 16, 16, 16)
        root.setSpacing(12)

        self.intro_label = QLabel(self)
        self.intro_label.setWordWrap(True)
        root.addWidget(self.intro_label)

        # Everything that must not change while a job is running.
        self._setup = QWidget(self)
        setup = QVBoxLayout(self._setup)
        setup.setContentsMargins(0, 0, 0, 0)
        setup.setSpacing(6)

        self._scope_title = QLabel(self._setup)
        self._scope_title.setObjectName("paneTitle")
        setup.addWidget(self._scope_title)
        self._scope_group = QButtonGroup(self)
        self.scope_buttons: dict[str, QRadioButton] = {}
        for scope in _SCOPES:
            button = QRadioButton(self._setup)
            button.toggled.connect(self._refresh)
            self._scope_group.addButton(button)
            self.scope_buttons[scope] = button
            setup.addWidget(button)
        self.skipped_label = QLabel(self._setup)
        self.skipped_label.setObjectName("mutedLabel")
        self.skipped_label.setWordWrap(True)
        setup.addWidget(self.skipped_label)

        setup.addSpacing(6)
        self._model_title = QLabel(self._setup)
        self._model_title.setObjectName("paneTitle")
        setup.addWidget(self._model_title)
        model_row = QHBoxLayout()
        self.engine_combo = QComboBox(self._setup)
        for engine in self._service.engines.list_engines():
            self.engine_combo.addItem("", engine.engine_id)
        self.engine_combo.setCurrentIndex(
            self.engine_combo.findData(self._engine.engine_id)
        )
        self.engine_combo.currentIndexChanged.connect(self._on_engine_changed)
        self.remove_button = QPushButton(self._setup)
        self.remove_button.clicked.connect(self._on_remove_clicked)
        model_row.addWidget(self.engine_combo, stretch=1)
        model_row.addWidget(self.remove_button)
        setup.addLayout(model_row)
        self.model_label = QLabel(self._setup)
        self.model_label.setObjectName("mutedLabel")
        self.model_label.setWordWrap(True)
        self.model_label.setOpenExternalLinks(True)
        setup.addWidget(self.model_label)
        root.addWidget(self._setup)

        self.error_banner = QLabel(self)
        self.error_banner.setObjectName("warningBanner")
        self.error_banner.setWordWrap(True)
        root.addWidget(self.error_banner)

        self.progress_label = QLabel(self)
        root.addWidget(self.progress_label)
        self.progress_bar = QProgressBar(self)
        self.progress_bar.setFixedHeight(8)
        self.progress_bar.setTextVisible(False)
        root.addWidget(self.progress_bar)

        button_row = QHBoxLayout()
        self.close_button = QPushButton(self)
        self.close_button.clicked.connect(self._on_close_clicked)
        self.start_button = QPushButton(self)
        self.start_button.setObjectName("primaryButton")
        self.start_button.clicked.connect(self.start)
        button_row.addStretch(1)
        button_row.addWidget(self.close_button)
        button_row.addWidget(self.start_button)
        root.addLayout(button_row)

        for button in self.findChildren(QPushButton):
            button.setAutoDefault(False)
            button.setDefault(False)

    def _t(self, key: str, **kwargs: object) -> str:
        return self._translator.t(key, **kwargs)

    def _level_key(self, name: str) -> str:
        """Return the key of a text that differs between line and word sync."""
        prefix = "line_sync" if self._level == SyncLevel.LINE else "word_sync"
        return f"{prefix}.{name}"

    def apply_theme(self, theme_mode: str) -> None:
        """Apply light or dark window titlebar styling."""
        self._theme_mode = theme_mode
        apply_window_titlebar_theme(self, theme_mode)

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        apply_window_titlebar_theme(self, self._theme_mode)

    def retranslate_ui(self) -> None:
        """Apply active translator strings to the dialog."""
        self.setWindowTitle(self._t(self._level_key("title")))
        self.intro_label.setText(self._t(self._level_key("intro")))
        self._scope_title.setText(self._t("word_sync.scope"))
        self._model_title.setText(self._t("word_sync.model"))
        for index, engine in enumerate(self._service.engines.list_engines()):
            self.engine_combo.setItemText(index, self._t(engine.display_name_key))
        self.remove_button.setText(self._t("word_sync.remove_model"))
        self._refresh()

    # ------------------------------------------------------------------
    # State
    # ------------------------------------------------------------------
    def _rows_by_scope(self) -> dict[str, list[int]]:
        readable = self._service.alignable_rows(self._engine, self._document)
        lines = self._document.lines
        if self._level == SyncLevel.LINE:
            missing = [row for row in readable if lines[row].start_ms is None]
        else:
            missing = [row for row in readable if not lines[row].words]
        return {
            "missing": missing,
            "selected": [row for row in readable if row in self._selected_rows],
            "all": readable,
        }

    def _selected_scope(self) -> str:
        return next(
            scope for scope, button in self.scope_buttons.items() if button.isChecked()
        )

    def _select_default_scope(self) -> None:
        """Preselect the lines that the user most likely means."""
        rows = self._rows_by_scope()
        order = list(_SCOPES)
        if len(self._selected_rows) > 1:
            order.insert(0, "selected")
        scope = next((scope for scope in order if rows[scope]), "all")
        self.scope_buttons[scope].setChecked(True)

    def _refresh(self) -> None:
        """Show the current choices, model state, and progress."""
        rows = self._rows_by_scope()
        scope_keys = {
            "missing": self._level_key("scope.missing"),
            "selected": "word_sync.scope.selected",
            "all": "word_sync.scope.all",
        }
        for scope, button in self.scope_buttons.items():
            button.setText(self._t(scope_keys[scope], count=len(rows[scope])))
            button.setEnabled(bool(rows[scope]))
        written = sum(1 for line in self._document.lines if line.text.strip())
        skipped = written - len(rows["all"])
        self.skipped_label.setText(self._t("word_sync.skipped", count=skipped))
        self.skipped_label.setVisible(skipped > 0)

        running = self._worker is not None
        stopping = running and self._worker.cancelled
        store = self._service.store
        installed = store.is_installed(self._engine)
        self._setup.setEnabled(not running)
        self.remove_button.setVisible(store.folder(self._engine).exists())
        self.model_label.setText(self._model_text(installed))
        self.start_button.setText(
            self._t("word_sync.start" if installed else "word_sync.download_and_start")
        )
        self.start_button.setEnabled(not running and bool(rows[self._selected_scope()]))
        self.close_button.setText(self._t("button.cancel" if running else "button.close"))
        self.close_button.setEnabled(not stopping)

        self.error_banner.setVisible(self._error is not None)
        if self._error is not None:
            key, detail = self._error
            self.error_banner.setText(self._t(key, detail=detail))
        self._refresh_progress()

        layout = self.layout()
        layout.activate()
        self.setFixedSize(_WIDTH, layout.totalHeightForWidth(_WIDTH))

    def _model_text(self, installed: bool) -> str:
        remaining = self._service.store.remaining_bytes(self._engine)
        if installed:
            key, size = "word_sync.model.installed", self._engine.download_size
        elif remaining < self._engine.download_size:
            key, size = "word_sync.model.partial", remaining
        else:
            key, size = "word_sync.model.missing", remaining
        link = f'<a href="{self._engine.info_url}">{self._t("word_sync.model.info")}</a>'
        return f"{self._t(key, size=_format_megabytes(size))} {link}"

    def _refresh_progress(self) -> None:
        running = self._worker is not None
        self.progress_label.setVisible(running)
        self.progress_bar.setVisible(running)
        if not running:
            return
        stage, done, total = self._progress
        if self._worker.cancelled:
            stage, total = "stopping", 0
        percent = int(100 * done / total) if total else 0
        self.progress_label.setText(
            self._t(
                f"word_sync.stage.{stage}",
                done=_format_megabytes(done),
                total=_format_megabytes(total),
                percent=percent,
            )
        )
        # An empty range shows a moving bar for stages of unknown length.
        self.progress_bar.setRange(0, 100 if total else 0)
        self.progress_bar.setValue(percent)

    def _on_engine_changed(self, _index: int) -> None:
        self._engine = self._service.engines.resolve(
            self.engine_combo.currentData()
        )
        self._error = None
        self._select_default_scope()
        self._refresh()
        self.engine_selected.emit(self._engine.engine_id)

    def _on_remove_clicked(self) -> None:
        reply = QMessageBox.question(
            self,
            self._t("word_sync.remove_model"),
            self._t(
                "word_sync.remove_model.confirm",
                size=_format_megabytes(self._engine.download_size),
            ),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
        self._error = None
        try:
            self._service.store.remove(self._engine)
        except AlignmentError as exc:
            self._error = (exc.key, exc.detail)
        self._refresh()

    # ------------------------------------------------------------------
    # Running the job
    # ------------------------------------------------------------------
    def start(self) -> None:
        """Align the chosen lines in the background, downloading the model first."""
        rows = self._rows_by_scope()[self._selected_scope()]
        if self._worker is not None or not rows:
            return
        self._error = None
        self._progress = ("prepare", 0, 0)
        self._worker = WordSyncWorker(
            self._service,
            self._engine,
            self._document,
            self._audio_path,
            rows,
            self._level,
        )
        self._worker.signals.progress.connect(self._on_progress)
        self._worker.signals.finished.connect(self._on_finished)
        self._worker.signals.failed.connect(self._on_failed)
        self._worker.signals.cancelled.connect(self._on_stopped)
        self._refresh()
        QThreadPool.globalInstance().start(self._worker)

    def _on_progress(self, stage: str, done: int, total: int) -> None:
        self._progress = (stage, done, total)
        self._refresh_progress()

    def _on_finished(self, result: WordSyncResult) -> None:
        if self._worker is None or self._worker.cancelled:
            self._on_stopped()
            return
        self._worker = None
        self.accept()
        self.synced.emit(result)
        QApplication.alert(self.parentWidget() or self)

    def _on_failed(self, key: str, detail: str) -> None:
        self._error = (key, detail)
        self._on_stopped()
        QApplication.alert(self)

    def _on_stopped(self) -> None:
        self._worker = None
        self._refresh()

    def _on_close_clicked(self) -> None:
        if self._worker is None:
            self.reject()
        else:
            self._worker.cancel()
            self._refresh()

    def reject(self) -> None:
        """Close the dialog, cancelling a running job."""
        if self._worker is not None:
            self._worker.cancel()
        super().reject()
