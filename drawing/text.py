from __future__ import annotations

from PySide6.QtCore import QPoint, QRect, Qt
from PySide6.QtGui import QFont, QFontMetrics

from drawing.shapes import Shape, ShapeType

TEXT_TOOL = "text"
TEXT_FONT_FAMILIES = ["Malgun Gothic", "Segoe UI", "Apple SD Gothic Neo", "Noto Sans CJK KR", "Sans Serif"]
MIN_FONT_PX = 12
MAX_FONT_PX = 160
TEXT_FLAGS = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop | Qt.TextFlag.TextExpandTabs


def font_size_for_width(width: int) -> int:
    """Text size follows the toolbar's stroke width so the same width presets
    (2 / 4 / 8 / 14) give small / medium / large / huge text."""
    return max(MIN_FONT_PX, min(MAX_FONT_PX, 14 + max(1, int(width)) * 3))


def text_font(pixel_size: int) -> QFont:
    font = QFont()
    font.setFamilies(TEXT_FONT_FAMILIES)
    # Only a sanity clamp: magnified views (F, pinned zoom) legitimately
    # show text far above MAX_FONT_PX, which bounds the stored text size.
    font.setPixelSize(max(4, min(2000, int(round(pixel_size)))))
    font.setBold(True)
    return font


def text_rect(text: str, top_left: QPoint, pixel_size: int) -> QRect:
    metrics = QFontMetrics(text_font(pixel_size))
    size = metrics.boundingRect(QRect(0, 0, 100000, 100000), int(TEXT_FLAGS), text).size()
    return QRect(top_left, size)


def text_shape(
    text: str,
    top_left: QPoint,
    color: str,
    opacity: int,
    pixel_size: int,
    bubble: str = "",
    tail: QPoint | None = None,
) -> Shape:
    """A committed text annotation. points[0] is the text's top-left corner
    and points[1] its bottom-right, so bounds, hit-testing and the erasers
    work on it like on any other two-point shape. A speech bubble adds its
    tail point as points[2]."""
    rect = text_rect(text, top_left, pixel_size)
    points = [rect.topLeft(), rect.bottomRight()]
    if bubble:
        if tail is None:
            from drawing.bubble import body_rect, default_tail

            tail = default_tail(body_rect(bubble, QRect(points[0], points[1]), pixel_size))
        points.append(QPoint(tail))
    return Shape(
        shape_type=ShapeType.TEXT,
        points=points,
        stroke_color=color,
        stroke_width=1,
        stroke_opacity=opacity,
        text=text,
        font_size=int(pixel_size),
        bubble=bubble,
    )


def text_box_of(shape: Shape) -> QRect:
    return QRect(shape.points[0], shape.points[1])


def text_hit_rect(shape: Shape) -> QRect:
    """Area that reopens a text for editing when clicked: the text itself,
    or the whole bubble body for speech bubbles."""
    box = text_box_of(shape)
    if not shape.bubble:
        return box
    from drawing.bubble import body_rect

    return body_rect(shape.bubble, box, shape.font_size).toAlignedRect()
