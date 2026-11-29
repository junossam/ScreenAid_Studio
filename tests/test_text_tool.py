from __future__ import annotations

import os
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QColor, QImage, QKeyEvent, QPainter
from PySide6.QtWidgets import QApplication

from config.settings import DrawingSettings, EraserSettings
from core.event_bus import EventBus
from drawing.controller import DrawingController
from drawing.document import DrawingDocument
from drawing.events import PointerEvent
from drawing.renderer import ShapeRenderer
from drawing.shapes import ShapeType
from drawing.text import font_size_for_width, text_shape
from drawing.tools import create_tool
from ui.text_input import DEFAULT_TEXT_COLOR, DEFAULT_TEXT_SIZE, step_text_size


ROOT = Path(__file__).resolve().parents[1]
_APP = QApplication.instance() or QApplication([])


def _drawing_settings(tool: str = "text", width: int = 4) -> DrawingSettings:
    return DrawingSettings(
        enabled=True,
        default_tool=tool,
        pass_through_on_start=True,
        show_click_effects_while_drawing=False,
        confirm_clear_all=False,
        undo_limit=100,
        color="#ff3b30",
        width=width,
        line_style="solid",
        opacity=255,
        smoothing=True,
        toolbar_button_size=28,
        toolbar_x=20,
        toolbar_y=80,
    )


