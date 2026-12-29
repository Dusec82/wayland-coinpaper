"""Single long-running Coinpaper Wayland process and its control interface."""

from __future__ import annotations

import argparse
import json
import os
import shlex
import signal
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .autostart import (
    AutostartManager,
    default_launch_command,
)
from .core import (
    CoreExportError,
    bundled_core_dir,
    export_core,
    verify_selected_bundled_core,
)
from .feeds import QuoteService
from .instance import (
    InstanceError,
    InstanceTimeoutError,
    SingleInstance,
    default_socket_path,
    send_command,
)
from .settings import (
    Settings,
    SettingsController,
    SettingsError,
    SettingsStore,
    resolve_ui_language,
)
from .session import DisplaySession

PROJECT_ROOT = Path(__file__).resolve().parents[1]


class WallpaperRuntime:
    """Own the session, quote service, settings and optional settings window."""

    def __init__(
        self,
        core_dir: Path,
        *,
        adapter_factory,
        settings_path: Path | None = None,
        cache_dir: Path | None = None,
        env: dict[str, str] | None = None,
        feeds: QuoteService | None = None,
        offline: bool = False,
        app=None,
        enable_tray: bool = True,
        launch_command: list[str] | None = None,
        autostart: AutostartManager | None = None,
    ) -> None:
        self.core_dir = Path(core_dir)
        self.app = app
        self.store = SettingsStore(
            self.core_dir, path=settings_path, env=env
        )
        if feeds is None:
            if offline:
                def offline_builder(symbol, period, cache_dir):
                    raise RuntimeError("offline mode: network fetch disabled")
            else:
                offline_builder = None
            feeds = QuoteService(
                self.core_dir,
                cache_dir=cache_dir,
                command_builder=offline_builder,
            )
        self.feeds = feeds
        self.settings_error: str | None = None
        try:
            settings = self.store.load()
        except SettingsError as error:
            settings = Settings()
            self.settings_error = str(error)
        self.language = settings.language
        self._ui_language = resolve_ui_language(
            settings.language, self.store.env
        )
        self.autostart = autostart
        if self.autostart is None:
            command = launch_command
            if command is None:
                command = default_launch_command(
                    env=self.store.env,
                    core_dir=self.core_dir,
                    settings_path=settings_path,
                )
            self.autostart = AutostartManager(
                env=self.store.env, launch_command=command
            )
        self.settings_controller = SettingsController(self.store)
        self.session = DisplaySession(
            self.core_dir,
            feeds=self.feeds,
            adapter_factory=adapter_factory,
            track_screens=False,
            language=self._ui_language,
        )
        self.settings_controller.session = self.session
        try:
            self.settings_controller.apply(settings)
            self.session.start_screen_tracking()
        except Exception:
            try:
                self.session.close()
            except Exception:
                pass
            try:
                self.feeds.close()
            except Exception:
                pass
            raise
        self._settings_window = None
        self._closed = False
        self.enable_tray = bool(enable_tray)
        self.tray = None
        self.tray_error: str | None = None
        self._state_listeners: list[Callable[[], None]] = []
        if self.enable_tray:
            try:
                from .tray import SystemTray

                self.tray = SystemTray(self, enabled=True, parent=self.app)
            except Exception as error:
                self.tray_error = str(error)
                self.tray = None
        self._tray_screen_connections: list[tuple[object, object]] = []
        if self.tray is not None:
            try:
                from PySide6.QtGui import QGuiApplication

                gui = QGuiApplication.instance()
                if gui is not None:
                    for signal in (gui.screenAdded, gui.screenRemoved):
                        handler = self._on_tray_screens_changed
                        try:
                            signal.connect(handler)
                        except (RuntimeError, TypeError):
                            continue
                        self._tray_screen_connections.append(
                            (signal, handler)
                        )
            except Exception:
                pass

    @property
    def settings_window(self):
        return self._settings_window

    def open_settings(self):
        """Show one settings window in this process or raise the existing one."""
        from PySide6.QtCore import Qt

        from .settings_window import SettingsWindow

        window = self._settings_window
        if window is None:
            window = SettingsWindow(
                self.store,
                controller=self.settings_controller,
                monitor_provider=self.settings_controller.active_monitors,
                runtime=self,
                autostart=self.autostart,
            )
            window.setAttribute(
                Qt.WidgetAttribute.WA_DeleteOnClose, True
            )
            window.destroyed.connect(self._settings_window_destroyed)
            try:
                window.saved.connect(self._settings_saved)
            except (AttributeError, TypeError):
                pass
            self._settings_window = window
        try:
            window.show()
            window.raise_()
            window.activateWindow()
        except RuntimeError:
            self._settings_window = None
            return self.open_settings()
        return window

    def _settings_window_destroyed(self, *_args) -> None:
        self._settings_window = None

    def _settings_saved(self, settings: Settings) -> None:
        self.language = settings.language
        self._ui_language = resolve_ui_language(
            settings.language, self.store.env
        )
        self.session.set_language(self._ui_language)
        self._refresh_tray()

    def _refresh_tray(self) -> None:
        tray = self.tray
        if tray is None:
            return
        try:
            tray.refresh()
            self.tray_error = None
        except Exception as error:
            self.tray_error = str(error)

    def _on_tray_screens_changed(self, *_args) -> None:
        self._refresh_tray()

    def add_state_listener(self, callback: Callable[[], None]) -> None:
        if callback not in self._state_listeners:
            self._state_listeners.append(callback)

    def remove_state_listener(self, callback: Callable[[], None]) -> None:
        try:
            self._state_listeners.remove(callback)
        except ValueError:
            pass

    def _notify_state_changed(self) -> None:
        for callback in list(self._state_listeners):
            try:
                callback()
            except Exception:
                pass

    def close_settings_window(self) -> None:
        window = self._settings_window
        self._settings_window = None
        if window is not None:
            try:
                window.close()
            except RuntimeError:
                pass

    def settings_window_visible(self) -> bool:
        window = self._settings_window
        if window is None:
            return False
        try:
            return bool(window.isVisible())
        except RuntimeError:
            return False

    def is_paused(self, name: str) -> bool:
        return self.session.is_paused(name)

    def set_paused(self, name: str, paused: bool) -> None:
        self.session.set_paused(name, paused)
        self._refresh_tray()
        self._notify_state_changed()

    def pause_all(self) -> None:
        self.session.pause_all()
        self._refresh_tray()
        self._notify_state_changed()

    def resume_all(self) -> None:
        self.session.resume_all()
        self._refresh_tray()
        self._notify_state_changed()

    @property
    def default_paused(self) -> bool:
        return self.session.default_paused

    def status(self) -> dict[str, Any]:
        screens: dict[str, dict[str, Any]] = {}
        for name in self.session.active_names():
            engine = self.session.engine(name)
            state: dict[str, Any] = {}
            if engine is not None and not engine.released:
                try:
                    state = engine.state()
                except Exception:
                    state = {}
            city = self.session.city(name)
            screens[name] = {
                "scene": self.session.selection(name),
                "displayed_scene": state.get("scene"),
                "symbol": self.session.asset(name),
                "period": self.session.period(name),
                "city": city.get("name") if isinstance(city, dict) else None,
                "paused": self.session.is_paused(name),
                "released": bool(state.get("released", False)),
                "data_state": state.get("data_state"),
                "has_quote": bool(state.get("has_quote", False)),
            }
        return {
            "pid": os.getpid(),
            "running": True,
            "settings_path": str(self.store.path),
            "settings_error": self.settings_error,
            "screens": screens,
            "screen_errors": list(self.session.screen_errors),
            "default_paused": self.session.default_paused,
            "settings_window_visible": self.settings_window_visible(),
            "language": self.language,
            "tray_enabled": self.enable_tray,
            "tray_available": bool(
                self.tray is not None
                and getattr(self.tray, "available", False)
            ),
            "tray_visible": bool(
                self.tray is not None
                and getattr(self.tray, "visible", False)
            ),
            "tray_error": self.tray_error,
            "autostart": self.autostart.status(),
        }

    def _schedule_quit(self) -> None:
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QApplication

        application = self.app or QApplication.instance()
        if application is not None:
            QTimer.singleShot(0, application.quit)

    def request_quit(self) -> None:
        self._schedule_quit()

    def handle_command(self, line: str) -> str:
        try:
            parts = shlex.split(line)
        except ValueError as error:
            return f"ERR {error}"
        if not parts:
            return "ERR empty command"
        command = parts[0]
        target = parts[1] if len(parts) > 1 else None
        try:
            if command in ("settings", "show-settings"):
                self.open_settings()
                return "OK settings"
            if command == "pause":
                if target is not None:
                    self.set_paused(target, True)
                    return f"OK pause {target}"
                self.pause_all()
                return "OK pause"
            if command == "resume":
                if target is not None:
                    self.set_paused(target, False)
                    return f"OK resume {target}"
                self.resume_all()
                return "OK resume"
            if command == "toggle-pause":
                if target is not None:
                    value = not self.session.is_paused(target)
                    self.set_paused(target, value)
                    return f"OK toggle-pause {target} {value}"
                if self.session.any_paused():
                    self.resume_all()
                    return "OK toggle-pause False"
                self.pause_all()
                return "OK toggle-pause True"
            if command == "status":
                return "OK " + json.dumps(
                    self.status(), ensure_ascii=False, sort_keys=True
                )
            if command == "ping":
                return "OK pong"
            if command in ("quit", "stop"):
                self.request_quit()
                return "OK quit"
            if command == "close-settings":
                self.close_settings_window()
                return "OK close-settings"
            return f"ERR unknown command: {command}"
        except Exception as error:
            return f"ERR {error}"

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        for signal, handler in self._tray_screen_connections:
            try:
                signal.disconnect(handler)
            except (RuntimeError, TypeError):
                pass
        self._tray_screen_connections.clear()
        tray = self.tray
        self.tray = None
        if tray is not None:
            try:
                tray.close()
            except Exception:
                pass
        self.close_settings_window()
        self.session.close()
        self.feeds.close()


