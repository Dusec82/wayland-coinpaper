"""Targeted tests for opt-in compositor autostart entries."""

from __future__ import annotations

import os
import stat
import tempfile
import unittest
from pathlib import Path

from coinpaper_wayland.autostart import (
    CONF_BEGIN,
    CONF_END,
    LUA_BEGIN,
    LUA_END,
    NIRI_BEGIN,
    NIRI_END,
    AutostartError,
    AutostartManager,
    detect_compositor,
)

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
            manager.disable()
            self.assertEqual(hypr.read_text(encoding="utf-8"), hypr_original)
            self.assertEqual(sway.read_text(encoding="utf-8"), sway_original)
            self.assertEqual(niri.read_text(encoding="utf-8"), niri_original)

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


if __name__ == "__main__":
    unittest.main()
