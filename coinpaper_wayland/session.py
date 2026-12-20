"""Per-screen scene selection and screen lifecycle without an output backend."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import shiboken6
from PySide6.QtCore import QCoreApplication, QEvent

from .engine import RenderEngine, validate_scene


AdapterFactory = Callable[[RenderEngine, Any, str], Any]


@dataclass
class ScreenEntry:
    """An active render engine and display adapter for one screen."""

    name: str
    screen: Any
    engine: RenderEngine
    adapter: Any


class DisplaySession:
    """Keep independent scenes per output and restore them within a session."""

    def __init__(
        self,
        core_dir: Path,
        *,
        fixture: dict[str, Any] | str,
        adapter_factory: AdapterFactory,
        city: dict[str, Any] | None = None,
        symbol: str = "BTC",
        period: str = "24H",
        default_scene: str = "Aurora",
        time_ms: float = 0.0,
    ) -> None:
        self._core_dir = Path(core_dir)
        self._fixture = fixture
        self._adapter_factory = adapter_factory
        self._city = city
        self._symbol = str(symbol)
        self._period = str(period)
        self._default_scene = validate_scene(default_scene)
        self._time_ms = float(time_ms)
        self._selections: dict[str, str] = {}
        self._entries: dict[str, ScreenEntry] = {}

    @staticmethod
    def _screen_name(screen: Any) -> str:
        name = screen.name() if hasattr(screen, "name") else str(screen)
        if not isinstance(name, str) or not name:
            raise ValueError("screen name must be a non-empty string")
        return name

    def selection(self, name: str) -> str:
        """Return the scene selected for a screen name, including detached ones."""
        if not isinstance(name, str) or not name:
            raise ValueError("screen name must be a non-empty string")
        return self._selections.get(name, self._default_scene)

    @property
    def selected_scenes(self) -> dict[str, str]:
        """Return explicit per-screen selections kept for this session."""
        return dict(self._selections)

    def active_names(self) -> list[str]:
        return sorted(self._entries)

    def entry(self, name: str) -> ScreenEntry | None:
        return self._entries.get(name)

    def engine(self, name: str) -> RenderEngine | None:
        entry = self._entries.get(name)
        return entry.engine if entry is not None else None

    def attach_screen(self, screen: Any) -> ScreenEntry:
        """Create an engine and adapter for a screen using its saved scene."""
        name = self._screen_name(screen)
        if name in self._entries:
            raise ValueError(f"screen already attached: {name}")
        size = screen.size()
        width = float(size.width())
        height = float(size.height())
        if width <= 0 or height <= 0:
            raise ValueError(f"screen {name} has a non-positive size")
        scene = self.selection(name)
        engine = RenderEngine(
            self._core_dir,
            scene=scene,
            width=width,
            height=height,
            scale=1.0,
            time_ms=self._time_ms,
            city=self._city,
        )
        adapter = None
        try:
            engine.set_data(
                self._fixture, symbol=self._symbol, period=self._period
            )
            adapter = self._adapter_factory(engine, screen, name)
            adapter.show()
        except Exception:
            if adapter is not None:
                try:
                    adapter.close()
                except Exception:
                    pass
            engine.release()
            QCoreApplication.sendPostedEvents(
                None, QEvent.Type.DeferredDelete
            )
            raise
        entry = ScreenEntry(
            name=name, screen=screen, engine=engine, adapter=adapter
        )
        self._entries[name] = entry
        return entry

    def select_scene(self, name: str, scene: str) -> str:
        """Change a screen's scene in place or store it for a later attach."""
        if not isinstance(name, str) or not name:
            raise ValueError("screen name must be a non-empty string")
        validated = validate_scene(scene)
        previous = self.selection(name)
        self._selections[name] = validated
        entry = self._entries.get(name)
        if entry is not None:
            entry.engine.set_scene(validated)
        return previous

    def switch_scene(self, name: str, scene: str) -> str:
        """Alias for select_scene used by output controllers."""
        return self.select_scene(name, scene)

    def detach_screen(self, name: str, reason: str = "detach") -> dict[str, Any]:
        """Release a screen's adapter and engine while keeping its selection."""
        entry = self._entries.pop(name, None)
        if entry is None:
            return {
                "screen": name,
                "reason": reason,
                "detached": False,
            }
        surface = entry.engine.surface
        entry.adapter.close()
        entry.engine.release()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        if QCoreApplication.instance() is not None:
            QCoreApplication.processEvents()
        adapter_closed = getattr(entry.adapter, "closed", None)
        connection_cleared = getattr(
            entry.adapter, "_screen_connection", None
        )
        surface_connections = getattr(
            entry.adapter, "_surface_connections", None
        )
        surface_destroyed = (
            surface is None
            or not shiboken6.isValid(surface)
        )
        engine_released = bool(
            entry.engine.state().get("released")
            and entry.engine.surface is None
        )
        signals_cleared = (
            connection_cleared is None and not surface_connections
        )
        return {
            "screen": name,
            "reason": reason,
            "detached": True,
            "surface_destroyed": surface_destroyed,
            "engine_released": engine_released,
            "adapter_closed": (
                True if adapter_closed is None else bool(adapter_closed)
            ),
            "signals_cleared": bool(signals_cleared),
            "scene": self.selection(name),
        }

    def close(self) -> list[dict[str, Any]]:
        """Release all active screens and end the in-memory session state."""
        reports = [
            self.detach_screen(name, "close")
            for name in list(self._entries)
        ]
        self._selections.clear()
        return reports
