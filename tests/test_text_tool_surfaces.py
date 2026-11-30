"""Text tool and speech bubbles inside the magnifier (F) and pinned windows.

The pinned-window tests need utils.winapi (Windows); on other systems they
are skipped, like the other pinned-window tests."""

from __future__ import annotations

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPoint, QPointF, QRect, Qt
from PySide6.QtGui import QImage, QKeyEvent, QMouseEvent
from PySide6.QtWidgets import QApplication

from config.settings import DrawingSettings, EraserSettings, MagnifierSettings, PinnedWindowSettings, TextToolSettings
from core.event_bus import EventBus
from drawing.shapes import ShapeType
from magnifier.window import FullscreenMagnifierWindow
from ui.text_input import TEXT_STYLE


_APP = QApplication.instance() or QApplication([])


def _drawing_settings(tool: str = "text") -> DrawingSettings:
    return DrawingSettings(
        enabled=True,
        default_tool=tool,
        pass_through_on_start=True,
        show_click_effects_while_drawing=False,
        confirm_clear_all=False,
        undo_limit=100,
        color="#00a6ff",
        width=4,
        line_style="solid",
        opacity=255,
        smoothing=True,
        toolbar_button_size=28,
        toolbar_x=20,
        toolbar_y=80,
    )


def _click(widget, point: QPoint) -> None:
    for kind in (QMouseEvent.Type.MouseButtonPress, QMouseEvent.Type.MouseButtonRelease):
        event = QMouseEvent(
            kind,
            QPointF(point),
            QPointF(widget.mapToGlobal(point)),
            Qt.MouseButton.LeftButton,
            Qt.MouseButton.LeftButton if kind == QMouseEvent.Type.MouseButtonPress else Qt.MouseButton.NoButton,
            Qt.KeyboardModifier.NoModifier,
        )
        QApplication.sendEvent(widget, event)


def _enter(editor) -> None:
    QApplication.sendEvent(
        editor.box.editor,
        QKeyEvent(QKeyEvent.Type.KeyPress, Qt.Key.Key_Return, Qt.KeyboardModifier.NoModifier),
    )


def _reset_style() -> None:
    TEXT_STYLE.apply_settings(TextToolSettings(color="#ff3b30", font_size=32, bubble="", remember_last=True))


class MagnifierTextTests(unittest.TestCase):
    """1920x1080 monitor magnified 2x around its center, so screen point
    (480, 270) is the window's top-left corner."""

    def setUp(self) -> None:
        _reset_style()
        settings = MagnifierSettings(enabled=True, scale=2.0, size=260, keep_drawings_on_close=False, dead_zone_scale=0.5)
        self.window = FullscreenMagnifierWindow(settings, _drawing_settings(), EraserSettings(mode="object", size=24), EventBus())
        self.window._screen_rect = QRect(0, 0, 1920, 1080)
        self.window._screen_image = QImage(1920, 1080, QImage.Format.Format_RGB32)
        self.window._active_scale = 2.0
        self.window._progress = 1.0
        self.window.resize(1920, 1080)
        self.window._center_on(QPoint(960, 540))
        self.window._drawing_active = True
        self.editor = self.window._text_editor

    def tearDown(self) -> None:
        self.editor.close()
        self.window.deleteLater()

    def test_coordinates_round_trip_and_zoom(self) -> None:
        self.assertAlmostEqual(self.window._view_zoom(), 2.0)
        screen = QPoint(700, 400)
        window_point = self.window._screen_to_window_point(screen)
        self.assertEqual(window_point.toPoint(), QPoint(440, 260))
        self.assertEqual(self.window._window_to_screen_point(window_point), screen)

    def test_typed_text_is_stored_unmagnified_and_shown_magnified(self) -> None:
        _click(self.window, QPoint(440, 260))
        self.assertTrue(self.editor.is_editing())
        self.assertAlmostEqual(self.editor.box.zoom(), 2.0)
        self.assertEqual(self.editor.box.editor.font().pixelSize(), 64)
        self.editor.box.editor.insertPlainText("확대 화면 글자")
        _enter(self.editor)
        shapes = list(self.window._document.shapes())
        self.assertEqual(len(shapes), 1)
        shape = shapes[0]
        self.assertEqual(shape.shape_type, ShapeType.TEXT)
        self.assertEqual(shape.text, "확대 화면 글자")
        self.assertEqual(shape.font_size, 32)
        # Stored in screen coordinates: x where the click landed on screen.
        self.assertEqual(shape.points[0].x(), 700)
        # Painted magnified.
        source = self.window._source_rect()
        self.assertEqual(self.window._shape_to_window(shape, source).font_size, 64)
        self.window.grab()

    def test_bubble_in_magnifier_and_reediting(self) -> None:
        _click(self.window, QPoint(440, 260))
        self.editor.box.bar._bubble_buttons["oval"].click()
        self.assertTrue(self.editor.handle.isVisible())
        self.assertIsNotNone(self.window._text_preview)
        self.editor.box.editor.insertPlainText("look")
        # Dragging the handle to window point (100, 600) = screen (530, 570).
        self.editor._tail_moved(self.window.mapToGlobal(QPoint(100, 600)))
        _enter(self.editor)
        self.assertIsNone(self.window._text_preview)
        shape = list(self.window._document.shapes())[0]
        self.assertEqual(shape.bubble, "oval")
        self.assertEqual(shape.points[2], QPoint(530, 570))

        hit = self.window._screen_to_window_point(shape.points[0] + QPoint(5, 5)).toPoint()
        _click(self.window, hit)
        self.assertEqual(self.editor.box.text(), "look")
        self.assertEqual(self.editor.handle.tip(), self.window.mapToGlobal(QPoint(100, 600)))
        self.editor.cancel()
        self.assertTrue(shape.is_visible)

    def test_esc_belongs_to_the_text_box_while_typing(self) -> None:
        _click(self.window, QPoint(440, 260))
        self.assertFalse(self.window._escape_shortcut.isEnabled())
        self.editor.cancel()
        self.assertTrue(self.window._escape_shortcut.isEnabled())

    def test_leaving_text_tool_or_zooming_commits(self) -> None:
        _click(self.window, QPoint(440, 260))
        self.editor.box.editor.insertPlainText("a")
        self.window.set_drawing_settings(_drawing_settings("freehand"))
        self.assertFalse(self.editor.is_editing())
        self.assertEqual([shape.text for shape in self.window._document.shapes()], ["a"])

    def test_closing_with_keep_drawings_hands_text_to_the_overlay(self) -> None:
        committed = []
        self.window.bus.subscribe("drawing.shape.commit", lambda event: committed.append(event.payload["shape"]))
        self.window.settings = MagnifierSettings(True, 2.0, 260, True, 0.5)
        _click(self.window, QPoint(440, 260))
        self.editor.box.editor.insertPlainText("kept")
        self.window._finish_drawings()
        self.assertEqual([shape.text for shape in committed], ["kept"])


