"""Adapter-independent Qt Quick render engine."""

from __future__ import annotations

import json
import math
import time
from pathlib import Path
from typing import Any

from PySide6.QtCore import QCoreApplication, QEvent, QUrl
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QJSEngine
from PySide6.QtQuick import QQuickView

HOST_QML = Path(__file__).resolve().parent / "qml" / "EngineHost.qml"
SCENES = ("Aurora", "Landscape", "Zen", "Terminal", "Blueprint")
OVERLAY_TEXTS = {
    "en": {
        "loading": "LOADING QUOTES...",
        "unavailable": "NO QUOTES AVAILABLE",
        "clock_hint": "CHECK THE SYSTEM DATE AND TIME",
    },
    "ru": {
        "loading": "ЗАГРУЗКА КОТИРОВОК...",
        "unavailable": "НЕТ КОТИРОВОК",
        "clock_hint": "ПРОВЕРЬТЕ ДАТУ И ВРЕМЯ НА КОМПЬЮТЕРЕ",
    },
}
CLOCK_HINTS = {
    language: texts["clock_hint"]
    for language, texts in OVERLAY_TEXTS.items()
}
DATA_STATUSES = ("loading", "unavailable", "clock_skew")


def _positive(value: float, name: str) -> float:
    number = float(value)
    if not math.isfinite(number) or number <= 0:
        raise ValueError(f"{name} must be a positive finite number")
    return number


def validate_scene(scene: str) -> str:
    """Validate a Core scene name and return it unchanged."""
    if not isinstance(scene, str) or scene not in SCENES:
        raise ValueError(
            f"scene must be one of {', '.join(SCENES)}; got {scene!r}"
        )
    return scene


def validate_language(language: str) -> str:
    """Validate a resolved UI language code for the clock hint."""
    if not isinstance(language, str) or language not in CLOCK_HINTS:
        raise ValueError(
            "language must be one of "
            f"{', '.join(CLOCK_HINTS)}; got {language!r}"
        )
    return language


def validate_city(city: dict[str, Any] | None) -> dict[str, Any] | None:
    if city is None:
        return None
    if not isinstance(city, dict):
        raise TypeError("city must be a dict or None")
    for key in ("lat", "lon"):
        if key in city:
            number = float(city[key])
            if not math.isfinite(number):
                raise ValueError(f"city.{key} must be finite")
    return dict(city)


