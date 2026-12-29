"""Targeted tests for opt-in compositor autostart entries."""

from __future__ import annotations

import os
import shlex
import stat
import tempfile
import unittest
from pathlib import Path

from coinpaper_wayland.autostart import (
    ALL_COMPOSITORS,
    CONF_BEGIN,
    CONF_END,
    LUA_BEGIN,
    LUA_END,
    NIRI_BEGIN,
    NIRI_END,
    AutostartError,
    AutostartManager,
    AutostartRollbackError,
    default_launch_command,
    detect_compositor,
)
from unittest.mock import patch

LAUNCH = ["/opt/My App/python", "-m", "coinpaper_wayland.application", "run"]


class AutostartTests(unittest.TestCase):
    def manager(self, root: Path, env: dict[str, str]) -> AutostartManager:
        values = {
            "HOME": str(root / "home"),
            "XDG_CONFIG_HOME": str(root / "config"),
            "PATH": os.environ.get("PATH", ""),
        }
        values.update(env)
        return AutostartManager(env=values, launch_command=LAUNCH)

    def _root_env(
        self, root: Path, extra: dict[str, str] | None = None
    ) -> dict[str, str]:
        (root / "home").mkdir(parents=True, exist_ok=True)
        values = {
            "HOME": str(root / "home"),
            "XDG_CONFIG_HOME": str(root / "config"),
            "PATH": os.environ.get("PATH", ""),
        }
        if extra:
            values.update(extra)
        return values

    def test_detection_and_default_disabled_no_side_effects(self) -> None:
        self.assertEqual(
            detect_compositor({"HYPRLAND_INSTANCE_SIGNATURE": "sig"}),
            "hyprland",
        )
        self.assertEqual(detect_compositor({"SWAYSOCK": "/tmp/sock"}), "sway")
        self.assertEqual(detect_compositor({"NIRI_SOCKET": "/tmp/sock"}), "niri")
        self.assertEqual(
            detect_compositor({"XDG_CURRENT_DESKTOP": "Hyprland"}),
            "hyprland",
        )
        self.assertEqual(
            detect_compositor({"XDG_SESSION_DESKTOP": "sway"}), "sway"
        )
        self.assertEqual(
            detect_compositor({"DESKTOP_SESSION": "niri"}), "niri"
        )
        self.assertIsNone(detect_compositor({"XDG_CURRENT_DESKTOP": "GNOME"}))

        with tempfile.TemporaryDirectory(prefix="coinpaper-auto-") as tmp:
            root = Path(tmp)
            manager = self.manager(root, {})
            self.assertFalse(manager.is_enabled())
            self.assertEqual(manager.disable(), [])
            self.assertFalse((root / "config").exists())
            status = manager.status()
            self.assertIsNone(status["compositor"])
            self.assertFalse(status["enabled"])
            self.assertIsNone(status["config"])

    def test_hyprland_lua_enable_update_disable_preserves_file(self) -> None:
        with tempfile.TemporaryDirectory(prefix="coinpaper-auto-") as tmp:
            root = Path(tmp)
            config = root / "config" / "hypr" / "hyprland.lua"
            config.parent.mkdir(parents=True)
            original = "-- user settings\nhl.bind(\"SUPER\", \"Q\", \"killactive\")\n"
            config.write_text(original, encoding="utf-8")
            os.chmod(config, 0o640)
            env = {"HYPRLAND_INSTANCE_SIGNATURE": "isolated"}
            manager = self.manager(root, env)
            self.assertEqual(manager.enable(), config)
            text = config.read_text(encoding="utf-8")
            self.assertEqual(text.count(LUA_BEGIN), 1)
            self.assertEqual(text.count(LUA_END), 1)
            self.assertIn('hl.on("hyprland.start"', text)
            self.assertIn("hl.exec_cmd(", text)
            self.assertIn("coinpaper_wayland.application", text)
            self.assertTrue(text.startswith(original))
            self.assertEqual(stat.S_IMODE(config.stat().st_mode), 0o640)
            self.assertTrue(manager.is_enabled())
            manager.enable()
            text = config.read_text(encoding="utf-8")
            self.assertEqual(text.count(LUA_BEGIN), 1)

            updated = AutostartManager(
                env={
                    "HOME": str(root / "home"),
                    "XDG_CONFIG_HOME": str(root / "config"),
                    "PATH": os.environ.get("PATH", ""),
                    "HYPRLAND_INSTANCE_SIGNATURE": "isolated",
                },
                launch_command=["/usr/bin/python3", "-m",
                                "coinpaper_wayland.application", "run"],
            )
            updated.enable()
            text = config.read_text(encoding="utf-8")
            self.assertIn("/usr/bin/python3", text)
            self.assertNotIn("/opt/My App/python", text)
            self.assertEqual(text.count(LUA_BEGIN), 1)
            updated.disable()
            self.assertEqual(config.read_text(encoding="utf-8"), original)
            self.assertFalse(updated.is_enabled())
            self.assertEqual(stat.S_IMODE(config.stat().st_mode), 0o640)

    def test_hyprland_conf_sway_niri_formats_and_disable_all(self) -> None:
        with tempfile.TemporaryDirectory(prefix="coinpaper-auto-") as tmp:
            root = Path(tmp)
            config_home = root / "config"
            hypr = config_home / "hypr" / "hyprland.conf"
            sway = config_home / "sway" / "config"
            niri = config_home / "niri" / "config.kdl"
            for path in (hypr, sway, niri):
                path.parent.mkdir(parents=True)
            hypr_original = "# user hypr\nbind = SUPER, Q, killactive\n"
            sway_original = "# user sway\nset $mod Mod4\n"
            niri_original = "// user niri\ninput {\n    focus-follows-mouse\n}\n"
            hypr.write_text(hypr_original, encoding="utf-8")
            sway.write_text(sway_original, encoding="utf-8")
            niri.write_text(niri_original, encoding="utf-8")

            self.manager(root, {"XDG_CURRENT_DESKTOP": "Hyprland"}).enable()
            hypr_text = hypr.read_text(encoding="utf-8")
            self.assertIn(CONF_BEGIN, hypr_text)
            self.assertIn(CONF_END, hypr_text)
            self.assertTrue(
                any(
                    line.startswith("exec-once = ")
                    for line in hypr_text.splitlines()
                )
            )
            self.assertTrue(hypr_text.startswith(hypr_original))
            self.assertEqual(sway.read_text(encoding="utf-8"), sway_original)
            self.assertEqual(niri.read_text(encoding="utf-8"), niri_original)

            self.manager(root, {"SWAYSOCK": "/tmp/sway.sock"}).enable()
            sway_text = sway.read_text(encoding="utf-8")
            self.assertIn(CONF_BEGIN, sway_text)
            self.assertTrue(
                any(
                    line.startswith("exec ")
                    for line in sway_text.splitlines()
                )
            )
            self.assertTrue(sway_text.startswith(sway_original))
            self.assertEqual(niri.read_text(encoding="utf-8"), niri_original)

            self.manager(root, {"NIRI_SOCKET": "/tmp/niri.sock"}).enable()
            niri_text = niri.read_text(encoding="utf-8")
            self.assertIn(NIRI_BEGIN, niri_text)
            self.assertIn(NIRI_END, niri_text)
            self.assertIn('spawn-at-startup "', niri_text)
            self.assertIn('"/opt/My App/python"', niri_text)
            self.assertTrue(niri_text.startswith(niri_original))

            manager = self.manager(root, {})
            manager.disable(ALL_COMPOSITORS)
            self.assertEqual(hypr.read_text(encoding="utf-8"), hypr_original)
            self.assertEqual(sway.read_text(encoding="utf-8"), sway_original)
            self.assertEqual(niri.read_text(encoding="utf-8"), niri_original)

    def test_ordinary_disable_only_current_compositor_preserves_others(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory(prefix="coinpaper-auto-") as tmp:
            root = Path(tmp)
            paths = {
                "hyprland": (
                    root / "config" / "hypr" / "hyprland.conf",
                    "# user hypr\n",
                    0o644,
                ),
                "sway": (
                    root / "config" / "sway" / "config",
                    "# user sway\nset $mod Mod4\n",
                    0o640,
                ),
                "niri": (
                    root / "config" / "niri" / "config.kdl",
                    "// user niri\n",
                    0o600,
                ),
            }
            for path, text, mode in paths.values():
                path.parent.mkdir(parents=True)
                path.write_text(text, encoding="utf-8")
                os.chmod(path, mode)
            markers = {
                "hyprland": {
                    "HYPRLAND_INSTANCE_SIGNATURE": "isolated"
                },
                "sway": {"SWAYSOCK": "/tmp/isolated-sway.sock"},
                "niri": {"NIRI_SOCKET": "/tmp/isolated-niri.sock"},
            }
            for env in markers.values():
                self.manager(root, env).enable()
            enabled_bytes = {
                name: path.read_bytes()
                for name, (path, _, _) in paths.items()
            }
            enabled_mtimes = {
                name: path.stat().st_mtime_ns
                for name, (path, _, _) in paths.items()
            }

            sway_manager = self.manager(root, markers["sway"])
            self.assertTrue(sway_manager.is_enabled())
            self.assertEqual(
                sway_manager.disable(),
                [paths["sway"][0].resolve()],
            )
            self.assertFalse(sway_manager.is_enabled())
            self.assertFalse(sway_manager.is_enabled("sway"))
            self.assertTrue(sway_manager.is_enabled("niri"))
            self.assertTrue(sway_manager.is_enabled("hyprland"))
            self.assertEqual(
                paths["sway"][0].read_text(encoding="utf-8"),
                paths["sway"][1],
            )
            self.assertEqual(
                stat.S_IMODE(paths["sway"][0].stat().st_mode), 0o640
            )
            for name in ("niri", "hyprland"):
                path, _, mode = paths[name]
                self.assertEqual(path.read_bytes(), enabled_bytes[name])
                self.assertEqual(stat.S_IMODE(path.stat().st_mode), mode)
                self.assertEqual(
                    path.stat().st_mtime_ns, enabled_mtimes[name]
                )

            no_session = self.manager(root, {})
            self.assertFalse(no_session.is_enabled())
            self.assertEqual(no_session.disable(), [])
            self.assertEqual(no_session.disable_change().paths, [])
            for name in ("niri", "hyprland"):
                path, _, _ = paths[name]
                self.assertEqual(path.read_bytes(), enabled_bytes[name])

            status = self.manager(root, markers["niri"]).status()
            self.assertEqual(status["compositor"], "niri")
            self.assertTrue(status["enabled"])
            self.assertEqual(status["config"], str(paths["niri"][0]))
            status_sway = sway_manager.status()
            self.assertEqual(status_sway["compositor"], "sway")
            self.assertFalse(status_sway["enabled"])

            with self.assertRaises(AutostartError):
                no_session.set_enabled_change(
                    True, ALL_COMPOSITORS
                )
            with self.assertRaises(AutostartError):
                no_session.disable_change(
                    "sway", all_compositors=True
                )
            self.assertEqual(
                set(no_session.disable_all()),
                {
                    paths["niri"][0].resolve(),
                    paths["hyprland"][0].resolve(),
                },
            )
            for name in ("niri", "hyprland"):
                path, text, mode = paths[name]
                self.assertEqual(path.read_text(encoding="utf-8"), text)
                self.assertEqual(stat.S_IMODE(path.stat().st_mode), mode)

    def test_preserves_missing_trailing_newline_and_non_utf8(self) -> None:
        with tempfile.TemporaryDirectory(prefix="coinpaper-auto-") as tmp:
            root = Path(tmp)
            sway = root / "config" / "sway" / "config"
            sway.parent.mkdir(parents=True)
            original = "# no trailing newline"
            sway.write_text(original, encoding="utf-8")
            manager = self.manager(root, {"SWAYSOCK": "sock"})
            manager.enable()
            self.assertTrue(sway.read_text(encoding="utf-8").startswith(original + "\n"))
            manager.disable()
            self.assertEqual(sway.read_text(encoding="utf-8"), original)

            niri = root / "config" / "niri" / "config.kdl"
            niri.parent.mkdir(parents=True)
            raw = b"\xff\xfe invalid utf8\n"
            niri.write_bytes(raw)
            with self.assertRaises(AutostartError):
                self.manager(root, {"NIRI_SOCKET": "sock"}).enable()
            self.assertEqual(niri.read_bytes(), raw)

    def test_malformed_blocks_foreign_files_and_symlinks_are_safe(self) -> None:
        with tempfile.TemporaryDirectory(prefix="coinpaper-auto-") as tmp:
            root = Path(tmp)
            sway = root / "config" / "sway" / "config"
            sway.parent.mkdir(parents=True)
            foreign = "# user\n# >>> coinpaper-wayland autostart >>>\n"
            sway.write_text(foreign, encoding="utf-8")
            manager = self.manager(root, {"SWAYSOCK": "sock"})
            with self.assertRaises(AutostartError):
                manager.enable()
            with self.assertRaises(AutostartError):
                manager.disable()
            self.assertEqual(sway.read_text(encoding="utf-8"), foreign)
            sway.unlink()

            untouched = root / "config" / "hypr" / "hyprland.conf"
            untouched.parent.mkdir(parents=True)
            untouched_text = "exec-once = waybar # user owns this\n"
            untouched.write_text(untouched_text, encoding="utf-8")
            before_mtime = untouched.stat().st_mtime_ns
            self.assertEqual(manager.disable(), [])
            self.assertEqual(untouched.read_text(encoding="utf-8"), untouched_text)
            self.assertEqual(untouched.stat().st_mtime_ns, before_mtime)

            real = root / "dotfiles" / "sway-config"
            real.parent.mkdir(parents=True)
            real.write_text(sway_original := "set $mod Mod4\n", encoding="utf-8")
            os.chmod(real, 0o640)
            sway.symlink_to(real)
            symlink_manager = self.manager(root, {"SWAYSOCK": "sock"})
            symlink_manager.enable()
            self.assertTrue(sway.is_symlink())
            self.assertIn(CONF_BEGIN, real.read_text(encoding="utf-8"))
            self.assertEqual(stat.S_IMODE(real.stat().st_mode), 0o640)
            symlink_manager.disable()
            self.assertTrue(sway.is_symlink())
            self.assertEqual(real.read_text(encoding="utf-8"), sway_original)

    def test_unknown_compositor_does_not_write(self) -> None:
        with tempfile.TemporaryDirectory(prefix="coinpaper-auto-") as tmp:
            root = Path(tmp)
            manager = self.manager(root, {"XDG_CURRENT_DESKTOP": "GNOME"})
            with self.assertRaises(AutostartError):
                manager.enable()
            self.assertFalse((root / "config").exists())

    def test_active_config_selection_refuses_missing_or_ambiguous(self) -> None:
        with tempfile.TemporaryDirectory(prefix="coinpaper-auto-") as tmp:
            root = Path(tmp)
            for marker in (
                "HYPRLAND_INSTANCE_SIGNATURE",
                "SWAYSOCK",
                "NIRI_SOCKET",
            ):
                with self.subTest(marker=marker):
                    manager = self.manager(root, {marker: "isolated"})
                    with self.assertRaises(AutostartError) as raised:
                        manager.enable()
                    self.assertIn(
                        "refusing to create a new main config",
                        str(raised.exception),
                    )
                    self.assertEqual(manager.disable(), [])
            config_home = root / "config"
            self.assertFalse((config_home / "sway").exists())
            self.assertFalse((config_home / "niri").exists())
            self.assertFalse((config_home / "hypr").exists())

            sway = config_home / "sway" / "config"
            niri = config_home / "niri" / "config.kdl"
            hypr = config_home / "hypr" / "hyprland.conf"
            for path in (sway, niri, hypr):
                path.parent.mkdir(parents=True, exist_ok=True)
            sway.write_text("# sway user\n", encoding="utf-8")
            niri_original = "// niri user\n"
            hypr_original = "# hypr user\n"
            niri.write_text(niri_original, encoding="utf-8")
            hypr.write_text(hypr_original, encoding="utf-8")
            niri_mtime = niri.stat().st_mtime_ns
            hypr_mtime = hypr.stat().st_mtime_ns
            self.manager(root, {"SWAYSOCK": "isolated"}).enable()
            self.assertIn(CONF_BEGIN, sway.read_text(encoding="utf-8"))
            self.assertEqual(niri.read_text(encoding="utf-8"), niri_original)
            self.assertEqual(hypr.read_text(encoding="utf-8"), hypr_original)
            self.assertEqual(niri.stat().st_mtime_ns, niri_mtime)
            self.assertEqual(hypr.stat().st_mtime_ns, hypr_mtime)

        with tempfile.TemporaryDirectory(prefix="coinpaper-auto-") as tmp:
            root = Path(tmp)
            hypr_dir = root / "config" / "hypr"
            hypr_dir.mkdir(parents=True)
            lua = hypr_dir / "hyprland.lua"
            conf = hypr_dir / "hyprland.conf"
            lua.write_text("-- user lua\n", encoding="utf-8")
            conf.write_text("# user conf\n", encoding="utf-8")
            manager = self.manager(
                root, {"HYPRLAND_INSTANCE_SIGNATURE": "isolated"}
            )
            with self.assertRaises(AutostartError) as raised:
                manager.enable()
            self.assertIn("multiple config files", str(raised.exception))
            self.assertEqual(lua.read_text(encoding="utf-8"), "-- user lua\n")
            self.assertEqual(
                conf.read_text(encoding="utf-8"), "# user conf\n"
            )

        with tempfile.TemporaryDirectory(prefix="coinpaper-auto-") as tmp:
            root = Path(tmp)
            xdg = root / "config" / "sway" / "config"
            legacy = root / "home" / ".sway" / "config"
            xdg.parent.mkdir(parents=True)
            legacy.parent.mkdir(parents=True)
            xdg.write_text("# xdg\n", encoding="utf-8")
            legacy.write_text("# legacy\n", encoding="utf-8")
            manager = self.manager(root, {"SWAYSOCK": "isolated"})
            with self.assertRaises(AutostartError) as raised:
                manager.enable()
            self.assertIn("multiple config files", str(raised.exception))
            self.assertEqual(xdg.read_text(encoding="utf-8"), "# xdg\n")
            self.assertEqual(
                legacy.read_text(encoding="utf-8"), "# legacy\n"
            )

        with tempfile.TemporaryDirectory(prefix="coinpaper-auto-") as tmp:
            root = Path(tmp)
            custom = root / "custom" / "hyprland.lua"
            custom.parent.mkdir(parents=True)
            custom.write_text("-- custom hypr\n", encoding="utf-8")
            manager = self.manager(
                root,
                {
                    "HYPRLAND_INSTANCE_SIGNATURE": "isolated",
                    "HYPRLAND_CONFIG": str(custom),
                },
            )
            self.assertEqual(manager.enable(), custom)
            self.assertIn(LUA_BEGIN, custom.read_text(encoding="utf-8"))
            self.assertFalse((root / "config" / "hypr").exists())
            manager.disable()
            self.assertEqual(
                custom.read_text(encoding="utf-8"), "-- custom hypr\n"
            )

    def test_modified_managed_block_refuses_replace_and_disable(self) -> None:
        cases = (
            ("hyprland", "config/hypr/hyprland.lua", LUA_END, "-- added\nhl.bind('SUPER', 'Q', 'killactive')\n"),
            ("hyprland", "config/hypr/hyprland.conf", CONF_END, "# added\nbindsym $mod+Return exec foot\n"),
            ("sway", "config/sway/config", CONF_END, "# added\nbindsym $mod+Return exec foot\n"),
            ("niri", "config/niri/config.kdl", NIRI_END, "// added\nspawn-at-startup \"foot\"\n"),
        )
        for compositor, relative, end_marker, injected in cases:
            with self.subTest(compositor=compositor, path=relative):
                with tempfile.TemporaryDirectory(
                    prefix="coinpaper-auto-"
                ) as tmp:
                    root = Path(tmp)
                    config = root / relative
                    config.parent.mkdir(parents=True)
                    config.write_text("// user\n" if compositor == "niri" else "# user\n", encoding="utf-8")
                    os.chmod(config, 0o640)
                    manager = self.manager(root, {})
                    manager.enable(compositor)
                    lines = config.read_text(encoding="utf-8").splitlines(keepends=True)
                    end_index = next(
                        index
                        for index, line in enumerate(lines)
                        if line.rstrip("\r\n") == end_marker
                    )
                    lines.insert(end_index, injected)
                    modified = "".join(lines)
                    config.write_text(modified, encoding="utf-8")
                    os.chmod(config, 0o640)
                    before = config.read_bytes()
                    with self.assertRaises(AutostartError) as raised:
                        manager.enable(compositor)
                    self.assertIn("modified", str(raised.exception).lower())
                    self.assertEqual(config.read_bytes(), before)
                    with self.assertRaises(AutostartError):
                        manager.disable(compositor)
                    self.assertEqual(config.read_bytes(), before)
                    self.assertEqual(
                        stat.S_IMODE(config.stat().st_mode), 0o640
                    )
                    leftovers = list(
                        config.parent.glob(".coinpaper-autostart-*.tmp")
                    )
                    self.assertEqual(leftovers, [])

        with tempfile.TemporaryDirectory(prefix="coinpaper-auto-") as tmp:
            root = Path(tmp)
            sway = root / "config" / "sway" / "config"
            sway.parent.mkdir(parents=True)
            sway.write_text("# user\n", encoding="utf-8")
            manager = self.manager(root, {})
            manager.enable("sway")
            text = sway.read_text(encoding="utf-8")
            edited = text.replace(
                "exec ", "exec true # user edit\n# old ", 1
            )
            self.assertNotEqual(edited, text)
            sway.write_text(edited, encoding="utf-8")
            before = sway.read_bytes()
            with self.assertRaises(AutostartError):
                manager.enable("sway")
            self.assertEqual(sway.read_bytes(), before)
            with self.assertRaises(AutostartError):
                manager.disable("sway")
            self.assertEqual(sway.read_bytes(), before)

    def test_partial_disable_failure_restores_all_files(self) -> None:
        with tempfile.TemporaryDirectory(prefix="coinpaper-auto-") as tmp:
            root = Path(tmp)
            sway = root / "config" / "sway" / "config"
            niri = root / "config" / "niri" / "config.kdl"
            for path, text, mode in (
                (sway, "# user sway\n", 0o640),
                (niri, "// user niri\n", 0o600),
            ):
                path.parent.mkdir(parents=True)
                path.write_text(text, encoding="utf-8")
                os.chmod(path, mode)
            manager = self.manager(root, {})
            manager.enable("sway")
            manager.enable("niri")
            sway_before = sway.read_bytes()
            niri_before = niri.read_bytes()
            sway_mode = stat.S_IMODE(sway.stat().st_mode)
            niri_mode = stat.S_IMODE(niri.stat().st_mode)
            real_write = manager._write_config

            def flaky(target, content, mode):
                if target == niri.resolve():
                    raise OSError("niri write failed")
                return real_write(target, content, mode)

            with patch.object(
                manager, "_write_config", side_effect=flaky
            ):
                with self.assertRaises(OSError):
                    manager.disable(all_compositors=True)
            self.assertEqual(sway.read_bytes(), sway_before)
            self.assertEqual(niri.read_bytes(), niri_before)
            self.assertEqual(
                stat.S_IMODE(sway.stat().st_mode), sway_mode
            )
            self.assertEqual(
                stat.S_IMODE(niri.stat().st_mode), niri_mode
            )
            self.assertTrue(manager.is_enabled("sway"))
            self.assertTrue(manager.is_enabled("niri"))
            self.assertFalse(
                (root / "config" / "hypr").exists()
            )
            for directory in (sway.parent, niri.parent):
                self.assertEqual(
                    list(directory.glob(".coinpaper-autostart-*.tmp")),
                    [],
                )

    def test_incomplete_rollback_is_reported(self) -> None:
        with tempfile.TemporaryDirectory(prefix="coinpaper-auto-") as tmp:
            root = Path(tmp)
            sway = root / "config" / "sway" / "config"
            niri = root / "config" / "niri" / "config.kdl"
            for path, text in (
                (sway, "# user sway\n"),
                (niri, "// user niri\n"),
            ):
                path.parent.mkdir(parents=True)
                path.write_text(text, encoding="utf-8")
            manager = self.manager(root, {})
            manager.enable("sway")
            manager.enable("niri")
            real_write = manager._write_config
            counts: dict[Path, int] = {}

            def flaky(target, content, mode):
                counts[target] = counts.get(target, 0) + 1
                if target == niri.resolve() and counts[target] == 1:
                    raise OSError("niri write failed")
                if target == sway.resolve() and counts[target] == 2:
                    raise OSError("sway restore failed")
                return real_write(target, content, mode)

            with patch.object(
                manager, "_write_config", side_effect=flaky
            ):
                with self.assertRaises(
                    AutostartRollbackError
                ) as raised:
                    manager.disable(all_compositors=True)
            message = str(raised.exception)
            self.assertIn("niri write failed", message)
            self.assertIn("incomplete autostart rollback", message)
            self.assertIn("sway restore failed", message)

    def test_snapshot_restores_absence_and_mode(self) -> None:
        with tempfile.TemporaryDirectory(prefix="coinpaper-auto-") as tmp:
            root = Path(tmp)
            manager = self.manager(root, {})
            directory = root / "config" / "niri"
            directory.mkdir(parents=True)
            missing = directory / "config.kdl"
            snapshot = manager._snapshot_file(missing)
            self.assertFalse(snapshot.existed)
            manager._write_config(missing, "created\n", 0o600)
            self.assertTrue(missing.exists())
            manager._restore_snapshot(snapshot)
            self.assertFalse(missing.exists())

            existing = directory / "existing.kdl"
            existing.write_text("original\n", encoding="utf-8")
            os.chmod(existing, 0o640)
            snapshot = manager._snapshot_file(existing)
            self.assertTrue(snapshot.existed)
            manager._write_config(existing, "changed\n", 0o600)
            self.assertEqual(
                stat.S_IMODE(existing.stat().st_mode), 0o600
            )
            manager._restore_snapshot(snapshot)
            self.assertEqual(
                existing.read_text(encoding="utf-8"), "original\n"
            )
            self.assertEqual(
                stat.S_IMODE(existing.stat().st_mode), 0o640
            )

    def test_default_launch_command_disables_bytecode_for_all_compositors(
        self,
    ) -> None:
        cases = (
            (
                "hyprland-lua",
                "config/hypr/hyprland.lua",
                "-- user lua\n",
                {"HYPRLAND_INSTANCE_SIGNATURE": "isolated"},
            ),
            (
                "hyprland-conf",
                "config/hypr/hyprland.conf",
                "# user hypr\n",
                {"HYPRLAND_INSTANCE_SIGNATURE": "isolated"},
            ),
            (
                "sway",
                "config/sway/config",
                "# user sway\n",
                {"SWAYSOCK": "isolated"},
            ),
            (
                "niri",
                "config/niri/config.kdl",
                "// user niri\n",
                {"NIRI_SOCKET": "isolated"},
            ),
        )
        for label, relative, original, marker in cases:
            with self.subTest(compositor=label):
                with tempfile.TemporaryDirectory(
                    prefix="coinpaper-auto-bytecode-"
                ) as tmp:
                    root = Path(tmp)
                    config = root / relative
                    config.parent.mkdir(parents=True)
                    config.write_text(original, encoding="utf-8")
                    os.chmod(config, 0o640)
                    env = self._root_env(root, marker)
                    project = root / "installed"
                    (project / "core").mkdir(parents=True)
                    command = default_launch_command(
                        env=env,
                        project_root=project,
                        core_dir=project / "core",
                        offline=True,
                        no_tray=True,
                    )
                    self.assertIn("-B", command)
                    self.assertLess(
                        command.index("-B"),
                        command.index("-m"),
                    )
                    self.assertEqual(
                        command[command.index("-m") + 1],
                        "coinpaper_wayland.application",
                    )
                    self.assertEqual(
                        command[command.index("-m") + 2], "run"
                    )
                    self.assertNotIn("open-settings", command)
                    manager = AutostartManager(
                        env=env, launch_command=command
                    )
                    manager.enable()
                    text = config.read_text(encoding="utf-8")
                    self.assertIn("-B", text)
                    if label == "niri":
                        self.assertIn('"-B"', text)
                    else:
                        self.assertIn(shlex.quote("-B"), text)
                    self.assertTrue(manager.is_enabled())
                    self.assertEqual(
                        stat.S_IMODE(config.stat().st_mode), 0o640
                    )
                    manager.disable()
                    self.assertEqual(
                        config.read_text(encoding="utf-8"), original
                    )

    def test_existing_managed_blocks_without_bytecode_flag_remain_compatible(
        self,
    ) -> None:
        old_command = [
            "/usr/bin/env",
            "PYTHONPATH=/opt/coinpaper-wayland",
            "/usr/bin/python3",
            "-m",
            "coinpaper_wayland.application",
            "run",
        ]
        cases = (
            (
                "hyprland-lua",
                "config/hypr/hyprland.lua",
                "-- user lua\n",
                {"HYPRLAND_INSTANCE_SIGNATURE": "isolated"},
            ),
            (
                "hyprland-conf",
                "config/hypr/hyprland.conf",
                "# user hypr\n",
                {"HYPRLAND_INSTANCE_SIGNATURE": "isolated"},
            ),
            (
                "sway",
                "config/sway/config",
                "# user sway\n",
                {"SWAYSOCK": "isolated"},
            ),
            (
                "niri",
                "config/niri/config.kdl",
                "// user niri\n",
                {"NIRI_SOCKET": "isolated"},
            ),
        )
        for label, relative, original, marker in cases:
            with self.subTest(compositor=label):
                with tempfile.TemporaryDirectory(
                    prefix="coinpaper-auto-legacy-"
                ) as tmp:
                    root = Path(tmp)
                    config = root / relative
                    config.parent.mkdir(parents=True)
                    config.write_text(original, encoding="utf-8")
                    os.chmod(config, 0o640)
                    env = self._root_env(root, marker)
                    project = root / "installed"
                    (project / "core").mkdir(parents=True)
                    new_command = default_launch_command(
                        env=env,
                        project_root=project,
                        core_dir=project / "core",
                        offline=True,
                        no_tray=True,
                    )
                    self.assertIn("-B", new_command)
                    old_manager = AutostartManager(
                        env=env, launch_command=old_command
                    )
                    new_manager = AutostartManager(
                        env=env, launch_command=new_command
                    )

                    old_manager.enable()
                    legacy_text = config.read_text(encoding="utf-8")
                    self.assertNotIn("-B", legacy_text)
                    self.assertTrue(new_manager.is_enabled())
                    new_manager.disable()
                    self.assertEqual(
                        config.read_text(encoding="utf-8"), original
                    )

                    old_manager.enable()
                    new_manager.enable()
                    upgraded_text = config.read_text(encoding="utf-8")
                    self.assertIn("-B", upgraded_text)
                    self.assertTrue(upgraded_text.startswith(original))
                    self.assertNotIn("PYTHONPATH=/opt/coinpaper-wayland", upgraded_text)
                    self.assertTrue(new_manager.is_enabled())
                    new_manager.enable()
                    self.assertEqual(
                        config.read_text(encoding="utf-8"), upgraded_text
                    )
                    self.assertEqual(
                        stat.S_IMODE(config.stat().st_mode), 0o640
                    )
                    new_manager.disable()
                    self.assertEqual(
                        config.read_text(encoding="utf-8"), original
                    )


if __name__ == "__main__":
    unittest.main()
