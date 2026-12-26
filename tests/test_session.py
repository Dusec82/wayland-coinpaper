"""Unit tests for per-screen scene selection and screen lifecycle."""

from __future__ import annotations

import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from coinpaper_wayland import session as session_module
from coinpaper_wayland.engine import SCENES, validate_scene
from coinpaper_wayland.session import DisplaySession, SessionRestoreError


class FakeSurface:
    def __init__(self) -> None:
        self.destroyed = False


class FakeEngine:
    created: list["FakeEngine"] = []

    def __init__(
        self,
        core_dir,
        *,
        scene,
        width,
        height,
        scale,
        time_ms,
        city=None,
        language="en",
    ) -> None:
        self.core_dir = core_dir
        self.scene = scene
        self.width = width
        self.height = height
        self.scale = scale
        self.auto_time = time_ms is None
        self.time_ms = (
            time.time() * 1000.0 if time_ms is None else time_ms
        )
        self.city = city
        self.language = language
        self.surface = FakeSurface()
        self._released = False
        self._data = None
        self._raw_data = None
        self.data_state = "loading"
        self.clears = 0
        self.set_city_error: Exception | None = None
        self.state_calls = 0
        self.refresh_calls = 0
        self.paused = False
        self.set_scene_calls: list[str] = []
        self.scene_history = [scene]
        FakeEngine.created.append(self)

    def set_data(self, fixture, *, symbol="BTC", period="24H") -> None:
        self._data = (fixture, symbol, period)
        self._raw_data = fixture
        self.data_state = "ready"

    def clear_data(self, status: str = "loading") -> None:
        self._data = None
        self._raw_data = None
        self.data_state = status
        self.clears += 1

    def raw_data(self):
        return self._raw_data

    def set_city(self, city) -> None:
        if self.set_city_error is not None:
            raise self.set_city_error
        self.city = city

    def set_language(self, language) -> None:
        self.language = language

    def pause(self) -> None:
        self.paused = True

    def resume(self) -> None:
        self.paused = False

    def set_data_status(self, status: str) -> None:
        if self._data is None:
            self.data_state = status

    def refresh_time(self, time_ms=None) -> float:
        self.refresh_calls += 1
        if self.auto_time:
            self.time_ms = (
                time.time() * 1000.0
                if time_ms is None
                else float(time_ms)
            )
        return self.time_ms

    @property
    def released(self) -> bool:
        return self._released

    @property
    def has_quote(self) -> bool:
        return self._data is not None

    def set_time(self, time_ms: float) -> None:
        self.auto_time = False
        self.time_ms = float(time_ms)

    def set_scene(self, scene: str) -> None:
        self.scene = scene
        self.set_scene_calls.append(scene)
        self.scene_history.append(scene)

    def state(self):
        self.state_calls += 1
        return {
            "released": self._released,
            "scene": self.scene,
            "data_state": self.data_state,
            "has_quote": self.has_quote,
        }

    def release(self) -> None:
        if self._released:
            return
        self._released = True
        if self.surface is not None:
            self.surface.destroyed = True
        self.surface = None


class FakeAdapter:
    def __init__(self, engine, screen, name) -> None:
        self.engine = engine
        self.screen = screen
        self.name = name
        self.shown = False
        self.closed = False
        self.dismissed = False
        self.close_error: Exception | None = None
        self.close_calls = 0
        self._screen_connection = object()
        self._surface_connections = [object()]

    def show(self) -> None:
        self.shown = True

    def close(self) -> None:
        self.close_calls += 1
        self.closed = True
        self._screen_connection = None
        self._surface_connections = []
        if self.close_error is not None:
            raise self.close_error


def fake_screen(name: str, width: int = 1280, height: int = 720):
    return SimpleNamespace(
        name=lambda: name,
        size=lambda: SimpleNamespace(width=lambda: width, height=lambda: height),
    )


