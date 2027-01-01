"""Table whose current row, the one the app acts on, is always a highlighted one."""

from __future__ import annotations

from PySide6.QtCore import (
    QEvent,
    QItemSelectionModel,
    QModelIndex,
    QPersistentModelIndex,
    Qt,
    Signal,
)
from PySide6.QtGui import QKeyEvent, QMouseEvent
from PySide6.QtWidgets import QTableWidget, QWidget


class RowTable(QTableWidget):
    """Table of rows that keeps the current row among the selected rows.

    The app acts on the current row, but only the selection is visible. Qt lets the
    two part: Ctrl+arrow keys move the current row alone, and Ctrl+click can
    deselect it. Actions would then apply to a row that is not highlighted.
    """

    # Use this to show the current row. itemSelectionChanged is not enough: while
    # rows are selected by dragging, Qt emits it before updating the current row.
    current_row_changed = Signal()

    def __init__(
        self, rows: int, columns: int, parent: QWidget | None = None
    ) -> None:
        super().__init__(rows, columns, parent)
        self.currentCellChanged.connect(self._on_current_cell_changed)

    def selectionCommand(
        self,
        index: QModelIndex | QPersistentModelIndex,
        event: QEvent | None = None,
    ) -> QItemSelectionModel.SelectionFlag:
        """Make Ctrl+arrow keys move the selection like the arrow keys alone."""
        command = super().selectionCommand(index, event)
        if (
            isinstance(event, QKeyEvent)
            and command == QItemSelectionModel.SelectionFlag.NoUpdate
        ):
            modifiers = event.modifiers() & ~Qt.KeyboardModifier.ControlModifier
            command = super().selectionCommand(
                index, QKeyEvent(event.type(), event.key(), modifiers)
            )
        return command

    def keyPressEvent(self, event: QKeyEvent) -> None:
        super().keyPressEvent(event)
        self._keep_current_row_selected()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        super().mouseReleaseEvent(event)
        self._keep_current_row_selected()

    def _keep_current_row_selected(self) -> None:
        """Make the nearest selected row current if the current one was deselected."""
        current = self.currentIndex()
        selection = self.selectionModel()
        if selection.isSelected(current):
            return
        rows = [index.row() for index in selection.selectedRows()]
        if not rows:
            return
        nearest = min(rows, key=lambda row: abs(row - current.row()))
        # That row may be far away, so do not let Qt scroll to it.
        self.setAutoScroll(False)
        selection.setCurrentIndex(
            self.model().index(nearest, max(0, current.column())),
            QItemSelectionModel.SelectionFlag.NoUpdate,
        )
        self.setAutoScroll(True)

    def _on_current_cell_changed(
        self, row: int, _column: int, previous_row: int, _previous_column: int
    ) -> None:
        if row != previous_row:
            self.current_row_changed.emit()