def prepare_qt_environment(
    env: dict[str, str] | None = None, *, adapter: str = "layer-shell"
) -> None:
    """Keep the wallpaper on Layer Shell while letting dialogs stay xdg."""
    if adapter != "layer-shell":
        return
    target = os.environ if env is None else env
    target["QT_QPA_PLATFORM"] = "wayland"
    if target.get("QT_WAYLAND_SHELL_INTEGRATION") == "layer-shell":
        target.pop("QT_WAYLAND_SHELL_INTEGRATION", None)


def _client_command(args) -> int:
    command = args.command
    if args.monitor:
        command += " " + shlex.quote(args.monitor)
    socket_path = (
        Path(args.socket)
        if args.socket is not None
        else default_socket_path(os.environ)
    )
    try:
        response = send_command(command, socket_path=socket_path)
    except InstanceError as error:
        print(f"application: {error}", file=sys.stderr)
        return 2 if isinstance(error, InstanceTimeoutError) else 1
    if command.startswith("status ") or command == "status":
        if response.startswith("OK "):
            print(response[3:])
            return 0
    print(response)
    return 0 if response.startswith("OK") else 1


def _send_existing_settings(socket_path: Path) -> int | None:
    try:
        response = send_command("settings", socket_path=socket_path)
    except InstanceError:
        return None
    print(response)
    return 0 if response.startswith("OK") else 1


