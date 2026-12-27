#!/usr/bin/env python3
"""W6.2 long-run memory and resource soak check with deterministic quotes."""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import html
import json
import math
import os
import shutil
import statistics
import subprocess
import sys
import tempfile
import threading
import time
import traceback
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QSG_RHI_BACKEND", "opengl")
os.environ.setdefault("LIBGL_ALWAYS_SOFTWARE", "1")

import PySide6
from PySide6.QtCore import QSize, QTimer, Qt, qInstallMessageHandler, qVersion
from PySide6.QtGui import QGuiApplication

from coinpaper_wayland.adapters.offscreen import OffscreenAdapter
from coinpaper_wayland.application import WallpaperRuntime
from coinpaper_wayland.core import (
    CORE_COMMIT,
    CORE_TAG,
    CoreExportError,
    export_core,
)
from coinpaper_wayland.engine import SCENES
from coinpaper_wayland.feeds import QuoteService

SIM_SCRIPT = PROJECT_ROOT / "tests" / "sim_quotes.py"
BASE_TIME = 1720774800
SCREEN_SIZE = QSize(320, 180)
OK_EXCHANGES = {
    "Coinbase": "ok",
    "Kraken": "ok",
    "Bitstamp": "ok",
}
ASSETS = ("BTC", "ETH", "SOL")
PERIODS = ("1H", "24H", "7D", "30D")
PAIRS = [(symbol, period) for symbol in ASSETS for period in PERIODS]
CHURN_PAIRS = [
    ("SOL", "1H"),
    ("ETH", "7D"),
    ("BTC", "30D"),
    ("ETH", "30D"),
    ("SOL", "30D"),
    ("BTC", "7D"),
]
PHASE_WEIGHTS = [
    ("warmup", 120.0),
    ("single_scene", 240.0),
    ("all_scenes", 300.0),
    ("multi_screen", 300.0),
    ("asset_period", 300.0),
    ("pause_resume", 180.0),
    ("screen_churn", 180.0),
    ("final_release", 180.0),
]
CLK_TCK = os.sysconf("SC_CLK_TCK")
_WORKER_MESSAGES: list[str] = []


def _phase_bounds(duration: float) -> list[tuple[str, float, float]]:
    total = sum(weight for _name, weight in PHASE_WEIGHTS)
    bounds: list[tuple[str, float, float]] = []
    cursor = 0.0
    cumulative = 0.0
    for index, (name, weight) in enumerate(PHASE_WEIGHTS):
        cumulative += weight
        if index == len(PHASE_WEIGHTS) - 1:
            end = float(duration)
        else:
            end = round(float(duration) * cumulative / total, 3)
        if end <= cursor:
            end = min(float(duration), cursor + 0.001)
        bounds.append((name, cursor, end))
        cursor = end
    return bounds


def _worker_message_handler(mode, context, message) -> None:
    line = f"{mode}: {message}"
    _WORKER_MESSAGES.append(line)
    print(f"QT {line}", file=sys.stderr, flush=True)


def _thread_names() -> list[str]:
    return sorted(thread.name for thread in threading.enumerate())


def _channel_threads(names: list[str] | None = None) -> list[str]:
    names = _thread_names() if names is None else names
    return [
        name
        for name in names
        if name.startswith("coinpaper-quote-")
        and name != "coinpaper-quote-reaper"
    ]


class SimControl:
    def __init__(self, directory: Path) -> None:
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)
        self.control = self.directory / "control.json"

    def write(
        self,
        *,
        now: int,
        delay: float = 0.0,
        exchanges: dict[str, str] | None = None,
    ) -> None:
        payload = {
            "now": int(now),
            "delay": float(delay),
            "exchanges": dict(exchanges or OK_EXCHANGES),
        }
        temporary = self.control.with_name("control.json.tmp")
        temporary.write_text(
            json.dumps(payload, separators=(",", ":")) + "\n",
            encoding="utf-8",
        )
        os.replace(temporary, self.control)


def _sim_builder(core_dir: Path, sim_dir: Path):
    def build(symbol: str, period: str, cache_dir: Path) -> list[str]:
        return [
            sys.executable,
            "-B",
            str(SIM_SCRIPT),
            "--core-dir",
            str(core_dir),
            "--cache-dir",
            str(cache_dir),
            "--sim-dir",
            str(sim_dir),
            symbol,
            period,
        ]

    return build


def _graphics_api_name(api: Any) -> str | None:
    if api is None:
        return None
    name = getattr(api, "name", None)
    if isinstance(name, str) and name:
        return name
    text = str(api)
    if "." in text:
        text = text.rsplit(".", 1)[-1]
    return text or None


WINDOW_RENDER_NOTE = (
    "Measured from the application window renderer interface; "
    "required for render_mode_confirmed"
)
GL_PROBE_NOTE = (
    "Separate diagnostic QOpenGLContext probe; its GL_RENDERER does "
    "not confirm the renderer used by the application window"
)


def _window_render_confirmed(
    worker_done: dict[str, Any],
) -> bool:
    window = worker_done.get("window_render")
    if not isinstance(window, dict):
        return False
    api = window.get("graphics_api")
    return bool(
        window.get("confirmed") is True
        and isinstance(api, str)
        and api
        and api != "Unknown"
    )


def _render_subtitle(
    requested: dict[str, Any],
    window: dict[str, Any],
    gl_context_probe: dict[str, Any],
) -> str:
    probe_renderer = (
        gl_context_probe.get("renderer")
        if gl_context_probe.get("available")
        else None
    )
    return (
        "requested "
        f"QPA={requested.get('qt_qpa_platform') or 'n/a'}, "
        "QSG_RHI_BACKEND="
        f"{requested.get('qsg_rhi_backend') or 'n/a'}, "
        "LIBGL_ALWAYS_SOFTWARE="
        f"{requested.get('libgl_always_software') or 'n/a'}; "
        f"window QPA={window.get('actual_qpa') or 'n/a'}, "
        f"graphicsApi={window.get('graphics_api') or 'not measured'}; "
        "separate diagnostic GL context (not window backend): "
        f"GL_RENDERER={probe_renderer or 'not available'}"
    )


def _probe_gl_renderer() -> dict[str, Any]:
    """Attempt a real GL context query; never assume a renderer string."""
    result: dict[str, Any] = {
        "attempted": True,
        "available": False,
        "vendor": None,
        "renderer": None,
        "version": None,
        "error": None,
        "diagnostic_only": True,
        "note": GL_PROBE_NOTE,
    }
    context = None
    surface = None
    try:
        from PySide6.QtGui import QOffscreenSurface, QOpenGLContext

        context = QOpenGLContext()
        if not context.create():
            result["error"] = "QOpenGLContext.create() failed"
            return result
        surface = QOffscreenSurface()
        surface.setFormat(context.format())
        surface.create()
        if not surface.isValid():
            result["error"] = "QOffscreenSurface is invalid"
            return result
        if not context.makeCurrent(surface):
            result["error"] = "QOpenGLContext.makeCurrent() failed"
            return result
        try:
            import ctypes

            library = None
            for name in ("libGL.so.1", "libGL.so"):
                try:
                    library = ctypes.CDLL(name)
                    break
                except OSError:
                    continue
            if library is None:
                result["error"] = "libGL.so is unavailable"
                return result
            library.glGetString.restype = ctypes.c_char_p
            library.glGetString.argtypes = [ctypes.c_uint]

            def get_string(code: int) -> str | None:
                raw = library.glGetString(code)
                return (
                    raw.decode("utf-8", "replace")
                    if raw
                    else None
                )

            result["vendor"] = get_string(0x1F00)
            result["renderer"] = get_string(0x1F01)
            result["version"] = get_string(0x1F02)
            result["available"] = bool(result["renderer"])
            if not result["available"]:
                result["error"] = (
                    "glGetString(GL_RENDERER) returned empty value"
                )
        finally:
            context.doneCurrent()
    except Exception as error:
        result["error"] = repr(error)
    return result


class FakeScreen:
    def __init__(self, name: str, size: QSize = SCREEN_SIZE) -> None:
        self._name = name
        self._size = size

    def name(self) -> str:
        return self._name

    def size(self) -> QSize:
        return self._size


class Heartbeat:
    """Measures main-thread event-loop gaps."""

    def __init__(self, interval_ms: int = 50) -> None:
        self.timer = QTimer()
        self.timer.setTimerType(Qt.TimerType.PreciseTimer)
        self.timer.setInterval(interval_ms)
        self.timer.timeout.connect(self._tick)
        self._last = time.monotonic()
        self._gaps: list[float] = []

    def start(self) -> None:
        self.reset()
        self.timer.start()

    def stop(self) -> None:
        self.timer.stop()

    def reset(self) -> None:
        self._last = time.monotonic()
        self._gaps.clear()

    def _tick(self) -> None:
        now = time.monotonic()
        self._gaps.append((now - self._last) * 1000.0)
        self._last = now

    def drain(self) -> list[float]:
        gaps = self._gaps
        self._gaps = []
        return gaps


