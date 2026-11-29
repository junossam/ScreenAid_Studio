from __future__ import annotations

import os
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPointF
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

from config.settings import Settings, SpotlightSettings
from spotlight.geometry import intersect_rect, lens_source_rect, lens_target_rect
from spotlight.window import SpotlightLensWindow


ROOT = Path(__file__).resolve().parents[1]
_APP = QApplication.instance() or QApplication([])


def _settings(**overrides) -> SpotlightSettings:
    values = dict(
        enabled=True,
        scale=2.0,
        radius=100,
        dim_opacity=120,
        border_color="#ffcc00",
        border_width=3,
        wheel_step=0.25,
    )
    values.update(overrides)
    return SpotlightSettings(**values)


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


class SpotlightWindowTests(unittest.TestCase):
    def test_scale_and_radius_are_clamped(self) -> None:
        window = SpotlightLensWindow(_settings(scale=2.0, radius=100, wheel_step=1.0))
        window.adjust_scale(100)
        self.assertEqual(window.scale, SpotlightLensWindow.MAX_SCALE)
        window.adjust_scale(-100)
        self.assertEqual(window.scale, SpotlightLensWindow.MIN_SCALE)
        window.adjust_radius(-100)
        self.assertEqual(window.radius, SpotlightLensWindow.MIN_RADIUS)
        window.adjust_radius(100)
        self.assertEqual(window.radius, SpotlightLensWindow.MAX_RADIUS)

    def test_paint_dims_outside_and_keeps_lens_clear(self) -> None:
        window = SpotlightLensWindow(_settings(radius=50, dim_opacity=200, border_width=0))
        window.resize(300, 300)
        window._cursor = QPointF(150, 150)
        image = QImage(300, 300, QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(0)
        window.render(image)
        self.assertEqual(image.pixelColor(10, 10).alpha(), 200)
        # Inside the lens nothing was grabbed, so it is painted opaque black.
        self.assertEqual(image.pixelColor(150, 150).alpha(), 255)


class SpotlightWiringTests(unittest.TestCase):
    def test_defaults_load_from_bundled_settings(self) -> None:
        settings = Settings.load(ROOT / "config" / "settings.ini")
        self.assertTrue(settings.spotlight.enabled)
        self.assertEqual(settings.spotlight.scale, 2.0)
        self.assertEqual(settings.spotlight.radius, 140)
        self.assertEqual(settings.command_mode.keys["toggle_spotlight"], "H")

    def test_command_is_wired(self) -> None:
        commands = (ROOT / "application/commands.py").read_text(encoding="utf-8")
        controller = (ROOT / "core/app_controller.py").read_text(encoding="utf-8")
        command_mode = (ROOT / "core/command_mode.py").read_text(encoding="utf-8")
        self.assertIn('TOGGLE_SPOTLIGHT = "spotlight.toggle"', commands)
        self.assertIn('"spotlight.toggle"', controller)
        self.assertIn('"toggle_spotlight": CommandId.TOGGLE_SPOTLIGHT', command_mode)


if __name__ == "__main__":
    unittest.main()
