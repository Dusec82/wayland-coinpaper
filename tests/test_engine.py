"""Tests for the render-engine integration with the pinned Core."""

from __future__ import annotations

import json
import os
import tempfile
import time
import unittest
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PySide6.QtCore import QObject
from PySide6.QtWidgets import QApplication

from coinpaper_wayland.core import CORE_COMMIT, CORE_TAG, export_core
from coinpaper_wayland.engine import CLOCK_HINTS, RenderEngine

PROJECT_ROOT = Path(__file__).resolve().parents[1]
CORE_REPO = PROJECT_ROOT.parent / "coinpaper-core"
FIXTURE_PATH = PROJECT_ROOT / "fixtures" / "btc_24h.json"


class EngineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        if not CORE_REPO.is_dir():
            raise unittest.SkipTest("Coinpaper Core repository is unavailable")
        cls._temporary = tempfile.TemporaryDirectory(
            prefix="coinpaper-engine-"
        )
        cls.root = Path(cls._temporary.name)
        cls.core_dir = export_core(
            CORE_REPO,
            cls.root / "core",
            tag=CORE_TAG,
            commit=CORE_COMMIT,
        )
        cls.app = QApplication.instance() or QApplication([])

    @classmethod
    def tearDownClass(cls) -> None:
        cls._temporary.cleanup()

    def make_engine(self, **options) -> RenderEngine:
        options.setdefault("width", 640)
        options.setdefault("height", 360)
        options.setdefault("time_ms", 1720774800000)
        engine = RenderEngine(self.core_dir, **options)
        self.addCleanup(self.release_engine, engine)
        return engine

    @staticmethod
    def release_engine(engine: RenderEngine) -> None:
        if not engine.released:
            engine.release()
        QApplication.processEvents()

    def wait_until(self, condition, timeout: float = 5.0) -> bool:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self.app.processEvents()
            if condition():
                return True
            time.sleep(0.01)
        self.app.processEvents()
        return condition()

    @staticmethod
    def opposite_trend_fixture() -> str:
        data = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
        price = data["bars"][-1][4]
        data["bars"] = data["bars"][1:] + [[
            data["end"],
            price * 0.86,
            price + 20,
            price,
            price * 0.87,
            12.0,
        ]]
        data["end"] += 60
        return json.dumps(data)

    def test_clock_skew_overlay_is_localized_and_updates(self) -> None:
        engine = self.make_engine(
            scene="Aurora", language="ru"
        )
        overlay = engine._host.findChild(QObject, "dataOverlayText")
        self.assertIsNotNone(overlay)
        self.assertEqual(
            overlay.property("text"), "ЗАГРУЗКА КОТИРОВОК..."
        )

        engine.clear_data("unavailable")
        self.app.processEvents()
        self.assertEqual(overlay.property("text"), "НЕТ КОТИРОВОК")

        engine.clear_data("clock_skew")
        self.app.processEvents()
        state = engine.state()
        self.assertEqual(state["data_state"], "clock_skew")
        self.assertTrue(state["clock_skew"])
        self.assertFalse(state["has_quote"])
        self.assertEqual(state["clock_hint"], CLOCK_HINTS["ru"])
        self.assertEqual(
            overlay.property("text"),
            "НЕТ КОТИРОВОК\n" + CLOCK_HINTS["ru"],
        )

        engine.set_language("en")
        self.app.processEvents()
        self.assertEqual(engine.state()["clock_hint"], CLOCK_HINTS["en"])
        self.assertEqual(
            overlay.property("text"),
            "NO QUOTES AVAILABLE\n" + CLOCK_HINTS["en"],
        )

        engine.clear_data("unavailable")
        self.app.processEvents()
        self.assertEqual(overlay.property("text"), "NO QUOTES AVAILABLE")
        engine.clear_data("loading")
        self.app.processEvents()
        self.assertEqual(overlay.property("text"), "LOADING QUOTES...")
        engine.set_language("ru")
        self.app.processEvents()
        self.assertEqual(
            overlay.property("text"), "ЗАГРУЗКА КОТИРОВОК..."
        )
        engine.clear_data("unavailable")
        self.app.processEvents()
        self.assertEqual(overlay.property("text"), "НЕТ КОТИРОВОК")

        engine.set_data(
            FIXTURE_PATH.read_text(encoding="utf-8"),
            symbol="BTC",
            period="24H",
        )
        self.app.processEvents()
        self.assertEqual(engine.state()["data_state"], "ready")
        engine.set_data_status("clock_skew")
        self.assertEqual(engine.state()["data_state"], "ready")
        self.assertTrue(engine.state()["has_quote"])
        self.assertFalse(engine.state()["clock_skew"])

        with self.assertRaises(ValueError):
            engine.set_language("de")
        with self.assertRaises(ValueError):
            engine.clear_data("broken")

    def test_landscape_south_hemisphere_uses_mirrored_sky(self) -> None:
        engine = self.make_engine(
            scene="Landscape",
            city={
                "name": "Cape Town",
                "lat": -33.92584,
                "lon": 18.42322,
            },
        )
        engine.set_data(
            FIXTURE_PATH.read_text(encoding="utf-8"),
            symbol="BTC",
            period="24H",
        )
        for _ in range(5):
            self.app.processEvents()

        def clock() -> dict:
            item = engine._stage.property("front").property("item")

            def find(obj):
                if obj is None:
                    return None
                try:
                    value = obj.property("clock")
                except RuntimeError:
                    value = None
                if value is not None and hasattr(value, "toVariant"):
                    return value.toVariant()
                for child in obj.children():
                    found = find(child)
                    if found is not None:
                        return found
                return None

            found = find(item)
            self.assertIsNotNone(found)
            return found

        morning = clock()
        self.assertEqual(morning["visible"], 1)
        self.assertGreater(morning["x"], 0.525)

        engine.set_city(
            {"name": "Perth", "lat": -31.95224, "lon": 115.8614}
        )
        for _ in range(5):
            self.app.processEvents()
        afternoon = clock()
        self.assertEqual(afternoon["visible"], 1)
        self.assertLess(afternoon["x"], 0.525)

    def test_all_scenes_switch_and_pause_resume(self) -> None:
        engine = self.make_engine(scene="Aurora")
        engine.set_data(
            FIXTURE_PATH.read_text(encoding="utf-8"),
            symbol="BTC",
            period="24H",
        )
        self.assertTrue(
            self.wait_until(
                lambda: engine.state()["loaded"] == 1
                and engine.state()["scene"] == "Aurora"
                and not engine.state()["changing"]
            )
        )
        for scene in ("Landscape", "Zen", "Terminal", "Blueprint", "Aurora"):
            engine.set_scene(scene)
            self.assertTrue(
                self.wait_until(
                    lambda: engine.state()["scene"] == scene
                    and engine.state()["loaded"] == 1
                    and not engine.state()["changing"]
                ),
                scene,
            )
            self.assertEqual(engine.state()["scene"], scene)
            engine.pause()
            self.app.processEvents()
            self.assertTrue(engine.state()["paused"])
            self.assertFalse(engine.state()["animate"])
            engine.resume()
            self.assertTrue(
                self.wait_until(lambda: engine.state()["animate"]),
                scene,
            )
            self.assertFalse(engine.state()["paused"])

    def test_pause_snaps_quote_animation_with_current_core(self) -> None:
        engine = self.make_engine(scene="Terminal")
        engine.set_data(
            FIXTURE_PATH.read_text(encoding="utf-8"),
            symbol="BTC",
            period="24H",
        )
        self.assertTrue(
            self.wait_until(
                lambda: engine.state()["loaded"] == 1
                and engine.state()["scene"] == "Terminal"
                and not engine.state()["changing"]
            )
        )
        engine.set_data(
            self.opposite_trend_fixture(), symbol="BTC", period="24H"
        )
        item = engine.current_scene_item()
        self.assertTrue(self.wait_until(lambda: item.property("t") < 0.99))
        engine.pause()
        self.app.processEvents()
        self.assertEqual(item.property("t"), 1)
        self.assertIsNone(item.property("pairs"))
        self.assertEqual(
            item.property("accent").name(),
            item.property("accentTarget").name(),
        )
        engine.resume()
        self.assertTrue(self.wait_until(lambda: engine.state()["animate"]))

        engine.set_scene("Aurora")
        self.assertTrue(
            self.wait_until(
                lambda: engine.state()["scene"] == "Aurora"
                and not engine.state()["changing"]
            )
        )
        engine.set_data(
            FIXTURE_PATH.read_text(encoding="utf-8"),
            symbol="BTC",
            period="24H",
        )
        self.app.processEvents()
        engine.set_data(
            self.opposite_trend_fixture(), symbol="BTC", period="24H"
        )
        self.app.processEvents()
        item = engine.current_scene_item()
        self.assertTrue(
            self.wait_until(
                lambda: item.property("pairs") is not None
                or item.property("tone") != item.property("targetTone")
            )
        )
        engine.pause()
        self.app.processEvents()
        self.assertIsNone(item.property("pairs"))
        self.assertEqual(
            item.property("tone"), item.property("targetTone")
        )
        self.assertEqual(item.property("wave"), 1)
        self.assertTrue(self.wait_until(lambda: not engine.state()["animate"]))
        phase = item.property("phase")
        time.sleep(0.15)
        self.app.processEvents()
        self.assertEqual(item.property("phase"), phase)
        engine.resume()
        self.assertTrue(self.wait_until(lambda: engine.state()["animate"]))

    def test_aurora_uses_single_crisp_fill_without_edge_canvases(self) -> None:
        # Core 0.1.5 restores the pre-0.1.4 single Shape fill with sharp edges.
        # The EdgeFade Canvas slices, Screen.devicePixelRatio snapping and
        # related helper properties must not return to Aurora.
        engine = self.make_engine(scene="Aurora")
        engine.set_data(
            FIXTURE_PATH.read_text(encoding="utf-8"),
            symbol="BTC",
            period="24H",
        )
        item = engine.current_scene_item()

        def has_curve() -> bool:
            raw = item.property("curve")
            if hasattr(raw, "toVariant"):
                raw = raw.toVariant()
            return isinstance(raw, list) and len(raw) > 1

        self.assertTrue(
            self.wait_until(
                lambda: engine.state()["loaded"] == 1
                and engine.state()["scene"] == "Aurora"
                and not engine.state()["changing"]
                and has_curve()
            )
        )
        self.assertEqual(engine.state()["output_scale"], 1.0)
        self.assertIsNotNone(item)
        for name in (
            "dpr",
            "fillRamp",
            "leftOuter",
            "leftCut",
            "rightCut",
            "rightOuter",
            "fillSlices",
            "edgeAccent",
        ):
            self.assertIsNone(item.property(name), name)
        children = item.findChildren(QObject)
        self.assertFalse(
            [
                obj.metaObject().className()
                for obj in children
                if "Canvas" in obj.metaObject().className()
            ]
        )
        paths = []
        for obj in children:
            if obj.metaObject().className() != "QQuickPathPolyline":
                continue
            raw = obj.property("path")
            if hasattr(raw, "toVariant"):
                raw = raw.toVariant()
            paths.append([(float(p.x()), float(p.y())) for p in raw])
        self.assertEqual(len(paths), 2)
        width = float(item.property("width"))
        # The fill polyline is the curve plus the two bottom corners that close
        # the single full-width Shape; the other polyline is the trace itself.
        area = next(
            path
            for path in paths
            if len(path) >= 3
            and abs(path[-1][1] - path[-2][1]) < 1e-4
            and path[-2][0] > path[-1][0]
        )
        trace = next(path for path in paths if path is not area)
        self.assertEqual(len(area), len(trace) + 2)
        self.assertEqual(trace, area[:-2])
        left, _ = area[0]
        right, _ = area[-3]
        bottom = area[-1][1]
        self.assertGreater(left, 0)
        self.assertLess(left, width * 0.1)
        self.assertGreater(right, width * 0.9)
        self.assertLess(right, width)
        self.assertAlmostEqual(area[-2][0], right)
        self.assertAlmostEqual(area[-1][0], left)
        self.assertGreater(bottom, max(point[1] for point in trace))


if __name__ == "__main__":
    unittest.main()
