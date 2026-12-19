"""Regression tests for the live W3 kit fixes."""

from __future__ import annotations

import json
import subprocess
import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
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

    def size(self):
        return (self._width, self._height)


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

    def test_motion_is_internal_and_does_not_fall_back_to_grim(self) -> None:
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
        self.assertEqual(source, "qt-grab")
        self.assertIn("internal failed", data["error"])

        enabled_binding = SimpleNamespace(
            name="HDMI-A-1",
            recorder=FakeRecorder(True),
        )
        with patch.object(live, "_require_binding_alive", lambda _binding: None), \
                patch.object(live, "_pump_events", lambda _ms: None), \
                patch.object(
                    live,
                    "_internal_capture",
                    side_effect=[
                        (FakeImage(), None),
                        (FakeImage(), None),
                    ],
                ), patch.object(
                    live,
                    "_analysis_image",
                    side_effect=lambda image: image,
                ), patch.object(
                    live,
                    "_animation_roi",
                    side_effect=lambda image: image,
                ), patch.object(
                    live,
                    "_diff_stats",
                    return_value={"changed_pct": 1.0, "max": 10},
                ), patch.object(
                    live,
                    "_external_capture",
                    side_effect=AssertionError("grim must not be used for render"),
                ):
            data, passed, source = live._motion_diff(enabled_binding)
        self.assertTrue(passed)
        self.assertEqual(source, "qt-grab")
        self.assertEqual(data["changed_pct"], 1.0)

    def test_parse_hyprland_layers_orders_bottom_to_top(self) -> None:
        payload = {
            "HDMI-A-1": {
                "levels": {
                    "1": [
                        {
                            "namespace": "coinpaper-w3-live-hyprland-HDMI-A-1",
                            "x": 0,
                            "y": 0,
                            "w": 1920,
                            "h": 1080,
                            "alpha": 1.0,
                        }
                    ],
                    "0": [
                        {
                            "namespace": "omarchy-background",
                            "x": 0,
                            "y": 0,
                            "w": 1920,
                            "h": 1080,
                            "alpha": 1.0,
                        }
                    ],
                }
            }
        }
        parsed = live.parse_hyprland_layers(payload)
        names = [entry["namespace"] for entry in parsed["HDMI-A-1"]]
        self.assertEqual(
            names,
            [
                "omarchy-background",
                "coinpaper-w3-live-hyprland-HDMI-A-1",
            ],
        )
        result = live.evaluate_layer_visibility(
            parsed["HDMI-A-1"],
            "coinpaper-w3-live-hyprland-HDMI-A-1",
            (1920, 1080),
        )
        self.assertEqual(result["status"], "verified")
        self.assertEqual(result["layer"], "bottom")
        self.assertEqual(result["blockers"], [])

    def test_layer_visibility_flags_same_level_layer_mapped_above(self) -> None:
        layers = [
            {
                "namespace": "coinpaper-w3-live-hyprland-HDMI-A-1",
                "level": 0,
                "level_name": "background",
                "order": 0,
            },
            {
                "namespace": "omarchy-background",
                "level": 0,
                "level_name": "background",
                "order": 1,
            },
        ]
        result = live.evaluate_layer_visibility(
            layers,
            "coinpaper-w3-live-hyprland-HDMI-A-1",
            (1920, 1080),
        )
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(
            [entry["namespace"] for entry in result["blockers"]],
            ["omarchy-background"],
        )

    def test_layer_visibility_flags_opaque_full_output_upper_layer(self) -> None:
        layers = [
            {
                "namespace": "coinpaper",
                "level": 1,
                "level_name": "bottom",
                "order": 0,
            },
            {
                "namespace": "lockscreen",
                "level": 3,
                "level_name": "overlay",
                "order": 0,
                "w": 1920,
                "h": 1080,
                "alpha": 1.0,
            },
        ]
        blocked = live.evaluate_layer_visibility(layers, "coinpaper", (1920, 1080))
        self.assertEqual(blocked["status"], "blocked")
        layers[1]["alpha"] = 0.4
        visible = live.evaluate_layer_visibility(layers, "coinpaper", (1920, 1080))
        self.assertEqual(visible["status"], "verified")
        layers[1]["alpha"] = 1.0
        layers[1]["h"] = 26
        visible_bar = live.evaluate_layer_visibility(
            layers, "coinpaper", (1920, 1080)
        )
        self.assertEqual(visible_bar["status"], "verified")

    def test_layer_visibility_unverified_without_layer_or_output(self) -> None:
        self.assertEqual(
            live.evaluate_layer_visibility([], "coinpaper")["status"],
            "unverified",
        )
        ok = subprocess.CompletedProcess(
            ["hyprctl", "-j", "layers"],
            0,
            json.dumps({"eDP-1": {"levels": {"1": []}}}),
            "",
        )
        missing = live._hyprland_layer_visibility(
            "HDMI-A-1", "coinpaper", (1920, 1080), runner=lambda _cmd: ok
        )
        self.assertEqual(missing["status"], "unverified")
        failed = live._hyprland_layer_visibility(
            "HDMI-A-1",
            "coinpaper",
            (1920, 1080),
            runner=lambda _cmd: subprocess.CompletedProcess(
                ["hyprctl"], 1, "", "boom"
            ),
        )
        self.assertEqual(failed["status"], "unverified")
        invalid = live._hyprland_layer_visibility(
            "HDMI-A-1",
            "coinpaper",
            (1920, 1080),
            runner=lambda _cmd: subprocess.CompletedProcess(
                ["hyprctl"], 0, "not json", ""
            ),
        )
        self.assertEqual(invalid["status"], "unverified")
        unavailable = live._hyprland_layer_visibility(
            "HDMI-A-1",
            "coinpaper",
            (1920, 1080),
            runner=lambda _cmd: None,
        )
        self.assertEqual(unavailable["status"], "unverified")

    def test_visibility_decision_never_counts_unconfirmed_as_pass(self) -> None:
        status, check, detail = live.visibility_decision([], [], ["нет hyprctl"])
        self.assertEqual((status, check), ("unverified", "UNVERIFIED"))
        self.assertIn("не проверена", detail)
        status, check, _ = live.visibility_decision(
            [], [{"method": "hyprland-layer-order"}], []
        )
        self.assertEqual((status, check), ("verified", "PASS"))
        status, check, _ = live.visibility_decision(
            ["перекрыто"],
            [{"method": "external-screenshot"}],
            [],
        )
        self.assertEqual((status, check), ("blocked", "FAIL"))

    def test_recorder_marks_visibility_unverified_not_failed(self) -> None:
        with tempfile.TemporaryDirectory() as temporary, redirect_stdout(
            StringIO()
        ):
            recorder = live.Recorder(Path(temporary), "hyprland", 5, True, False)
            recorder.summary["screens"]["eDP-1"] = {"name": "eDP-1"}
            recorder.check(
                "eDP-1:initial:visibility",
                False,
                "видимость не проверена",
                status="UNVERIFIED",
            )
            recorder.finish()
            self.assertFalse(recorder.failed)
            self.assertEqual(recorder.summary["result"], "PASS")
            self.assertFalse(recorder.summary["complete"])
            self.assertFalse(
                recorder.summary["coverage"]["visibility_confirmed"]
            )
            record = recorder.summary["checks"][0]
            self.assertIsNone(record["passed"])
            self.assertEqual(record["status"], "UNVERIFIED")


if __name__ == "__main__":
    unittest.main()
