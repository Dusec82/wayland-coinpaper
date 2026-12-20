"""Isolated integration checks for the long-running app and IPC control."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from coinpaper_wayland.core import CORE_COMMIT, CORE_TAG, export_core
from coinpaper_wayland.application import prepare_qt_environment
from coinpaper_wayland.instance import SingleInstance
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

    def test_single_instance_lock_and_stale_socket(self) -> None:
        with tempfile.TemporaryDirectory(prefix="coinpaper-lock-") as tmp:
            socket_path = Path(tmp) / "coinpaper-wayland.sock"
            socket_path.write_text("stale", encoding="utf-8")
            first = SingleInstance(socket_path=socket_path)
            second = SingleInstance(socket_path=socket_path)
            self.assertTrue(first.acquire())
            self.assertTrue(first.held)
            self.assertFalse(second.acquire())
            first.release()
            self.assertFalse(first.held)
            self.assertFalse(socket_path.exists())
            self.assertTrue(second.acquire())
            second.release()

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
