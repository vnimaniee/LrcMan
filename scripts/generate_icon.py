"""Generate multi-resolution LrcMan application icons (PNG and Windows ICO)."""

from __future__ import annotations

from pathlib import Path
import struct
import sys

from PySide6.QtCore import QBuffer, QIODevice, QPointF, QRectF, Qt
from PySide6.QtGui import (
    QColor,
    QGuiApplication,
    QImage,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
)

ICO_SIZES: tuple[int, ...] = (16, 24, 32, 48, 64, 128, 256)


def render_icon_image(size: int) -> QImage:
    """Render the LrcMan vector emblem into an ARGB32 QImage of size x size."""
    image = QImage(size, size, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)

    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

    # Normalize drawing onto a 256x256 logical coordinate space.
    scale = size / 256.0
    painter.scale(scale, scale)

    # Rounded squircle background with diagonal blue-to-indigo gradient.
    margin = 14.0
    bg_rect = QRectF(margin, margin, 256.0 - 2 * margin, 256.0 - 2 * margin)
    bg_path = QPainterPath()
    bg_path.addRoundedRect(bg_rect, 54.0, 54.0)

    grad = QLinearGradient(QPointF(16.0, 14.0), QPointF(240.0, 242.0))
    grad.setColorAt(0.0, QColor("#2563eb"))
    grad.setColorAt(0.55, QColor("#4338ca"))
    grad.setColorAt(1.0, QColor("#312e81"))
    painter.fillPath(bg_path, grad)

    # Subtle top sheen for depth.
    sheen_grad = QLinearGradient(QPointF(128.0, 14.0), QPointF(128.0, 140.0))
    sheen_grad.setColorAt(0.0, QColor(255, 255, 255, 42))
    sheen_grad.setColorAt(1.0, QColor(255, 255, 255, 0))
    painter.fillPath(bg_path, sheen_grad)

    # Subtle crisp inner rim.
    rim_pen = QPen(QColor(255, 255, 255, 46), 3.0)
    painter.setPen(rim_pen)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawPath(bg_path)

    # Synced lyric lines (left side) representing word-by-word karaoke highlight.
    painter.setPen(Qt.PenStyle.NoPen)

    # Line 1 (dimmed previous line)
    painter.setBrush(QColor(255, 255, 255, 110))
    painter.drawRoundedRect(QRectF(44.0, 62.0, 104.0, 20.0), 10.0, 10.0)

    # Line 2 (active synced line: glowing cyan sung portion + crisp white remainder)
    active_bg = QRectF(44.0, 104.0, 116.0, 26.0)
    painter.setBrush(QColor(255, 255, 255, 245))
    painter.drawRoundedRect(active_bg, 13.0, 13.0)

    sung_grad = QLinearGradient(QPointF(44.0, 104.0), QPointF(118.0, 130.0))
    sung_grad.setColorAt(0.0, QColor("#38bdf8"))
    sung_grad.setColorAt(1.0, QColor("#22d3ee"))
    painter.setBrush(sung_grad)
    painter.drawRoundedRect(QRectF(44.0, 104.0, 74.0, 26.0), 13.0, 13.0)

    # Line 3 (upcoming line)
    painter.setBrush(QColor(255, 255, 255, 115))
    painter.drawRoundedRect(QRectF(44.0, 150.0, 84.0, 20.0), 10.0, 10.0)

    # Line 4 (short bottom line)
    painter.setBrush(QColor(255, 255, 255, 80))
    painter.drawRoundedRect(QRectF(44.0, 186.0, 56.0, 16.0), 8.0, 8.0)

    # Stylized eighth-note emblem on the right with subtle shadow.
    def _draw_note(offset_x: float, offset_y: float, color: QColor) -> None:
        painter.save()
        painter.translate(offset_x, offset_y)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(color)

        # Stem
        painter.drawRoundedRect(QRectF(176.0, 74.0, 18.0, 104.0), 9.0, 9.0)

        # Flag curving down-right
        flag = QPainterPath()
        flag.moveTo(186.0, 74.0)
        flag.cubicTo(222.0, 82.0, 224.0, 114.0, 208.0, 132.0)
        flag.cubicTo(208.0, 112.0, 198.0, 102.0, 186.0, 98.0)
        flag.closeSubpath()
        painter.fillPath(flag, color)

        # Tilted note head
        painter.save()
        painter.translate(166.0, 178.0)
        painter.rotate(-22.0)
        painter.drawEllipse(QRectF(-27.0, -19.0, 54.0, 38.0))
        painter.restore()
        painter.restore()

    _draw_note(0.0, 6.0, QColor(15, 23, 42, 85))
    _draw_note(0.0, 0.0, QColor("#ffffff"))

    painter.end()
    return image


