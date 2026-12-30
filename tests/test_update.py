"""Targeted tests for W5.3 update and automatic rollback."""

from __future__ import annotations

import json
import fcntl
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from coinpaper_wayland import installer
from coinpaper_wayland.autostart import AutostartManager
from coinpaper_wayland.delivery import (
    DeliveryError,
    KIT_VERSION,
    build_manifest,
    verify_kit,
    write_manifest,
)
from coinpaper_wayland.instance import SingleInstance

PROJECT_ROOT = Path(__file__).resolve().parents[1]
CORE_REPO = PROJECT_ROOT.parent / "coinpaper-core"
BUILD_SCRIPT = PROJECT_ROOT / "tools" / "build-install-kit.py"
ARCHIVE_NAME = f"coinpaper-wayland-install-{KIT_VERSION}.zip"


def _extract_archive(archive: Path, target: Path) -> Path:
    target.mkdir(parents=True)
    with zipfile.ZipFile(archive) as bundle:
        for info in bundle.infolist():
            member = Path(info.filename)
            if member.is_absolute() or ".." in member.parts:
                raise AssertionError(f"unsafe archive path: {info.filename}")
        bundle.extractall(target)
        for info in bundle.infolist():
            if info.is_dir():
                continue
            mode = (info.external_attr >> 16) & 0o777
            os.chmod(target / info.filename, mode or 0o644)
    roots = [path for path in target.iterdir() if path.is_dir()]
    if len(roots) != 1:
        raise AssertionError("kit archive must contain one root directory")
    return roots[0]


def _file_snapshot(root: Path) -> dict[str, tuple]:
    result: dict[str, tuple] = {}
    for path in sorted(root.rglob("*")):
        relative = path.relative_to(root).as_posix()
        if path.is_symlink():
            result[relative] = ("symlink", os.readlink(path))
        elif path.is_dir():
            result[relative] = (
                "dir",
                stat.S_IMODE(path.stat().st_mode),
            )
        elif path.is_file():
            result[relative] = (
                "file",
                path.read_bytes(),
                stat.S_IMODE(path.stat().st_mode),
            )
    return result


class UpdateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        if not CORE_REPO.is_dir():
            raise unittest.SkipTest("Coinpaper Core repository is unavailable")
        cls._temporary = tempfile.TemporaryDirectory(
            prefix="coinpaper-update-test-"
        )
        cls.root = Path(cls._temporary.name)
        output = cls.root / "dist"
        result = subprocess.run(
            [
                sys.executable,
                "-B",
                str(BUILD_SCRIPT),
                "--core-repo",
                str(CORE_REPO),
                "--output-dir",
                str(output),
            ],
            cwd=PROJECT_ROOT,
            env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
            capture_output=True,
            text=True,
            timeout=120,
        )
        if result.returncode != 0:
            raise RuntimeError(result.stderr or result.stdout)
        archive = output / ARCHIVE_NAME
        cls.new_kit = _extract_archive(
            archive, cls.root / "new-extract"
        )
        cls.old_kit = _extract_archive(
            archive, cls.root / "old-extract"
        )
        (cls.old_kit / "coinpaper_wayland" / "check_core.py").unlink()
        launch = cls.old_kit / "launch.py"
        launch.write_text(
            launch.read_text(encoding="utf-8")
            + "# legacy w5.2 marker\n",
            encoding="utf-8",
        )
        (cls.old_kit / "legacy-marker.txt").write_text(
            "w5.2 legacy\n", encoding="utf-8"
        )
        manifest = build_manifest(
            cls.old_kit, kit_version="w5.2"
        )
        write_manifest(cls.old_kit, manifest)
        verify_kit(cls.old_kit)

    @classmethod
    def tearDownClass(cls) -> None:
        cls._temporary.cleanup()

    def base_env(self, base: Path) -> dict[str, str]:
        paths = {}
        for name in ("home", "data", "config", "cache", "state", "cwd"):
            path = base / name
            path.mkdir(parents=True)
            paths[name] = path
        runtime = base / "run"
        runtime.mkdir(mode=0o700)
        return {
            "HOME": str(paths["home"]),
            "XDG_DATA_HOME": str(paths["data"]),
            "XDG_CONFIG_HOME": str(paths["config"]),
            "XDG_CACHE_HOME": str(paths["cache"]),
            "XDG_STATE_HOME": str(paths["state"]),
            "XDG_RUNTIME_DIR": str(runtime),
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "LANG": "C.UTF-8",
            "LC_ALL": "C.UTF-8",
            "QT_QPA_PLATFORM": "offscreen",
            "PYTHONDONTWRITEBYTECODE": "1",
            "DBUS_SESSION_BUS_ADDRESS": "unix:path="
            + str(base / "no-session-bus"),
        }

    def install_old(self, env: dict[str, str]) -> Path:
        return installer.install_kit(
            self.old_kit,
            env=env,
            output=lambda message: None,
        )

    def run_update(
        self, env: dict[str, str]
    ) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [str(self.new_kit / "install.sh"), "--update"],
            cwd=env["HOME"],
            env=env,
            capture_output=True,
            text=True,
            timeout=120,
        )

    def snapshot_paths(
        self, paths: list[Path]
    ) -> dict[Path, tuple[bytes, int, int]]:
        return {
            path: (
                path.read_bytes(),
                stat.S_IMODE(path.stat().st_mode),
                path.stat().st_mtime_ns,
            )
            for path in paths
        }

    def assert_paths_preserved(
        self, snapshots: dict[Path, tuple[bytes, int, int]]
    ) -> None:
        for path, (data, mode, mtime) in snapshots.items():
            self.assertEqual(path.read_bytes(), data, path)
            self.assertEqual(
                stat.S_IMODE(path.stat().st_mode), mode, path
            )
            self.assertEqual(path.stat().st_mtime_ns, mtime, path)

    def launch_installed(
        self, env: dict[str, str], launcher: Path
    ) -> tuple[subprocess.Popen, dict]:
        socket_path = (
            Path(env["XDG_RUNTIME_DIR"]) / "coinpaper-wayland.sock"
        )
        process = subprocess.Popen(
            [
                str(launcher),
                "run",
                "--adapter",
                "offscreen",
                "--offline",
                "--no-tray",
            ],
            cwd=env["XDG_DATA_HOME"],
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        deadline = time.monotonic() + 15.0
        status = None
        while time.monotonic() < deadline:
            if process.poll() is not None:
                output, error = process.communicate()
                self.fail(
                    "installed app exited early: "
                    f"{process.returncode} {output} {error}"
                )
            if socket_path.exists():
                probe = subprocess.run(
                    [str(launcher), "status"],
                    cwd=env["XDG_DATA_HOME"],
                    env=env,
                    capture_output=True,
                    text=True,
                    timeout=15,
                )
                if probe.returncode == 0:
                    parsed = json.loads(probe.stdout)
                    if parsed.get("running"):
                        status = parsed
                        break
            time.sleep(0.1)
        self.assertIsNotNone(status, "installed app did not start")
        return process, status

    def stop_installed(
        self,
        process: subprocess.Popen,
        env: dict[str, str],
        launcher: Path,
    ) -> None:
        try:
            if process.poll() is None:
                subprocess.run(
                    [str(launcher), "quit"],
                    cwd=env["XDG_DATA_HOME"],
                    env=env,
                    capture_output=True,
                    text=True,
                    timeout=15,
                )
                process.wait(timeout=10)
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

    def lock_is_available(self, env: dict[str, str]) -> bool:
        lock_path = (
            Path(env["XDG_RUNTIME_DIR"])
            / "coinpaper-wayland.sock.lock"
        )
        try:
            descriptor = os.open(
                lock_path,
                os.O_RDWR | getattr(os, "O_NOFOLLOW", 0),
            )
        except FileNotFoundError:
            return True
        try:
            try:
                fcntl.flock(
                    descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB
                )
            except BlockingIOError:
                return False
            try:
                fcntl.flock(descriptor, fcntl.LOCK_UN)
            except OSError:
                pass
            return True
        finally:
            os.close(descriptor)

    def test_update_preserves_user_data_and_foreign_files(self) -> None:
        base = self.root / "update-success"
        base.mkdir()
        env = self.base_env(base)
        install_dir = self.install_old(env)
        old_metadata = json.loads(
            (install_dir / "install.json").read_text(encoding="utf-8")
        )
        launcher = (
            Path(env["HOME"]) / ".local" / "bin" / "coinpaper-wayland"
        )
        launcher_target = os.readlink(launcher)
        foreign_file = install_dir / "foreign.txt"
        foreign_file.write_bytes(b"foreign file\n")
        os.chmod(foreign_file, 0o640)
        foreign_dir = install_dir / "foreign-dir"
        foreign_dir.mkdir()
        foreign_note = foreign_dir / "note.txt"
        foreign_note.write_bytes(b"foreign note\n")
        os.chmod(foreign_note, 0o600)
        settings = base / "config" / "coinpaper-wayland" / "settings.json"
        settings.parent.mkdir(parents=True)
        settings.write_text(
            json.dumps(
                {
                    "version": 1,
                    "language": "ru",
                    "autostart": True,
                    "defaults": {
                        "scene": "Landscape",
                        "symbol": "ETH",
                        "period": "7D",
                        "city": "London",
                    },
                    "monitors": {
                        "HDMI-A-1": {
                            "scene": "Blueprint",
                            "symbol": "SOL",
                            "period": "1H",
                            "city": "Moscow",
                        }
                    },
                }
            )
            + "\n",
            encoding="utf-8",
        )
        os.chmod(settings, 0o600)
        cache_file = (
            base / "cache" / "coinpaper-wayland" / "btc-24h.json"
        )
        cache_file.parent.mkdir(parents=True)
        cache_file.write_bytes(b'{"cached":true}\n')
        user_configs = [settings, cache_file]
        for relative, data in (
            ("config/sway/config", b"# sway\nexec swaybg\n"),
            ("config/hypr/hyprland.conf", b"# hypr\nexec-once = waybar\n"),
            ("config/niri/config.kdl", b"// niri\n"),
        ):
            path = base / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
            os.chmod(path, 0o640)
            user_configs.append(path)
        user_snapshots = self.snapshot_paths(user_configs)
        foreign_snapshots = self.snapshot_paths(
            [foreign_file, foreign_note]
        )
        result = self.run_update(env)
        self.assertEqual(
            result.returncode, 0, result.stderr + result.stdout
        )
        self.assertIn(
            f"Updated coinpaper-wayland w5.2 -> {KIT_VERSION}",
            result.stdout,
        )
        self.assertIn("were preserved", result.stdout)
        manifest = json.loads(
            (install_dir / "manifest.json").read_text(encoding="utf-8")
        )
        metadata = json.loads(
            (install_dir / "install.json").read_text(encoding="utf-8")
        )
        self.assertEqual(manifest["kit_version"], KIT_VERSION)
        self.assertEqual(metadata["kit_version"], KIT_VERSION)
        self.assertEqual(metadata["python"], old_metadata["python"])
        self.assertFalse((install_dir / "legacy-marker.txt").exists())
        self.assertTrue(
            (install_dir / "coinpaper_wayland" / "check_core.py").is_file()
        )
        self.assertEqual(
            (install_dir / "launch.py").read_bytes(),
            (self.new_kit / "launch.py").read_bytes(),
        )
        self.assertEqual(os.readlink(launcher), launcher_target)
        self.assert_paths_preserved(user_snapshots)
        self.assert_paths_preserved(foreign_snapshots)
        self.assertEqual(
            list(install_dir.rglob("*.tmp")), []
        )
        process, status = self.launch_installed(env, launcher)
        try:
            self.assertEqual(status["pid"], process.pid)
            self.assertIsNone(status["settings_error"])
        finally:
            self.stop_installed(process, env, launcher)
        self.assert_paths_preserved(user_snapshots)

    def test_update_rolls_back_partial_failure(self) -> None:
        base = self.root / "update-rollback"
        base.mkdir()
        env = self.base_env(base)
        install_dir = self.install_old(env)
        launcher = (
            Path(env["HOME"]) / ".local" / "bin" / "coinpaper-wayland"
        )
        launcher_target = os.readlink(launcher)
        foreign = install_dir / "foreign.txt"
        foreign.write_bytes(b"keep foreign\n")
        os.chmod(foreign, 0o640)
        settings = base / "config" / "coinpaper-wayland" / "settings.json"
        settings.parent.mkdir(parents=True)
        settings.write_bytes(b'{"version":1,"language":"en"}\n')
        user_snapshot = self.snapshot_paths([settings, foreign])
        old_snapshot = _file_snapshot(install_dir)
        real_write = installer._write_file_atomic
        calls = {"count": 0}

        def flaky_write(target, data, mode):
            calls["count"] += 1
            if calls["count"] == 3:
                raise OSError("simulated update write failure")
            return real_write(target, data, mode)

        with patch.object(
            installer,
            "_write_file_atomic",
            side_effect=flaky_write,
        ):
            with self.assertRaises(OSError) as raised:
                installer.update_kit(
                    self.new_kit,
                    env=env,
                    output=lambda message: None,
                )
        self.assertIn(
            "simulated update write failure", str(raised.exception)
        )
        self.assertEqual(_file_snapshot(install_dir), old_snapshot)
        self.assert_paths_preserved(user_snapshot)
        self.assertEqual(os.readlink(launcher), launcher_target)
        self.assertEqual(list(install_dir.rglob("*.tmp")), [])

    def test_update_reports_incomplete_rollback(self) -> None:
        base = self.root / "update-rollback-failure"
        base.mkdir()
        env = self.base_env(base)
        install_dir = self.install_old(env)
        settings = base / "config" / "coinpaper-wayland" / "settings.json"
        settings.parent.mkdir(parents=True)
        settings.write_bytes(b'{"version":1}\n')
        user_snapshot = self.snapshot_paths([settings])
        real_write = installer._write_file_atomic
        calls = {"count": 0}

        def failing_write(target, data, mode):
            calls["count"] += 1
            if calls["count"] == 3:
                raise OSError("update write failed")
            if calls["count"] >= 4:
                raise OSError("rollback write failed")
            return real_write(target, data, mode)

        with patch.object(
            installer,
            "_write_file_atomic",
            side_effect=failing_write,
        ):
            with self.assertRaises(installer.InstallError) as raised:
                installer.update_kit(
                    self.new_kit,
                    env=env,
                    output=lambda message: None,
                )
        message = str(raised.exception)
        self.assertIn("update write failed", message)
        self.assertIn("incomplete rollback", message)
        self.assertIn("rollback write failed", message)
        self.assert_paths_preserved(user_snapshot)
        self.assertTrue((install_dir / "manifest.json").is_file())

    def test_update_holds_lock_during_update_and_rollback(self) -> None:
        base = self.root / "update-lock"
        base.mkdir()
        env = self.base_env(base)
        install_dir = self.install_old(env)
        old_snapshot = _file_snapshot(install_dir)
        real_write = installer._write_file_atomic
        calls = {"count": 0}
        lock_checks: list[bool] = []
        second_update: list[subprocess.CompletedProcess[str]] = []

        def locked_write(target, data, mode):
            calls["count"] += 1
            lock_checks.append(self.lock_is_available(env))
            if calls["count"] == 1:
                second_update.append(self.run_update(env))
            if calls["count"] == 3:
                raise OSError("simulated update failure")
            return real_write(target, data, mode)

        with patch.object(
            installer,
            "_write_file_atomic",
            side_effect=locked_write,
        ):
            with self.assertRaises(OSError):
                installer.update_kit(
                    self.new_kit,
                    env=env,
                    output=lambda message: None,
                )
        self.assertEqual(_file_snapshot(install_dir), old_snapshot)
        self.assertGreaterEqual(calls["count"], 4)
        self.assertFalse(any(lock_checks))
        self.assertEqual(len(second_update), 1)
        self.assertNotEqual(second_update[0].returncode, 0)
        self.assertIn("running", second_update[0].stderr.lower())
        instance = SingleInstance(env=env)
        try:
            self.assertTrue(instance.acquire())
        finally:
            instance.release()

    def test_rollback_preserves_concurrent_change_to_untouched_file(
        self,
    ) -> None:
        base = self.root / "update-concurrent-untouched"
        base.mkdir()
        env = self.base_env(base)
        install_dir = self.install_old(env)
        launch = install_dir / "launch.py"
        old_launch = launch.read_bytes()
        real_write = installer._write_file_atomic
        calls = {"count": 0}
        concurrent = b"# concurrent launch edit\n"

        def concurrent_write(target, data, mode):
            calls["count"] += 1
            if calls["count"] == 2:
                launch.write_bytes(concurrent)
                raise OSError("simulated failure on second write")
            return real_write(target, data, mode)

        with patch.object(
            installer,
            "_write_file_atomic",
            side_effect=concurrent_write,
        ):
            with self.assertRaises(installer.InstallError) as raised:
                installer.update_kit(
                    self.new_kit,
                    env=env,
                    output=lambda message: None,
                )
        message = str(raised.exception)
        self.assertIn("simulated failure on second write", message)
        self.assertIn("incomplete rollback", message)
        self.assertIn(str(launch), message)
        self.assertIn("foreign change preserved", message)
        self.assertEqual(launch.read_bytes(), concurrent)
        self.assertNotEqual(launch.read_bytes(), old_launch)
        self.assertFalse(
            (
                install_dir
                / "coinpaper_wayland"
                / "check_core.py"
            ).exists()
        )
        self.assertEqual(
            json.loads(
                (install_dir / "install.json").read_text(
                    encoding="utf-8"
                )
            )["kit_version"],
            "w5.2",
        )

    def test_rollback_preserves_concurrent_change_to_updated_file(
        self,
    ) -> None:
        base = self.root / "update-concurrent-updated"
        base.mkdir()
        env = self.base_env(base)
        install_dir = self.install_old(env)
        launch = install_dir / "launch.py"
        real_write = installer._write_file_atomic
        calls = {"count": 0}
        written: list[Path] = []
        concurrent = b"# concurrent edit after update\n"

        def concurrent_write(target, data, mode):
            calls["count"] += 1
            if calls["count"] < 4:
                real_write(target, data, mode)
                written.append(Path(target))
                return
            if calls["count"] == 4:
                self.assertIn(launch, written)
                launch.write_bytes(concurrent)
                raise OSError("simulated failure after update write")
            return real_write(target, data, mode)

        with patch.object(
            installer,
            "_write_file_atomic",
            side_effect=concurrent_write,
        ):
            with self.assertRaises(installer.InstallError) as raised:
                installer.update_kit(
                    self.new_kit,
                    env=env,
                    output=lambda message: None,
                )
        message = str(raised.exception)
        self.assertIn(
            "simulated failure after update write", message
        )
        self.assertIn("incomplete rollback", message)
        self.assertIn(str(launch), message)
        self.assertIn("foreign change preserved", message)
        self.assertEqual(launch.read_bytes(), concurrent)
        self.assertEqual(
            json.loads(
                (install_dir / "install.json").read_text(
                    encoding="utf-8"
                )
            )["kit_version"],
            "w5.2",
        )
        self.assertTrue(
            (install_dir / "legacy-marker.txt").is_file()
        )

    def test_update_refuses_foreign_install_and_running_instance(
        self,
    ) -> None:
        base_foreign = self.root / "foreign-install"
        base_foreign.mkdir()
        env_foreign = self.base_env(base_foreign)
        install_dir = (
            Path(env_foreign["XDG_DATA_HOME"]) / "coinpaper-wayland"
        )
        install_dir.mkdir(parents=True)
        sentinel = install_dir / "keep.txt"
        sentinel.write_bytes(b"foreign data\n")
        (install_dir / "manifest.json").write_text(
            "{}\n", encoding="utf-8"
        )
        before_foreign = _file_snapshot(install_dir)
        result = self.run_update(env_foreign)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("existing installation", result.stderr.lower())
        self.assertEqual(_file_snapshot(install_dir), before_foreign)
        self.assertFalse(
            (
                Path(env_foreign["HOME"])
                / ".local"
                / "bin"
                / "coinpaper-wayland"
            ).exists()
        )
        instance = SingleInstance(env=env_foreign)
        try:
            self.assertTrue(instance.acquire())
        finally:
            instance.release()

        base_running = self.root / "running-update"
        base_running.mkdir()
        env_running = self.base_env(base_running)
        running_dir = self.install_old(env_running)
        launcher = (
            Path(env_running["HOME"])
            / ".local"
            / "bin"
            / "coinpaper-wayland"
        )
        old_snapshot = _file_snapshot(running_dir)
        process, status = self.launch_installed(
            env_running, launcher
        )
        try:
            self.assertEqual(status["pid"], process.pid)
            result = self.run_update(env_running)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("running", result.stderr.lower())
            self.assertEqual(_file_snapshot(running_dir), old_snapshot)
            probe = subprocess.run(
                [str(launcher), "status"],
                cwd=env_running["XDG_DATA_HOME"],
                env=env_running,
                capture_output=True,
                text=True,
                timeout=15,
            )
            self.assertEqual(probe.returncode, 0, probe.stderr)
            self.assertEqual(
                json.loads(probe.stdout)["pid"], process.pid
            )
        finally:
            self.stop_installed(process, env_running, launcher)

    def test_update_preflight_failure_preserves_installation(self) -> None:
        base = self.root / "update-preflight-failure"
        base.mkdir()
        env = self.base_env(base)
        install_dir = self.install_old(env)
        launcher = (
            Path(env["HOME"]) / ".local" / "bin" / "coinpaper-wayland"
        )
        launcher_target = os.readlink(launcher)
        settings = base / "config" / "coinpaper-wayland" / "settings.json"
        settings.parent.mkdir(parents=True)
        settings.write_bytes(b'{"version":1,"language":"en"}\n')
        cache = base / "cache" / "coinpaper-wayland" / "btc-24h.json"
        cache.parent.mkdir(parents=True)
        cache.write_bytes(b'{"cached":true}\n')
        user_snapshot = self.snapshot_paths([settings, cache])
        old_snapshot = _file_snapshot(install_dir)
        broken = base / "broken-kit"
        shutil.copytree(self.new_kit, broken, symlinks=True)
        helper = next(
            broken.glob(
                ".local/coinpaper-wayland/"
                "liblayershell_helper_*.so"
            )
        )
        data = helper.read_bytes()
        self.assertIn(b"Qt_6.12", data)
        helper.write_bytes(data.replace(b"Qt_6.12", b"Qt_6.99"))
        manifest = build_manifest(broken)
        write_manifest(broken, manifest)
        verify_kit(broken)
        result = subprocess.run(
            [str(broken / "install.sh"), "--update"],
            cwd=env["HOME"],
            env=env,
            capture_output=True,
            text=True,
            timeout=120,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Layer Shell helper", result.stderr)
        self.assertIn("Qt_6.99", result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        self.assertEqual(_file_snapshot(install_dir), old_snapshot)
        self.assertTrue(launcher.is_symlink())
        self.assertEqual(os.readlink(launcher), launcher_target)
        self.assert_paths_preserved(user_snapshot)

    def test_update_rejects_helper_path_mismatch_preserving_installation(
        self,
    ) -> None:
        base = self.root / "update-helper-name-mismatch"
        base.mkdir()
        env = self.base_env(base)
        install_dir = self.install_old(env)
        launcher = (
            Path(env["HOME"]) / ".local" / "bin" / "coinpaper-wayland"
        )
        launcher_target = os.readlink(launcher)
        settings = base / "config" / "coinpaper-wayland" / "settings.json"
        settings.parent.mkdir(parents=True)
        settings.write_bytes(b'{"version":1,"language":"en"}\n')
        user_snapshot = self.snapshot_paths([settings])
        old_snapshot = _file_snapshot(install_dir)
        broken = base / "broken-kit"
        shutil.copytree(self.new_kit, broken, symlinks=True)
        helper = next(
            broken.glob(
                ".local/coinpaper-wayland/"
                "liblayershell_helper_*.so"
            )
        )
        expected_name = helper.name
        renamed = helper.with_name(
            "liblayershell_helper_0000000000000000.so"
        )
        helper.rename(renamed)
        manifest = build_manifest(broken)
        write_manifest(broken, manifest)
        with self.assertRaisesRegex(
            DeliveryError, "does not match its source digest"
        ):
            verify_kit(broken)
        result = subprocess.run(
            [str(broken / "install.sh"), "--update"],
            cwd=env["HOME"],
            env=env,
            capture_output=True,
            text=True,
            timeout=120,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Layer Shell helper", result.stderr)
        self.assertIn("does not match its source digest", result.stderr)
        self.assertIn(expected_name, result.stderr)
        self.assertIn(renamed.name, result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        self.assertEqual(_file_snapshot(install_dir), old_snapshot)
        self.assertTrue(launcher.is_symlink())
        self.assertEqual(os.readlink(launcher), launcher_target)
        self.assert_paths_preserved(user_snapshot)

    def test_uninstall_after_update_from_w52(self) -> None:
        base = self.root / "update-then-uninstall"
        base.mkdir()
        env = self.base_env(base)
        install_dir = self.install_old(env)
        launcher = (
            Path(env["HOME"]) / ".local" / "bin" / "coinpaper-wayland"
        )
        config = Path(env["XDG_CONFIG_HOME"]) / "sway" / "config"
        config.parent.mkdir(parents=True)
        original_config = b"# user sway\nset $mod Mod4\n"
        config.write_bytes(original_config)
        os.chmod(config, 0o640)
        manager = AutostartManager(
            env=env, launch_command=["coinpaper-wayland"]
        )
        manager.enable("sway")
        settings = base / "config" / "coinpaper-wayland" / "settings.json"
        settings.parent.mkdir(parents=True)
        settings.write_bytes(b'{"version":1,"language":"en"}\n')
        os.chmod(settings, 0o600)
        cache = base / "cache" / "coinpaper-wayland" / "eth-1h.json"
        cache.parent.mkdir(parents=True)
        cache.write_bytes(b'{"keep":true}\n')
        snapshots = self.snapshot_paths([settings, cache])
        updated = self.run_update(env)
        self.assertEqual(
            updated.returncode, 0,
            updated.stderr + updated.stdout,
        )
        self.assertEqual(
            json.loads(
                (install_dir / "install.json").read_text(
                    encoding="utf-8"
                )
            )["kit_version"],
            KIT_VERSION,
        )
        removed = subprocess.run(
            [str(self.new_kit / "uninstall.sh")],
            cwd=env["HOME"],
            env=env,
            capture_output=True,
            text=True,
            timeout=120,
        )
        self.assertEqual(
            removed.returncode, 0,
            removed.stderr + removed.stdout,
        )
        self.assertFalse(install_dir.exists())
        self.assertFalse(launcher.exists())
        self.assertEqual(config.read_bytes(), original_config)
        self.assertEqual(
            stat.S_IMODE(config.stat().st_mode), 0o640
        )
        self.assertFalse(manager.is_enabled("sway"))
        self.assert_paths_preserved(snapshots)


if __name__ == "__main__":
    unittest.main()
