"""Coinpaper Wayland live wallpaper edition."""

from __future__ import annotations

from importlib import import_module

__version__ = "0.1.0-alpha.1"

_LAZY_EXPORTS = {
    "CORE_COMMIT": (".core", "CORE_COMMIT"),
    "CORE_TAG": (".core", "CORE_TAG"),
    "export_core": (".core", "export_core"),
    "SCENES": (".engine", "SCENES"),
    "RenderEngine": (".engine", "RenderEngine"),
    "validate_city": (".engine", "validate_city"),
    "validate_scene": (".engine", "validate_scene"),
    "QuoteService": (".feeds", "QuoteService"),
    "MonitorSettings": (".settings", "MonitorSettings"),
    "Settings": (".settings", "Settings"),
    "SettingsController": (".settings", "SettingsController"),
    "SettingsError": (".settings", "SettingsError"),
    "SettingsRollbackError": (".settings", "SettingsRollbackError"),
    "SettingsStore": (".settings", "SettingsStore"),
    "SessionRestoreError": (".session", "SessionRestoreError"),
    "WallpaperRuntime": (".application", "WallpaperRuntime"),
    "InstanceError": (".instance", "InstanceError"),
    "InstanceTimeoutError": (".instance", "InstanceTimeoutError"),
    "SingleInstance": (".instance", "SingleInstance"),
    "SystemTray": (".tray", "SystemTray"),
    "ALL_COMPOSITORS": (".autostart", "ALL_COMPOSITORS"),
    "AutostartError": (".autostart", "AutostartError"),
    "AutostartManager": (".autostart", "AutostartManager"),
    "AutostartRollbackError": (".autostart", "AutostartRollbackError"),
    "detect_compositor": (".autostart", "detect_compositor"),
}


def __getattr__(name: str):
    target = _LAZY_EXPORTS.get(name)
    if target is None:
        raise AttributeError(
            f"module {__name__!r} has no attribute {name!r}"
        )
    module_name, attribute = target
    value = getattr(import_module(module_name, __name__), attribute)
    globals()[name] = value
    return value


def __dir__():
    return sorted(set(globals()) | set(_LAZY_EXPORTS))

__all__ = [
    "__version__",
    "CORE_COMMIT",
    "CORE_TAG",
    "RenderEngine",
    "SCENES",
    "QuoteService",
    "WallpaperRuntime",
    "InstanceError",
    "InstanceTimeoutError",
    "SingleInstance",
    "SystemTray",
    "ALL_COMPOSITORS",
    "AutostartError",
    "AutostartManager",
    "AutostartRollbackError",
    "detect_compositor",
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
