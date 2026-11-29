from __future__ import annotations

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPoint, QPointF, QRect, QRectF, Qt
from PySide6.QtGui import QImage, QKeyEvent, QPainter
from PySide6.QtWidgets import QApplication

from config.settings import DrawingSettings, EraserSettings
from core.event_bus import EventBus
from drawing.bubble import BUBBLE_STYLES, body_rect, bubble_fill_color, bubble_path, default_tail
from drawing.controller import DrawingController
from drawing.document import DrawingDocument
from drawing.events import PointerEvent
from drawing.renderer import ShapeRenderer
from drawing.text import text_box_of, text_hit_rect, text_shape


_APP = QApplication.instance() or QApplication([])


def _drawing_settings() -> DrawingSettings:
    return DrawingSettings(
        enabled=True,
        default_tool="text",
        pass_through_on_start=True,
        show_click_effects_while_drawing=False,
        confirm_clear_all=False,
        undo_limit=100,
        color="#ff3b30",
        width=4,
        line_style="solid",
        opacity=255,
        smoothing=True,
        toolbar_button_size=28,
        toolbar_x=20,
        toolbar_y=80,
    )


class BubbleGeometryTests(unittest.TestCase):
    TEXT_BOX = QRect(100, 100, 200, 40)

    def test_every_style_covers_the_text_and_reaches_the_tail(self) -> None:
        tail = QPointF(150, 320)
        for style in BUBBLE_STYLES:
            with self.subTest(style=style):
                body = body_rect(style, self.TEXT_BOX, 32)
                path = bubble_path(style, body, tail)
                for corner in (
                    self.TEXT_BOX.topLeft(),
                    self.TEXT_BOX.topRight(),
                    self.TEXT_BOX.bottomLeft(),
                    self.TEXT_BOX.bottomRight(),
                ):
                    self.assertTrue(path.contains(QPointF(corner)), corner)
                # The tail reaches (close to) the point it was dragged to.
                self.assertTrue(path.intersects(QRectF(tail.x() - 6, tail.y() - 8, 12, 12)))
                # A point far off to the side is not covered.
                self.assertFalse(path.contains(QPointF(700, 120)))

    def test_no_tail_while_the_point_is_inside_the_body(self) -> None:
        body = body_rect("rounded", self.TEXT_BOX, 32)
        with_inside_tail = bubble_path("rounded", body, body.center())
        without_tail = bubble_path("rounded", body, None)
        self.assertEqual(with_inside_tail.boundingRect(), without_tail.boundingRect())

    def test_default_tail_is_below_the_body(self) -> None:
        body = body_rect("oval", self.TEXT_BOX, 32)
        self.assertGreater(default_tail(body).y(), body.bottom())

    def test_fill_contrasts_with_text_color(self) -> None:
        self.assertGreater(bubble_fill_color("#1c1c1e").lightness(), 200)
        self.assertLess(bubble_fill_color("#ffffff").lightness(), 60)


