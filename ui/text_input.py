from __future__ import annotations

from PySide6.QtCore import QPoint, QRect, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QFrame, QPlainTextEdit, QVBoxLayout, QWidget

from core.event_bus import Event, EventBus, Subscription
from core.service import Service
from drawing.text import TEXT_TOOL, font_size_for_width, text_font, text_rect, text_shape


class _TextEdit(QPlainTextEdit):
    commit_requested = Signal()
    cancel_requested = Signal()
    focus_lost = Signal()

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_Escape:
            self.cancel_requested.emit()
            event.accept()
            return
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and not (
            event.modifiers() & Qt.KeyboardModifier.ShiftModifier
        ):
            self.commit_requested.emit()
            event.accept()
            return
        super().keyPressEvent(event)

    def focusOutEvent(self, event) -> None:
        super().focusOutEvent(event)
        self.focus_lost.emit()


class TextInputBox(QWidget):
    """Frameless, always-on-top text box placed where the user clicked.

    It is a real focused Qt text widget (not keys read from a hook) so the
    system IME works, which is what makes Korean / Japanese / Chinese input
    possible. The text sits PADDING pixels inside the window, so the window's
    top-left plus PADDING is exactly where the committed text is drawn.
    """

    PADDING = 6
    MIN_WIDTH_CHARS = 4

    committed = Signal(str)
    cancelled = Signal()
    geometry_changed = Signal()

    def __init__(self) -> None:
        super().__init__()
        self._color = "#ff3b30"
        self._font_size = font_size_for_width(4)
        self._anchor = QPoint()
        self._finishing = False
        self.setWindowFlag(Qt.WindowType.FramelessWindowHint, True)
        self.setWindowFlag(Qt.WindowType.Tool, True)
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_InputMethodEnabled, True)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(self.PADDING, self.PADDING, self.PADDING, self.PADDING)
        self.editor = _TextEdit(self)
        self.editor.setFrameShape(QFrame.Shape.NoFrame)
        self.editor.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.editor.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.editor.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.editor.document().setDocumentMargin(0)
        self.editor.setAttribute(Qt.WidgetAttribute.WA_InputMethodEnabled, True)
        layout.addWidget(self.editor)
        self.editor.textChanged.connect(self._fit_to_text)
        self.editor.commit_requested.connect(self.commit)
        self.editor.cancel_requested.connect(self.cancel)
        self.editor.focus_lost.connect(self._focus_lost)
        self._apply_style()

    # -- public API ----------------------------------------------------------

    def open_at(self, text_top_left: QPoint, color: str, font_size: int) -> None:
        self._finishing = False
        self._anchor = QPoint(text_top_left)
        self._color = color
        self._font_size = font_size
        self.editor.blockSignals(True)
        self.editor.clear()
        self.editor.blockSignals(False)
        self._apply_style()
        self._fit_to_text()
        self.show()
        self.raise_()
        self.activateWindow()
        self.editor.setFocus(Qt.FocusReason.ActiveWindowFocusReason)
        QTimer.singleShot(0, self._grab_focus)

    def set_style(self, color: str, font_size: int) -> None:
        self._color = color
        self._font_size = font_size
        self._apply_style()
        self._fit_to_text()

    def text_top_left(self) -> QPoint:
        return QPoint(self._anchor)

    def color(self) -> str:
        return self._color

    def font_size(self) -> int:
        return self._font_size

    def text(self) -> str:
        return self.editor.toPlainText()

    def commit(self) -> None:
        if self._finishing or not self.isVisible():
            return
        self._finishing = True
        text = self.text()
        self.hide()
        self.committed.emit(text)

    def cancel(self) -> None:
        if self._finishing or not self.isVisible():
            return
        self._finishing = True
        self.hide()
        self.cancelled.emit()

    # -- internals -------------------------------------------------------------

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        # A faint backdrop keeps the caret findable on any background; the
        # dashed frame shows the box is still being edited.
        painter.setBrush(QColor(255, 255, 255, 40))
        pen = QPen(QColor(self._color), 1.5, Qt.PenStyle.DashLine)
        painter.setPen(pen)
        painter.drawRoundedRect(self.rect().adjusted(1, 1, -1, -1), 4, 4)

    def _apply_style(self) -> None:
        font = text_font(self._font_size)
        self.editor.setFont(font)
        self.editor.document().setDefaultFont(font)
        self.editor.setStyleSheet(
            "QPlainTextEdit { background: transparent; border: none; "
            f"color: {QColor(self._color).name()}; selection-background-color: rgba(10, 132, 255, 120); }}"
        )
        self.update()

    def _fit_to_text(self) -> None:
        text = self.editor.toPlainText() or "M" * self.MIN_WIDTH_CHARS
        if text.endswith("\n"):
            text += "M"
        size = text_rect(text, QPoint(), self._font_size).size()
        width = max(size.width(), text_rect("M" * self.MIN_WIDTH_CHARS, QPoint(), self._font_size).width())
        # A little slack on the right so the caret never scrolls the text.
        inner = QSize(width + self._font_size, size.height() + 2)
        self.editor.setFixedSize(inner)
        self.setFixedSize(inner.width() + self.PADDING * 2, inner.height() + self.PADDING * 2)
        self.move(self._anchor - QPoint(self.PADDING, self.PADDING))
        self.geometry_changed.emit()

    def _grab_focus(self) -> None:
        if not self.isVisible():
            return
        try:
            from utils.winapi import force_foreground

            force_foreground(int(self.winId()))
        except (AttributeError, OSError, ImportError):
            pass
        self.activateWindow()
        self.editor.setFocus(Qt.FocusReason.ActiveWindowFocusReason)

    def _focus_lost(self) -> None:
        # Switching to another app (Alt+Tab, taskbar) keeps what was typed.
        # Deferred so a focus bounce while the box is opening is ignored.
        QTimer.singleShot(150, self._commit_if_unfocused)

    def _commit_if_unfocused(self) -> None:
        if self.isVisible() and not self.isActiveWindow() and self.text():
            self.commit()


