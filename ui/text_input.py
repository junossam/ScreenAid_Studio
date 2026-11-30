from __future__ import annotations

from dataclasses import replace

from PySide6.QtCore import QObject, QPoint, QRect, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QGuiApplication, QPainter, QPen
from PySide6.QtWidgets import QButtonGroup, QFrame, QHBoxLayout, QLabel, QPlainTextEdit, QToolButton, QWidget

from config.settings import TextToolSettings
from core.event_bus import Event, EventBus, Subscription
from core.localization import tr
from core.service import Service
from drawing.bubble import BUBBLE_NONE, BUBBLE_STYLES, body_rect, default_tail
from drawing.shapes import Shape
from drawing.text import TEXT_TOOL, text_box_of, text_font, text_rect, text_shape
from ui.tool_icons import bubble_icon, command_icon, swatch_icon

TEXT_COLORS = ("#ff3b30", "#ffcc00", "#34c759", "#0a84ff", "#ffffff", "#1c1c1e")
TEXT_SIZES = (16, 20, 24, 32, 40, 56, 72, 96)
DEFAULT_TEXT_COLOR = TEXT_COLORS[0]
DEFAULT_TEXT_SIZE = 32


def step_text_size(current: int, step: int) -> int:
    """Next preset size up (step > 0) or down (step < 0), clamped."""
    if step > 0:
        larger = [size for size in TEXT_SIZES if size > current]
        return larger[0] if larger else TEXT_SIZES[-1]
    smaller = [size for size in TEXT_SIZES if size < current]
    return smaller[-1] if smaller else TEXT_SIZES[0]


class _TextEdit(QPlainTextEdit):
    commit_requested = Signal()
    cancel_requested = Signal()
    size_step_requested = Signal(int)
    focus_lost = Signal()

    def keyPressEvent(self, event) -> None:
        key = event.key()
        modifiers = event.modifiers()
        if key == Qt.Key.Key_Escape:
            self.cancel_requested.emit()
            event.accept()
            return
        if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and not (modifiers & Qt.KeyboardModifier.ShiftModifier):
            self.commit_requested.emit()
            event.accept()
            return
        if modifiers & Qt.KeyboardModifier.ControlModifier and key in (
            Qt.Key.Key_BracketLeft,
            Qt.Key.Key_BracketRight,
        ):
            self.size_step_requested.emit(1 if key == Qt.Key.Key_BracketRight else -1)
            event.accept()
            return
        super().keyPressEvent(event)

    def focusOutEvent(self, event) -> None:
        super().focusOutEvent(event)
        self.focus_lost.emit()


