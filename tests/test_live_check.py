"""Regression tests for the live W3 kit fixes."""

from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest.mock import patch

from coinpaper_wayland import live_check as live


class FakeImage:
    def __init__(self, width: int = 64, height: int = 36) -> None:
        self._width = width
        self._height = height

    def width(self) -> int:
        return self._width

    def height(self) -> int:
        return self._height


class FakeRecorder:
    def __init__(self, external_screenshots: bool) -> None:
        self.external_screenshots = external_screenshots


class LiveCheckRegressionTests(unittest.TestCase):
    def test_foreign_compositor_is_rejected(self) -> None:
        self.assertTrue(live.compositor_matches("hyprland", "hyprland"))
        self.assertTrue(live.compositor_matches("niri", "niri"))
        for target, detected in (
            ("hyprland", "niri"),
            ("hyprland", "sway"),
            ("niri", "hyprland"),
            ("hyprland", "unknown"),
        ):
            self.assertFalse(live.compositor_matches(target, detected))

    def test_nested_sway_ignores_inherited_hyprland_marker(self) -> None:
        env = {
            "XDG_CURRENT_DESKTOP": "sway",
            "HYPRLAND_INSTANCE_SIGNATURE": "inherited",
            "SWAYSOCK": "nested",
        }
        self.assertEqual(live._detect_compositor(env), "sway")

    def test_nested_hyprland_ignores_inherited_sway_marker(self) -> None:
        env = {
            "XDG_CURRENT_DESKTOP": "Hyprland",
            "HYPRLAND_INSTANCE_SIGNATURE": "nested",
            "SWAYSOCK": "inherited",
        }
        self.assertEqual(live._detect_compositor(env), "hyprland")

    def test_nested_niri_ignores_inherited_markers(self) -> None:
        env = {
            "XDG_CURRENT_DESKTOP": "niri",
            "NIRI_SOCKET": "nested",
            "HYPRLAND_INSTANCE_SIGNATURE": "inherited",
            "SWAYSOCK": "inherited",
        }
        self.assertEqual(live._detect_compositor(env), "niri")

    def test_conflicting_compositor_environments_are_rejected(self) -> None:
        cases = (
            {
                "XDG_CURRENT_DESKTOP": "sway",
                "HYPRLAND_INSTANCE_SIGNATURE": "inherited",
            },
            {
                "XDG_CURRENT_DESKTOP": "Hyprland",
                "SWAYSOCK": "inherited",
            },
            {
                "XDG_CURRENT_DESKTOP": "niri",
                "SWAYSOCK": "inherited",
                "HYPRLAND_INSTANCE_SIGNATURE": "inherited",
            },
            {
                "XDG_CURRENT_DESKTOP": "Hyprland:sway",
                "HYPRLAND_INSTANCE_SIGNATURE": "one",
                "SWAYSOCK": "two",
            },
            {
                "HYPRLAND_INSTANCE_SIGNATURE": "one",
                "SWAYSOCK": "two",
            },
            {
                "XDG_CURRENT_DESKTOP": "KDE",
                "HYPRLAND_INSTANCE_SIGNATURE": "inherited",
            },
            {},
        )
        for env in cases:
            with self.subTest(env=env):
                detected = live._detect_compositor(env)
                self.assertEqual(detected, "unknown")
                for target in live.COMPOSITORS:
                    self.assertFalse(live.compositor_matches(target, detected))

    def test_reconnect_requires_same_output_name(self) -> None:
        coverage = {
            "monitor_add_observed": False,
            "monitor_remove_observed": True,
            "reconnect_observed": False,
        }
        removed = {"HEADLESS-2"}
        self.assertFalse(live.register_screen_added(coverage, removed, "HEADLESS-3"))
        self.assertTrue(coverage["monitor_add_observed"])
        self.assertFalse(coverage["reconnect_observed"])
        self.assertIn("HEADLESS-2", removed)
        self.assertTrue(live.register_screen_added(coverage, removed, "HEADLESS-2"))
        self.assertTrue(coverage["reconnect_observed"])
        self.assertNotIn("HEADLESS-2", removed)

        fresh_coverage = {
            "monitor_add_observed": False,
            "reconnect_observed": False,
        }
        fresh_removed: set[str] = set()
        self.assertFalse(
            live.register_screen_added(fresh_coverage, fresh_removed, "HDMI-A-1")
        )
        self.assertTrue(fresh_coverage["monitor_add_observed"])
        self.assertFalse(fresh_coverage["reconnect_observed"])

    def test_require_full_strict_exit_codes(self) -> None:
        self.assertEqual(live.exit_code_for_result("PASS", False, True), 2)
        self.assertEqual(live.exit_code_for_result("PASS", True, True), 0)
        self.assertEqual(live.exit_code_for_result("PASS", False, False), 0)
        self.assertEqual(live.exit_code_for_result("FAIL", True, False), 1)
        self.assertEqual(live.exit_code_for_result("FAIL", False, True), 1)

    def test_external_screenshots_are_opt_in(self) -> None:
        internal = FakeImage()
        disabled_binding = SimpleNamespace(
            name="HDMI-A-1",
            recorder=FakeRecorder(False),
        )
        with patch.object(
            live,
            "_external_capture",
            side_effect=AssertionError("grim must not be called by default"),
        ), patch.object(
            live,
            "_internal_capture",
            return_value=(internal, None),
        ):
            image, source, error, data = live._capture_for_check(disabled_binding)
        self.assertIs(image, internal)
        self.assertEqual(source, "qt-grab")
        self.assertFalse(data["external_enabled"])
        self.assertIsNone(error)
        self.assertIn("отключены", data["external_error"])

        external = FakeImage(128, 72)
        enabled_binding = SimpleNamespace(
            name="eDP-1",
            recorder=FakeRecorder(True),
        )
        with patch.object(
            live,
            "_external_capture",
            return_value=(external, None),
        ) as external_mock, patch.object(
            live,
            "_internal_capture",
            side_effect=AssertionError("internal capture must not run"),
        ):
            image, source, error, data = live._capture_for_check(enabled_binding)
        self.assertIs(image, external)
        self.assertEqual(source, "grim")
        self.assertIsNone(error)
        self.assertTrue(data["external_enabled"])
        external_mock.assert_called_once_with("eDP-1")

    def test_motion_does_not_fall_back_to_grim_by_default(self) -> None:
        binding = SimpleNamespace(
            name="HDMI-A-1",
            recorder=FakeRecorder(False),
        )
        with patch.object(live, "_require_binding_alive", lambda _binding: None), \
                patch.object(live, "_pump_events", lambda _ms: None), \
                patch.object(
                    live,
                    "_internal_capture",
                    return_value=(None, "internal failed"),
                ), patch.object(
                    live,
                    "_external_capture",
                    side_effect=AssertionError("grim must not be called by default"),
                ):
            data, passed, source = live._motion_diff(binding)
        self.assertFalse(passed)
        self.assertEqual(source, "none")
        self.assertIn("отключены", data["error"])


if __name__ == "__main__":
    unittest.main()
