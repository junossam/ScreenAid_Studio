from __future__ import annotations

import ctypes

from PySide6.QtCore import QPointF, QRect, QRectF, QTimer, Qt
from PySide6.QtGui import QColor, QCursor, QGuiApplication, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QWidget

from config.settings import SpotlightSettings
from core.event_bus import Event, EventBus, Subscription
from core.service import Service
from spotlight.geometry import clamp, intersect_rect, lens_source_rect, lens_target_rect


class SpotlightLensWindow(QWidget):
    """Click-through overlay covering the monitor under the cursor.

    It dims everything except a round lens around the cursor and paints a
    live, magnified view of the screen inside that lens. The window is
    excluded from screen capture (WDA_EXCLUDEFROMCAPTURE), so grabbing the
    screen every frame returns the real desktop underneath rather than the
    lens itself. The real system cursor is left visible at the lens center
    and stays the accurate click target.
    """

    FRAME_MS = 16
    MIN_SCALE = 1.0
    MAX_SCALE = 8.0
    MIN_RADIUS = 40
    MAX_RADIUS = 600

    def __init__(self, settings: SpotlightSettings) -> None:
        super().__init__()
        self.settings = settings
        self.scale = self._clamp_scale(settings.scale)
        self.radius = self._clamp_radius(settings.radius)
        self._screen_rect = QRect()
        self._cursor = QPointF()
        self._lens_pixmap = QPixmap()
        self._lens_source = QRectF()
        self._timer = QTimer(self)
        self._timer.setInterval(self.FRAME_MS)
        self._timer.timeout.connect(self._tick)
        self._setup_window()

    def open_at_cursor(self) -> None:
        self.scale = self._clamp_scale(self.settings.scale)
        self.radius = self._clamp_radius(self.settings.radius)
        self._move_to_screen_at(QCursor.pos())
        self.show()
        self._apply_native_styles()
        self._tick()
        self._timer.start()

    def close_lens(self) -> None:
        self._timer.stop()
        self._lens_pixmap = QPixmap()
        self.hide()

    def adjust_scale(self, steps: float) -> None:
        self.scale = self._clamp_scale(self.scale + steps * self.settings.wheel_step)
        self._tick()

    def adjust_radius(self, steps: float) -> None:
        self.radius = self._clamp_radius(self.radius + steps * 20)
        self.update()
        self._tick()

    def apply_settings(self, settings: SpotlightSettings) -> None:
        self.settings = settings
        self.scale = self._clamp_scale(settings.scale)
        self.radius = self._clamp_radius(settings.radius)
        self.update()

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        center = self._cursor
        radius = float(self.radius)
        lens = QPainterPath()
        lens.addEllipse(center, radius, radius)

        dim = max(0, min(255, self.settings.dim_opacity))
        if dim:
            shade = QPainterPath()
            shade.setFillRule(Qt.FillRule.OddEvenFill)
            shade.addRect(QRectF(self.rect()))
            shade.addEllipse(center, radius, radius)
            painter.fillPath(shade, QColor(0, 0, 0, dim))

        painter.save()
        painter.setClipPath(lens)
        painter.fillPath(lens, QColor(0, 0, 0, 255))
        if not self._lens_pixmap.isNull() and not self._lens_source.isNull():
            source = self._lens_source
            x, y, w, h = lens_target_rect(
                (source.x(), source.y(), source.width(), source.height()),
                center.x(),
                center.y(),
                self.scale,
            )
            painter.drawPixmap(QRectF(x, y, w, h), self._lens_pixmap, QRectF(self._lens_pixmap.rect()))
        painter.restore()

        border_width = max(0, self.settings.border_width)
        if border_width:
            painter.setBrush(Qt.BrushStyle.NoBrush)
            halo = QColor(0, 0, 0, 120)
            painter.setPen(QPen(halo, border_width + 2))
            painter.drawEllipse(center, radius + border_width / 2, radius + border_width / 2)
            painter.setPen(QPen(QColor(self.settings.border_color), border_width))
            painter.drawEllipse(center, radius, radius)

    def _setup_window(self) -> None:
        self.setWindowFlag(Qt.WindowType.FramelessWindowHint, True)
        self.setWindowFlag(Qt.WindowType.Tool, True)
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)
        self.setWindowFlag(Qt.WindowType.WindowDoesNotAcceptFocus, True)
        self.setWindowFlag(Qt.WindowType.WindowTransparentForInput, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)

    def _apply_native_styles(self) -> None:
        try:
            from utils.winapi import set_click_through, set_exclude_from_capture
        except (AttributeError, OSError, ImportError):
            return
        hwnd = int(self.winId())
        set_click_through(hwnd, True)
        set_exclude_from_capture(hwnd, True)

    def _move_to_screen_at(self, cursor) -> None:
        screen = QGuiApplication.screenAt(cursor) or QGuiApplication.primaryScreen()
        if screen is None:
            return
        geometry = screen.geometry()
        if geometry != self._screen_rect:
            self._screen_rect = geometry
            self.setGeometry(geometry)

    def _tick(self) -> None:
        if not self.isVisible():
            return
        global_cursor = QCursor.pos()
        if not self._screen_rect.contains(global_cursor):
            self._move_to_screen_at(global_cursor)
            self._apply_native_styles()
        previous = self._lens_bounds()
        local = global_cursor - self._screen_rect.topLeft()
        self._cursor = QPointF(local)
        self._grab_lens_source()
        self.update(previous.united(self._lens_bounds()))

    def _grab_lens_source(self) -> None:
        screen = QGuiApplication.screenAt(self._screen_rect.center()) or QGuiApplication.primaryScreen()
        if screen is None:
            return
        source = lens_source_rect(self._cursor.x(), self._cursor.y(), self.radius, self.scale)
        clipped = intersect_rect(source, (0, 0, self._screen_rect.width(), self._screen_rect.height()))
        if clipped is None:
            self._lens_pixmap = QPixmap()
            self._lens_source = QRectF()
            return
        rect = QRectF(*clipped).toAlignedRect()
        self._lens_source = QRectF(rect)
        self._lens_pixmap = screen.grabWindow(0, rect.x(), rect.y(), rect.width(), rect.height())

    def _lens_bounds(self) -> QRect:
        margin = self.radius + max(0, self.settings.border_width) + 4
        center = self._cursor.toPoint()
        return QRect(center.x() - margin, center.y() - margin, margin * 2, margin * 2)

    @classmethod
    def _clamp_scale(cls, value: float) -> float:
        return clamp(float(value), cls.MIN_SCALE, cls.MAX_SCALE)

    @classmethod
    def _clamp_radius(cls, value: float) -> int:
        return int(clamp(float(value), cls.MIN_RADIUS, cls.MAX_RADIUS))