def render_chevron_image(direction: str, color_hex: str, size: int = 32) -> QImage:
    """Render a crisp anti-aliased chevron arrow PNG for QComboBox and QSpinBox."""
    image = QImage(size, size, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)

    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    scale = size / 16.0
    painter.scale(scale, scale)

    pen = QPen(QColor(color_hex), 1.65)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    painter.setPen(pen)
    painter.setBrush(Qt.BrushStyle.NoBrush)

    path = QPainterPath()
    if direction == "up":
        path.moveTo(4.0, 10.0)
        path.lineTo(8.0, 6.0)
        path.lineTo(12.0, 10.0)
    else:
        path.moveTo(4.0, 6.0)
        path.lineTo(8.0, 10.0)
        path.lineTo(12.0, 6.0)
    painter.drawPath(path)
    painter.end()
    return image


def image_to_png_bytes(image: QImage) -> bytes:
    """Encode a QImage as PNG bytes in memory."""
    buf = QBuffer()
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(buf, "PNG")
    data = bytes(buf.data())
    buf.close()
    return data


def write_ico(images: list[tuple[int, bytes]], output_path: Path) -> None:
    """Write a multi-resolution PNG-compressed Windows .ico file."""
    header = struct.pack("<HHH", 0, 1, len(images))
    entries: list[bytes] = []
    offset = 6 + 16 * len(images)

    for size, png_bytes in images:
        dim = 0 if size >= 256 else size
        entry = struct.pack(
            "<BBBBHHII",
            dim,
            dim,
            0,
            0,
            1,
            32,
            len(png_bytes),
            offset,
        )
        entries.append(entry)
        offset += len(png_bytes)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_bytes(header + b"".join(entries) + b"".join(b for _, b in images))


def main() -> int:
    app = QGuiApplication(sys.argv)
    _ = app

    project_root = Path(__file__).resolve().parent.parent
    icons_dir = project_root / "src" / "lrcman" / "resources" / "icons"
    icons_dir.mkdir(parents=True, exist_ok=True)

    frames: list[tuple[int, bytes]] = []
    for size in ICO_SIZES:
        img = render_icon_image(size)
        png_bytes = image_to_png_bytes(img)
        frames.append((size, png_bytes))
        if size == 256:
            (icons_dir / "lrcman.png").write_bytes(png_bytes)

    write_ico(frames, icons_dir / "lrcman.ico")

    chevron_specs = (
        ("chevron_down_light.png", "down", "#71717a"),
        ("chevron_down_light_disabled.png", "down", "#a1a1aa"),
        ("chevron_down_dark.png", "down", "#a1a1aa"),
        ("chevron_down_dark_disabled.png", "down", "#52525b"),
        ("chevron_up_light.png", "up", "#71717a"),
        ("chevron_up_light_disabled.png", "up", "#a1a1aa"),
        ("chevron_up_dark.png", "up", "#a1a1aa"),
        ("chevron_up_dark_disabled.png", "up", "#52525b"),
    )
    for filename, direction, color_hex in chevron_specs:
        img = render_chevron_image(direction, color_hex, size=32)
        (icons_dir / filename).write_bytes(image_to_png_bytes(img))

    print(f"Generated icons in {icons_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
