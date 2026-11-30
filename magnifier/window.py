from __future__ import annotations

from dataclasses import replace

from PySide6.QtCore import QDateTime, QEasingCurve, QPoint, QPointF, QRect, QRectF, QTimer, Qt
from PySide6.QtGui import (
    QColor,
    QCursor,
    QGuiApplication,
    QImage,
    QKeySequence,
    QPainter,
    QPainterPathStroker,
    QPen,
    QPolygonF,
    QShortcut,
)
from PySide6.QtWidgets import QWidget

from config.settings import DrawingSettings, EraserSettings, MagnifierSettings
from core.event_bus import Event, EventBus, Subscription
from core.service import Service
from drawing.document import DrawingDocument
from drawing.events import PointerEvent
from drawing.geometry import curve_path
from drawing.renderer import ShapeRenderer
from drawing.shapes import Shape, ShapeType
from drawing.tools import DrawingTool, create_tool
from drawing.text import TEXT_TOOL
from live_zoom.transform import dead_zone_anchor
from ui.text_input import TextEditor, TextHost


class _MagnifierTextHost(TextHost):
    """Text tool inside the magnifier: shapes are in global screen
    coordinates like the overlay's, shown magnified."""

    def __init__(self, window: "FullscreenMagnifierWindow") -> None:
        self.window = window

    def to_screen(self, point: QPoint) -> QPoint:
        return self.window.mapToGlobal(self.window._screen_to_window_point(point).toPoint())

    def to_document(self, point: QPoint) -> QPoint:
        return self.window._window_to_screen_point(QPointF(self.window.mapFromGlobal(point)))

    def zoom(self) -> float:
        return self.window._view_zoom()

    def add_text(self, shape: Shape) -> None:
        self.window._document.add_shape(shape)
        self.window.update()

    def replace_text(self, old: Shape, new: Shape | None) -> None:
        self.window._document.replace_shape(old, new)
        self.window.update()

    def refresh(self, dirty: QRect) -> None:
        self.window.update()

    def set_preview(self, preview: Shape | None, dirty: QRect) -> None:
        self.window._text_preview = preview
        self.window.update()

    def editing_changed(self, active: bool) -> None:
        # Esc belongs to the text box while it is open; afterwards it closes
        # the magnifier again, and the keyboard goes back to the magnifier.
        self.window._escape_shortcut.setEnabled(not active)
        if not active and self.window.isVisible():
            self.window.activateWindow()
            self.window.setFocus(Qt.FocusReason.OtherFocusReason)