class RenderEngine:
    """Load Core Stage.qml, feed data/time/size/scale and expose a render surface."""

    def __init__(
        self,
        core_dir: Path,
        *,
        scene: str = "Aurora",
        width: float = 480,
        height: float = 270,
        scale: float = 1.0,
        time_ms: float | None = None,
        city: dict[str, Any] | None = None,
        language: str = "en",
    ) -> None:
        if QGuiApplication.instance() is None:
            raise RuntimeError("RenderEngine requires QGuiApplication")
        core_dir = Path(core_dir)
        for name in ("Stage.qml", "Market.js", "assets.json"):
            if not (core_dir / name).is_file():
                raise FileNotFoundError(f"Core file missing: {core_dir / name}")

        self._core_dir = core_dir
        self._scene = validate_scene(scene)
        self._width = _positive(width, "width")
        self._height = _positive(height, "height")
        self._scale = _positive(scale, "scale")
        self._city = validate_city(city)
        self._language = validate_language(language)
        self._auto_time = time_ms is None
        self._time_ms = (
            time.time() * 1000.0 if self._auto_time else float(time_ms)
        )
        if not math.isfinite(self._time_ms):
            raise ValueError("time_ms must be finite")
        self._paused = False
        self._released = False
        self._quote: dict[str, Any] | None = None
        self._quote_raw: str | None = None
        self._data_state = "loading"
        self._js = None
        self._read_quote = None
        self._view = None
        self._host = None
        self._stage = None

        assets = json.loads((core_dir / "assets.json").read_text(encoding="utf-8"))
        self._decimals = {
            str(symbol): int(asset["decimals"])
            for symbol, asset in assets.items()
            if isinstance(asset, dict) and isinstance(asset.get("decimals"), int)
        }

        try:
            self._js = QJSEngine()
            self._read_quote = self._load_market(core_dir / "Market.js")

            view = QQuickView()
            self._view = view
            view.setResizeMode(QQuickView.SizeViewToRootObject)
            view.setSource(QUrl.fromLocalFile(str(HOST_QML)))
            if view.status() == QQuickView.Error:
                errors = "; ".join(
                    error.toString() for error in view.errors()
                )
                raise RuntimeError(f"Engine host failed to load: {errors}")
            self._host = view.rootObject()
            if self._host is None:
                raise RuntimeError("Engine host has no root item")
            self._host.setProperty("dataState", self._data_state)
            self._apply_language_texts()

            self._host.setProperty("logicalWidth", self._width)
            self._host.setProperty("logicalHeight", self._height)
            self._host.setProperty("outputScale", self._scale)
            self._host.setProperty(
                "sceneSource",
                QUrl.fromLocalFile(str(core_dir / "Stage.qml")),
            )
            stage = self._host.property("stageItem")
            if stage is None:
                QCoreApplication.processEvents()
                stage = self._host.property("stageItem")
            if stage is None:
                raise RuntimeError("Core Stage.qml did not load")
            self._stage = stage
            self._stage.setProperty("mode", self._scene)
            self._stage.setProperty("now", self._time_ms)
            self._stage.setProperty("motion", True)
            self._stage.setProperty("suspended", False)
            if self._city is not None:
                self._stage.setProperty("city", self._city)
        except Exception:
            self._dispose_resources(process_delete=True)
            raise

    def _load_market(self, path: Path):
        source = path.read_text(encoding="utf-8")
        lines = source.splitlines(keepends=True)
        if lines and lines[0].lstrip().startswith(".pragma library"):
            lines = lines[1:]
        wrapped = (
            "(function(){\n"
            + "".join(lines)
            + "\nreturn {read: read, assets: assets};\n})()"
        )
        market = self._js.evaluate(wrapped)
        if market.isError():
            raise RuntimeError(f"Core Market.js failed to evaluate: {market.toString()}")
        self._js.globalObject().setProperty("Market", market)
        reader = self._js.evaluate(
            "(function(raw, now, symbol, decimals, period) {"
            " return Market.read(raw, now, symbol, decimals, period); })"
        )
        if reader.isError():
            raise RuntimeError(f"Market reader failed: {reader.toString()}")
        return reader

    def _require_active(self) -> None:
        if self._released or self._stage is None:
            raise RuntimeError("RenderEngine has been released")

    def _sync_auto_time(self) -> None:
        if not self._auto_time or self._released or self._stage is None:
            return
        self._apply_auto_time(time.time() * 1000.0)

    def _apply_auto_time(self, value: float) -> None:
        self._time_ms = value
        self._stage.setProperty("now", value)

    def refresh_time(self, time_ms: float | None = None) -> float:
        """Update the automatic wall clock once and return milliseconds."""
        self._require_active()
        if self._auto_time:
            value = (
                time.time() * 1000.0
                if time_ms is None
                else float(time_ms)
            )
            if not math.isfinite(value):
                raise ValueError("time_ms must be finite")
            self._apply_auto_time(value)
        return self._time_ms

    @property
    def released(self) -> bool:
        return self._released

    @property
    def has_quote(self) -> bool:
        return self._quote is not None

    def raw_data(self) -> str | None:
        """Return the last accepted raw snapshot for rollback diagnostics."""
        return self._quote_raw

    def _apply_data_state(self, state: str) -> None:
        self._data_state = state
        if self._host is not None:
            self._host.setProperty("dataState", state)

    @property
    def surface(self) -> QQuickView | None:
        """Qt Quick surface for the display adapter; None after release."""
        return self._view

    def set_scene(self, scene: str) -> None:
        self._require_active()
        validated = validate_scene(scene)
        self._scene = validated
        self._stage.setProperty("mode", validated)

    def set_city(self, city: dict[str, Any] | None) -> None:
        """Apply a Core city record to scenes that use local astronomy."""
        self._require_active()
        validated = validate_city(city)
        self._city = validated
        self._stage.setProperty("city", validated)

    def set_language(self, language: str) -> None:
        """Switch the localized overlay and clock-hint language."""
        self._require_active()
        validated = validate_language(language)
        self._language = validated
        self._apply_language_texts()

    def _apply_language_texts(self) -> None:
        if self._host is not None:
            texts = OVERLAY_TEXTS[self._language]
            self._host.setProperty("loadingText", texts["loading"])
            self._host.setProperty(
                "noQuotesText", texts["unavailable"]
            )
            self._host.setProperty(
                "clockHint", texts["clock_hint"]
            )

    def set_data(self, raw_json: str | dict[str, Any], *, symbol: str = "BTC",
                 period: str = "24H") -> None:
        """Normalize snapshot data through Core Market.js and pass it to Stage."""
        self._require_active()
        self._sync_auto_time()
        if isinstance(raw_json, dict):
            raw = json.dumps(raw_json, separators=(",", ":"))
        elif isinstance(raw_json, str):
            raw = raw_json
        else:
            raise TypeError("raw_json must be a JSON string or dict")
        if symbol not in self._decimals:
            raise ValueError(f"unknown Core asset: {symbol}")
        js = self._js
        value = self._read_quote.call([
            js.toScriptValue(raw),
            js.toScriptValue(self._time_ms / 1000.0),
            js.toScriptValue(symbol),
            js.toScriptValue(self._decimals[symbol]),
            js.toScriptValue(period),
        ])
        if value.isError():
            raise ValueError(f"Core Market.read failed: {value.toString()}")
        if value.isNull() or value.isUndefined():
            raise ValueError("Core Market.read rejected snapshot data")
        quote = value.toVariant()
        if not isinstance(quote, dict):
            raise ValueError("Core Market.read returned an unexpected quote")
        self._quote = quote
        self._quote_raw = raw
        self._stage.setProperty("quote", quote)
        self._apply_data_state("ready")

    def clear_data(self, status: str = "loading") -> None:
        """Remove the current quote while keeping the scene surface alive."""
        self._require_active()
        if status not in DATA_STATUSES:
            raise ValueError(
                "status must be one of "
                + ", ".join(repr(item) for item in DATA_STATUSES)
            )
        self._quote = None
        self._quote_raw = None
        self._stage.setProperty("quote", None)
        self._apply_data_state(status)

    def set_data_status(self, status: str) -> None:
        """Show pending/unavailable state without hiding a valid quote."""
        self._require_active()
        if status not in DATA_STATUSES:
            raise ValueError(
                "status must be one of "
                + ", ".join(repr(item) for item in DATA_STATUSES)
            )
        if self._quote is not None:
            return
        self._apply_data_state(status)

    def set_time(self, time_ms: float) -> None:
        self._require_active()
        value = float(time_ms)
        if not math.isfinite(value):
            raise ValueError("time_ms must be finite")
        self._auto_time = False
        self._time_ms = value
        self._stage.setProperty("now", value)

    def resize(self, width: float, height: float, scale: float = 1.0) -> None:
        self._require_active()
        self._width = _positive(width, "width")
        self._height = _positive(height, "height")
        self._scale = _positive(scale, "scale")
        self._host.setProperty("logicalWidth", self._width)
        self._host.setProperty("logicalHeight", self._height)
        self._host.setProperty("outputScale", self._scale)
        self._view.resize(
            int(round(self._width * self._scale)),
            int(round(self._height * self._scale)),
        )

    def pause(self) -> None:
        self._require_active()
        self._paused = True
        self._stage.setProperty("suspended", True)

    def resume(self) -> None:
        self._require_active()
        self._paused = False
        self._stage.setProperty("suspended", False)

    def state(self) -> dict[str, Any]:
        """Return observable scene and geometry values for checks/adapters."""
        if self._released or self._stage is None:
            return {"released": True, "paused": self._paused}
        stage = self._stage
        front = stage.property("front")
        front_item = None
        if front is not None and hasattr(front, "property"):
            try:
                front_item = front.property("item")
            except RuntimeError:
                front_item = None
        shader_ready = False
        opacity = 0.0
        stale = False
        if front_item is not None and hasattr(front_item, "property"):
            try:
                shader_ready = bool(front_item.property("ready"))
                opacity = float(front_item.property("opacity"))
                stale = bool(front_item.property("stale"))
            except RuntimeError:
                pass
        quote = self._quote or {}
        view = self._view
        return {
            "released": False,
            "paused": self._paused,
            "scene": str(stage.property("displayed")),
            "loaded": int(stage.property("loaded")),
            "animate": bool(stage.property("animate")),
            "changing": bool(stage.property("changing")),
            "now": float(stage.property("now")),
            "scene_time": float(stage.property("sceneTime")),
            "shader_ready": shader_ready,
            "shader_opacity": opacity,
            "symbol": quote.get("symbol"),
            "period": quote.get("period"),
            "price": quote.get("price"),
            "exchange": quote.get("exchange"),
            "quote_end": quote.get("end"),
            "stale": stale,
            "data_state": self._data_state,
            "clock_skew": self._data_state == "clock_skew",
            "clock_hint": CLOCK_HINTS[self._language],
            "has_quote": self._quote is not None,
            "city": (self._city or {}).get("name"),
            "logical_width": float(stage.property("width")),
            "logical_height": float(stage.property("height")),
            "output_scale": self._scale,
            "surface_width": int(view.width()) if view is not None else 0,
            "surface_height": int(view.height()) if view is not None else 0,
        }

    def current_scene_item(self):
        """Return the front scene item for resource-release diagnostics."""
        self._require_active()
        front = self._stage.property("front")
        if front is None or not hasattr(front, "property"):
            return None
        try:
            return front.property("item")
        except RuntimeError:
            return None

    def release(self) -> None:
        """Stop rendering, unload the scene and schedule surface deletion."""
        if self._released:
            return
        self._paused = True
        stage = self._stage
        if stage is not None:
            try:
                stage.setProperty("suspended", True)
                stage.setProperty("quote", None)
            except RuntimeError:
                pass
        self._dispose_resources(process_delete=True)

    def _dispose_resources(self, *, process_delete: bool) -> None:
        view = self._view
        self._view = None
        self._host = None
        self._stage = None
        self._quote = None
        self._quote_raw = None
        self._read_quote = None
        self._js = None
        self._decimals = {}
        self._city = None
        self._released = True
        if view is not None:
            try:
                view.close()
                view.setSource(QUrl())
                view.deleteLater()
            except RuntimeError:
                pass
        if (
            process_delete
            and QCoreApplication.instance() is not None
        ):
            QCoreApplication.sendPostedEvents(
                None, QEvent.Type.DeferredDelete
            )
