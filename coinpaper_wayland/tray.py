"""Optional StatusNotifierItem system tray for the Wayland application."""

from __future__ import annotations

import os
from typing import Any

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QMenu, QSystemTrayIcon

from .settings import resolve_ui_language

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
        self._active_icon: QIcon | None = None
        self._paused_icon: QIcon | None = None
        self._language = "en"
        self._tooltip = ""
        if not self.enabled:
            self.available = False
        elif available is None:
            self.available = bool(QSystemTrayIcon.isSystemTrayAvailable())
        else:
            self.available = bool(available)
        if not self.available:
            return
        self._menu = QMenu()
        self._menu.setObjectName("coinpaperTrayMenu")
        self._menu.aboutToShow.connect(self.refresh)
        self.refresh()
        if auto_show:
            self.show()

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

    def refresh(self) -> None:
        if not self.available or self._menu is None:
            return
        self._language = resolve_ui_language(
            getattr(self.runtime, "language", "auto"), os.environ
        )
        session = self.runtime.session
        active_names = list(session.active_names())
        any_paused = bool(session.any_paused())
        menu = self._menu
        menu.clear()

        status_text = self._t(
            "status_paused" if any_paused else "status_active"
        )
        title = menu.addAction(f"{self._t('title')} — {status_text}")
        title.setObjectName("trayTitle")
        title.setEnabled(False)
        menu.addSeparator()

        settings_action = menu.addAction(self._t("settings"))
        settings_action.setObjectName("trayOpenSettings")
        settings_action.triggered.connect(
            lambda *_args: self._open_settings()
        )
        pause_action = menu.addAction(
            self._t("resume") if any_paused else self._t("pause")
        )
        pause_action.setObjectName("trayTogglePause")
        pause_action.triggered.connect(
            lambda *_args: self._toggle_pause()
        )

        monitors_menu = menu.addMenu(self._t("monitors"))
        monitors_menu.setObjectName("trayMonitorsMenu")
        monitors_menu.menuAction().setObjectName("trayMonitors")
        if active_names:
            for name in active_names:
                paused = session.is_paused(name)
                action = monitors_menu.addAction(
                    f"{name} — "
                    + self._t("paused" if paused else "active")
                )
                action.setObjectName(f"trayMonitor-{name}")
                action.setData(name)
                action.triggered.connect(
                    lambda *_args, monitor=name: self._toggle_monitor(
                        monitor
                    )
                )
        else:
            empty = monitors_menu.addAction(self._t("no_monitors"))
            empty.setEnabled(False)

        menu.addSeparator()
        quit_action = menu.addAction(self._t("quit"))
        quit_action.setObjectName("trayQuit")
        quit_action.triggered.connect(lambda *_args: self._quit())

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
        if not self.available or self._menu is None:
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
        session = self.runtime.session
        if session.any_paused():
            self.runtime.resume_all()
        else:
            self.runtime.pause_all()
        self.refresh()

    def _toggle_monitor(self, name: str) -> None:
        session = self.runtime.session
        self.runtime.set_paused(name, not session.is_paused(name))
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