def _open_settings_or_run(args) -> int:
    socket_path = (
        Path(args.socket)
        if args.socket is not None
        else default_socket_path(os.environ)
    )
    existing = _send_existing_settings(socket_path)
    if existing is not None:
        return existing
    guard = SingleInstance(socket_path=socket_path)
    try:
        acquired = guard.acquire()
    except InstanceError as error:
        existing = _send_existing_settings(socket_path)
        if existing is not None:
            return existing
        print(f"application: {error}", file=sys.stderr)
        return 1
    if not acquired:
        existing = _send_existing_settings(socket_path)
        if existing is not None:
            return existing
        print(
            "application: Coinpaper Wayland is already running but did not "
            "accept the settings command",
            file=sys.stderr,
        )
        return 1
    try:
        return _run_primary(args, guard, open_settings=True)
    finally:
        guard.release()


def _run_primary(
    args, guard: SingleInstance, *, open_settings: bool = False
) -> int:
    # Keep verified Core/install trees free of bytecode even for legacy
    # autostart commands or direct invocations without -B.
    sys.dont_write_bytecode = True
    if args.adapter == "layer-shell":
        from .adapters.layer_shell import build_helper

        try:
            build_helper()
        except (OSError, RuntimeError) as error:
            print(f"application: {error}", file=sys.stderr)
            return 1
    from PySide6.QtWidgets import QApplication

    from .adapters.layer_shell import LayerShellAdapter
    from .adapters.offscreen import OffscreenAdapter

    prepare_qt_environment(adapter=args.adapter)
    if args.adapter == "layer-shell":
        def adapter_factory(engine, screen, name):
            return LayerShellAdapter(
                engine,
                scope=f"coinpaper-wayland-{name}",
                screen=screen,
            )
    else:
        def adapter_factory(engine, screen, name):
            return OffscreenAdapter(engine)

    application = QApplication.instance() or QApplication(sys.argv[:1])
    application.setApplicationName("coinpaper-wayland")
    application.setDesktopFileName("coinpaper-wayland")
    application.setQuitOnLastWindowClosed(False)
    temporary: tempfile.TemporaryDirectory[str] | None = None
    runtime: WallpaperRuntime | None = None
    try:
        core_dir_arg: Path | None = None
        core_repo_arg: Path | None = None
        if args.core_dir is not None:
            core_dir = verify_selected_bundled_core(
                Path(args.core_dir), PROJECT_ROOT
            )
            core_dir_arg = core_dir
        elif args.core_repo is not None:
            core_repo_arg = Path(args.core_repo)
            temporary = tempfile.TemporaryDirectory(
                prefix="coinpaper-wayland-core-"
            )
            core_dir = export_core(
                core_repo_arg, Path(temporary.name) / "core"
            )
        else:
            bundled = bundled_core_dir(PROJECT_ROOT)
            if bundled is not None:
                core_dir = bundled
                core_dir_arg = bundled
            else:
                core_repo_arg = PROJECT_ROOT.parent / "coinpaper-core"
                temporary = tempfile.TemporaryDirectory(
                    prefix="coinpaper-wayland-core-"
                )
                core_dir = export_core(
                    core_repo_arg, Path(temporary.name) / "core"
                )
        runtime = WallpaperRuntime(
            core_dir,
            adapter_factory=adapter_factory,
            settings_path=Path(args.settings) if args.settings else None,
            offline=args.offline,
            app=application,
            enable_tray=not args.no_tray,
            launch_command=default_launch_command(
                env=os.environ,
                project_root=PROJECT_ROOT,
                core_dir=core_dir_arg,
                core_repo=core_repo_arg,
                settings_path=(
                    Path(args.settings) if args.settings else None
                ),
                socket_path=Path(args.socket) if args.socket else None,
                adapter=args.adapter,
                offline=args.offline,
                no_tray=args.no_tray,
            ),
        )
        guard.start_qt_server(runtime.handle_command, application)
        for signum in (signal.SIGINT, signal.SIGTERM):
            try:
                signal.signal(
                    signum,
                    lambda *_args: runtime.handle_command("quit"),
                )
            except (OSError, ValueError):
                pass
        if open_settings:
            from PySide6.QtCore import QTimer

            QTimer.singleShot(0, runtime.open_settings)
        return application.exec()
    except (CoreExportError, OSError, RuntimeError, SettingsError) as error:
        print(f"application: {error}", file=sys.stderr)
        return 1
    finally:
        if runtime is not None:
            runtime.close()
        if temporary is not None:
            temporary.cleanup()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "command",
        nargs="?",
        default="run",
        choices=(
            "run",
            "open-settings",
            "settings",
            "pause",
            "resume",
            "toggle-pause",
            "status",
            "ping",
            "close-settings",
            "quit",
        ),
    )
    parser.add_argument("--monitor", default=None)
    parser.add_argument("--core-dir", type=Path, default=None)
    parser.add_argument(
        "--core-repo",
        type=Path,
        default=None,
        help=(
            "Core Git repository used when --core-dir is omitted "
            "(default: bundled Core in an installed tree or "
            "../coinpaper-core)"
        ),
    )
    parser.add_argument("--settings", type=Path, default=None)
    parser.add_argument("--socket", type=Path, default=None)
    parser.add_argument(
        "--adapter",
        choices=("layer-shell", "offscreen"),
        default="layer-shell",
    )
    parser.add_argument("--offline", action="store_true")
    parser.add_argument(
        "--no-tray",
        action="store_true",
        help="disable the system tray icon and use IPC controls only",
    )
    args = parser.parse_args(argv)
    if args.command == "open-settings":
        return _open_settings_or_run(args)
    if args.command != "run":
        return _client_command(args)
    guard = SingleInstance(socket_path=args.socket)
    try:
        acquired = guard.acquire()
    except InstanceError as error:
        print(f"application: {error}", file=sys.stderr)
        return 1
    if not acquired:
        print(
            "application: Coinpaper Wayland is already running",
            file=sys.stderr,
        )
        return 1
    try:
        return _run_primary(args, guard)
    finally:
        guard.release()


if __name__ == "__main__":
    sys.exit(main())