class FullscreenMagnifierWindow(QWidget):
    """Zoomed view of a screenshot of the monitor under the cursor.

    Like live zoom, panning uses a dead zone (see
    live_zoom.transform.dead_zone_anchor): while the cursor's magnified
    position stays inside a box centered on the monitor the view holds still,
    and it only pans once the cursor pushes past the box edge. Because the
    real cursor sits at its unmagnified position, the system cursor is hidden
    and a pointer is painted where that position lands in the zoomed view.
    """

    ANIMATION_MS = 260
    FRAME_MS = 16
    MIN_SCALE = 1.0
    MAX_SCALE = 5.0
    WHEEL_SCALE_STEP = 0.2
    # Classic arrow pointer outline, tip at (0, 0), in logical pixels.
    POINTER_SHAPE = (
        QPointF(0, 0),
        QPointF(0, 17),
        QPointF(4.5, 13),
        QPointF(7.5, 19.5),
        QPointF(10, 18.5),
        QPointF(7, 12),
        QPointF(12.5, 12),
    )

    def __init__(
        self,
        settings: MagnifierSettings,
        drawing_settings: DrawingSettings,
        eraser_settings: EraserSettings,
        bus: EventBus,
    ) -> None:
        super().__init__()
        self.settings = settings
        self.drawing_settings = drawing_settings
        self.eraser_settings = eraser_settings
        self.bus = bus
        self._screen_image = QImage()
        self._screen_rect = QRect()
        self._anchor = QPoint()
        self._cursor = QPoint()
        self._progress = 0.0
        self._active_scale = self.MIN_SCALE
        self._closing = False
        self._drawing_active = False
        self._drawing = False
        self._erasing = False
        self._drawing_cursor = QPointF()
        self._anchor_before_drawing = QPoint()
        self._ignore_follow_until_cursor_moves: QPoint | None = None
        self._elapsed_ms = 0
        self._document = DrawingDocument()
        self._tool: DrawingTool = create_tool(self._effective_drawing_settings())
        self._renderer = ShapeRenderer()
        self._timer = QTimer(self)
        self._timer.setInterval(self.FRAME_MS)
        self._timer.timeout.connect(self._tick)
        self._follow_timer = QTimer(self)
        self._follow_timer.setInterval(16)
        self._follow_timer.timeout.connect(self._follow_cursor)
        self._escape_shortcut = QShortcut(QKeySequence(Qt.Key.Key_Escape), self)
        self._escape_shortcut.setContext(Qt.ShortcutContext.ApplicationShortcut)
        self._escape_shortcut.activated.connect(self.close_with_animation)
        self._text_preview: Shape | None = None
        self._text_editor = TextEditor(_MagnifierTextHost(self))
        self._setup_window()

    def open_at_cursor(self) -> None:
        cursor = QCursor.pos()
        screen = QGuiApplication.screenAt(cursor) or QGuiApplication.primaryScreen()
        if screen is None:
            return
        self._screen_rect = screen.geometry()
        self._apply_cursor()
        self._screen_image = self._grab_screen_image()
        if self._screen_image.isNull():
            return
        self._closing = False
        self._drawing = False
        self._tool.cancel()
        self._document.reset()
        self._elapsed_ms = 0
        self._progress = 0.0
        self._active_scale = self._clamp_scale(self.settings.scale)
        self._center_on(cursor)
        self.setGeometry(self._screen_rect)
        self.show()
        self.raise_()
        self.activateWindow()
        self.setFocus(Qt.FocusReason.ActiveWindowFocusReason)
        self._timer.start()
        self._follow_timer.start()

    def close_with_animation(self) -> None:
        if self._closing:
            return
        self._closing = True
        self._elapsed_ms = 0
        self._timer.start()

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        if self._screen_image.isNull():
            painter.fillRect(self.rect(), QColor("black"))
            return
        source = self._source_rect()
        painter.drawImage(QRectF(self.rect()), self._screen_image, source)
        for shape in self._document.shapes():
            self._paint_magnified_shape(painter, shape, source)
        preview = self._tool.preview()
        if preview:
            self._paint_magnified_shape(painter, preview, source)
        if self._text_preview is not None:
            self._paint_magnified_shape(painter, self._text_preview, source)
        if self._drawing_active:
            self._paint_drawing_cursor(painter)
        else:
            self._paint_pointer(painter, source)

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_Escape:
            self.close_with_animation()
            event.accept()
            return
        super().keyPressEvent(event)

    def mousePressEvent(self, event) -> None:
        if self._drawing_active and event.button() == Qt.MouseButton.LeftButton:
            if self.drawing_settings.default_tool == TEXT_TOOL:
                point = self._window_to_screen_point(event.position())
                self._text_editor.request(point, self._document.text_shape_at(point))
                event.accept()
                return
            if self.drawing_settings.default_tool == "eraser" and self.eraser_settings.mode != "pixel":
                self._erasing = True
                self._erase_at(event.position())
                self._raise_drawing_toolbar()
                event.accept()
                return
            self._drawing = True
            self._drawing_cursor = event.position()
            self._tool.pointer_down(self._pointer_event(event.position(), event))
            self._raise_drawing_toolbar()
            self.update()
            event.accept()
            return
        event.accept()

    def mouseMoveEvent(self, event) -> None:
        if self._erasing:
            self._erase_at(event.position())
            self._raise_drawing_toolbar()
            event.accept()
            return
        if self._drawing:
            self._drawing_cursor = event.position()
            self._tool.pointer_move(self._pointer_event(event.position(), event))
            self._raise_drawing_toolbar()
            self.update()
            event.accept()
            return
        if self._drawing_active:
            self._drawing_cursor = event.position()
            self._raise_drawing_toolbar()
            self.update()
            event.accept()
            return
        self._pan_to_cursor(event.globalPosition().toPoint())
        event.accept()

    def mouseReleaseEvent(self, event) -> None:
        if self._erasing and event.button() == Qt.MouseButton.LeftButton:
            self._erasing = False
            self._raise_drawing_toolbar()
            event.accept()
            return
        if self._drawing and event.button() == Qt.MouseButton.LeftButton:
            shape = self._tool.pointer_up(self._pointer_event(event.position(), event))
            self._drawing = False
            if shape is not None:
                self._document.add_shape(shape)
            self._raise_drawing_toolbar()
            self.update()
            event.accept()
            return
        event.accept()

    def _erase_at(self, window_point: QPointF) -> None:
        dirty = self._document.erase_at(self._window_to_screen_point(window_point))
        if not dirty.isNull():
            self.update()

    def wheelEvent(self, event) -> None:
        if self._closing:
            event.accept()
            return
        # Zooming would leave an open text box at the old magnification.
        self._text_editor.commit()
        steps = event.angleDelta().y() / 120
        if steps:
            self._active_scale = self._clamp_scale(self._active_scale + steps * self.WHEEL_SCALE_STEP)
            self._progress = 1.0
        self._center_on(event.globalPosition().toPoint())
        event.accept()

    def closeEvent(self, event) -> None:
        self._timer.stop()
        self._follow_timer.stop()
        self._finish_drawings()
        super().closeEvent(event)

    def _setup_window(self) -> None:
        self.setWindowFlag(Qt.WindowType.FramelessWindowHint, True)
        self.setWindowFlag(Qt.WindowType.Tool, True)
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._apply_cursor()

    def _tick(self) -> None:
        self._elapsed_ms += self.FRAME_MS
        ratio = min(1.0, self._elapsed_ms / self.ANIMATION_MS)
        eased = QEasingCurve(QEasingCurve.Type.InOutCubic).valueForProgress(ratio)
        self._progress = 1.0 - eased if self._closing else eased
        self.update()
        if ratio >= 1.0:
            self._timer.stop()
            if self._closing:
                self._finish_drawings()
                self.hide()
                self._screen_image = QImage()
                self._follow_timer.stop()

    def _follow_cursor(self) -> None:
        if not self.isVisible() or self._screen_image.isNull() or self._drawing_active:
            return
        cursor = QCursor.pos()
        if self._ignore_follow_until_cursor_moves is not None:
            if cursor == self._ignore_follow_until_cursor_moves:
                return
            self._ignore_follow_until_cursor_moves = None
        self._pan_to_cursor(cursor)

    def _center_on(self, cursor: QPoint) -> None:
        """Recenter the view on the cursor (opening, wheel zoom)."""
        if not self._screen_rect.contains(cursor):
            return
        self._cursor = cursor - self._screen_rect.topLeft()
        self._anchor = self._clamped_anchor(QPointF(self._cursor))
        self.update()

    def _pan_to_cursor(self, cursor: QPoint) -> None:
        """Dead-zone-aware counterpart of _center_on for plain cursor
        movement: the view only pans once the cursor's magnified position
        pushes past the dead zone, but the painted pointer always moves."""
        if not self._screen_rect.contains(cursor):
            return
        local = cursor - self._screen_rect.topLeft()
        if local == self._cursor:
            return
        self._cursor = local
        anchor_x, anchor_y = dead_zone_anchor(
            self._anchor.x(),
            self._anchor.y(),
            local.x(),
            local.y(),
            (0, 0, self._screen_rect.width(), self._screen_rect.height()),
            self._clamp_scale(self._active_scale),
            self.settings.dead_zone_scale,
        )
        self._anchor = self._clamped_anchor(QPointF(anchor_x, anchor_y))
        self.update()

    def _clamped_anchor(self, anchor: QPointF) -> QPoint:
        # Keep the anchor where _source_rect would not need to clamp it, so the
        # dead zone measures against the cursor's real on-screen position even
        # near the monitor edges.
        scale = self._clamp_scale(self._active_scale)
        width = self._screen_rect.width()
        height = self._screen_rect.height()
        half_w = width / (2 * scale)
        half_h = height / (2 * scale)
        return QPoint(
            round(self._clamp(anchor.x(), half_w, width - half_w)),
            round(self._clamp(anchor.y(), half_h, height - half_h)),
        )

    def set_drawing_active(self, active: bool) -> None:
        self._drawing_active = active
        if active:
            self._anchor_before_drawing = QPoint(self._anchor)
            cursor = QCursor.pos() - self._screen_rect.topLeft()
            self._drawing_cursor = QPointF(cursor)
            self._raise_drawing_toolbar()
        if not active:
            self._text_editor.commit()
            self._drawing = False
            self._erasing = False
            self._tool.cancel()
            self._anchor = QPoint(self._anchor_before_drawing)
            self._ignore_follow_until_cursor_moves = QCursor.pos()
        self._apply_cursor()
        self.update()

    def toggle_drawing_active(self) -> bool:
        self.set_drawing_active(not self._drawing_active)
        return self._drawing_active

    def is_drawing_active(self) -> bool:
        return self._drawing_active

    def set_drawing_settings(self, settings: DrawingSettings) -> None:
        if settings.default_tool != TEXT_TOOL:
            self._text_editor.commit()
        self.drawing_settings = settings
        if not self._drawing:
            self._tool = create_tool(self._effective_drawing_settings())

    def set_eraser_settings(self, eraser_settings: EraserSettings) -> None:
        self.eraser_settings = eraser_settings
        if not self._drawing:
            self._tool = create_tool(self._effective_drawing_settings())

    def _effective_drawing_settings(self) -> DrawingSettings:
        if self.drawing_settings.default_tool == "eraser" and self.eraser_settings.mode == "pixel":
            return replace(self.drawing_settings, width=max(1, self.eraser_settings.size))
        return self.drawing_settings

    def _grab_screen_image(self) -> QImage:
        screen = QGuiApplication.screenAt(self._screen_rect.center()) or QGuiApplication.primaryScreen()
        if screen is None:
            return QImage()
        return screen.grabWindow(0).toImage()

    def _pointer_event(self, point: QPointF, event) -> PointerEvent:
        modifiers = event.modifiers()
        return PointerEvent(
            position=self._window_to_screen_point(point),
            timestamp_ms=QDateTime.currentMSecsSinceEpoch(),
            shift=bool(modifiers & Qt.KeyboardModifier.ShiftModifier),
            alt=bool(modifiers & Qt.KeyboardModifier.AltModifier),
        )

    def _window_to_screen_point(self, point: QPointF) -> QPoint:
        source = self._source_rect()
        if source.isNull() or self._screen_image.isNull():
            return QPoint(round(point.x()), round(point.y())) + self._screen_rect.topLeft()
        image_x = source.left() + point.x() * source.width() / max(1, self.width())
        image_y = source.top() + point.y() * source.height() / max(1, self.height())
        screen_x = self._screen_rect.left() + image_x * self._screen_rect.width() / max(1, self._screen_image.width())
        screen_y = self._screen_rect.top() + image_y * self._screen_rect.height() / max(1, self._screen_image.height())
        return QPoint(round(screen_x), round(screen_y))

    def _screen_to_window_point(self, point: QPoint) -> QPointF:
        """Inverse of _window_to_screen_point."""
        source = self._source_rect()
        if source.isNull() or self._screen_image.isNull():
            return QPointF(point - self._screen_rect.topLeft())
        image_x = (point.x() - self._screen_rect.left()) * self._screen_image.width() / max(1, self._screen_rect.width())
        image_y = (point.y() - self._screen_rect.top()) * self._screen_image.height() / max(1, self._screen_rect.height())
        return QPointF(
            (image_x - source.left()) * self.width() / max(1.0, source.width()),
            (image_y - source.top()) * self.height() / max(1.0, source.height()),
        )

    def _view_zoom(self) -> float:
        """Window pixels per screen pixel at the current magnification."""
        source = self._source_rect()
        if source.isNull() or self._screen_image.isNull():
            return 1.0
        ratio = self._screen_image.width() / max(1, self._screen_rect.width())
        return self.width() / max(1.0, source.width()) * ratio

    def _paint_magnified_shape(self, painter: QPainter, shape: Shape, source: QRectF) -> None:
        transformed = self._shape_to_window(shape, source)
        if transformed is None:
            return
        if transformed.shape_type == ShapeType.ERASER:
            self._paint_magnified_eraser(painter, transformed, source)
            return
        self._renderer.paint_shape(painter, transformed)

    def _paint_magnified_eraser(self, painter: QPainter, transformed: Shape, source: QRectF) -> None:
        # The magnifier window is opaque and paints a static screenshot, not
        # the live desktop, so QPainter.CompositionMode_Clear (used for the
        # eraser elsewhere) has nothing meaningful to reveal and just paints
        # black. Instead, re-blit the screenshot clipped to the erased
        # stroke area so erasing reveals the magnified image underneath.
        if len(transformed.points) < 2:
            return
        stroker = QPainterPathStroker()
        stroker.setWidth(max(1, transformed.stroke_width))
        stroker.setCapStyle(Qt.PenCapStyle.RoundCap)
        stroker.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        painter.save()
        painter.setClipPath(stroker.createStroke(curve_path(transformed.points)))
        painter.drawImage(QRectF(self.rect()), self._screen_image, source)
        painter.restore()

    def _paint_drawing_cursor(self, painter: QPainter) -> None:
        painter.save()
        color = QColor(self.drawing_settings.color)
        color.setAlpha(230)
        outer = QColor("#ffffff")
        outer.setAlpha(230)
        point = self._drawing_cursor
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(outer)
        painter.drawEllipse(point, 6, 6)
        painter.setBrush(color)
        painter.drawEllipse(point, 3, 3)
        painter.restore()

    def _paint_pointer(self, painter: QPainter, source: QRectF) -> None:
        if source.isNull() or self._screen_rect.isNull():
            return
        ratio_x = self._screen_image.width() / max(1, self._screen_rect.width())
        ratio_y = self._screen_image.height() / max(1, self._screen_rect.height())
        tip = QPointF(
            (self._cursor.x() * ratio_x - source.left()) * self.width() / max(1.0, source.width()),
            (self._cursor.y() * ratio_y - source.top()) * self.height() / max(1.0, source.height()),
        )
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(QPen(QColor("black"), 1.2))
        painter.setBrush(QColor("white"))
        painter.drawPolygon(QPolygonF([tip + point for point in self.POINTER_SHAPE]))
        painter.restore()

    def _apply_cursor(self) -> None:
        if self._drawing_active:
            self.setCursor(Qt.CursorShape.CrossCursor)
        else:
            self.setCursor(Qt.CursorShape.BlankCursor)

    def _raise_drawing_toolbar(self) -> None:
        if self._text_editor.is_editing():
            # Raising the toolbar activates it, which would take the
            # keyboard away from the text box being typed in.
            return
        self.bus.publish("drawing.toolbar.raise")

    def _shape_to_window(self, shape: Shape, source: QRectF) -> Shape | None:
        if self._screen_image.isNull() or source.isNull():
            return None
        ratio_x = self._screen_image.width() / max(1, self._screen_rect.width())
        ratio_y = self._screen_image.height() / max(1, self._screen_rect.height())
        scale_x = self.width() / max(1.0, source.width())
        scale_y = self.height() / max(1.0, source.height())
        points = []
        for point in shape.points:
            image_x = (point.x() - self._screen_rect.left()) * ratio_x
            image_y = (point.y() - self._screen_rect.top()) * ratio_y
            points.append(QPoint(round((image_x - source.left()) * scale_x), round((image_y - source.top()) * scale_y)))
        scale = max(0.2, (ratio_x * scale_x + ratio_y * scale_y) / 2)
        if shape.shape_type == ShapeType.TEXT:
            return replace(shape, points=points, font_size=max(1, round(shape.font_size * scale)))
        return replace(shape, points=points, stroke_width=max(1, round(shape.stroke_width * scale)))

    def _finish_drawings(self) -> None:
        self._text_editor.commit()
        self._text_preview = None
        was_drawing_active = self._drawing_active
        self._commit_preview_shape()
        if self.settings.keep_drawings_on_close:
            for shape in self._document.shapes():
                self.bus.publish("drawing.shape.commit", shape=shape)
            self.bus.publish("overlay.repaint")
        self._document.reset()
        self._tool.cancel()
        self._drawing = False
        self._erasing = False
        self._drawing_active = False
        if was_drawing_active:
            self.bus.publish("drawing.mode.changed", pass_through=True, scope="magnifier")

    def _commit_preview_shape(self) -> None:
        preview = self._tool.preview()
        if preview is None:
            return
        self._document.add_shape(preview)
        self._tool.cancel()

    def _source_rect(self) -> QRectF:
        target_scale = self._clamp_scale(self._active_scale)
        zoom = 1.0 + (target_scale - 1.0) * self._progress
        image_width = self._screen_image.width()
        image_height = self._screen_image.height()
        if image_width <= 0 or image_height <= 0:
            return QRectF()

        ratio_x = image_width / max(1, self._screen_rect.width())
        ratio_y = image_height / max(1, self._screen_rect.height())
        anchor_x = self._anchor.x() * ratio_x
        anchor_y = self._anchor.y() * ratio_y
        source_width = image_width / zoom
        source_height = image_height / zoom
        left = self._clamp(anchor_x - source_width / 2, 0, image_width - source_width)
        top = self._clamp(anchor_y - source_height / 2, 0, image_height - source_height)
        return QRectF(left, top, source_width, source_height)

    @staticmethod
    def _clamp(value: float, minimum: float, maximum: float) -> float:
        return min(max(value, minimum), max(minimum, maximum))

    @classmethod
    def _clamp_scale(cls, value: float) -> float:
        return cls._clamp(float(value), cls.MIN_SCALE, cls.MAX_SCALE)


