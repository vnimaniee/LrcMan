"""Crisp monochrome vector icons drawn with QPainter for HiDPI Minimal Workspace UI."""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPainterPath, QPen, QPixmap


def make_mono_icon(
    name: str, *, color: str, disabled_color: str | None = None
) -> QIcon:
    """Create a 2x HiDPI monochrome icon in the given stroke color."""
    icon = QIcon()
    icon.addPixmap(
        _render_icon_pixmap(name, color),
        QIcon.Mode.Normal,
        QIcon.State.Off,
    )
    if disabled_color:
        icon.addPixmap(
            _render_icon_pixmap(name, disabled_color),
            QIcon.Mode.Disabled,
            QIcon.State.Off,
        )
    return icon


def _render_icon_pixmap(name: str, color_hex: str) -> QPixmap:
    size = 36  # Drawn at 2x for 18x18 crisp rendering.
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.GlobalColor.transparent)

    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

    fg = QColor(color_hex)
    pen = QPen(fg, 2.4)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    painter.setPen(pen)
    painter.setBrush(Qt.BrushStyle.NoBrush)

    if name == "add_files":
        painter.drawLine(QPointF(18, 8), QPointF(18, 28))
        painter.drawLine(QPointF(8, 18), QPointF(28, 18))
    elif name == "add_folder":
        path = QPainterPath()
        path.moveTo(6, 11)
        path.lineTo(14.5, 11)
        path.lineTo(17.5, 14)
        path.lineTo(30, 14)
        path.lineTo(30, 27)
        path.lineTo(6, 27)
        path.closeSubpath()
        painter.drawPath(path)
    elif name == "search":
        painter.drawEllipse(QRectF(7.5, 7.5, 15.5, 15.5))
        painter.drawLine(QPointF(21, 21), QPointF(28.5, 28.5))
    elif name == "search_all":
        painter.drawLine(QPointF(7, 10), QPointF(29, 10))
        painter.drawLine(QPointF(7, 17), QPointF(18, 17))
        painter.drawLine(QPointF(7, 24), QPointF(15, 24))
        painter.drawEllipse(QRectF(20.5, 18, 8.5, 8.5))
        painter.drawLine(QPointF(27.8, 25.3), QPointF(30.5, 28))
    elif name == "load_existing":
        # Music note + refresh cue
        painter.drawEllipse(QRectF(9, 21.5, 6.5, 5.5))
        painter.drawLine(QPointF(15.5, 24), QPointF(15.5, 10))
        painter.drawLine(QPointF(15.5, 10), QPointF(26.5, 8))
        painter.drawLine(QPointF(26.5, 8), QPointF(26.5, 21))
        painter.drawEllipse(QRectF(20, 18.5, 6.5, 5.5))
    elif name == "load_file":
        path = QPainterPath()
        path.moveTo(10, 7)
        path.lineTo(21, 7)
        path.lineTo(27, 13)
        path.lineTo(27, 29)
        path.lineTo(10, 29)
        path.closeSubpath()
        painter.drawPath(path)
        painter.drawLine(QPointF(21, 7), QPointF(21, 13))
        painter.drawLine(QPointF(21, 13), QPointF(27, 13))
    elif name == "remove":
        painter.drawLine(QPointF(8.5, 11.5), QPointF(27.5, 11.5))
        painter.drawLine(QPointF(14.5, 8), QPointF(21.5, 8))
        painter.drawRoundedRect(QRectF(11, 11.5, 14, 16.5), 2, 2)
        painter.drawLine(QPointF(15.5, 16), QPointF(15.5, 23.5))
        painter.drawLine(QPointF(20.5, 16), QPointF(20.5, 23.5))
    elif name == "sun":
        painter.drawEllipse(QRectF(12.5, 12.5, 11, 11))
        rays = (
            ((18, 6.5), (18, 9)),
            ((18, 27), (18, 29.5)),
            ((6.5, 18), (9, 18)),
            ((27, 18), (29.5, 18)),
            ((10, 10), (11.8, 11.8)),
            ((24.2, 24.2), (26, 26)),
            ((26, 10), (24.2, 11.8)),
            ((11.8, 24.2), (10, 26)),
        )
        for (x1, y1), (x2, y2) in rays:
            painter.drawLine(QPointF(x1, y1), QPointF(x2, y2))
    elif name == "moon":
        path = QPainterPath()
        path.moveTo(24.5, 21.5)
        path.arcTo(QRectF(9.5, 8.5, 18, 18), 320, -230)
        path.quadTo(17.5, 19.5, 24.5, 21.5)
        painter.drawPath(path)
    elif name == "settings":
        # Three horizontal slider bars
        painter.drawLine(QPointF(7.5, 11), QPointF(28.5, 11))
        painter.drawLine(QPointF(7.5, 18), QPointF(28.5, 18))
        painter.drawLine(QPointF(7.5, 25), QPointF(28.5, 25))
        painter.setBrush(fg)
        painter.drawEllipse(QRectF(11.5, 8.5, 5, 5))
        painter.drawEllipse(QRectF(20.5, 15.5, 5, 5))
        painter.drawEllipse(QRectF(13.5, 22.5, 5, 5))

    painter.end()
    pixmap.setDevicePixelRatio(2.0)
    return pixmap
