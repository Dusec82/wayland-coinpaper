"""Isolated offscreen test adapter for W1."""

from __future__ import annotations

import time

from PySide6.QtGui import QGuiApplication, QImage

from ..engine import RenderEngine


class OffscreenAdapter:
    """Shows the engine surface on an isolated offscreen/display stand."""

    def __init__(self, engine: RenderEngine) -> None:
        self._engine = engine

    def show(self) -> None:
        surface = self._engine.surface
        if surface is None:
            raise RuntimeError("RenderEngine has been released")
        surface.show()

    def wait(self, milliseconds: float) -> None:
        app = QGuiApplication.instance()
        if app is None:
            raise RuntimeError("QGuiApplication is not running")
        deadline = time.monotonic() + milliseconds / 1000.0
        while True:
            app.processEvents()
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            time.sleep(min(0.005, remaining))

    def capture(self) -> QImage:
        surface = self._engine.surface
        if surface is None:
            raise RuntimeError("RenderEngine has been released")
        image = surface.grabWindow()
        if image.isNull():
            raise RuntimeError("offscreen frame capture returned a null image")
        return image

    def close(self) -> None:
        surface = self._engine.surface
        if surface is not None:
            surface.close()