class TextFormatBar(QWidget):
    """Text-only menu shown with the text box: color, size, done, cancel.

    These are separate from the drawing pen's color and width. Buttons never
    take keyboard focus, so clicking them leaves the caret (and any IME
    composition) in the text box.
    """

    color_selected = Signal(str)
    size_step = Signal(int)
    bubble_selected = Signal(str)
    done = Signal()
    cancel = Signal()

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setObjectName("textFormatBar")
        self.setStyleSheet(
            "#textFormatBar { background: rgba(32, 32, 34, 235); border-radius: 7px; }"
            "QToolButton { background: transparent; border: 1px solid transparent; border-radius: 5px;"
            " color: white; font-weight: bold; padding: 1px; }"
            "QToolButton:hover { background: rgba(255, 255, 255, 40); }"
            "QToolButton:checked { border: 1px solid white; background: rgba(255, 255, 255, 30); }"
            "QLabel { color: white; font-weight: bold; padding: 0 2px; }"
        )
        layout = QHBoxLayout(self)
        layout.setContentsMargins(6, 4, 6, 4)
        layout.setSpacing(3)
        self._color_buttons: dict[str, QToolButton] = {}
        group = QButtonGroup(self)
        group.setExclusive(True)
        for color in TEXT_COLORS:
            button = self._button(swatch_icon(color), color)
            button.setCheckable(True)
            button.clicked.connect(lambda _checked=False, value=color: self.color_selected.emit(value))
            group.addButton(button)
            layout.addWidget(button)
            self._color_buttons[color] = button
        layout.addSpacing(6)
        self.smaller = self._button(None, tr("text.size_down"), "A-")
        self.smaller.clicked.connect(lambda: self.size_step.emit(-1))
        layout.addWidget(self.smaller)
        self.size_label = QLabel(self)
        self.size_label.setMinimumWidth(36)
        self.size_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.size_label.setToolTip(tr("text.size"))
        layout.addWidget(self.size_label)
        self.larger = self._button(None, tr("text.size_up"), "A+")
        self.larger.clicked.connect(lambda: self.size_step.emit(1))
        layout.addWidget(self.larger)
        layout.addSpacing(6)
        self._bubble_buttons: dict[str, QToolButton] = {}
        bubble_group = QButtonGroup(self)
        bubble_group.setExclusive(True)
        for style in (BUBBLE_NONE, *BUBBLE_STYLES):
            button = self._button(bubble_icon(style), tr(f"text.bubble.{style or 'none'}"))
            button.setCheckable(True)
            button.clicked.connect(lambda _checked=False, value=style: self.bubble_selected.emit(value))
            bubble_group.addButton(button)
            layout.addWidget(button)
            self._bubble_buttons[style] = button
        layout.addSpacing(6)
        self.done_button = self._button(command_icon("done"), tr("text.done"))
        self.done_button.clicked.connect(self.done.emit)
        layout.addWidget(self.done_button)
        self.cancel_button = self._button(command_icon("clear"), tr("text.cancel"))
        self.cancel_button.clicked.connect(self.cancel.emit)
        layout.addWidget(self.cancel_button)
        self.adjustSize()

    def show_style(self, color: str, size: int, bubble: str = BUBBLE_NONE) -> None:
        for value, button in self._bubble_buttons.items():
            button.setChecked(value == bubble)
        normalized = QColor(color).name().lower()
        for value, button in self._color_buttons.items():
            button.setChecked(QColor(value).name().lower() == normalized)
        self.size_label.setText(str(size))
        self.smaller.setEnabled(size > TEXT_SIZES[0])
        self.larger.setEnabled(size < TEXT_SIZES[-1])

    def _button(self, icon, tooltip: str, text: str = "") -> QToolButton:
        button = QToolButton(self)
        button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        button.setToolTip(tooltip)
        button.setFixedSize(26, 26)
        if icon is not None:
            button.setIcon(icon)
            button.setIconSize(QSize(18, 18))
        else:
            button.setText(text)
        return button


