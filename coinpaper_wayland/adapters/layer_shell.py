"""Layer Shell background adapter using the same render engine."""

from __future__ import annotations

import ctypes
import hashlib
import os
import shlex
import subprocess
import tempfile
from pathlib import Path

import shiboken6
from PySide6.QtGui import QGuiApplication, QScreen
from PySide6.QtQuick import QQuickView

from ..engine import RenderEngine

PROJECT_ROOT = Path(__file__).resolve().parents[2]
HELPER_SOURCE = Path(__file__).resolve().parents[1] / "native" / "layershell_helper.cpp"
BUILD_DIR = PROJECT_ROOT / ".local" / "coinpaper-wayland"
DEFAULT_SCOPE = "coinpaper-wayland-w2"


def _cpp_pointer(obj: object) -> int:
    pointers = shiboken6.getCppPointer(obj)
    if not pointers:
        raise RuntimeError("cannot obtain C++ pointer")
    return int(pointers[0])


def _build_helper() -> Path:
    source = HELPER_SOURCE.read_bytes()
    digest = hashlib.sha256(source).hexdigest()[:16]
    output = BUILD_DIR / f"liblayershell_helper_{digest}.so"
    if output.is_file():
        return output
    BUILD_DIR.mkdir(parents=True, exist_ok=True)
    try:
        flags = subprocess.check_output(
            ["pkg-config", "--cflags", "--libs", "Qt6Gui", "Qt6Core"],
            text=True,
        )
    except (OSError, subprocess.CalledProcessError) as error:
        raise RuntimeError(
            "LayerShellQt build requires pkg-config and Qt6 development files: "
            f"{error}"
        ) from error
    compiler = os.environ.get("CXX", "g++")
    temporary = tempfile.NamedTemporaryFile(
        prefix=".layershell-", suffix=".so", dir=BUILD_DIR, delete=False
    )
    temporary_path = Path(temporary.name)
    temporary.close()
    try:
        command = [
            compiler,
            "-shared",
            "-fPIC",
            "-O2",
            "-std=c++17",
            str(HELPER_SOURCE),
            "-o",
            str(temporary_path),
            "-lLayerShellQtInterface",
            *shlex.split(flags),
        ]
        result = subprocess.run(
            command, capture_output=True, text=True, check=False
        )
        if result.returncode != 0:
            raise RuntimeError(
                "LayerShellQt helper build failed: "
                + (result.stderr or result.stdout).strip()
            )
        os.replace(temporary_path, output)
    finally:
        if temporary_path.exists():
            temporary_path.unlink()
    return output


class _Helper:
    def __init__(self) -> None:
        self._library = ctypes.CDLL(str(_build_helper()))
        self._configure = self._library.coinpaper_layer_shell_configure
        self._configure.argtypes = [
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.c_char_p,
        ]
        self._configure.restype = ctypes.c_int

    def configure(self, surface: QQuickView, screen: QScreen, scope: str) -> None:
        result = self._configure(
            ctypes.c_void_p(_cpp_pointer(surface)),
            ctypes.c_void_p(_cpp_pointer(screen)),
            scope.encode("utf-8"),
        )
        if result != 0:
            raise RuntimeError(
                f"LayerShellQt window configuration failed with code {result}"
            )


class LayerShellAdapter:
    """Attach the engine surface to a Wayland background layer."""

    def __init__(self, engine: RenderEngine, *, scope: str = DEFAULT_SCOPE) -> None:
        app = QGuiApplication.instance()
        if app is None:
            raise RuntimeError("LayerShellAdapter requires QGuiApplication")
        if app.platformName() != "wayland":
            raise RuntimeError(
                "LayerShellAdapter requires QT_QPA_PLATFORM=wayland; "
                f"got {app.platformName()}"
            )
        surface = engine.surface
        if surface is None:
            raise RuntimeError("RenderEngine has been released")
        screen = surface.screen() or app.primaryScreen()
        if screen is None:
            raise RuntimeError("Wayland screen is unavailable")

        self._engine = engine
        self._surface: QQuickView | None = surface
        self._screen: QScreen | None = screen
        self._scope = scope
        self._closed = False
        self._syncing = False

        self._helper = _Helper()
        self._helper.configure(surface, screen, scope)
        self._sync_geometry()
        surface.widthChanged.connect(self._on_surface_resized)
        surface.heightChanged.connect(self._on_surface_resized)
        surface.screenChanged.connect(self._on_screen_changed)
        screen.geometryChanged.connect(self._on_screen_changed)

    def _on_surface_resized(self, *args) -> None:
        self._sync_geometry()

    def _on_screen_changed(self, *args) -> None:
        self._sync_geometry()

    def _sync_geometry(self) -> None:
        if self._closed or self._syncing:
            return
        surface = self._engine.surface
        if surface is None:
            return
        screen = surface.screen() or self._screen
        if screen is None:
            return
        width = float(screen.size().width())
        height = float(screen.size().height())
        if width <= 0 or height <= 0:
            return
        state = self._engine.state()
        if state.get("released"):
            return
        # Qt Wayland applies the output device pixel ratio to the buffer.
        # Passing scale 1.0 avoids applying a second scene-level scale.
        if (
            state.get("logical_width") != width
            or state.get("logical_height") != height
            or state.get("output_scale") != 1.0
        ):
            self._syncing = True
            try:
                self._engine.resize(width, height, 1.0)
            finally:
                self._syncing = False

    def sync_geometry(self) -> None:
        """Synchronize engine logical geometry with the current screen."""
        self._sync_geometry()

    def show(self) -> None:
        if self._closed or self._surface is None:
            raise RuntimeError("LayerShellAdapter is closed")
        self._sync_geometry()
        self._surface.show()

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        surface = self._engine.surface
        if surface is not None:
            surface.close()
        self._surface = None
        self._screen = None
