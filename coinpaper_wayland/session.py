"""Per-screen scene selection and screen lifecycle without an output backend."""

from __future__ import annotations

import math
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import shiboken6
from PySide6.QtCore import QCoreApplication, QEvent

from .engine import RenderEngine, validate_scene
from .feeds import QuoteService


AdapterFactory = Callable[[RenderEngine, Any, str], Any]


@dataclass
class ScreenEntry:
    """An active render engine and display adapter for one screen."""

    name: str
    screen: Any
    engine: RenderEngine
    adapter: Any
    generation: int = 0
    quote_key: tuple[str, str] | None = None
    last_data_error: str | None = None


class DisplaySession:
    """Keep independent scenes per output and restore them within a session."""

    def __init__(
        self,
        core_dir: Path,
        *,
        fixture: dict[str, Any] | str | None = None,
        adapter_factory: AdapterFactory,
        feeds: QuoteService | None = None,
        city: dict[str, Any] | None = None,
        symbol: str = "BTC",
        period: str = "24H",
        default_scene: str = "Aurora",
        time_ms: float | None = None,
    ) -> None:
        if fixture is None and feeds is None:
            raise ValueError("either fixture or feeds must be provided")
        if fixture is not None and feeds is not None:
            raise ValueError("pass either fixture or feeds, not both")
        self._core_dir = Path(core_dir)
        self._fixture = fixture
        self._adapter_factory = adapter_factory
        self._feeds = feeds
        self._city = city
        if feeds is not None:
            self._symbol = feeds.validate_symbol(symbol)
            self._period = feeds.validate_period(period)
        else:
            self._symbol = str(symbol)
            self._period = str(period)
        self._default_scene = validate_scene(default_scene)
        self._auto_time = time_ms is None
        self._time_ms = (
            time.time() * 1000.0 if self._auto_time else float(time_ms)
        )
        self._selections: dict[str, str] = {}
        self._asset_selections: dict[str, str] = {}
        self._period_selections: dict[str, str] = {}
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

    def asset(self, name: str) -> str:
        """Return the asset selected for a screen, including detached ones."""
        if not isinstance(name, str) or not name:
            raise ValueError("screen name must be a non-empty string")
        return self._asset_selections.get(name, self._symbol)

    def period(self, name: str) -> str:
        """Return the period selected for a screen, including detached ones."""
        if not isinstance(name, str) or not name:
            raise ValueError("screen name must be a non-empty string")
        return self._period_selections.get(name, self._period)

    def _bind_quote(self, entry: ScreenEntry) -> None:
        if self._feeds is None:
            return
        name = entry.name
        entry.generation += 1
        generation = entry.generation
        symbol = self.asset(name)
        period = self.period(name)
        entry.quote_key = (symbol, period)

        def apply(snapshot: dict[str, Any]) -> None:
            if entry.generation != generation:
                return
            if self._entries.get(name) is not entry:
                return
            if entry.engine.released:
                return
            if (
                snapshot.get("symbol") != self.asset(name)
                or snapshot.get("period") != self.period(name)
            ):
                return
            try:
                entry.engine.set_data(
                    snapshot,
                    symbol=snapshot["symbol"],
                    period=snapshot["period"],
                )
                entry.last_data_error = None
            except (ValueError, RuntimeError) as error:
                entry.last_data_error = str(error)
                if not entry.engine.has_quote:
                    entry.engine.set_data_status("unavailable")

        def apply_status(status: str) -> None:
            if entry.generation != generation:
                return
            if self._entries.get(name) is not entry:
                return
            if entry.engine.released:
                return
            entry.engine.set_data_status(status)

        self._feeds.subscribe(
            name,
            symbol,
            period,
            apply,
            status_callback=apply_status,
        )

    def _update_pair(
        self, name: str, symbol: str, period: str
    ) -> tuple[str, str]:
        if self._feeds is None:
            raise RuntimeError("asset and period selection requires feeds")
        if not isinstance(name, str) or not name:
            raise ValueError("screen name must be a non-empty string")
        symbol = self._feeds.validate_symbol(symbol)
        period = self._feeds.validate_period(period)
        previous = (self.asset(name), self.period(name))
        if previous == (symbol, period):
            return previous
        self._asset_selections[name] = symbol
        self._period_selections[name] = period
        entry = self._entries.get(name)
        if entry is not None:
            entry.engine.clear_data()
            self._bind_quote(entry)
            self._feeds.poll()
        return previous

    def select_asset(self, name: str, symbol: str) -> str:
        """Switch a screen's asset in place or store it for a later attach."""
        previous = self._update_pair(name, symbol, self.period(name))
        return previous[0]

    def select_period(self, name: str, period: str) -> str:
        """Switch a screen's period in place or store it for a later attach."""
        previous = self._update_pair(name, self.asset(name), period)
        return previous[1]

    def select_pair(
        self, name: str, symbol: str, period: str
    ) -> tuple[str, str]:
        """Switch asset and period together with one channel rebind."""
        return self._update_pair(name, symbol, period)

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
            time_ms=None if self._auto_time else self._time_ms,
            city=self._city,
        )
        adapter = None
        entry = ScreenEntry(name=name, screen=screen, engine=engine, adapter=None)
        self._entries[name] = entry
        try:
            if self._feeds is not None:
                self._bind_quote(entry)
                self._feeds.poll()
            else:
                engine.set_data(
                    self._fixture,
                    symbol=self.asset(name),
                    period=self.period(name),
                )
            adapter = self._adapter_factory(engine, screen, name)
            entry.adapter = adapter
            adapter.show()
        except Exception:
            if self._feeds is not None:
                try:
                    self._feeds.unsubscribe(name)
                except Exception:
                    pass
            if self._entries.get(name) is entry:
                self._entries.pop(name, None)
            entry.generation += 1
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
        return entry

    def poll(self) -> int:
        """Apply queued quote updates to engines on the calling thread."""
        self._sync_clock()
        if self._feeds is None:
            return 0
        return self._feeds.poll()

    def _sync_clock(self) -> None:
        if not self._auto_time:
            return
        value = time.time() * 1000.0
        self._time_ms = value
        for entry in list(self._entries.values()):
            try:
                if not entry.engine.released:
                    entry.engine.refresh_time(value)
            except RuntimeError:
                pass

    def refresh_time(self) -> float:
        """Update the automatic session clock and return milliseconds."""
        self._sync_clock()
        return self._time_ms

    def set_time(self, time_ms: float) -> None:
        """Update engine clocks for all active screens."""
        value = float(time_ms)
        if not math.isfinite(value):
            raise ValueError("time_ms must be finite")
        self._auto_time = False
        self._time_ms = value
        for entry in list(self._entries.values()):
            if not entry.engine.released:
                entry.engine.set_time(value)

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
        if self._feeds is not None:
            self._feeds.unsubscribe(name)
        entry.generation += 1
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
            "unsubscribed": self._feeds is not None,
        }

    def close(self) -> list[dict[str, Any]]:
        """Release all active screens and end the in-memory session state."""
        reports = [
            self.detach_screen(name, "close")
            for name in list(self._entries)
        ]
        self._selections.clear()
        self._asset_selections.clear()
        self._period_selections.clear()
        return reports
