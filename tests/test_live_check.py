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

    def test_layer_visibility_same_level_layer_above_is_potential(self) -> None:
        layers = [
            {
                "namespace": "coinpaper-w3-live-hyprland-HDMI-A-1",
                "level": 1,
                "level_name": "bottom",
                "order": 0,
                "x": 0,
                "y": 0,
                "w": 1920,
                "h": 1080,
                "alpha": 1.0,
            },
            {
                "namespace": "omarchy-background",
                "level": 1,
                "level_name": "bottom",
                "order": 1,
                "x": 0,
                "y": 0,
                "w": 1920,
                "h": 1080,
                "alpha": 1.0,
            },
        ]
        result = live.evaluate_layer_visibility(
            layers,
            "coinpaper-w3-live-hyprland-HDMI-A-1",
            (1920, 1080),
        )
        self.assertEqual(result["status"], "potential_conflict")
        self.assertEqual(result["blockers"], [])
        self.assertEqual(result["confirmed_overlaps"], [])
        self.assertEqual(
            [entry["namespace"] for entry in result["potential_conflicts"]],
            ["omarchy-background"],
        )
        self.assertEqual(
            result["potential_conflicts"][0]["priority"], "high"
        )
        self.assertEqual(result["potential_conflicts"][0]["coverage"], 1.0)

    def test_layer_visibility_same_level_missing_fields_is_unverified(self) -> None:
        layers = [
            {
                "namespace": "coinpaper",
                "level": 1,
                "level_name": "bottom",
                "order": 0,
                "x": 0,
                "y": 0,
                "w": 1920,
                "h": 1080,
                "alpha": 1.0,
            },
            {
                "namespace": "other",
                "level": 1,
                "level_name": "bottom",
                "order": 1,
            },
        ]
        result = live.evaluate_layer_visibility(
            layers,
            "coinpaper",
            (1920, 1080),
        )
        self.assertEqual(result["status"], "unverified")
        self.assertEqual(result["blockers"], [])
        self.assertEqual(result["potential_conflicts"], [])
        self.assertIn("недостаточно данных", result["reason"])
        self.assertEqual(
            result["incomplete"][0]["namespace"], "other"
        )

    def test_layer_visibility_flags_opaque_full_output_upper_layer(self) -> None:
        layers = [
            {
                "namespace": "coinpaper",
                "level": 1,
                "level_name": "bottom",
                "order": 0,
                "x": 0,
                "y": 0,
                "w": 1920,
                "h": 1080,
                "alpha": 1.0,
            },
            {
                "namespace": "lockscreen",
                "level": 3,
                "level_name": "overlay",
                "order": 0,
                "x": 0,
                "y": 0,
                "w": 1920,
                "h": 1080,
                "alpha": 1.0,
            },
        ]
        blocked = live.evaluate_layer_visibility(layers, "coinpaper", (1920, 1080))
        self.assertEqual(blocked["status"], "blocked")
        self.assertEqual(
            [entry["namespace"] for entry in blocked["blockers"]],
            ["lockscreen"],
        )
        self.assertEqual(
            [entry["kind"] for entry in blocked["confirmed_overlaps"]],
            ["full"],
        )
        layers[1]["alpha"] = 0.4
        translucent = live.evaluate_layer_visibility(
            layers, "coinpaper", (1920, 1080)
        )
        self.assertEqual(translucent["status"], "confirmed_partial_overlap")
        self.assertEqual(translucent["blockers"], [])
        self.assertEqual(
            [entry["kind"] for entry in translucent["confirmed_overlaps"]],
            ["partial"],
        )
        self.assertEqual(translucent["confirmed_overlaps"][0]["coverage"], 1.0)
        self.assertFalse(translucent["confirmed_overlaps"][0]["opaque"])
        layers[1]["alpha"] = 1.0
        layers[1]["h"] = 26
        partial_bar = live.evaluate_layer_visibility(
            layers, "coinpaper", (1920, 1080)
        )
        self.assertEqual(partial_bar["status"], "confirmed_partial_overlap")
        self.assertEqual(partial_bar["blockers"], [])
        self.assertEqual(
            [entry["namespace"] for entry in partial_bar["confirmed_overlaps"]],
            ["lockscreen"],
        )
        self.assertLess(partial_bar["confirmed_overlaps"][0]["coverage"], 0.05)

    def test_layer_visibility_panel_32px_same_and_upper_levels(self) -> None:
        own = {
            "namespace": "coinpaper",
            "level": 1,
            "level_name": "bottom",
            "order": 0,
            "x": 0,
            "y": 0,
            "w": 1920,
            "h": 1080,
            "alpha": 1.0,
        }
        panel = {
            "namespace": "panel",
            "x": 0,
            "y": 0,
            "w": 1920,
            "h": 32,
            "alpha": 1.0,
        }
        same = live.evaluate_layer_visibility(
            [
                own,
                {
                    **panel,
                    "level": 1,
                    "level_name": "bottom",
                    "order": 1,
                },
            ],
            "coinpaper",
            (1920, 1080),
        )
        self.assertEqual(same["status"], "potential_conflict")
        self.assertEqual(same["blockers"], [])
        self.assertEqual(same["confirmed_overlaps"], [])
        self.assertEqual(
            [entry["namespace"] for entry in same["potential_conflicts"]],
            ["panel"],
        )
        self.assertAlmostEqual(
            same["potential_conflicts"][0]["coverage"], 32 / 1080, places=5
        )
        upper = live.evaluate_layer_visibility(
            [
                own,
                {
                    **panel,
                    "level": 2,
                    "level_name": "top",
                    "order": 0,
                },
            ],
            "coinpaper",
            (1920, 1080),
        )
        self.assertEqual(upper["status"], "confirmed_partial_overlap")
        self.assertEqual(upper["blockers"], [])
        self.assertEqual(
            [entry["namespace"] for entry in upper["confirmed_overlaps"]],
            ["panel"],
        )
        self.assertEqual(
            upper["confirmed_overlaps"][0]["kind"], "partial"
        )

    def test_layer_visibility_transparent_fullscreens_are_ignored(self) -> None:
        own = {
            "namespace": "coinpaper",
            "level": 1,
            "level_name": "bottom",
            "order": 0,
            "x": 0,
            "y": 0,
            "w": 1920,
            "h": 1080,
            "alpha": 1.0,
        }
        for level, level_name, order in (
            (1, "bottom", 1),
            (3, "overlay", 0),
        ):
            with self.subTest(level=level_name):
                result = live.evaluate_layer_visibility(
                    [
                        own,
                        {
                            "namespace": "transparent",
                            "level": level,
                            "level_name": level_name,
                            "order": order,
                            "x": 0,
                            "y": 0,
                            "w": 1920,
                            "h": 1080,
                            "alpha": 0.0,
                        },
                    ],
                    "coinpaper",
                    (1920, 1080),
                )
                self.assertEqual(result["status"], "verified")
                self.assertEqual(result["blockers"], [])
                self.assertEqual(result["confirmed_overlaps"], [])
                self.assertEqual(result["potential_conflicts"], [])
                self.assertEqual(result["incomplete"], [])

    def test_layer_visibility_same_level_full_opaque_is_not_blocked(self) -> None:
        result = live.evaluate_layer_visibility(
            [
                {
                    "namespace": "coinpaper",
                    "level": 1,
                    "level_name": "bottom",
                    "order": 0,
                    "x": 0,
                    "y": 0,
                    "w": 1920,
                    "h": 1080,
                    "alpha": 1.0,
                },
                {
                    "namespace": "other-live",
                    "level": 1,
                    "level_name": "bottom",
                    "order": 1,
                    "x": 0,
                    "y": 0,
                    "w": 1920,
                    "h": 1080,
                    "alpha": 1.0,
                },
            ],
            "coinpaper",
            (1920, 1080),
        )
        self.assertEqual(result["status"], "potential_conflict")
        self.assertEqual(result["blockers"], [])
        self.assertEqual(result["confirmed_overlaps"], [])
        self.assertEqual(
            result["potential_conflicts"][0]["priority"], "high"
        )

    def test_layer_visibility_same_level_below_snapshot_is_potential(self) -> None:
        result = live.evaluate_layer_visibility(
            [
                {
                    "namespace": "coinpaper",
                    "level": 1,
                    "level_name": "bottom",
                    "order": 1,
                    "x": 0,
                    "y": 0,
                    "w": 1920,
                    "h": 1080,
                    "alpha": 1.0,
                },
                {
                    "namespace": "other-bottom",
                    "level": 1,
                    "level_name": "bottom",
                    "order": 0,
                    "x": 0,
                    "y": 0,
                    "w": 1920,
                    "h": 32,
                    "alpha": 1.0,
                },
            ],
            "coinpaper",
            (1920, 1080),
        )
        self.assertEqual(result["status"], "potential_conflict")
        self.assertEqual(result["blockers"], [])
        self.assertEqual(
            result["potential_conflicts"][0]["priority"], "low"
        )

    def test_layer_visibility_geometry_coordinates_and_offscreen(self) -> None:
        own = {
            "namespace": "coinpaper",
            "level": 1,
            "level_name": "bottom",
            "order": 0,
            "x": 0,
            "y": 0,
            "w": 1920,
            "h": 1080,
            "alpha": 1.0,
        }
        offscreen = live.evaluate_layer_visibility(
            [
                own,
                {
                    "namespace": "offscreen",
                    "level": 2,
                    "level_name": "top",
                    "order": 0,
                    "x": 1920,
                    "y": 0,
                    "w": 1920,
                    "h": 1080,
                    "alpha": 1.0,
                },
            ],
            "coinpaper",
            (1920, 1080),
            output_geometry=(0, 0, 1920, 1080),
        )
        self.assertEqual(offscreen["status"], "verified")
        self.assertEqual(offscreen["blockers"], [])
        shifted = live.evaluate_layer_visibility(
            [
                own,
                {
                    "namespace": "shifted",
                    "level": 2,
                    "level_name": "top",
                    "order": 0,
                    "x": 5,
                    "y": 5,
                    "w": 1920,
                    "h": 1080,
                    "alpha": 1.0,
                },
            ],
            "coinpaper",
            (1920, 1080),
            output_geometry=(0, 0, 1920, 1080),
        )
        self.assertEqual(shifted["status"], "confirmed_partial_overlap")
        self.assertEqual(shifted["blockers"], [])
        self.assertLess(
            shifted["confirmed_overlaps"][0]["coverage"], 0.995
        )
        oversized = live.evaluate_layer_visibility(
            [
                own,
                {
                    "namespace": "oversized",
                    "level": 2,
                    "level_name": "top",
                    "order": 0,
                    "x": -5,
                    "y": -5,
                    "w": 1930,
                    "h": 1090,
                    "alpha": 1.0,
                },
            ],
            "coinpaper",
            (1920, 1080),
            output_geometry=(0, 0, 1920, 1080),
        )
        self.assertEqual(oversized["status"], "blocked")
        self.assertEqual(
            [entry["namespace"] for entry in oversized["blockers"]],
            ["oversized"],
        )

    def test_layer_visibility_missing_metadata_stays_unverified(self) -> None:
        own = {
            "namespace": "coinpaper",
            "level": 1,
            "level_name": "bottom",
            "order": 0,
            "x": 0,
            "y": 0,
            "w": 1920,
            "h": 1080,
            "alpha": 1.0,
        }
        base = {
            "namespace": "overlay",
            "level": 3,
            "level_name": "overlay",
            "order": 0,
            "x": 0,
            "y": 0,
            "w": 1920,
            "h": 1080,
            "alpha": 1.0,
        }
        mutations = [
            ("missing-x", lambda e: e.pop("x")),
            ("missing-y", lambda e: e.pop("y")),
            ("missing-w", lambda e: e.pop("w")),
            ("zero-w", lambda e: e.update(w=0)),
            ("missing-alpha", lambda e: e.pop("alpha")),
            ("string-alpha", lambda e: e.update(alpha="1.0")),
            ("alpha-out-of-range", lambda e: e.update(alpha=1.2)),
            ("nan-alpha", lambda e: e.update(alpha=float("nan"))),
            ("missing-level", lambda e: e.pop("level")),
        ]
        for label, mutate in mutations:
            with self.subTest(case=label):
                entry = dict(base)
                mutate(entry)
                result = live.evaluate_layer_visibility(
                    [own, entry],
                    "coinpaper",
                    (1920, 1080),
                )
                self.assertEqual(result["status"], "unverified")
                self.assertEqual(result["blockers"], [])
                self.assertIn("недостаточно данных", result["reason"])
        same_missing_order = live.evaluate_layer_visibility(
            [
                own,
                {
                    "namespace": "panel",
                    "level": 1,
                    "level_name": "bottom",
                    "x": 0,
                    "y": 0,
                    "w": 1920,
                    "h": 32,
                    "alpha": 1.0,
                },
            ],
            "coinpaper",
            (1920, 1080),
        )
        self.assertEqual(same_missing_order["status"], "unverified")
        self.assertEqual(same_missing_order["blockers"], [])
        no_output_size = live.evaluate_layer_visibility(
            [own, base],
            "coinpaper",
            None,
        )
        self.assertEqual(no_output_size["status"], "unverified")
        self.assertEqual(no_output_size["blockers"], [])
        own_missing_level = live.evaluate_layer_visibility(
            [{"namespace": "coinpaper", "order": 0}, base],
            "coinpaper",
            (1920, 1080),
        )
        self.assertEqual(own_missing_level["status"], "unverified")

    def test_layer_visibility_excludes_own_surface_and_requires_unique_match(self) -> None:
        own = {
            "namespace": "coinpaper",
            "level": 1,
            "level_name": "bottom",
            "order": 0,
            "x": 0,
            "y": 0,
            "w": 1920,
            "h": 1080,
            "alpha": 1.0,
        }
        result = live.evaluate_layer_visibility(
            [own],
            "coinpaper",
            (1920, 1080),
        )
        self.assertEqual(result["status"], "verified")
        for key in (
            "blockers",
            "confirmed_overlaps",
            "potential_conflicts",
            "incomplete",
        ):
            self.assertEqual(result[key], [])
        self.assertIs(result["ours"], own)
        duplicate = live.evaluate_layer_visibility(
            [own, {**own, "order": 1}],
            "coinpaper",
            (1920, 1080),
        )
        self.assertEqual(duplicate["status"], "unverified")
        self.assertEqual(duplicate["blockers"], [])
        self.assertIn("несколько поверхностей", duplicate["reason"])

    def test_parse_then_evaluate_preserves_missing_namespace(self) -> None:
        payload = {
            "HDMI-A-1": {
                "levels": {
                    "1": [
                        {
                            "namespace": "coinpaper",
                            "x": 0,
                            "y": 0,
                            "w": 1920,
                            "h": 1080,
                            "alpha": 1.0,
                        },
                        {
                            "x": 0,
                            "y": 0,
                            "w": 1920,
                            "h": 1080,
                            "alpha": 1.0,
                            "pid": 123,
                        },
                    ]
                }
            }
        }
        parsed = live.parse_hyprland_layers(payload)
        layers = parsed["HDMI-A-1"]
        self.assertEqual(len(layers), 2)
        self.assertTrue(
            any(
                entry.get("parse_incomplete") == ["namespace"]
                for entry in layers
            )
        )
        result = live.evaluate_layer_visibility(
            layers,
            "coinpaper",
            (1920, 1080),
        )
        self.assertEqual(result["status"], "unverified")
        self.assertEqual(result["blockers"], [])
        self.assertTrue(
            any(
                "namespace" in entry.get("missing", [])
                for entry in result["incomplete"]
            )
        )

    def test_parse_then_evaluate_preserves_unknown_level(self) -> None:
        for level_key in ("9", "bogus"):
            with self.subTest(level_key=level_key):
                payload = {
                    "HDMI-A-1": {
                        "levels": {
                            "1": [
                                {
                                    "namespace": "coinpaper",
                                    "x": 0,
                                    "y": 0,
                                    "w": 1920,
                                    "h": 1080,
                                    "alpha": 1.0,
                                }
                            ],
                            level_key: [
                                {
                                    "namespace": "mystery",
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
                layers = parsed["HDMI-A-1"]
                self.assertEqual(len(layers), 2)
                self.assertTrue(
                    any(
                        entry.get("parse_incomplete") == ["level"]
                        for entry in layers
                    )
                )
                result = live.evaluate_layer_visibility(
                    layers,
                    "coinpaper",
                    (1920, 1080),
                )
                self.assertEqual(result["status"], "unverified")
                self.assertEqual(result["blockers"], [])
                self.assertTrue(result["incomplete"])

    def test_parse_then_evaluate_preserves_panel_and_transparent(self) -> None:
        payload = {
            "HDMI-A-1": {
                "levels": {
                    "1": [
                        {
                            "namespace": "coinpaper",
                            "x": 0,
                            "y": 0,
                            "w": 1920,
                            "h": 1080,
                            "alpha": 1.0,
                        }
                    ],
                    "2": [
                        {
                            "namespace": "panel",
                            "x": 0,
                            "y": 0,
                            "w": 1920,
                            "h": 32,
                            "alpha": 1.0,
                        }
                    ],
                    "3": [
                        {
                            "namespace": "transparent",
                            "x": 0,
                            "y": 0,
                            "w": 1920,
                            "h": 1080,
                            "alpha": 0.0,
                        }
                    ],
                }
            }
        }
        parsed = live.parse_hyprland_layers(payload)
        result = live.evaluate_layer_visibility(
            parsed["HDMI-A-1"],
            "coinpaper",
            (1920, 1080),
        )
        self.assertEqual(result["status"], "confirmed_partial_overlap")
        self.assertEqual(result["blockers"], [])
        self.assertEqual(
            [entry["namespace"] for entry in result["confirmed_overlaps"]],
            ["panel"],
        )
        self.assertEqual(result["potential_conflicts"], [])
        self.assertEqual(result["incomplete"], [])

    def test_parse_then_evaluate_global_coordinates_require_origin(self) -> None:
        payload = {
            "HDMI-A-1": {
                "levels": {
                    "1": [
                        {
                            "namespace": "coinpaper",
                            "x": 1920,
                            "y": 0,
                            "w": 1920,
                            "h": 1080,
                            "alpha": 1.0,
                        }
                    ],
                    "3": [
                        {
                            "namespace": "lockscreen",
                            "x": 1920,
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
        layers = parsed["HDMI-A-1"]
        unknown = live.evaluate_layer_visibility(
            layers,
            "coinpaper",
            (1920, 1080),
        )
        self.assertEqual(unknown["status"], "unverified")
        self.assertEqual(unknown["blockers"], [])
        self.assertIn("начало координат", unknown["reason"])
        known = live.evaluate_layer_visibility(
            layers,
            "coinpaper",
            (1920, 1080),
            output_geometry=(1920, 0, 1920, 1080),
        )
        self.assertEqual(known["status"], "blocked")
        self.assertEqual(
            [entry["namespace"] for entry in known["blockers"]],
            ["lockscreen"],
        )
        wrong_origin = live.evaluate_layer_visibility(
            layers,
            "coinpaper",
            (1920, 1080),
            output_geometry=(0, 0, 1920, 1080),
        )
        self.assertEqual(wrong_origin["status"], "unverified")
        self.assertEqual(wrong_origin["blockers"], [])

    def test_parse_then_evaluate_global_coordinates_without_own_geometry(self) -> None:
        payload = {
            "HDMI-A-1": {
                "levels": {
                    "1": [{"namespace": "coinpaper"}],
                    "3": [
                        {
                            "namespace": "lockscreen",
                            "x": 1920,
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
        layers = parsed["HDMI-A-1"]
        unknown = live.evaluate_layer_visibility(
            layers,
            "coinpaper",
            (1920, 1080),
        )
        self.assertEqual(unknown["status"], "unverified")
        self.assertEqual(unknown["blockers"], [])
        known = live.evaluate_layer_visibility(
            layers,
            "coinpaper",
            (1920, 1080),
            output_geometry=(1920, 0, 1920, 1080),
        )
        self.assertEqual(known["status"], "unverified")
        self.assertEqual(known["blockers"], [])

    def test_hyprland_layer_visibility_uses_monitor_geometry(self) -> None:
        layers_payload = {
            "HDMI-A-1": {
                "levels": {
                    "1": [
                        {
                            "namespace": "coinpaper",
                            "x": 1920,
                            "y": 0,
                            "w": 1920,
                            "h": 1080,
                            "alpha": 1.0,
                        }
                    ],
                    "3": [
                        {
                            "namespace": "lockscreen",
                            "x": 1920,
                            "y": 0,
                            "w": 1920,
                            "h": 1080,
                            "alpha": 1.0,
                        }
                    ],
                }
            }
        }
        monitors_payload = [
            {
                "name": "HDMI-A-1",
                "x": 1920,
                "y": 0,
                "width": 3840,
                "height": 2160,
                "scale": 2.0,
                "transform": 0,
                "disabled": False,
            }
        ]

        def runner(cmd):
            if cmd[-1] == "layers":
                return subprocess.CompletedProcess(
                    cmd, 0, json.dumps(layers_payload), ""
                )
            if cmd[-1] == "monitors":
                return subprocess.CompletedProcess(
                    cmd, 0, json.dumps(monitors_payload), ""
                )
            return subprocess.CompletedProcess(cmd, 1, "", "unexpected")

        result = live._hyprland_layer_visibility(
            "HDMI-A-1",
            "coinpaper",
            (1920, 1080),
            runner=runner,
        )
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(
            [entry["namespace"] for entry in result["blockers"]],
            ["lockscreen"],
        )
        self.assertEqual(
            result["output_geometry"], [1920.0, 0.0, 1920.0, 1080.0]
        )

        def no_monitor_runner(cmd):
            if cmd[-1] == "layers":
                return subprocess.CompletedProcess(
                    cmd, 0, json.dumps(layers_payload), ""
                )
            return subprocess.CompletedProcess(cmd, 0, "[]", "")

        missing = live._hyprland_layer_visibility(
            "HDMI-A-1",
            "coinpaper",
            (1920, 1080),
            runner=no_monitor_runner,
        )
        self.assertEqual(missing["status"], "unverified")

    def _hyprland_visibility_from_payload(
        self,
        layers_payload: dict,
    ) -> dict:
        monitors_payload = [
            {
                "name": "HDMI-A-1",
                "x": 0,
                "y": 0,
                "width": 1920,
                "height": 1080,
                "scale": 1.0,
                "transform": 0,
                "disabled": False,
            }
        ]

        def runner(cmd):
            if cmd[-1] == "layers":
                return subprocess.CompletedProcess(
                    cmd, 0, json.dumps(layers_payload), ""
                )
            if cmd[-1] == "monitors":
                return subprocess.CompletedProcess(
                    cmd, 0, json.dumps(monitors_payload), ""
                )
            return subprocess.CompletedProcess(cmd, 1, "", "unexpected")

        return live._hyprland_layer_visibility(
            "HDMI-A-1",
            "coinpaper",
            (1920, 1080),
            runner=runner,
        )

    def test_hyprland_visibility_transparent_own_surface_is_unverified(self) -> None:
        result = self._hyprland_visibility_from_payload(
            {
                "HDMI-A-1": {
                    "levels": {
                        "1": [
                            {
                                "namespace": "coinpaper",
                                "x": 0,
                                "y": 0,
                                "w": 1920,
                                "h": 1080,
                                "alpha": 0.0,
                            }
                        ]
                    }
                }
            }
        )
        self.assertEqual(result["status"], "unverified")
        self.assertEqual(result["blockers"], [])
        self.assertEqual(result["confirmed_overlaps"], [])
        self.assertEqual(result["potential_conflicts"], [])
        self.assertIn("прозрач", result["reason"])

    def test_hyprland_visibility_own_surface_missing_geometry_is_unverified(self) -> None:
        result = self._hyprland_visibility_from_payload(
            {
                "HDMI-A-1": {
                    "levels": {
                        "1": [
                            {
                                "namespace": "coinpaper",
                                "alpha": 1.0,
                            }
                        ]
                    }
                }
            }
        )
        self.assertEqual(result["status"], "unverified")
        self.assertEqual(result["blockers"], [])
        self.assertEqual(result["confirmed_overlaps"], [])
        self.assertEqual(result["potential_conflicts"], [])
        self.assertTrue(
            any(
                set(entry.get("missing", []))
                >= {"x", "y", "w", "h"}
                for entry in result["incomplete"]
            )
        )

    def test_hyprland_visibility_own_surface_missing_alpha_is_unverified(self) -> None:
        result = self._hyprland_visibility_from_payload(
            {
                "HDMI-A-1": {
                    "levels": {
                        "1": [
                            {
                                "namespace": "coinpaper",
                                "x": 0,
                                "y": 0,
                                "w": 1920,
                                "h": 1080,
                            }
                        ]
                    }
                }
            }
        )
        self.assertEqual(result["status"], "unverified")
        self.assertEqual(result["blockers"], [])
        self.assertEqual(result["confirmed_overlaps"], [])
        self.assertEqual(result["potential_conflicts"], [])
        self.assertTrue(
            any(
                "alpha" in entry.get("missing", [])
                for entry in result["incomplete"]
            )
        )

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

    def test_binding_visibility_new_statuses_are_unverified_not_failed(self) -> None:
        cases = (
            (
                "potential_conflict",
                "обнаружен потенциальный конфликт слоёв",
                [{"namespace": "other-bottom"}],
                [],
            ),
            (
                "confirmed_partial_overlap",
                "подтверждено частичное или полупрозрачное перекрытие",
                [],
                [{"namespace": "panel"}],
            ),
        )
        for layer_status, reason, potential, confirmed in cases:
            with (
                self.subTest(status=layer_status),
                tempfile.TemporaryDirectory() as temporary,
                redirect_stdout(StringIO()),
            ):
                recorder = live.Recorder(
                    Path(temporary), "hyprland", 5, True, False
                )
                binding = SimpleNamespace(
                    name="HDMI-A-1",
                    scope="coinpaper-test",
                    screen=object(),
                )
                layer_result = {
                    "status": layer_status,
                    "layer": "bottom",
                    "reason": reason,
                    "blockers": [],
                    "confirmed_overlaps": confirmed,
                    "potential_conflicts": potential,
                    "incomplete": [],
                }
                with patch.object(
                    live,
                    "_hyprland_layer_visibility",
                    return_value=layer_result,
                ), patch.object(
                    live.shiboken6, "isValid", return_value=False
                ):
                    ok, dimensions = live._check_binding_visibility(
                        recorder,
                        binding,
                        "initial",
                        target="hyprland",
                        detected="hyprland",
                    )
                self.assertTrue(ok)
                self.assertIsNone(dimensions)
                self.assertFalse(recorder.failed)
                self.assertEqual(
                    recorder.summary["visibility"]["HDMI-A-1"]["status"],
                    "unverified",
                )
                record = recorder.summary["checks"][-1]
                self.assertEqual(record["status"], "UNVERIFIED")
                self.assertIn("Hyprland", record["detail"])
                self.assertEqual(
                    record["data"]["layer_order"]["status"], layer_status
                )
                recorder.finish()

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