class SoakWorker:
    def __init__(self, app: QGuiApplication, args, start: float) -> None:
        self.app = app
        self.args = args
        self.start = start
        self.duration = float(args.duration)
        self.refresh_interval = float(args.refresh_interval)
        self.core_dir = Path(args.core_dir).resolve()
        self.sim_dir = Path(args.sim_dir)
        self.control = SimControl(self.sim_dir)
        self.profile = Path(args.profile)
        self.cache_dir = Path(args.cache_dir)
        self.phase_bounds = _phase_bounds(self.duration)
        self.current_phase: str | None = None
        self.phase_start = 0.0
        self.phase_end = 0.0
        self.phase_data: dict[str, Any] = {}
        self.events_count = 0
        self.done_emitted = False
        self.runtime_closed = False
        self.close_ms: float | None = None
        self.frames_total = 0
        self.frames_by_screen: dict[str, int] = {}
        self.frame_handlers: dict[str, Any] = {}
        self.control_now = BASE_TIME
        self.last_state_time: float | None = None
        self.last_frames_total = 0
        self.heartbeat = Heartbeat(50)
        self.heartbeat_max_1s = 0.0
        self.heartbeat_max_total = 0.0
        self.heartbeat_ticks = 0
        self.poll_max_window = 0.0
        self.poll_max_1s = 0.0
        self.poll_max_total = 0.0
        self.runtime: WallpaperRuntime | None = None
        self.session: Any = None
        self.service: QuoteService | None = None
        self.poll_timer: QTimer | None = None
        self.state_timer: QTimer | None = None
        self.timeline_timer: QTimer | None = None
        self.render_requested = {
            "qt_qpa_platform": os.environ.get("QT_QPA_PLATFORM"),
            "qsg_rhi_backend": os.environ.get("QSG_RHI_BACKEND"),
            "libgl_always_software": os.environ.get(
                "LIBGL_ALWAYS_SOFTWARE"
            ),
            "qt_quick_backend": os.environ.get("QT_QUICK_BACKEND"),
            "qt_opengl": os.environ.get("QT_OPENGL"),
        }
        self.actual_qpa = app.platformName()
        self.graphics_api: str | None = None
        self.graphics_api_raw: str | None = None
        self.gl_probe: dict[str, Any] = {
            "attempted": False,
            "available": False,
            "vendor": None,
            "renderer": None,
            "version": None,
            "error": None,
            "diagnostic_only": True,
            "note": GL_PROBE_NOTE,
        }
        self.gl_probe_attempted = False
        self.render_mode_emitted = False

    def now(self) -> float:
        return time.monotonic() - self.start

    def emit(self, event: str, **fields: Any) -> None:
        self.events_count += 1
        payload = {
            "kind": "event",
            "t": round(self.now(), 3),
            "phase": self.current_phase,
            "event": event,
            **fields,
        }
        print(
            "W6.2_EVENT "
            + json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
            flush=True,
        )

    def hook_frames(self, name: str, engine) -> bool:
        surface = engine.surface
        if surface is None:
            return False

        def on_frame() -> None:
            self.frames_total += 1
            self.frames_by_screen[name] = (
                self.frames_by_screen.get(name, 0) + 1
            )

        try:
            surface.frameSwapped.connect(on_frame)
        except Exception:
            return False
        self.frame_handlers[name] = on_frame
        return True

    def capture_render_mode(self) -> None:
        if self.render_mode_emitted:
            return
        api_name = None
        api_raw = None
        if self.session is not None and not self.runtime_closed:
            for name in self.session.active_names():
                entry = self.session.entry(name)
                if entry is None or entry.engine.released:
                    continue
                surface = entry.engine.surface
                if surface is None:
                    continue
                try:
                    interface = surface.rendererInterface()
                    api = (
                        interface.graphicsApi()
                        if interface is not None
                        else None
                    )
                    api_name = _graphics_api_name(api)
                    api_raw = (
                        str(api) if api is not None else None
                    )
                except Exception as error:
                    self.gl_probe["error"] = (
                        f"rendererInterface: {error!r}"
                    )
                break
        if not api_name or api_name == "Unknown":
            return
        self.graphics_api = api_name
        self.graphics_api_raw = api_raw
        if not self.gl_probe_attempted:
            self.gl_probe_attempted = True
            self.gl_probe = _probe_gl_renderer()
        self.render_mode_emitted = True
        window_render = {
            "actual_qpa": self.actual_qpa,
            "graphics_api": self.graphics_api,
            "graphics_api_raw": self.graphics_api_raw,
            "confirmed": bool(
                self.graphics_api
                and self.graphics_api != "Unknown"
            ),
            "note": WINDOW_RENDER_NOTE,
        }
        gl_context_probe = {
            **self.gl_probe,
            "diagnostic_only": True,
            "note": GL_PROBE_NOTE,
        }
        self.emit(
            "render_mode",
            requested=self.render_requested,
            window_render=window_render,
            gl_context_probe=gl_context_probe,
        )

    def setup(self) -> None:
        self.service = QuoteService(
            self.core_dir,
            cache_dir=self.cache_dir,
            refresh_interval=self.refresh_interval,
            command_builder=_sim_builder(
                self.core_dir, self.sim_dir
            ),
            fetch_timeout=8.0,
            stop_grace=0.2,
            shutdown_timeout=2.0,
            python=sys.executable,
        )
        self.runtime = WallpaperRuntime(
            self.core_dir,
            adapter_factory=lambda engine, screen, name: OffscreenAdapter(
                engine
            ),
            settings_path=(
                self.profile
                / "config"
                / "coinpaper-wayland"
                / "settings.json"
            ),
            env=os.environ.copy(),
            feeds=self.service,
            app=self.app,
            enable_tray=False,
        )
        self.session = self.runtime.session
        self.session.stop_screen_tracking()
        for old in list(self.session.active_names()):
            self.session.detach_screen(old, "replace_with_virtual")
        self.session.set_time(BASE_TIME * 1000)
        entry = self.session.attach_screen(
            FakeScreen("screen", SCREEN_SIZE)
        )
        hooked = self.hook_frames("screen", entry.engine)
        self.control.write(
            now=BASE_TIME, delay=0.0, exchanges=OK_EXCHANGES
        )
        self.control_now = BASE_TIME
        self.heartbeat.start()
        self.poll_timer = QTimer()
        self.poll_timer.setInterval(100)
        self.poll_timer.timeout.connect(self.poll_tick)
        self.state_timer = QTimer()
        self.state_timer.setInterval(1000)
        self.state_timer.timeout.connect(self.state_tick)
        self.timeline_timer = QTimer()
        self.timeline_timer.setInterval(50)
        self.timeline_timer.timeout.connect(self.timeline_tick)
        self.emit(
            "worker_ready",
            duration_s=self.duration,
            refresh_interval_s=self.refresh_interval,
            screen_size=[SCREEN_SIZE.width(), SCREEN_SIZE.height()],
            phase_bounds=[
                {
                    "phase": name,
                    "start_s": round(start, 3),
                    "end_s": round(end, 3),
                }
                for name, start, end in self.phase_bounds
            ],
            initial_frames_hooked=hooked,
            scenes=list(SCENES),
            render_requested=self.render_requested,
            actual_qpa=self.actual_qpa,
        )
        self.poll_timer.start()
        self.state_timer.start()
        self.timeline_timer.start()
        self.timeline_tick()
        self.state_tick()

    def cleanup(self) -> None:
        for timer in (
            self.timeline_timer,
            self.state_timer,
            self.poll_timer,
        ):
            if timer is not None:
                timer.stop()
        self.heartbeat.stop()
        if self.runtime is not None and not self.runtime_closed:
            try:
                self.runtime.close()
            except Exception:
                pass
            self.runtime_closed = True

    def update_control(self, elapsed: float) -> None:
        bucket_now = BASE_TIME + (int(max(0.0, elapsed)) // 60) * 60
        if bucket_now != self.control_now:
            self.control.write(
                now=bucket_now, delay=0.0, exchanges=OK_EXCHANGES
            )
            self.control_now = bucket_now

    def poll_tick(self) -> None:
        if self.runtime_closed or self.session is None:
            return
        started = time.monotonic()
        try:
            self.session.set_time(
                int((BASE_TIME + self.now()) * 1000)
            )
            self.session.poll()
            if not self.runtime_closed:
                for name in self.session.active_names():
                    if self.session.is_paused(name):
                        continue
                    entry = self.session.entry(name)
                    if (
                        entry is not None
                        and entry.engine.surface is not None
                    ):
                        entry.engine.surface.update()
        except Exception as error:
            self.emit("poll_error", error=repr(error))
        elapsed_ms = (time.monotonic() - started) * 1000.0
        self.poll_max_window = max(self.poll_max_window, elapsed_ms)
        self.poll_max_total = max(self.poll_max_total, elapsed_ms)

    def state_tick(self) -> None:
        elapsed = self.now()
        self.update_control(elapsed)
        gaps = self.heartbeat.drain()
        if gaps:
            self.heartbeat_max_1s = max(gaps)
            self.heartbeat_max_total = max(
                self.heartbeat_max_total, self.heartbeat_max_1s
            )
            self.heartbeat_ticks += len(gaps)
        else:
            self.heartbeat_max_1s = 0.0
        self.poll_max_1s = self.poll_max_window
        self.poll_max_window = 0.0
        self.poll_max_total = max(
            self.poll_max_total, self.poll_max_1s
        )
        screens: dict[str, Any] = {}
        if not self.runtime_closed and self.session is not None:
            for name in self.session.active_names():
                entry = self.session.entry(name)
                if entry is None or entry.engine.released:
                    continue
                state = entry.engine.state()
                screens[name] = {
                    "scene": self.session.selection(name),
                    "displayed_scene": state.get("scene"),
                    "symbol": self.session.asset(name),
                    "period": self.session.period(name),
                    "paused": self.session.is_paused(name),
                    "loaded": state.get("loaded"),
                    "data_state": state.get("data_state"),
                    "has_quote": state.get("has_quote"),
                    "price": state.get("price"),
                    "quote_end": state.get("quote_end"),
                    "stale": state.get("stale"),
                    "animate": state.get("animate"),
                }
        channels = (
            self.service.active_channels()
            if self.service is not None
            else []
        )
        python_threads = _thread_names()
        frames_delta = self.frames_total - self.last_frames_total
        if self.last_state_time is None:
            interval = max(elapsed, 0.001)
        else:
            interval = max(elapsed - self.last_state_time, 0.001)
        self.last_state_time = elapsed
        self.last_frames_total = self.frames_total
        self.capture_render_mode()
        payload = {
            "kind": "state",
            "elapsed_s": round(elapsed, 3),
            "wall_utc": dt.datetime.now(dt.timezone.utc).isoformat(
                timespec="seconds"
            ),
            "phase": self.current_phase,
            "phase_elapsed_s": round(
                max(0.0, elapsed - self.phase_start), 3
            ),
            "runtime_closed": self.runtime_closed,
            "screens_count": len(screens),
            "screens": screens,
            "active_channels": channels,
            "channel_count": len(channels),
            "python_threads": python_threads,
            "channel_threads": _channel_threads(python_threads),
            "reaper_alive": "coinpaper-quote-reaper" in python_threads,
            "frames_total": self.frames_total,
            "frames_delta": frames_delta,
            "fps": round(frames_delta / interval, 2),
            "heartbeat_max_1s_ms": round(self.heartbeat_max_1s, 2),
            "heartbeat_max_total_ms": round(
                self.heartbeat_max_total, 2
            ),
            "heartbeat_ticks": self.heartbeat_ticks,
            "poll_max_1s_ms": round(self.poll_max_1s, 2),
            "poll_max_total_ms": round(self.poll_max_total, 2),
            "sim_control_now": self.control_now,
        }
        print(
            "W6.2_STATE "
            + json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
            flush=True,
        )

    def attach_new_screen(
        self,
        name: str,
        scene: str,
        symbol: str,
        period: str,
        reason: str,
    ) -> None:
        started = time.monotonic()
        self.session.select_scene(name, scene)
        self.session.select_pair(name, symbol, period)
        entry = self.session.attach_screen(FakeScreen(name, SCREEN_SIZE))
        elapsed_ms = (time.monotonic() - started) * 1000.0
        hooked = self.hook_frames(name, entry.engine)
        self.emit(
            "screen_attach",
            screen=name,
            scene=scene,
            symbol=symbol,
            period=period,
            reason=reason,
            duration_ms=round(elapsed_ms, 2),
            frame_hook=hooked,
            screens=self.session.active_names(),
            active_channels=self.service.active_channels(),
        )

    def detach_screen(self, name: str, reason: str) -> dict[str, Any]:
        started = time.monotonic()
        report = self.session.detach_screen(name, reason)
        elapsed_ms = (time.monotonic() - started) * 1000.0
        self.frame_handlers.pop(name, None)
        self.emit(
            "screen_detach",
            screen=name,
            reason=reason,
            duration_ms=round(elapsed_ms, 2),
            detached=bool(report.get("detached")),
            surface_destroyed=bool(report.get("surface_destroyed")),
            engine_released=bool(report.get("engine_released")),
            adapter_closed=bool(report.get("adapter_closed")),
            signals_cleared=bool(report.get("signals_cleared")),
            unsubscribed=bool(report.get("unsubscribed")),
            errors=list(report.get("errors") or []),
            screens=self.session.active_names(),
            active_channels=self.service.active_channels(),
        )
        return report

    def switch_scene(self, scene: str, screen: str = "screen") -> None:
        started = time.monotonic()
        self.session.select_scene(screen, scene)
        elapsed_ms = (time.monotonic() - started) * 1000.0
        entry = self.session.entry(screen)
        state = entry.engine.state() if entry is not None else {}
        self.emit(
            "scene_switch",
            screen=screen,
            scene=scene,
            duration_ms=round(elapsed_ms, 2),
            loaded=state.get("loaded"),
            data_state=state.get("data_state"),
            screens=self.session.active_names(),
            active_channels=self.service.active_channels(),
        )

    def switch_pair(
        self,
        symbol: str,
        period: str,
        screen: str = "screen",
        step: int = 0,
    ) -> None:
        started = time.monotonic()
        self.session.select_pair(screen, symbol, period)
        elapsed_ms = (time.monotonic() - started) * 1000.0
        entry = self.session.entry(screen)
        state = entry.engine.state() if entry is not None else {}
        self.emit(
            "pair_switch",
            screen=screen,
            symbol=symbol,
            period=period,
            step=step,
            duration_ms=round(elapsed_ms, 2),
            data_state=state.get("data_state"),
            screens=self.session.active_names(),
            active_channels=self.service.active_channels(),
        )

    def set_paused(self, paused: bool) -> None:
        started = time.monotonic()
        if paused:
            self.runtime.pause_all()
        else:
            self.runtime.resume_all()
        elapsed_ms = (time.monotonic() - started) * 1000.0
        self.emit(
            "pause_all" if paused else "resume_all",
            duration_ms=round(elapsed_ms, 2),
            paused=self.session.any_paused(),
            screens=self.session.active_names(),
        )

    def close_runtime(self) -> None:
        if self.runtime_closed:
            return
        started = time.monotonic()
        error = None
        try:
            self.runtime.close()
        except Exception as exc:
            error = repr(exc)
        self.close_ms = (time.monotonic() - started) * 1000.0
        self.runtime_closed = True
        if self.poll_timer is not None:
            self.poll_timer.stop()
        self.emit(
            "runtime_close",
            duration_ms=round(self.close_ms, 2),
            error=error,
            screens=self.session.active_names(),
            active_channels=self.service.active_channels(),
            python_threads=_thread_names(),
        )

    def enter_phase(
        self, name: str, start: float, end: float, elapsed: float
    ) -> None:
        self.current_phase = name
        self.phase_start = start
        self.phase_end = end
        self.phase_data = {}
        phase_length = end - start
        self.emit(
            "phase_start",
            phase=name,
            duration_s=round(phase_length, 3),
        )
        if name == "all_scenes":
            segments = list(SCENES) * 2
            self.phase_data = {
                "segments": segments,
                "last_seg": -1,
                "seg_dur": phase_length / len(segments),
            }
            self.switch_scene(segments[0])
            self.phase_data["last_seg"] = 0
        elif name == "multi_screen":
            self.phase_data = {"attached": []}
            for screen_name, scene, symbol, period in (
                ("virtual-2", "Blueprint", "ETH", "1H"),
                ("virtual-3", "Landscape", "SOL", "7D"),
            ):
                self.attach_new_screen(
                    screen_name,
                    scene,
                    symbol,
                    period,
                    "multi_screen",
                )
                self.phase_data["attached"].append(screen_name)
        elif name == "asset_period":
            self.phase_data = {
                "last_step": -1,
                "interval": phase_length / 25.0,
            }
        elif name == "pause_resume":
            self.phase_data = {
                "last_step": -1,
                "step_dur": phase_length / 6.0,
            }
        elif name == "screen_churn":
            self.phase_data = {
                "cycle": -1,
                "attached": None,
                "detached": False,
                "cycle_dur": phase_length / 6.0,
                "cycle_start": 0.0,
            }
        elif name == "final_release":
            for screen_name in list(self.session.active_names()):
                self.detach_screen(screen_name, "final_release")
            self.phase_data = {
                "close_at": phase_length * (2.0 / 3.0)
            }
            self.emit(
                "screens_released",
                screens=self.session.active_names(),
                active_channels=self.service.active_channels(),
                python_threads=_thread_names(),
                frames_total=self.frames_total,
            )

    def handle_phase(
        self, name: str, phase_elapsed: float, phase_length: float
    ) -> None:
        data = self.phase_data
        if name == "all_scenes":
            segment_dur = data["seg_dur"]
            index = (
                min(
                    len(data["segments"]) - 1,
                    int(phase_elapsed / segment_dur),
                )
                if segment_dur > 0
                else len(data["segments"]) - 1
            )
            if index != data["last_seg"]:
                self.switch_scene(data["segments"][index])
                data["last_seg"] = index
        elif name == "asset_period":
            interval = data["interval"]
            index = (
                min(24, int(phase_elapsed / interval))
                if interval > 0
                else 24
            )
            if index != data["last_step"]:
                symbol, period = PAIRS[index % len(PAIRS)]
                self.switch_pair(symbol, period, "screen", index)
                data["last_step"] = index
        elif name == "pause_resume":
            step_dur = data["step_dur"]
            index = (
                min(5, int(phase_elapsed / step_dur))
                if step_dur > 0
                else 5
            )
            if index != data["last_step"]:
                self.set_paused(index % 2 == 0)
                data["last_step"] = index
        elif name == "screen_churn":
            cycle_dur = data["cycle_dur"]
            index = (
                min(5, int(phase_elapsed / cycle_dur))
                if cycle_dur > 0
                else 5
            )
            if index != data["cycle"]:
                if data["attached"] is not None:
                    self.detach_screen(
                        data["attached"], "churn_cleanup"
                    )
                screen_name = f"churn-{index + 1}"
                scene = SCENES[(index + 1) % len(SCENES)]
                symbol, period = CHURN_PAIRS[
                    index % len(CHURN_PAIRS)
                ]
                self.attach_new_screen(
                    screen_name,
                    scene,
                    symbol,
                    period,
                    "screen_churn",
                )
                data["cycle"] = index
                data["attached"] = screen_name
                data["detached"] = False
                data["cycle_start"] = index * cycle_dur
            if (
                not data["detached"]
                and data["attached"] is not None
                and phase_elapsed - data["cycle_start"]
                >= cycle_dur / 2.0
            ):
                self.detach_screen(
                    data["attached"], "churn_release"
                )
                data["attached"] = None
                data["detached"] = True
        elif name == "final_release":
            if (
                not self.runtime_closed
                and phase_elapsed >= data["close_at"]
            ):
                self.close_runtime()

    def timeline_tick(self) -> None:
        if self.done_emitted:
            return
        try:
            elapsed = self.now()
            if elapsed >= self.duration:
                self.finish()
                return
            selected = self.phase_bounds[-1]
            for bound in self.phase_bounds:
                if elapsed < bound[2]:
                    selected = bound
                    break
            name, start, end = selected
            if name != self.current_phase:
                self.enter_phase(name, start, end, elapsed)
            self.handle_phase(
                name, max(0.0, elapsed - start), end - start
            )
        except Exception as error:
            self.emit(
                "worker_error",
                error=repr(error),
                traceback=traceback.format_exc(),
            )
            self.fail_and_quit()

    def fail_and_quit(self) -> None:
        self.done_emitted = False
        for timer in (
            self.timeline_timer,
            self.state_timer,
            self.poll_timer,
        ):
            if timer is not None:
                timer.stop()
        self.heartbeat.stop()
        QTimer.singleShot(0, self.app.quit)

    def finish(self) -> None:
        if self.done_emitted:
            return
        if not self.runtime_closed:
            self.close_runtime()
        self.update_control(self.now())
        self.state_tick()
        elapsed = self.now()
        self.emit(
            "finish",
            elapsed_s=round(elapsed, 3),
            requested_duration_s=self.duration,
            frames_total=self.frames_total,
            frames_by_screen=dict(self.frames_by_screen),
            heartbeat_max_total_ms=round(
                self.heartbeat_max_total, 2
            ),
            poll_max_total_ms=round(self.poll_max_total, 2),
        )
        done_payload = {
            "kind": "done",
            "elapsed_s": round(elapsed, 3),
            "requested_duration_s": self.duration,
            "runtime_closed": self.runtime_closed,
            "close_ms": (
                round(self.close_ms, 2)
                if self.close_ms is not None
                else None
            ),
            "frames_total": self.frames_total,
            "frames_by_screen": dict(self.frames_by_screen),
            "heartbeat_max_total_ms": round(
                self.heartbeat_max_total, 2
            ),
            "heartbeat_ticks": self.heartbeat_ticks,
            "poll_max_total_ms": round(self.poll_max_total, 2),
            "messages": list(_WORKER_MESSAGES),
            "events_count": self.events_count,
            "render_requested": self.render_requested,
            "window_render": {
                "actual_qpa": self.actual_qpa,
                "graphics_api": self.graphics_api,
                "graphics_api_raw": self.graphics_api_raw,
                "confirmed": bool(
                    self.graphics_api
                    and self.graphics_api != "Unknown"
                ),
                "note": WINDOW_RENDER_NOTE,
            },
            "gl_context_probe": {
                **self.gl_probe,
                "diagnostic_only": True,
                "note": GL_PROBE_NOTE,
            },
        }
        print(
            "W6.2_DONE "
            + json.dumps(
                done_payload, ensure_ascii=False, separators=(",", ":")
            ),
            flush=True,
        )
        self.done_emitted = True
        self.heartbeat.stop()
        for timer in (
            self.timeline_timer,
            self.state_timer,
            self.poll_timer,
        ):
            if timer is not None:
                timer.stop()
        QTimer.singleShot(0, self.app.quit)


def _worker_main(args: argparse.Namespace) -> int:
    start = time.monotonic()
    _WORKER_MESSAGES.clear()
    qInstallMessageHandler(_worker_message_handler)
    app = QGuiApplication.instance() or QGuiApplication([])
    app.setQuitOnLastWindowClosed(False)
    worker: SoakWorker | None = None
    try:
        worker = SoakWorker(app, args, start)
        worker.setup()
        app.exec()
        return 0 if worker.done_emitted else 1
    except Exception:
        traceback.print_exc()
        return 2
    finally:
        if worker is not None:
            worker.cleanup()
        qInstallMessageHandler(None)


def _read_text(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8")
    except OSError:
        return None


def _proc_status(pid: int) -> dict[str, Any]:
    text = _read_text(Path(f"/proc/{pid}/status"))
    if text is None:
        return {
            "rss_mib": None,
            "vmhwm_mib": None,
            "threads": None,
        }
    fields: dict[str, int] = {}
    for line in text.splitlines():
        if line.startswith(("VmRSS:", "VmHWM:", "Threads:")):
            key, value = line.split(":", 1)
            fields[key] = int(value.strip().split()[0])
    return {
        "rss_mib": (
            round(fields.get("VmRSS", 0) / 1024.0, 3)
            if "VmRSS" in fields
            else None
        ),
        "vmhwm_mib": (
            round(fields["VmHWM"] / 1024.0, 3)
            if "VmHWM" in fields
            else None
        ),
        "threads": fields.get("Threads"),
    }


def _proc_smaps(pid: int) -> dict[str, Any]:
    text = _read_text(Path(f"/proc/{pid}/smaps_rollup"))
    if text is None:
        return {
            "pss_mib": None,
            "uss_mib": None,
            "pss_uss_available": False,
        }
    values: dict[str, float] = {}
    for line in text.splitlines():
        if ":" not in line:
            continue
        key, raw = line.split(":", 1)
        parts = raw.strip().split()
        if not parts:
            continue
        try:
            values[key] = float(parts[0])
        except ValueError:
            continue
    pss_kb = values.get("Pss")
    private_clean = values.get("Private_Clean")
    private_dirty = values.get("Private_Dirty")
    uss_kb = (
        private_clean + private_dirty
        if private_clean is not None and private_dirty is not None
        else None
    )
    return {
        "pss_mib": (
            round(pss_kb / 1024.0, 3)
            if pss_kb is not None
            else None
        ),
        "uss_mib": (
            round(uss_kb / 1024.0, 3)
            if uss_kb is not None
            else None
        ),
        "pss_uss_available": (
            pss_kb is not None and uss_kb is not None
        ),
    }


def _direct_children(pid: int) -> set[int]:
    children: set[int] = set()
    task_root = Path(f"/proc/{pid}/task")
    try:
        tasks = list(task_root.iterdir())
    except OSError:
        return children
    for task in tasks:
        raw = _read_text(task / "children")
        if not raw:
            continue
        for item in raw.split():
            if item.isdigit():
                children.add(int(item))
    return children


def _child_cmdline(pid: int) -> list[str]:
    try:
        raw = Path(f"/proc/{pid}/cmdline").read_bytes()
    except OSError:
        return []
    return [
        part.decode("utf-8", "replace")
        for part in raw.split(b"\0")
        if part
    ]


def _sim_child_pairs(children: set[int]) -> list[str]:
    pairs = []
    for pid in children:
        parts = _child_cmdline(pid)
        if not any(part.endswith("sim_quotes.py") for part in parts):
            continue
        if len(parts) >= 2:
            pairs.append(f"{parts[-2]}/{parts[-1]}")
    return sorted(pairs)


def _cpu_ticks(pid: int) -> int | None:
    raw = _read_text(Path(f"/proc/{pid}/stat"))
    if raw is None:
        return None
    try:
        rest = raw.rsplit(")", 1)[1].split()
        return int(rest[11]) + int(rest[12])
    except (IndexError, ValueError):
        return None


def _fd_count(pid: int) -> int | None:
    try:
        return len(os.listdir(f"/proc/{pid}/fd"))
    except OSError:
        return None


def _collect_proc_sample(
    pid: int,
    *,
    previous_ticks: int | None,
    previous_mono: float | None,
    now_mono: float,
) -> dict[str, Any]:
    status = _proc_status(pid)
    smaps = _proc_smaps(pid)
    children = _direct_children(pid)
    ticks = _cpu_ticks(pid)
    cpu_pct = None
    if (
        ticks is not None
        and previous_ticks is not None
        and previous_mono is not None
        and now_mono > previous_mono
    ):
        delta_cpu = (ticks - previous_ticks) / CLK_TCK
        cpu_pct = round(
            delta_cpu / (now_mono - previous_mono) * 100.0, 3
        )
    return {
        **status,
        **smaps,
        "fd_count": _fd_count(pid),
        "direct_children": len(children),
        "sim_child_pairs": _sim_child_pairs(children),
        "cpu_ticks": ticks,
        "cpu_seconds_total": (
            round(ticks / CLK_TCK, 3) if ticks is not None else None
        ),
        "cpu_pct_interval": cpu_pct,
    }


def _reader_loop(
    stream,
    output_dir: Path,
    events: list[dict[str, Any]],
    states: list[dict[str, Any]],
    latest: dict[str, Any],
    done: dict[str, Any],
    lock: threading.Lock,
    error_box: list[str],
) -> None:
    raw_path = output_dir / "worker.stdout.log"
    try:
        with raw_path.open("w", encoding="utf-8") as raw_log:
            for line in stream:
                raw_log.write(line)
                raw_log.flush()
                stripped = line.rstrip("\n")
                try:
                    if stripped.startswith("W6.2_EVENT "):
                        payload = json.loads(
                            stripped[len("W6.2_EVENT "):]
                        )
                        with lock:
                            events.append(payload)
                    elif stripped.startswith("W6.2_STATE "):
                        payload = json.loads(
                            stripped[len("W6.2_STATE "):]
                        )
                        with lock:
                            states.append(payload)
                            latest.clear()
                            latest.update(payload)
                    elif stripped.startswith("W6.2_DONE "):
                        payload = json.loads(
                            stripped[len("W6.2_DONE "):]
                        )
                        with lock:
                            done.clear()
                            done.update(payload)
                except (ValueError, TypeError) as error:
                    with lock:
                        error_box.append(
                            f"bad worker line: {error}: {stripped[:200]}"
                        )
    except Exception as error:
        with lock:
            error_box.append(f"reader error: {error!r}")
    finally:
        try:
            stream.close()
        except Exception:
            pass


def _worker_env(profile: Path) -> dict[str, str]:
    env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "HOME": str(profile / "home"),
        "XDG_CONFIG_HOME": str(profile / "config"),
        "XDG_CACHE_HOME": str(profile / "cache"),
        "XDG_STATE_HOME": str(profile / "state"),
        "XDG_RUNTIME_DIR": str(profile / "run"),
        "QT_QPA_PLATFORM": "offscreen",
        "QSG_RHI_BACKEND": "opengl",
        "LIBGL_ALWAYS_SOFTWARE": "1",
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONUNBUFFERED": "1",
        "PYTHONPATH": str(PROJECT_ROOT),
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
        "DBUS_SESSION_BUS_ADDRESS": (
            "unix:path=" + str(profile / "no-session-bus")
        ),
    }
    return env


def _sim_pids(sim_log: Path) -> set[int]:
    if not sim_log.is_file():
        return set()
    pids: set[int] = set()
    for line in sim_log.read_text(encoding="utf-8").splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if event.get("event") == "start" and isinstance(
            event.get("pid"), int
        ):
            pids.add(int(event["pid"]))
    return pids


def _wait_pids_gone(pids: set[int], timeout: float = 5.0) -> set[int]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        alive = {pid for pid in pids if Path(f"/proc/{pid}").exists()}
        if not alive:
            return set()
        time.sleep(0.05)
    return {pid for pid in pids if Path(f"/proc/{pid}").exists()}


def _number_list(
    samples: list[dict[str, Any]], key: str
) -> list[float]:
    return [
        float(sample[key])
        for sample in samples
        if sample.get(key) is not None
    ]


def _metric_summary(
    samples: list[dict[str, Any]], key: str
) -> dict[str, Any]:
    values = _number_list(samples, key)
    if not values:
        return {
            "count": 0,
            "first": None,
            "last": None,
            "min": None,
            "max": None,
            "mean": None,
            "delta_first_last": None,
        }
    return {
        "count": len(values),
        "first": round(values[0], 3),
        "last": round(values[-1], 3),
        "min": round(min(values), 3),
        "max": round(max(values), 3),
        "mean": round(statistics.fmean(values), 3),
        "delta_first_last": round(values[-1] - values[0], 3),
    }


def _slope_per_minute(
    samples: list[dict[str, Any]], time_key: str, value_key: str
) -> dict[str, Any] | None:
    points = [
        (float(sample[time_key]) / 60.0, float(sample[value_key]))
        for sample in samples
        if sample.get(time_key) is not None
        and sample.get(value_key) is not None
    ]
    if len(points) < 3:
        return None
    mean_x = statistics.fmean(point[0] for point in points)
    mean_y = statistics.fmean(point[1] for point in points)
    denom = sum((point[0] - mean_x) ** 2 for point in points)
    if denom <= 0:
        return None
    slope = sum(
        (point[0] - mean_x) * (point[1] - mean_y)
        for point in points
    ) / denom
    return {
        "slope_mib_per_min": round(slope, 4),
        "slope_mib_per_hour": round(slope * 60.0, 4),
        "points": len(points),
    }


def _phase_analysis(
    samples: list[dict[str, Any]],
    phase_bounds: list[tuple[str, float, float]],
) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for name, start, end in phase_bounds:
        subset = [
            sample for sample in samples if sample.get("phase") == name
        ]
        if not subset:
            result[name] = {"samples": 0}
            continue
        metrics = {
            key: _metric_summary(subset, key)
            for key in (
                "rss_mib",
                "pss_mib",
                "uss_mib",
                "vmhwm_mib",
                "threads",
                "fd_count",
                "direct_children",
                "cpu_pct_interval",
                "heartbeat_max_1s_ms",
                "frames_per_sec",
                "active_channels",
            )
        }
        cpu_values = _number_list(subset, "cpu_pct_interval")
        channel_values = _number_list(subset, "active_channels")
        result[name] = {
            "start_s": start,
            "end_s": end,
            "samples": len(subset),
            "metrics": metrics,
            "cpu_pct_mean": (
                round(statistics.fmean(cpu_values), 3)
                if cpu_values
                else None
            ),
            "cpu_pct_max": (
                round(max(cpu_values), 3) if cpu_values else None
            ),
            "active_channels_min": (
                int(min(channel_values)) if channel_values else None
            ),
            "active_channels_max": (
                int(max(channel_values)) if channel_values else None
            ),
            "screens_first": subset[0].get("screens_count"),
            "screens_last": subset[-1].get("screens_count"),
        }
    return result


def _write_csv(
    path: Path, samples: list[dict[str, Any]]
) -> None:
    columns = [
        "sample_index",
        "elapsed_s",
        "utc",
        "phase",
        "scenario_elapsed_s",
        "rss_mib",
        "pss_mib",
        "uss_mib",
        "vmhwm_mib",
        "threads",
        "fd_count",
        "direct_children",
        "cpu_pct_interval",
        "cpu_seconds_total",
        "heartbeat_max_1s_ms",
        "active_channels",
        "screens_count",
        "frames_total",
        "frames_per_sec",
        "runtime_closed",
    ]
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=columns)
        writer.writeheader()
        for sample in samples:
            writer.writerow(
                {column: sample.get(column) for column in columns}
            )