class TextInputBox(QWidget):
    """Frameless, always-on-top text box placed where the user clicked, with
    a TextFormatBar above it (below it near the top of the screen).

    It is a real focused Qt text widget (not keys read from a hook) so the
    system IME works, which is what makes Korean / Japanese / Chinese input
    possible. The text sits PADDING pixels inside the dashed frame, so the
    frame's top-left plus PADDING is exactly where the committed text is
    drawn.
    """

    PADDING = 6
    GAP = 4
    MIN_WIDTH_CHARS = 4

    committed = Signal(str)
    cancelled = Signal()
    style_changed = Signal(str, int)
    bubble_changed = Signal(str)
    geometry_changed = Signal()

    def __init__(self) -> None:
        super().__init__()
        self._color = DEFAULT_TEXT_COLOR
        self._font_size = DEFAULT_TEXT_SIZE
        self._bubble = BUBBLE_NONE
        # Screen pixels per document pixel: 1 on the full-screen overlay,
        # the zoom factor in the magnifier or a zoomed pinned window. The
        # box shows text at the size it will appear on that surface, while
        # font_size() stays in document pixels.
        self._zoom = 1.0
        self._anchor = QPoint()
        self._frame = QRect()
        self._finishing = False
        self.setWindowFlag(Qt.WindowType.FramelessWindowHint, True)
        self.setWindowFlag(Qt.WindowType.Tool, True)
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_InputMethodEnabled, True)
        self.bar = TextFormatBar(self)
        self.editor = _TextEdit(self)
        self.editor.setFrameShape(QFrame.Shape.NoFrame)
        self.editor.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.editor.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.editor.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.editor.document().setDocumentMargin(0)
        self.editor.setAttribute(Qt.WidgetAttribute.WA_InputMethodEnabled, True)
        self.editor.textChanged.connect(self._fit_to_text)
        self.editor.commit_requested.connect(self.commit)
        self.editor.cancel_requested.connect(self.cancel)
        self.editor.size_step_requested.connect(self._step_size)
        self.editor.focus_lost.connect(self._focus_lost)
        self.bar.color_selected.connect(self._select_color)
        self.bar.size_step.connect(self._step_size)
        self.bar.bubble_selected.connect(self._select_bubble)
        self.bar.done.connect(self.commit)
        self.bar.cancel.connect(self.cancel)
        self._apply_style()

    # -- public API ----------------------------------------------------------

    def open_at(
        self,
        text_top_left: QPoint,
        color: str,
        font_size: int,
        text: str = "",
        bubble: str = BUBBLE_NONE,
        zoom: float = 1.0,
    ) -> None:
        self._finishing = False
        self._zoom = max(0.05, float(zoom))
        self._anchor = QPoint(text_top_left)
        self._color = color
        self._font_size = font_size
        self._bubble = bubble
        self.editor.blockSignals(True)
        self.editor.setPlainText(text)
        self.editor.moveCursor(self.editor.textCursor().MoveOperation.End)
        self.editor.blockSignals(False)
        self._apply_style()
        self._fit_to_text()
        self.show()
        self.raise_()
        self.activateWindow()
        self.editor.setFocus(Qt.FocusReason.ActiveWindowFocusReason)
        QTimer.singleShot(0, self._grab_focus)

    def text_top_left(self) -> QPoint:
        return QPoint(self._anchor)

    def color(self) -> str:
        return self._color

    def font_size(self) -> int:
        return self._font_size

    def bubble(self) -> str:
        return self._bubble

    def zoom(self) -> float:
        return self._zoom

    def _display_size(self) -> float:
        return self._font_size * self._zoom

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
        # dashed frame shows the text is still being edited.
        painter.setBrush(QColor(255, 255, 255, 40))
        painter.setPen(QPen(QColor(self._color), 1.5, Qt.PenStyle.DashLine))
        painter.drawRoundedRect(QRect(self._frame).adjusted(1, 1, -1, -1), 4, 4)

    def _select_color(self, color: str) -> None:
        self._color = color
        self._apply_style()
        self.style_changed.emit(self._color, self._font_size)
        self.editor.setFocus(Qt.FocusReason.OtherFocusReason)

    def _select_bubble(self, bubble: str) -> None:
        self._bubble = bubble
        self.bar.show_style(self._color, self._font_size, self._bubble)
        self.bubble_changed.emit(bubble)
        self.editor.setFocus(Qt.FocusReason.OtherFocusReason)

    def _step_size(self, step: int) -> None:
        size = step_text_size(self._font_size, step)
        if size == self._font_size:
            return
        self._font_size = size
        self._apply_style()
        self._fit_to_text()
        self.style_changed.emit(self._color, self._font_size)
        self.editor.setFocus(Qt.FocusReason.OtherFocusReason)

    def _apply_style(self) -> None:
        font = text_font(self._display_size())
        self.editor.setFont(font)
        self.editor.document().setDefaultFont(font)
        self.editor.setStyleSheet(
            "QPlainTextEdit { background: transparent; border: none; "
            f"color: {QColor(self._color).name()}; selection-background-color: rgba(10, 132, 255, 120); }}"
        )
        self.bar.show_style(self._color, self._font_size, self._bubble)
        self.update()

    def _fit_to_text(self) -> None:
        text = self.editor.toPlainText() or "M" * self.MIN_WIDTH_CHARS
        if text.endswith("\n"):
            text += "M"
        display = self._display_size()
        size = text_rect(text, QPoint(), display).size()
        width = max(size.width(), text_rect("M" * self.MIN_WIDTH_CHARS, QPoint(), display).width())
        # A little slack on the right so the caret never scrolls the text.
        inner = QSize(width + round(display), size.height() + 2)
        frame_size = QSize(inner.width() + self.PADDING * 2, inner.height() + self.PADDING * 2)
        bar_size = self.bar.sizeHint()
        bar_above = self._bar_fits_above(bar_size.height())
        frame_y = bar_size.height() + self.GAP if bar_above else 0
        bar_y = 0 if bar_above else frame_size.height() + self.GAP
        self._frame = QRect(QPoint(0, frame_y), frame_size)
        self.bar.setGeometry(0, bar_y, bar_size.width(), bar_size.height())
        self.editor.setGeometry(self.PADDING, frame_y + self.PADDING, inner.width(), inner.height())
        self.setFixedSize(
            max(frame_size.width(), bar_size.width()),
            frame_size.height() + self.GAP + bar_size.height(),
        )
        self.move(self._anchor - QPoint(self.PADDING, frame_y + self.PADDING))
        self.update()
        self.geometry_changed.emit()

    def _bar_fits_above(self, bar_height: int) -> bool:
        screen = QGuiApplication.screenAt(self._anchor) or QGuiApplication.primaryScreen()
        if screen is None:
            return True
        top = self._anchor.y() - self.PADDING - self.GAP - bar_height
        return top >= screen.availableGeometry().top()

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


