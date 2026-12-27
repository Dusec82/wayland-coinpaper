"""Tests for persistent per-monitor settings and the settings window."""

from __future__ import annotations

import copy
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QSizePolicy

from coinpaper_wayland.core import CORE_COMMIT, CORE_TAG, export_core
from coinpaper_wayland.adapters.offscreen import OffscreenAdapter
from coinpaper_wayland.application import WallpaperRuntime
from coinpaper_wayland.autostart import (
    CONF_BEGIN,
    AutostartManager,
)
from coinpaper_wayland.settings import (
    MonitorSettings,
    Settings,
    SettingsController,
    SettingsError,
    SettingsRollbackError,
    SettingsStore,
    default_settings_path,
    resolve_ui_language,
)
from coinpaper_wayland.settings_window import SettingsWindow, TEXT
from coinpaper_wayland.tray import SystemTray

PROJECT_ROOT = Path(__file__).resolve().parents[1]
CORE_REPO = PROJECT_ROOT.parent / "coinpaper-core"


class RecordingSession:
    def __init__(self, active: list[str]) -> None:
        self.active = list(active)
        self.defaults = None
        self.configured: dict[str, tuple] = {}
        self.restore_error: Exception | None = None

    def active_names(self) -> list[str]:
        return list(self.active)

    def set_defaults(self, **values) -> None:
        self.defaults = values

    def configure_monitor(self, name: str, **values) -> None:
        self.configured[name] = values

    def settings_snapshot(self):
        return copy.deepcopy(
            {
                "active": self.active,
                "defaults": self.defaults,
                "configured": self.configured,
            }
        )

    def restore_settings_state(self, state) -> None:
        if self.restore_error is not None:
            raise self.restore_error
        self.active = list(state["active"])
        self.defaults = state["defaults"]
        self.configured = state["configured"]


class SettingsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        if not CORE_REPO.is_dir():
            raise unittest.SkipTest("Coinpaper Core repository is unavailable")
        cls._temporary = tempfile.TemporaryDirectory(prefix="coinpaper-settings-")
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

    def store(self, name: str) -> SettingsStore:
        return SettingsStore(
            self.core_dir,
            path=self.root / name / "settings.json",
            env={
                "XDG_CONFIG_HOME": str(self.root / "xdg-config"),
                "HOME": str(self.root / "home"),
                "PATH": os.environ.get("PATH", ""),
            },
        )

    def test_config_path_defaults_and_roundtrip(self) -> None:
        self.assertEqual(
            default_settings_path(
                {"XDG_CONFIG_HOME": "/tmp/xdg", "HOME": "/home/user"}
            ),
            Path("/tmp/xdg/coinpaper-wayland/settings.json"),
        )
        self.assertEqual(
            default_settings_path({"HOME": "/home/user"}),
            Path("/home/user/.config/coinpaper-wayland/settings.json"),
        )
        self.assertEqual(
            default_settings_path(
                {"XDG_CONFIG_HOME": "relative", "HOME": "/home/user"}
            ),
            Path("/home/user/.config/coinpaper-wayland/settings.json"),
        )
        self.assertEqual(resolve_ui_language("ru", {}), "ru")
        self.assertEqual(
            resolve_ui_language("auto", {"LANG": "ru_RU.UTF-8"}), "ru"
        )
        self.assertEqual(
            resolve_ui_language("auto", {"LANG": "en_US.UTF-8"}), "en"
        )

        store = self.store("roundtrip")
        defaults = store.load()
        self.assertEqual(defaults.defaults, MonitorSettings())
        self.assertEqual(defaults.monitors, {})
        self.assertEqual(defaults.language, "auto")
        requested = Settings(
            defaults=MonitorSettings("Landscape", "ETH", "7D", "  москва  "),
            monitors={
                "HDMI-A-1": MonitorSettings("Zen", "SOL", "1H", "london"),
                "eDP-1": MonitorSettings(),
            },
            language="ru",
            autostart=True,
        )
        saved = store.save(requested)
        self.assertEqual(saved.defaults.city, "Moscow")
        self.assertEqual(saved.monitors["HDMI-A-1"].city, "London")
        self.assertEqual(store.load(), saved)
        self.assertTrue(saved.autostart)
        raw = store.path.read_text(encoding="utf-8")
        self.assertTrue(raw.endswith("\n"))
        self.assertEqual(json.loads(raw)["version"], 1)
        self.assertTrue(json.loads(raw)["autostart"])
        self.assertEqual(store.path.stat().st_mode & 0o777, 0o600)

    def test_rejects_invalid_settings_and_preserves_file(self) -> None:
        store = self.store("invalid")
        valid = Settings(
            defaults=MonitorSettings("Aurora", "BTC", "24H", "Moscow")
        )
        store.save(valid)
        original = store.path.read_bytes()
        bad_cases = [
            Settings(defaults=MonitorSettings(scene="Bogus")),
            Settings(defaults=MonitorSettings(symbol="DOGE")),
            Settings(defaults=MonitorSettings(period="1M")),
            Settings(defaults=MonitorSettings(city="No Such City")),
            Settings(language="de"),
            Settings(autostart="yes"),
            Settings(monitors={"bad\nname": MonitorSettings()}),
        ]
        for bad in bad_cases:
            with self.subTest(bad=bad):
                with self.assertRaises(SettingsError):
                    store.save(bad)
                self.assertEqual(store.path.read_bytes(), original)

        store.path.write_text("{broken", encoding="utf-8")
        with self.assertRaises(SettingsError):
            store.load()
        store.path.write_text(
            json.dumps({"defaults": {"scene": "Aurora"}, "unknown": 1}),
            encoding="utf-8",
        )
        with self.assertRaises(SettingsError):
            store.load()

    def test_controller_applies_defaults_and_per_monitor_settings(self) -> None:
        store = self.store("controller")
        session = RecordingSession(["eDP-1"])
        controller = SettingsController(store, session)
        requested = Settings(
            defaults=MonitorSettings("Aurora", "BTC", "24H", "Moscow"),
            monitors={
                "HDMI-A-1": MonitorSettings(
                    "Landscape", "ETH", "7D", "  москва  "
                )
            },
            language="en",
        )
        saved = controller.save(requested)
        self.assertEqual(saved.monitors["HDMI-A-1"].city, "Moscow")
        self.assertEqual(store.load(), saved)
        self.assertEqual(session.defaults["scene"], "Aurora")
        self.assertEqual(session.defaults["city"]["name"], "Moscow")
        self.assertEqual(
            set(session.configured), {"HDMI-A-1", "eDP-1"}
        )
        self.assertEqual(
            session.configured["HDMI-A-1"]["scene"], "Landscape"
        )
        self.assertEqual(
            session.configured["HDMI-A-1"]["city"]["name"], "Moscow"
        )
        self.assertEqual(
            session.configured["eDP-1"]["scene"], "Aurora"
        )
        self.assertEqual(controller.active_monitors(), ["eDP-1"])

    def test_settings_window_saves_per_monitor_and_reports_errors(self) -> None:
        store = self.store("window")
        session = RecordingSession(["eDP-1"])
        controller = SettingsController(store, session)
        window = SettingsWindow(store, controller=controller)
        try:
            self.assertEqual(window.scene_combo.currentText(), "Aurora")
            self.assertFalse(window.city_edit.isEnabled())
            window.select_monitor("HDMI-A-1")
            window.scene_combo.setCurrentText("Landscape")
            self.assertTrue(window.city_edit.isEnabled())
            window.symbol_combo.setCurrentText("ETH")
            window.period_combo.setCurrentText("7D")
            window.city_edit.setText("  moscow  ")
            window.language_combo.setCurrentIndex(
                window.language_combo.findData("ru")
            )
            self.assertEqual(window.save_button.text(), "Сохранить")
            self.assertTrue(window.save_settings())
            loaded = store.load()
            self.assertEqual(
                loaded.monitors["HDMI-A-1"],
                MonitorSettings("Landscape", "ETH", "7D", "Moscow"),
            )
            self.assertEqual(loaded.defaults, MonitorSettings())
            self.assertEqual(loaded.language, "ru")
            self.assertEqual(
                session.configured["HDMI-A-1"]["symbol"], "ETH"
            )
            self.assertEqual(
                session.configured["HDMI-A-1"]["city"]["name"], "Moscow"
            )
            self.assertIn("HDMI-A-1", session.configured)

            before = store.path.read_bytes()
            window.city_edit.setText("No Such City")
            self.assertFalse(window.save_settings())
            self.assertIn("Ошибка", window.status_label.text())
            self.assertEqual(store.path.read_bytes(), before)
        finally:
            window.close()
            self.app.processEvents()

    def test_settings_window_action_button_tracks_unsaved_changes(self) -> None:
        store = self.store("window-action-label")
        store.save(
            Settings(
                defaults=MonitorSettings(),
                monitors={"eDP-1": MonitorSettings()},
                language="ru",
            )
        )
        session = RecordingSession(["eDP-1"])
        controller = SettingsController(store, session)
        window = SettingsWindow(store, controller=controller)
        try:
            self.assertEqual(window.cancel_button.objectName(), "cancelButton")
            self.assertEqual(window.cancel_button.text(), "Закрыть")
            window.scene_combo.setCurrentText("Zen")
            self.assertEqual(window.cancel_button.text(), "Отмена")
            window.scene_combo.setCurrentText("Aurora")
            self.assertEqual(window.cancel_button.text(), "Закрыть")

            window.select_monitor("eDP-1")
            self.assertEqual(window.cancel_button.text(), "Закрыть")
            window.scene_combo.setCurrentText("Zen")
            self.assertEqual(window.cancel_button.text(), "Отмена")
            window.select_monitor(None)
            self.assertEqual(window.cancel_button.text(), "Отмена")
            self.assertTrue(window.save_settings())
            self.assertEqual(window.cancel_button.text(), "Закрыть")
            self.assertEqual(
                store.load().monitors["eDP-1"].scene, "Zen"
            )

            window.city_edit.setText("No Such City")
            self.assertEqual(window.cancel_button.text(), "Отмена")
            window.city_edit.setText("moscow")
            self.assertEqual(window.cancel_button.text(), "Отмена")
            window.city_edit.setText("Moscow")
            self.assertEqual(window.cancel_button.text(), "Закрыть")

            window.language_combo.setCurrentIndex(
                window.language_combo.findData("en")
            )
            self.assertEqual(window.cancel_button.text(), "Cancel")
            self.assertTrue(window.save_settings())
            self.assertEqual(window.cancel_button.text(), "Close")
            self.assertEqual(store.load().language, "en")

            window.autostart_check.setChecked(
                not window.autostart_check.isChecked()
            )
            self.assertEqual(window.cancel_button.text(), "Cancel")
            window.autostart_check.setChecked(
                not window.autostart_check.isChecked()
            )
            self.assertEqual(window.cancel_button.text(), "Close")
        finally:
            window.close()
            self.app.processEvents()

    def test_settings_window_action_button_failed_save_and_pause(
        self,
    ) -> None:
        class PauseRuntime:
            default_paused = False

            def __init__(self) -> None:
                self.paused: set[str] = set()

            def is_paused(self, name: str) -> bool:
                return self.default_paused or name in self.paused

            def set_paused(self, name: str, paused: bool) -> None:
                if paused:
                    self.paused.add(name)
                else:
                    self.paused.discard(name)

            def pause_all(self) -> None:
                self.default_paused = True

            def resume_all(self) -> None:
                self.default_paused = False

            def add_state_listener(self, callback) -> None:
                pass

            def remove_state_listener(self, callback) -> None:
                pass

        store = self.store("window-action-failed")
        store.save(Settings(language="ru"))
        session = RecordingSession(["eDP-1"])
        controller = SettingsController(store, session)
        runtime = PauseRuntime()
        window = SettingsWindow(
            store, controller=controller, runtime=runtime
        )
        try:
            self.assertEqual(window.cancel_button.text(), "Закрыть")
            window.pause_all_check.setChecked(True)
            self.assertTrue(runtime.default_paused)
            self.assertEqual(window.cancel_button.text(), "Закрыть")
            window.pause_all_check.setChecked(False)
            self.assertFalse(runtime.default_paused)
            self.assertEqual(window.cancel_button.text(), "Закрыть")

            window.scene_combo.setCurrentText("Zen")
            self.assertEqual(window.cancel_button.text(), "Отмена")
            before = store.path.read_bytes()
            with patch.object(
                controller, "save", side_effect=OSError("disk full")
            ):
                self.assertFalse(window.save_settings())
            self.assertIn("disk full", window.status_label.text())
            self.assertEqual(store.path.read_bytes(), before)
            self.assertEqual(window.cancel_button.text(), "Отмена")
            window.scene_combo.setCurrentText("Aurora")
            self.assertEqual(window.cancel_button.text(), "Закрыть")
        finally:
            window.close()
            self.app.processEvents()

    def test_settings_window_viewing_inherited_monitor_creates_no_override(
        self,
    ) -> None:
        store = self.store("window-monitor-view")
        store.save(Settings(language="ru"))
        session = RecordingSession(["eDP-1"])
        controller = SettingsController(store, session)
        window = SettingsWindow(store, controller=controller)
        try:
            self.assertEqual(window.cancel_button.text(), "Закрыть")
            edp_index = window.monitor_combo.findData("eDP-1")
            self.assertGreaterEqual(edp_index, 0)
            window.monitor_combo.setCurrentIndex(edp_index)
            self.assertEqual(window.cancel_button.text(), "Закрыть")
            window.monitor_combo.setCurrentIndex(0)
            self.assertEqual(window.cancel_button.text(), "Закрыть")

            window.select_monitor("HDMI-A-1")
            self.assertEqual(window.cancel_button.text(), "Закрыть")
            window.select_monitor(None)
            self.assertEqual(window.cancel_button.text(), "Закрыть")
            self.assertTrue(window.save_settings())
            self.assertEqual(store.load().monitors, {})
            self.assertEqual(window.cancel_button.text(), "Закрыть")
        finally:
            window.close()
            self.app.processEvents()

    def test_settings_window_inherited_monitor_change_and_revert(
        self,
    ) -> None:
        store = self.store("window-monitor-revert")
        store.save(Settings(defaults=MonitorSettings(), language="ru"))
        session = RecordingSession(["eDP-1"])
        controller = SettingsController(store, session)
        window = SettingsWindow(store, controller=controller)
        try:
            window.select_monitor("eDP-1")
            self.assertEqual(window.cancel_button.text(), "Закрыть")
            window.scene_combo.setCurrentText("Zen")
            self.assertEqual(window.cancel_button.text(), "Отмена")
            window.select_monitor(None)
            self.assertEqual(window.cancel_button.text(), "Отмена")
            window.select_monitor("eDP-1")
            self.assertEqual(window.scene_combo.currentText(), "Zen")
            self.assertEqual(window.cancel_button.text(), "Отмена")

            window.scene_combo.setCurrentText("Aurora")
            self.assertEqual(window.cancel_button.text(), "Закрыть")
            window.select_monitor(None)
            self.assertEqual(window.cancel_button.text(), "Закрыть")
            self.assertTrue(window.save_settings())
            self.assertEqual(store.load().monitors, {})
            self.assertEqual(window.cancel_button.text(), "Закрыть")
        finally:
            window.close()
            self.app.processEvents()

    def test_settings_window_existing_override_is_preserved(self) -> None:
        store = self.store("window-explicit-override")
        store.save(
            Settings(
                defaults=MonitorSettings(),
                monitors={
                    "eDP-1": MonitorSettings(scene="Zen"),
                },
                language="ru",
            )
        )
        session = RecordingSession(["eDP-1"])
        controller = SettingsController(store, session)
        window = SettingsWindow(store, controller=controller)
        try:
            window.select_monitor("eDP-1")
            self.assertEqual(window.scene_combo.currentText(), "Zen")
            self.assertEqual(window.cancel_button.text(), "Закрыть")
            window.select_monitor(None)
            self.assertEqual(window.cancel_button.text(), "Закрыть")
            self.assertTrue(window.save_settings())
            saved = store.load()
            self.assertIn("eDP-1", saved.monitors)
            self.assertEqual(saved.monitors["eDP-1"].scene, "Zen")

            window.select_monitor("eDP-1")
            window.scene_combo.setCurrentText("Aurora")
            self.assertEqual(window.cancel_button.text(), "Отмена")
            window.select_monitor(None)
            self.assertEqual(window.cancel_button.text(), "Отмена")
            self.assertTrue(window.save_settings())
            saved = store.load()
            self.assertIn("eDP-1", saved.monitors)
            self.assertEqual(saved.monitors["eDP-1"].scene, "Aurora")
            self.assertEqual(window.cancel_button.text(), "Закрыть")

            window.select_monitor("eDP-1")
            self.assertEqual(window.cancel_button.text(), "Закрыть")
            window.select_monitor(None)
            self.assertEqual(window.cancel_button.text(), "Закрыть")
            self.assertTrue(window.save_settings())
            self.assertIn("eDP-1", store.load().monitors)
        finally:
            window.close()
            self.app.processEvents()

    def test_settings_window_compact_floating_and_paused_notice(
        self,
    ) -> None:
        class PausedRuntime:
            default_paused = False

            def __init__(self) -> None:
                self.paused = {"HDMI-A-1"}

            def is_paused(self, name: str) -> bool:
                return self.default_paused or name in self.paused

            def add_state_listener(self, callback) -> None:
                pass

            def remove_state_listener(self, callback) -> None:
                pass

        store = self.store("window-compact")
        session = RecordingSession(["eDP-1", "HDMI-A-1"])
        controller = SettingsController(store, session)
        runtime = PausedRuntime()
        window = SettingsWindow(
            store, controller=controller, runtime=runtime
        )
        try:
            self.assertTrue(
                window.windowFlags() & Qt.WindowType.Dialog
            )
            self.assertTrue(
                window.windowFlags()
                & Qt.WindowType.WindowTitleHint
            )
            self.assertFalse(
                window.windowFlags()
                & Qt.WindowType.WindowMinMaxButtonsHint
            )
            self.assertEqual(
                window.sizePolicy().horizontalPolicy(),
                QSizePolicy.Policy.Fixed,
            )
            self.assertEqual(
                window.sizePolicy().verticalPolicy(),
                QSizePolicy.Policy.Fixed,
            )
            self.assertEqual(
                window.minimumSize(), window.maximumSize()
            )
            self.assertTrue(window.status_label.isHidden())
            self.assertEqual(window.status_label.text(), "")
            margins = window.layout().contentsMargins()
            self.assertLessEqual(margins.left(), 8)
            self.assertLessEqual(margins.top(), 8)
            window.show()
            self.app.processEvents()
            self.assertLessEqual(window.width(), 360)
            self.assertLessEqual(window.height(), 340)
            self.assertEqual(
                window.minimumSize(), window.maximumSize()
            )

            window.select_monitor("HDMI-A-1")
            window.scene_combo.setCurrentText("Landscape")
            window.language_combo.setCurrentIndex(
                window.language_combo.findData("en")
            )
            self.assertTrue(window.save_settings())
            self.app.processEvents()
            self.assertEqual(
                window.status_label.text(),
                TEXT["en"]["saved_paused"],
            )
            self.assertIn("paused", window.status_label.text())
            self.assertIn("resume", window.status_label.text())
            self.assertFalse(window.status_label.isHidden())
            self.assertEqual(
                window.minimumSize(), window.maximumSize()
            )

            window.language_combo.setCurrentIndex(
                window.language_combo.findData("ru")
            )
            self.app.processEvents()
            self.assertEqual(
                window.status_label.text(),
                TEXT["ru"]["saved_paused"],
            )
            self.assertIn("приостановлен", window.status_label.text())
            self.assertIn("возобновления", window.status_label.text())
            self.assertEqual(window.save_button.text(), "Сохранить")
            self.assertTrue(window.save_settings())
            self.assertEqual(
                window.status_label.text(), TEXT["ru"]["saved"]
            )

            runtime.paused.clear()
            window.select_monitor("eDP-1")
            window.scene_combo.setCurrentText("Zen")
            self.assertTrue(window.save_settings())
            self.assertEqual(
                window.status_label.text(), TEXT["ru"]["saved"]
            )

            runtime.default_paused = True
            window.select_monitor("eDP-1")
            window.scene_combo.setCurrentText("Terminal")
            self.assertTrue(window.save_settings())
            self.assertEqual(
                window.status_label.text(),
                TEXT["ru"]["saved_paused"],
            )
        finally:
            window.close()
            self.app.processEvents()

    def test_settings_window_paused_notice_only_for_changed_monitors(
        self,
    ) -> None:
        class PausedRuntime:
            default_paused = False

            def __init__(self) -> None:
                self.paused = {"HDMI-A-1"}

            def is_paused(self, name: str) -> bool:
                return self.default_paused or name in self.paused

            def add_state_listener(self, callback) -> None:
                pass

            def remove_state_listener(self, callback) -> None:
                pass

        store = self.store("window-paused-regression")
        store.save(
            Settings(
                defaults=MonitorSettings(),
                monitors={
                    "eDP-1": MonitorSettings(
                        "Aurora", "BTC", "24H", "Moscow"
                    ),
                    "HDMI-A-1": MonitorSettings(
                        "Zen", "SOL", "1H", "London"
                    ),
                },
                language="en",
            )
        )
        session = RecordingSession(["eDP-1", "HDMI-A-1"])
        controller = SettingsController(store, session)
        runtime = PausedRuntime()
        window = SettingsWindow(
            store, controller=controller, runtime=runtime
        )
        try:
            window.select_monitor("eDP-1")
            window.scene_combo.setCurrentText("Zen")
            self.assertTrue(window.save_settings())
            self.assertEqual(
                window.status_label.text(), TEXT["en"]["saved"]
            )
            saved = store.load()
            self.assertEqual(saved.monitors["eDP-1"].scene, "Zen")
            self.assertEqual(saved.monitors["HDMI-A-1"].scene, "Zen")

            window.select_monitor("HDMI-A-1")
            window.scene_combo.setCurrentText("Landscape")
            self.assertTrue(window.save_settings())
            self.assertEqual(
                window.status_label.text(),
                TEXT["en"]["saved_paused"],
            )

            window.select_monitor("eDP-1")
            window.scene_combo.setCurrentText("Terminal")
            window.select_monitor("HDMI-A-1")
            window.scene_combo.setCurrentText("Blueprint")
            self.assertTrue(window.save_settings())
            self.assertEqual(
                window.status_label.text(),
                TEXT["en"]["saved_paused"],
            )
            saved = store.load()
            self.assertEqual(saved.monitors["eDP-1"].scene, "Terminal")
            self.assertEqual(
                saved.monitors["HDMI-A-1"].scene, "Blueprint"
            )

            window.select_monitor("eDP-1")
            window.scene_combo.setCurrentText("Aurora")
            self.assertTrue(window.save_settings())
            self.assertEqual(
                window.status_label.text(), TEXT["en"]["saved"]
            )
            saved = store.load()
            self.assertEqual(saved.monitors["eDP-1"].scene, "Aurora")
            self.assertEqual(
                saved.monitors["HDMI-A-1"].scene, "Blueprint"
            )

            window.language_combo.setCurrentIndex(
                window.language_combo.findData("ru")
            )
            self.assertTrue(window.save_settings())
            self.assertEqual(
                window.status_label.text(), TEXT["ru"]["saved"]
            )
        finally:
            window.close()
            self.app.processEvents()

    def test_controller_save_rolls_back_session_and_file(self) -> None:
        store = self.store("rollback")
        session = RecordingSession(["eDP-1"])
        controller = SettingsController(store, session)
        initial = Settings(
            defaults=MonitorSettings("Aurora", "BTC", "24H", "Moscow"),
            monitors={
                "HDMI-A-1": MonitorSettings("Zen", "SOL", "1H", "London")
            },
        )
        controller.save(initial)
        before_bytes = store.path.read_bytes()
        before_defaults = copy.deepcopy(session.defaults)
        before_configured = copy.deepcopy(session.configured)
        original = session.configure_monitor
        calls: list[str] = []

        def flaky(name: str, **values) -> None:
            calls.append(name)
            if len(calls) == 2:
                raise RuntimeError("second monitor failed")
            original(name, **values)

        session.configure_monitor = flaky
        changed = Settings(
            defaults=MonitorSettings("Terminal", "ETH", "7D", "Moscow"),
            monitors={
                "HDMI-A-1": MonitorSettings(
                    "Blueprint", "ETH", "7D", "London"
                ),
                "eDP-1": MonitorSettings(
                    "Terminal", "ETH", "7D", "Moscow"
                ),
            },
        )
        with self.assertRaisesRegex(RuntimeError, "second monitor failed"):
            controller.save(changed)
        self.assertEqual(calls, ["HDMI-A-1", "eDP-1"])
        self.assertEqual(store.path.read_bytes(), before_bytes)
        self.assertEqual(session.defaults, before_defaults)
        self.assertEqual(session.configured, before_configured)

        session.configure_monitor = original
        with patch.object(
            store, "save", side_effect=OSError("disk full")
        ):
            with self.assertRaisesRegex(OSError, "disk full"):
                controller.save(changed)
        self.assertEqual(store.path.read_bytes(), before_bytes)
        self.assertEqual(session.defaults, before_defaults)
        self.assertEqual(session.configured, before_configured)

    def test_controller_and_window_report_apply_and_rollback_errors(self) -> None:
        store = self.store("rollback-error")
        session = RecordingSession(["eDP-1"])
        controller = SettingsController(store, session)
        initial = Settings(
            defaults=MonitorSettings("Aurora", "BTC", "24H", "Moscow"),
            monitors={
                "HDMI-A-1": MonitorSettings("Zen", "SOL", "1H", "London")
            },
        )
        controller.save(initial)
        before = store.path.read_bytes()
        original = session.configure_monitor
        calls: list[str] = []

        def flaky(name: str, **values) -> None:
            calls.append(name)
            if len(calls) == 2:
                raise RuntimeError("second monitor failed")
            original(name, **values)

        session.configure_monitor = flaky
        session.restore_error = RuntimeError("rollback exploded")
        changed = Settings(
            defaults=MonitorSettings("Terminal", "ETH", "7D", "Moscow"),
            monitors={
                "HDMI-A-1": MonitorSettings(
                    "Blueprint", "ETH", "7D", "London"
                ),
                "eDP-1": MonitorSettings(
                    "Terminal", "ETH", "7D", "Moscow"
                ),
            },
        )
        with self.assertRaises(SettingsRollbackError) as raised:
            controller.save(changed)
        error = raised.exception
        self.assertIsInstance(error.apply_error, RuntimeError)
        self.assertIn("second monitor failed", str(error))
        self.assertIn("rollback exploded", str(error))
        self.assertEqual(error.rollback_errors, ["rollback exploded"])
        self.assertEqual(
            controller.last_rollback_errors, ["rollback exploded"]
        )
        self.assertEqual(store.path.read_bytes(), before)

        class FailingController:
            def active_monitors(self) -> list[str]:
                return []

            def save(self, settings: Settings) -> Settings:
                raise SettingsRollbackError(
                    RuntimeError("apply failed"), ["rollback exploded"]
                )

        window = SettingsWindow(store, controller=FailingController())
        try:
            self.assertFalse(window.save_settings())
            self.assertIn("apply failed", window.status_label.text())
            self.assertIn("rollback exploded", window.status_label.text())
        finally:
            window.close()
            self.app.processEvents()

    def test_runtime_live_settings_pause_and_window_close(self) -> None:
        store = self.store("runtime")
        screen_name = self.app.screens()[0].name() or "screen"
        store.save(
            Settings(
                defaults=MonitorSettings(
                    "Aurora", "BTC", "24H", "Moscow"
                ),
                monitors={
                    screen_name: MonitorSettings(
                        "Zen", "ETH", "7D", "London"
                    )
                },
            )
        )
        runtime = WallpaperRuntime(
            self.core_dir,
            adapter_factory=lambda engine, screen, name: OffscreenAdapter(
                engine
            ),
            settings_path=store.path,
            cache_dir=self.root / "runtime-cache",
            offline=True,
            app=self.app,
            enable_tray=False,
            env=store.env,
        )
        try:
            self.app.processEvents()
            self.assertEqual(runtime.session.active_names(), [screen_name])
            self.assertEqual(
                runtime.session.selection(screen_name), "Zen"
            )
            self.assertEqual(runtime.session.asset(screen_name), "ETH")
            self.assertEqual(runtime.session.period(screen_name), "7D")
            self.assertEqual(
                runtime.session.city(screen_name)["name"], "London"
            )
            self.assertIn(screen_name, runtime.status()["screens"])
            self.assertEqual(
                runtime.status()["screens"][screen_name]["scene"], "Zen"
            )

            self.assertTrue(
                runtime.handle_command(f"pause {screen_name}").startswith(
                    "OK"
                )
            )
            self.assertTrue(runtime.session.is_paused(screen_name))
            self.assertTrue(
                runtime.session.engine(screen_name)
                .state()
                .get("paused")
            )
            self.assertTrue(
                runtime.handle_command(f"resume {screen_name}").startswith(
                    "OK"
                )
            )
            self.assertFalse(runtime.session.is_paused(screen_name))

            self.assertTrue(
                runtime.handle_command("settings").startswith("OK")
            )
            self.app.processEvents()
            window = runtime.settings_window
            self.assertIsNotNone(window)
            self.assertTrue(runtime.settings_window_visible())
            self.assertEqual(
                runtime.handle_command("settings"), "OK settings"
            )
            self.assertIs(runtime.settings_window, window)
            window.select_monitor(screen_name)
            window.scene_combo.setCurrentText("Terminal")
            window.symbol_combo.setCurrentText("SOL")
            window.period_combo.setCurrentText("1H")
            window.city_edit.setText("london")
            self.assertTrue(window.save_settings())
            self.app.processEvents()
            saved = store.load()
            self.assertEqual(
                saved.monitors[screen_name],
                MonitorSettings("Terminal", "SOL", "1H", "London"),
            )
            self.assertEqual(
                runtime.session.selection(screen_name), "Terminal"
            )
            self.assertEqual(runtime.session.asset(screen_name), "SOL")
            self.assertEqual(runtime.session.period(screen_name), "1H")

            window.pause_check.setChecked(True)
            self.app.processEvents()
            self.assertTrue(runtime.session.is_paused(screen_name))
            window.pause_all_check.setChecked(True)
            self.app.processEvents()
            self.assertTrue(runtime.default_paused)
            window.pause_all_check.setChecked(False)
            self.app.processEvents()
            self.assertFalse(runtime.default_paused)

            engine = runtime.session.engine(screen_name)
            window.close()
            self.app.processEvents()
            self.assertFalse(runtime.settings_window_visible())
            self.assertEqual(runtime._state_listeners, [])
            self.assertEqual(
                runtime.session.active_names(), [screen_name]
            )
            self.assertFalse(engine.released)
            reopened = runtime.open_settings()
            self.assertIsNotNone(reopened)
            self.app.processEvents()
            self.assertTrue(runtime.settings_window_visible())
            runtime.close_settings_window()
            self.app.processEvents()
            self.assertEqual(
                runtime.session.active_names(), [screen_name]
            )
            self.assertFalse(engine.released)
        finally:
            runtime.close()
            self.app.processEvents()

    def test_runtime_language_updates_clock_hint(self) -> None:
        store = self.store("runtime-language")
        screen_name = self.app.screens()[0].name() or "screen"
        store.save(Settings(language="ru"))
        runtime = WallpaperRuntime(
            self.core_dir,
            adapter_factory=lambda engine, screen, name: OffscreenAdapter(
                engine
            ),
            settings_path=store.path,
            cache_dir=self.root / "runtime-language-cache",
            offline=True,
            app=self.app,
            enable_tray=False,
            env=store.env,
        )
        try:
            engine = runtime.session.engine(screen_name)
            self.assertIsNotNone(engine)
            self.assertEqual(
                engine.state()["clock_hint"],
                "ПРОВЕРЬТЕ ДАТУ И ВРЕМЯ НА КОМПЬЮТЕРЕ",
            )
            self.assertEqual(
                engine._host.property("loadingText"),
                "ЗАГРУЗКА КОТИРОВОК...",
            )
            self.assertEqual(
                engine._host.property("noQuotesText"),
                "НЕТ КОТИРОВОК",
            )
            runtime._settings_saved(Settings(language="en"))
            self.assertEqual(
                engine.state()["clock_hint"],
                "CHECK THE SYSTEM DATE AND TIME",
            )
            self.assertEqual(
                engine._host.property("loadingText"),
                "LOADING QUOTES...",
            )
            self.assertEqual(
                engine._host.property("noQuotesText"),
                "NO QUOTES AVAILABLE",
            )
        finally:
            runtime.close()
            self.app.processEvents()

    def test_open_window_pause_sync_from_tray_and_ipc_preserves_edits(
        self,
    ) -> None:
        store = self.store("pause-sync")
        screen_name = self.app.screens()[0].name() or "screen"
        store.save(
            Settings(
                defaults=MonitorSettings(
                    "Aurora", "BTC", "24H", "Moscow"
                ),
                monitors={
                    screen_name: MonitorSettings(
                        "Zen", "ETH", "7D", "London"
                    )
                },
            )
        )
        runtime = WallpaperRuntime(
            self.core_dir,
            adapter_factory=lambda engine, screen, name: OffscreenAdapter(
                engine
            ),
            settings_path=store.path,
            cache_dir=self.root / "pause-sync-cache",
            offline=True,
            app=self.app,
            enable_tray=False,
            env=store.env,
        )
        window = None
        try:
            runtime.tray = SystemTray(
                runtime, available=True, auto_show=False
            )
            window = runtime.open_settings()
            self.app.processEvents()
            window.select_monitor(screen_name)
            window.scene_combo.setCurrentText("Terminal")
            window.symbol_combo.setCurrentText("SOL")
            window.period_combo.setCurrentText("1H")
            window.city_edit.setText("london")

            def fields() -> tuple[str, str, str, str]:
                return (
                    window.scene_combo.currentText(),
                    window.symbol_combo.currentText(),
                    window.period_combo.currentText(),
                    window.city_edit.text(),
                )

            unsaved = fields()

            def action(menu, name: str):
                for item in menu.actions():
                    if item.objectName() == name:
                        return item
                return None

            pause_action = action(
                runtime.tray.menu, "trayTogglePause"
            )
            self.assertIsNotNone(pause_action)
            pause_action.trigger()
            self.app.processEvents()
            self.assertTrue(runtime.session.default_paused)
            self.assertTrue(window.pause_all_check.isChecked())
            self.assertTrue(window.pause_check.isChecked())
            self.assertEqual(fields(), unsaved)

            monitors_action = action(
                runtime.tray.menu, "trayMonitors"
            )
            monitor_action = action(
                monitors_action.menu(), f"trayMonitor-{screen_name}"
            )
            monitor_action.trigger()
            self.app.processEvents()
            self.assertTrue(runtime.session.default_paused)
            self.assertFalse(runtime.session.is_paused(screen_name))
            self.assertTrue(window.pause_all_check.isChecked())
            self.assertFalse(window.pause_check.isChecked())
            self.assertEqual(fields(), unsaved)

            self.assertTrue(
                runtime.handle_command(f"pause {screen_name}").startswith(
                    "OK"
                )
            )
            self.app.processEvents()
            self.assertTrue(runtime.session.default_paused)
            self.assertTrue(window.pause_all_check.isChecked())
            self.assertTrue(window.pause_check.isChecked())
            self.assertEqual(fields(), unsaved)

            self.assertTrue(
                runtime.handle_command("resume").startswith("OK")
            )
            self.app.processEvents()
            self.assertFalse(runtime.session.default_paused)
            self.assertFalse(window.pause_all_check.isChecked())
            self.assertFalse(window.pause_check.isChecked())
            self.assertEqual(fields(), unsaved)

            self.assertTrue(
                runtime.handle_command("pause").startswith("OK")
            )
            self.app.processEvents()
            self.assertTrue(runtime.session.default_paused)
            self.assertTrue(window.pause_all_check.isChecked())
            self.assertTrue(window.pause_check.isChecked())
            self.assertEqual(fields(), unsaved)

            self.assertTrue(
                runtime.handle_command(
                    f"resume {screen_name}"
                ).startswith("OK")
            )
            self.app.processEvents()
            self.assertTrue(runtime.session.default_paused)
            self.assertTrue(window.pause_all_check.isChecked())
            self.assertFalse(window.pause_check.isChecked())
            self.assertEqual(fields(), unsaved)

            self.assertTrue(
                runtime.handle_command(f"pause {screen_name}").startswith(
                    "OK"
                )
            )
            self.app.processEvents()
            self.assertTrue(runtime.session.default_paused)
            self.assertTrue(window.pause_all_check.isChecked())
            self.assertTrue(window.pause_check.isChecked())
            self.assertEqual(fields(), unsaved)

            self.assertTrue(
                runtime.handle_command("resume").startswith("OK")
            )
            self.app.processEvents()
            self.assertFalse(window.pause_all_check.isChecked())
            self.assertFalse(window.pause_check.isChecked())
            self.assertEqual(fields(), unsaved)

            self.assertTrue(window.save_settings())
            self.app.processEvents()
            self.assertEqual(
                store.load().monitors[screen_name],
                MonitorSettings("Terminal", "SOL", "1H", "London"),
            )
            self.assertEqual(
                fields(), ("Terminal", "SOL", "1H", "London")
            )
            self.assertFalse(runtime.session.default_paused)
        finally:
            runtime.close()
            self.app.processEvents()

    def test_settings_window_autostart_enable_disable_and_rollback(
        self,
    ) -> None:
        root = self.root / "autostart-ui"
        env = {
            "XDG_CONFIG_HOME": str(root / "config"),
            "HOME": str(root / "home"),
            "PATH": os.environ.get("PATH", ""),
            "SWAYSOCK": "isolated-sway",
        }
        (root / "home").mkdir(parents=True)
        sway = root / "config" / "sway" / "config"
        sway.parent.mkdir(parents=True)
        original = "# user sway\nset $mod Mod4\n"
        sway.write_text(original, encoding="utf-8")
        os.chmod(sway, 0o640)
        store = SettingsStore(
            self.core_dir, path=root / "settings.json", env=env
        )
        store.save(Settings())
        manager = AutostartManager(
            env=env,
            launch_command=[
                "/usr/bin/python3",
                "-m",
                "coinpaper_wayland.application",
                "run",
            ],
        )
        runtime = WallpaperRuntime(
            self.core_dir,
            adapter_factory=lambda engine, screen, name: OffscreenAdapter(
                engine
            ),
            settings_path=store.path,
            cache_dir=root / "cache",
            offline=True,
            app=self.app,
            enable_tray=False,
            env=env,
            autostart=manager,
        )
        try:
            window = runtime.open_settings()
            self.app.processEvents()
            self.assertFalse(window.autostart_check.isChecked())
            self.assertFalse(store.load().autostart)
            self.assertNotIn(CONF_BEGIN, sway.read_text(encoding="utf-8"))

            window.autostart_check.setChecked(True)
            self.assertTrue(window.save_settings())
            self.app.processEvents()
            self.assertTrue(store.load().autostart)
            text = sway.read_text(encoding="utf-8")
            self.assertIn(CONF_BEGIN, text)
            self.assertIn("coinpaper_wayland.application", text)
            self.assertTrue(text.startswith(original))
            self.assertEqual(sway.stat().st_mode & 0o777, 0o640)

            window.close()
            self.app.processEvents()
            window = runtime.open_settings()
            self.app.processEvents()
            self.assertTrue(window.autostart_check.isChecked())
            window.autostart_check.setChecked(False)
            self.assertTrue(window.save_settings())
            self.app.processEvents()
            self.assertFalse(store.load().autostart)
            self.assertEqual(sway.read_text(encoding="utf-8"), original)

            before_settings = store.path.read_bytes()
            window.autostart_check.setChecked(True)
            with patch.object(
                runtime.settings_controller,
                "save",
                side_effect=OSError("disk full"),
            ):
                self.assertFalse(window.save_settings())
            self.assertIn("disk full", window.status_label.text())
            self.assertEqual(store.path.read_bytes(), before_settings)
            self.assertFalse(store.load().autostart)
            self.assertEqual(sway.read_text(encoding="utf-8"), original)

            window.autostart_check.setChecked(False)
            self.assertTrue(window.save_settings())
            self.app.processEvents()
            unknown_env = {
                "XDG_CONFIG_HOME": env["XDG_CONFIG_HOME"],
                "HOME": env["HOME"],
                "PATH": env["PATH"],
            }
            runtime.autostart = AutostartManager(
                env=unknown_env, launch_command=manager.launch_command
            )
            window.close()
            self.app.processEvents()
            window = runtime.open_settings()
            self.app.processEvents()
            self.assertFalse(window.autostart_check.isChecked())
            before_settings = store.path.read_bytes()
            before_sway = sway.read_bytes()
            window.autostart_check.setChecked(True)
            self.assertFalse(window.save_settings())
            self.assertIn("compositor", window.status_label.text().lower())
            self.assertEqual(store.path.read_bytes(), before_settings)
            self.assertEqual(sway.read_bytes(), before_sway)
        finally:
            runtime.close()
            self.app.processEvents()

    def test_autostart_settings_failure_restores_all_snapshots(
        self,
    ) -> None:
        root = self.root / "autostart-snapshots"
        env = {
            "XDG_CONFIG_HOME": str(root / "config"),
            "HOME": str(root / "home"),
            "PATH": os.environ.get("PATH", ""),
            "SWAYSOCK": "isolated-sway",
        }
        (root / "home").mkdir(parents=True)
        sway = root / "config" / "sway" / "config"
        niri = root / "config" / "niri" / "config.kdl"
        for path, text, mode in (
            (sway, "# user sway\n", 0o640),
            (niri, "// user niri\n", 0o600),
        ):
            path.parent.mkdir(parents=True)
            path.write_text(text, encoding="utf-8")
            os.chmod(path, mode)
        store = SettingsStore(
            self.core_dir, path=root / "settings.json", env=env
        )
        store.save(Settings(autostart=True))
        manager = AutostartManager(
            env=env,
            launch_command=[
                "/usr/bin/python3",
                "-m",
                "coinpaper_wayland.application",
                "run",
            ],
        )
        manager.enable("sway")
        manager.enable("niri")
        sway_enabled = sway.read_bytes()
        niri_enabled = niri.read_bytes()
        sway_mode = sway.stat().st_mode & 0o777
        niri_mode = niri.stat().st_mode & 0o777
        settings_before = store.path.read_bytes()
        runtime = WallpaperRuntime(
            self.core_dir,
            adapter_factory=lambda engine, screen, name: OffscreenAdapter(
                engine
            ),
            settings_path=store.path,
            cache_dir=root / "cache",
            offline=True,
            app=self.app,
            enable_tray=False,
            env=env,
            autostart=manager,
        )
        try:
            window = runtime.open_settings()
            self.app.processEvents()
            self.assertTrue(window.autostart_check.isChecked())
            window.autostart_check.setChecked(False)
            with patch.object(
                runtime.settings_controller,
                "save",
                side_effect=OSError("settings save failed"),
            ):
                self.assertFalse(window.save_settings())
            self.assertIn(
                "settings save failed", window.status_label.text()
            )
            self.assertEqual(sway.read_bytes(), sway_enabled)
            self.assertEqual(niri.read_bytes(), niri_enabled)
            self.assertEqual(sway.stat().st_mode & 0o777, sway_mode)
            self.assertEqual(niri.stat().st_mode & 0o777, niri_mode)
            self.assertEqual(store.path.read_bytes(), settings_before)
            for directory in (sway.parent, niri.parent):
                self.assertEqual(
                    list(directory.glob(".coinpaper-autostart-*.tmp")),
                    [],
                )
            self.assertTrue(window.autostart_check.isChecked())

            real_write = manager._write_config
            counts: dict[Path, int] = {}

            def failing_restore(target, content, mode):
                counts[target] = counts.get(target, 0) + 1
                if counts[target] >= 2:
                    raise OSError("snapshot restore failed")
                return real_write(target, content, mode)

            window.autostart_check.setChecked(False)
            with patch.object(
                runtime.settings_controller,
                "save",
                side_effect=OSError("settings save failed 2"),
            ), patch.object(
                manager,
                "_write_config",
                side_effect=failing_restore,
            ):
                self.assertFalse(window.save_settings())
            status = window.status_label.text()
            self.assertIn("settings save failed 2", status)
            self.assertIn("incomplete autostart rollback", status)
            self.assertIn("snapshot restore failed", status)
            self.assertEqual(store.path.read_bytes(), settings_before)
        finally:
            runtime.close()
            self.app.processEvents()

    def test_settings_window_checkbox_and_disable_scope_across_compositors(
        self,
    ) -> None:
        root = self.root / "autostart-multi"
        base_env = {
            "XDG_CONFIG_HOME": str(root / "config"),
            "HOME": str(root / "home"),
            "PATH": os.environ.get("PATH", ""),
        }
        sway_env = {**base_env, "SWAYSOCK": "isolated-sway"}
        niri_env = {**base_env, "NIRI_SOCKET": "isolated-niri"}
        (root / "home").mkdir(parents=True)
        sway = root / "config" / "sway" / "config"
        niri = root / "config" / "niri" / "config.kdl"
        for path, text, mode in (
            (sway, "# user sway\nset $mod Mod4\n", 0o640),
            (
                niri,
                "// user niri\ninput {\n    focus-follows-mouse\n}\n",
                0o600,
            ),
        ):
            path.parent.mkdir(parents=True)
            path.write_text(text, encoding="utf-8")
            os.chmod(path, mode)
        sway_original = sway.read_bytes()
        niri_original = niri.read_bytes()
        store = SettingsStore(
            self.core_dir, path=root / "settings.json", env=sway_env
        )
        store.save(Settings(autostart=True))
        launch = [
            "/usr/bin/python3",
            "-m",
            "coinpaper_wayland.application",
            "run",
        ]
        manager = AutostartManager(env=sway_env, launch_command=launch)
        manager.enable("sway")
        manager.enable("niri")
        sway_enabled = sway.read_bytes()
        niri_enabled = niri.read_bytes()
        niri_mtime = niri.stat().st_mtime_ns
        runtime = WallpaperRuntime(
            self.core_dir,
            adapter_factory=lambda engine, screen, name: OffscreenAdapter(
                engine
            ),
            settings_path=store.path,
            cache_dir=root / "cache",
            offline=True,
            app=self.app,
            enable_tray=False,
            env=sway_env,
            autostart=manager,
        )
        try:
            window = runtime.open_settings()
            self.app.processEvents()
            self.assertTrue(window.autostart_check.isChecked())
            window.autostart_check.setChecked(False)
            settings_before = store.path.read_bytes()
            with patch.object(
                runtime.settings_controller,
                "save",
                side_effect=OSError("disk full"),
            ):
                self.assertFalse(window.save_settings())
            self.assertIn("disk full", window.status_label.text())
            self.assertEqual(sway.read_bytes(), sway_enabled)
            self.assertEqual(sway.stat().st_mode & 0o777, 0o640)
            self.assertEqual(niri.read_bytes(), niri_enabled)
            self.assertEqual(niri.stat().st_mode & 0o777, 0o600)
            self.assertEqual(niri.stat().st_mtime_ns, niri_mtime)
            self.assertEqual(store.path.read_bytes(), settings_before)
            self.assertTrue(window.autostart_check.isChecked())

            window.autostart_check.setChecked(False)
            self.assertTrue(window.save_settings())
            self.app.processEvents()
            self.assertFalse(window.autostart_check.isChecked())
            self.assertFalse(store.load().autostart)
            self.assertEqual(sway.read_bytes(), sway_original)
            self.assertEqual(sway.stat().st_mode & 0o777, 0o640)
            self.assertEqual(niri.read_bytes(), niri_enabled)
            self.assertEqual(niri.stat().st_mode & 0o777, 0o600)
            self.assertEqual(niri.stat().st_mtime_ns, niri_mtime)
            self.assertFalse(manager.is_enabled("sway"))
            self.assertTrue(manager.is_enabled("niri"))
            for directory in (sway.parent, niri.parent):
                self.assertEqual(
                    list(directory.glob(".coinpaper-autostart-*.tmp")),
                    [],
                )

            runtime.autostart = AutostartManager(
                env=niri_env, launch_command=launch
            )
            window.close()
            self.app.processEvents()
            window = runtime.open_settings()
            self.app.processEvents()
            self.assertTrue(window.autostart_check.isChecked())
            self.assertFalse(store.load().autostart)
            window.autostart_check.setChecked(False)
            self.assertTrue(window.save_settings())
            self.app.processEvents()
            self.assertFalse(window.autostart_check.isChecked())
            self.assertFalse(store.load().autostart)
            self.assertEqual(niri.read_bytes(), niri_original)
            self.assertEqual(niri.stat().st_mode & 0o777, 0o600)
            self.assertEqual(sway.read_bytes(), sway_original)
            self.assertEqual(sway.stat().st_mode & 0o777, 0o640)
            self.assertFalse(manager.is_enabled("niri"))
            niri_restored_mtime = niri.stat().st_mtime_ns

            runtime.autostart = manager
            window.close()
            self.app.processEvents()
            window = runtime.open_settings()
            self.app.processEvents()
            self.assertFalse(window.autostart_check.isChecked())
            window.autostart_check.setChecked(True)
            self.assertTrue(window.save_settings())
            self.app.processEvents()
            self.assertTrue(window.autostart_check.isChecked())
            self.assertTrue(store.load().autostart)
            self.assertIn(CONF_BEGIN, sway.read_text(encoding="utf-8"))
            self.assertEqual(niri.read_bytes(), niri_original)
            self.assertEqual(niri.stat().st_mode & 0o777, 0o600)
            self.assertEqual(niri.stat().st_mtime_ns, niri_restored_mtime)

            runtime.autostart = AutostartManager(
                env=niri_env, launch_command=launch
            )
            window.close()
            self.app.processEvents()
            window = runtime.open_settings()
            self.app.processEvents()
            self.assertTrue(store.load().autostart)
            self.assertFalse(window.autostart_check.isChecked())
        finally:
            runtime.close()
            self.app.processEvents()


if __name__ == "__main__":
    unittest.main()