class FakeFeeds:
    symbols = ("BTC", "ETH", "SOL")
    periods = ("1H", "24H", "7D", "30D")

    def __init__(self) -> None:
        self.subscriptions: dict[str, tuple[str, str, object, object]] = {}
        self.unsubscribed: list[str] = []

    def validate_symbol(self, symbol: str) -> str:
        if symbol not in self.symbols:
            raise ValueError(symbol)
        return symbol

    def validate_period(self, period: str) -> str:
        if period not in self.periods:
            raise ValueError(period)
        return period

    def subscribe(self, owner, symbol, period, callback, *, status_callback=None):
        self.subscriptions[owner] = (
            symbol,
            period,
            callback,
            status_callback,
        )

    def unsubscribe(self, owner: str) -> bool:
        self.unsubscribed.append(owner)
        return self.subscriptions.pop(owner, None) is not None

    def poll(self) -> int:
        return 0


class FakeSignal:
    def __init__(self) -> None:
        self.handlers: list[object] = []

    def connect(self, handler) -> None:
        self.handlers.append(handler)

    def disconnect(self, handler) -> None:
        if handler in self.handlers:
            self.handlers.remove(handler)


class FakeApp:
    def __init__(self, screens) -> None:
        self._screens = list(screens)
        self.screenAdded = FakeSignal()
        self.screenRemoved = FakeSignal()

    def screens(self):
        return list(self._screens)


class SceneValidationTests(unittest.TestCase):
    def test_all_core_scenes_are_supported(self) -> None:
        self.assertEqual(
            SCENES,
            ("Aurora", "Landscape", "Zen", "Terminal", "Blueprint"),
        )
        for scene in SCENES:
            self.assertEqual(validate_scene(scene), scene)
        for invalid in ("", "Bogus", None, 3):
            with self.subTest(scene=invalid):
                with self.assertRaises(ValueError):
                    validate_scene(invalid)  # type: ignore[arg-type]


