from __future__ import annotations

import os
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPointF
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

from config.settings import CursorLensSettings, Settings, SpotlightSettings
from spotlight.geometry import intersect_rect, lens_source_rect, lens_target_rect
from spotlight.window import CursorCircleWindow


ROOT = Path(__file__).resolve().parents[1]
_APP = QApplication.instance() or QApplication([])


def _lens_settings(**overrides) -> CursorLensSettings:
    values = dict(enabled=True, scale=2.0, radius=100, border_color="#ffcc00", border_width=3, wheel_step=0.25)
    values.update(overrides)
    return CursorLensSettings(**values)


def _spotlight_settings(**overrides) -> SpotlightSettings:
    values = dict(enabled=True, radius=100, dim_percent=40, softness=18, border_color="#ffffff", border_width=0)
    values.update(overrides)
    return SpotlightSettings(**values)


def _render(window: CursorCircleWindow) -> QImage:
    window.resize(300, 300)
    window._cursor = QPointF(150, 150)
    image = QImage(300, 300, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(0)
    window.render(image)
    return image


class SpotlightGeometryTests(unittest.TestCase):
    def test_source_rect_is_centered_on_cursor_and_shrinks_with_scale(self) -> None:
        self.assertEqual(lens_source_rect(500, 300, 100, 2.0), (450, 250, 100, 100))
        self.assertEqual(lens_source_rect(500, 300, 100, 4.0), (475, 275, 50, 50))

    def test_scale_below_one_is_treated_as_one(self) -> None:
        self.assertEqual(lens_source_rect(10, 10, 50, 0.5), (-40, -40, 100, 100))

    def test_target_rect_fills_lens_when_not_clipped(self) -> None:
        source = lens_source_rect(500, 300, 100, 2.0)
        self.assertEqual(lens_target_rect(source, 500, 300, 2.0), (400, 200, 200, 200))

    def test_edge_clipped_source_keeps_cursor_point_aligned(self) -> None:
        source = lens_source_rect(20, 20, 100, 2.0)
        clipped = intersect_rect(source, (0, 0, 1920, 1080))
        self.assertEqual(clipped, (0, 0, 70, 70))
        # Screen point (0, 0) is 20px left/up of the cursor, so 40px at 2x.
        self.assertEqual(lens_target_rect(clipped, 20, 20, 2.0), (-20, -20, 140, 140))

    def test_intersection_outside_bounds_is_none(self) -> None:
        self.assertIsNone(intersect_rect((-200, -200, 50, 50), (0, 0, 100, 100)))


class CursorCircleWindowTests(unittest.TestCase):
    def test_lens_scale_and_radius_are_clamped(self) -> None:
        window = CursorCircleWindow(_lens_settings(wheel_step=1.0), magnify=True)
        window.adjust_scale(100)
        self.assertEqual(window.scale, CursorCircleWindow.MAX_SCALE)
        window.adjust_scale(-100)
        self.assertEqual(window.scale, CursorCircleWindow.MIN_SCALE)
        window.adjust_radius(-100)
        self.assertEqual(window.radius, CursorCircleWindow.MIN_RADIUS)
        window.adjust_radius(100)
        self.assertEqual(window.radius, CursorCircleWindow.MAX_RADIUS)

    def test_spotlight_never_magnifies(self) -> None:
        window = CursorCircleWindow(_spotlight_settings(), magnify=False)
        window.adjust_scale(4)
        self.assertEqual(window.scale, 1.0)

    def test_lens_leaves_outside_untouched(self) -> None:
        image = _render(CursorCircleWindow(_lens_settings(radius=50, border_width=0), magnify=True))
        self.assertEqual(image.pixelColor(10, 10).alpha(), 0)
        # Nothing was grabbed offscreen, so the lens is painted opaque black.
        self.assertEqual(image.pixelColor(150, 150).alpha(), 255)

    def test_spotlight_darkens_outside_and_keeps_center_bright(self) -> None:
        image = _render(CursorCircleWindow(_spotlight_settings(radius=50, dim_percent=40), magnify=False))
        self.assertEqual(image.pixelColor(10, 10).alpha(), round(40 * 255 / 100))
        self.assertEqual(image.pixelColor(150, 150).alpha(), 0)
        self.assertEqual(image.pixelColor(150, 115).alpha(), 0)

    def test_spotlight_softness_controls_the_edge(self) -> None:
        hard = _render(CursorCircleWindow(_spotlight_settings(radius=50, dim_percent=40, softness=0), magnify=False))
        soft = _render(CursorCircleWindow(_spotlight_settings(radius=50, dim_percent=40, softness=60), magnify=False))
        # 40 px from the center: still fully bright with a hard edge, already
        # shading in with a soft one.
        self.assertEqual(hard.pixelColor(190, 150).alpha(), 0)
        self.assertGreater(soft.pixelColor(190, 150).alpha(), 0)

    def test_spotlight_with_zero_dim_paints_nothing(self) -> None:
        image = _render(CursorCircleWindow(_spotlight_settings(dim_percent=0), magnify=False))
        self.assertEqual(image.pixelColor(10, 10).alpha(), 0)


class SpotlightWiringTests(unittest.TestCase):
    def test_defaults_load_from_bundled_settings(self) -> None:
        settings = Settings.load(ROOT / "config" / "settings.ini")
        self.assertTrue(settings.cursor_lens.enabled)
        self.assertEqual(settings.cursor_lens.scale, 2.0)
        self.assertEqual(settings.cursor_lens.radius, 140)
        self.assertTrue(settings.spotlight.enabled)
        self.assertEqual(settings.spotlight.dim_percent, 35)
        self.assertEqual(settings.spotlight.softness, 18)
        self.assertEqual(settings.text_tool.font_size, 32)
        self.assertEqual(settings.text_tool.bubble, "")
        self.assertTrue(settings.text_tool.remember_last)
        self.assertEqual(settings.command_mode.keys["toggle_cursor_lens"], "H")
        self.assertEqual(settings.command_mode.keys["toggle_spotlight"], "U")

    def test_command_is_wired(self) -> None:
        commands = (ROOT / "application/commands.py").read_text(encoding="utf-8")
        controller = (ROOT / "core/app_controller.py").read_text(encoding="utf-8")
        command_mode = (ROOT / "core/command_mode.py").read_text(encoding="utf-8")
        self.assertIn('TOGGLE_CURSOR_LENS = "cursor_lens.toggle"', commands)
        self.assertIn('TOGGLE_SPOTLIGHT = "spotlight.toggle"', commands)
        self.assertIn('"cursor_lens.toggle"', controller)
        self.assertIn('"spotlight.toggle"', controller)
        self.assertIn('"toggle_cursor_lens": CommandId.TOGGLE_CURSOR_LENS', command_mode)
        self.assertIn('"toggle_spotlight": CommandId.TOGGLE_SPOTLIGHT', command_mode)


if __name__ == "__main__":
    unittest.main()