class TailHandle(QWidget):
    """PowerPoint-style yellow handle at the tip of a speech bubble's tail.
    Drag it to choose what the bubble points at."""

    RADIUS = 8

    moved = Signal(QPoint)
    drag_started = Signal()
    drag_finished = Signal()

    def __init__(self) -> None:
        super().__init__()
        self._dragging = False
        self.setWindowFlag(Qt.WindowType.FramelessWindowHint, True)
        self.setWindowFlag(Qt.WindowType.Tool, True)
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)
        self.setWindowFlag(Qt.WindowType.WindowDoesNotAcceptFocus, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setFixedSize(self.RADIUS * 2 + 4, self.RADIUS * 2 + 4)
        self.setCursor(Qt.CursorShape.SizeAllCursor)
        self.setToolTip(tr("text.tail_handle"))

    def tip(self) -> QPoint:
        return self.pos() + QPoint(self.width() // 2, self.height() // 2)

    def place_at(self, tip: QPoint) -> None:
        self.move(tip - QPoint(self.width() // 2, self.height() // 2))

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(QPen(QColor("#1c1c1e"), 1.5))
        painter.setBrush(QColor("#ffcc00"))
        painter.drawEllipse(self.rect().center(), self.RADIUS, self.RADIUS)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._dragging = True
            self.drag_started.emit()
            event.accept()

    def mouseMoveEvent(self, event) -> None:
        if self._dragging:
            tip = event.globalPosition().toPoint()
            self.place_at(tip)
            self.moved.emit(tip)
            event.accept()

    def mouseReleaseEvent(self, event) -> None:
        if self._dragging and event.button() == Qt.MouseButton.LeftButton:
            self._dragging = False
            self.drag_finished.emit()
            event.accept()


class TextStyleMemory:
    """Text color, size and bubble that the next new text starts with.

    One instance (TEXT_STYLE) is shared by every surface that has a text
    tool (overlay, magnifier, pinned windows) so they all honor the same
    settings and "remember last" choice."""

    def __init__(self) -> None:
        self.settings = TextToolSettings(
            color=DEFAULT_TEXT_COLOR,
            font_size=DEFAULT_TEXT_SIZE,
            bubble=BUBBLE_NONE,
            remember_last=True,
        )
        self.color = DEFAULT_TEXT_COLOR
        self.font_size = DEFAULT_TEXT_SIZE
        self.bubble = BUBBLE_NONE

    def apply_settings(self, settings: TextToolSettings) -> None:
        """Start the next new text with the configured color, size and
        bubble (settings tab), discarding anything remembered."""
        self.settings = settings
        color = QColor(settings.color)
        self.color = color.name() if color.isValid() else DEFAULT_TEXT_COLOR
        self.font_size = settings.font_size
        self.bubble = settings.bubble if settings.bubble in BUBBLE_STYLES else BUBBLE_NONE

    def remember_style(self, color: str, font_size: int) -> None:
        if self.settings.remember_last:
            self.color = color
            self.font_size = font_size

    def remember_bubble(self, bubble: str) -> None:
        if self.settings.remember_last:
            self.bubble = bubble


TEXT_STYLE = TextStyleMemory()


class TextHost:
    """What a TextEditor needs from the surface it types on.

    Shapes live in the surface's document coordinates (global screen
    coordinates on the overlay and in the magnifier, image pixels in a
    pinned window); the box and tail handle live in global screen
    coordinates. Subclasses override the mapping and storage; the defaults
    are the identity mapping and no-ops."""

    def to_screen(self, point: QPoint) -> QPoint:
        return QPoint(point)

    def to_document(self, point: QPoint) -> QPoint:
        return QPoint(point)

    def zoom(self) -> float:
        return 1.0

    def add_text(self, shape: Shape) -> None:
        raise NotImplementedError

    def replace_text(self, old: Shape, new: Shape | None) -> None:
        raise NotImplementedError

    def refresh(self, dirty: QRect) -> None:
        """Repaint a document area (an edited text was hidden/shown)."""

    def set_preview(self, preview: Shape | None, dirty: QRect) -> None:
        """Show (or clear) the bubble preview drawn under the text box."""

    def editing_changed(self, active: bool) -> None:
        """A text box opened or closed."""

    def window_area_changed(self, name: str, window: QWidget | None) -> None:
        """The text box ("box") or tail handle ("tail") moved, appeared
        (window) or disappeared (None)."""

    def tail_drag_changed(self, dragging: bool) -> None:
        """The tail handle started or stopped being dragged."""


class TextEditor(QObject):
    """Text tool behavior shared by every surface (see TextHost).

    request() on empty space opens a TextInputBox there; on an existing
    text it reopens that text for editing (hidden meanwhile). Enter or the
    done button commits (Shift+Enter adds a line), Esc or the cancel button
    cancels, a click somewhere else commits (the next click starts a new
    box). Color, size and speech bubble come from the box's own menu, not
    from the drawing pen; the bubble's tail target is set by dragging a
    yellow TailHandle, and the bubble is previewed while typing. A new text
    is added as a TEXT shape; an edited one replaces the original.
    """

    def __init__(self, host: TextHost, style: TextStyleMemory | None = None) -> None:
        super().__init__()
        self.host = host
        self.style = style or TEXT_STYLE
        self.box = TextInputBox()
        self.handle = TailHandle()
        self._top_left = QPoint()
        self._opacity = 255
        self._tail: QPoint | None = None
        self._preview: Shape | None = None
        self._editing_shape: Shape | None = None
        self.box.committed.connect(self._committed)
        self.box.cancelled.connect(self._cancelled)
        self.box.style_changed.connect(self._style_changed)
        self.box.geometry_changed.connect(self._box_changed)
        self.box.bubble_changed.connect(self._bubble_changed)
        self.handle.moved.connect(self._tail_moved)
        self.handle.drag_started.connect(lambda: self.host.tail_drag_changed(True))
        self.handle.drag_finished.connect(self._tail_drag_finished)

    # -- public API ----------------------------------------------------------

    def is_editing(self) -> bool:
        return self.box.isVisible()

    def request(self, position: QPoint, shape: Shape | None = None) -> None:
        """A click with the text tool at document point `position`, on
        `shape` if it hit an existing text."""
        if self.is_editing():
            # A click outside the open box finishes it; the next click
            # starts a new one (or reopens the text under it).
            self.commit()
            return
        zoom = self.host.zoom()
        if shape is not None:
            self._editing_shape = shape
            self._opacity = shape.stroke_opacity
            self._tail = QPoint(shape.points[2]) if shape.bubble and len(shape.points) > 2 else None
            self._top_left = QPoint(shape.points[0])
            shape.is_visible = False
            self.host.refresh(shape.bounds())
            self.box.open_at(
                self.host.to_screen(self._top_left),
                shape.stroke_color,
                shape.font_size or self.style.font_size,
                shape.text,
                shape.bubble,
                zoom,
            )
        else:
            self._editing_shape = None
            self._opacity = 255
            self._tail = None
            # Clicking puts the middle of the first line on the pointer,
            # which is where people expect the caret to appear.
            line_height = text_rect("M", QPoint(), self.style.font_size).height()
            self._top_left = QPoint(position.x(), position.y() - line_height // 2)
            self.box.open_at(
                self.host.to_screen(self._top_left),
                self.style.color,
                self.style.font_size,
                bubble=self.style.bubble,
                zoom=zoom,
            )
        self.host.editing_changed(True)
        self._box_changed()

    def commit(self) -> None:
        if self.is_editing():
            self.box.commit()

    def cancel(self) -> None:
        if self.is_editing():
            self.box.cancel()

    def close(self) -> None:
        self.commit()
        self.box.close()
        self.handle.close()

    # -- internals -------------------------------------------------------------

    def _current_shape(self, text: str) -> Shape:
        box = self.box
        return text_shape(
            text,
            self._top_left,
            box.color(),
            self._opacity,
            box.font_size(),
            box.bubble(),
            self._tail if box.bubble() else None,
        )

    def _style_changed(self, color: str, font_size: int) -> None:
        self.style.remember_style(color, font_size)
        self._update_preview()

    def _bubble_changed(self, bubble: str) -> None:
        self.style.remember_bubble(bubble)
        self._box_changed()

    def _box_changed(self) -> None:
        if not self.is_editing():
            return
        bubble = self.box.bubble()
        if bubble and self._tail is None:
            text_box = text_rect(self.box.text() or "M" * self.box.MIN_WIDTH_CHARS, self._top_left, self.box.font_size())
            self._tail = default_tail(body_rect(bubble, text_box, self.box.font_size()))
        self._update_handle()
        self._update_preview()
        self.host.window_area_changed("box", self.box)

    def _tail_moved(self, tip: QPoint) -> None:
        self._tail = self.host.to_document(tip)
        self._update_preview()
        self.host.window_area_changed("tail", self.handle)

    def _tail_drag_finished(self) -> None:
        self.host.tail_drag_changed(False)
        self.host.window_area_changed("tail", self.handle)
        # Give the caret back to the text box after dragging.
        if self.box.isVisible():
            self.box.activateWindow()
            self.box.editor.setFocus(Qt.FocusReason.OtherFocusReason)

    def _update_handle(self) -> None:
        if self.is_editing() and self.box.bubble() and self._tail is not None:
            self.handle.place_at(self.host.to_screen(self._tail))
            if not self.handle.isVisible():
                self.handle.show()
            self.handle.raise_()
            self.host.window_area_changed("tail", self.handle)
        else:
            self.handle.hide()
            self.host.window_area_changed("tail", None)

    def _update_preview(self) -> None:
        """Bubble preview under the text box while typing. The text itself
        is shown by the text box, so the preview carries no text."""
        old = self._preview
        self._preview = None
        if self.is_editing() and self.box.bubble():
            shape = self._current_shape(self.box.text() or "M" * self.box.MIN_WIDTH_CHARS)
            self._preview = replace(shape, text="")
        if self._preview is not None:
            dirty = self._preview.bounds()
            if old is not None:
                dirty = dirty.united(old.bounds())
            self.host.set_preview(self._preview, dirty)
        elif old is not None:
            self.host.set_preview(None, old.bounds())

    def _committed(self, text: str) -> None:
        old = self._editing_shape
        self._editing_shape = None
        new = self._current_shape(text.rstrip("\n")) if text.strip() else None
        if old is not None:
            old.is_visible = True
            unchanged = (
                new is not None
                and new.text == old.text
                and QColor(new.stroke_color) == QColor(old.stroke_color)
                and new.font_size == old.font_size
                and new.bubble == old.bubble
                and new.points == old.points
            )
            if unchanged:
                self.host.refresh(old.bounds())
            else:
                self.host.replace_text(old, new)
        elif new is not None:
            self.host.add_text(new)
        self._closed()

    def _cancelled(self) -> None:
        old = self._editing_shape
        self._editing_shape = None
        if old is not None:
            old.is_visible = True
            self.host.refresh(old.bounds())
        self._closed()

    def _closed(self) -> None:
        self._update_preview()
        self._update_handle()
        self.host.window_area_changed("box", None)
        self.host.editing_changed(False)


class _OverlayTextHost(TextHost):
    """Full-screen drawing overlay: document = global screen coordinates;
    everything goes through the event bus. The box and handle are excluded
    from the mouse hook's blocking so they can be clicked in drawing mode."""

    EXCLUSION_SOURCES = {"box": "drawing_text", "tail": "drawing_text_tail"}

    def __init__(self, bus: EventBus) -> None:
        self.bus = bus
        self._coordinates = self._create_coordinate_mapper()

    def add_text(self, shape: Shape) -> None:
        self.bus.publish("drawing.shape.commit", shape=shape)

    def replace_text(self, old: Shape, new: Shape | None) -> None:
        self.bus.publish("drawing.shape.replace", old=old, new=new)

    def refresh(self, dirty: QRect) -> None:
        self.bus.publish("drawing.document.changed", dirty=dirty)

    def set_preview(self, preview: Shape | None, dirty: QRect) -> None:
        if preview is None:
            self.bus.publish("drawing.preview.cleared", dirty=dirty)
        else:
            self.bus.publish("drawing.preview.changed", preview=preview, dirty=dirty)

    def editing_changed(self, active: bool) -> None:
        self.bus.publish("drawing.text.editing", active=active)

    def tail_drag_changed(self, dragging: bool) -> None:
        self.bus.publish("mouse.blocking.suspended", suspended=dragging)

    def window_area_changed(self, name: str, window: QWidget | None) -> None:
        source = self.EXCLUSION_SOURCES[name]
        if window is None or not window.isVisible():
            self.bus.publish("mouse.input_exclusion.changed", source=source, rect=None)
            return
        rect = QRect(window.frameGeometry())
        if self._coordinates is not None:
            try:
                rect = self._coordinates.qt_to_physical_rect(rect)
            except OSError:
                pass
        self.bus.publish(
            "mouse.input_exclusion.changed",
            source=source,
            rect=(rect.left(), rect.top(), rect.right() + 1, rect.bottom() + 1),
        )

    @staticmethod
    def _create_coordinate_mapper():
        try:
            from overlay.coordinates import ScreenCoordinateMapper
        except (AttributeError, OSError, ImportError):
            return None
        return ScreenCoordinateMapper()


class TextInputService(Service):
    """Text tool for the full-screen drawing overlay (see TextEditor).

    drawing.controller publishes drawing.text.request when the text tool is
    clicked. Leaving the text tool or drawing mode, or pausing, commits the
    open text. Also keeps the shared TEXT_STYLE in step with the settings.
    """

    def __init__(self, bus: EventBus, settings: TextToolSettings | None = None) -> None:
        self.bus = bus
        self.style = TEXT_STYLE
        # The app builds this service once, at start-up, from the saved
        # settings; that also (re)sets what every other surface starts with.
        self.style.apply_settings(
            settings
            or TextToolSettings(color=DEFAULT_TEXT_COLOR, font_size=DEFAULT_TEXT_SIZE, bubble=BUBBLE_NONE, remember_last=True)
        )
        self.settings = self.style.settings
        self._editor: TextEditor | None = None
        self._subscriptions: list[Subscription] = []

    def start(self) -> None:
        if self._subscriptions:
            return
        if self._editor is None:
            self._editor = TextEditor(_OverlayTextHost(self.bus), self.style)
        self._subscriptions = [
            self.bus.subscribe("drawing.text.request", self._request),
            self.bus.subscribe("drawing.tool.changed", self._tool_changed),
            self.bus.subscribe("drawing.mode.changed", self._mode_changed),
            self.bus.subscribe("app.pause.changed", self._pause_changed),
            self.bus.subscribe("settings.saved", self._settings_saved),
        ]

    def stop(self) -> None:
        for subscription in self._subscriptions:
            self.bus.unsubscribe(subscription)
        self._subscriptions.clear()
        if self._editor is not None:
            self._editor.close()

    def is_editing(self) -> bool:
        return self._editor is not None and self._editor.is_editing()

    # Kept for tests and callers that reach into the editor's widgets.
    @property
    def _box(self) -> TextInputBox | None:
        return self._editor.box if self._editor is not None else None

    @property
    def _handle(self) -> TailHandle | None:
        return self._editor.handle if self._editor is not None else None

    def _tail_moved(self, tip: QPoint) -> None:
        if self._editor is not None:
            self._editor._tail_moved(tip)

    def _settings_saved(self, event: Event) -> None:
        settings = getattr(event.payload.get("settings"), "text_tool", None)
        if isinstance(settings, TextToolSettings):
            self.style.apply_settings(settings)
            self.settings = settings

    def _request(self, event: Event) -> None:
        position = event.payload.get("position")
        shape = event.payload.get("shape")
        if self._editor is None or not isinstance(position, QPoint):
            return
        self._editor.request(position, shape if isinstance(shape, Shape) else None)

    def _tool_changed(self, event: Event) -> None:
        if event.payload.get("tool") != TEXT_TOOL and self._editor is not None:
            self._editor.commit()

    def _mode_changed(self, event: Event) -> None:
        if bool(event.payload.get("pass_through", True)) and self._editor is not None:
            self._editor.commit()

    def _pause_changed(self, event: Event) -> None:
        if bool(event.payload.get("paused", False)) and self._editor is not None:
            self._editor.commit()
