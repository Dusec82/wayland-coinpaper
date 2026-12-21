"""Isolated integration checks for the long-running app and IPC control."""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from coinpaper_wayland.core import CORE_COMMIT, CORE_TAG, export_core
from coinpaper_wayland.application import prepare_qt_environment
from coinpaper_wayland.autostart import AutostartManager
from coinpaper_wayland.instance import (
    InstanceError,
    InstanceTimeoutError,
    SingleInstance,
    send_command,
)
from coinpaper_wayland.settings import (
    MonitorSettings,
    Settings,
    SettingsStore,
)

PROJECT_ROOT = Path(__file__).resolve().parents[1]
CORE_REPO = PROJECT_ROOT.parent / "coinpaper-core"


class ApplicationProcessTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        if not CORE_REPO.is_dir():
            raise unittest.SkipTest("Coinpaper Core repository is unavailable")
        cls._temporary = tempfile.TemporaryDirectory(
            prefix="coinpaper-app-"
        )
        cls.core_dir = export_core(
            CORE_REPO,
            Path(cls._temporary.name) / "core",
            tag=CORE_TAG,
            commit=CORE_COMMIT,
        )

    @classmethod
    def tearDownClass(cls) -> None:
        cls._temporary.cleanup()

    def test_single_instance_refuses_foreign_files_and_preserves_socket(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory(prefix="coinpaper-lock-") as tmp:
            socket_path = Path(tmp) / "coinpaper-wayland.sock"
            socket_path.write_text("important", encoding="utf-8")
            guard = SingleInstance(socket_path=socket_path)
            with self.assertRaises(InstanceError):
                guard.acquire()
            self.assertFalse(guard.held)
            guard.release()
            self.assertEqual(
                socket_path.read_text(encoding="utf-8"), "important"
            )
            self.assertFalse(
                socket_path.with_name(socket_path.name + ".lock").exists()
            )
            socket_path.unlink()

            listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            listener.bind(str(socket_path))
            listener.listen(1)
            active_guard = SingleInstance(socket_path=socket_path)
            with self.assertRaises(InstanceError):
                active_guard.acquire()
            self.assertFalse(active_guard.held)
            self.assertTrue(socket_path.exists())
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as probe:
                probe.settimeout(1.0)
                probe.connect(str(socket_path))
            listener.close()
            socket_path.unlink()

            stale = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            stale.bind(str(socket_path))
            stale.close()
            first = SingleInstance(socket_path=socket_path)
            second = SingleInstance(socket_path=socket_path)
            self.assertTrue(first.acquire())
            self.assertTrue(first.held)
            self.assertFalse(second.acquire())
            second.release()
            self.assertTrue(socket_path.exists())
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as probe:
                probe.settimeout(1.0)
                probe.connect(str(socket_path))
            first.release()
            self.assertFalse(first.held)
            self.assertFalse(socket_path.exists())
            self.assertTrue(second.acquire())
            second.release()

    def test_send_command_distinguishes_timeout_and_not_running(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory(
            prefix="coinpaper-ipc-"
        ) as tmp:
            socket_path = Path(tmp) / "coinpaper-wayland.sock"
            with self.assertRaises(InstanceError) as missing:
                send_command(
                    "status",
                    socket_path=socket_path,
                    timeout=0.2,
                    retry=0.05,
                )
            missing_message = str(missing.exception).lower()
            self.assertIn("not running", missing_message)
            self.assertNotIn("timed out", missing_message)

            listener = socket.socket(
                socket.AF_UNIX, socket.SOCK_STREAM
            )
            listener.bind(str(socket_path))
            listener.listen(1)
            try:
                with self.assertRaises(
                    InstanceTimeoutError
                ) as timed_out:
                    send_command(
                        "status",
                        socket_path=socket_path,
                        timeout=0.15,
                        retry=0.05,
                    )
                timeout_message = str(timed_out.exception).lower()
                self.assertIn("timed out", timeout_message)
                self.assertNotIn("not running", timeout_message)
            finally:
                listener.close()
                try:
                    socket_path.unlink()
                except FileNotFoundError:
                    pass

    def test_cli_help_has_no_runpy_warning(self) -> None:
        env = os.environ.copy()
        env["PYTHONPATH"] = str(PROJECT_ROOT) + (
            os.pathsep + env["PYTHONPATH"]
            if env.get("PYTHONPATH")
            else ""
        )
        result = subprocess.run(
            [
                sys.executable,
                "-m",
                "coinpaper_wayland.application",
                "--help",
            ],
            cwd=PROJECT_ROOT,
            env=env,
            capture_output=True,
            text=True,
            timeout=15,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("usage:", result.stdout)
        self.assertNotIn("RuntimeWarning", result.stderr)

    def test_socket_directory_requires_private_owned_directory(self) -> None:
        with tempfile.TemporaryDirectory(prefix="coinpaper-dir-") as tmp:
            directory = Path(tmp) / "run"
            directory.mkdir(mode=0o700)
            os.chmod(directory, 0o777)
            socket_path = directory / "coinpaper-wayland.sock"
            guard = SingleInstance(socket_path=socket_path)
            with self.assertRaises(InstanceError) as raised:
                guard.acquire()
            self.assertIn("0700", str(raised.exception))
            self.assertFalse(guard.held)
            self.assertFalse(socket_path.exists())
            self.assertFalse(
                socket_path.with_name(socket_path.name + ".lock").exists()
            )
            os.chmod(directory, 0o700)
            with patch(
                "coinpaper_wayland.instance.os.getuid",
                return_value=os.getuid() + 1,
            ):
                other_owner = SingleInstance(socket_path=socket_path)
                with self.assertRaises(InstanceError) as raised_owner:
                    other_owner.acquire()
            self.assertIn("owned", str(raised_owner.exception))
            self.assertFalse(other_owner.held)
            self.assertFalse(socket_path.exists())
            self.assertTrue(guard.acquire())
            guard.release()

    def test_prepare_qt_environment_keeps_dialogs_on_xdg_shell(self) -> None:
        env = {
            "QT_WAYLAND_SHELL_INTEGRATION": "layer-shell",
            "QT_QPA_PLATFORM": "offscreen",
        }
        prepare_qt_environment(env)
        self.assertEqual(env["QT_QPA_PLATFORM"], "wayland")
        self.assertNotIn("QT_WAYLAND_SHELL_INTEGRATION", env)
        other = {
            "QT_WAYLAND_SHELL_INTEGRATION": "layer-shell",
            "QT_QPA_PLATFORM": "offscreen",
        }
        prepare_qt_environment(other, adapter="offscreen")
        self.assertEqual(other["QT_QPA_PLATFORM"], "offscreen")
        self.assertEqual(
            other["QT_WAYLAND_SHELL_INTEGRATION"], "layer-shell"
        )

    def test_default_tray_falls_back_without_watcher(self) -> None:
        with tempfile.TemporaryDirectory(prefix="coinpaper-notray-") as tmp:
            root = Path(tmp)
            env = os.environ.copy()
            env.update(
                {
                    "HOME": str(root / "home"),
                    "XDG_RUNTIME_DIR": str(root / "run"),
                    "XDG_CONFIG_HOME": str(root / "config"),
                    "XDG_CACHE_HOME": str(root / "cache"),
                    "XDG_STATE_HOME": str(root / "state"),
                    "QT_QPA_PLATFORM": "offscreen",
                    "DBUS_SESSION_BUS_ADDRESS": (
                        "unix:path=" + str(root / "no-session-bus")
                    ),
                    "PYTHONPATH": str(PROJECT_ROOT)
                    + (
                        os.pathsep + env["PYTHONPATH"]
                        if env.get("PYTHONPATH")
                        else ""
                    ),
                }
            )
            env.pop("WAYLAND_DISPLAY", None)
            env.pop("DISPLAY", None)
            for name in ("home", "run", "config", "cache", "state"):
                (root / name).mkdir(mode=0o700)
            socket_path = root / "run" / "coinpaper-wayland.sock"
            process = subprocess.Popen(
                [
                    sys.executable,
                    "-m",
                    "coinpaper_wayland.application",
                    "run",
                    "--core-dir",
                    str(self.core_dir),
                    "--adapter",
                    "offscreen",
                    "--offline",
                ],
                cwd=PROJECT_ROOT,
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )

            def client(*args: str) -> subprocess.CompletedProcess[str]:
                return subprocess.run(
                    [
                        sys.executable,
                        "-m",
                        "coinpaper_wayland.application",
                        *args,
                    ],
                    cwd=PROJECT_ROOT,
                    env=env,
                    capture_output=True,
                    text=True,
                    timeout=15,
                )

            try:
                deadline = time.monotonic() + 15.0
                response = None
                while time.monotonic() < deadline:
                    if process.poll() is not None:
                        output, error = process.communicate()
                        self.fail(
                            "primary exited early: "
                            f"{process.returncode} {output} {error}"
                        )
                    if socket_path.exists():
                        probe = client("status")
                        if probe.returncode == 0:
                            response = json.loads(probe.stdout)
                            break
                    time.sleep(0.1)
                self.assertIsNotNone(response)
                self.assertTrue(response["tray_enabled"])
                self.assertFalse(response["tray_available"])
                self.assertFalse(response["tray_visible"])
                self.assertIsNone(response["tray_error"])
                self.assertEqual(client("pause").returncode, 0)
                paused = json.loads(client("status").stdout)
                self.assertTrue(paused["default_paused"])
                self.assertEqual(client("resume").returncode, 0)
                self.assertEqual(client("quit").returncode, 0)
                self.assertEqual(process.wait(timeout=10), 0)
            finally:
                if process.poll() is None:
                    process.terminate()
                    try:
                        process.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait(timeout=5)
                if process.stdout is not None:
                    process.stdout.close()
                if process.stderr is not None:
                    process.stderr.close()

    def test_running_process_ipc_single_instance_and_window_lifecycle(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory(prefix="coinpaper-w44-") as tmp:
            root = Path(tmp)
            env = os.environ.copy()
            env.update(
                {
                    "HOME": str(root / "home"),
                    "XDG_RUNTIME_DIR": str(root / "run"),
                    "XDG_CONFIG_HOME": str(root / "config"),
                    "XDG_CACHE_HOME": str(root / "cache"),
                    "XDG_STATE_HOME": str(root / "state"),
                    "QT_QPA_PLATFORM": "offscreen",
                    "PYTHONPATH": str(PROJECT_ROOT)
                    + (
                        os.pathsep + env["PYTHONPATH"]
                        if env.get("PYTHONPATH")
                        else ""
                    ),
                }
            )
            for name in ("home", "run", "config", "cache", "state"):
                (root / name).mkdir(mode=0o700)
            settings_path = (
                root / "config" / "coinpaper-wayland" / "settings.json"
            )
            store = SettingsStore(
                self.core_dir,
                path=settings_path,
                env={"XDG_CONFIG_HOME": str(root / "config"),
                     "HOME": str(root / "home")},
            )
            store.save(
                Settings(
                    defaults=MonitorSettings(
                        "Aurora", "BTC", "24H", "Moscow"
                    ),
                    monitors={
                        "screen": MonitorSettings(
                            "Zen", "ETH", "7D", "London"
                        )
                    },
                )
            )
            socket_path = root / "run" / "coinpaper-wayland.sock"
            primary_command = [
                sys.executable,
                "-m",
                "coinpaper_wayland.application",
                "run",
                "--core-dir",
                str(self.core_dir),
                "--adapter",
                "offscreen",
                "--offline",
                "--no-tray",
            ]

            def client(*args: str) -> subprocess.CompletedProcess[str]:
                return subprocess.run(
                    [
                        sys.executable,
                        "-m",
                        "coinpaper_wayland.application",
                        *args,
                    ],
                    cwd=PROJECT_ROOT,
                    env=env,
                    capture_output=True,
                    text=True,
                    timeout=15,
                )

            def status() -> dict:
                result = client("status")
                self.assertEqual(
                    result.returncode, 0, result.stderr + result.stdout
                )
                return json.loads(result.stdout)

            process = subprocess.Popen(
                primary_command,
                cwd=PROJECT_ROOT,
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            try:
                deadline = time.monotonic() + 15.0
                initial: dict | None = None
                while time.monotonic() < deadline:
                    if process.poll() is not None:
                        output, error = process.communicate()
                        self.fail(
                            "primary exited early: "
                            f"{process.returncode} {output} {error}"
                        )
                    if socket_path.exists():
                        probe = client("ping")
                        if probe.returncode == 0:
                            initial = status()
                            break
                    time.sleep(0.1)
                self.assertIsNotNone(initial, "primary did not start")
                self.assertEqual(initial["pid"], process.pid)
                self.assertIn("screen", initial["screens"])
                screen = initial["screens"]["screen"]
                self.assertEqual(screen["scene"], "Zen")
                self.assertEqual(screen["symbol"], "ETH")
                self.assertEqual(screen["period"], "7D")
                self.assertEqual(screen["city"], "London")
                self.assertFalse(screen["paused"])
                self.assertFalse(screen["released"])
                self.assertFalse(initial["settings_window_visible"])
                self.assertFalse(initial["tray_enabled"])
                self.assertFalse(initial["tray_available"])
                self.assertFalse(initial["tray_visible"])
                self.assertFalse(initial["autostart"]["enabled"])

                idle = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                idle.settimeout(2.0)
                idle.connect(str(socket_path))
                time.sleep(0.1)
                with socket.socket(
                    socket.AF_UNIX, socket.SOCK_STREAM
                ) as probe:
                    probe.settimeout(0.7)
                    started = time.monotonic()
                    probe.connect(str(socket_path))
                    probe.sendall(b"status\n")
                    data = b""
                    while b"\n" not in data:
                        chunk = probe.recv(4096)
                        if not chunk:
                            break
                        data += chunk
                    elapsed = time.monotonic() - started
                self.assertTrue(
                    data.decode("utf-8", "replace").startswith("OK ")
                )
                self.assertLess(elapsed, 0.7)
                idle.close()

                partial = socket.socket(
                    socket.AF_UNIX, socket.SOCK_STREAM
                )
                partial.settimeout(2.5)
                partial.connect(str(socket_path))
                partial.sendall(b"sta")
                try:
                    closed = partial.recv(1024)
                except ConnectionResetError:
                    closed = b""
                finally:
                    partial.close()
                self.assertEqual(closed, b"")
                self.assertIsNone(process.poll())

                opened = client("settings")
                self.assertEqual(opened.returncode, 0, opened.stderr)
                self.assertEqual(opened.stdout.strip(), "OK settings")
                opened_status = status()
                self.assertTrue(opened_status["settings_window_visible"])
                self.assertIn("screen", opened_status["screens"])
                self.assertEqual(opened_status["pid"], process.pid)

                duplicate = subprocess.run(
                    primary_command,
                    cwd=PROJECT_ROOT,
                    env=env,
                    capture_output=True,
                    text=True,
                    timeout=10,
                )
                self.assertNotEqual(duplicate.returncode, 0)
                self.assertIn("already running", duplicate.stderr)
                self.assertEqual(status()["pid"], process.pid)

                sway_config = root / "config" / "sway" / "config"
                sway_config.parent.mkdir(parents=True)
                sway_user = "# user sway\nset $mod Mod4\n"
                sway_config.write_text(sway_user, encoding="utf-8")
                autostart = AutostartManager(
                    env=env, launch_command=primary_command
                )
                autostart.enable("sway")
                entry = next(
                    line
                    for line in sway_config.read_text(
                        encoding="utf-8"
                    ).splitlines()
                    if line.startswith("exec ")
                )
                autostart_run = subprocess.run(
                    entry[len("exec ") :],
                    shell=True,
                    cwd=PROJECT_ROOT,
                    env=env,
                    capture_output=True,
                    text=True,
                    timeout=10,
                )
                self.assertNotEqual(autostart_run.returncode, 0)
                self.assertIn("already running", autostart_run.stderr)
                self.assertEqual(status()["pid"], process.pid)
                autostart.disable("sway")
                self.assertEqual(
                    sway_config.read_text(encoding="utf-8"), sway_user
                )

                paused = client("pause", "--monitor", "screen")
                self.assertEqual(paused.returncode, 0, paused.stderr)
                self.assertTrue(
                    status()["screens"]["screen"]["paused"]
                )
                self.assertFalse(status()["default_paused"])
                resumed = client("resume", "--monitor", "screen")
                self.assertEqual(resumed.returncode, 0, resumed.stderr)
                self.assertFalse(
                    status()["screens"]["screen"]["paused"]
                )

                self.assertEqual(client("pause").returncode, 0)
                global_pause = status()
                self.assertTrue(global_pause["default_paused"])
                self.assertTrue(
                    global_pause["screens"]["screen"]["paused"]
                )
                self.assertEqual(client("resume").returncode, 0)
                self.assertFalse(status()["default_paused"])

                closed = client("close-settings")
                self.assertEqual(closed.returncode, 0, closed.stderr)
                closed_status = status()
                self.assertFalse(closed_status["settings_window_visible"])
                self.assertIn("screen", closed_status["screens"])
                self.assertFalse(
                    closed_status["screens"]["screen"]["released"]
                )
                self.assertIsNone(process.poll())

                quit_result = client("quit")
                self.assertEqual(quit_result.returncode, 0, quit_result.stderr)
                self.assertEqual(process.wait(timeout=10), 0)
                self.assertFalse(socket_path.exists())
            finally:
                if process.poll() is None:
                    process.terminate()
                    try:
                        process.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait(timeout=5)
                if process.stdout is not None:
                    process.stdout.close()
                if process.stderr is not None:
                    process.stderr.close()


if __name__ == "__main__":
    unittest.main()