class BubbleShapeTests(unittest.TestCase):
    def test_bubble_shape_stores_tail_and_bounds_cover_it(self) -> None:
        shape = text_shape("Look here", QPoint(100, 100), "#1c1c1e", 255, 32, "oval", QPoint(40, 400))
        self.assertEqual(shape.bubble, "oval")
        self.assertEqual(shape.points[2], QPoint(40, 400))
        self.assertTrue(shape.bounds().contains(QPoint(40, 400)))
        self.assertTrue(shape.bounds().contains(body_rect("oval", text_box_of(shape), 32).toAlignedRect()))

    def test_bubble_without_tail_gets_the_default(self) -> None:
        shape = text_shape("Hi", QPoint(0, 0), "#1c1c1e", 255, 32, "rounded")
        self.assertEqual(len(shape.points), 3)
        self.assertGreater(shape.points[2].y(), shape.points[1].y())

    def test_clicking_anywhere_on_the_body_finds_the_text(self) -> None:
        document = DrawingDocument()
        shape = text_shape("Hi", QPoint(100, 100), "#1c1c1e", 255, 32, "cloud", QPoint(0, 400))
        document.add_shape(shape)
        body = text_hit_rect(shape)
        self.assertGreater(body.width(), text_box_of(shape).width())
        self.assertIs(document.text_shape_at(QPoint(body.left() + 3, body.center().y())), shape)
        self.assertIsNone(document.text_shape_at(QPoint(0, 400)))

    def test_renderer_fills_the_bubble_and_tail(self) -> None:
        shape = text_shape("Hi", QPoint(60, 40), "#1c1c1e", 255, 32, "rounded", QPoint(30, 190))
        image = QImage(300, 220, QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(0)
        painter = QPainter(image)
        ShapeRenderer().paint_shape(painter, shape)
        painter.end()
        body = body_rect("rounded", text_box_of(shape), 32)
        inside_body_not_text = QPoint(int(body.right()) - 4, int(body.center().y()))
        self.assertGreater(image.pixelColor(inside_body_not_text).alpha(), 200)
        self.assertGreater(image.pixelColor(inside_body_not_text).lightness(), 200)
        near_tail = QPoint(34, 182)
        self.assertGreater(image.pixelColor(near_tail).alpha(), 100)


class BubbleEditingTests(unittest.TestCase):
    def setUp(self) -> None:
        from ui.text_input import TextInputService

        self.bus = EventBus()
        self.controller = DrawingController(_drawing_settings(), EraserSettings(mode="object", size=20), self.bus)
        self.controller.start()
        self.previews: list[object] = []
        self.bus.subscribe("drawing.preview.changed", lambda event: self.previews.append(event.payload["preview"]))
        self.bus.subscribe("drawing.preview.cleared", lambda _event: self.previews.append(None))
        self.service = TextInputService(self.bus)
        self.service.start()

    def tearDown(self) -> None:
        self.service.stop()

    def _click(self, point: QPoint) -> None:
        self.bus.publish("drawing.pointer.down", event=PointerEvent(point, 1))
        self.bus.publish("drawing.pointer.up", event=PointerEvent(point, 2))

    def _enter(self) -> None:
        editor = self.service._box.editor
        QApplication.sendEvent(editor, QKeyEvent(QKeyEvent.Type.KeyPress, Qt.Key.Key_Return, Qt.KeyboardModifier.NoModifier))

    def _shapes(self):
        return list(self.controller.document.shapes())

    def test_choosing_a_bubble_shows_handle_and_preview_then_commits_with_moved_tail(self) -> None:
        self._click(QPoint(300, 300))
        self.assertFalse(self.service._handle.isVisible())
        self.service._box.bar._bubble_buttons["oval"].click()
        self.assertTrue(self.service._handle.isVisible())
        self.assertEqual(self.previews[-1].bubble, "oval")
        self.assertEqual(self.previews[-1].text, "")
        self.service._box.editor.insertPlainText("여기를 보세요")
        self.service._tail_moved(QPoint(80, 600))
        self.assertEqual(self.previews[-1].points[2], QPoint(80, 600))
        self._enter()
        shape = self._shapes()[0]
        self.assertEqual(shape.bubble, "oval")
        self.assertEqual(shape.text, "여기를 보세요")
        self.assertEqual(shape.points[2], QPoint(80, 600))
        self.assertFalse(self.service._handle.isVisible())
        self.assertIsNone(self.previews[-1])

    def test_bubble_choice_is_remembered_for_the_next_text(self) -> None:
        self._click(QPoint(300, 300))
        self.service._box.bar._bubble_buttons["cloud"].click()
        self.service._box.editor.insertPlainText("one")
        self._enter()
        self._click(QPoint(300, 700))
        self.service._box.editor.insertPlainText("two")
        self._enter()
        self.assertEqual([shape.bubble for shape in self._shapes()], ["cloud", "cloud"])

    def test_reediting_keeps_bubble_and_allows_moving_or_removing_it(self) -> None:
        self._click(QPoint(300, 300))
        self.service._box.bar._bubble_buttons["rounded"].click()
        self.service._tail_moved(QPoint(100, 650))
        self.service._box.editor.insertPlainText("edit me")
        self._enter()
        original = self._shapes()[0]

        self._click(text_hit_rect(original).center())
        self.assertEqual(self.service._box.bubble(), "rounded")
        self.assertTrue(self.service._handle.isVisible())
        self.assertEqual(self.service._handle.tip(), QPoint(100, 650))
        self.service._tail_moved(QPoint(900, 650))
        self._enter()
        self.assertEqual(self._shapes()[0].points[2], QPoint(900, 650))

        self._click(text_hit_rect(self._shapes()[0]).center())
        self.service._box.bar._bubble_buttons[""].click()
        self.assertFalse(self.service._handle.isVisible())
        self._enter()
        shape = self._shapes()[0]
        self.assertEqual(shape.bubble, "")
        self.assertEqual(len(shape.points), 2)

        self.bus.publish("drawing.undo")
        self.bus.publish("drawing.undo")
        self.assertEqual(self._shapes()[0].points[2], QPoint(100, 650))


if __name__ == "__main__":
    unittest.main()