def _write_memory_svg(
    path: Path,
    samples: list[dict[str, Any]],
    phase_bounds: list[tuple[str, float, float]],
    duration: float,
    render_subtitle: str = "render mode not recorded",
) -> None:
    width, height = 1400, 800
    left, right, top, bottom = 90, 30, 95, 70
    plot_width = width - left - right
    plot_height = height - top - bottom
    valid = [
        sample
        for sample in samples
        if sample.get("rss_mib") is not None
        and sample.get("pss_mib") is not None
        and sample.get("uss_mib") is not None
    ]
    max_mem = max(
        (
            max(
                sample["rss_mib"],
                sample["pss_mib"],
                sample["uss_mib"],
            )
            for sample in valid
        ),
        default=1.0,
    )
    y_max = max(10.0, math.ceil(max_mem / 20.0) * 20.0)
    x_max_min = max(duration / 60.0, 0.1)
    lines: list[str] = []
    lines.append(
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" '
        f'height="{height}" viewBox="0 0 {width} {height}">'
    )
    lines.append('<rect width="100%" height="100%" fill="#f8f9fa"/>')
    lines.append(
        f'<text x="{left}" y="34" font-family="sans-serif" '
        'font-size="22" font-weight="bold" fill="#1f2933">'
        f'Coinpaper Wayland W6.2 — memory over {duration / 60.0:.1f}-minute soak</text>'
    )
    lines.append(
        f'<text x="{left}" y="58" font-family="sans-serif" '
        'font-size="13" fill="#52606d">RSS / PSS / USS from '
        f'/proc/&lt;pid&gt; ({html.escape(render_subtitle)}; '
        f'{len(valid)} samples)</text>'
    )
    phase_colors = [
        "#eef2f7",
        "#e6eef8",
        "#edf5e8",
        "#fff4df",
        "#f3e8fa",
        "#e5f7f7",
        "#fdecec",
        "#e9ecef",
    ]
    phase_short = {
        "warmup": "warmup",
        "single_scene": "single",
        "all_scenes": "5 scenes",
        "multi_screen": "3 screens",
        "asset_period": "pairs",
        "pause_resume": "pause",
        "screen_churn": "churn",
        "final_release": "release",
    }
    for index, (name, start, end) in enumerate(phase_bounds):
        x0 = left + (start / duration) * plot_width if duration > 0 else left
        x1 = left + (end / duration) * plot_width if duration > 0 else left
        fill = phase_colors[index % len(phase_colors)]
        lines.append(
            f'<rect x="{x0:.2f}" y="{top}" width="{max(0.0, x1 - x0):.2f}" '
            f'height="{plot_height}" fill="{fill}"/>'
        )
        if x1 - x0 > 60:
            lines.append(
                f'<text x="{(x0 + x1) / 2:.2f}" y="{top - 12}" '
                'text-anchor="middle" font-family="sans-serif" '
                f'font-size="12" fill="#334e68">{phase_short.get(name, name)}</text>'
            )
        if index > 0:
            lines.append(
                f'<line x1="{x0:.2f}" y1="{top}" x2="{x0:.2f}" '
                f'y2="{top + plot_height}" stroke="#9fb3c8" '
                'stroke-width="1" stroke-dasharray="4,4"/>'
            )
    for tick in range(6):
        y_value = y_max * tick / 5.0
        y = top + plot_height - (y_value / y_max) * plot_height
        lines.append(
            f'<line x1="{left}" y1="{y:.2f}" x2="{left + plot_width}" '
            f'y2="{y:.2f}" stroke="#d9e2ec" stroke-width="1"/>'
        )
        lines.append(
            f'<text x="{left - 10}" y="{y + 4:.2f}" text-anchor="end" '
            'font-family="sans-serif" font-size="11" fill="#486581">'
            f'{y_value:.0f}</text>'
        )
    for tick in range(7):
        minute = x_max_min * tick / 6.0
        x = left + (minute / x_max_min) * plot_width
        lines.append(
            f'<line x1="{x:.2f}" y1="{top}" x2="{x:.2f}" '
            f'y2="{top + plot_height}" stroke="#d9e2ec" stroke-width="1"/>'
        )
        lines.append(
            f'<text x="{x:.2f}" y="{top + plot_height + 22}" '
            'text-anchor="middle" font-family="sans-serif" '
            f'font-size="11" fill="#486581">{minute:.1f}</text>'
        )
    lines.append(
        f'<text x="{left + plot_width / 2:.2f}" y="{height - 18}" '
        'text-anchor="middle" font-family="sans-serif" '
        'font-size="13" fill="#334e68">time, minutes</text>'
    )
    lines.append(
        f'<text x="22" y="{top + plot_height / 2:.2f}" '
        f'transform="rotate(-90 22 {top + plot_height / 2:.2f})" '
        'text-anchor="middle" font-family="sans-serif" '
        'font-size="13" fill="#334e68">memory, MiB</text>'
    )

    def polyline(
        key: str, color: str, dash: str = ""
    ) -> None:
        points = []
        for sample in valid:
            elapsed = sample.get("scenario_elapsed_s")
            if elapsed is None:
                elapsed = sample.get("elapsed_s")
            if elapsed is None:
                continue
            x = left + (
                max(0.0, min(duration, float(elapsed))) / duration
            ) * plot_width
            y = top + plot_height - (
                float(sample[key]) / y_max
            ) * plot_height
            points.append(f"{x:.2f},{y:.2f}")
        if points:
            dash_attr = (
                f' stroke-dasharray="{dash}"' if dash else ""
            )
            lines.append(
                f'<polyline points="{" ".join(points)}" fill="none" '
                f'stroke="{color}" stroke-width="2.2"{dash_attr}/>'
            )

    polyline("rss_mib", "#1f77b4")
    polyline("pss_mib", "#2ca02c")
    polyline("uss_mib", "#d62728")
    legend = [
        ("RSS", "#1f77b4"),
        ("PSS", "#2ca02c"),
        ("USS", "#d62728"),
    ]
    for index, (label, color) in enumerate(legend):
        lx = width - right - 250 + index * 85
        lines.append(
            f'<line x1="{lx}" y1="38" x2="{lx + 28}" y2="38" '
            f'stroke="{color}" stroke-width="3"/>'
        )
        lines.append(
            f'<text x="{lx + 34}" y="42" font-family="sans-serif" '
            f'font-size="12" fill="#243b53">{label}</text>'
        )
    lines.append("</svg>")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _run_soak(args: argparse.Namespace) -> int:
    duration = float(args.duration)
    output_dir = Path(args.output_dir).resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    start_utc = dt.datetime.now(dt.timezone.utc).isoformat(
        timespec="seconds"
    )
    with tempfile.TemporaryDirectory(
        prefix="coinpaper-w62-"
    ) as temporary:
        root = Path(temporary)
        core_dir = export_core(
            Path(args.core_repo).resolve(), root / "core"
        )
        profile = root / "profile"
        for name in ("home", "config", "cache", "state"):
            (profile / name).mkdir(parents=True, exist_ok=True)
        (profile / "run").mkdir(
            parents=True, exist_ok=True, mode=0o700
        )
        os.chmod(profile / "run", 0o700)
        sim_dir = root / "sim"
        control = SimControl(sim_dir)
        control.write(
            now=BASE_TIME, delay=0.0, exchanges=OK_EXCHANGES
        )
        command = [
            sys.executable,
            "-B",
            str(Path(__file__).resolve()),
            "--worker",
            "--core-dir",
            str(core_dir),
            "--sim-dir",
            str(sim_dir),
            "--profile",
            str(profile),
            "--cache-dir",
            str(profile / "cache" / "coinpaper-wayland"),
            "--duration",
            str(duration),
            "--refresh-interval",
            str(args.refresh_interval),
        ]
        envelope = _worker_env(profile)
        stderr_path = output_dir / "worker.stderr.log"
        stderr_stream = stderr_path.open(
            "w", encoding="utf-8"
        )
        events: list[dict[str, Any]] = []
        states: list[dict[str, Any]] = []
        latest_state: dict[str, Any] = {}
        done_payload: dict[str, Any] = {}
        parser_errors: list[str] = []
        lock = threading.Lock()
        process = subprocess.Popen(
            command,
            cwd=PROJECT_ROOT,
            env=envelope,
            stdout=subprocess.PIPE,
            stderr=stderr_stream,
            text=True,
            bufsize=1,
        )
        assert process.stdout is not None
        reader = threading.Thread(
            target=_reader_loop,
            args=(
                process.stdout,
                output_dir,
                events,
                states,
                latest_state,
                done_payload,
                lock,
                parser_errors,
            ),
            name="w62-stdout-reader",
            daemon=True,
        )
        reader.start()
        samples: list[dict[str, Any]] = []
        samples_path = output_dir / "samples.jsonl"
        samples_stream = samples_path.open("w", encoding="utf-8")
        start_wall = time.monotonic()
        next_sample = start_wall
        last_progress = start_wall
        last_ticks: int | None = None
        last_mono: float | None = None
        last_frames: int | None = None
        sample_interval = max(float(args.sample_interval), 0.1)
        timeout_at = start_wall + duration + 180.0
        try:
            while True:
                now_mono = time.monotonic()
                if now_mono >= next_sample:
                    with lock:
                        state = dict(latest_state)
                    proc_sample = _collect_proc_sample(
                        process.pid,
                        previous_ticks=last_ticks,
                        previous_mono=last_mono,
                        now_mono=now_mono,
                    )
                    if proc_sample["cpu_ticks"] is not None:
                        last_ticks = proc_sample["cpu_ticks"]
                    last_mono = now_mono
                    frames_total = state.get("frames_total")
                    frames_rate = None
                    if (
                        frames_total is not None
                        and last_frames is not None
                        and sample_interval > 0
                    ):
                        frames_rate = round(
                            (frames_total - last_frames)
                            / sample_interval,
                            2,
                        )
                    if frames_total is not None:
                        last_frames = frames_total
                    phase = state.get("phase") or "warmup"
                    if phase == "startup":
                        phase = "warmup"
                    sample = {
                        "sample_index": len(samples),
                        "elapsed_s": round(now_mono - start_wall, 3),
                        "utc": dt.datetime.now(
                            dt.timezone.utc
                        ).isoformat(timespec="seconds"),
                        "phase": phase,
                        "scenario_elapsed_s": state.get("elapsed_s"),
                        "runtime_closed": bool(
                            state.get("runtime_closed", False)
                        ),
                        **proc_sample,
                        "active_channels": state.get("channel_count"),
                        "active_channel_list": state.get(
                            "active_channels"
                        ),
                        "python_threads": state.get(
                            "python_threads"
                        ),
                        "channel_threads": state.get(
                            "channel_threads"
                        ),
                        "reaper_alive": state.get("reaper_alive"),
                        "screens_count": state.get("screens_count"),
                        "screens": state.get("screens"),
                        "frames_total": frames_total,
                        "frames_per_sec": frames_rate,
                        "frames_per_sec_worker": state.get("fps"),
                        "heartbeat_max_1s_ms": state.get(
                            "heartbeat_max_1s_ms"
                        ),
                        "heartbeat_max_total_ms": state.get(
                            "heartbeat_max_total_ms"
                        ),
                        "poll_max_1s_ms": state.get("poll_max_1s_ms"),
                        "poll_max_total_ms": state.get(
                            "poll_max_total_ms"
                        ),
                        "sim_control_now": state.get("sim_control_now"),
                    }
                    samples.append(sample)
                    samples_stream.write(
                        json.dumps(
                            sample,
                            ensure_ascii=False,
                            separators=(",", ":"),
                        )
                        + "\n"
                    )
                    samples_stream.flush()
                    next_sample += sample_interval
                if process.poll() is not None:
                    break
                if now_mono >= timeout_at:
                    process.terminate()
                    try:
                        process.wait(timeout=10)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait(timeout=5)
                    parser_errors.append(
                        "worker exceeded duration timeout and was terminated"
                    )
                    break
                if now_mono - last_progress >= 60.0:
                    last_progress = now_mono
                    last_sample = samples[-1] if samples else {}
                    print(
                        "W6.2 progress "
                        + json.dumps(
                            {
                                "elapsed_s": round(
                                    now_mono - start_wall, 1
                                ),
                                "phase": last_sample.get("phase"),
                                "rss_mib": last_sample.get("rss_mib"),
                                "pss_mib": last_sample.get("pss_mib"),
                                "active_channels": last_sample.get(
                                    "active_channels"
                                ),
                            },
                            ensure_ascii=False,
                        ),
                        flush=True,
                    )
                time.sleep(
                    min(
                        0.05,
                        max(0.0, next_sample - time.monotonic()),
                    )
                )
        finally:
            samples_stream.close()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
            reader.join(timeout=10)
            stderr_stream.close()
        wall_duration = time.monotonic() - start_wall
        end_utc = dt.datetime.now(dt.timezone.utc).isoformat(
            timespec="seconds"
        )
        sim_log = sim_dir / "requests.jsonl"
        if sim_log.is_file():
            shutil.copyfile(
                sim_log, output_dir / "simulator-requests.jsonl"
            )
        sim_pids = _sim_pids(sim_log)
        alive_pids = _wait_pids_gone(sim_pids, timeout=5.0)

    (output_dir / "events.jsonl").write_text(
        "\n".join(
            json.dumps(event, ensure_ascii=False, separators=(",", ":"))
            for event in events
        )
        + ("\n" if events else ""),
        encoding="utf-8",
    )
    (output_dir / "states.jsonl").write_text(
        "\n".join(
            json.dumps(state, ensure_ascii=False, separators=(",", ":"))
            for state in states
        )
        + ("\n" if states else ""),
        encoding="utf-8",
    )
    phase_bounds = _phase_bounds(duration)
    phase_stats = _phase_analysis(samples, phase_bounds)
    single_samples = [
        sample for sample in samples if sample["phase"] == "single_scene"
    ]
    single_first = single_samples[:60]
    single_last = single_samples[-60:]
    single_scene_trend = {
        "samples": len(single_samples),
        "first_60s": {
            key: _metric_summary(single_first, key)
            for key in ("rss_mib", "pss_mib", "uss_mib", "vmhwm_mib", "fd_count", "threads")
        },
        "last_60s": {
            key: _metric_summary(single_last, key)
            for key in ("rss_mib", "pss_mib", "uss_mib", "vmhwm_mib", "fd_count", "threads")
        },
        "slope": {
            key: _slope_per_minute(
                single_samples, "scenario_elapsed_s", key
            )
            for key in ("rss_mib", "pss_mib", "uss_mib", "fd_count")
        },
    }

    scene_stats: dict[str, dict[str, Any]] = {}
    for sample in samples:
        if sample["phase"] != "all_scenes":
            continue
        screens = sample.get("screens") or {}
        main_screen = screens.get("screen") if isinstance(screens, dict) else None
        scene = (
            main_screen.get("scene")
            if isinstance(main_screen, dict)
            else None
        )
        if scene is None:
            continue
        bucket = scene_stats.setdefault(
            scene, {"rss_mib": [], "pss_mib": [], "uss_mib": []}
        )
        for key in ("rss_mib", "pss_mib", "uss_mib"):
            if sample.get(key) is not None:
                bucket[key].append(float(sample[key]))
    scene_summary = {
        scene: {
            "samples": len(values["rss_mib"]),
            **{
                key: (
                    round(statistics.fmean(vals), 3)
                    if vals
                    else None
                )
                for key, vals in values.items()
            },
            "rss_min": (
                round(min(values["rss_mib"]), 3)
                if values["rss_mib"]
                else None
            ),
            "rss_max": (
                round(max(values["rss_mib"]), 3)
                if values["rss_mib"]
                else None
            ),
        }
        for scene, values in sorted(scene_stats.items())
    }

    pause_events = [
        event
        for event in events
        if event.get("event") in ("pause_all", "resume_all")
    ]
    pause_intervals: list[tuple[float, float]] = []
    active_pause_start: float | None = None
    for event in sorted(pause_events, key=lambda item: item.get("t", 0)):
        if event.get("event") == "pause_all":
            active_pause_start = float(event["t"])
        elif (
            event.get("event") == "resume_all"
            and active_pause_start is not None
        ):
            pause_intervals.append(
                (active_pause_start, float(event["t"]))
            )
            active_pause_start = None
    paused_samples = []
    resumed_samples = []
    for sample in samples:
        t = sample.get("scenario_elapsed_s")
        if t is None:
            continue
        if any(
            start <= float(t) < end
            for start, end in pause_intervals
        ):
            paused_samples.append(sample)
        elif sample["phase"] == "pause_resume":
            resumed_samples.append(sample)
    pause_compare = {
        "intervals": pause_intervals,
        "paused_samples": len(paused_samples),
        "resumed_samples": len(resumed_samples),
        "paused_cpu_pct_mean": (
            round(
                statistics.fmean(
                    _number_list(paused_samples, "cpu_pct_interval")
                ),
                3,
            )
            if _number_list(paused_samples, "cpu_pct_interval")
            else None
        ),
        "resumed_cpu_pct_mean": (
            round(
                statistics.fmean(
                    _number_list(resumed_samples, "cpu_pct_interval")
                ),
                3,
            )
            if _number_list(resumed_samples, "cpu_pct_interval")
            else None
        ),
        "paused_fps_mean": (
            round(
                statistics.fmean(
                    _number_list(paused_samples, "frames_per_sec_worker")
                ),
                3,
            )
            if _number_list(paused_samples, "frames_per_sec_worker")
            else None
        ),
        "resumed_fps_mean": (
            round(
                statistics.fmean(
                    _number_list(resumed_samples, "frames_per_sec_worker")
                ),
                3,
            )
            if _number_list(resumed_samples, "frames_per_sec_worker")
            else None
        ),
        "paused_memory": {
            key: _metric_summary(paused_samples, key)
            for key in ("rss_mib", "pss_mib", "uss_mib")
        },
        "resumed_memory": {
            key: _metric_summary(resumed_samples, key)
            for key in ("rss_mib", "pss_mib", "uss_mib")
        },
    }

    screens_released_event = next(
        (
            event
            for event in events
            if event.get("event") == "screens_released"
        ),
        None,
    )
    runtime_close_event = next(
        (
            event
            for event in events
            if event.get("event") == "runtime_close"
        ),
        None,
    )
    release_start = (
        float(screens_released_event["t"])
        if screens_released_event is not None
        else None
    )
    close_time = (
        float(runtime_close_event["t"])
        if runtime_close_event is not None
        else None
    )
    pre_release = []
    released_open = []
    closed_idle = []
    sorted_samples = [
        sample
        for sample in samples
        if sample.get("scenario_elapsed_s") is not None
    ]
    for sample in sorted_samples:
        t = float(sample["scenario_elapsed_s"])
        if (
            release_start is not None
            and release_start - 30.0 <= t < release_start
        ):
            pre_release.append(sample)
        elif (
            release_start is not None
            and close_time is not None
            and release_start <= t < close_time
        ):
            released_open.append(sample)
        elif close_time is not None and t >= close_time:
            closed_idle.append(sample)
    final_release = {
        "screens_released_at_s": release_start,
        "runtime_closed_at_s": close_time,
        "pre_release": {
            "samples": len(pre_release),
            "metrics": {
                key: _metric_summary(pre_release, key)
                for key in (
                    "rss_mib",
                    "pss_mib",
                    "uss_mib",
                    "vmhwm_mib",
                    "threads",
                    "fd_count",
                    "direct_children",
                    "active_channels",
                    "screens_count",
                )
            },
        },
        "released_runtime_open": {
            "samples": len(released_open),
            "metrics": {
                key: _metric_summary(released_open, key)
                for key in (
                    "rss_mib",
                    "pss_mib",
                    "uss_mib",
                    "vmhwm_mib",
                    "threads",
                    "fd_count",
                    "direct_children",
                    "active_channels",
                    "screens_count",
                )
            },
        },
        "runtime_closed_idle": {
            "samples": len(closed_idle),
            "metrics": {
                key: _metric_summary(closed_idle, key)
                for key in (
                    "rss_mib",
                    "pss_mib",
                    "uss_mib",
                    "vmhwm_mib",
                    "threads",
                    "fd_count",
                    "direct_children",
                    "active_channels",
                    "screens_count",
                )
            },
        },
    }

    event_counts: dict[str, int] = {}
    for event in events:
        name = str(event.get("event"))
        event_counts[name] = event_counts.get(name, 0) + 1
    scene_switches = [
        event
        for event in events
        if event.get("event") == "scene_switch"
    ]
    pair_switches = [
        event
        for event in events
        if event.get("event") == "pair_switch"
    ]
    churn_attach = [
        event
        for event in events
        if event.get("event") == "screen_attach"
        and event.get("reason") == "screen_churn"
    ]
    churn_detach = [
        event
        for event in events
        if event.get("event") == "screen_detach"
        and event.get("reason") == "churn_release"
    ]
    all_scene_names = sorted(
        {str(event.get("scene")) for event in scene_switches}
    )
    all_pair_names = sorted(
        {
            (str(event.get("symbol")), str(event.get("period")))
            for event in pair_switches
        }
    )
    final_state = states[-1] if states else {}
    last_sample = samples[-1] if samples else {}
    worker_done = dict(done_payload)
    worker_error_events = [
        event
        for event in events
        if event.get("event") in (
            "worker_error",
            "poll_error",
            "runtime_close_error",
        )
        or (
            event.get("event") == "runtime_close"
            and event.get("error") is not None
        )
    ]
    checks = {
        "worker_exit_zero": process.returncode == 0,
        "done_received": bool(worker_done),
        "duration_reached": (
            worker_done.get("elapsed_s", 0) >= duration - 1.0
            and wall_duration >= duration - 1.0
        ),
        "runtime_closed": bool(
            worker_done.get("runtime_closed")
            or final_state.get("runtime_closed")
        ),
        "all_phases_present": all(
            phase_stats.get(name, {}).get("samples", 0) > 0
            for name, _start, _end in phase_bounds
        ),
        "all_five_scenes": (
            len(scene_switches) >= 10
            and len(all_scene_names) == len(SCENES)
            and set(all_scene_names) == set(SCENES)
        ),
        "pair_switches_complete": (
            len(pair_switches) >= 25
            and len(all_pair_names) == len(PAIRS)
        ),
        "pause_resume_complete": (
            event_counts.get("pause_all", 0) >= 3
            and event_counts.get("resume_all", 0) >= 3
        ),
        "churn_attach_detach_complete": (
            len(churn_attach) >= 6 and len(churn_detach) >= 6
        ),
        "screens_and_channels_released": (
            bool(screens_released_event)
            and screens_released_event.get("screens") == []
            and screens_released_event.get("active_channels") == []
            and final_state.get("screens_count") == 0
            and final_state.get("channel_count") == 0
            and final_state.get("channel_threads") == []
            and final_state.get("reaper_alive") is False
        ),
        "cleanup_children_gone": (
            alive_pids == set()
            and final_state.get("python_threads") == ["MainThread"]
            and final_state.get("channel_threads") == []
            and final_state.get("reaper_alive") is False
        ),
        "no_worker_errors": not worker_error_events,
        "qt_messages_clean": bool(worker_done)
        and worker_done.get("messages") == [],
        "pss_uss_available": any(
            sample.get("pss_uss_available") for sample in samples
        ),
        "software_rendering_frames": (
            (worker_done.get("frames_total") or 0) > 0
        ),
        "samples_dense": len(samples)
        >= max(1, int(duration / sample_interval * 0.7)),
        "worker_protocol_clean": not parser_errors,
        "worker_survived_full_run": (
            wall_duration >= duration - 1.0
            and worker_done.get("elapsed_s", 0) >= duration - 1.0
        ),
        "render_mode_confirmed": _window_render_confirmed(worker_done),
    }
    issues: list[str] = []
    if parser_errors:
        issues.extend(parser_errors)
    if worker_done and worker_done.get("messages"):
        issues.append(
            "Qt/QML messages observed: "
            + " | ".join(
                str(item)
                for item in (
                    worker_done.get("messages") or []
                )[:5]
            )
        )
    if alive_pids:
        issues.append(
            f"simulator PIDs still alive after exit: {sorted(alive_pids)}"
        )
    if not checks["screens_and_channels_released"]:
        issues.append("screens/channels were not fully released")
    if not checks["all_five_scenes"]:
        issues.append("not all five scenes were visited")
    if not checks["pair_switches_complete"]:
        issues.append("not all asset/period pairs were visited")
    if not checks["churn_attach_detach_complete"]:
        issues.append("screen/channel churn cycles incomplete")
    if not checks["no_worker_errors"]:
        issues.append(
            "worker error events: "
            + json.dumps(
                worker_error_events[:3], ensure_ascii=False
            )
        )
    fd_vals = _number_list(
        [sample for sample in samples if sample["phase"] == "single_scene"],
        "fd_count",
    )
    if fd_vals and max(fd_vals) - min(fd_vals) > 3:
        issues.append(
            "file descriptor count changed during steady single-scene "
            f"phase: min={min(fd_vals)}, max={max(fd_vals)}"
        )
    threads_vals = _number_list(samples, "threads")
    baseline_threads = (
        single_samples[0].get("threads")
        if single_samples
        else None
    )
    final_threads = (
        final_state.get("python_threads")
        if final_state
        else None
    )
    if final_threads != ["MainThread"]:
        issues.append(
            f"python threads after close: {final_threads!r}"
        )
    if checks["pss_uss_available"] is False:
        issues.append("PSS/USS unavailable from smaps_rollup")
    if not checks["render_mode_confirmed"]:
        issues.append(
            "window graphicsApi was not confirmed; a separate GL "
            "context probe cannot confirm the window render mode"
        )
    status = "PASS" if all(checks.values()) else "FAIL"
    requested_render = worker_done.get("render_requested") or {}
    window_raw = worker_done.get("window_render") or {}
    window_confirmed = {
        "actual_qpa": window_raw.get("actual_qpa"),
        "graphics_api": window_raw.get("graphics_api"),
        "graphics_api_raw": window_raw.get("graphics_api_raw"),
        "confirmed": _window_render_confirmed(worker_done),
        "note": WINDOW_RENDER_NOTE,
    }
    gl_probe_raw = worker_done.get("gl_context_probe") or {}
    gl_context_probe = {
        "diagnostic_only": True,
        "note": GL_PROBE_NOTE,
        "attempted": gl_probe_raw.get("attempted"),
        "available": gl_probe_raw.get("available"),
        "renderer": gl_probe_raw.get("renderer"),
        "vendor": gl_probe_raw.get("vendor"),
        "version": gl_probe_raw.get("version"),
        "error": gl_probe_raw.get("error"),
    }
    summary = {
        "status": status,
        "tool": "W6.2",
        "run": {
            "start_utc": start_utc,
            "end_utc": end_utc,
            "requested_duration_s": duration,
            "actual_worker_wall_s": round(wall_duration, 3),
            "worker_elapsed_s": worker_done.get("elapsed_s"),
            "worker_exit_code": process.returncode,
            "sample_interval_s": sample_interval,
            "refresh_interval_s": float(args.refresh_interval),
            "output_dir": str(output_dir),
        },
        "environment": {
            "python": sys.version.split()[0],
            "pyside6": PySide6.__version__,
            "qt": qVersion(),
            "render_requested": requested_render,
            "window_render": window_confirmed,
            "gl_context_probe": gl_context_probe,
            "render_mode_note": (
                "window_render is measured from the application window; "
                "gl_context_probe is a separate diagnostic QOpenGLContext "
                "and never confirms the window render mode"
            ),
            "screen_size": [SCREEN_SIZE.width(), SCREEN_SIZE.height()],
            "core_tag": CORE_TAG,
            "core_commit": CORE_COMMIT,
            "core_export": "from Git objects",
            "clk_tck": CLK_TCK,
        },
        "phase_bounds": [
            {"phase": name, "start_s": start, "end_s": end}
            for name, start, end in phase_bounds
        ],
        "counts": {
            "samples": len(samples),
            "states": len(states),
            "events": len(events),
            "sim_pids": len(sim_pids),
            "event_counts": event_counts,
        },
        "checks": checks,
        "issues": issues,
        "phase_stats": phase_stats,
        "single_scene_trend": single_scene_trend,
        "scene_summary": scene_summary,
        "pause_compare": pause_compare,
        "final_release": final_release,
        "event_summary": {
            "scenes_visited": all_scene_names,
            "pair_switch_count": len(pair_switches),
            "pairs_visited": [
                {"symbol": symbol, "period": period}
                for symbol, period in all_pair_names
            ],
            "churn_attach_count": len(churn_attach),
            "churn_detach_count": len(churn_detach),
            "pause_count": event_counts.get("pause_all", 0),
            "resume_count": event_counts.get("resume_all", 0),
            "screens_released": screens_released_event,
            "runtime_close": runtime_close_event,
        },
        "worker_done": worker_done,
        "final_state": final_state,
        "parser_errors": parser_errors,
        "simulator_pids_alive_after_exit": sorted(alive_pids),
        "final_process_metrics": {
            "sample_elapsed_s": last_sample.get("elapsed_s"),
            "rss_mib": last_sample.get("rss_mib"),
            "pss_mib": last_sample.get("pss_mib"),
            "uss_mib": last_sample.get("uss_mib"),
            "vmhwm_mib": last_sample.get("vmhwm_mib"),
            "threads": last_sample.get("threads"),
            "python_threads": final_state.get("python_threads"),
            "fd_count": last_sample.get("fd_count"),
            "direct_children": last_sample.get("direct_children"),
            "active_channels": final_state.get("active_channels"),
            "screens_count": final_state.get("screens_count"),
            "runtime_closed": final_state.get("runtime_closed"),
        },
        "baseline_threads": baseline_threads,
        "threads_max": max(threads_vals) if threads_vals else None,
    }
    (output_dir / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    _write_csv(output_dir / "memory.csv", samples)
    render_subtitle = _render_subtitle(
        requested_render,
        window_confirmed,
        gl_context_probe,
    )
    _write_memory_svg(
        output_dir / "memory.svg",
        samples,
        phase_bounds,
        duration,
        render_subtitle,
    )
    print(
        "W6.2 SUMMARY "
        + json.dumps(
            {
                "status": status,
                "run": summary["run"],
                "checks": checks,
                "issues": issues,
                "raw": str(output_dir / "samples.jsonl"),
                "summary": str(output_dir / "summary.json"),
                "chart": str(output_dir / "memory.svg"),
            },
            ensure_ascii=False,
        ),
        flush=True,
    )
    if status == "PASS":
        print("W6.2 SOAK PASSED", flush=True)
        return 0
    print("W6.2 SOAK FAILED", flush=True)
    return 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--core-repo",
        type=Path,
        default=PROJECT_ROOT.parent / "coinpaper-core",
    )
    parser.add_argument(
        "--duration",
        type=float,
        default=1800.0,
        help="main scenario duration in seconds (default: 1800)",
    )
    parser.add_argument(
        "--sample-interval",
        type=float,
        default=1.0,
        help="parent /proc sampling interval in seconds",
    )
    parser.add_argument(
        "--refresh-interval",
        type=float,
        default=20.0,
        help="simulated quote refresh interval in seconds",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=PROJECT_ROOT / "results" / "w6.2",
    )
    parser.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--core-dir", type=Path, default=None)
    parser.add_argument("--sim-dir", type=Path, default=None)
    parser.add_argument("--profile", type=Path, default=None)
    parser.add_argument("--cache-dir", type=Path, default=None)
    args = parser.parse_args(argv)
    if args.worker:
        return _worker_main(args)
    return _run_soak(args)


if __name__ == "__main__":
    sys.exit(main())