class MagnifierWindow(Service):
    def __init__(
        self,
        settings: MagnifierSettings,
        drawing_settings: DrawingSettings,
        eraser_settings: EraserSettings,
        bus: EventBus,
    ) -> None:
        self.settings = settings
        self.bus = bus
        self._drawing_settings = drawing_settings
        self._eraser_settings = eraser_settings
        self._window: FullscreenMagnifierWindow | None = None
        self._subscriptions: list[Subscription] = []

    def start(self) -> None:
        if self._subscriptions:
            return
        if self._window is None:
            self._window = FullscreenMagnifierWindow(self.settings, self._drawing_settings, self._eraser_settings, self.bus)
        self._subscriptions = [
            self.bus.subscribe("magnifier.fullscreen.toggle", self._toggle),
            self.bus.subscribe("magnifier.close", self._close),
            self.bus.subscribe("magnifier.drawing.toggle", self._toggle_drawing),
            self.bus.subscribe("drawing.mode.changed", self._drawing_mode_changed),
            self.bus.subscribe("drawing.tool.changed", self._drawing_tool_changed),
            self.bus.subscribe("drawing.style.change", self._drawing_style_changed),
            self.bus.subscribe("drawing.eraser_mode.change", self._eraser_mode_changed),
            self.bus.subscribe("settings.saved", self._settings_saved),
            self.bus.subscribe("app.pause.changed", self._pause_changed),
        ]

    def stop(self) -> None:
        for subscription in self._subscriptions:
            self.bus.unsubscribe(subscription)
        self._subscriptions.clear()
        if self._window is not None:
            self._window.close()

    def is_visible(self) -> bool:
        return self._window is not None and self._window.isVisible()

    def _toggle(self, _event: Event) -> None:
        if not self.settings.enabled:
            return
        if self._window is None:
            return
        if self._window.isVisible():
            self._window.close_with_animation()
            return
        self._window.open_at_cursor()

    def _close(self, _event: Event) -> None:
        if self._window is not None and self._window.isVisible():
            self._window.close_with_animation()

    def _toggle_drawing(self, _event: Event) -> None:
        if self._window is None or not self._window.isVisible():
            return
        active = self._window.toggle_drawing_active()
        self.bus.publish("drawing.mode.changed", pass_through=not active, scope="magnifier")

    def _settings_saved(self, event: Event) -> None:
        settings = event.payload.get("settings")
        if settings is not None:
            self.settings = settings.magnifier
            self._drawing_settings = settings.drawing
            self._eraser_settings = settings.eraser
            if self._window is not None:
                self._window.settings = self.settings
                self._window.set_drawing_settings(settings.drawing)
                self._window.set_eraser_settings(settings.eraser)
            if not self.settings.enabled and self._window is not None and self._window.isVisible():
                self._window.close_with_animation()

    def _pause_changed(self, event: Event) -> None:
        if self._window is not None and bool(event.payload.get("paused", False)) and self._window.isVisible():
            self._window.close_with_animation()

    def _drawing_mode_changed(self, event: Event) -> None:
        if self._window is not None:
            self._window.set_drawing_active(not bool(event.payload.get("pass_through", True)))

    def _drawing_tool_changed(self, event: Event) -> None:
        if self._window is None or self._drawing_settings is None:
            return
        tool = event.payload.get("tool")
        if isinstance(tool, str):
            self._drawing_settings = replace(self._drawing_settings, default_tool=tool)
            self._window.set_drawing_settings(self._drawing_settings)

    def _drawing_style_changed(self, event: Event) -> None:
        if self._window is None or self._drawing_settings is None:
            return
        color = event.payload.get("color", self._drawing_settings.color)
        width = event.payload.get("width", self._drawing_settings.width)
        line_style = event.payload.get("line_style", self._drawing_settings.line_style)
        if isinstance(color, str) and isinstance(width, int) and isinstance(line_style, str):
            self._drawing_settings = replace(self._drawing_settings, color=color, width=width, line_style=line_style)
            self._window.set_drawing_settings(self._drawing_settings)

    def _eraser_mode_changed(self, event: Event) -> None:
        mode = event.payload.get("mode")
        if mode not in {"object", "pixel"} or self._window is None:
            return
        self._eraser_settings = replace(self._eraser_settings, mode=mode)
        self._window.set_eraser_settings(self._eraser_settings)