try:
    from pinned.window import PinnedWindow
except (AttributeError, OSError, ImportError):  # utils.winapi is Windows-only
    PinnedWindow = None


@unittest.skipIf(PinnedWindow is None, "pinned windows need Windows")
class PinnedTextTests(unittest.TestCase):
    def setUp(self) -> None:
        _reset_style()
        image = QImage(400, 200, QImage.Format.Format_ARGB32)
        image.fill(0)
        self.window = PinnedWindow(
            image,
            PinnedWindowSettings(enabled=True, default_zoom=1.0, min_zoom=0.25, max_zoom=4.0, click_through=False),
            _drawing_settings("freehand"),
            EraserSettings(mode="object", size=24),
        )
        self.window.resize(800, 400)  # image shown at 2x
        self.window.set_annotation_mode(True)
        self.window.set_annotation_tool("text")
        self.editor = self.window._text_editor

    def tearDown(self) -> None:
        self.window.close()

    def test_text_tool_is_on_the_annotation_toolbar(self) -> None:
        self.assertIn("text", self.window._toolbar._buttons)

    def test_typed_text_is_stored_in_image_pixels(self) -> None:
        _click(self.window, QPoint(200, 100))
        self.assertAlmostEqual(self.editor.box.zoom(), 2.0)
        self.editor.box.editor.insertPlainText("pinned")
        _enter(self.editor)
        shape = list(self.window._document.shapes())[0]
        self.assertEqual(shape.text, "pinned")
        self.assertEqual(shape.font_size, 32)
        self.assertEqual(shape.points[0].x(), 100)
        self.assertFalse(self.window.annotated_image().isNull())

    def test_bubble_tail_and_undo_in_pinned_window(self) -> None:
        _click(self.window, QPoint(200, 100))
        self.editor.box.bar._bubble_buttons["rounded"].click()
        self.editor.box.editor.insertPlainText("here")
        self.editor._tail_moved(self.window.mapToGlobal(QPoint(700, 360)))
        _enter(self.editor)
        shape = list(self.window._document.shapes())[0]
        self.assertEqual(shape.points[2], QPoint(350, 180))
        self.window.undo_annotation()
        self.assertTrue(self.window._document.is_empty())

    def test_leaving_annotation_mode_commits(self) -> None:
        _click(self.window, QPoint(200, 100))
        self.editor.box.editor.insertPlainText("kept")
        self.window.set_annotation_mode(False)
        self.assertEqual([shape.text for shape in self.window._document.shapes()], ["kept"])


if __name__ == "__main__":
    unittest.main()
