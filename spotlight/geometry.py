from __future__ import annotations


def clamp(value: float, minimum: float, maximum: float) -> float:
    return min(max(value, minimum), max(minimum, maximum))


def lens_source_rect(
    cursor_x: float,
    cursor_y: float,
    radius: float,
    scale: float,
) -> tuple[float, float, float, float]:
    """Screen-space square (x, y, width, height) that the round lens magnifies.

    The lens is 2 * radius wide on screen and shows that area divided by the
    zoom scale, centered on the cursor, so the point under the cursor stays
    under the cursor inside the lens.
    """
    scale = max(1.0, float(scale))
    half = radius / scale
    return cursor_x - half, cursor_y - half, half * 2, half * 2


def intersect_rect(
    rect: tuple[float, float, float, float],
    bounds: tuple[float, float, float, float],
) -> tuple[float, float, float, float] | None:
    """Intersection of two (x, y, width, height) rects, or None if empty."""
    left = max(rect[0], bounds[0])
    top = max(rect[1], bounds[1])
    right = min(rect[0] + rect[2], bounds[0] + bounds[2])
    bottom = min(rect[1] + rect[3], bounds[1] + bounds[3])
    if right <= left or bottom <= top:
        return None
    return left, top, right - left, bottom - top


def lens_target_rect(
    source: tuple[float, float, float, float],
    cursor_x: float,
    cursor_y: float,
    scale: float,
) -> tuple[float, float, float, float]:
    """Where a (possibly edge-clipped) source rect lands once magnified around
    the cursor. Points keep their offset from the cursor, multiplied by scale."""
    scale = max(1.0, float(scale))
    return (
        cursor_x + (source[0] - cursor_x) * scale,
        cursor_y + (source[1] - cursor_y) * scale,
        source[2] * scale,
        source[3] * scale,
    )
