"""Targeted tests for XDG desktop entry and icon integration."""

from __future__ import annotations

import hashlib
import json
import os
import shlex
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
from coinpaper_wayland.delivery import (
    DESKTOP_NAME,
    ICON_KIT_PATH,
    KIT_VERSION,
    build_manifest,
    write_manifest,
)

PROJECT_ROOT = Path(__file__).resolve().parents[1]
CORE_REPO = PROJECT_ROOT.parent / "coinpaper-core"
BUILD_SCRIPT = PROJECT_ROOT / "tools" / "build-install-kit.py"
TEMPLATE = PROJECT_ROOT / "packaging" / DESKTOP_NAME
ARCHIVE_NAME = f"coinpaper-wayland-install-{KIT_VERSION}.zip"
ICON_1 = (
    b'<svg xmlns="http://www.w3.org/2000/svg" width="16" height="16">'
    b'<circle cx="8" cy="8" r="6" fill="#f59e0b"/></svg>\n'
)
ICON_2 = (
    b'<svg xmlns="http://www.w3.org/2000/svg" width="32" height="32">'
    b'<rect width="32" height="32" fill="#111827"/></svg>\n'
)
APPROVED_ICON_SHA256 = (
    "b9f7f22be3efa349eb492ede9ea42cf12b802ab6e0c73993542e343981cb5430"
)


class DesktopIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        if not CORE_REPO.is_dir():
            raise unittest.SkipTest("Coinpaper Core repository is unavailable")
        cls._temporary = tempfile.TemporaryDirectory(
            prefix="coinpaper-desktop-test-"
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
        extracted = cls.root / "shared-kit"
        extracted.mkdir()
        with zipfile.ZipFile(archive) as bundle:
            bundle.extractall(extracted)
            for info in bundle.infolist():
                if info.is_dir():
                    continue
                os.chmod(
                    extracted / info.filename,
                    (info.external_attr >> 16) & 0o777 or 0o644,
                )
        roots = [path for path in extracted.iterdir() if path.is_dir()]
        if len(roots) != 1:
            raise RuntimeError("unexpected kit layout")
        cls.kit = roots[0]

    @classmethod
    def tearDownClass(cls) -> None:
        cls._temporary.cleanup()

    def base_env(self, base: Path, *, spaced: bool = False) -> dict[str, str]:
        names = {
            "home": "home dir" if spaced else "home",
            "data": "xdg data" if spaced else "data",
            "config": "xdg config" if spaced else "config",
            "cache": "xdg cache" if spaced else "cache",
            "state": "xdg state" if spaced else "state",
            "cwd": "work dir" if spaced else "cwd",
            "run": "runtime dir" if spaced else "run",
        }
        paths: dict[str, Path] = {}
        for key, name in names.items():
            path = base / name
            path.mkdir(parents=True, mode=0o700 if key == "run" else 0o755)
            paths[key] = path
        return {
            "HOME": str(paths["home"]),
            "XDG_DATA_HOME": str(paths["data"]),
            "XDG_CONFIG_HOME": str(paths["config"]),
            "XDG_CACHE_HOME": str(paths["cache"]),
            "XDG_STATE_HOME": str(paths["state"]),
            "XDG_RUNTIME_DIR": str(paths["run"]),
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "LANG": "C.UTF-8",
            "LC_ALL": "C.UTF-8",
            "QT_QPA_PLATFORM": "offscreen",
            "PYTHONDONTWRITEBYTECODE": "1",
            "DBUS_SESSION_BUS_ADDRESS": "unix:path="
            + str(base / "no-session-bus"),
        }

    def copy_kit(self, base: Path, label: str) -> Path:
        target = base / label
        shutil.copytree(self.kit, target)
        return target

    def add_icon(self, kit: Path, data: bytes) -> None:
        path = kit / ICON_KIT_PATH
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        write_manifest(kit, build_manifest(kit))

    def validate_desktop(self, path: Path) -> None:
        validator = shutil.which("desktop-file-validate")
        if validator is None:
            return
        result = subprocess.run(
            [validator, str(path)],
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(
            result.returncode,
            0,
            result.stdout + result.stderr,
        )

    def snapshot(self, paths: list[Path]) -> dict[Path, tuple[bytes, int, int]]:
        return {
            path: (
                path.read_bytes(),
                stat.S_IMODE(path.stat().st_mode),
                path.stat().st_mtime_ns,
            )
            for path in paths
        }

    def assert_snapshot(
        self, snapshot: dict[Path, tuple[bytes, int, int]]
    ) -> None:
        for path, (data, mode, mtime) in snapshot.items():
            self.assertEqual(path.read_bytes(), data, path)
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), mode, path)
            self.assertEqual(path.stat().st_mtime_ns, mtime, path)

    def install(
        self, kit: Path, env: dict[str, str]
    ) -> list[str]:
        messages: list[str] = []
        installer.install_kit(
            kit,
            env=env,
            python=sys.executable,
            output=messages.append,
        )
        return messages

    def update(
        self, kit: Path, env: dict[str, str]
    ) -> list[str]:
        messages: list[str] = []
        installer.update_kit(
            kit,
            env=env,
            python=sys.executable,
            output=messages.append,
        )
        return messages

    def test_desktop_template_is_valid_and_localized(self) -> None:
        self.validate_desktop(TEMPLATE)
        text = TEMPLATE.read_text(encoding="utf-8")
        for line in (
            "Name=Coinpaper Wayland",
            "Name[ru]=Coinpaper Wayland",
            "GenericName=Live Wallpaper",
            "GenericName[ru]=Живые обои",
            "Comment=Animated cryptocurrency charts and live USD prices on your desktop",
            "Comment[ru]=Анимированные графики криптовалют и котировки в долларах на рабочем столе",
            "Exec=coinpaper-wayland open-settings",
            "Icon=coinpaper-wayland",
            "Terminal=false",
            "Categories=Graphics;",
        ):
            self.assertIn(line + "\n", text)
        self.assertIn("Keywords=", text)
        self.assertIn("Keywords[ru]=", text)

    def test_approved_brand_icon_is_packaged(self) -> None:
        asset = PROJECT_ROOT / "packaging" / ICON_KIT_PATH
        data = asset.read_bytes()
        self.assertEqual(
            hashlib.sha256(data).hexdigest(), APPROVED_ICON_SHA256
        )
        self.assertEqual((self.kit / ICON_KIT_PATH).read_bytes(), data)
        manifest = json.loads(
            (self.kit / "manifest.json").read_text(encoding="utf-8")
        )
        entries = {entry["path"]: entry for entry in manifest["files"]}
        self.assertIn(ICON_KIT_PATH, entries)
        self.assertEqual(
            entries[ICON_KIT_PATH]["sha256"], APPROVED_ICON_SHA256
        )

    def test_install_and_uninstall_desktop_entry_with_xdg_paths(self) -> None:
        base = self.root / "desktop-paths"
        base.mkdir()
        env = self.base_env(base, spaced=True)
        desktop = installer.desktop_path(env)
        icon = installer.icon_path(env)
        launcher = installer.launcher_path(env)
        install_dir = installer.install_dir(env)
        settings = (
            Path(env["XDG_CONFIG_HOME"])
            / "coinpaper-wayland"
            / "settings.json"
        )
        cache = (
            Path(env["XDG_CACHE_HOME"])
            / "coinpaper-wayland"
            / "btc-24h.json"
        )

        messages = self.install(self.kit, env)
        self.assertIn(f"Desktop entry {desktop}", messages)
        self.assertIn(f"Icon {icon}", messages)
        self.assertTrue(desktop.is_file())
        self.assertTrue(icon.is_file())
        self.assertEqual(
            icon.read_bytes(), (self.kit / ICON_KIT_PATH).read_bytes()
        )
        self.assertEqual(stat.S_IMODE(icon.stat().st_mode), 0o644)
        self.assertEqual(stat.S_IMODE(desktop.stat().st_mode), 0o644)
        self.assertFalse(
            (
                Path(env["HOME"])
                / ".local"
                / "share"
                / "applications"
                / DESKTOP_NAME
            ).exists()
        )
        self.validate_desktop(desktop)
        text = desktop.read_text(encoding="utf-8")
        exec_line = next(
            line
            for line in text.splitlines()
            if line.startswith("Exec=")
        )
        self.assertEqual(
            exec_line,
            f"Exec={installer._desktop_launcher_exec(launcher)}",
        )
        if shutil.which("setsid"):
            self.assertTrue(
                exec_line.startswith('Exec=/usr/bin/setsid -- "')
            )
        self.assertEqual(
            shlex.split(exec_line[len("Exec=") :]),
            shlex.split(
                installer._desktop_launcher_exec(launcher)
            ),
        )
        self.assertEqual(
            installer.desktop_path({"HOME": env["HOME"]}),
            Path(env["HOME"])
            / ".local"
            / "share"
            / "applications"
            / DESKTOP_NAME,
        )
        self.assertEqual(
            installer.icon_path({"HOME": env["HOME"]}),
            Path(env["HOME"])
            / ".local"
            / "share"
            / ICON_KIT_PATH,
        )

        settings.parent.mkdir(parents=True)
        settings.write_text('{"version":1,"language":"ru"}\n', encoding="utf-8")
        os.chmod(settings, 0o600)
        cache.parent.mkdir(parents=True)
        cache.write_bytes(b"cached\n")
        snapshot = self.snapshot([settings, cache])

        removed: list[str] = []
        installer.uninstall_kit(env=env, output=removed.append)
        self.assertFalse(desktop.exists())
        self.assertFalse(icon.exists())
        self.assertFalse(install_dir.exists())
        self.assertFalse(os.path.lexists(launcher))
        self.assertIn(f"Removed desktop entry {desktop}", removed)
        self.assertIn(f"Removed icon {icon}", removed)
        self.assert_snapshot(snapshot)

    def test_desktop_exec_opens_settings_and_reuses_running_instance(
        self,
    ) -> None:
        base = self.root / "desktop-launch"
        base.mkdir()
        env = self.base_env(base)
        self.install(self.kit, env)
        launcher = installer.launcher_path(env)
        desktop = installer.desktop_path(env)
        socket_path = (
            Path(env["XDG_RUNTIME_DIR"]) / "coinpaper-wayland.sock"
        )
        exec_line = next(
            line
            for line in desktop.read_text(encoding="utf-8").splitlines()
            if line.startswith("Exec=")
        )
        exec_args = shlex.split(exec_line[len("Exec=") :])
        self.assertEqual(
            exec_args,
            shlex.split(
                installer._desktop_launcher_exec(launcher)
            ),
        )

        stopped_settings = subprocess.run(
            [str(launcher), "settings"],
            env=env,
            capture_output=True,
            text=True,
            timeout=15,
        )
        self.assertNotEqual(stopped_settings.returncode, 0)
        self.assertIn("not running", stopped_settings.stderr.lower())

        def status(timeout: float = 15.0) -> dict:
            deadline = time.monotonic() + timeout
            last: subprocess.CompletedProcess[str] | None = None
            while time.monotonic() < deadline:
                result = subprocess.run(
                    [str(launcher), "status"],
                    env=env,
                    capture_output=True,
                    text=True,
                    timeout=15,
                )
                last = result
                if result.returncode == 0:
                    return json.loads(result.stdout)
                time.sleep(0.05)
            self.fail(f"application did not answer status: {last}")

        process = subprocess.Popen(
            [
                str(launcher),
                "open-settings",
                "--adapter",
                "offscreen",
                "--offline",
                "--no-tray",
            ],
            cwd=base,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        try:
            deadline = time.monotonic() + 15.0
            current: dict | None = None
            while time.monotonic() < deadline:
                if process.poll() is not None:
                    out, err = process.communicate()
                    self.fail(f"app exited early: {process.returncode} {out} {err}")
                current = status()
                if current.get("settings_window_visible"):
                    break
                time.sleep(0.05)
            self.assertIsNotNone(current)
            self.assertTrue(current["settings_window_visible"])
            self.assertEqual(current["pid"], process.pid)
            self.assertTrue(current["screens"])
            self.assertIsNone(current["settings_error"])

            closed = subprocess.run(
                [str(launcher), "close-settings"],
                env=env,
                capture_output=True,
                text=True,
                timeout=15,
            )
            self.assertEqual(closed.returncode, 0, closed.stderr)
            deadline = time.monotonic() + 10.0
            while time.monotonic() < deadline:
                if not status().get("settings_window_visible"):
                    break
                time.sleep(0.05)
            self.assertFalse(status()["settings_window_visible"])

            existing_settings = subprocess.run(
                [str(launcher), "settings"],
                env=env,
                capture_output=True,
                text=True,
                timeout=15,
            )
            self.assertEqual(
                existing_settings.returncode,
                0,
                existing_settings.stderr,
            )
            deadline = time.monotonic() + 10.0
            while time.monotonic() < deadline:
                if status().get("settings_window_visible"):
                    break
                time.sleep(0.05)
            self.assertTrue(status()["settings_window_visible"])
            subprocess.run(
                [str(launcher), "close-settings"],
                env=env,
                capture_output=True,
                text=True,
                timeout=15,
                check=True,
            )
            deadline = time.monotonic() + 10.0
            while time.monotonic() < deadline:
                if not status().get("settings_window_visible"):
                    break
                time.sleep(0.05)
            self.assertFalse(status()["settings_window_visible"])

            second = subprocess.run(
                exec_args,
                cwd=base,
                env=env,
                capture_output=True,
                text=True,
                timeout=15,
            )
            self.assertEqual(second.returncode, 0, second.stderr)
            self.assertIn("OK", second.stdout)
            self.assertIsNone(process.poll(), "menu launch started a second instance")
            deadline = time.monotonic() + 10.0
            while time.monotonic() < deadline:
                current = status()
                if current.get("settings_window_visible"):
                    break
                time.sleep(0.05)
            self.assertTrue(current["settings_window_visible"])
            self.assertEqual(current["pid"], process.pid)

            quit_result = subprocess.run(
                [str(launcher), "quit"],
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
        self.assertFalse(socket_path.exists())

    def test_icon_install_update_uninstall_and_preserve_foreign_files(
        self,
    ) -> None:
        base = self.root / "desktop-icon"
        base.mkdir()
        env = self.base_env(base)
        kit1 = self.copy_kit(base, "kit-icon-1")
        self.add_icon(kit1, ICON_1)
        desktop = installer.desktop_path(env)
        icon = installer.icon_path(env)
        settings = (
            Path(env["XDG_CONFIG_HOME"])
            / "coinpaper-wayland"
            / "settings.json"
        )

        messages = self.install(kit1, env)
        self.assertIn(f"Desktop entry {desktop}", messages)
        self.assertIn(f"Icon {icon}", messages)
        self.assertEqual(icon.read_bytes(), ICON_1)
        self.assertEqual(stat.S_IMODE(icon.stat().st_mode), 0o644)
        self.validate_desktop(desktop)
        settings.parent.mkdir(parents=True)
        settings.write_text('{"version":1,"language":"ru"}\n', encoding="utf-8")
        os.chmod(settings, 0o600)
        snapshot = self.snapshot([settings])

        kit2 = self.copy_kit(base, "kit-icon-2")
        self.add_icon(kit2, ICON_2)
        template = kit2 / DESKTOP_NAME
        template.write_text(
            template.read_text(encoding="utf-8").replace(
                "Comment=Animated",
                "Comment=Updated: Animated",
                1,
            ),
            encoding="utf-8",
        )
        write_manifest(kit2, build_manifest(kit2))
        messages = self.update(kit2, env)
        self.assertIn(f"Desktop entry {desktop}", messages)
        self.assertIn(f"Icon {icon}", messages)
        self.assertEqual(icon.read_bytes(), ICON_2)
        self.assertIn(
            "Comment=Updated: Animated",
            desktop.read_text(encoding="utf-8"),
        )
        self.validate_desktop(desktop)
        self.assert_snapshot(snapshot)

        desktop.write_text(
            desktop.read_text(encoding="utf-8")
            + "# user modification\n",
            encoding="utf-8",
        )
        icon.write_bytes(ICON_1)
        removed: list[str] = []
        installer.uninstall_kit(env=env, output=removed.append)
        self.assertTrue(desktop.exists())
        self.assertTrue(icon.exists())
        self.assertFalse(installer.install_dir(env).exists())
        self.assertTrue(
            any("desktop integration file preserved" in line for line in removed)
        )
        self.assertTrue(
            any("desktop entry" in line and "preserved" in line for line in removed)
            or any("Preserved" in line and str(desktop) in line for line in removed)
        )
        self.assert_snapshot(snapshot)

    def test_foreign_desktop_refused_and_desktop_write_rolls_back(self) -> None:
        base = self.root / "desktop-collision"
        base.mkdir()
        env = self.base_env(base)
        desktop = installer.desktop_path(env)
        desktop.parent.mkdir(parents=True)
        foreign = b"[Desktop Entry]\nType=Application\nName=Foreign\n"
        desktop.write_bytes(foreign)
        with self.assertRaises(installer.InstallError) as raised:
            self.install(self.kit, env)
        self.assertIn("refusing to overwrite existing", str(raised.exception))
        self.assertEqual(desktop.read_bytes(), foreign)
        self.assertFalse(installer.install_dir(env).exists())
        self.assertFalse(os.path.lexists(installer.launcher_path(env)))

        rollback_base = self.root / "desktop-rollback"
        rollback_base.mkdir()
        rollback_env = self.base_env(rollback_base)
        with patch.object(
            installer,
            "_write_external_new_atomic",
            side_effect=OSError("simulated desktop write failure"),
        ):
            with self.assertRaises(OSError):
                self.install(self.kit, rollback_env)
        self.assertFalse(installer.install_dir(rollback_env).exists())
        self.assertFalse(
            os.path.lexists(installer.launcher_path(rollback_env))
        )
        self.assertFalse(installer.desktop_path(rollback_env).exists())
        self.assertFalse(installer.applications_dir(rollback_env).exists())

        icon_rollback_base = self.root / "desktop-icon-rollback"
        icon_rollback_base.mkdir()
        icon_rollback_env = self.base_env(icon_rollback_base)
        icon_target = installer.icon_path(icon_rollback_env)
        original_write = installer._write_external_new_atomic

        def fail_icon_write(path: Path, data: bytes, mode: int):
            if path == icon_target:
                raise OSError("simulated icon write failure")
            return original_write(path, data, mode)

        with patch.object(
            installer,
            "_write_external_new_atomic",
            side_effect=fail_icon_write,
        ):
            with self.assertRaises(OSError):
                self.install(self.kit, icon_rollback_env)
        self.assertFalse(
            installer.desktop_path(icon_rollback_env).exists()
        )
        self.assertFalse(icon_target.exists())
        self.assertFalse(installer.install_dir(icon_rollback_env).exists())
        self.assertFalse(
            os.path.lexists(installer.launcher_path(icon_rollback_env))
        )

    def test_modified_desktop_refused_on_update_and_preserved_on_remove(
        self,
    ) -> None:
        base = self.root / "desktop-modified-update"
        base.mkdir()
        env = self.base_env(base)
        self.install(self.kit, env)
        desktop = installer.desktop_path(env)
        install_dir = installer.install_dir(env)
        modified = desktop.read_bytes() + b"# user customization\n"
        desktop.write_bytes(modified)
        before = self.snapshot([desktop])
        manifest_before = (install_dir / "manifest.json").read_bytes()
        with self.assertRaises(installer.InstallError) as raised:
            self.update(self.kit, env)
        self.assertIn(
            "refusing to replace modified or foreign", str(raised.exception)
        )
        self.assert_snapshot(before)
        self.assertEqual((install_dir / "manifest.json").read_bytes(), manifest_before)

        removed: list[str] = []
        installer.uninstall_kit(env=env, output=removed.append)
        self.assertTrue(desktop.exists())
        self.assertEqual(desktop.read_bytes(), modified)
        self.assertFalse(install_dir.exists())
        self.assertTrue(
            any(
                str(desktop) in line
                and "foreign or modified desktop integration "
                "file preserved" in line
                for line in removed
            )
        )

    def test_update_external_write_failure_restores_previous_installation(
        self,
    ) -> None:
        base = self.root / "desktop-update-rollback"
        base.mkdir()
        env = self.base_env(base)
        self.install(self.kit, env)
        desktop = installer.desktop_path(env)
        icon = installer.icon_path(env)
        self.assertTrue(icon.is_file())
        install_dir = installer.install_dir(env)
        desktop_before = self.snapshot([desktop])
        icon_before = self.snapshot([icon])
        target_files_before = {
            path.relative_to(install_dir): (
                path.read_bytes(),
                stat.S_IMODE(path.stat().st_mode),
            )
            for path in install_dir.rglob("*")
            if path.is_file()
        }
        kit_icon = self.copy_kit(base, "kit-update-icon")
        self.add_icon(kit_icon, ICON_1)
        with patch.object(
            installer,
            "_replace_external_atomic",
            side_effect=OSError("simulated icon update failure"),
        ):
            with self.assertRaises(OSError):
                self.update(kit_icon, env)
        self.assert_snapshot(desktop_before)
        self.assert_snapshot(icon_before)
        self.assertNotEqual(icon.read_bytes(), ICON_1)
        target_files_after = {
            path.relative_to(install_dir): (
                path.read_bytes(),
                stat.S_IMODE(path.stat().st_mode),
            )
            for path in install_dir.rglob("*")
            if path.is_file()
        }
        self.assertEqual(target_files_after, target_files_before)
        self.assertEqual(desktop.read_bytes(), desktop_before[desktop][0])
        self.assertEqual(
            installer._managed_external_files(
                install_dir,
                json.loads((install_dir / "manifest.json").read_text()),
                installer.launcher_path(env),
                env,
            ),
            {
                desktop: (desktop_before[desktop][0], 0o644),
                icon: (icon_before[icon][0], 0o644),
            },
        )

    def test_gio_launch_handles_special_launcher_paths_without_shell(
        self,
    ) -> None:
        gio = shutil.which("gio")
        if gio is None:
            self.skipTest("gio launch is unavailable")
        base = self.root / "desktop-gio-launch"
        base.mkdir()
        desktop_dir = base / "desktop"
        desktop_dir.mkdir()
        template = (self.kit / DESKTOP_NAME).read_bytes()
        stub = (
            "#!/bin/sh\n"
            "{\n"
            "  printf '%s\\n' \"$0\"\n"
            "  printf 'ARG:%s\\n' \"$@\"\n"
            "} > \"$COINPAPER_STUB_OUT\"\n"
            "exit 0\n"
        )
        cases = (
            ("normal", "normal"),
            ("with space", "with space"),
            ("percent", "50%"),
            ("dollar", "foo$bar"),
            ("quote", 'foo"bar'),
            ("backslash", "foo\\bar"),
            ("backtick", "foo`bar"),
            ("combined", 'a $%"`\\ b'),
            ("equals", "a=b"),
            ("equals-percent", "a=b 50%"),
        )
        formats = (
            ("current", installer._desktop_file_bytes),
            ("env_chdir", installer._desktop_file_bytes_env_chdir),
        )
        for format_label, builder in formats:
            for index, (label, component) in enumerate(cases):
                with self.subTest(exec_format=format_label, case=label):
                    case = base / f"{format_label}-{index}"
                    launcher_dir = case / component / "bin"
                    launcher_dir.mkdir(parents=True)
                    launcher = launcher_dir / "coinpaper-wayland"
                    launcher.write_text(stub, encoding="utf-8")
                    os.chmod(launcher, 0o755)
                    desktop = desktop_dir / f"{format_label}-{index}.desktop"
                    desktop.write_bytes(builder(template, launcher))
                    self.validate_desktop(desktop)
                    output = case / "stub.out"
                    runtime = case / "run"
                    runtime.mkdir(mode=0o700)
                    env = os.environ.copy()
                    env.update(
                        {
                            "COINPAPER_STUB_OUT": str(output),
                            "XDG_RUNTIME_DIR": str(runtime),
                            "bar": "shell-expansion-must-not-happen",
                        }
                    )
                    result = subprocess.run(
                        [gio, "launch", str(desktop)],
                        env=env,
                        capture_output=True,
                        text=True,
                        timeout=15,
                    )
                    self.assertEqual(
                        result.returncode,
                        0,
                        result.stdout + result.stderr,
                    )
                    deadline = time.monotonic() + 5.0
                    while not output.exists() and time.monotonic() < deadline:
                        time.sleep(0.05)
                    self.assertTrue(
                        output.exists(),
                        f"stub was not executed for {label!r}",
                    )
                    lines = output.read_text(encoding="utf-8").splitlines()
                    self.assertEqual(len(lines), 2, lines)
                    invoked = Path(lines[0])
                    if not invoked.is_absolute():
                        invoked = launcher.parent / invoked
                    self.assertEqual(invoked.resolve(), launcher.resolve())
                    self.assertEqual(lines[1], "ARG:open-settings")

    def test_setsid_availability_transitions_on_update_and_uninstall(
        self,
    ) -> None:
        template = (self.kit / DESKTOP_NAME).read_bytes()

        def expected(env: dict[str, str], variant: str) -> bytes:
            builder = (
                installer._desktop_file_bytes_setsid
                if variant == "setsid"
                else installer._desktop_file_bytes_env_chdir
            )
            return builder(template, installer.launcher_path(env))

        for name, initial_variant, updated_variant in (
            ("no-setsid-to-setsid", "env_chdir", "setsid"),
            ("setsid-to-no-setsid", "setsid", "env_chdir"),
        ):
            with self.subTest(transition=name):
                base = self.root / f"desktop-setsid-transition-{name}"
                base.mkdir()
                env = self.base_env(base)
                desktop = installer.desktop_path(env)
                icon = installer.icon_path(env)
                with patch.object(
                    installer,
                    "_setsid_available",
                    return_value=initial_variant == "setsid",
                ):
                    messages = self.install(self.kit, env)
                self.assertIn(f"Desktop entry {desktop}", messages)
                self.assertEqual(
                    desktop.read_bytes(), expected(env, initial_variant)
                )
                self.assertTrue(icon.is_file())
                self.validate_desktop(desktop)
                with patch.object(
                    installer,
                    "_setsid_available",
                    return_value=updated_variant == "setsid",
                ):
                    messages = self.update(self.kit, env)
                self.assertIn(f"Desktop entry {desktop}", messages)
                self.assertEqual(
                    desktop.read_bytes(), expected(env, updated_variant)
                )
                self.validate_desktop(desktop)
                with patch.object(
                    installer,
                    "_setsid_available",
                    return_value=updated_variant == "setsid",
                ):
                    removed: list[str] = []
                    installer.uninstall_kit(env=env, output=removed.append)
                self.assertFalse(desktop.exists())
                self.assertFalse(icon.exists())
                self.assertFalse(installer.install_dir(env).exists())
                self.assertIn(f"Removed desktop entry {desktop}", removed)
                self.assertIn(f"Removed icon {icon}", removed)

        for name, installed_variant in (
            ("no-setsid-uninstall-with-setsid", "env_chdir"),
            ("setsid-uninstall-without-setsid", "setsid"),
        ):
            with self.subTest(direct_uninstall=name):
                base = self.root / f"desktop-setsid-uninstall-{name}"
                base.mkdir()
                env = self.base_env(base)
                desktop = installer.desktop_path(env)
                icon = installer.icon_path(env)
                with patch.object(
                    installer,
                    "_setsid_available",
                    return_value=installed_variant == "setsid",
                ):
                    self.install(self.kit, env)
                self.assertEqual(
                    desktop.read_bytes(), expected(env, installed_variant)
                )
                with patch.object(
                    installer,
                    "_setsid_available",
                    return_value=installed_variant != "setsid",
                ):
                    removed = []
                    installer.uninstall_kit(env=env, output=removed.append)
                self.assertFalse(desktop.exists())
                self.assertFalse(icon.exists())
                self.assertIn(f"Removed desktop entry {desktop}", removed)
                self.assertIn(f"Removed icon {icon}", removed)

    def test_update_and_uninstall_accept_legacy_desktop_encoding(
        self,
    ) -> None:
        base = self.root / "desktop-legacy"
        base.mkdir()
        env = self.base_env(base)
        self.install(self.kit, env)
        desktop = installer.desktop_path(env)
        launcher = installer.launcher_path(env)
        install_dir = installer.install_dir(env)
        template = (install_dir / DESKTOP_NAME).read_bytes()
        current = installer._desktop_file_bytes(template, launcher)
        legacy = installer._desktop_file_bytes_legacy(template, launcher)
        env_legacy = installer._desktop_file_bytes_env(
            template, launcher
        )
        self.assertNotEqual(legacy, current)
        self.assertNotEqual(env_legacy, current)
        self.assertNotIn(b"/usr/bin/env", legacy)
        self.assertIn(b"/usr/bin/env", env_legacy)
        if shutil.which("setsid"):
            self.assertIn(b"/usr/bin/setsid -- ", current)

        desktop.write_bytes(legacy)
        os.chmod(desktop, 0o644)
        messages = self.update(self.kit, env)
        self.assertIn(f"Desktop entry {desktop}", messages)
        self.assertEqual(desktop.read_bytes(), current)
        self.validate_desktop(desktop)

        desktop.write_bytes(env_legacy)
        os.chmod(desktop, 0o644)
        messages = self.update(self.kit, env)
        self.assertIn(f"Desktop entry {desktop}", messages)
        self.assertEqual(desktop.read_bytes(), current)
        self.validate_desktop(desktop)

        desktop.write_bytes(legacy)
        os.chmod(desktop, 0o644)
        removed: list[str] = []
        installer.uninstall_kit(env=env, output=removed.append)
        self.assertFalse(desktop.exists())
        self.assertFalse(install_dir.exists())
        self.assertIn(f"Removed desktop entry {desktop}", removed)

        env_uninstall_base = self.root / "desktop-legacy-env-uninstall"
        env_uninstall_base.mkdir()
        env_uninstall_env = self.base_env(env_uninstall_base)
        self.install(self.kit, env_uninstall_env)
        env_desktop = installer.desktop_path(env_uninstall_env)
        env_install_dir = installer.install_dir(env_uninstall_env)
        env_template = (env_install_dir / DESKTOP_NAME).read_bytes()
        env_desktop.write_bytes(
            installer._desktop_file_bytes_env(
                env_template,
                installer.launcher_path(env_uninstall_env),
            )
        )
        os.chmod(env_desktop, 0o644)
        removed = []
        installer.uninstall_kit(
            env=env_uninstall_env, output=removed.append
        )
        self.assertFalse(env_desktop.exists())
        self.assertFalse(env_install_dir.exists())
        self.assertIn(f"Removed desktop entry {env_desktop}", removed)

        legacy_modified_base = self.root / "desktop-legacy-modified"
        legacy_modified_base.mkdir()
        legacy_env = self.base_env(legacy_modified_base)
        self.install(self.kit, legacy_env)
        legacy_desktop = installer.desktop_path(legacy_env)
        modified = legacy + b"# user edit\n"
        legacy_desktop.write_bytes(modified)
        os.chmod(legacy_desktop, 0o644)
        with self.assertRaises(installer.InstallError):
            self.update(self.kit, legacy_env)
        self.assertTrue(legacy_desktop.exists())
        self.assertEqual(legacy_desktop.read_bytes(), modified)


if __name__ == "__main__":
    unittest.main()
