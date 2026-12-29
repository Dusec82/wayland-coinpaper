"""Optional StatusNotifierItem system tray for the Wayland application."""

from __future__ import annotations

import os
from typing import Any

from PySide6.QtCore import QObject, QRectF, Qt, QTimer
from PySide6.QtGui import QAction, QColor, QIcon, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QMenu, QSystemTrayIcon

from .settings import resolve_ui_language

AVAILABILITY_RETRY_MAX_ATTEMPTS = 24
AVAILABILITY_RETRY_INITIAL_MS = 250
AVAILABILITY_RETRY_MAX_MS = 5000


def _is_system_tray_available() -> bool:
    return bool(QSystemTrayIcon.isSystemTrayAvailable())


TEXT = {
    "en": {
        "title": "Coinpaper Wayland",
        "settings": "Settings…",
        "pause": "Pause",
        "resume": "Resume",
        "monitors": "Monitors",
        "no_monitors": "No monitors",
        "active": "active",
        "paused": "paused",
        "status_active": "Active",
        "status_paused": "Paused",
        "quit": "Quit",
    },
    "ru": {
        "title": "Coinpaper Wayland",
        "settings": "Настройки…",
        "pause": "Пауза",
        "resume": "Продолжить",
        "monitors": "Мониторы",
        "no_monitors": "Нет мониторов",
        "active": "активен",
        "paused": "пауза",
        "status_active": "Активен",
        "status_paused": "Пауза",
        "quit": "Выход",
    },
}


def _make_icon(paused: bool) -> QIcon:
    """Draw a small coin-like icon without depending on an icon theme."""
    icon = QIcon()
    ink = QColor("#111827")
    accent = QColor("#9ca3af" if paused else "#f59e0b")
    for size in (16, 22, 24, 32, 48, 64, 128):
        pixmap = QPixmap(size, size)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(ink)
        painter.drawEllipse(0, 0, size, size)
        margin = max(1, round(size * 0.12))
        painter.setBrush(accent)
        painter.drawEllipse(
            margin,
            margin,
            size - 2 * margin,
            size - 2 * margin,
        )
        pen = QPen(ink, max(1.0, size * 0.11))
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawArc(
            QRectF(
                size * 0.30,
                size * 0.30,
                size * 0.40,
                size * 0.40,
            ),
            45 * 16,
            270 * 16,
        )
        painter.end()
        icon.addPixmap(pixmap)
    return icon


