"""Targeted tests for the reproducible standalone W5.2 installation kit."""

from __future__ import annotations

import importlib.util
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

from coinpaper_wayland import __version__, installer
from coinpaper_wayland.autostart import (
    AutostartManager,
    default_launch_command,
)
from coinpaper_wayland.delivery import (
    DESKTOP_NAME,
    DeliveryError,
    ICON_KIT_PATH,
    KIT_VERSION,
    build_manifest,
    sha256_file,
    verify_kit,
    write_manifest,
)

PROJECT_ROOT = Path(__file__).resolve().parents[1]
CORE_REPO = PROJECT_ROOT.parent / "coinpaper-core"
BUILD_SCRIPT = PROJECT_ROOT / "tools" / "build-install-kit.py"
ARCHIVE_NAME = f"coinpaper-wayland-install-{KIT_VERSION}.zip"


class InstallKitTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        if not CORE_REPO.is_dir():
            raise unittest.SkipTest("Coinpaper Core repository is unavailable")
        cls._temporary = tempfile.TemporaryDirectory(
            prefix="coinpaper-install-test-"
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
        cls.archive = output / ARCHIVE_NAME
        cls.checksum = output / f"{ARCHIVE_NAME}.sha256"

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

    def extract_kit(self, base: Path, name: str = "kit") -> Path:
        target = base / name
        target.mkdir(parents=True)
        with zipfile.ZipFile(self.archive) as archive:
            for info in archive.infolist():
                member = Path(info.filename)
                if member.is_absolute() or ".." in member.parts:
                    raise AssertionError(
                        f"unsafe archive path: {info.filename}"
                    )
            archive.extractall(target)
            for info in archive.infolist():
                if info.is_dir():
                    continue
                mode = (info.external_attr >> 16) & 0o777
                os.chmod(target / info.filename, mode or 0o644)
        roots = [path for path in target.iterdir() if path.is_dir()]
        self.assertEqual(len(roots), 1)
        return roots[0]

    def run_installer(
        self,
        kit: Path,
        env: dict[str, str],
        *args: str,
    ) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [str(kit / "install.sh"), *args],
            cwd=env["HOME"],
            env=env,
            capture_output=True,
            text=True,
            timeout=120,
        )

    def test_build_is_reproducible_and_manifest_matches_archive(self) -> None:
        self.assertEqual(KIT_VERSION, "0.1.0")
        self.assertEqual(__version__, KIT_VERSION)
        second_output = self.root / "dist-second"
        result = subprocess.run(
            [
                sys.executable,
                "-B",
                str(BUILD_SCRIPT),
                "--core-repo",
                str(CORE_REPO),
                "--output-dir",
                str(second_output),
            ],
            cwd=PROJECT_ROOT,
            env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
            capture_output=True,
            text=True,
            timeout=120,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        second_archive = second_output / ARCHIVE_NAME
        self.assertEqual(
            self.archive.read_bytes(), second_archive.read_bytes()
        )
        self.assertEqual(
            self.checksum.read_text(encoding="utf-8"),
            (second_output / f"{ARCHIVE_NAME}.sha256").read_text(
                encoding="utf-8"
            ),
        )
        digest = sha256_file(self.archive)
        self.assertEqual(
            self.checksum.read_text(encoding="utf-8"),
            f"{digest}  {ARCHIVE_NAME}\n",
        )
        with zipfile.ZipFile(self.archive) as archive:
            names = archive.namelist()
            self.assertEqual(names, sorted(names))
            prefix = f"coinpaper-wayland-{KIT_VERSION}/"
            self.assertTrue(
                all(name.startswith(prefix) for name in names)
            )
            relative = {
                name[len(prefix) :] for name in names
            }
        for required in (
            "core/Stage.qml",
            "core/LICENSE",
            "core/ORIGIN.md",
            "core/data/NOTICE.md",
            "core/data/SunCalc-LICENSE.txt",
            "core.lock",
            "manifest.json",
            "install.py",
            "install.sh",
            "uninstall.sh",
            "launch.py",
            "LICENSE",
            "THIRD_PARTY_NOTICES.md",
            "CHANGELOG.md",
            "CHANGELOG.ru.md",
            "RELEASE_NOTES.md",
            "RELEASE_NOTES.ru.md",
            "QUICKSTART.md",
            "QUICKSTART.ru.md",
            "COMPATIBILITY.md",
            "COMPATIBILITY.ru.md",
            "coinpaper_wayland/application.py",
            DESKTOP_NAME,
            ICON_KIT_PATH,
        ):
            self.assertIn(required, relative)
        self.assertFalse(
            any(
                "__pycache__" in name or name.endswith(".pyc")
                for name in relative
            )
        )
        kit = self.extract_kit(self.root / "repro-extract")
        manifest = verify_kit(kit)
        self.assertEqual(manifest["core"]["tag"], "v0.1.6")
        self.assertEqual(manifest["core"]["files"], 27)
        self.assertEqual(
            (kit / "LICENSE").read_bytes(),
            (PROJECT_ROOT / "LICENSE").read_bytes(),
        )
        self.assertEqual(
            (kit / "THIRD_PARTY_NOTICES.md").read_bytes(),
            (PROJECT_ROOT / "THIRD_PARTY_NOTICES.md").read_bytes(),
        )
        for relative in (DESKTOP_NAME, ICON_KIT_PATH):
            self.assertEqual(
                (kit / relative).read_bytes(),
                (PROJECT_ROOT / "packaging" / relative).read_bytes(),
                relative,
            )
        for name in (
            "CHANGELOG.md",
            "CHANGELOG.ru.md",
            "RELEASE_NOTES.md",
            "RELEASE_NOTES.ru.md",
            "QUICKSTART.md",
            "QUICKSTART.ru.md",
            "COMPATIBILITY.md",
            "COMPATIBILITY.ru.md",
        ):
            self.assertEqual(
                (kit / name).read_bytes(),
                (PROJECT_ROOT / name).read_bytes(),
                name,
            )
        self.assertEqual(
            manifest["kit_version"], "0.1.0"
        )
        self.assertEqual(
            self.archive.name,
            f"coinpaper-wayland-install-{KIT_VERSION}.zip",
        )
        lock = json.loads(
            (kit / "core.lock").read_text(encoding="utf-8")
        )
        core_hashes = {
            entry["path"]: entry["sha256"]
            for entry in lock["files"]
        }
        for license_path in lock["licenses"]:
            self.assertEqual(
                sha256_file(kit / "core" / license_path),
                core_hashes[license_path],
                license_path,
            )

    def test_clean_install_preserves_user_files_and_launches_standalone(
        self,
    ) -> None:
        base = self.root / "clean-install"
        base.mkdir()
        kit = self.extract_kit(base)
        env = self.base_env(base)
        settings = base / "config" / "coinpaper-wayland" / "settings.json"
        settings.parent.mkdir(parents=True)
        settings.write_text(
            json.dumps(
                {
                    "version": 1,
                    "language": "auto",
                    "autostart": False,
                    "defaults": {
                        "scene": "Aurora",
                        "symbol": "BTC",
                        "period": "24H",
                        "city": "Moscow",
                    },
                    "monitors": {},
                }
            )
            + "\n",
            encoding="utf-8",
        )
        user_files = [settings]
        for relative, data in (
            ("config/sway/config", b"# user sway\nset $mod Mod4\n"),
            ("config/hypr/hyprland.conf", b"# user hypr\n"),
            ("config/niri/config.kdl", b"// user niri\n"),
            ("config/coinpaper-wayland/user-note.txt", b"keep me\n"),
            ("cache/coinpaper-wayland/existing.txt", b"cached\n"),
        ):
            path = base / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
            os.chmod(path, 0o640 if len(data) % 2 else 0o600)
            user_files.append(path)
        snapshots = {
            path: (
                path.read_bytes(),
                stat.S_IMODE(path.stat().st_mode),
                path.stat().st_mtime_ns,
            )
            for path in user_files
        }

        installed = self.run_installer(kit, env)
        self.assertEqual(
            installed.returncode, 0, installed.stderr + installed.stdout
        )
        self.assertIn("Bundled Core v0.1.6", installed.stdout)
        self.assertIn("was not modified", installed.stdout)
        self.assertIn(
            "Layer Shell helper loaded by selected Python",
            installed.stdout,
        )
        install_dir = Path(env["XDG_DATA_HOME"]) / "coinpaper-wayland"
        launcher = Path(env["HOME"]) / ".local" / "bin" / "coinpaper-wayland"
        self.assertTrue(install_dir.is_dir())
        self.assertTrue(launcher.is_symlink())
        self.assertEqual(
            launcher.resolve(),
            (install_dir / "coinpaper-wayland").resolve(),
        )
        self.assertTrue((install_dir / "core" / "Stage.qml").is_file())
        self.assertTrue((install_dir / "core.lock").is_file())
        self.assertTrue((install_dir / "LICENSE").is_file())
        self.assertTrue(
            (install_dir / "THIRD_PARTY_NOTICES.md").is_file()
        )
        for name in (
            "CHANGELOG.md",
            "RELEASE_NOTES.md",
            "QUICKSTART.md",
            "COMPATIBILITY.md",
        ):
            self.assertTrue((install_dir / name).is_file(), name)
        self.assertTrue(
            list(
                (install_dir / ".local" / "coinpaper-wayland").glob(
                    "liblayershell_helper_*.so"
                )
            )
        )
        metadata = json.loads(
            (install_dir / "install.json").read_text(encoding="utf-8")
        )
        self.assertEqual(metadata["kit_version"], KIT_VERSION)
        self.assertEqual(metadata["core"]["tag"], "v0.1.6")
        self.assertFalse(
            (Path(env["XDG_DATA_HOME"]) / "coinpaper-core").exists()
        )
        for path, (data, mode, mtime) in snapshots.items():
            self.assertEqual(path.read_bytes(), data, path)
            self.assertEqual(
                stat.S_IMODE(path.stat().st_mode), mode, path
            )
            self.assertEqual(path.stat().st_mtime_ns, mtime, path)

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
        try:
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
            self.assertIsNotNone(
                status, "installed application did not start"
            )
            self.assertEqual(status["pid"], process.pid)
            self.assertIsNone(status["settings_error"])
            self.assertTrue(status["screens"])
            self.assertFalse(status["autostart"]["enabled"])
            quit_result = subprocess.run(
                [str(launcher), "quit"],
                cwd=env["XDG_DATA_HOME"],
                env=env,
                capture_output=True,
                text=True,
                timeout=15,
            )
            self.assertEqual(quit_result.returncode, 0, quit_result.stderr)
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
        for path, (data, mode, mtime) in snapshots.items():
            self.assertEqual(path.read_bytes(), data, path)
            self.assertEqual(
                stat.S_IMODE(path.stat().st_mode), mode, path
            )
            self.assertEqual(path.stat().st_mtime_ns, mtime, path)

    def test_generated_autostart_command_repeats_without_core_bytecode(
        self,
    ) -> None:
        base = self.root / "autostart-bytecode-regression"
        base.mkdir()
        kit = self.extract_kit(base)
        install_env = self.base_env(base)
        env = dict(install_env)
        env.pop("PYTHONDONTWRITEBYTECODE", None)
        env["HYPRLAND_INSTANCE_SIGNATURE"] = "isolated-autostart"
        hypr = base / "config" / "hypr" / "hyprland.conf"
        hypr.parent.mkdir(parents=True)
        hypr_original = "# user hypr\nexec-once = waybar\n"
        hypr.write_text(hypr_original, encoding="utf-8")
        os.chmod(hypr, 0o640)

        installed = self.run_installer(kit, install_env)
        self.assertEqual(
            installed.returncode, 0, installed.stderr + installed.stdout
        )
        install_dir = Path(env["XDG_DATA_HOME"]) / "coinpaper-wayland"
        launcher = (
            Path(env["HOME"]) / ".local" / "bin" / "coinpaper-wayland"
        )
        socket_path = (
            Path(env["XDG_RUNTIME_DIR"]) / "coinpaper-wayland.sock"
        )
        settings = base / "config" / "coinpaper-wayland" / "settings.json"
        settings.parent.mkdir(parents=True, exist_ok=True)
        settings.write_text(
            json.dumps(
                {
                    "version": 1,
                    "language": "ru",
                    "autostart": True,
                    "defaults": {
                        "scene": "Landscape",
                        "symbol": "BTC",
                        "period": "24H",
                        "city": "Moscow",
                    },
                    "monitors": {
                        "screen": {
                            "scene": "Zen",
                            "symbol": "ETH",
                            "period": "7D",
                            "city": "London",
                        }
                    },
                }
            )
            + "\n",
            encoding="utf-8",
        )
        os.chmod(settings, 0o600)
        cache = base / "cache" / "coinpaper-wayland" / "existing.txt"
        cache.parent.mkdir(parents=True)
        cache.write_bytes(b"cached quote\n")
        os.chmod(cache, 0o640)
        user_snapshots = {
            path: (
                path.read_bytes(),
                stat.S_IMODE(path.stat().st_mode),
                path.stat().st_mtime_ns,
            )
            for path in (settings, cache)
        }

        command = default_launch_command(
            env=env,
            project_root=install_dir,
            core_dir=install_dir / "core",
            adapter="offscreen",
            offline=True,
            no_tray=True,
        )
        self.assertIn("-B", command)
        manager = AutostartManager(env=env, launch_command=command)
        manager.enable("hyprland")
        enabled_text = hypr.read_text(encoding="utf-8")
        entry = next(
            line
            for line in enabled_text.splitlines()
            if line.startswith("exec-once = ")
            and "coinpaper_wayland.application" in line
        )
        self.assertIn("-B", entry)
        generated = entry[len("exec-once = ") :]

        def wait_socket_gone() -> None:
            deadline = time.monotonic() + 5.0
            while time.monotonic() < deadline:
                if not socket_path.exists():
                    return
                time.sleep(0.05)
            self.fail("application socket was not released")

        def run_once(args, *, shell: bool = False) -> dict:
            process = subprocess.Popen(
                args,
                shell=shell,
                cwd=base / "home",
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            try:
                deadline = time.monotonic() + 15.0
                status: dict | None = None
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
                            cwd=base / "home",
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
                    time.sleep(0.05)
                self.assertIsNotNone(
                    status, "installed application did not start"
                )
                self.assertFalse(status["tray_enabled"])
                self.assertTrue(status["screens"])
                self.assertEqual(status["language"], "ru")
                self.assertFalse(status["settings_window_visible"])
                quit_result = subprocess.run(
                    [str(launcher), "quit"],
                    cwd=base / "home",
                    env=env,
                    capture_output=True,
                    text=True,
                    timeout=15,
                )
                self.assertEqual(
                    quit_result.returncode,
                    0,
                    quit_result.stderr + quit_result.stdout,
                )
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
            wait_socket_gone()
            return status

        for _ in range(2):
            run_once(generated, shell=True)
            self.assertFalse(
                list(install_dir.rglob("__pycache__")),
                "autostart command created bytecode cache",
            )
            self.assertFalse(list(install_dir.rglob("*.pyc")))

        run_once(
            [
                str(launcher),
                "run",
                "--adapter",
                "offscreen",
                "--offline",
                "--no-tray",
            ]
        )
        self.assertFalse(list(install_dir.rglob("__pycache__")))
        self.assertFalse(list((install_dir / "core").rglob("*.pyc")))

        removed = subprocess.run(
            [str(kit / "uninstall.sh")],
            cwd=base / "home",
            env=env,
            capture_output=True,
            text=True,
            timeout=120,
        )
        self.assertEqual(
            removed.returncode, 0, removed.stderr + removed.stdout
        )
        self.assertFalse(install_dir.exists())
        self.assertFalse(os.path.lexists(launcher))
        self.assertEqual(hypr.read_text(encoding="utf-8"), hypr_original)
        self.assertEqual(stat.S_IMODE(hypr.stat().st_mode), 0o640)
        for path, (data, mode, mtime) in user_snapshots.items():
            self.assertEqual(path.read_bytes(), data, path)
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), mode, path)
            self.assertEqual(path.stat().st_mtime_ns, mtime, path)

    def test_installer_rejects_tampered_kit_before_changes(self) -> None:
        base = self.root / "tampered-install"
        base.mkdir()
        kit = self.extract_kit(base)
        env = self.base_env(base)
        sway = base / "config" / "sway" / "config"
        sway.parent.mkdir(parents=True)
        sway.write_bytes(b"# user sway\n")
        stage = kit / "core" / "Stage.qml"
        stage.write_bytes(stage.read_bytes() + b"\n// tampered\n")
        result = self.run_installer(kit, env)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("integrity", result.stderr.lower())
        self.assertEqual(sway.read_bytes(), b"# user sway\n")
        install_dir = Path(env["XDG_DATA_HOME"]) / "coinpaper-wayland"
        launcher = Path(env["HOME"]) / ".local" / "bin" / "coinpaper-wayland"
        self.assertFalse(install_dir.exists())
        self.assertFalse(launcher.exists())

    def test_installer_preflight_rejects_incompatible_helper(self) -> None:
        cases = (
            (
                "missing-library",
                b"libLayerShellQtInterface.so.6",
                b"libLayerShellQtInterface.so.X",
                "libLayerShellQtInterface.so.X",
            ),
            (
                "qt-mismatch",
                b"Qt_6.12",
                b"Qt_6.99",
                "Qt_6.99",
            ),
            (
                "missing-symbol",
                b"coinpaper_layer_shell_configure",
                b"coinpaper_layer_shell_configurX",
                "coinpaper_layer_shell_configure",
            ),
        )
        for name, old, new, expected in cases:
            with self.subTest(case=name):
                base = self.root / f"preflight-{name}"
                base.mkdir()
                kit = self.extract_kit(base)
                helper = next(
                    kit.glob(
                        ".local/coinpaper-wayland/"
                        "liblayershell_helper_*.so"
                    )
                )
                data = helper.read_bytes()
                self.assertIn(old, data)
                helper.write_bytes(data.replace(old, new))
                manifest = build_manifest(kit)
                write_manifest(kit, manifest)
                verify_kit(kit)
                env = self.base_env(base)
                result = self.run_installer(kit, env)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("Layer Shell helper", result.stderr)
                self.assertIn(expected, result.stderr)
                self.assertNotIn("Traceback", result.stderr)
                install_dir = (
                    Path(env["XDG_DATA_HOME"]) / "coinpaper-wayland"
                )
                launcher = (
                    Path(env["HOME"])
                    / ".local"
                    / "bin"
                    / "coinpaper-wayland"
                )
                self.assertFalse(install_dir.exists())
                self.assertFalse(launcher.exists())

    def test_installer_requires_helper_in_verified_kit(self) -> None:
        base = self.root / "missing-helper"
        base.mkdir()
        kit = self.extract_kit(base)
        helper = next(
            kit.glob(
                ".local/coinpaper-wayland/"
                "liblayershell_helper_*.so"
            )
        )
        helper.unlink()
        helper.parent.rmdir()
        helper.parent.parent.rmdir()
        manifest = build_manifest(kit)
        write_manifest(kit, manifest)
        with self.assertRaisesRegex(
            DeliveryError, "Layer Shell helper"
        ):
            verify_kit(kit)
        env = self.base_env(base)
        result = self.run_installer(kit, env)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Layer Shell helper", result.stderr)
        self.assertIn("missing", result.stderr)
        install_dir = (
            Path(env["XDG_DATA_HOME"]) / "coinpaper-wayland"
        )
        launcher = (
            Path(env["HOME"])
            / ".local"
            / "bin"
            / "coinpaper-wayland"
        )
        self.assertFalse(install_dir.exists())
        self.assertFalse(launcher.exists())
        self.assertEqual(
            list(
                Path(env["XDG_DATA_HOME"]).glob(
                    ".coinpaper-wayland.install-*"
                )
            ),
            [],
        )

    def test_installer_rejects_helper_path_mismatch_before_install(
        self,
    ) -> None:
        base = self.root / "helper-name-mismatch"
        base.mkdir()
        kit = self.extract_kit(base)
        helper = next(
            kit.glob(
                ".local/coinpaper-wayland/"
                "liblayershell_helper_*.so"
            )
        )
        expected_name = helper.name
        renamed = helper.with_name(
            "liblayershell_helper_0000000000000000.so"
        )
        helper.rename(renamed)
        manifest = build_manifest(kit)
        write_manifest(kit, manifest)
        with self.assertRaisesRegex(
            DeliveryError, "does not match its source digest"
        ):
            verify_kit(kit)
        env = self.base_env(base)
        result = self.run_installer(kit, env)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Layer Shell helper", result.stderr)
        self.assertIn("does not match its source digest", result.stderr)
        self.assertIn(expected_name, result.stderr)
        self.assertIn(renamed.name, result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        install_dir = (
            Path(env["XDG_DATA_HOME"]) / "coinpaper-wayland"
        )
        launcher = (
            Path(env["HOME"])
            / ".local"
            / "bin"
            / "coinpaper-wayland"
        )
        self.assertFalse(install_dir.exists())
        self.assertFalse(launcher.exists())

    def test_installer_requires_license_notices_in_verified_kit(
        self,
    ) -> None:
        base = self.root / "missing-license-notices"
        base.mkdir()
        kit = self.extract_kit(base)
        for name in ("LICENSE", "THIRD_PARTY_NOTICES.md"):
            (kit / name).unlink()
        manifest = build_manifest(kit)
        write_manifest(kit, manifest)
        with self.assertRaises(DeliveryError) as raised:
            verify_kit(kit)
        message = str(raised.exception)
        self.assertIn("required files", message)
        self.assertIn("LICENSE", message)
        self.assertIn("THIRD_PARTY_NOTICES.md", message)
        env = self.base_env(base)
        result = self.run_installer(kit, env)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("required files", result.stderr)
        install_dir = (
            Path(env["XDG_DATA_HOME"]) / "coinpaper-wayland"
        )
        launcher = (
            Path(env["HOME"])
            / ".local"
            / "bin"
            / "coinpaper-wayland"
        )
        self.assertFalse(install_dir.exists())
        self.assertFalse(launcher.exists())

    def test_installer_refuses_existing_targets_and_bad_python(self) -> None:
        base = self.root / "existing-target"
        base.mkdir()
        kit = self.extract_kit(base)
        env = self.base_env(base)
        install_dir = Path(env["XDG_DATA_HOME"]) / "coinpaper-wayland"
        install_dir.mkdir(parents=True)
        sentinel = install_dir / "keep.txt"
        sentinel.write_bytes(b"user data\n")
        result = self.run_installer(kit, env)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("existing", result.stderr.lower())
        self.assertEqual(sentinel.read_bytes(), b"user data\n")
        self.assertEqual(
            [path.name for path in install_dir.iterdir()], ["keep.txt"]
        )

        base_launcher = self.root / "existing-launcher"
        base_launcher.mkdir()
        kit_launcher = self.extract_kit(base_launcher)
        env_launcher = self.base_env(base_launcher)
        launcher = (
            Path(env_launcher["HOME"])
            / ".local"
            / "bin"
            / "coinpaper-wayland"
        )
        launcher.parent.mkdir(parents=True)
        launcher.write_bytes(b"#!/bin/sh\n# foreign\n")
        result = self.run_installer(kit_launcher, env_launcher)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("overwrite", result.stderr.lower())
        self.assertEqual(launcher.read_bytes(), b"#!/bin/sh\n# foreign\n")
        self.assertFalse(
            (
                Path(env_launcher["XDG_DATA_HOME"]) / "coinpaper-wayland"
            ).exists()
        )

        base_python = self.root / "bad-python"
        base_python.mkdir()
        kit_python = self.extract_kit(base_python)
        env_python = self.base_env(base_python)
        fake = base_python / "fake-python"
        fake.write_text("#!/bin/sh\nexit 7\n", encoding="utf-8")
        os.chmod(fake, 0o755)
        result = self.run_installer(
            kit_python, env_python, "--python", str(fake)
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("selected Python", result.stderr)
        self.assertIn("ELF", result.stderr)
        self.assertFalse(
            (
                Path(env_python["XDG_DATA_HOME"]) / "coinpaper-wayland"
            ).exists()
        )
        self.assertFalse(
            (
                Path(env_python["HOME"])
                / ".local"
                / "bin"
                / "coinpaper-wayland"
            ).exists()
        )

    def test_install_failure_rolls_back_created_files(self) -> None:
        base = self.root / "rollback-install"
        base.mkdir()
        kit = self.extract_kit(base)
        env = self.base_env(base)
        bin_dir = Path(env["HOME"]) / ".local" / "bin"
        bin_dir.mkdir(parents=True)
        untouched = bin_dir / "other-tool"
        untouched.write_bytes(b"keep\n")
        sway = base / "config" / "sway" / "config"
        sway.parent.mkdir(parents=True)
        sway.write_bytes(b"# user sway\n")
        with patch.object(
            installer.os,
            "symlink",
            side_effect=OSError("launcher link failed"),
        ):
            with self.assertRaises(installer.InstallError) as raised:
                installer.install_kit(
                    kit,
                    env=env,
                    output=lambda message: None,
                )
        self.assertIn("launcher link failed", str(raised.exception))
        install_dir = Path(env["XDG_DATA_HOME"]) / "coinpaper-wayland"
        launcher = bin_dir / "coinpaper-wayland"
        self.assertFalse(install_dir.exists())
        self.assertFalse(launcher.exists())
        self.assertEqual(untouched.read_bytes(), b"keep\n")
        self.assertEqual(sway.read_bytes(), b"# user sway\n")
        self.assertEqual(
            list(
                Path(env["XDG_DATA_HOME"]).glob(
                    ".coinpaper-wayland.install-*"
                )
            ),
            [],
        )

    def test_rollback_preserves_foreign_files_and_reports_incomplete(
        self,
    ) -> None:
        base = self.root / "foreign-rollback"
        base.mkdir()
        kit = self.extract_kit(base)
        env = self.base_env(base)
        target_dir = Path(env["XDG_DATA_HOME"]) / "coinpaper-wayland"

        def fail_symlink(source, target):
            (target_dir / "foreign.txt").write_bytes(b"foreign data\n")
            (target_dir / "install.json").write_bytes(b"modified\n")
            raise OSError("launcher link failed")

        with patch.object(
            installer.os, "symlink", side_effect=fail_symlink
        ):
            with self.assertRaises(installer.InstallError) as raised:
                installer.install_kit(
                    kit,
                    env=env,
                    output=lambda message: None,
                )
        message = str(raised.exception)
        self.assertIn("launcher link failed", message)
        self.assertIn("incomplete rollback", message)
        self.assertIn("foreign.txt", message)
        self.assertIn("install.json", message)
        self.assertTrue(target_dir.is_dir())
        self.assertEqual(
            (target_dir / "foreign.txt").read_bytes(), b"foreign data\n"
        )
        self.assertEqual(
            (target_dir / "install.json").read_bytes(), b"modified\n"
        )
        self.assertEqual(
            sorted(path.name for path in target_dir.iterdir()),
            ["foreign.txt", "install.json"],
        )
        self.assertFalse(
            (
                Path(env["HOME"])
                / ".local"
                / "bin"
                / "coinpaper-wayland"
            ).exists()
        )

    def test_install_refuses_target_created_before_atomic_rename(
        self,
    ) -> None:
        base = self.root / "race-target"
        base.mkdir()
        kit = self.extract_kit(base)
        env = self.base_env(base)
        target_dir = Path(env["XDG_DATA_HOME"]) / "coinpaper-wayland"
        real_rename = installer._rename_no_replace

        def racing_rename(source: Path, destination: Path) -> None:
            destination.mkdir()
            real_rename(source, destination)

        with patch.object(
            installer,
            "_rename_no_replace",
            side_effect=racing_rename,
        ):
            with self.assertRaises(installer.InstallError) as raised:
                installer.install_kit(
                    kit,
                    env=env,
                    output=lambda message: None,
                )
        message = str(raised.exception)
        self.assertIn("refusing to replace existing", message)
        self.assertTrue(target_dir.is_dir())
        self.assertEqual(list(target_dir.iterdir()), [])
        self.assertEqual(
            list(
                Path(env["XDG_DATA_HOME"]).glob(
                    ".coinpaper-wayland.install-*"
                )
            ),
            [],
        )
        self.assertFalse(
            (
                Path(env["HOME"])
                / ".local"
                / "bin"
                / "coinpaper-wayland"
            ).exists()
        )

    def test_rollback_preserves_replaced_install_dir_and_reports_incomplete(
        self,
    ) -> None:
        base = self.root / "replaced-install"
        base.mkdir()
        kit = self.extract_kit(base)
        env = self.base_env(base)
        target_dir = Path(env["XDG_DATA_HOME"]) / "coinpaper-wayland"
        saved = base / "original-install"
        substitute = base / "substitute-install"

        def fail_symlink(source, target):
            shutil.copytree(target_dir, substitute, symlinks=True)
            os.rename(target_dir, saved)
            os.rename(substitute, target_dir)
            raise OSError("launcher link failed")

        with patch.object(
            installer.os, "symlink", side_effect=fail_symlink
        ):
            with self.assertRaises(installer.InstallError) as raised:
                installer.install_kit(
                    kit,
                    env=env,
                    output=lambda message: None,
                )
        message = str(raised.exception)
        self.assertIn("launcher link failed", message)
        self.assertIn("incomplete rollback", message)
        self.assertIn("replaced; preserved", message)
        self.assertTrue(target_dir.is_dir())
        self.assertTrue(
            (target_dir / "core" / "Stage.qml").is_file()
        )
        self.assertTrue(
            (
                target_dir
                / "coinpaper_wayland"
                / "application.py"
            ).is_file()
        )
        self.assertTrue((target_dir / "install.json").is_file())
        self.assertTrue(
            (saved / "core" / "Stage.qml").is_file()
        )
        self.assertFalse(
            (
                Path(env["HOME"])
                / ".local"
                / "bin"
                / "coinpaper-wayland"
            ).exists()
        )

    def test_installer_rejects_dotdot_xdg_path_without_side_effects(
        self,
    ) -> None:
        base = self.root / "dotdot-install"
        base.mkdir()
        kit = self.extract_kit(base)
        env = self.base_env(base)
        home = Path(env["HOME"])
        other_sub = home / "other" / "sub"
        other_sub.mkdir(parents=True)
        alias = home / "alias"
        os.symlink(other_sub, alias, target_is_directory=True)
        sway = base / "config" / "sway" / "config"
        sway.parent.mkdir(parents=True)
        sway.write_bytes(b"# user sway\n")
        env["XDG_DATA_HOME"] = str(alias / ".." / "data")
        result = self.run_installer(kit, env)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("..", result.stderr)
        self.assertFalse((home / "data").exists())
        self.assertFalse((home / "other" / "data").exists())
        self.assertFalse((base / "data" / "coinpaper-wayland").exists())
        self.assertFalse(
            (home / ".local" / "bin" / "coinpaper-wayland").exists()
        )
        self.assertEqual(sway.read_bytes(), b"# user sway\n")

    def test_build_replaces_symlinked_outputs_without_touching_targets(
        self,
    ) -> None:
        output = self.root / "symlink-output"
        output.mkdir()
        victims = self.root / "victims"
        victims.mkdir()
        archive_victim = victims / "archive-target"
        checksum_victim = victims / "checksum-target"
        temp_victim = victims / "temp-target"
        archive_victim.write_bytes(b"keep archive target\n")
        checksum_victim.write_bytes(b"keep checksum target\n")
        temp_victim.write_bytes(b"keep temp target\n")
        archive_path = output / ARCHIVE_NAME
        checksum_path = output / f"{ARCHIVE_NAME}.sha256"
        predictable_temp = output / f".{ARCHIVE_NAME}.{os.getpid()}.tmp"
        archive_path.symlink_to(archive_victim)
        checksum_path.symlink_to(checksum_victim)
        predictable_temp.symlink_to(temp_victim)
        spec = importlib.util.spec_from_file_location(
            "build_install_kit_test", BUILD_SCRIPT
        )
        self.assertIsNotNone(spec)
        loader = importlib.util.module_from_spec(spec)
        assert spec and spec.loader
        spec.loader.exec_module(loader)
        loader.build_kit(CORE_REPO, output)
        self.assertEqual(
            archive_victim.read_bytes(), b"keep archive target\n"
        )
        self.assertEqual(
            checksum_victim.read_bytes(), b"keep checksum target\n"
        )
        self.assertEqual(temp_victim.read_bytes(), b"keep temp target\n")
        self.assertTrue(archive_path.is_file())
        self.assertFalse(archive_path.is_symlink())
        self.assertTrue(checksum_path.is_file())
        self.assertFalse(checksum_path.is_symlink())
        self.assertEqual(
            checksum_path.read_text(encoding="utf-8"),
            f"{sha256_file(archive_path)}  {ARCHIVE_NAME}\n",
        )
        self.assertEqual(
            [
                path.name
                for path in output.iterdir()
                if path.name.endswith(".tmp")
            ],
            [predictable_temp.name],
        )

    def test_installer_precheck_rejects_corrupted_delivery_before_import(
        self,
    ) -> None:
        base = self.root / "corrupted-delivery"
        base.mkdir()
        kit = self.extract_kit(base)
        env = self.base_env(base)
        sway = base / "config" / "sway" / "config"
        sway.parent.mkdir(parents=True)
        sway.write_bytes(b"# user sway\n")
        delivery = kit / "coinpaper_wayland" / "delivery.py"
        delivery.write_text(
            delivery.read_text(encoding="utf-8")
            + "\nthis is not valid python :(\n",
            encoding="utf-8",
        )
        result = self.run_installer(kit, env)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("integrity", result.stderr.lower())
        self.assertNotIn("Traceback", result.stderr)
        self.assertNotIn("SyntaxError", result.stderr)
        self.assertEqual(sway.read_bytes(), b"# user sway\n")
        install_dir = Path(env["XDG_DATA_HOME"]) / "coinpaper-wayland"
        launcher = Path(env["HOME"]) / ".local" / "bin" / "coinpaper-wayland"
        self.assertFalse(install_dir.exists())
        self.assertFalse(launcher.exists())


if __name__ == "__main__":
    unittest.main()