class TextShapeTests(unittest.TestCase):
    def test_font_size_grows_with_stroke_width(self) -> None:
        sizes = [font_size_for_width(width) for width in (2, 4, 8, 14)]
        self.assertEqual(sizes, sorted(sizes))
        self.assertGreaterEqual(sizes[0], 12)

    def test_text_shape_spans_its_text(self) -> None:
        shape = text_shape("안녕하세요\nHello", QPoint(100, 50), "#ff3b30", 255, 30)
        self.assertEqual(shape.shape_type, ShapeType.TEXT)
        self.assertEqual(shape.points[0], QPoint(100, 50))
        self.assertGreater(shape.points[1].x(), 100)
        # Two lines are taller than one.
        single = text_shape("Hello", QPoint(100, 50), "#ff3b30", 255, 30)
        self.assertGreater(shape.points[1].y(), single.points[1].y())

    def test_renderer_paints_text_in_its_color(self) -> None:
        shape = text_shape("WWW", QPoint(10, 10), "#ff0000", 255, 40)
        image = QImage(300, 120, QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(0)
        painter = QPainter(image)
        ShapeRenderer().paint_shape(painter, shape)
        painter.end()
        reds = sum(
            1
            for x in range(0, 300, 2)
            for y in range(0, 120, 2)
            if image.pixelColor(x, y).alpha() > 200 and image.pixelColor(x, y).red() > 200
        )
        self.assertGreater(reds, 20)

    def test_object_eraser_removes_text(self) -> None:
        document = DrawingDocument()
        shape = text_shape("Erase me", QPoint(10, 10), "#ff0000", 255, 30)
        document.add_shape(shape)
        center = shape.bounds().center()
        self.assertFalse(document.erase_at(center).isNull())
        self.assertTrue(document.is_empty())

    def test_text_tool_never_draws_with_the_pointer(self) -> None:
        tool = create_tool(_drawing_settings("text"))
        tool.pointer_down(PointerEvent(QPoint(0, 0), 1))
        tool.pointer_move(PointerEvent(QPoint(50, 50), 2))
        self.assertIsNone(tool.preview())
        self.assertIsNone(tool.pointer_up(PointerEvent(QPoint(50, 50), 3)))


class TextControllerTests(unittest.TestCase):
    def test_click_with_text_tool_requests_a_text_box(self) -> None:
        bus = EventBus()
        requests = []
        bus.subscribe("drawing.text.request", lambda event: requests.append(dict(event.payload)))
        controller = DrawingController(_drawing_settings("text", width=8), EraserSettings(mode="object", size=20), bus)
        controller.start()
        bus.publish("drawing.pointer.down", event=PointerEvent(QPoint(200, 300), 1))
        bus.publish("drawing.pointer.up", event=PointerEvent(QPoint(200, 300), 2))
        self.assertEqual(len(requests), 1)
        self.assertEqual(requests[0]["position"], QPoint(200, 300))
        self.assertIsNone(requests[0]["shape"])
        self.assertTrue(controller.document.is_empty())

    def test_click_on_existing_text_requests_editing_it(self) -> None:
        bus = EventBus()
        requests = []
        bus.subscribe("drawing.text.request", lambda event: requests.append(dict(event.payload)))
        controller = DrawingController(_drawing_settings("text"), EraserSettings(mode="object", size=20), bus)
        controller.start()
        shape = text_shape("Edit me", QPoint(100, 100), "#ff0000", 255, 32)
        controller.document.add_shape(shape)
        bus.publish("drawing.pointer.down", event=PointerEvent(shape.bounds().center(), 1))
        self.assertIs(requests[0]["shape"], shape)


class ReplaceShapeTests(unittest.TestCase):
    def test_replace_is_one_undoable_step(self) -> None:
        document = DrawingDocument()
        first = text_shape("old", QPoint(0, 0), "#ff0000", 255, 32)
        other = text_shape("other", QPoint(0, 200), "#ff0000", 255, 32)
        document.add_shape(first)
        document.add_shape(other)
        edited = text_shape("new", QPoint(0, 0), "#0000ff", 255, 40)
        document.replace_shape(first, edited)
        self.assertEqual([shape.text for shape in document.shapes()], ["new", "other"])
        document.undo()
        self.assertEqual([shape.text for shape in document.shapes()], ["old", "other"])
        document.redo()
        self.assertEqual([shape.text for shape in document.shapes()], ["new", "other"])

    def test_replace_with_none_removes_and_undo_restores(self) -> None:
        document = DrawingDocument()
        shape = text_shape("gone", QPoint(0, 0), "#ff0000", 255, 32)
        document.add_shape(shape)
        document.replace_shape(shape, None)
        self.assertTrue(document.is_empty())
        document.undo()
        self.assertEqual([item.text for item in document.shapes()], ["gone"])


class TextInputServiceTests(unittest.TestCase):
    def setUp(self) -> None:
        from ui.text_input import TextInputService

        self.bus = EventBus()
        self.controller = DrawingController(_drawing_settings("text"), EraserSettings(mode="object", size=20), self.bus)
        self.controller.start()
        self.editing: list[bool] = []
        self.exclusions: list[object] = []
        self.bus.subscribe("drawing.text.editing", lambda event: self.editing.append(event.payload["active"]))
        self.bus.subscribe(
            "mouse.input_exclusion.changed",
            lambda event: self.exclusions.append(event.payload.get("rect")),
        )
        self.service = TextInputService(self.bus)
        self.service.start()

    def tearDown(self) -> None:
        self.service.stop()

    def _click(self, x: int, y: int) -> None:
        self.bus.publish("drawing.pointer.down", event=PointerEvent(QPoint(x, y), 1))
        self.bus.publish("drawing.pointer.up", event=PointerEvent(QPoint(x, y), 2))

    def _key(self, key: Qt.Key, modifiers=Qt.KeyboardModifier.NoModifier) -> None:
        editor = self.service._box.editor
        QApplication.sendEvent(editor, QKeyEvent(QKeyEvent.Type.KeyPress, key, modifiers))

    def _shapes(self):
        return list(self.controller.document.shapes())

    def test_enter_commits_typed_text_into_the_document(self) -> None:
        self._click(100, 100)
        self.assertTrue(self.service.is_editing())
        self.assertEqual(self.editing, [True])
        self.assertIsNotNone(self.exclusions[-1])
        self.service._box.editor.insertPlainText("안녕 ScreenAid")
        self._key(Qt.Key.Key_Return)
        shapes = self._shapes()
        self.assertEqual(len(shapes), 1)
        self.assertEqual(shapes[0].shape_type, ShapeType.TEXT)
        self.assertEqual(shapes[0].text, "안녕 ScreenAid")
        self.assertEqual(QColor(shapes[0].stroke_color), QColor(DEFAULT_TEXT_COLOR))
        self.assertEqual(shapes[0].font_size, DEFAULT_TEXT_SIZE)
        self.assertFalse(self.service.is_editing())
        self.assertEqual(self.editing, [True, False])
        self.assertIsNone(self.exclusions[-1])

    def test_shift_enter_adds_a_line(self) -> None:
        self._click(100, 100)
        self.service._box.editor.insertPlainText("one")
        self._key(Qt.Key.Key_Return, Qt.KeyboardModifier.ShiftModifier)
        self.service._box.editor.insertPlainText("two")
        self._key(Qt.Key.Key_Return)
        self.assertEqual(self._shapes()[0].text, "one\ntwo")

    def test_escape_discards_the_text(self) -> None:
        self._click(100, 100)
        self.service._box.editor.insertPlainText("nope")
        self._key(Qt.Key.Key_Escape)
        self.assertEqual(self._shapes(), [])
        self.assertFalse(self.service.is_editing())

    def test_click_elsewhere_commits_and_next_click_opens_a_new_box(self) -> None:
        self._click(100, 100)
        self.service._box.editor.insertPlainText("first")
        self._click(400, 400)
        self.assertEqual([shape.text for shape in self._shapes()], ["first"])
        self.assertFalse(self.service.is_editing())
        self._click(400, 400)
        self.assertTrue(self.service.is_editing())

    def test_empty_box_adds_nothing(self) -> None:
        self._click(100, 100)
        self._key(Qt.Key.Key_Return)
        self.assertEqual(self._shapes(), [])

    def test_leaving_drawing_mode_or_tool_commits(self) -> None:
        self._click(100, 100)
        self.service._box.editor.insertPlainText("kept")
        self.bus.publish("drawing.mode.changed", pass_through=True, scope="overlay")
        self.assertEqual([shape.text for shape in self._shapes()], ["kept"])

        self._click(100, 200)
        self.service._box.editor.insertPlainText("also kept")
        self.bus.publish("drawing.tool.select", tool="freehand")
        self.assertEqual([shape.text for shape in self._shapes()], ["kept", "also kept"])

    def test_text_menu_sets_color_and_size_independently_of_the_pen(self) -> None:
        self._click(100, 100)
        bar = self.service._box.bar
        # The pen's style does not touch the text box.
        self.bus.publish("drawing.style.change", color="#34c759", width=14, line_style="solid")
        bar._color_buttons["#0a84ff"].click()
        bar.larger.click()
        self.service._box.editor.insertPlainText("blue")
        self._key(Qt.Key.Key_Return)
        shape = self._shapes()[0]
        self.assertEqual(QColor(shape.stroke_color), QColor("#0a84ff"))
        self.assertEqual(shape.font_size, step_text_size(DEFAULT_TEXT_SIZE, 1))

    def test_ctrl_brackets_change_size_and_choice_is_remembered(self) -> None:
        self._click(100, 100)
        self._key(Qt.Key.Key_BracketLeft, Qt.KeyboardModifier.ControlModifier)
        self.service._box.editor.insertPlainText("small")
        self._key(Qt.Key.Key_Return)
        self._click(100, 300)
        self.service._box.editor.insertPlainText("again")
        self._key(Qt.Key.Key_Return)
        sizes = [shape.font_size for shape in self._shapes()]
        self.assertEqual(sizes, [step_text_size(DEFAULT_TEXT_SIZE, -1)] * 2)

    def test_done_and_cancel_buttons(self) -> None:
        self._click(100, 100)
        self.service._box.editor.insertPlainText("done")
        self.service._box.bar.done_button.click()
        self._click(100, 300)
        self.service._box.editor.insertPlainText("cancelled")
        self.service._box.bar.cancel_button.click()
        self.assertEqual([shape.text for shape in self._shapes()], ["done"])

    def test_clicking_existing_text_reopens_it_for_editing(self) -> None:
        self._click(100, 100)
        self.service._box.editor.insertPlainText("first")
        self._key(Qt.Key.Key_Return)
        original = self._shapes()[0]
        self._click(original.bounds().center().x(), original.bounds().center().y())
        self.assertTrue(self.service.is_editing())
        self.assertEqual(self.service._box.text(), "first")
        self.assertFalse(original.is_visible)
        self.assertEqual(self.service._box.text_top_left(), original.points[0])
        self.service._box.editor.insertPlainText(" edited")
        self.service._box.bar._color_buttons["#34c759"].click()
        self._key(Qt.Key.Key_Return)
        shapes = self._shapes()
        self.assertEqual([shape.text for shape in shapes], ["first edited"])
        self.assertEqual(QColor(shapes[0].stroke_color), QColor("#34c759"))
        self.assertEqual(shapes[0].points[0], original.points[0])
        self.bus.publish("drawing.undo")
        shapes = self._shapes()
        self.assertEqual([shape.text for shape in shapes], ["first"])
        self.assertTrue(shapes[0].is_visible)

    def test_cancelling_an_edit_keeps_the_original(self) -> None:
        self._click(100, 100)
        self.service._box.editor.insertPlainText("keep")
        self._key(Qt.Key.Key_Return)
        original = self._shapes()[0]
        self._click(original.bounds().center().x(), original.bounds().center().y())
        self.service._box.editor.selectAll()
        self.service._box.editor.insertPlainText("changed")
        self._key(Qt.Key.Key_Escape)
        self.assertEqual([shape.text for shape in self._shapes()], ["keep"])
        self.assertTrue(original.is_visible)

    def test_emptying_an_edited_text_deletes_it(self) -> None:
        self._click(100, 100)
        self.service._box.editor.insertPlainText("delete")
        self._key(Qt.Key.Key_Return)
        original = self._shapes()[0]
        self._click(original.bounds().center().x(), original.bounds().center().y())
        self.service._box.editor.clear()
        self._key(Qt.Key.Key_Return)
        self.assertEqual(self._shapes(), [])

    def test_undo_removes_committed_text(self) -> None:
        self._click(100, 100)
        self.service._box.editor.insertPlainText("undo me")
        self._key(Qt.Key.Key_Return)
        self.bus.publish("drawing.undo")
        self.assertEqual(self._shapes(), [])


class TextToolSettingsTests(unittest.TestCase):
    def _service(self, **overrides):
        from config.settings import TextToolSettings
        from ui.text_input import TextInputService

        values = dict(color="#0a84ff", font_size=56, bubble="oval", remember_last=True)
        values.update(overrides)
        bus = EventBus()
        controller = DrawingController(_drawing_settings("text"), EraserSettings(mode="object", size=20), bus)
        controller.start()
        service = TextInputService(bus, TextToolSettings(**values))
        service.start()
        self.addCleanup(service.stop)
        return bus, controller, service

    @staticmethod
    def _type_and_commit(bus, service, point: QPoint, text: str, change=None) -> None:
        bus.publish("drawing.pointer.down", event=PointerEvent(point, 1))
        if change is not None:
            change(service._box)
        service._box.editor.insertPlainText(text)
        service._box.commit()

    def test_new_text_starts_with_configured_defaults(self) -> None:
        bus, controller, service = self._service()
        self._type_and_commit(bus, service, QPoint(100, 100), "hi")
        shape = list(controller.document.shapes())[0]
        self.assertEqual(QColor(shape.stroke_color), QColor("#0a84ff"))
        self.assertEqual(shape.font_size, 56)
        self.assertEqual(shape.bubble, "oval")

    def test_without_remember_last_each_text_goes_back_to_defaults(self) -> None:
        bus, controller, service = self._service(remember_last=False)
        self._type_and_commit(
            bus, service, QPoint(100, 100), "changed", lambda box: (box.bar._color_buttons["#34c759"].click(), box.bar._bubble_buttons[""].click())
        )
        self._type_and_commit(bus, service, QPoint(100, 400), "default")
        first, second = list(controller.document.shapes())
        self.assertEqual(QColor(first.stroke_color), QColor("#34c759"))
        self.assertEqual(first.bubble, "")
        self.assertEqual(QColor(second.stroke_color), QColor("#0a84ff"))
        self.assertEqual(second.bubble, "oval")

    def test_with_remember_last_the_menu_choice_carries_over(self) -> None:
        bus, controller, service = self._service(remember_last=True)
        self._type_and_commit(
            bus, service, QPoint(100, 100), "changed", lambda box: box.bar._color_buttons["#34c759"].click()
        )
        self._type_and_commit(bus, service, QPoint(100, 400), "again")
        self.assertEqual(QColor(list(controller.document.shapes())[1].stroke_color), QColor("#34c759"))

    def test_saving_settings_resets_the_defaults(self) -> None:
        from types import SimpleNamespace

        from config.settings import TextToolSettings

        bus, controller, service = self._service()
        bus.publish(
            "settings.saved",
            settings=SimpleNamespace(text_tool=TextToolSettings("#ffffff", 20, "cloud", True)),
        )
        self._type_and_commit(bus, service, QPoint(100, 100), "x")
        shape = list(controller.document.shapes())[0]
        self.assertEqual((QColor(shape.stroke_color), shape.font_size, shape.bubble), (QColor("#ffffff"), 20, "cloud"))


class TextToolWiringTests(unittest.TestCase):
    def test_text_tool_is_on_the_toolbar_and_has_a_shortcut(self) -> None:
        from config.settings import DRAWING_SHORTCUT_DEFAULTS, Settings

        toolbar = (ROOT / "ui/drawing_toolbar.py").read_text(encoding="utf-8")
        shortcuts = (ROOT / "core/drawing_shortcuts.py").read_text(encoding="utf-8")
        self.assertIn('("text", "tool.text")', toolbar)
        self.assertIn('"tool_text": "text"', shortcuts)
        self.assertEqual(DRAWING_SHORTCUT_DEFAULTS["tool_text"], "9")
        settings = Settings.load(ROOT / "config" / "settings.ini")
        self.assertEqual(settings.drawing_shortcuts.keys["tool_text"], "9")


if __name__ == "__main__":
    unittest.main()