class SystemTray:
    """Own the tray icon and its menu; unavailable tray is a safe no-op."""

    def __init__(
        self,
        runtime: Any,
        *,
        enabled: bool = True,
        available: bool | None = None,
        auto_show: bool = True,
        parent=None,
    ) -> None:
        self.runtime = runtime
        self.enabled = bool(enabled)
        self._parent = parent
        self._tray: QSystemTrayIcon | None = None
        self._menu: QMenu | None = None
        self._monitors_menu: QMenu | None = None
        self._title_action: QAction | None = None
        self._settings_action: QAction | None = None
        self._pause_action: QAction | None = None
        self._empty_action: QAction | None = None
        self._quit_action: QAction | None = None
        self._monitor_actions: dict[str, QAction] = {}
        self._active_icon: QIcon | None = None
        self._paused_icon: QIcon | None = None
        self._language = "en"
        self._tooltip = ""
        self._refresh_count = 0
        self._auto_show = bool(auto_show)
        self._closed = False
        self._auto_available = False
        self._retry_attempts = 0
        self._availability_timer: QTimer | None = None
        self._service_watcher: Any | None = None
        if not self.enabled:
            self.available = False
        elif available is None:
            self._auto_available = True
            self.available = _is_system_tray_available()
        else:
            self.available = bool(available)
        if not self.available:
            if self._auto_available:
                self._start_availability_watch()
            return
        self._activate_available()

    def _build_menu(self) -> None:
        menu = QMenu()
        menu.setObjectName("coinpaperTrayMenu")
        menu.aboutToShow.connect(self.refresh)
        self._menu = menu

        self._title_action = menu.addAction("")
        self._title_action.setObjectName("trayTitle")
        self._title_action.setEnabled(False)
        menu.addSeparator()

        self._settings_action = menu.addAction("")
        self._settings_action.setObjectName("trayOpenSettings")
        self._settings_action.triggered.connect(
            lambda *_args: self._open_settings()
        )
        self._pause_action = menu.addAction("")
        self._pause_action.setObjectName("trayTogglePause")
        self._pause_action.triggered.connect(
            lambda *_args: self._toggle_pause()
        )

        monitors_menu = menu.addMenu("")
        monitors_menu.setObjectName("trayMonitorsMenu")
        monitors_menu.menuAction().setObjectName("trayMonitors")
        self._monitors_menu = monitors_menu
        self._empty_action = QAction(monitors_menu)
        self._empty_action.setObjectName("trayNoMonitors")
        self._empty_action.setEnabled(False)

        menu.addSeparator()
        self._quit_action = menu.addAction("")
        self._quit_action.setObjectName("trayQuit")
        self._quit_action.triggered.connect(
            lambda *_args: self._quit()
        )

    @property
    def menu(self) -> QMenu | None:
        return self._menu

    @property
    def tray_icon(self) -> QSystemTrayIcon | None:
        return self._tray

    @property
    def visible(self) -> bool:
        if self._tray is None:
            return False
        try:
            return bool(self._tray.isVisible())
        except RuntimeError:
            return False

    def _t(self, key: str) -> str:
        return TEXT[self._language][key]

    def _ensure_icons(self) -> None:
        if self._active_icon is None:
            self._active_icon = _make_icon(False)
            self._paused_icon = _make_icon(True)

    def _activate_available(self) -> None:
        if not self.available or self._closed:
            return
        if self._menu is None:
            self._build_menu()
        if self._auto_show:
            self.show()
        else:
            self.refresh()

    def _stop_availability_watch(self) -> None:
        timer = self._availability_timer
        self._availability_timer = None
        if timer is not None:
            try:
                timer.stop()
                timer.deleteLater()
            except Exception:
                pass
        watcher = self._service_watcher
        self._service_watcher = None
        if watcher is not None:
            try:
                watcher.serviceRegistered.disconnect()
                watcher.serviceUnregistered.disconnect()
            except Exception:
                pass
            try:
                watcher.deleteLater()
            except Exception:
                pass

    def _schedule_availability_check(self) -> None:
        if (
            self._closed
            or self.available
            or not self._auto_available
            or self._retry_attempts >= AVAILABILITY_RETRY_MAX_ATTEMPTS
        ):
            return
        delay = min(
            AVAILABILITY_RETRY_MAX_MS,
            AVAILABILITY_RETRY_INITIAL_MS
            * (2 ** min(self._retry_attempts, 6)),
        )
        parent = (
            self._parent if isinstance(self._parent, QObject) else None
        )
        previous = self._availability_timer
        if previous is not None:
            try:
                previous.stop()
                previous.deleteLater()
            except Exception:
                pass
        timer = QTimer(parent)
        timer.setSingleShot(True)
        timer.timeout.connect(self._on_availability_timeout)
        self._availability_timer = timer
        timer.start(delay)

    def _install_service_watcher(self) -> None:
        if (
            self._closed
            or not self._auto_available
            or self._service_watcher is not None
        ):
            return
        try:
            from PySide6.QtDBus import (
                QDBusConnection,
                QDBusServiceWatcher,
            )

            bus = QDBusConnection.sessionBus()
            if not bus.isConnected():
                return
            parent = (
                self._parent if isinstance(self._parent, QObject) else None
            )
            flags = (
                QDBusServiceWatcher.WatchModeFlag.WatchForRegistration
                | QDBusServiceWatcher.WatchModeFlag.WatchForUnregistration
            )
            watcher = QDBusServiceWatcher(
                "org.kde.StatusNotifierWatcher", bus, flags, parent
            )
            watcher.serviceRegistered.connect(
                self._on_tray_service_changed
            )
            watcher.serviceUnregistered.connect(
                self._on_tray_service_changed
            )
            self._service_watcher = watcher
        except Exception:
            self._service_watcher = None

    def _start_availability_watch(self) -> None:
        if not self._auto_available or self._closed:
            return
        self._schedule_availability_check()
        self._install_service_watcher()

    def _become_available(self) -> bool:
        if self.available:
            return True
        if (
            self._closed
            or not self.enabled
            or not self._auto_available
        ):
            return False
        try:
            ready = _is_system_tray_available()
        except Exception:
            ready = False
        if not ready:
            return False
        self.available = True
        self._stop_availability_watch()
        if self._menu is None:
            self._build_menu()
        return True

    def _check_availability(self) -> bool:
        if self._become_available():
            self._activate_available()
            return True
        return self.available

    def _on_availability_timeout(self) -> None:
        timer = self._availability_timer
        self._availability_timer = None
        if timer is not None:
            try:
                timer.stop()
                timer.deleteLater()
            except Exception:
                pass
        if self._closed or self.available or not self._auto_available:
            return
        self._retry_attempts += 1
        if self._check_availability():
            return
        if self._retry_attempts < AVAILABILITY_RETRY_MAX_ATTEMPTS:
            self._schedule_availability_check()

    def _on_tray_service_changed(self, *_args) -> None:
        if (
            self._closed
            or self.available
            or not self._auto_available
        ):
            return
        self._check_availability()

    def refresh(self) -> None:
        if not self.available:
            if not self._become_available():
                return
            if self._auto_show:
                self.show()
                return
        if (
            not self.available
            or self._menu is None
            or self._monitors_menu is None
        ):
            return
        self._refresh_count += 1
        self._language = resolve_ui_language(
            getattr(self.runtime, "language", "auto"), os.environ
        )
        session = self.runtime.session
        active_names = list(session.active_names())
        any_paused = bool(session.any_paused())
        status_text = self._t(
            "status_paused" if any_paused else "status_active"
        )

        self._title_action.setText(
            f"{self._t('title')} — {status_text}"
        )
        self._settings_action.setText(self._t("settings"))
        self._pause_action.setText(
            self._t("resume") if any_paused else self._t("pause")
        )
        self._monitors_menu.setTitle(self._t("monitors"))
        self._quit_action.setText(self._t("quit"))

        monitors_menu = self._monitors_menu
        active_set = set(active_names)
        for name in list(self._monitor_actions):
            if name not in active_set:
                action = self._monitor_actions.pop(name)
                monitors_menu.removeAction(action)
                action.setParent(None)
                action.deleteLater()
        desired_actions: list[QAction] = []
        if active_names:
            for name in active_names:
                action = self._monitor_actions.get(name)
                if action is None:
                    action = QAction(monitors_menu)
                    action.setObjectName(f"trayMonitor-{name}")
                    action.setData(name)
                    action.triggered.connect(
                        lambda *_args, monitor=name: self._toggle_monitor(
                            monitor
                        )
                    )
                    self._monitor_actions[name] = action
                paused = session.is_paused(name)
                action.setText(
                    f"{name} — "
                    + self._t("paused" if paused else "active")
                )
                desired_actions.append(action)
        else:
            self._empty_action.setText(self._t("no_monitors"))
            desired_actions.append(self._empty_action)
        current_actions = list(monitors_menu.actions())
        if current_actions != desired_actions:
            for action in current_actions:
                monitors_menu.removeAction(action)
            for action in desired_actions:
                monitors_menu.addAction(action)

        self._tooltip = f"{self._t('title')} — {status_text}"
        if active_names:
            self._tooltip += f" ({len(active_names)})"
        if self._tray is not None:
            self._ensure_icons()
            self._tray.setToolTip(self._tooltip)
            self._tray.setIcon(
                self._paused_icon if any_paused else self._active_icon
            )

    def show(self) -> None:
        if not self.available:
            if not self._become_available():
                return
        if self._menu is None:
            return
        if self._tray is None:
            self._ensure_icons()
            tray = QSystemTrayIcon(self._active_icon, self._parent)
            tray.setObjectName("coinpaperTrayIcon")
            tray.setContextMenu(self._menu)
            tray.activated.connect(self._on_activated)
            self._tray = tray
        self.refresh()
        self._tray.show()

    def _open_settings(self) -> None:
        self.runtime.open_settings()

    def _toggle_pause(self) -> None:
        before = self._refresh_count
        session = self.runtime.session
        if session.any_paused():
            self.runtime.resume_all()
        else:
            self.runtime.pause_all()
        if self._refresh_count == before:
            self.refresh()

    def _toggle_monitor(self, name: str) -> None:
        before = self._refresh_count
        session = self.runtime.session
        self.runtime.set_paused(name, not session.is_paused(name))
        if self._refresh_count == before:
            self.refresh()

    def _quit(self) -> None:
        self.runtime.request_quit()

    def _on_activated(self, reason) -> None:
        if reason in (
            QSystemTrayIcon.ActivationReason.Trigger,
            QSystemTrayIcon.ActivationReason.DoubleClick,
        ):
            self._open_settings()

    def close(self) -> None:
        self._closed = True
        self._stop_availability_watch()
        tray = self._tray
        self._tray = None
        if tray is not None:
            try:
                tray.hide()
                tray.deleteLater()
            except Exception:
                pass
        menu = self._menu
        self._menu = None
        if menu is not None:
            try:
                menu.deleteLater()
            except Exception:
                pass
        self._monitors_menu = None
        self._monitor_actions.clear()
        self._empty_action = None