class DisplaySessionTests(unittest.TestCase):
    def setUp(self) -> None:
        FakeEngine.created.clear()
        self.patches = [
            patch.object(session_module, "RenderEngine", FakeEngine),
            patch.object(
                session_module.QCoreApplication,
                "sendPostedEvents",
            ),
            patch.object(
                session_module.QCoreApplication,
                "instance",
                return_value=None,
            ),
            patch.object(
                session_module.shiboken6,
                "isValid",
                side_effect=lambda obj: not getattr(obj, "destroyed", False),
            ),
        ]
        for active_patch in self.patches:
            active_patch.start()
            self.addCleanup(active_patch.stop)

    def make_session(self, factory=None) -> DisplaySession:
        if factory is None:
            factory = lambda engine, screen, name: FakeAdapter(
                engine, screen, name
            )
        return DisplaySession(
            "/nonexistent/core",
            fixture={"symbol": "BTC"},
            adapter_factory=factory,
            city={"name": "Moscow", "lat": 55.75, "lon": 37.62},
            time_ms=1720774800000,
        )

    def test_selection_is_independent_and_validated(self) -> None:
        session = self.make_session()
        self.assertEqual(session.selection("HDMI-A-1"), "Aurora")
        self.assertEqual(
            session.select_scene("HDMI-A-1", "Zen"), "Aurora"
        )
        self.assertEqual(
            session.select_scene("HDMI-A-2", "Blueprint"), "Aurora"
        )
        self.assertEqual(session.selection("HDMI-A-1"), "Zen")
        self.assertEqual(session.selection("HDMI-A-2"), "Blueprint")
        with self.assertRaises(ValueError):
            session.select_scene("HDMI-A-1", "Bogus")
        self.assertEqual(session.selection("HDMI-A-1"), "Zen")
        self.assertEqual(
            session.selected_scenes,
            {"HDMI-A-1": "Zen", "HDMI-A-2": "Blueprint"},
        )

    def test_switch_reconnect_and_release(self) -> None:
        session = self.make_session()
        session.select_scene("LEFT", "Zen")
        left = session.attach_screen(fake_screen("LEFT", 1920, 1080))
        right = session.attach_screen(fake_screen("RIGHT", 1280, 720))
        self.assertEqual(left.engine.scene, "Zen")
        self.assertEqual(right.engine.scene, "Aurora")
        self.assertEqual(left.engine.width, 1920)
        self.assertEqual(left.engine.city["name"], "Moscow")
        self.assertIsNone(
            session.engine("MISSING")
        )
        with self.assertRaises(ValueError):
            session.attach_screen(fake_screen("LEFT"))

        left_engine = left.engine
        right_engine = right.engine
        session.select_scene("LEFT", "Landscape")
        self.assertIs(session.engine("LEFT"), left_engine)
        self.assertEqual(left_engine.set_scene_calls, ["Landscape"])
        self.assertEqual(right_engine.scene, "Aurora")
        self.assertIs(session.engine("RIGHT"), right_engine)
        self.assertEqual(len(FakeEngine.created), 2)

        report = session.detach_screen("LEFT", "disconnect")
        self.assertTrue(report["detached"])
        self.assertTrue(report["surface_destroyed"])
        self.assertTrue(report["engine_released"])
        self.assertTrue(report["adapter_closed"])
        self.assertTrue(report["signals_cleared"])
        self.assertEqual(report["scene"], "Landscape")
        self.assertTrue(left_engine._released)
        self.assertEqual(session.selection("LEFT"), "Landscape")
        self.assertIsNone(session.engine("LEFT"))
        self.assertIs(session.engine("RIGHT"), right_engine)
        self.assertFalse(right_engine._released)
        self.assertEqual(session.selection("RIGHT"), "Aurora")

        reattached = session.attach_screen(fake_screen("LEFT", 1920, 1080))
        self.assertIsNot(reattached.engine, left_engine)
        self.assertEqual(reattached.engine.scene, "Landscape")
        self.assertEqual(session.engine("LEFT"), reattached.engine)

        reports = session.close()
        self.assertEqual(len(reports), 2)
        self.assertTrue(all(item["engine_released"] for item in reports))
        self.assertTrue(reattached.engine._released)
        self.assertTrue(right_engine._released)
        self.assertEqual(session.active_names(), [])
        self.assertEqual(session.selected_scenes, {})

    def test_adapter_failure_releases_engine(self) -> None:
        def failing_factory(engine, screen, name):
            raise RuntimeError("adapter failed")

        session = self.make_session(failing_factory)
        with self.assertRaises(RuntimeError):
            session.attach_screen(fake_screen("LEFT"))
        self.assertEqual(len(FakeEngine.created), 1)
        self.assertTrue(FakeEngine.created[0]._released)
        self.assertEqual(session.active_names(), [])

    def test_feed_selection_drops_late_callbacks_and_keeps_selection(self) -> None:
        feeds = FakeFeeds()
        session = DisplaySession(
            "/nonexistent/core",
            feeds=feeds,
            adapter_factory=lambda engine, screen, name: FakeAdapter(
                engine, screen, name
            ),
            city={"name": "Moscow", "lat": 55.75, "lon": 37.62},
            time_ms=1720774800000,
        )
        entry = session.attach_screen(fake_screen("LEFT"))
        self.assertEqual(
            feeds.subscriptions["LEFT"][:2], ("BTC", "24H")
        )
        btc_callback = feeds.subscriptions["LEFT"][2]
        btc_callback({"symbol": "BTC", "period": "24H", "price": 1})
        self.assertEqual(entry.engine._data[0]["price"], 1)
        self.assertEqual(entry.engine._data[1:], ("BTC", "24H"))

        session.select_asset("LEFT", "ETH")
        self.assertEqual(entry.engine.clears, 1)
        self.assertEqual(
            feeds.subscriptions["LEFT"][:2], ("ETH", "24H")
        )
        eth_callback = feeds.subscriptions["LEFT"][2]
        eth_callback({"symbol": "ETH", "period": "24H", "price": 2})
        self.assertEqual(entry.engine._data[0]["price"], 2)
        self.assertEqual(entry.engine._data[1:], ("ETH", "24H"))
        btc_callback({"symbol": "BTC", "period": "24H", "price": 9})
        self.assertEqual(entry.engine._data[0]["price"], 2)

        session.select_period("LEFT", "1H")
        self.assertEqual(entry.engine.clears, 2)
        self.assertEqual(
            feeds.subscriptions["LEFT"][:2], ("ETH", "1H")
        )
        status_callback = feeds.subscriptions["LEFT"][3]
        status_callback("unavailable")
        self.assertEqual(entry.engine.data_state, "unavailable")
        eth_callback({"symbol": "ETH", "period": "24H", "price": 9})
        self.assertIsNone(entry.engine._data)
        self.assertEqual(entry.engine.data_state, "unavailable")
        self.assertEqual(session.asset("LEFT"), "ETH")
        self.assertEqual(session.period("LEFT"), "1H")

        report = session.detach_screen("LEFT", "disconnect")
        self.assertTrue(report["unsubscribed"])
        self.assertIn("LEFT", feeds.unsubscribed)
        self.assertEqual(session.asset("LEFT"), "ETH")
        self.assertEqual(session.period("LEFT"), "1H")
        self.assertEqual(session.select_pair("LEFT", "SOL", "7D"), ("ETH", "1H"))
        session.attach_screen(fake_screen("LEFT"))
        self.assertEqual(
            feeds.subscriptions["LEFT"][:2], ("SOL", "7D")
        )
        session.close()

    def test_clock_skew_state_language_and_recovery(self) -> None:
        feeds = FakeFeeds()
        session = DisplaySession(
            "/nonexistent/core",
            feeds=feeds,
            adapter_factory=lambda engine, screen, name: FakeAdapter(
                engine, screen, name
            ),
            time_ms=1720774800000,
            language="ru",
        )
        entry = session.attach_screen(fake_screen("LEFT"))
        self.assertEqual(entry.engine.language, "ru")
        apply_quote = feeds.subscriptions["LEFT"][2]
        apply_status = feeds.subscriptions["LEFT"][3]

        apply_status("clock_skew")
        self.assertEqual(entry.engine.data_state, "clock_skew")
        snapshot = session.settings_snapshot()
        self.assertEqual(session.set_language("en"), "en")
        self.assertEqual(entry.engine.language, "en")
        with self.assertRaises(ValueError):
            session.set_language("de")
        self.assertEqual(entry.engine.language, "en")

        apply_quote({"symbol": "BTC", "period": "24H", "price": 1})
        self.assertEqual(entry.engine.data_state, "ready")
        apply_status("clock_skew")
        self.assertEqual(entry.engine.data_state, "ready")
        self.assertTrue(entry.engine.has_quote)

        session.restore_settings_state(snapshot)
        self.assertEqual(entry.engine.data_state, "clock_skew")
        self.assertFalse(entry.engine.has_quote)
        session.detach_screen("LEFT", "test")
        reattached = session.attach_screen(fake_screen("LEFT"))
        self.assertEqual(reattached.engine.language, "en")
        session.close()

    def test_default_engine_time_uses_wall_clock(self) -> None:
        before = time.time() * 1000.0
        session = DisplaySession(
            "/nonexistent/core",
            fixture={"symbol": "BTC"},
            adapter_factory=lambda engine, screen, name: FakeAdapter(
                engine, screen, name
            ),
            city={"name": "Moscow", "lat": 55.75, "lon": 37.62},
        )
        after = time.time() * 1000.0
        entry = session.attach_screen(fake_screen("LEFT"))
        self.assertGreaterEqual(entry.engine.time_ms, before - 1.0)
        self.assertLessEqual(entry.engine.time_ms, after + 1.0)
        session.close()

    def test_auto_clock_refreshes_on_poll_and_set_time_pins(self) -> None:
        with patch(
            "coinpaper_wayland.session.time.time", return_value=1000.0
        ):
            session = DisplaySession(
                "/nonexistent/core",
                fixture={"symbol": "BTC"},
                adapter_factory=lambda engine, screen, name: FakeAdapter(
                    engine, screen, name
                ),
            )
            entry = session.attach_screen(fake_screen("LEFT"))
            self.assertTrue(entry.engine.auto_time)
            self.assertEqual(entry.engine.time_ms, 1000.0 * 1000.0)
        with patch(
            "coinpaper_wayland.session.time.time", return_value=1060.0
        ):
            refresh_before = entry.engine.refresh_calls
            state_before = entry.engine.state_calls
            session.poll()
            self.assertEqual(entry.engine.time_ms, 1060.0 * 1000.0)
            self.assertEqual(
                entry.engine.refresh_calls, refresh_before + 1
            )
            self.assertEqual(entry.engine.state_calls, state_before)
        with patch(
            "coinpaper_wayland.session.time.time", return_value=2000.0
        ):
            session.set_time(1060.0 * 1000.0)
            session.poll()
            self.assertFalse(entry.engine.auto_time)
            self.assertEqual(entry.engine.time_ms, 1060.0 * 1000.0)
        session.close()

    def test_reconcile_screens_handles_dismiss_remove_replace_and_errors(
        self,
    ) -> None:
        feeds = FakeFeeds()
        session = DisplaySession(
            "/nonexistent/core",
            feeds=feeds,
            adapter_factory=lambda engine, screen, name: FakeAdapter(
                engine, screen, name
            ),
            time_ms=1720774800000,
        )
        left = fake_screen("LEFT", 1920, 1080)
        right = fake_screen("RIGHT", 1280, 720)
        left_entry = session.attach_screen(left)
        right_entry = session.attach_screen(right)
        session.select_scene("LEFT", "Zen")
        session.select_pair("LEFT", "ETH", "1H")
        session.select_scene("RIGHT", "Blueprint")
        session.select_pair("RIGHT", "SOL", "7D")

        right_entry.adapter.dismissed = True
        old_right_engine = right_entry.engine
        report = session.reconcile_screens([left, right])
        self.assertEqual([item["reason"] for item in report["detached"]], ["dismissed"])
        self.assertEqual(report["attached"], ["RIGHT"])
        self.assertTrue(old_right_engine.released)
        self.assertIsNot(session.entry("RIGHT").engine, old_right_engine)
        self.assertEqual(session.entry("RIGHT").engine.scene, "Blueprint")
        self.assertEqual(session.asset("RIGHT"), "SOL")
        self.assertEqual(session.period("RIGHT"), "7D")

        report = session.reconcile_screens([right])
        self.assertEqual([item["reason"] for item in report["detached"]], ["screen_removed"])
        self.assertEqual(session.active_names(), ["RIGHT"])
        self.assertEqual(session.asset("LEFT"), "ETH")
        self.assertEqual(session.period("LEFT"), "1H")

        left_new = fake_screen("LEFT", 1920, 1080)
        report = session.reconcile_screens([left_new, right])
        self.assertEqual(report["detached"], [])
        self.assertEqual(report["attached"], ["LEFT"])
        self.assertEqual(session.entry("LEFT").engine.scene, "Zen")
        self.assertEqual(session.asset("LEFT"), "ETH")
        self.assertEqual(session.period("LEFT"), "1H")

        class BrokenScreen:
            def name(self):
                raise RuntimeError("destroyed")

            def size(self):
                raise RuntimeError("destroyed")

        before = session.active_names()
        report = session.reconcile_screens([BrokenScreen(), left_new, right])
        self.assertEqual(session.active_names(), before)
        self.assertEqual(report["errors"], [])

        report = session.reconcile_screens([left_new, right])
        self.assertEqual(report["errors"], [])
        adapter = session.entry("LEFT").adapter
        engine = session.entry("LEFT").engine
        adapter.close_error = RuntimeError("adapter boom")
        detached = session.detach_screen("LEFT", "test")
        self.assertTrue(detached["engine_released"])
        self.assertTrue(engine.released)
        self.assertEqual(adapter.close_calls, 1)
        self.assertIn("adapter.close: adapter boom", detached["errors"][0])
        self.assertEqual(
            session.detach_screen("LEFT", "again")["detached"], False
        )
        self.assertEqual(adapter.close_calls, 1)
        session.close()

    def test_stopped_or_closed_session_never_reattaches_on_poll(self) -> None:
        left = fake_screen("LEFT", 1280, 720)
        new = fake_screen("NEW", 1280, 720)
        app = FakeApp([left])
        with patch(
            "coinpaper_wayland.session.QGuiApplication.instance",
            return_value=app,
        ):
            session = DisplaySession(
                "/nonexistent/core",
                fixture={"symbol": "BTC"},
                adapter_factory=lambda engine, screen, name: FakeAdapter(
                    engine, screen, name
                ),
                time_ms=1720774800000,
                track_screens=True,
            )
            self.assertEqual(session.active_names(), ["LEFT"])
            self.assertEqual(len(app.screenAdded.handlers), 1)
            self.assertEqual(len(app.screenRemoved.handlers), 1)

            session.stop_screen_tracking()
            self.assertFalse(session._track_screens)
            self.assertEqual(app.screenAdded.handlers, [])
            self.assertEqual(app.screenRemoved.handlers, [])
            app._screens.append(new)
            session.poll()
            self.assertEqual(session.active_names(), ["LEFT"])

            session.close()
            self.assertTrue(session._closed)
            self.assertEqual(session.active_names(), [])
            session.poll()
            self.assertEqual(session.active_names(), [])
            report = session.reconcile_screens()
            self.assertEqual(report["attached"], [])
            self.assertEqual(report["detached"], [])
            self.assertEqual(session.active_names(), [])
            with self.assertRaisesRegex(RuntimeError, "closed"):
                session.attach_screen(new)
            session.start_screen_tracking()
            self.assertFalse(session._track_screens)
            self.assertEqual(app.screenAdded.handlers, [])

    def test_city_and_defaults_per_monitor(self) -> None:
        feeds = FakeFeeds()
        session = DisplaySession(
            "/nonexistent/core",
            feeds=feeds,
            adapter_factory=lambda engine, screen, name: FakeAdapter(
                engine, screen, name
            ),
            time_ms=1720774800000,
        )
        moscow = {"name": "Moscow", "lat": 55.75, "lon": 37.62, "climate": "Dfb"}
        london = {"name": "London", "lat": 51.5, "lon": -0.12, "climate": "Cfb"}
        session.select_city("LEFT", london)
        session.set_defaults(
            scene="Zen",
            symbol="ETH",
            period="1H",
            city=moscow,
        )
        left = session.attach_screen(fake_screen("LEFT"))
        right = session.attach_screen(fake_screen("RIGHT"))
        self.assertEqual(left.engine.city["name"], "London")
        self.assertEqual(left.engine.scene, "Zen")
        self.assertEqual(feeds.subscriptions["LEFT"][:2], ("ETH", "1H"))
        self.assertEqual(feeds.subscriptions["RIGHT"][:2], ("ETH", "1H"))
        feeds.subscriptions["LEFT"][2](
            {"symbol": "ETH", "period": "1H", "price": 1}
        )
        self.assertEqual(left.engine._data[1:], ("ETH", "1H"))
        self.assertEqual(right.engine.city["name"], "Moscow")
        self.assertEqual(session.city("LEFT")["name"], "London")
        self.assertEqual(session.city("RIGHT")["name"], "Moscow")

        session.select_city("LEFT", moscow)
        self.assertEqual(left.engine.city["name"], "Moscow")
        session.configure_monitor(
            "LEFT",
            scene="Terminal",
            symbol="SOL",
            period="7D",
            city=london,
        )
        self.assertEqual(left.engine.scene, "Terminal")
        self.assertEqual(feeds.subscriptions["LEFT"][:2], ("SOL", "7D"))
        feeds.subscriptions["LEFT"][2](
            {"symbol": "SOL", "period": "7D", "price": 2}
        )
        self.assertEqual(left.engine._data[1:], ("SOL", "7D"))
        self.assertEqual(left.engine.city["name"], "London")
        self.assertEqual(right.engine.scene, "Zen")
        self.assertEqual(right.engine.city["name"], "Moscow")

        with self.assertRaises(ValueError):
            session.select_city(
                "LEFT", {"name": "Bad", "lat": float("nan"), "lon": 0}
            )
        report = session.detach_screen("LEFT", "test")
        self.assertTrue(report["detached"])
        reattached = session.attach_screen(fake_screen("LEFT"))
        self.assertEqual(reattached.engine.city["name"], "London")
        self.assertEqual(reattached.engine.scene, "Terminal")
        session.close()

    def test_settings_snapshot_restore_rolls_back_active_screen(self) -> None:
        feeds = FakeFeeds()
        session = DisplaySession(
            "/nonexistent/core",
            feeds=feeds,
            adapter_factory=lambda engine, screen, name: FakeAdapter(
                engine, screen, name
            ),
            time_ms=1720774800000,
        )
        moscow = {"name": "Moscow", "lat": 55.75, "lon": 37.62}
        london = {"name": "London", "lat": 51.5, "lon": -0.12}
        left = session.attach_screen(fake_screen("LEFT"))
        right = session.attach_screen(fake_screen("RIGHT"))
        session.configure_monitor(
            "LEFT",
            scene="Zen",
            symbol="ETH",
            period="1H",
            city=london,
        )
        session.configure_monitor(
            "RIGHT",
            scene="Blueprint",
            symbol="SOL",
            period="7D",
            city=moscow,
        )
        feeds.subscriptions["LEFT"][2](
            {"symbol": "ETH", "period": "1H", "price": 10}
        )
        feeds.subscriptions["RIGHT"][2](
            {"symbol": "SOL", "period": "7D", "price": 20}
        )
        snapshot = session.settings_snapshot()

        session.set_defaults(
            scene="Terminal", symbol="BTC", period="24H", city=moscow
        )
        session.configure_monitor(
            "LEFT",
            scene="Terminal",
            symbol="BTC",
            period="24H",
            city=moscow,
        )
        self.assertEqual(left.engine.scene, "Terminal")
        self.assertEqual(session.asset("LEFT"), "BTC")

        session.restore_settings_state(snapshot)
        self.assertEqual(session.selection("LEFT"), "Zen")
        self.assertEqual(session.asset("LEFT"), "ETH")
        self.assertEqual(session.period("LEFT"), "1H")
        self.assertEqual(session.city("LEFT")["name"], "London")
        self.assertEqual(left.engine.scene, "Zen")
        self.assertEqual(left.engine.city["name"], "London")
        self.assertEqual(left.engine._data[1:], ("ETH", "1H"))
        self.assertEqual(feeds.subscriptions["LEFT"][:2], ("ETH", "1H"))
        self.assertEqual(right.engine.scene, "Blueprint")
        self.assertEqual(right.engine.city["name"], "Moscow")
        self.assertEqual(session.selection("RIGHT"), "Blueprint")
        self.assertEqual(session.period("RIGHT"), "7D")
        session.close()

    def test_settings_restore_reports_partial_failure(self) -> None:
        session = self.make_session()
        left = session.attach_screen(fake_screen("LEFT"))
        snapshot = session.settings_snapshot()
        left.engine.set_city_error = RuntimeError("city restore failed")
        with self.assertRaises(SessionRestoreError) as raised:
            session.restore_settings_state(snapshot)
        self.assertTrue(
            any(
                "LEFT: set_city: city restore failed" in item
                for item in raised.exception.errors
            )
        )
        self.assertIn("city restore failed", str(raised.exception))
        session.close()

    def test_pause_resume_per_monitor_and_global(self) -> None:
        feeds = FakeFeeds()
        session = DisplaySession(
            "/nonexistent/core",
            feeds=feeds,
            adapter_factory=lambda engine, screen, name: FakeAdapter(
                engine, screen, name
            ),
            time_ms=1720774800000,
        )
        left = session.attach_screen(fake_screen("LEFT"))
        right = session.attach_screen(fake_screen("RIGHT"))
        session.pause("LEFT")
        self.assertTrue(left.engine.paused)
        self.assertFalse(right.engine.paused)
        self.assertTrue(session.is_paused("LEFT"))
        self.assertFalse(session.is_paused("RIGHT"))
        self.assertTrue(session.any_paused())

        session.pause_all()
        self.assertTrue(left.engine.paused)
        self.assertTrue(right.engine.paused)
        self.assertTrue(session.is_paused("NEW"))
        session.resume("RIGHT")
        self.assertFalse(right.engine.paused)
        self.assertTrue(left.engine.paused)
        session.resume_all()
        self.assertFalse(left.engine.paused)
        self.assertFalse(right.engine.paused)
        self.assertFalse(session.any_paused())

        session.pause("LEFT")
        session.detach_screen("LEFT", "test")
        reattached = session.attach_screen(fake_screen("LEFT"))
        self.assertTrue(reattached.engine.paused)
        self.assertFalse(right.engine.paused)
        session.close()


if __name__ == "__main__":
    unittest.main()
