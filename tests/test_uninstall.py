"""Targeted tests for W5.4 safe uninstallation."""

from __future__ import annotations

import json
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
from coinpaper_wayland.delivery import KIT_VERSION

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


class UninstallTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        if not CORE_REPO.is_dir():
            raise unittest.SkipTest("Coinpaper Core repository is unavailable")
        cls._temporary = tempfile.TemporaryDirectory(
            prefix="coinpaper-uninstall-test-"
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
        cls.kit = _extract_archive(
            archive, cls.root / "kit-extract"
        )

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

    def install(self, env: dict[str, str]) -> Path:
        return installer.install_kit(
            self.kit,
            env=env,
            output=lambda message: None,
        )

    def run_uninstall(
        self,
        env: dict[str, str],
        *,
        wrapper: bool = False,
    ) -> subprocess.CompletedProcess[str]:
        command = (
            [str(self.kit / "uninstall.sh")]
            if wrapper
            else [str(self.kit / "install.sh"), "--uninstall"]
        )
        return subprocess.run(
            command,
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

    def test_clean_uninstall_removes_app_and_autostart_preserves_data(
        self,
    ) -> None:
        base = self.root / "clean-uninstall"
        base.mkdir()
        env = self.base_env(base)
        install_dir = self.install(env)
        launcher = (
            Path(env["HOME"]) / ".local" / "bin" / "coinpaper-wayland"
        )
        config_dir = Path(env["XDG_CONFIG_HOME"])
        configs = {
            "hyprland": (
                config_dir / "hypr" / "hyprland.conf",
                b"# user hypr\nbind = SUPER, Q, killactive\n",
            ),
            "sway": (
                config_dir / "sway" / "config",
                b"# user sway\nset $mod Mod4\n",
            ),
            "niri": (
                config_dir / "niri" / "config.kdl",
                b"// user niri\n",
            ),
        }
        original_configs: dict[Path, tuple[bytes, int]] = {}
        for path, data in configs.values():
            path.parent.mkdir(parents=True)
            path.write_bytes(data)
            os.chmod(path, 0o640)
            original_configs[path] = (data, 0o640)
        extra_config = config_dir / "sway" / "extra.conf"
        extra_config.write_bytes(b"# untouched\n")
        os.chmod(extra_config, 0o600)
        manager = AutostartManager(
            env=env, launch_command=["coinpaper-wayland"]
        )
        for name in ("hyprland", "sway", "niri"):
            manager.enable(name)
        self.assertTrue(manager.is_enabled("sway"))
        self.assertTrue(manager.is_enabled("hyprland"))
        self.assertTrue(manager.is_enabled("niri"))
        settings = base / "config" / "coinpaper-wayland" / "settings.json"
        settings.parent.mkdir(parents=True)
        settings.write_text(
            '{"version":1,"language":"ru","autostart":true}\n',
            encoding="utf-8",
        )
        os.chmod(settings, 0o600)
        cache = base / "cache" / "coinpaper-wayland" / "btc-24h.json"
        cache.parent.mkdir(parents=True)
        cache.write_bytes(b'{"cached":true}\n')
        user_snapshots = self.snapshot_paths(
            [settings, cache, extra_config]
        )
        result = self.run_uninstall(env)
        self.assertEqual(
            result.returncode, 0, result.stderr + result.stdout
        )
        self.assertIn("Removed Coinpaper Wayland", result.stdout)
        self.assertIn("autostart", result.stdout.lower())
        self.assertFalse(install_dir.exists())
        self.assertFalse(launcher.is_symlink())
        self.assertFalse(launcher.exists())
        for path, (data, mode) in original_configs.items():
            self.assertEqual(path.read_bytes(), data, path)
            self.assertEqual(
                stat.S_IMODE(path.stat().st_mode), mode, path
            )
        self.assert_paths_preserved(user_snapshots)
        for name in ("hyprland", "sway", "niri"):
            self.assertFalse(manager.is_enabled(name))
        second = self.run_uninstall(env)
        self.assertEqual(
            second.returncode, 0, second.stderr + second.stdout
        )
        self.assertIn("not installed", second.stdout.lower())
        self.assert_paths_preserved(user_snapshots)
        for path, (data, mode) in original_configs.items():
            self.assertEqual(path.read_bytes(), data, path)

    def test_uninstall_preserves_foreign_and_modified_files(self) -> None:
        base = self.root / "preserving-uninstall"
        base.mkdir()
        env = self.base_env(base)
        install_dir = self.install(env)
        launcher = (
            Path(env["HOME"]) / ".local" / "bin" / "coinpaper-wayland"
        )
        modified = install_dir / "README.md"
        modified.write_bytes(b"# user modified readme\n")
        os.chmod(modified, 0o600)
        foreign = install_dir / "foreign.txt"
        foreign.write_bytes(b"foreign file\n")
        os.chmod(foreign, 0o640)
        foreign_dir = install_dir / "notes"
        foreign_dir.mkdir()
        note = foreign_dir / "keep.txt"
        note.write_bytes(b"keep note\n")
        os.chmod(note, 0o600)
        settings = base / "config" / "coinpaper-wayland" / "settings.json"
        settings.parent.mkdir(parents=True)
        settings.write_bytes(b'{"version":1}\n')
        cache = base / "cache" / "coinpaper-wayland" / "keep.json"
        cache.parent.mkdir(parents=True)
        cache.write_bytes(b'{"keep":true}\n')
        kept_paths = [modified, foreign, note, settings, cache]
        snapshots = self.snapshot_paths(kept_paths)
        result = self.run_uninstall(env, wrapper=True)
        self.assertEqual(
            result.returncode, 0, result.stderr + result.stdout
        )
        self.assertIn("Preserved", result.stdout)
        self.assertIn(str(modified), result.stdout)
        self.assertIn(str(foreign), result.stdout)
        self.assert_paths_preserved(snapshots)
        self.assertTrue(install_dir.is_dir())
        self.assertFalse((install_dir / "manifest.json").exists())
        self.assertFalse((install_dir / "install.json").exists())
        self.assertFalse(
            (install_dir / "coinpaper_wayland").exists()
        )
        self.assertFalse((install_dir / "core").exists())
        self.assertFalse((install_dir / "launch.py").exists())
        self.assertFalse(
            (install_dir / "coinpaper-wayland").exists()
        )
        self.assertFalse(launcher.exists())
        second = self.run_uninstall(env)
        self.assertEqual(
            second.returncode, 0, second.stderr + second.stdout
        )
        self.assertIn("not installed", second.stdout.lower())
        self.assertIn("preserved", second.stdout.lower())
        self.assert_paths_preserved(snapshots)
        self.assertTrue(install_dir.is_dir())

    def test_uninstall_refuses_copied_manifest_without_install_json(
        self,
    ) -> None:
        base = self.root / "copied-manifest-uninstall"
        base.mkdir()
        env = self.base_env(base)
        target = Path(env["XDG_DATA_HOME"]) / "coinpaper-wayland"
        target.mkdir(parents=True)
        shutil.copy2(self.kit / "manifest.json", target / "manifest.json")
        shutil.copy2(self.kit / "README.md", target / "README.md")
        before = _file_snapshot(target)
        config = Path(env["XDG_CONFIG_HOME"]) / "sway" / "config"
        config.parent.mkdir(parents=True)
        config.write_bytes(b"# user sway\n")
        os.chmod(config, 0o640)
        manager = AutostartManager(
            env=env, launch_command=["coinpaper-wayland"]
        )
        manager.enable("sway")
        config_before = self.snapshot_paths([config])
        result = self.run_uninstall(env)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("missing install.json", result.stderr)
        self.assertEqual(_file_snapshot(target), before)
        self.assert_paths_preserved(config_before)
        self.assertTrue(manager.is_enabled("sway"))

    def test_uninstall_preserves_directory_and_launcher_replaced_mid_run(
        self,
    ) -> None:
        base = self.root / "replaced-during-uninstall"
        base.mkdir()
        env = self.base_env(base)
        install_dir = self.install(env)
        launcher = (
            Path(env["HOME"]) / ".local" / "bin" / "coinpaper-wayland"
        )
        saved = base / "saved-install"
        replacement = base / "replacement-install"
        shutil.copytree(install_dir, replacement, symlinks=True)
        old_snapshot = _file_snapshot(install_dir)
        replacement_snapshot = _file_snapshot(replacement)
        real_unlink = installer._unlink_path
        swapped = {"done": False}

        def replacing_directory_unlink(path):
            if not swapped["done"]:
                swapped["done"] = True
                os.rename(install_dir, saved)
                os.rename(replacement, install_dir)
            return real_unlink(path)

        with patch.object(
            installer,
            "_unlink_path",
            side_effect=replacing_directory_unlink,
        ):
            with self.assertRaises(installer.InstallError) as raised:
                installer.uninstall_kit(
                    env=env, output=lambda message: None
                )
        message = str(raised.exception)
        self.assertIn("incomplete uninstallation", message)
        self.assertIn(str(install_dir), message)
        self.assertIn("replaced", message)
        self.assertTrue(swapped["done"])
        self.assertEqual(_file_snapshot(install_dir), replacement_snapshot)
        self.assertEqual(_file_snapshot(saved), old_snapshot)

        base_launcher = self.root / "replaced-launcher-uninstall"
        base_launcher.mkdir()
        env_launcher = self.base_env(base_launcher)
        launcher_dir = self.install(env_launcher)
        launcher = (
            Path(env_launcher["HOME"])
            / ".local"
            / "bin"
            / "coinpaper-wayland"
        )
        real_unlink = installer._unlink_path
        replaced = {"done": False}
        new_content = b"#!/bin/sh\n# foreign replacement\n"

        def replacing_launcher_unlink(path):
            if not replaced["done"] and Path(path) == launcher:
                replaced["done"] = True
                launcher.unlink()
                launcher.write_bytes(new_content)
                os.chmod(launcher, 0o755)
            return real_unlink(path)

        with patch.object(
            installer,
            "_unlink_path",
            side_effect=replacing_launcher_unlink,
        ):
            with self.assertRaises(installer.InstallError) as raised:
                installer.uninstall_kit(
                    env=env_launcher,
                    output=lambda message: None,
                )
        message = str(raised.exception)
        self.assertIn("incomplete uninstallation", message)
        self.assertIn(str(launcher), message)
        self.assertIn("preserved", message)
        self.assertTrue(replaced["done"])
        self.assertEqual(launcher.read_bytes(), new_content)
        self.assertTrue((launcher_dir / "manifest.json").is_file())

    def test_uninstall_preserves_conflicting_install_json_on_restore(
        self,
    ) -> None:
        base = self.root / "restore-conflict"
        base.mkdir()
        env = self.base_env(base)
        install_dir = self.install(env)
        manifest_path = install_dir / "manifest.json"
        metadata_path = install_dir / "install.json"
        old_manifest = manifest_path.read_bytes()
        new_metadata = b'{"new":"concurrent metadata"}\n'
        real_unlink = installer._unlink_path
        injected = {"done": False}

        def failing_manifest_unlink(path):
            if Path(path) == manifest_path and not injected["done"]:
                injected["done"] = True
                metadata_path.write_bytes(new_metadata)
                os.chmod(metadata_path, 0o644)
                raise OSError("simulated manifest unlink failure")
            return real_unlink(path)

        with patch.object(
            installer,
            "_unlink_path",
            side_effect=failing_manifest_unlink,
        ):
            with self.assertRaises(installer.InstallError) as raised:
                installer.uninstall_kit(
                    env=env, output=lambda message: None
                )
        message = str(raised.exception)
        self.assertIn("incomplete uninstallation", message)
        self.assertIn("simulated manifest unlink failure", message)
        self.assertIn(str(metadata_path), message)
        self.assertIn("existing file preserved", message)
        self.assertEqual(metadata_path.read_bytes(), new_metadata)
        self.assertEqual(manifest_path.read_bytes(), old_manifest)
        self.assertEqual(
            list(install_dir.glob(".install.json.restore-*.tmp")), []
        )

    def test_uninstall_restores_removed_install_json_atomically(
        self,
    ) -> None:
        base = self.root / "restore-clean"
        base.mkdir()
        env = self.base_env(base)
        install_dir = self.install(env)
        manifest_path = install_dir / "manifest.json"
        metadata_path = install_dir / "install.json"
        old_metadata = metadata_path.read_bytes()
        old_manifest = manifest_path.read_bytes()
        settings = base / "config" / "coinpaper-wayland" / "settings.json"
        settings.parent.mkdir(parents=True)
        settings.write_bytes(b'{"version":1}\n')
        settings_snapshot = self.snapshot_paths([settings])
        real_unlink = installer._unlink_path
        injected = {"done": False}

        def failing_manifest_unlink(path):
            if Path(path) == manifest_path and not injected["done"]:
                injected["done"] = True
                raise OSError("simulated manifest unlink failure")
            return real_unlink(path)

        with patch.object(
            installer,
            "_unlink_path",
            side_effect=failing_manifest_unlink,
        ):
            with self.assertRaises(installer.InstallError) as raised:
                installer.uninstall_kit(
                    env=env, output=lambda message: None
                )
        message = str(raised.exception)
        self.assertIn("incomplete uninstallation", message)
        self.assertIn("simulated manifest unlink failure", message)
        self.assertTrue(metadata_path.is_file())
        self.assertEqual(metadata_path.read_bytes(), old_metadata)
        self.assertEqual(
            stat.S_IMODE(metadata_path.stat().st_mode), 0o644
        )
        self.assertEqual(manifest_path.read_bytes(), old_manifest)
        self.assert_paths_preserved(settings_snapshot)
        resumed = self.run_uninstall(env)
        self.assertEqual(
            resumed.returncode, 0, resumed.stderr + resumed.stdout
        )
        self.assertFalse(install_dir.exists())
        self.assert_paths_preserved(settings_snapshot)

    def test_uninstall_refuses_foreign_install_and_running_instance(
        self,
    ) -> None:
        base_foreign = self.root / "foreign-uninstall"
        base_foreign.mkdir()
        env_foreign = self.base_env(base_foreign)
        target = Path(env_foreign["XDG_DATA_HOME"]) / "coinpaper-wayland"
        target.mkdir(parents=True)
        sentinel = target / "keep.txt"
        sentinel.write_bytes(b"foreign data\n")
        (target / "manifest.json").write_text(
            "{}\n", encoding="utf-8"
        )
        before = _file_snapshot(target)
        result = self.run_uninstall(env_foreign)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("refusing to uninstall", result.stderr.lower())
        self.assertIn("coinpaper", result.stderr.lower())
        self.assertEqual(_file_snapshot(target), before)

        base_launcher = self.root / "foreign-launcher-uninstall"
        base_launcher.mkdir()
        env_launcher = self.base_env(base_launcher)
        install_dir = self.install(env_launcher)
        launcher = (
            Path(env_launcher["HOME"])
            / ".local"
            / "bin"
            / "coinpaper-wayland"
        )
        launcher.unlink()
        launcher.write_bytes(b"#!/bin/sh\necho foreign\n")
        os.chmod(launcher, 0o755)
        result = self.run_uninstall(env_launcher)
        self.assertEqual(
            result.returncode, 0, result.stderr + result.stdout
        )
        self.assertIn("foreign or modified launcher preserved", result.stdout)
        self.assertEqual(
            launcher.read_bytes(), b"#!/bin/sh\necho foreign\n"
        )
        self.assertFalse(install_dir.exists())

        base_running = self.root / "running-uninstall"
        base_running.mkdir()
        env_running = self.base_env(base_running)
        running_dir = self.install(env_running)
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
            result = self.run_uninstall(env_running)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("running", result.stderr.lower())
            self.assertEqual(_file_snapshot(running_dir), old_snapshot)
            self.assertTrue(launcher.is_symlink())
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
        after = self.run_uninstall(env_running)
        self.assertEqual(after.returncode, 0, after.stderr)
        self.assertFalse(running_dir.exists())

    def test_uninstall_partial_failure_is_resumable(self) -> None:
        base = self.root / "resume-uninstall"
        base.mkdir()
        env = self.base_env(base)
        install_dir = self.install(env)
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
        settings.write_bytes(b'{"version":1}\n')
        snapshot = self.snapshot_paths([settings])
        target_file = install_dir / "core" / "Stage.qml"
        real_unlink = installer._unlink_path
        failed = {"done": False}

        def flaky_unlink(path):
            if Path(path) == target_file and not failed["done"]:
                failed["done"] = True
                raise OSError("simulated unlink failure")
            return real_unlink(path)

        messages: list[str] = []
        with patch.object(
            installer, "_unlink_path", side_effect=flaky_unlink
        ):
            with self.assertRaises(installer.InstallError) as raised:
                installer.uninstall_kit(
                    env=env, output=messages.append
                )
        message = str(raised.exception)
        self.assertIn("incomplete uninstallation", message)
        self.assertIn(str(target_file), message)
        self.assertTrue((install_dir / "manifest.json").is_file())
        self.assertTrue((install_dir / "install.json").is_file())
        self.assertTrue(target_file.is_file())
        self.assert_paths_preserved(snapshot)
        self.assertEqual(config.read_bytes(), original_config)
        resumed = self.run_uninstall(env)
        self.assertEqual(
            resumed.returncode, 0, resumed.stderr + resumed.stdout
        )
        self.assertFalse(install_dir.exists())
        self.assert_paths_preserved(snapshot)
        self.assertEqual(config.read_bytes(), original_config)
        again = self.run_uninstall(env)
        self.assertEqual(
            again.returncode, 0, again.stderr + again.stdout
        )
        self.assertIn("not installed", again.stdout.lower())


if __name__ == "__main__":
    unittest.main()
