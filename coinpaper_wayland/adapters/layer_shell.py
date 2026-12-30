"""Layer Shell wallpaper adapter using the same render engine."""

from __future__ import annotations

import ctypes
import hashlib
import os
import shlex
import shutil
import stat
import subprocess
import tempfile
from pathlib import Path

import shiboken6
from PySide6.QtGui import QGuiApplication, QScreen
from PySide6.QtQuick import QQuickView

from .. import helper_arch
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


def _file_type_name(mode: int) -> str:
    if stat.S_ISFIFO(mode):
        return "FIFO"
    if stat.S_ISDIR(mode):
        return "directory"
    if stat.S_ISSOCK(mode):
        return "socket"
    if stat.S_ISCHR(mode):
        return "character device"
    if stat.S_ISBLK(mode):
        return "block device"
    return f"mode {mode:#o}"


def _trusted_cache_parts() -> tuple[str, ...]:
    """Return cache path components below the trusted project root."""
    root = Path(PROJECT_ROOT)
    cache_dir = Path(BUILD_DIR)
    try:
        relative = cache_dir.relative_to(root)
    except ValueError:
        raise RuntimeError(
            f"refusing to use Layer Shell helper build directory "
            f"{cache_dir}: outside trusted project root {root}"
        ) from None
    parts = relative.parts
    if not parts or any(part in ("", ".", "..") for part in parts):
        raise RuntimeError(
            f"refusing to use Layer Shell helper build directory "
            f"{cache_dir}: invalid path relative to trusted project root "
            f"{root}"
        )
    return parts


def _validate_cache_directory(*, create: bool) -> bool:
    """Validate every cache path component from PROJECT_ROOT to BUILD_DIR.

    Only components strictly below PROJECT_ROOT are inspected, so symlinks in
    external ancestors of the project root remain allowed. Existing symlinks
    (including broken ones) and non-directory components are rejected without
    deleting or replacing them. When ``create`` is true, missing components
    are created one by one inside the trusted root and revalidated.
    """
    root = Path(PROJECT_ROOT)
    current = root
    for part in _trusted_cache_parts():
        current = current / part
        try:
            info = os.lstat(current)
        except FileNotFoundError:
            if not create:
                return False
            try:
                os.mkdir(current)
            except FileExistsError:
                pass
            except OSError as error:
                raise RuntimeError(
                    f"cannot create Layer Shell helper build directory "
                    f"{current}: {error}"
                ) from error
            try:
                info = os.lstat(current)
            except OSError as error:
                raise RuntimeError(
                    f"cannot inspect Layer Shell helper build directory "
                    f"{current}: {error}"
                ) from error
        except OSError as error:
            raise RuntimeError(
                f"cannot inspect Layer Shell helper build directory "
                f"{current}: {error}"
            ) from error
        if stat.S_ISLNK(info.st_mode):
            kind = (
                "broken symbolic link"
                if not os.path.exists(current)
                else "symbolic link"
            )
            raise RuntimeError(
                f"refusing to use Layer Shell helper build directory "
                f"{current}: {kind}"
            )
        if not stat.S_ISDIR(info.st_mode):
            raise RuntimeError(
                f"refusing to use Layer Shell helper build directory "
                f"{current}: not a directory "
                f"({_file_type_name(info.st_mode)})"
            )
    return True


def _inspect_build_directory() -> bool:
    """Validate an existing build directory without altering it."""
    return _validate_cache_directory(create=False)


def _ensure_build_directory() -> None:
    if not _validate_cache_directory(create=True):
        raise RuntimeError(
            f"Layer Shell helper build directory was not created: "
            f"{BUILD_DIR}"
        )


def _validate_helper_object(
    path: Path,
    *,
    missing_ok: bool,
    label: str = "Layer Shell helper",
) -> str | None:
    """Validate an existing helper object without loading or modifying it."""
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        if missing_ok:
            return None
        raise RuntimeError(f"{label} is not built: {path}") from None
    except OSError as error:
        raise RuntimeError(
            f"cannot inspect {label} {path}: {error}"
        ) from error
    if stat.S_ISLNK(info.st_mode):
        kind = (
            "broken symbolic link"
            if not os.path.exists(path)
            else "symbolic link"
        )
        raise RuntimeError(
            f"refusing to use {label} {path}: {kind}"
        )
    if not stat.S_ISREG(info.st_mode):
        raise RuntimeError(
            f"refusing to use {label} {path}: not a regular file "
            f"({_file_type_name(info.st_mode)})"
        )
    try:
        actual = helper_arch.read_helper_arch(path)
    except OSError as error:
        raise RuntimeError(
            f"cannot read {label} {path}: {error}"
        ) from error
    except helper_arch.HelperArchError as error:
        raise RuntimeError(
            f"invalid {label} header {path}: {error}"
        ) from error
    try:
        expected = helper_arch.host_arch()
    except helper_arch.HelperArchError as error:
        raise RuntimeError(
            f"cannot determine host architecture for {label}: {error}"
        ) from error
    try:
        helper_arch.verify_arch(actual, expected)
    except helper_arch.HelperArchError as error:
        raise RuntimeError(
            f"{label} architecture mismatch for {path}: "
            f"helper is {actual}, host is {expected}"
        ) from error
    return actual


def check_helper() -> Path:
    """Verify the existing helper header and host architecture without building."""
    _inspect_build_directory()
    path = helper_path()
    _validate_helper_object(path, missing_ok=False)
    return path


def _remove_temporary_helper(path: Path) -> None:
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        return
    except OSError:
        return
    if stat.S_ISDIR(info.st_mode):
        return
    try:
        os.unlink(path)
    except OSError:
        pass


def build_helper() -> Path:
    """Build the native Layer Shell helper explicitly before GUI startup."""
    _inspect_build_directory()
    output = helper_path()
    existing = _validate_helper_object(output, missing_ok=True)
    if existing is not None:
        return output
    if not HELPER_SOURCE.is_file():
        raise RuntimeError(f"Layer Shell helper source missing: {HELPER_SOURCE}")
    if shutil.which("pkg-config") is None:
        raise RuntimeError(
            "LayerShellQt helper build requires pkg-config and Qt6 "
            "development files"
        )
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
    _ensure_build_directory()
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
        try:
            os.lstat(temporary_path)
        except FileNotFoundError:
            raise RuntimeError("LayerShellQt helper build produced no library")
        _validate_helper_object(
            temporary_path,
            missing_ok=False,
            label="newly built Layer Shell helper",
        )
        try:
            os.link(temporary_path, output)
        except FileExistsError:
            _validate_helper_object(output, missing_ok=False)
            return output
        except OSError as error:
            raise RuntimeError(
                f"cannot publish Layer Shell helper {output}: {error}"
            ) from error
        _remove_temporary_helper(temporary_path)
        temporary_path = None
    finally:
        if temporary_path is not None:
            _remove_temporary_helper(temporary_path)
    return output


_build_helper = build_helper


class _Helper:
    def __init__(self) -> None:
        _inspect_build_directory()
        path = helper_path()
        _validate_helper_object(
            path,
            missing_ok=False,
            label="Layer Shell native helper",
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
