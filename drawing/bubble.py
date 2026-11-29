from __future__ import annotations

from math import cos, hypot, pi, sin, sqrt

from PySide6.QtCore import QPoint, QPointF, QRect, QRectF
from PySide6.QtGui import QColor, QPainterPath, QPolygonF

BUBBLE_NONE = ""
BUBBLE_STYLES = ("rounded", "oval", "cloud")


def bubble_padding(font_size: int) -> float:
    return max(8.0, font_size * 0.45)


def body_rect(style: str, text_box: QRect | QRectF, font_size: int) -> QRectF:
    """The bubble's body around a text box. Ovals and clouds use the ellipse
    that circumscribes the text box (scaled by sqrt(2)) so the corners of the
    text stay inside the curve."""
    box = QRectF(text_box)
    pad = bubble_padding(font_size)
    if style in ("oval", "cloud"):
        width = box.width() * sqrt(2) + pad
        height = box.height() * sqrt(2) + pad
        center = box.center()
        return QRectF(center.x() - width / 2, center.y() - height / 2, width, height)
    return box.adjusted(-pad, -pad, pad, pad)


def default_tail(body: QRectF) -> QPoint:
    """Where a new bubble's tail points before the user moves it: below the
    body, a little left of center, like PowerPoint's default callout."""
    return QPoint(
        round(body.left() + body.width() * 0.3),
        round(body.bottom() + max(36.0, body.height() * 0.6)),
    )


def bubble_path(style: str, body: QRectF, tail: QPointF | QPoint | None) -> QPainterPath:
    """Filled outline of a speech bubble: body plus a tail that ends at
    `tail`. No tail is drawn while `tail` is inside the body."""
    tail_point = QPointF(tail) if tail is not None else None
    if style == "cloud":
        return _cloud_path(body, tail_point)
    path = QPainterPath()
    if style == "oval":
        path.addEllipse(body)
    else:
        radius = min(body.width(), body.height()) * 0.22
        path.addRoundedRect(body, radius, radius)
    if tail_point is None or path.contains(tail_point):
        return path
    center = body.center()
    dx = tail_point.x() - center.x()
    dy = tail_point.y() - center.y()
    length = hypot(dx, dy)
    if length < 1:
        return path
    ux, uy = dx / length, dy / length
    perp_x, perp_y = -uy, ux
    # Like PowerPoint, the tail is a wedge whose wide base sits on the body's
    # rim (pushed a little inside so the two merge without a seam).
    rim = _distance_to_rim(style, body, ux, uy)
    half = max(8.0, min(36.0, min(body.width(), body.height()) * 0.24))
    inset = max(half, min(body.width(), body.height()) * 0.25)
    base_distance = max(0.0, rim - inset)
    base = QPointF(center.x() + ux * base_distance, center.y() + uy * base_distance)
    tail_shape = QPainterPath()
    tail_shape.addPolygon(
        QPolygonF(
            [
                QPointF(base.x() + perp_x * half, base.y() + perp_y * half),
                tail_point,
                QPointF(base.x() - perp_x * half, base.y() - perp_y * half),
            ]
        )
    )
    tail_shape.closeSubpath()
    return path.united(tail_shape).simplified()


def _distance_to_rim(style: str, body: QRectF, ux: float, uy: float) -> float:
    """Distance from the body's center to its edge along unit direction
    (ux, uy)."""
    rx = max(1.0, body.width() / 2)
    ry = max(1.0, body.height() / 2)
    if style == "oval":
        return 1 / sqrt((ux / rx) ** 2 + (uy / ry) ** 2)
    candidates = []
    if abs(ux) > 1e-9:
        candidates.append(rx / abs(ux))
    if abs(uy) > 1e-9:
        candidates.append(ry / abs(uy))
    return min(candidates) if candidates else 0.0


def _cloud_path(body: QRectF, tail: QPointF | None) -> QPainterPath:
    center = body.center()
    rx = body.width() / 2
    ry = body.height() / 2
    bump = max(8.0, min(40.0, min(body.width(), body.height()) * 0.2))
    # Bumps of the same size spaced evenly along the ellipse's rim.
    perimeter = pi * (3 * (rx + ry) - sqrt((3 * rx + ry) * (rx + 3 * ry)))
    count = max(8, int(perimeter / (bump * 1.5)))
    path = QPainterPath()
    path.addEllipse(body)
    for index in range(count):
        angle = 2 * pi * index / count
        circle = QPainterPath()
        circle.addEllipse(QPointF(center.x() + rx * cos(angle), center.y() + ry * sin(angle)), bump, bump)
        path = path.united(circle)
    if tail is not None and not path.contains(tail):
        dx = tail.x() - center.x()
        dy = tail.y() - center.y()
        scale = 1 / max(1e-6, sqrt((dx / max(rx, 1)) ** 2 + (dy / max(ry, 1)) ** 2))
        edge = QPointF(center.x() + dx * scale, center.y() + dy * scale)
        # Thought-bubble tail: three shrinking puffs leading to the point,
        # the last one touching it.
        length = max(1e-6, hypot(tail.x() - edge.x(), tail.y() - edge.y()))
        puff_scale = max(bump, 16.0)
        last_radius = max(4.0, puff_scale * 0.26)
        end = QPointF(
            tail.x() - (tail.x() - edge.x()) / length * last_radius,
            tail.y() - (tail.y() - edge.y()) / length * last_radius,
        )
        for fraction, size in ((0.35, 0.62), (0.68, 0.42), (1.0, 0.26)):
            puff = QPointF(
                edge.x() + (end.x() - edge.x()) * fraction,
                edge.y() + (end.y() - edge.y()) * fraction,
            )
            circle = QPainterPath()
            radius = max(4.0, puff_scale * size)
            circle.addEllipse(puff, radius, radius)
            path = path.united(circle)
    return path.simplified()


def bubble_fill_color(text_color: str) -> QColor:
    """White bubble for dark text, near-black bubble for light text, so the
    text always reads."""
    color = QColor(text_color)
    luminance = 0.2126 * color.redF() + 0.7152 * color.greenF() + 0.0722 * color.blueF()
    return QColor(28, 28, 30, 235) if luminance > 0.6 else QColor(255, 255, 255, 240)


def bubble_border_width(font_size: int) -> int:
    return max(2, font_size // 14)
