"""Unit tests for the optional system tray menu and fallback behavior."""

from __future__ import annotations

import os
import unittest
from unittest.mock import patch

os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PySide6.QtGui import QAction
from PySide6.QtWidgets import QApplication, QMenu

import coinpaper_wayland.tray as tray_module
from coinpaper_wayland.tray import SystemTray, _make_icon


class FakeSession:
    def __init__(self) -> None:
        self.names = ["eDP-1", "HDMI-A-1"]
        self.paused: dict[str, bool] = {}
        self.default_paused = False

    def active_names(self) -> list[str]:
        return list(self.names)

    def is_paused(self, name: str) -> bool:
        return self.paused.get(name, self.default_paused)

    def pause_all(self) -> None:
        self.default_paused = True
        self.paused.clear()

    def resume_all(self) -> None:
        self.default_paused = False
        self.paused.clear()

    def set_paused(self, name: str, paused: bool) -> None:
        self.paused[name] = bool(paused)

    def any_paused(self) -> bool:
        return any(self.is_paused(name) for name in self.names)


class FakeRuntime:
    def __init__(self) -> None:
        self.session = FakeSession()
        self.language = "en"
        self.opened = 0
        self.quit_requested = 0
        self.calls: list[tuple] = []
        self.tray = None

    def _refresh_tray(self) -> None:
        if self.tray is not None:
            self.tray.refresh()

    def open_settings(self) -> None:
        self.opened += 1

    def pause_all(self) -> None:
        self.calls.append(("pause_all",))
        self.session.pause_all()
        self._refresh_tray()

    def resume_all(self) -> None:
        self.calls.append(("resume_all",))
        self.session.resume_all()
        self._refresh_tray()

    def set_paused(self, name: str, paused: bool) -> None:
        self.calls.append(("set_paused", name, paused))
        self.session.set_paused(name, paused)
        self._refresh_tray()

    def request_quit(self) -> None:
        self.quit_requested += 1


class TrayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    @staticmethod
    def action(tray: SystemTray, name: str):
        assert tray.menu is not None
        for action in tray.menu.actions():
            if action.objectName() == name:
                return action
        return None

    @staticmethod
    def submenu_action(menu, name: str):
        for action in menu.actions():
            if action.objectName() == name:
                return action
        return None

    def test_tray_menu_actions_are_localized_and_live(self) -> None:
        runtime = FakeRuntime()
        tray = SystemTray(runtime, available=True, auto_show=False)
        try:
            self.assertTrue(tray.available)
            self.assertFalse(tray.visible)
            self.assertIsNotNone(tray.menu)
            self.assertFalse(_make_icon(False).isNull())
            self.assertFalse(_make_icon(True).isNull())

            settings = self.action(tray, "trayOpenSettings")
            self.assertIsNotNone(settings)
            self.assertEqual(settings.text(), "Settings…")
            settings.trigger()
            self.assertEqual(runtime.opened, 1)

            pause = self.action(tray, "trayTogglePause")
            self.assertEqual(pause.text(), "Pause")
            pause.trigger()
            self.assertIn(("pause_all",), runtime.calls)
            self.assertTrue(runtime.session.default_paused)
            pause = self.action(tray, "trayTogglePause")
            self.assertEqual(pause.text(), "Resume")
            pause.trigger()
            self.assertFalse(runtime.session.default_paused)
            pause = self.action(tray, "trayTogglePause")
            self.assertEqual(pause.text(), "Pause")

            monitors_action = self.submenu_action(tray.menu, "trayMonitors")
            monitors_menu = monitors_action.menu()
            first = self.submenu_action(monitors_menu, "trayMonitor-eDP-1")
            self.assertIn("eDP-1", first.text())
            self.assertIn("active", first.text())
            first.trigger()
            self.assertIn(("set_paused", "eDP-1", True), runtime.calls)
            self.assertTrue(runtime.session.is_paused("eDP-1"))
            monitors_action = self.submenu_action(tray.menu, "trayMonitors")
            monitors_menu = monitors_action.menu()
            first = self.submenu_action(monitors_menu, "trayMonitor-eDP-1")
            self.assertIn("paused", first.text())
            first.trigger()
            self.assertFalse(runtime.session.is_paused("eDP-1"))

            runtime.language = "ru"
            tray.refresh()
            self.assertEqual(
                self.action(tray, "trayOpenSettings").text(),
                "Настройки…",
            )
            self.assertEqual(
                self.action(tray, "trayTogglePause").text(), "Пауза"
            )
            quit_action = self.action(tray, "trayQuit")
            self.assertEqual(quit_action.text(), "Выход")
            quit_action.trigger()
            self.assertEqual(runtime.quit_requested, 1)
        finally:
            tray.close()

    def test_unavailable_or_disabled_tray_is_safe_noop(self) -> None:
        runtime = FakeRuntime()
        unavailable = SystemTray(
            runtime, available=False, auto_show=False
        )
        self.assertFalse(unavailable.available)
        self.assertIsNone(unavailable.menu)
        unavailable.show()
        unavailable.refresh()
        self.assertFalse(unavailable.visible)
        unavailable.close()

        disabled = SystemTray(
            runtime, enabled=False, available=True, auto_show=False
        )
        self.assertFalse(disabled.available)
        self.assertIsNone(disabled.menu)
        disabled.show()
        disabled.refresh()
        disabled.close()

        empty = FakeRuntime()
        empty.session.names = []
        tray = SystemTray(empty, available=True, auto_show=False)
        try:
            title = self.action(tray, "trayTitle")
            self.assertIn("Active", title.text())
            monitors_action = self.submenu_action(
                tray.menu, "trayMonitors"
            )
            actions = monitors_action.menu().actions()
            self.assertEqual(len(actions), 1)
            self.assertEqual(actions[0].text(), "No monitors")
            self.assertFalse(actions[0].isEnabled())
        finally:
            tray.close()

    def test_refresh_reuses_menu_and_actions_without_double_update(
        self,
    ) -> None:
        runtime = FakeRuntime()
        tray = SystemTray(runtime, available=True, auto_show=False)
        runtime.tray = tray
        try:
            root_count = len(tray.menu.actions())
            menu_count = len(tray.menu.findChildren(QMenu))
            action_count = len(tray.menu.findChildren(QAction))
            for _ in range(40):
                tray.refresh()
            self.assertEqual(len(tray.menu.actions()), root_count)
            self.assertEqual(
                len(tray.menu.findChildren(QMenu)), menu_count
            )
            self.assertEqual(
                len(tray.menu.findChildren(QAction)), action_count
            )
            runtime.session.names = ["eDP-1"]
            tray.refresh()
            self.app.processEvents()
            self.assertEqual(
                len(tray.menu.findChildren(QMenu)), menu_count
            )
            runtime.session.names = ["eDP-1", "HDMI-A-1"]
            tray.refresh()
            self.app.processEvents()
            self.assertEqual(len(tray.menu.actions()), root_count)
            self.assertEqual(
                len(tray.menu.findChildren(QMenu)), menu_count
            )
            self.assertEqual(
                len(tray.menu.findChildren(QAction)), action_count
            )

            updates: list[int] = []
            original_refresh = tray.refresh
            tray.refresh = (
                lambda: updates.append(1) or original_refresh()
            )
            self.action(tray, "trayTogglePause").trigger()
            self.assertEqual(len(updates), 1)
            self.action(tray, "trayTogglePause").trigger()
            self.assertEqual(len(updates), 2)
            monitors_action = self.submenu_action(
                tray.menu, "trayMonitors"
            )
            monitor_action = self.submenu_action(
                monitors_action.menu(), "trayMonitor-eDP-1"
            )
            monitor_action.trigger()
            self.assertEqual(len(updates), 3)
            self.assertEqual(
                len(tray.menu.findChildren(QMenu)), menu_count
            )
            self.assertEqual(
                len(tray.menu.findChildren(QAction)), action_count
            )
        finally:
            tray.close()

    def test_late_tray_availability_shows_icon_once_without_duplicates(
        self,
    ) -> None:
        runtime = FakeRuntime()
        with patch.object(
            tray_module,
            "_is_system_tray_available",
            side_effect=[False, False, True],
        ) as probe, patch.object(
            tray_module.SystemTray,
            "_install_service_watcher",
            lambda self: None,
        ):
            tray = SystemTray(runtime, auto_show=True)
            try:
                self.assertFalse(tray.available)
                self.assertIsNone(tray.menu)
                self.assertIsNone(tray.tray_icon)
                tray.refresh()
                self.assertFalse(tray.available)
                self.assertIsNone(tray.menu)
                tray._on_tray_service_changed(
                    "org.kde.StatusNotifierWatcher"
                )
                self.assertTrue(tray.available)
                self.assertIsNotNone(tray.menu)
                icon = tray.tray_icon
                menu = tray.menu
                self.assertIsNotNone(icon)
                self.assertTrue(tray.visible)
                self.assertIsNone(tray._availability_timer)
                self.assertGreaterEqual(probe.call_count, 3)

                root_actions = len(menu.actions())
                for _ in range(3):
                    tray.refresh()
                    tray.show()
                    tray._on_tray_service_changed(
                        "org.kde.StatusNotifierWatcher"
                    )
                self.assertIs(tray.tray_icon, icon)
                self.assertIs(tray.menu, menu)
                self.assertEqual(len(menu.actions()), root_actions)
                self.assertTrue(tray.visible)
            finally:
                tray.close()
                self.app.processEvents()

    def test_late_tray_timer_is_bounded_and_unavailable_is_noop(self) -> None:
        with patch.object(
            tray_module, "_is_system_tray_available", return_value=False
        ) as probe, patch.object(
            tray_module.SystemTray,
            "_install_service_watcher",
            lambda self: None,
        ), patch.object(
            tray_module, "AVAILABILITY_RETRY_MAX_ATTEMPTS", 3
        ), patch.object(
            tray_module, "AVAILABILITY_RETRY_INITIAL_MS", 60000
        ), patch.object(
            tray_module, "AVAILABILITY_RETRY_MAX_MS", 60000
        ):
            tray = SystemTray(FakeRuntime(), auto_show=True)
            try:
                self.assertFalse(tray.available)
                self.assertIsNotNone(tray._availability_timer)
                for _ in range(3):
                    tray._on_availability_timeout()
                self.assertEqual(tray._retry_attempts, 3)
                self.assertIsNone(tray._availability_timer)
                self.assertFalse(tray.available)
                self.assertIsNone(tray.menu)
                self.assertIsNone(tray.tray_icon)

                before = probe.call_count
                tray.refresh()
                tray.show()
                self.assertEqual(probe.call_count, before + 2)
                self.assertFalse(tray.available)
                self.assertIsNone(tray.menu)
                self.assertIsNone(tray.tray_icon)
                self.assertIsNone(tray._availability_timer)
            finally:
                tray.close()

    def test_disabled_tray_does_not_poll_or_watch(self) -> None:
        with patch.object(
            tray_module, "_is_system_tray_available"
        ) as probe, patch.object(
            tray_module.SystemTray,
            "_install_service_watcher",
        ) as watcher, patch.object(
            tray_module.SystemTray,
            "_schedule_availability_check",
        ) as schedule:
            tray = SystemTray(
                FakeRuntime(), enabled=False, auto_show=True
            )
            try:
                self.assertFalse(tray.available)
                self.assertIsNone(tray.menu)
                self.assertIsNone(tray._availability_timer)
                probe.assert_not_called()
                watcher.assert_not_called()
                schedule.assert_not_called()
                tray.refresh()
                tray.show()
                self.assertFalse(tray.available)
                self.assertIsNone(tray.menu)
                self.assertIsNone(tray.tray_icon)
            finally:
                tray.close()


if __name__ == "__main__":
    unittest.main()
