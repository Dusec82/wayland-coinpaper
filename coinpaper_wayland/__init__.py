"""Coinpaper Wayland live wallpaper edition."""

from .core import CORE_COMMIT, CORE_TAG, export_core
from .engine import SCENES, RenderEngine, validate_city, validate_scene
from .feeds import QuoteService
from .settings import (
    MonitorSettings,
    Settings,
    SettingsController,
    SettingsError,
    SettingsRollbackError,
    SettingsStore,
)
from .session import SessionRestoreError


def __getattr__(name: str):
    if name == "WallpaperRuntime":
        from .application import WallpaperRuntime

        return WallpaperRuntime
    if name in ("InstanceError", "SingleInstance"):
        from .instance import InstanceError, SingleInstance

        return {
            "InstanceError": InstanceError,
            "SingleInstance": SingleInstance,
        }[name]
    if name == "SystemTray":
        from .tray import SystemTray

        return SystemTray
    raise AttributeError(
        f"module {__name__!r} has no attribute {name!r}"
    )

__all__ = [
    "CORE_COMMIT",
    "CORE_TAG",
    "RenderEngine",
    "SCENES",
    "QuoteService",
    "WallpaperRuntime",
    "InstanceError",
    "SingleInstance",
    "SystemTray",
    "MonitorSettings",
    "Settings",
    "SettingsController",
    "SettingsError",
    "SettingsRollbackError",
    "SettingsStore",
    "SessionRestoreError",
    "export_core",
    "validate_city",
    "validate_scene",
]
