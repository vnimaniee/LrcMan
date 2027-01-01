"""UI tests for RowTable: the current row is always a highlighted one."""

from __future__ import annotations

from collections.abc import Callable, Iterator

import pytest
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QAbstractItemView, QApplication, QTableWidgetItem

from lrcman.ui.row_table import RowTable

Gesture = Callable[[RowTable], None]

_NONE = Qt.KeyboardModifier.NoModifier
_CTRL = Qt.KeyboardModifier.ControlModifier
_SHIFT = Qt.KeyboardModifier.ShiftModifier


def _center(table: RowTable, row: int) -> QPoint:
    return table.visualItemRect(table.item(row, 0)).center()


def press_key(key: Qt.Key, modifiers: Qt.KeyboardModifier = _NONE) -> Gesture:
    return lambda table: QTest.keyClick(table, key, modifiers)


def click_row(
    row: int,
    modifiers: Qt.KeyboardModifier = _NONE,
    button: Qt.MouseButton = Qt.MouseButton.LeftButton,
) -> Gesture:
    return lambda table: QTest.mouseClick(
        table.viewport(), button, modifiers, _center(table, row)
    )


def drag_rows(
    first: int, last: int, modifiers: Qt.KeyboardModifier = _NONE
) -> Gesture:
    """Press on one row, move over each row up to another one, and release there."""

    def _drag(table: RowTable) -> None:
        left = Qt.MouseButton.LeftButton
        viewport = table.viewport()
        QTest.mousePress(viewport, left, modifiers, _center(table, first))
        step = 1 if last > first else -1
        for row in range(first + step, last + step, step):
            # QTest.mouseMove() does not hold the button down.
            pos = QPointF(_center(table, row))
            move = QMouseEvent(
                QEvent.Type.MouseMove,
                pos,
                viewport.mapToGlobal(pos),
                Qt.MouseButton.NoButton,
                left,
                modifiers,
            )
            QApplication.sendEvent(viewport, move)
        QTest.mouseRelease(viewport, left, modifiers, _center(table, last))

    return _drag


def selected_rows(table: RowTable) -> list[int]:
    return sorted(index.row() for index in table.selectionModel().selectedRows())


@pytest.fixture
def table(qtbot) -> Iterator[RowTable]:
    table = RowTable(20, 2)
    table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
    table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    for row in range(table.rowCount()):
        for column in range(table.columnCount()):
            table.setItem(row, column, QTableWidgetItem(f"{row}, {column}"))
    qtbot.addWidget(table)
    table.resize(300, 400)
    table.show()
    qtbot.waitExposed(table)
    table.selectRow(2)
    yield table
    # Qt remembers the modifiers of the last key event, also in later tests.
    qtbot.keyRelease(table, Qt.Key.Key_Control)


@pytest.mark.parametrize(
    ("gestures", "selected", "current"),
    [
        # Ctrl+arrow keys work like the arrow keys alone.
        ([press_key(Qt.Key.Key_Down, _CTRL)], [3], 3),
        ([press_key(Qt.Key.Key_Up, _CTRL)], [1], 1),
        ([press_key(Qt.Key.Key_Home, _CTRL)], [0], 0),
        ([press_key(Qt.Key.Key_End, _CTRL)], [19], 19),
        ([press_key(Qt.Key.Key_Down, _CTRL | _SHIFT)], [2, 3], 3),
        ([press_key(Qt.Key.Key_Home, _CTRL | _SHIFT)], [0, 1, 2], 0),
        ([click_row(4, _SHIFT), press_key(Qt.Key.Key_Down, _CTRL)], [5], 5),
        # Dragging over rows selects them all and makes the last one current.
        ([drag_rows(2, 5)], [2, 3, 4, 5], 5),
        ([drag_rows(5, 2)], [2, 3, 4, 5], 2),
        ([drag_rows(5, 7, _CTRL)], [2, 5, 6, 7], 7),
        # After deselecting the current row, the nearest selected one is current.
        ([click_row(5, _CTRL), click_row(5, _CTRL)], [2], 2),
        ([click_row(6, _SHIFT), click_row(6, _CTRL)], [2, 3, 4, 5], 5),
        ([click_row(7, _SHIFT), drag_rows(4, 5, _CTRL)], [2, 3, 6, 7], 6),
        ([click_row(4, _SHIFT), press_key(Qt.Key.Key_Space, _CTRL)], [2, 3], 3),
        # A right click only moves the current row within the selection.
        ([click_row(5, _CTRL, Qt.MouseButton.RightButton)], [2], 2),
        (
            [click_row(5, _SHIFT), click_row(3, _NONE, Qt.MouseButton.RightButton)],
            [2, 3, 4, 5],
            3,
        ),
        # Without any selected row the current one stays.
        ([click_row(2, _CTRL)], [], 2),
    ],
)
def test_current_row_is_selected_and_reported(
    table: RowTable, gestures: list[Gesture], selected: list[int], current: int
) -> None:
    reported = [table.currentRow()]
    table.current_row_changed.connect(lambda: reported.append(table.currentRow()))

    for gesture in gestures:
        gesture(table)

    assert selected_rows(table) == selected
    assert table.currentRow() == current
    assert reported[-1] == current
    # Each change is reported once.
    assert all(a != b for a, b in zip(reported, reported[1:]))


def test_deselecting_a_row_does_not_scroll_away_from_it(table: RowTable) -> None:
    table.selectRow(0)
    table.scrollToBottom()
    position = table.verticalScrollBar().value()
    assert position > 0
    click_row(19, _CTRL)(table)
    click_row(19, _CTRL)(table)
    assert selected_rows(table) == [0]
    assert table.currentRow() == 0
    assert table.verticalScrollBar().value() == position
    # Scrolling to the current row works again afterwards.
    press_key(Qt.Key.Key_Down)(table)
    assert table.verticalScrollBar().value() < position


def test_moving_between_columns_does_not_report_a_row_change(table: RowTable) -> None:
    reported: list[int] = []
    table.current_row_changed.connect(lambda: reported.append(table.currentRow()))
    press_key(Qt.Key.Key_Right)(table)
    assert table.currentColumn() == 1
    assert reported == []