class TextInputService(Service):
    """Text tool for the full-screen drawing overlay.

    drawing.controller publishes drawing.text.request when the text tool is
    clicked; this opens a TextInputBox there. Enter commits (Shift+Enter adds
    a line), Esc cancels, clicking somewhere else commits (the next click
    starts a new box), and leaving the text tool or drawing mode commits. A committed text
    goes into the shared drawing document as a TEXT shape, so undo, redo,
    clear and both erasers treat it like any other drawing.
    """

    EXCLUSION_SOURCE = "drawing_text"

    def __init__(self, bus: EventBus) -> None:
        self.bus = bus
        self._box: TextInputBox | None = None
        self._coordinates = self._create_coordinate_mapper()
        self._opacity = 255
        self._subscriptions: list[Subscription] = []

    def start(self) -> None:
        if self._subscriptions:
            return
        if self._box is None:
            self._box = TextInputBox()
            self._box.committed.connect(self._committed)
            self._box.cancelled.connect(self._closed)
            self._box.geometry_changed.connect(self._publish_exclusion)
        self._subscriptions = [
            self.bus.subscribe("drawing.text.request", self._request),
            self.bus.subscribe("drawing.tool.changed", self._tool_changed),
            self.bus.subscribe("drawing.style.change", self._style_changed),
            self.bus.subscribe("drawing.mode.changed", self._mode_changed),
            self.bus.subscribe("app.pause.changed", self._pause_changed),
        ]

    def stop(self) -> None:
        for subscription in self._subscriptions:
            self.bus.unsubscribe(subscription)
        self._subscriptions.clear()
        self._commit()
        if self._box is not None:
            self._box.close()

    def is_editing(self) -> bool:
        return self._box is not None and self._box.isVisible()

    def _request(self, event: Event) -> None:
        if self._box is None:
            return
        position = event.payload.get("position")
        if not isinstance(position, QPoint):
            return
        if self.is_editing():
            # A click outside the open box finishes it; the next click
            # starts a new one.
            self._commit()
            return
        color = str(event.payload.get("color", "#ff3b30"))
        font_size = int(event.payload.get("font_size", font_size_for_width(4)))
        self._opacity = int(event.payload.get("opacity", 255))
        # Clicking puts the middle of the first line on the pointer, which is
        # where people expect the caret to appear.
        line_height = text_rect("M", QPoint(), font_size).height()
        top_left = QPoint(position.x(), position.y() - line_height // 2)
        self._box.open_at(top_left, color, font_size)
        self.bus.publish("drawing.text.editing", active=True)
        self._publish_exclusion()

    def _tool_changed(self, event: Event) -> None:
        if event.payload.get("tool") != TEXT_TOOL:
            self._commit()

    def _style_changed(self, event: Event) -> None:
        if not self.is_editing() or self._box is None:
            return
        color = event.payload.get("color", self._box.color())
        width = event.payload.get("width")
        font_size = font_size_for_width(width) if isinstance(width, int) else self._box.font_size()
        if isinstance(color, str):
            self._box.set_style(color, font_size)

    def _mode_changed(self, event: Event) -> None:
        if bool(event.payload.get("pass_through", True)):
            self._commit()

    def _pause_changed(self, event: Event) -> None:
        if bool(event.payload.get("paused", False)):
            self._commit()

    def _commit(self) -> None:
        if self.is_editing() and self._box is not None:
            self._box.commit()

    def _committed(self, text: str) -> None:
        box = self._box
        if box is not None and text.strip():
            shape = text_shape(
                text.rstrip("\n"),
                box.text_top_left(),
                box.color(),
                self._opacity,
                box.font_size(),
            )
            self.bus.publish("drawing.shape.commit", shape=shape)
        self._closed()

    def _closed(self) -> None:
        self.bus.publish("mouse.input_exclusion.changed", source=self.EXCLUSION_SOURCE, rect=None)
        self.bus.publish("drawing.text.editing", active=False)

    @staticmethod
    def _create_coordinate_mapper():
        try:
            from overlay.coordinates import ScreenCoordinateMapper
        except (AttributeError, OSError, ImportError):
            return None
        return ScreenCoordinateMapper()

    def _publish_exclusion(self) -> None:
        if not self.is_editing() or self._box is None:
            return
        rect = QRect(self._box.frameGeometry())
        if self._coordinates is not None:
            try:
                rect = self._coordinates.qt_to_physical_rect(rect)
            except OSError:
                pass
        self.bus.publish(
            "mouse.input_exclusion.changed",
            source=self.EXCLUSION_SOURCE,
            rect=(rect.left(), rect.top(), rect.right() + 1, rect.bottom() + 1),
        )
