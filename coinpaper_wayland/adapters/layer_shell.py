"""Layer Shell wallpaper adapter using the same render engine."""

from __future__ import annotations

import ctypes
import hashlib
import os
import shlex
import shutil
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


def helper_path() -> Path:
    source = HELPER_SOURCE.read_bytes()
    digest = hashlib.sha256(source).hexdigest()[:16]
    return BUILD_DIR / f"liblayershell_helper_{digest}.so"


def build_helper() -> Path:
    """Build the native Layer Shell helper explicitly before GUI startup."""
    output = helper_path()
    if output.is_file():
        return output
    if not HELPER_SOURCE.is_file():
        raise RuntimeError(f"Layer Shell helper source missing: {HELPER_SOURCE}")
    if shutil.which("pkg-config") is None:
        raise RuntimeError(
            "LayerShellQt helper build requires pkg-config and Qt6 "
            "development files"
        )
    BUILD_DIR.mkdir(parents=True, exist_ok=True)
    try:
        flags = subprocess.check_output(
            ["pkg-config", "--cflags", "--libs", "Qt6Gui", "Qt6Core"],
            text=True,
            timeout=15,
        )
    except (
        OSError,
        subprocess.CalledProcessError,
        subprocess.TimeoutExpired,
    ) as error:
        raise RuntimeError(
            "LayerShellQt build requires pkg-config and Qt6 development files: "
            f"{error}"
        ) from error
    compiler = os.environ.get("CXX", "g++")
    compiler_parts = shlex.split(compiler)
    if not compiler_parts or shutil.which(compiler_parts[0]) is None:
        raise RuntimeError(
            "LayerShellQt helper build requires a C++ compiler: "
            f"{compiler!r} not found"
        )
    temporary = tempfile.NamedTemporaryFile(
        prefix=".layershell-", suffix=".so", dir=BUILD_DIR, delete=False
    )
    temporary_path = Path(temporary.name)
    temporary.close()
    try:
        command = [
            *compiler_parts,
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
        try:
            result = subprocess.run(
                command,
                capture_output=True,
                text=True,
                check=False,
                timeout=60,
            )
        except subprocess.TimeoutExpired as error:
            raise RuntimeError(
                "LayerShellQt helper build timed out"
            ) from error
        if result.returncode != 0:
            raise RuntimeError(
                "LayerShellQt helper build failed: "
                + (result.stderr or result.stdout).strip()
            )
        if not temporary_path.is_file():
            raise RuntimeError("LayerShellQt helper build produced no library")
        os.replace(temporary_path, output)
    finally:
        if temporary_path.exists():
            temporary_path.unlink()
    return output


_build_helper = build_helper


class _Helper:
    def __init__(self) -> None:
        path = helper_path()
        if not path.is_file():
            raise RuntimeError(
                "Layer Shell native helper is not built; run "
                "`python3 -m coinpaper_wayland.prepare_helper` before "
                f"starting the GUI ({path})"
            )
        try:
            self._library = ctypes.CDLL(str(path))
        except OSError as error:
            raise RuntimeError(
                f"cannot load Layer Shell helper {path}: {error}"
            ) from error
        try:
            self._configure = self._library.coinpaper_layer_shell_configure
        except AttributeError as error:
            raise RuntimeError(
                f"Layer Shell helper has no configure symbol: {path}"
            ) from error
        self._configure.argtypes = [
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.c_char_p,
            ctypes.c_char_p,
        ]
        self._configure.restype = ctypes.c_int

    def configure(
        self,
        surface: QQuickView,
        screen: QScreen,
        scope: str,
        layer: str = "bottom",
    ) -> None:
        result = self._configure(
            ctypes.c_void_p(_cpp_pointer(surface)),
            ctypes.c_void_p(_cpp_pointer(screen)),
            scope.encode("utf-8"),
            layer.encode("utf-8"),
        )
        if result != 0:
            raise RuntimeError(
                f"LayerShellQt window configuration failed with code {result}"
            )


class LayerShellAdapter:
    """Attach the engine surface to a Wayland bottom wallpaper layer."""

    def __init__(
        self,
        engine: RenderEngine,
        *,
        scope: str = DEFAULT_SCOPE,
        screen: QScreen | None = None,
    ) -> None:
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
        fixed_screen = screen is not None
        screen = screen or surface.screen() or app.primaryScreen()
        if screen is None:
            raise RuntimeError("Wayland screen is unavailable")

        self._engine = engine
        self._surface: QQuickView | None = surface
        self._screen: QScreen | None = None
        self._screen_connection = None
        self._surface_connections: list[tuple[object, object]] = []
        self._scope = scope
        self._closed = False
        self._syncing = False
        self._shown = False
        self._fixed_screen = fixed_screen
        self._helper: _Helper | None = None
        original_screen = surface.screen()
        try:
            if surface.screen() is not screen:
                surface.setScreen(screen)
            self._helper = _Helper()
            self._helper.configure(surface, screen, scope)
            self._bind_screen(screen)
            self._connect(surface.widthChanged, self._on_surface_resized)
            self._connect(surface.heightChanged, self._on_surface_resized)
            self._connect(surface.screenChanged, self._on_window_screen_changed)
            self._sync_geometry()
        except Exception:
            self._disconnect_surface()
            self._disconnect_screen()
            try:
                if (
                    original_screen is not None
                    and original_screen is not screen
                    and shiboken6.isValid(original_screen)
                    and surface.screen() is not original_screen
                ):
                    surface.setScreen(original_screen)
            except RuntimeError:
                pass
            self._helper = None
            self._surface = None
            self._engine = None
            self._closed = True
            raise

    def _connect(self, signal, slot) -> None:
        signal.connect(slot)
        self._surface_connections.append((signal, slot))

    def _disconnect_surface(self) -> None:
        for signal, slot in self._surface_connections:
            try:
                signal.disconnect(slot)
            except (RuntimeError, TypeError):
                pass
        self._surface_connections.clear()

    def _disconnect_screen(self) -> None:
        screen = self._screen
        connection = self._screen_connection
        self._screen_connection = None
        if screen is not None and connection is not None and shiboken6.isValid(screen):
            try:
                screen.geometryChanged.disconnect(connection)
            except (RuntimeError, TypeError):
                pass
        self._screen = None

    def _bind_screen(self, screen: QScreen | None) -> None:
        if screen is self._screen:
            return
        self._disconnect_screen()
        if screen is None or not shiboken6.isValid(screen):
            return
        self._screen = screen
        self._screen_connection = self._on_screen_geometry_changed
        screen.geometryChanged.connect(self._screen_connection)

    def _on_surface_resized(self, *args) -> None:
        self._sync_geometry()

    def _on_screen_geometry_changed(self, *args) -> None:
        self._sync_geometry()

    def _on_window_screen_changed(self, screen: QScreen | None) -> None:
        if self._fixed_screen:
            return
        self._bind_screen(screen)
        self._sync_geometry()

    def _sync_geometry(self) -> None:
        if self._closed or self._syncing:
            return
        surface = self._engine.surface
        if surface is None:
            return
        screen = self._screen
        if screen is None or not shiboken6.isValid(screen):
            if self._fixed_screen:
                self._disconnect_screen()
                return
            candidate = surface.screen()
            if candidate is not None and shiboken6.isValid(candidate):
                self._bind_screen(candidate)
                screen = self._screen
        if screen is None or not shiboken6.isValid(screen):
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
        if (
            self._closed
            or self._surface is None
            or not shiboken6.isValid(self._surface)
        ):
            raise RuntimeError("LayerShellAdapter is closed")
        self._sync_geometry()
        self._surface.show()
        self._shown = True

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._shown = False
        self._disconnect_surface()
        self._disconnect_screen()
        engine = self._engine
        try:
            surface = engine.surface if engine is not None else None
            if surface is not None:
                surface.close()
        finally:
            self._surface = None
            self._engine = None
            self._helper = None

    @property
    def screen(self) -> QScreen | None:
        return self._screen

    @property
    def closed(self) -> bool:
        return self._closed

    @property
    def dismissed(self) -> bool:
        return bool(
            self._shown
            and not self._closed
            and self._surface is not None
            and shiboken6.isValid(self._surface)
            and not self._surface.isVisible()
        )
