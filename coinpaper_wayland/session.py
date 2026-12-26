"""Per-screen scene selection and screen lifecycle without an output backend."""

from __future__ import annotations

import copy
import math
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import shiboken6
from PySide6.QtCore import QCoreApplication, QEvent, QTimer
from PySide6.QtGui import QGuiApplication

from .engine import (
    DATA_STATUSES,
    RenderEngine,
    validate_city,
    validate_language,
    validate_scene,
)
from .feeds import QuoteService


AdapterFactory = Callable[[RenderEngine, Any, str], Any]
AUTO_CLOCK_INTERVAL_MS = 250
_UNSET = object()


class SessionRestoreError(RuntimeError):
    """Raised when restoring a settings snapshot is incomplete."""

    def __init__(self, errors: list[str]) -> None:
        self.errors = list(errors)
        super().__init__(
            "settings restore failed: " + "; ".join(self.errors)
        )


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
        track_screens: bool = False,
        language: str = "en",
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
        self._language = validate_language(language)
        self._auto_time = time_ms is None
        self._time_ms = (
            time.time() * 1000.0 if self._auto_time else float(time_ms)
        )
        if not math.isfinite(self._time_ms):
            raise ValueError("time_ms must be finite")
        self._selections: dict[str, str] = {}
        self._asset_selections: dict[str, str] = {}
        self._period_selections: dict[str, str] = {}
        self._city_selections: dict[str, dict[str, Any] | None] = {}
        self._entries: dict[str, ScreenEntry] = {}
        self._paused: dict[str, bool] = {}
        self._default_paused = False
        self._timer: QTimer | None = None
        self._track_screens = bool(track_screens)
        self._closed = False
        self._screen_connections: list[tuple[object, object]] = []
        self._reconciling = False
        self.screen_errors: list[dict[str, Any]] = []
        if self._track_screens:
            self.start_screen_tracking()

    @staticmethod
    def _screen_name(screen: Any) -> str:
        name = screen.name() if hasattr(screen, "name") else str(screen)
        if not isinstance(name, str):
            name = ""
        if not name:
            app = QGuiApplication.instance()
            platform = app.platformName() if app is not None else ""
            if platform in ("offscreen", "minimal"):
                name = "screen"
            else:
                raise ValueError("screen name must be a non-empty string")
        return name

    @staticmethod
    def _screen_valid(screen: Any) -> bool:
        if screen is None:
            return False
        try:
            return bool(shiboken6.isValid(screen))
        except (TypeError, RuntimeError):
            return True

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

    def city(self, name: str) -> dict[str, Any] | None:
        """Return the city record selected for a screen, including detached."""
        if not isinstance(name, str) or not name:
            raise ValueError("screen name must be a non-empty string")
        return self._city_selections.get(name, self._city)

    def select_city(
        self, name: str, city: dict[str, Any] | None
    ) -> dict[str, Any] | None:
        """Switch a screen's city in place or store it for a later attach."""
        if not isinstance(name, str) or not name:
            raise ValueError("screen name must be a non-empty string")
        validated = validate_city(city)
        previous = self.city(name)
        self._city_selections[name] = validated
        entry = self._entries.get(name)
        if entry is not None and not entry.engine.released:
            entry.engine.set_city(validated)
        return previous

    def set_defaults(
        self,
        *,
        scene: str | None = None,
        symbol: str | None = None,
        period: str | None = None,
        city: dict[str, Any] | None | object = _UNSET,
    ) -> None:
        """Update defaults used by new or unconfigured screens."""
        if scene is not None:
            self._default_scene = validate_scene(scene)
        if symbol is not None:
            self._symbol = (
                self._feeds.validate_symbol(symbol)
                if self._feeds is not None
                else str(symbol)
            )
        if period is not None:
            self._period = (
                self._feeds.validate_period(period)
                if self._feeds is not None
                else str(period)
            )
        if city is not _UNSET:
            self._city = validate_city(city)

    def set_language(self, language: str) -> str:
        """Switch the localized clock-hint language on active screens."""
        validated = validate_language(language)
        self._language = validated
        for entry in list(self._entries.values()):
            engine = entry.engine
            if engine.released:
                continue
            setter = getattr(engine, "set_language", None)
            if callable(setter):
                setter(validated)
        return validated

    def configure_monitor(
        self,
        name: str,
        *,
        scene: str | None = None,
        symbol: str | None = None,
        period: str | None = None,
        city: dict[str, Any] | None | object = _UNSET,
    ) -> None:
        """Apply one monitor's stored settings, active or detached."""
        if not isinstance(name, str) or not name:
            raise ValueError("screen name must be a non-empty string")
        if scene is not None:
            self.select_scene(name, scene)
        target_symbol = self.asset(name) if symbol is None else symbol
        target_period = self.period(name) if period is None else period
        if (target_symbol, target_period) != (
            self.asset(name),
            self.period(name),
        ):
            self._update_pair(name, target_symbol, target_period)
        if city is not _UNSET:
            self.select_city(name, city)

    def is_paused(self, name: str) -> bool:
        if not isinstance(name, str) or not name:
            raise ValueError("screen name must be a non-empty string")
        return self._paused.get(name, self._default_paused)

    def set_paused(self, name: str, paused: bool) -> None:
        """Pause or resume one screen without affecting other screens."""
        if not isinstance(name, str) or not name:
            raise ValueError("screen name must be a non-empty string")
        value = bool(paused)
        self._paused[name] = value
        entry = self._entries.get(name)
        if entry is not None and not entry.engine.released:
            if value:
                entry.engine.pause()
            else:
                entry.engine.resume()

    def pause(self, name: str) -> None:
        self.set_paused(name, True)

    def resume(self, name: str) -> None:
        self.set_paused(name, False)

    def pause_all(self) -> None:
        """Pause all current and future screens until resumed."""
        self._default_paused = True
        self._paused.clear()
        for entry in list(self._entries.values()):
            if not entry.engine.released:
                entry.engine.pause()

    def resume_all(self) -> None:
        """Resume all current and future screens."""
        self._default_paused = False
        self._paused.clear()
        for entry in list(self._entries.values()):
            if not entry.engine.released:
                entry.engine.resume()

    def any_paused(self) -> bool:
        if self._entries:
            return any(self.is_paused(name) for name in self._entries)
        return self._default_paused or any(self._paused.values())

    @property
    def default_paused(self) -> bool:
        return self._default_paused

    def settings_snapshot(self) -> dict[str, Any]:
        """Capture defaults, selections and active engine state for rollback."""
        active: dict[str, dict[str, Any]] = {}
        for name, entry in self._entries.items():
            engine = entry.engine
            raw_data = (
                engine.raw_data()
                if hasattr(engine, "raw_data")
                else None
            )
            data_state = (
                engine.state().get("data_state")
                if not engine.released
                else None
            )
            active[name] = {
                "scene": self.selection(name),
                "symbol": self.asset(name),
                "period": self.period(name),
                "city": copy.deepcopy(self.city(name)),
                "quote_key": entry.quote_key,
                "raw_data": raw_data,
                "data_state": data_state,
                "last_data_error": entry.last_data_error,
            }
        return {
            "defaults": {
                "scene": self._default_scene,
                "symbol": self._symbol,
                "period": self._period,
                "city": copy.deepcopy(self._city),
            },
            "selections": dict(self._selections),
            "asset_selections": dict(self._asset_selections),
            "period_selections": dict(self._period_selections),
            "city_selections": copy.deepcopy(self._city_selections),
            "paused": dict(self._paused),
            "default_paused": self._default_paused,
            "active": active,
        }

    def restore_settings_state(self, state: dict[str, Any]) -> None:
        """Restore state captured by settings_snapshot()."""
        defaults = state["defaults"]
        self._default_scene = validate_scene(defaults["scene"])
        self._symbol = str(defaults["symbol"])
        self._period = str(defaults["period"])
        self._city = copy.deepcopy(defaults["city"])
        self._selections = dict(state["selections"])
        self._asset_selections = dict(state["asset_selections"])
        self._period_selections = dict(state["period_selections"])
        self._city_selections = copy.deepcopy(state["city_selections"])
        self._paused = dict(state.get("paused", {}))
        self._default_paused = bool(state.get("default_paused", False))
        errors: list[str] = []
        for name, entry in list(self._entries.items()):
            old = state["active"].get(name)
            if old is None or entry.engine.released:
                continue
            try:
                entry.engine.set_scene(old["scene"])
            except Exception as error:
                errors.append(f"{name}: set_scene: {error}")
            try:
                entry.engine.set_city(copy.deepcopy(old["city"]))
            except Exception as error:
                errors.append(f"{name}: set_city: {error}")
            if (
                self._feeds is not None
                and entry.quote_key != (old["symbol"], old["period"])
            ):
                try:
                    self._bind_quote(entry)
                    self._feeds.poll()
                except Exception as error:
                    errors.append(f"{name}: rebind channel: {error}")
            if not entry.engine.released:
                if old["raw_data"] is not None:
                    try:
                        entry.engine.set_data(
                            old["raw_data"],
                            symbol=old["symbol"],
                            period=old["period"],
                        )
                    except Exception as error:
                        errors.append(f"{name}: restore quote: {error}")
                elif old["data_state"] in DATA_STATUSES:
                    try:
                        entry.engine.clear_data(old["data_state"])
                    except Exception as error:
                        errors.append(
                            f"{name}: restore data state: {error}"
                        )
            entry.last_data_error = old["last_data_error"]
            try:
                if self.is_paused(name):
                    entry.engine.pause()
                else:
                    entry.engine.resume()
            except Exception as error:
                errors.append(f"{name}: restore pause: {error}")
        if errors:
            raise SessionRestoreError(errors)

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
        if self._closed:
            raise RuntimeError("DisplaySession is closed")
        if not self._screen_valid(screen):
            raise RuntimeError("QScreen is not valid")
        try:
            name = self._screen_name(screen)
            size = screen.size()
            width = float(size.width())
            height = float(size.height())
        except (RuntimeError, AttributeError) as error:
            raise RuntimeError(f"QScreen is unavailable: {error}") from error
        if name in self._entries:
            raise ValueError(f"screen already attached: {name}")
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
            city=self.city(name),
            language=self._language,
        )
        if self.is_paused(name):
            engine.pause()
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
            try:
                engine.release()
            except Exception:
                pass
            try:
                QCoreApplication.sendPostedEvents(
                    None, QEvent.Type.DeferredDelete
                )
            except Exception:
                pass
            if not self._entries:
                self._stop_timer()
            raise
        self._ensure_timer()
        if self._timer is not None and not self._timer.isActive():
            self._timer.start()
        return entry

    def poll(self) -> int:
        """Apply queued quote updates to engines on the calling thread."""
        if self._closed:
            return 0
        if self._track_screens and not self._reconciling:
            try:
                self.reconcile_screens()
            except Exception as error:
                self.screen_errors.append(
                    {"action": "reconcile", "error": str(error)}
                )
        self._sync_clock()
        if self._feeds is None:
            return 0
        return self._feeds.poll()

    def _on_screens_changed(self, *_args) -> None:
        if not self._closed and self._track_screens and not self._reconciling:
            self.reconcile_screens()

    def start_screen_tracking(self) -> None:
        """Connect to Qt screen add/remove signals when available."""
        if self._closed:
            return
        self._track_screens = True
        if self._screen_connections:
            return
        app = QGuiApplication.instance()
        if app is None or not hasattr(app, "screenAdded"):
            return
        for signal in (app.screenAdded, app.screenRemoved):
            handler = self._on_screens_changed
            try:
                signal.connect(handler)
            except (RuntimeError, TypeError):
                continue
            self._screen_connections.append((signal, handler))
        if not self._reconciling:
            self.reconcile_screens()

    def stop_screen_tracking(self) -> None:
        self._track_screens = False
        for signal, handler in self._screen_connections:
            try:
                signal.disconnect(handler)
            except (RuntimeError, TypeError):
                pass
        self._screen_connections.clear()

    def reconcile_screens(
        self, screens: list[Any] | None = None
    ) -> dict[str, Any]:
        """Reconcile active engines with current QScreens and dismissals."""
        report: dict[str, Any] = {
            "detached": [],
            "attached": [],
            "errors": [],
        }
        if self._closed:
            return report
        if self._reconciling:
            return report
        if screens is None:
            app = QGuiApplication.instance()
            raw_screens = list(app.screens()) if app is not None else []
        else:
            raw_screens = list(screens)
        current: dict[str, Any] = {}
        for screen in raw_screens:
            if not self._screen_valid(screen):
                continue
            try:
                name = self._screen_name(screen)
            except (RuntimeError, ValueError):
                continue
            current[name] = screen
        self._reconciling = True
        try:
            for name in list(self._entries):
                entry = self._entries[name]
                candidate = current.get(name)
                reason = None
                if candidate is None:
                    reason = "screen_removed"
                elif not self._screen_valid(entry.screen):
                    reason = "screen_invalid"
                elif entry.screen is not candidate:
                    reason = "screen_replaced"
                elif getattr(entry.adapter, "dismissed", False):
                    reason = "dismissed"
                if reason is not None:
                    try:
                        report["detached"].append(
                            self.detach_screen(name, reason)
                        )
                    except Exception as error:
                        report["errors"].append(
                            {
                                "screen": name,
                                "action": "detach",
                                "error": str(error),
                            }
                        )
            for name, screen in current.items():
                if name in self._entries:
                    continue
                try:
                    self.attach_screen(screen)
                except Exception as error:
                    report["errors"].append(
                        {
                            "screen": name,
                            "action": "attach",
                            "error": str(error),
                        }
                    )
                else:
                    report["attached"].append(name)
        finally:
            self._reconciling = False
        return report

    def _on_timer(self) -> None:
        try:
            self.poll()
        except RuntimeError:
            pass

    def _ensure_timer(self) -> None:
        if not self._auto_time or self._timer is not None:
            return
        if QCoreApplication.instance() is None:
            return
        timer = QTimer()
        timer.setInterval(AUTO_CLOCK_INTERVAL_MS)
        timer.timeout.connect(self._on_timer)
        self._timer = timer

    def _stop_timer(self) -> None:
        timer = self._timer
        self._timer = None
        if timer is not None:
            timer.stop()
            timer.deleteLater()

    def _sync_clock(self) -> None:
        if not self._auto_time:
            return
        value = time.time() * 1000.0
        if value == self._time_ms:
            return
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
        self._stop_timer()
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
        if not self._entries:
            self._stop_timer()
        surface = entry.engine.surface
        entry.generation += 1
        errors: list[str] = []
        if self._feeds is not None:
            try:
                self._feeds.unsubscribe(name)
            except Exception as error:
                errors.append(f"unsubscribe: {error}")
        adapter = entry.adapter
        if adapter is not None:
            try:
                adapter.close()
            except Exception as error:
                errors.append(f"adapter.close: {error}")
        try:
            entry.engine.release()
        except Exception as error:
            errors.append(f"engine.release: {error}")
        finally:
            try:
                QCoreApplication.sendPostedEvents(
                    None, QEvent.Type.DeferredDelete
                )
            except Exception:
                pass
        adapter_closed = getattr(adapter, "closed", None)
        connection_cleared = getattr(
            adapter, "_screen_connection", None
        )
        surface_connections = getattr(
            adapter, "_surface_connections", None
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
            "errors": errors,
        }

    def close(self) -> list[dict[str, Any]]:
        """Release all active screens and end the in-memory session state."""
        if self._closed:
            return []
        self._stop_timer()
        self.stop_screen_tracking()
        self._closed = True
        reports = []
        for name in list(self._entries):
            try:
                reports.append(self.detach_screen(name, "close"))
            except Exception as error:
                reports.append(
                    {
                        "screen": name,
                        "reason": "close",
                        "detached": False,
                        "errors": [str(error)],
                    }
                )
        self._selections.clear()
        self._asset_selections.clear()
        self._period_selections.clear()
        self._city_selections.clear()
        self._paused.clear()
        self._default_paused = False
        return reports
