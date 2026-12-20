"""view.render: a PNG of the skeleton at one moment, with its bones drawn over the images, so an
assistant can look at what it made (no window needed)."""

from __future__ import annotations

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPen

from ..preview.qt_renderer import ImageCache, draw_frame, fit_view

BONE_COLOR = QColor(255, 200, 60)
ROOT_COLOR = QColor(110, 200, 255)


def _apply(m, x: float, y: float) -> tuple[float, float]:
    a, b, c, d, tx, ty = m
    return a * x + c * y + tx, b * x + d * y + ty


def render_pose(doc, animation: str, time: float, size: int, bones: bool, background: str
                ) -> tuple[bytes, int, int]:
    ev = doc.evaluator(animation)
    items = ev.draw_items(time)
    world = ev.bone_world(time)
    lengths = {b["name"]: float(b.get("length", 0) or 0) for b in doc.data["bones"]}
    segments = {name: (_apply(m, 0, 0), _apply(m, lengths.get(name, 0.0), 0)) for name, m in world.items()}
    bounds = QRectF()
    for item in items:
        for x, y in item.points():
            bounds = bounds.united(QRectF(x - 0.5, y - 0.5, 1, 1))
    if bones or bounds.isEmpty():
        for (x0, y0), (x1, y1) in segments.values():
            bounds = bounds.united(QRectF(min(x0, x1) - 4, min(y0, y1) - 4, abs(x1 - x0) + 8, abs(y1 - y0) + 8))
    cache = ImageCache()
    cache.set_images({p: f for p in doc.used_images() if (f := doc.image_file(p)) is not None})
    image = QImage(size, size, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent if background == "transparent" else QColor(background))
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    view = fit_view(bounds, size, size, margin=0.08)
    draw_frame(painter, items, cache, view)
    if bones:
        root = doc.root_name
        font = QFont()
        font.setPixelSize(max(9, size // 48))
        painter.setFont(font)
        for name, (start, end) in segments.items():
            p0, p1 = view.map(QPointF(*start)), view.map(QPointF(*end))
            color = ROOT_COLOR if name == root else BONE_COLOR
            painter.setPen(QPen(color, max(1.5, size / 300)))
            if (p1 - p0).manhattanLength() > 1:
                painter.drawLine(p0, p1)
            painter.setBrush(color)
            r = max(2.0, size / 160)
            painter.drawEllipse(p0, r, r)
            painter.setPen(QColor(255, 255, 255, 220))
            painter.drawText(p0 + QPointF(r + 2, -r - 2), name)
    painter.end()
    data = QByteArray()
    buf = QBuffer(data)
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(buf, "PNG")
    return bytes(data.data()), size, size