class SpotlightLensService(Service):
    """Toggles the round spotlight lens.

    While the lens is on, low-level hooks (Windows only) give it its own
    controls without stealing normal input: Esc closes it, Ctrl + wheel
    changes the zoom and Ctrl + Shift + wheel changes the lens size. Plain
    wheel scrolling and every other key pass through untouched. (Ctrl rather
    than Alt, because releasing Alt on its own focuses the menu bar of the
    app underneath.)
    """

    def __init__(self, settings: SpotlightSettings, bus: EventBus) -> None:
        self.settings = settings
        self.bus = bus
        self._window: SpotlightLensWindow | None = None
        self._subscriptions: list[Subscription] = []
        self._mouse_hook = None
        self._keyboard_hook = None
        self._mouse_proc = None
        self._keyboard_proc = None

    def start(self) -> None:
        if self._subscriptions:
            return
        if self._window is None:
            self._window = SpotlightLensWindow(self.settings)
        self._subscriptions = [
            self.bus.subscribe("spotlight.toggle", self._toggle),
            self.bus.subscribe("spotlight.close", lambda _event: self._deactivate()),
            self.bus.subscribe("settings.saved", self._settings_saved),
            self.bus.subscribe("app.pause.changed", self._pause_changed),
        ]

    def stop(self) -> None:
        for subscription in self._subscriptions:
            self.bus.unsubscribe(subscription)
        self._subscriptions.clear()
        self._deactivate()
        if self._window is not None:
            self._window.close()

    def is_active(self) -> bool:
        return self._window is not None and self._window.isVisible()

    def _toggle(self, _event: Event) -> None:
        if not self.settings.enabled or self._window is None:
            return
        if self._window.isVisible():
            self._deactivate()
        else:
            self._window.open_at_cursor()
            self._install_hooks()

    def _deactivate(self) -> None:
        self._remove_hooks()
        if self._window is not None and self._window.isVisible():
            self._window.close_lens()

    def _settings_saved(self, event: Event) -> None:
        settings = event.payload.get("settings")
        if settings is None:
            return
        self.settings = settings.spotlight
        if self._window is not None:
            self._window.apply_settings(self.settings)
        if not self.settings.enabled:
            self._deactivate()

    def _pause_changed(self, event: Event) -> None:
        if bool(event.payload.get("paused", False)):
            self._deactivate()

    def _install_hooks(self) -> None:
        if self._mouse_hook or self._keyboard_hook:
            return
        try:
            from utils import winapi
        except (AttributeError, OSError, ImportError):
            return
        self._mouse_proc = winapi.LowLevelMouseProc(self._mouse_callback)
        self._keyboard_proc = winapi.LowLevelKeyboardProc(self._keyboard_callback)
        self._mouse_hook = winapi.user32.SetWindowsHookExW(winapi.WH_MOUSE_LL, self._mouse_proc, None, 0)
        self._keyboard_hook = winapi.user32.SetWindowsHookExW(winapi.WH_KEYBOARD_LL, self._keyboard_proc, None, 0)

    def _remove_hooks(self) -> None:
        if not (self._mouse_hook or self._keyboard_hook):
            return
        from utils import winapi

        if self._mouse_hook:
            winapi.user32.UnhookWindowsHookEx(self._mouse_hook)
            self._mouse_hook = None
        if self._keyboard_hook:
            winapi.user32.UnhookWindowsHookEx(self._keyboard_hook)
            self._keyboard_hook = None

    def _mouse_callback(self, code: int, wparam: int, lparam: int) -> int:
        from utils import winapi

        if code == winapi.HC_ACTION and wparam == winapi.WM_MOUSEWHEEL and self._window is not None:
            if winapi.key_down(winapi.VK_CONTROL):
                data = ctypes.cast(lparam, ctypes.POINTER(winapi.MSLLHOOKSTRUCT)).contents
                steps = winapi.signed_hiword(data.mouseData) / 120
                if steps:
                    if winapi.key_down(winapi.VK_SHIFT):
                        QTimer.singleShot(0, lambda: self._window and self._window.adjust_radius(steps))
                    else:
                        QTimer.singleShot(0, lambda: self._window and self._window.adjust_scale(steps))
                    return 1
        return winapi.user32.CallNextHookEx(self._mouse_hook, code, wparam, lparam)

    def _keyboard_callback(self, code: int, wparam: int, lparam: int) -> int:
        from utils import winapi

        if code == winapi.HC_ACTION and wparam in (winapi.WM_KEYDOWN, winapi.WM_SYSKEYDOWN):
            data = ctypes.cast(lparam, ctypes.POINTER(winapi.KBDLLHOOKSTRUCT)).contents
            if data.vkCode == winapi.VK_ESCAPE:
                QTimer.singleShot(0, self._deactivate)
                return 1
        return winapi.user32.CallNextHookEx(self._keyboard_hook, code, wparam, lparam)
