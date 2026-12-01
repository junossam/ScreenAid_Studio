from __future__ import annotations

import unittest
from pathlib import Path
from unittest import mock

from application.state_store import ApplicationStateStore
from core.app_controller import AppController

ROOT = Path(__file__).resolve().parents[1]

SERVICES = (
    "drawing_shortcuts",
    "command_mode",
    "hotkeys",
    "mouse",
    "text_input",
    "drawing_toolbar",
    "toolbar_position_store",
    "settings_window",
    "live_view",
    "live_zoom",
    "spotlight",
    "cursor_lens",
    "magnifier",
    "pinned",
    "capture",
    "tray",
)


def _controller() -> AppController:
    controller = AppController.__new__(AppController)
    controller.container = mock.Mock()
    controller.state_store = ApplicationStateStore()
    controller.state_store.set_running(True)
    controller._stopped = False
    return controller


class AppControllerShutdownTest(unittest.TestCase):
    def test_failing_service_does_not_skip_remaining_cleanup(self) -> None:
        controller = _controller()
        controller.container.hotkeys.stop.side_effect = RuntimeError("boom")
        controller.container.capture.stop.side_effect = OSError("boom")

        with mock.patch("core.app_controller.QCoreApplication") as qt_app:
            controller.stop()

        for name in SERVICES:
            getattr(controller.container, name).stop.assert_called_once_with()
        controller.container.overlay.close.assert_called_once_with()
        self.assertFalse(controller.state_store.state.is_running)
        qt_app.quit.assert_called_once_with()

    def test_stop_is_idempotent(self) -> None:
        controller = _controller()

        with mock.patch("core.app_controller.QCoreApplication") as qt_app:
            controller.stop()
            controller.stop()

        controller.container.mouse.stop.assert_called_once_with()
        qt_app.quit.assert_called_once_with()

    def test_input_hooks_are_released_first(self) -> None:
        names = [name for name, _ in _controller()._shutdown_steps()]
        self.assertEqual(names[:4], ["drawing_shortcuts", "command_mode", "hotkeys", "mouse"])

    def test_stop_is_connected_to_about_to_quit(self) -> None:
        source = (ROOT / "core/app_controller.py").read_text(encoding="utf-8")
        self.assertIn("app.aboutToQuit.connect(self.stop)", source)


if __name__ == "__main__":
    unittest.main()
