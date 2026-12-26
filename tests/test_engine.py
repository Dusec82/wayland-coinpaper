"""Tests for the render-engine clock hint and southern sky compatibility."""

from __future__ import annotations

import os
import tempfile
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


if __name__ == "__main__":
    unittest.main()
