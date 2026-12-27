"""W6.1 accelerated resilience check for prolonged quote-source outages."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import statistics
import subprocess
import sys
import tempfile
import threading
import time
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
from coinpaper_wayland.check_w1 import CheckError, _require
from coinpaper_wayland.core import (
    CORE_COMMIT,
    CORE_TAG,
    CoreExportError,
    export_core,
)
from coinpaper_wayland.feeds import (
    DEFAULT_REFRESH_SECONDS,
    QuoteService,
)
from coinpaper_wayland.session import DisplaySession

SIM_SCRIPT = PROJECT_ROOT / "tests" / "sim_quotes.py"
BASE_TIME = 1720774800
SCREEN_SIZE = QSize(480, 270)
OK_EXCHANGES = {
    "Coinbase": "ok",
    "Kraken": "ok",
    "Bitstamp": "ok",
}
DOWN_EXCHANGES = {
    "Coinbase": "error",
    "Kraken": "error",
    "Bitstamp": "error",
}
_MESSAGES: list[str] = []
_RESULTS: list[dict[str, Any]] = []
_TIMINGS: dict[str, float] = {}


def _message_handler(mode, context, message) -> None:
    line = f"{mode}: {message}"
    _MESSAGES.append(line)
    print(f"QT {line}", flush=True)


def _check_qt_messages(stage: str) -> None:
    _require(
        not _MESSAGES,
        f"Qt/QML messages during {stage}: " + " | ".join(_MESSAGES[:5]),
    )


class Simulator:
    def __init__(self, directory: Path) -> None:
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)
        self.control = self.directory / "control.json"
        self.log = self.directory / "requests.jsonl"

    def write(
        self,
        *,
        now: int,
        delay: float = 0.0,
        exchanges: dict[str, str] | None = None,
        clock_skew: bool = False,
        clock_offset: float = -360.0,
    ) -> None:
        payload: dict[str, Any] = {
            "now": int(now),
            "delay": float(delay),
            "exchanges": dict(exchanges or OK_EXCHANGES),
        }
        if clock_skew:
            payload["clock_skew"] = True
            payload["clock_offset"] = float(clock_offset)
        temporary = self.control.with_name("control.json.tmp")
        temporary.write_text(
            json.dumps(payload, separators=(",", ":")) + "\n",
            encoding="utf-8",
        )
        os.replace(temporary, self.control)

    def events(self) -> list[dict[str, Any]]:
        if not self.log.is_file():
            return []
        events = []
        for line in self.log.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                events.append(json.loads(line))
            except ValueError:
                continue
        return events

    def starts(
        self, symbol: str | None = None, period: str | None = None
    ) -> list[dict[str, Any]]:
        return [
            event
            for event in self.events()
            if event.get("event") == "start"
            and (symbol is None or event.get("symbol") == symbol)
            and (period is None or event.get("period") == period)
        ]

    def ends(
        self, symbol: str | None = None, period: str | None = None
    ) -> list[dict[str, Any]]:
        return [
            event
            for event in self.events()
            if event.get("event") == "end"
            and (symbol is None or event.get("symbol") == symbol)
            and (period is None or event.get("period") == period)
        ]

    def pids(
        self, symbol: str | None = None, period: str | None = None
    ) -> set[int]:
        return {
            int(event["pid"])
            for event in self.starts(symbol, period)
            if isinstance(event.get("pid"), int)
        }

    def alive_pids(self) -> set[int]:
        return {
            pid for pid in self.pids() if Path(f"/proc/{pid}").exists()
        }


def _builder(core_dir: Path, simulator: Simulator):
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
            str(simulator.directory),
            symbol,
            period,
        ]

    return build


class FakeScreen:
    def __init__(self, name: str, size: QSize = SCREEN_SIZE) -> None:
        self._name = name
        self._size = size

    def name(self) -> str:
        return self._name

    def size(self) -> QSize:
        return self._size


class Heartbeat:
    """Measures main-thread event-loop responsiveness."""

    def __init__(self, interval_ms: int = 25) -> None:
        self.timer = QTimer()
        self.timer.setTimerType(Qt.TimerType.PreciseTimer)
        self.timer.setInterval(interval_ms)
        self.timer.timeout.connect(self._tick)
        self._gaps: list[float] = []
        self._last = time.monotonic()

    def start(self) -> None:
        self.reset()
        self.timer.start()

    def stop(self) -> None:
        self.timer.stop()

    def reset(self) -> None:
        self._gaps.clear()
        self._last = time.monotonic()

    def _tick(self) -> None:
        now = time.monotonic()
        self._gaps.append((now - self._last) * 1000.0)
        self._last = now

    def summary(self) -> dict[str, Any]:
        if not self._gaps:
            return {"ticks": 0, "min_gap_ms": None, "median_gap_ms": None,
                    "max_gap_ms": None}
        return {
            "ticks": len(self._gaps),
            "min_gap_ms": round(min(self._gaps), 2),
            "median_gap_ms": round(statistics.median(self._gaps), 2),
            "max_gap_ms": round(max(self._gaps), 2),
        }


def _proc_status(pid: int | None = None) -> dict[str, Any]:
    pid = os.getpid() if pid is None else int(pid)
    try:
        text = Path(f"/proc/{pid}/status").read_text(encoding="utf-8")
    except OSError:
        return {"rss_mib": None, "hwm_mib": None, "proc_threads": None}
    fields: dict[str, int] = {}
    for line in text.splitlines():
        if line.startswith(("VmRSS:", "VmHWM:", "Threads:")):
            name, value = line.split(":", 1)
            fields[name] = int(value.strip().split()[0])
    return {
        "rss_mib": round(fields.get("VmRSS", 0) / 1024.0, 2),
        "hwm_mib": round(fields.get("VmHWM", 0) / 1024.0, 2),
        "proc_threads": fields.get("Threads", 0),
    }


def _direct_child_pids(pid: int | None = None) -> set[int]:
    pid = os.getpid() if pid is None else int(pid)
    children: set[int] = set()
    try:
        tasks = list(Path(f"/proc/{pid}/task").iterdir())
    except OSError:
        return children
    for task in tasks:
        try:
            raw = (task / "children").read_text(encoding="utf-8")
        except OSError:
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


def _sim_child_pairs(children: set[int] | None = None) -> list[str]:
    children = _direct_child_pids() if children is None else children
    pairs: list[str] = []
    for pid in children:
        parts = _child_cmdline(pid)
        if not any(part.endswith("sim_quotes.py") for part in parts):
            continue
        if len(parts) >= 2:
            pairs.append(f"{parts[-2]}/{parts[-1]}")
    return sorted(pairs)


def _python_threads() -> list[str]:
    return sorted(thread.name for thread in threading.enumerate())


def _channel_threads() -> list[str]:
    return sorted(
        name
        for name in _python_threads()
        if name.startswith("coinpaper-quote-")
        and name != "coinpaper-quote-reaper"
    )


def _reaper_alive() -> bool:
    return "coinpaper-quote-reaper" in _python_threads()


def _resource_metrics() -> dict[str, Any]:
    proc = _proc_status()
    children = _direct_child_pids()
    return {
        **proc,
        "python_threads": _python_threads(),
        "channel_threads": _channel_threads(),
        "reaper_alive": _reaper_alive(),
        "direct_children": len(children),
        "sim_child_pairs": _sim_child_pairs(children),
    }


def _wait_until(predicate, timeout: float, what: str):
    deadline = time.monotonic() + timeout
    while True:
        value = predicate()
        if value:
            return value
        if time.monotonic() >= deadline:
            raise CheckError(f"timeout waiting for {what}")
        time.sleep(0.01)


def _wait_pids_gone(pids: set[int], timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        alive = {pid for pid in pids if Path(f"/proc/{pid}").exists()}
        if not alive:
            return
        time.sleep(0.01)
    alive = {pid for pid in pids if Path(f"/proc/{pid}").exists()}
    raise CheckError(f"simulator processes still alive: {sorted(alive)}")


def _pump(
    app: QGuiApplication,
    session: DisplaySession | None,
    predicate,
    timeout: float,
    what: str,
):
    deadline = time.monotonic() + timeout
    while True:
        app.processEvents()
        if session is not None:
            session.poll()
        value = predicate()
        if value:
            return value
        if time.monotonic() >= deadline:
            raise CheckError(f"timeout waiting for {what}")
        time.sleep(0.005)


def _settle(
    app: QGuiApplication,
    session: DisplaySession | None,
    milliseconds: float = 120.0,
) -> None:
    deadline = time.monotonic() + milliseconds / 1000.0
    while True:
        app.processEvents()
        if session is not None:
            session.poll()
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return
        time.sleep(min(0.005, remaining))


def _sha(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _state(engine) -> dict[str, Any]:
    raw = engine.state()
    keys = (
        "loaded",
        "released",
        "data_state",
        "symbol",
        "period",
        "price",
        "quote_end",
        "stale",
        "has_quote",
        "clock_skew",
        "clock_hint",
        "scene",
    )
    state = {key: raw.get(key) for key in keys}
    if isinstance(raw.get("now"), (int, float)):
        state["now_seconds"] = round(float(raw["now"]) / 1000.0, 2)
    return state


def _timed(key: str, callback):
    started = time.monotonic()
    value = callback()
    elapsed_ms = (time.monotonic() - started) * 1000.0
    _TIMINGS[key] = round(elapsed_ms, 2)
    return value


def _record(
    scenario_id: str,
    title: str,
    metrics: dict[str, Any],
    notes: list[str] | None = None,
) -> None:
    _RESULTS.append(
        {
            "id": scenario_id,
            "title": title,
            "status": "PASS",
            "metrics": metrics,
            "notes": notes or [],
        }
    )
    print(f"PASS {scenario_id}: {title}", flush=True)


def _new_service(
    core_dir: Path,
    cache_dir: Path,
    simulator: Simulator,
    *,
    refresh: float,
    fetch_timeout: float = 8.0,
    stop_grace: float = 0.2,
    shutdown_timeout: float = 1.5,
) -> QuoteService:
    return QuoteService(
        core_dir,
        cache_dir=cache_dir,
        refresh_interval=refresh,
        command_builder=_builder(core_dir, simulator),
        fetch_timeout=fetch_timeout,
        stop_grace=stop_grace,
        shutdown_timeout=shutdown_timeout,
        python=sys.executable,
    )


def _close_resources(
    session: DisplaySession | None,
    service: QuoteService | None,
    simulator: Simulator | None,
) -> dict[str, Any]:
    reports = session.close() if session is not None else []
    for report in reports:
        _require(
            report.get("detached")
            and report.get("surface_destroyed")
            and report.get("engine_released")
            and report.get("adapter_closed")
            and report.get("signals_cleared")
            and report.get("unsubscribed")
            and not report.get("errors"),
            f"session close report is invalid: {report}",
        )
    started = time.monotonic()
    if service is not None:
        service.close()
    close_ms = (time.monotonic() - started) * 1000.0
    if service is not None:
        _require(
            service.active_channels() == [],
            f"active channels after close: {service.active_channels()}",
        )
    if simulator is not None:
        _wait_pids_gone(simulator.pids(), timeout=5.0)
        _require(
            simulator.alive_pids() == set(),
            f"simulator PIDs alive after close: {simulator.alive_pids()}",
        )
    _wait_until(
        lambda: _channel_threads() == [] and not _reaper_alive(),
        timeout=5.0,
        what="quote worker/reaper thread cleanup",
    )
    _wait_until(
        lambda: not _direct_child_pids(),
        timeout=3.0,
        what="child process cleanup",
    )
    return {
        "reports": len(reports),
        "close_ms": round(close_ms, 2),
        "metrics": _resource_metrics(),
    }


def _quiet_close(
    session: DisplaySession | None,
    service: QuoteService | None,
) -> None:
    if session is not None:
        try:
            session.close()
        except Exception:
            pass
    if service is not None:
        try:
            service.close()
        except Exception:
            pass


def _scenario_s1a(
    app: QGuiApplication,
    root: Path,
    core_dir: Path,
    heartbeat: Heartbeat,
) -> None:
    base = root / "s1a"
    simulator = Simulator(base / "sim")
    cache = base / "cache"
    simulator.write(now=BASE_TIME, exchanges=DOWN_EXCHANGES)
    service = _new_service(core_dir, cache, simulator, refresh=0.2)
    session = None
    heartbeat.reset()
    try:
        session = DisplaySession(
            core_dir,
            feeds=service,
            adapter_factory=lambda engine, screen, name: OffscreenAdapter(
                engine
            ),
            time_ms=BASE_TIME * 1000,
        )
        entry = _timed(
            "s1a_attach_ms",
            lambda: session.attach_screen(FakeScreen("w61-nocache")),
        )
        initial = _state(entry.engine)
        _require(
            initial["data_state"] == "loading"
            and initial["has_quote"] is False,
            f"S1a initial state is invalid: {initial}",
        )
        before = _resource_metrics()

        def failed():
            channel = service.channel_state("BTC", "24H")
            state = _state(entry.engine)
            if (
                channel is not None
                and channel["failure_count"] >= 1
                and state["data_state"] == "unavailable"
            ):
                return channel, state
            return None

        channel, state = _pump(
            app,
            session,
            failed,
            8.0,
            "startup without cache enters unavailable state",
        )
        _settle(app, session, 120)
        state = _state(entry.engine)
        _require(
            state["has_quote"] is False
            and state["symbol"] is None
            and state["price"] is None
            and state["data_state"] == "unavailable",
            f"S1a unavailable state is invalid: {state}",
        )
        _require(
            channel["last_status"] == "unavailable"
            and channel["last_error"] is not None
            and "Core quote refresh failed" in channel["last_error"],
            f"S1a channel error is invalid: {channel}",
        )
        cache_path = service.cache_path("BTC", "24H")
        _require(
            service.cached("BTC", "24H") is None
            and not cache_path.exists(),
            "S1a offline startup created a cache file without a quote",
        )
        starts = simulator.starts("BTC", "24H")
        _require(
            len(starts) >= 1 and channel["fetch_attempts"] >= 1,
            "S1a simulator was not invoked",
        )
        after = _resource_metrics()
        closed = _close_resources(session, service, simulator)
        session = service = None
        _settle(app, None, 80)
        _record(
            "S1a",
            "Запуск без сети и без кеша",
            {
                "initial": initial,
                "unavailable": state,
                "channel": channel,
                "cache_absent": True,
                "sim_starts": len(starts),
                "resources_before": before,
                "resources_after": after,
                "close": closed,
                "heartbeat": heartbeat.summary(),
                "timings_ms": {
                    "attach": _TIMINGS.get("s1a_attach_ms"),
                },
            },
            ["No cache file is created until a complete fetch succeeds."],
        )
    finally:
        _quiet_close(session, service)


def _scenario_s1b(
    app: QGuiApplication,
    root: Path,
    core_dir: Path,
    heartbeat: Heartbeat,
) -> None:
    base = root / "s1b"
    seed_sim = Simulator(base / "seed-sim")
    seed_sim.write(now=BASE_TIME, exchanges=OK_EXCHANGES)
    cache = base / "cache"
    seed = _new_service(core_dir, cache, seed_sim, refresh=3600.0)
    try:
        seed.subscribe("seed", "BTC", "24H", lambda snapshot: None)
        _wait_until(
            lambda: (
                (state := seed.channel_state("BTC", "24H"))
                and state["success_count"] >= 1
            ),
            timeout=8.0,
            what="seeded BTC/24H cache",
        )
        seed.poll()
        seed_snapshot = seed.snapshot("BTC", "24H")
        _require(seed_snapshot is not None, "S1b seed snapshot missing")
        cache_path = seed.cache_path("BTC", "24H")
        seed_sha = _sha(cache_path)
    finally:
        seed.close()
    _wait_pids_gone(seed_sim.pids(), timeout=5.0)

    simulator = Simulator(base / "sim")
    simulator.write(now=BASE_TIME, exchanges=DOWN_EXCHANGES)
    service = _new_service(core_dir, cache, simulator, refresh=0.2)
    session = None
    heartbeat.reset()
    try:
        session = DisplaySession(
            core_dir,
            feeds=service,
            adapter_factory=lambda engine, screen, name: OffscreenAdapter(
                engine
            ),
            time_ms=BASE_TIME * 1000,
        )
        entry = _timed(
            "s1b_attach_ms",
            lambda: session.attach_screen(FakeScreen("w61-cache")),
        )
        cached = _state(entry.engine)
        _require(
            cached["data_state"] == "ready"
            and cached["has_quote"] is True
            and cached["symbol"] == "BTC"
            and cached["period"] == "24H"
            and cached["quote_end"] == BASE_TIME
            and cached["price"] is not None,
            f"S1b cached startup state is invalid: {cached}",
        )

        def failed():
            channel = service.channel_state("BTC", "24H")
            if channel is not None and channel["failure_count"] >= 1:
                return channel
            return None

        channel = _pump(
            app,
            session,
            failed,
            8.0,
            "S1b network failure on cached startup",
        )
        _settle(app, session, 120)
        after_failure = _state(entry.engine)
        _require(
            after_failure["data_state"] == "ready"
            and after_failure["has_quote"] is True
            and after_failure["price"] == cached["price"]
            and after_failure["quote_end"] == BASE_TIME
            and _sha(cache_path) == seed_sha,
            "S1b cached quote or cache was changed by a failed refresh",
        )
        before = _resource_metrics()

        session.set_time((BASE_TIME + 1000) * 1000)
        _settle(app, session, 150)
        stale = _state(entry.engine)
        _require(
            stale["stale"] is True
            and stale["data_state"] == "ready"
            and stale["has_quote"] is True
            and stale["quote_end"] == BASE_TIME
            and stale["price"] == cached["price"]
            and _sha(cache_path) == seed_sha,
            f"S1b stale indication is invalid: {stale}",
        )

        fail_before = channel["failure_count"]
        simulator.write(
            now=BASE_TIME + 1000,
            exchanges=DOWN_EXCHANGES,
            clock_skew=True,
        )

        def skewed():
            current = service.channel_state("BTC", "24H")
            if (
                current is not None
                and current["failure_count"] > fail_before
                and current["last_status"] == "clock_skew"
            ):
                return current
            return None

        skewed_state = _pump(
            app,
            session,
            skewed,
            8.0,
            "S1b clock-skew failure with cached quote",
        )
        _settle(app, session, 120)
        after_skew = _state(entry.engine)
        skew_exit_ends = [
            event
            for event in simulator.ends("BTC", "24H")
            if event.get("returncode") == 3
        ]
        _require(
            len(skew_exit_ends) >= 1
            and skewed_state["last_status"] == "clock_skew"
            and "clock skew" in (skewed_state["last_error"] or ""),
            "S1b simulator did not produce Core clock-skew exit 3",
        )
        _require(
            after_skew["data_state"] == "ready"
            and after_skew["clock_skew"] is False
            and after_skew["has_quote"] is True
            and after_skew["price"] == cached["price"]
            and after_skew["stale"] is True
            and _sha(cache_path) == seed_sha,
            f"S1b cached quote changed during clock skew: {after_skew}",
        )

        recovered_end = BASE_TIME + 1200
        simulator.write(now=recovered_end, exchanges=OK_EXCHANGES)
        session.set_time(recovered_end * 1000)
        recovered = _pump(
            app,
            session,
            lambda: (
                state
                if (state := _state(entry.engine))["quote_end"]
                == recovered_end
                and state["data_state"] == "ready"
                else None
            ),
            8.0,
            "S1b recovery from cached clock-skew outage",
        )
        _settle(app, session, 120)
        recovered = _state(entry.engine)
        final_channel = service.channel_state("BTC", "24H")
        _require(
            recovered["has_quote"] is True
            and recovered["stale"] is False
            and recovered["symbol"] == "BTC"
            and _sha(cache_path) != seed_sha
            and service.cached("BTC", "24H") is not None
            and final_channel is not None
            and final_channel["last_error"] is None
            and final_channel["success_count"] >= 1,
            f"S1b recovery state is invalid: {recovered}",
        )
        after = _resource_metrics()
        closed = _close_resources(session, service, simulator)
        session = service = None
        _settle(app, None, 80)
        _record(
            "S1b",
            "Запуск без сети с кешем, устаревание, ошибка часов и восстановление",
            {
                "cached_startup": cached,
                "after_failure": after_failure,
                "stale": stale,
                "clock_skew_channel": skewed_state,
                "after_clock_skew": after_skew,
                "clock_skew_exit3_count": len(skew_exit_ends),
                "recovered": recovered,
                "cache_preserved_on_failures": True,
                "cache_updated_on_recovery": True,
                "resources_before": before,
                "resources_after": after,
                "close": closed,
                "heartbeat": heartbeat.summary(),
                "timings_ms": {
                    "attach": _TIMINGS.get("s1b_attach_ms"),
                },
            },
            [
                "With a valid cached quote, clock_skew keeps the quote and "
                "Core stale indication instead of showing the no-quote "
                "clock hint (documented limitation).",
            ],
        )
    finally:
        _quiet_close(session, service)


def _scenario_s1c(
    app: QGuiApplication,
    root: Path,
    core_dir: Path,
    heartbeat: Heartbeat,
) -> None:
    base = root / "s1c"
    simulator = Simulator(base / "sim")
    simulator.write(now=BASE_TIME, exchanges=DOWN_EXCHANGES, clock_skew=True)
    cache = base / "cache"
    service = _new_service(core_dir, cache, simulator, refresh=0.2)
    session = None
    heartbeat.reset()
    try:
        session = DisplaySession(
            core_dir,
            feeds=service,
            adapter_factory=lambda engine, screen, name: OffscreenAdapter(
                engine
            ),
            time_ms=BASE_TIME * 1000,
        )
        entry = session.attach_screen(FakeScreen("w61-skew-nocache"))

        def skew_overlay():
            channel = service.channel_state("BTC", "24H")
            state = _state(entry.engine)
            if (
                channel is not None
                and channel["failure_count"] >= 1
                and state["data_state"] == "clock_skew"
            ):
                return channel, state
            return None

        channel, state_en = _pump(
            app,
            session,
            skew_overlay,
            8.0,
            "S1c clock-skew overlay without cache",
        )
        _settle(app, session, 100)
        state_en = _state(entry.engine)
        _require(
            state_en["clock_skew"] is True
            and state_en["has_quote"] is False
            and state_en["clock_hint"] == "CHECK THE SYSTEM DATE AND TIME",
            f"S1c English clock-skew state is invalid: {state_en}",
        )
        _require(
            channel["last_status"] == "clock_skew"
            and channel["last_error"] is not None
            and "clock skew" in channel["last_error"],
            f"S1c clock-skew channel state is invalid: {channel}",
        )
        cache_path = service.cache_path("BTC", "24H")
        _require(
            not cache_path.exists()
            and service.cached("BTC", "24H") is None,
            "S1c clock skew created a cache without a quote",
        )
        _require(
            any(
                event.get("returncode") == 3
                for event in simulator.ends("BTC", "24H")
            ),
            "S1c simulator did not report Core exit code 3",
        )

        session.set_language("ru")
        _settle(app, session, 100)
        state_ru = _state(entry.engine)
        _require(
            state_ru["data_state"] == "clock_skew"
            and state_ru["clock_hint"]
            == "ПРОВЕРЬТЕ ДАТУ И ВРЕМЯ НА КОМПЬЮТЕРЕ",
            f"S1c Russian clock-skew hint is invalid: {state_ru}",
        )

        fail_before = channel["failure_count"]
        simulator.write(now=BASE_TIME, exchanges=DOWN_EXCHANGES)

        def generic_failure():
            current = service.channel_state("BTC", "24H")
            state = _state(entry.engine)
            if (
                current is not None
                and current["failure_count"] > fail_before
                and state["data_state"] == "unavailable"
            ):
                return current, state
            return None

        _pump(
            app,
            session,
            generic_failure,
            8.0,
            "S1c transition from clock skew to generic outage",
        )
        _settle(app, session, 100)
        generic = _state(entry.engine)
        _require(
            generic["data_state"] == "unavailable"
            and generic["clock_skew"] is False,
            f"S1c generic outage state is invalid: {generic}",
        )

        simulator.write(now=BASE_TIME, exchanges=OK_EXCHANGES)
        recovered = _pump(
            app,
            session,
            lambda: (
                state
                if (state := _state(entry.engine))["data_state"] == "ready"
                and state["has_quote"] is True
                else None
            ),
            8.0,
            "S1c recovery after clock skew",
        )
        _settle(app, session, 100)
        recovered = _state(entry.engine)
        _require(
            recovered["symbol"] == "BTC"
            and recovered["period"] == "24H"
            and recovered["clock_skew"] is False
            and recovered["stale"] is False
            and cache_path.is_file()
            and service.cached("BTC", "24H") is not None
            and service.channel_state("BTC", "24H")["last_error"] is None,
            f"S1c recovery state is invalid: {recovered}",
        )
        closed = _close_resources(session, service, simulator)
        session = service = None
        _settle(app, None, 80)
        _record(
            "S1c",
            "Индикация ошибки системного времени без кеша и восстановление",
            {
                "clock_skew_en": state_en,
                "clock_skew_ru_hint": state_ru["clock_hint"],
                "clock_skew_channel": channel,
                "generic_outage": generic,
                "recovered": recovered,
                "close": closed,
                "heartbeat": heartbeat.summary(),
            },
            [
                "Generic failure after clock skew switches the no-quote "
                "overlay back to unavailable; recovery clears the hint.",
            ],
        )
    finally:
        _quiet_close(session, service)


def _scenario_s2(
    app: QGuiApplication,
    root: Path,
    core_dir: Path,
    heartbeat: Heartbeat,
) -> None:
    base = root / "s2"
    simulator = Simulator(base / "sim")
    simulator.write(now=BASE_TIME, exchanges=DOWN_EXCHANGES)
    cache = base / "cache"
    service = _new_service(core_dir, cache, simulator, refresh=0.15)
    session = None
    heartbeat.reset()
    try:
        session = DisplaySession(
            core_dir,
            feeds=service,
            adapter_factory=lambda engine, screen, name: OffscreenAdapter(
                engine
            ),
            time_ms=BASE_TIME * 1000,
        )
        entry = session.attach_screen(FakeScreen("w61-prolonged"))
        _pump(
            app,
            session,
            lambda: (
                (channel := service.channel_state("BTC", "24H"))
                and channel["failure_count"] >= 1
                and _state(entry.engine)["data_state"] == "unavailable"
            ),
            8.0,
            "S2 first outage failure",
        )
        _settle(app, session, 100)
        started = time.monotonic()
        target_failures = 50
        sample_counts = {10, 20, 30, 40, 50}
        initial_channel = service.channel_state("BTC", "24H")
        initial_metrics = _resource_metrics()
        samples: list[dict[str, Any]] = [
            {
                "failure_count": initial_channel["failure_count"],
                "elapsed_s": 0.0,
                **initial_metrics,
            }
        ]
        max_children = initial_metrics["direct_children"]
        max_sim_children = len(initial_metrics["sim_child_pairs"])
        max_poll_ms = 0.0
        max_channel_threads = 0
        last_sample = 0.0
        deadline = time.monotonic() + 40.0
        while True:
            app.processEvents()
            poll_started = time.monotonic()
            session.poll()
            max_poll_ms = max(
                max_poll_ms, (time.monotonic() - poll_started) * 1000.0
            )
            channel = service.channel_state("BTC", "24H")
            failures = channel["failure_count"] if channel else 0
            now = time.monotonic()
            if now - last_sample >= 0.05 or failures in sample_counts:
                metrics = _resource_metrics()
                max_children = max(max_children, metrics["direct_children"])
                max_sim_children = max(
                    max_sim_children, len(metrics["sim_child_pairs"])
                )
                max_channel_threads = max(
                    max_channel_threads, len(metrics["channel_threads"])
                )
                if failures in sample_counts:
                    samples.append(
                        {
                            "failure_count": failures,
                            "elapsed_s": round(now - started, 2),
                            **metrics,
                        }
                    )
                    sample_counts.remove(failures)
                last_sample = now
            if (
                failures >= target_failures
                and _state(entry.engine)["data_state"] == "unavailable"
            ):
                break
            if time.monotonic() >= deadline:
                raise CheckError("S2 prolonged failure sequence timed out")
            time.sleep(0.004)

        _settle(app, session, 100)
        channel = service.channel_state("BTC", "24H")
        state = _state(entry.engine)
        _require(
            channel["failure_count"] >= target_failures
            and channel["success_count"] == 0
            and channel["last_status"] == "unavailable"
            and channel["last_error"] is not None
            and "Core quote refresh failed" in channel["last_error"],
            f"S2 prolonged failure channel state is invalid: {channel}",
        )
        _require(
            state["data_state"] == "unavailable"
            and state["has_quote"] is False
            and state["symbol"] is None
            and service.cached("BTC", "24H") is None
            and not service.cache_path("BTC", "24H").exists(),
            f"S2 prolonged failure engine/cache state is invalid: {state}",
        )
        starts = simulator.starts("BTC", "24H")
        _require(
            len(starts) >= target_failures,
            f"S2 only {len(starts)} simulator starts recorded",
        )
        start_times = [float(event["time"]) for event in starts]
        gaps_ms = [
            round((second - first) * 1000.0, 2)
            for first, second in zip(start_times, start_times[1:])
        ]
        end_by_pid = {
            int(event["pid"]): float(event["time"])
            for event in simulator.ends("BTC", "24H")
        }
        overlaps = 0
        for previous, current in zip(starts, starts[1:]):
            previous_end = end_by_pid.get(int(previous["pid"]))
            if (
                previous_end is not None
                and float(current["time"]) < previous_end - 0.01
            ):
                overlaps += 1
        duration = start_times[-1] - start_times[0]
        request_stats = {
            "starts": len(starts),
            "ends": len(end_by_pid),
            "failure_wall_s": round(duration, 2),
            "gap_min_ms": min(gaps_ms),
            "gap_median_ms": round(statistics.median(gaps_ms), 2),
            "gap_max_ms": max(gaps_ms),
            "starts_per_second": round((len(starts) - 1) / duration, 3)
            if duration > 0
            else None,
            "overlapping_same_channel": overlaps,
        }
        _require(
            overlaps == 0
            and max_children <= 1
            and max_sim_children <= 1
            and max_channel_threads <= 1,
            "S2 process/thread footprint exceeded single-channel bounds: "
            f"overlaps={overlaps}, max_children={max_children}, "
            f"max_sim_children={max_sim_children}, "
            f"max_threads={max_channel_threads}",
        )
        _require(
            max_poll_ms < 250.0,
            f"S2 main-thread session.poll blocked for {max_poll_ms:.2f} ms",
        )

        long_now = BASE_TIME + 6 * 3600
        session.set_time(long_now * 1000)
        _settle(app, session, 100)
        before_recovery = _state(entry.engine)
        _require(
            before_recovery["data_state"] == "unavailable"
            and before_recovery["has_quote"] is False,
            "S2 state changed before recovery after long outage",
        )
        starts_before_recovery = len(simulator.starts("BTC", "24H"))
        sim_events_before_recovery = len(simulator.events())
        simulator.write(now=long_now, exchanges=OK_EXCHANGES)
        recovery_started = time.monotonic()
        recovered = _pump(
            app,
            session,
            lambda: (
                state
                if (state := _state(entry.engine))["data_state"] == "ready"
                and state["quote_end"] == long_now
                and state["symbol"] == "BTC"
                else None
            ),
            8.0,
            "S2 recovery after long outage",
        )
        recovery_ms = (time.monotonic() - recovery_started) * 1000.0
        _settle(app, session, 120)
        recovered = _state(entry.engine)
        final_channel = service.channel_state("BTC", "24H")
        _require(
            recovered["has_quote"] is True
            and recovered["stale"] is False
            and recovered["period"] == "24H"
            and recovered["price"] is not None
            and final_channel["channel_id"] == channel["channel_id"]
            and final_channel["success_count"] >= 1
            and final_channel["last_error"] is None
            and final_channel["last_status"] is None
            and service.cache_path("BTC", "24H").is_file()
            and service.cached("BTC", "24H") is not None,
            f"S2 recovery state is invalid: {recovered}, {final_channel}",
        )
        after_recovery = _resource_metrics()
        closed = _close_resources(session, service, simulator)
        session = service = None
        _settle(app, None, 80)
        rss_values = [sample["rss_mib"] for sample in samples]
        rss_delta = round(rss_values[-1] - rss_values[0], 2)
        _record(
            "S2",
            "Продолжительная серия сбоев, ресурсы и восстановление после 6 ч",
            {
                "target_failures": target_failures,
                "channel_final_failures": final_channel["failure_count"],
                "samples": samples,
                "max_direct_children": max_children,
                "max_sim_children": max_sim_children,
                "max_channel_threads": max_channel_threads,
                "max_session_poll_ms": round(max_poll_ms, 2),
                "rss_delta_first_to_last_sample_mib": rss_delta,
                "request_stats": request_stats,
                "starts_before_recovery": starts_before_recovery,
                "events_before_recovery": sim_events_before_recovery,
                "recovered": recovered,
                "recovery_ms": round(recovery_ms, 2),
                "resources_after_recovery": after_recovery,
                "close": closed,
                "heartbeat": heartbeat.summary(),
            },
            [
                "Accelerated simulation: refresh interval 0.15 s instead of "
                f"the default {DEFAULT_REFRESH_SECONDS:g} s.",
                "No exponential backoff: each cycle waits the fixed interval "
                "when the fetch itself finishes faster than the interval.",
                f"Virtual outage advanced by 6 hours ({BASE_TIME} -> "
                f"{long_now}); wall-clock simulation was not 6 hours.",
            ],
        )
    finally:
        _quiet_close(session, service)


def _scenario_s3(
    app: QGuiApplication,
    root: Path,
    core_dir: Path,
    heartbeat: Heartbeat,
) -> None:
    base = root / "s3"
    simulator = Simulator(base / "sim")
    simulator.write(now=BASE_TIME, exchanges=OK_EXCHANGES)
    cache = base / "cache"
    service = _new_service(core_dir, cache, simulator, refresh=0.15)
    session = None
    heartbeat.reset()
    try:
        session = DisplaySession(
            core_dir,
            feeds=service,
            adapter_factory=lambda engine, screen, name: OffscreenAdapter(
                engine
            ),
            time_ms=BASE_TIME * 1000,
        )
        entry = session.attach_screen(FakeScreen("w61-periodic"))
        initial = _pump(
            app,
            session,
            lambda: (
                state
                if (state := _state(entry.engine))["data_state"] == "ready"
                and state["quote_end"] == BASE_TIME
                else None
            ),
            8.0,
            "S3 initial quote",
        )
        _settle(app, session, 100)
        channel = service.channel_state("BTC", "24H")
        cache_path = service.cache_path("BTC", "24H")
        cycles: list[dict[str, Any]] = []
        previous_end = BASE_TIME
        previous_price = _state(entry.engine)["price"]
        for index in range(3):
            channel_before_cycle = service.channel_state("BTC", "24H")
            fail_before = channel_before_cycle["failure_count"]
            success_before = channel_before_cycle["success_count"]
            sha_before_failure = _sha(cache_path)
            simulator.write(
                now=previous_end, exchanges=DOWN_EXCHANGES
            )
            failed = _pump(
                app,
                session,
                lambda: (
                    current
                    if (current := service.channel_state("BTC", "24H"))
                    and current["failure_count"] > fail_before
                    else None
                ),
                8.0,
                f"S3 cycle {index} outage failure",
            )
            _settle(app, session, 120)
            preserved = _state(entry.engine)
            _require(
                preserved["data_state"] == "ready"
                and preserved["has_quote"] is True
                and preserved["quote_end"] == previous_end
                and preserved["price"] == previous_price
                and preserved["stale"] is False
                and _sha(cache_path) == sha_before_failure,
                f"S3 cycle {index} did not preserve quote/cache: {preserved}",
            )
            stale_now = previous_end + 1000
            session.set_time(stale_now * 1000)
            _settle(app, session, 120)
            stale = _state(entry.engine)
            _require(
                stale["stale"] is True
                and stale["data_state"] == "ready"
                and stale["has_quote"] is True
                and stale["quote_end"] == previous_end
                and stale["price"] == previous_price
                and _sha(cache_path) == sha_before_failure,
                f"S3 cycle {index} stale state is invalid: {stale}",
            )
            recovered_end = previous_end + 1200
            simulator.write(now=recovered_end, exchanges=OK_EXCHANGES)
            session.set_time(recovered_end * 1000)
            recovery_started = time.monotonic()
            recovered = _pump(
                app,
                session,
                lambda: (
                    state
                    if (state := _state(entry.engine))["data_state"]
                    == "ready"
                    and state["quote_end"] == recovered_end
                    else None
                ),
                8.0,
                f"S3 cycle {index} recovery",
            )
            recovery_ms = (time.monotonic() - recovery_started) * 1000.0
            _settle(app, session, 100)
            recovered = _state(entry.engine)
            current_channel = service.channel_state("BTC", "24H")
            _require(
                recovered["has_quote"] is True
                and recovered["stale"] is False
                and recovered["symbol"] == "BTC"
                and recovered["period"] == "24H"
                and recovered["price"] is not None
                and current_channel["channel_id"]
                == channel_before_cycle["channel_id"]
                and current_channel["success_count"] > success_before
                and current_channel["last_error"] is None
                and _sha(cache_path) != sha_before_failure
                and service.cached("BTC", "24H") is not None,
                f"S3 cycle {index} recovery is invalid: {recovered}",
            )
            cycles.append(
                {
                    "cycle": index + 1,
                    "failures_before": fail_before,
                    "failures_after": failed["failure_count"],
                    "preserved_quote_end": preserved["quote_end"],
                    "preserved_price": preserved["price"],
                    "stale": True,
                    "recovered_quote_end": recovered["quote_end"],
                    "recovered_price": recovered["price"],
                    "channel_id_preserved": True,
                    "cache_unchanged_on_failure": True,
                    "cache_updated_on_recovery": True,
                    "recovery_ms": round(recovery_ms, 2),
                }
            )
            previous_end = recovered_end
            previous_price = recovered["price"]
        final_channel = service.channel_state("BTC", "24H")
        closed = _close_resources(session, service, simulator)
        session = service = None
        _settle(app, None, 80)
        _record(
            "S3",
            "Периодическое восстановление и повторная потеря сети (3 цикла)",
            {
                "initial": initial,
                "cycles": cycles,
                "channel_final": final_channel,
                "close": closed,
                "heartbeat": heartbeat.summary(),
            },
            [
                "The same channel is reused across outages and recoveries; "
                "the cached quote is never overwritten on failure.",
            ],
        )
    finally:
        _quiet_close(session, service)


def _scenario_s2b(
    app: QGuiApplication,
    root: Path,
    core_dir: Path,
    heartbeat: Heartbeat,
) -> None:
    base = root / "s2b"
    simulator = Simulator(base / "sim")
    simulator.write(
        now=BASE_TIME, delay=0.35, exchanges=DOWN_EXCHANGES
    )
    cache = base / "cache"
    service = _new_service(core_dir, cache, simulator, refresh=0.1)
    session = None
    heartbeat.reset()
    try:
        session = DisplaySession(
            core_dir,
            feeds=service,
            adapter_factory=lambda engine, screen, name: OffscreenAdapter(
                engine
            ),
            time_ms=BASE_TIME * 1000,
        )
        entry = session.attach_screen(FakeScreen("w61-slow"))
        _pump(
            app,
            session,
            lambda: (
                (channel := service.channel_state("BTC", "24H"))
                and channel["failure_count"] >= 1
                and _state(entry.engine)["data_state"] == "unavailable"
            ),
            10.0,
            "S2b first slow outage failure",
        )
        target_failures = 5
        max_children = 0
        max_channel_threads = 0
        max_poll_ms = 0.0
        deadline = time.monotonic() + 15.0
        while True:
            app.processEvents()
            poll_started = time.monotonic()
            session.poll()
            max_poll_ms = max(
                max_poll_ms, (time.monotonic() - poll_started) * 1000.0
            )
            channel = service.channel_state("BTC", "24H")
            metrics = _resource_metrics()
            max_children = max(max_children, metrics["direct_children"])
            max_channel_threads = max(
                max_channel_threads, len(metrics["channel_threads"])
            )
            if channel["failure_count"] >= target_failures:
                break
            if time.monotonic() >= deadline:
                raise CheckError("S2b slow failure sequence timed out")
            time.sleep(0.003)
        _settle(app, session, 80)
        state = _state(entry.engine)
        _require(
            state["data_state"] == "unavailable"
            and state["has_quote"] is False,
            f"S2b engine state is invalid: {state}",
        )
        starts = simulator.starts("BTC", "24H")
        ends = simulator.ends("BTC", "24H")
        _require(
            len(starts) >= target_failures
            and len(ends) >= target_failures,
            f"S2b simulator logs are incomplete: "
            f"starts={len(starts)}, ends={len(ends)}",
        )
        end_by_pid = {
            int(event["pid"]): float(event["time"]) for event in ends
        }
        start_times = [float(event["time"]) for event in starts]
        gaps_ms = [
            round((second - first) * 1000.0, 2)
            for first, second in zip(start_times, start_times[1:])
        ]
        durations_ms = []
        overlaps = 0
        for previous, current in zip(starts, starts[1:]):
            previous_end = end_by_pid.get(int(previous["pid"]))
            if previous_end is not None:
                durations_ms.append(
                    round((previous_end - float(previous["time"])) * 1000.0, 2)
                )
                if float(current["time"]) < previous_end - 0.01:
                    overlaps += 1
        _require(
            len(durations_ms) >= target_failures - 1
            and statistics.median(durations_ms) >= 300.0
            and statistics.median(gaps_ms) >= 300.0
            and overlaps == 0
            and max_children <= 1
            and max_channel_threads <= 1
            and max_poll_ms < 250.0,
            "S2b slow failure pacing/resource check failed: "
            f"durations={durations_ms}, gaps={gaps_ms}, "
            f"overlaps={overlaps}, max_children={max_children}, "
            f"max_threads={max_channel_threads}, max_poll_ms={max_poll_ms}",
        )
        duration = start_times[-1] - start_times[0]
        request_stats = {
            "starts": len(starts),
            "ends": len(ends),
            "configured_refresh_s": 0.1,
            "simulated_delay_s": 0.35,
            "gap_min_ms": min(gaps_ms),
            "gap_median_ms": round(statistics.median(gaps_ms), 2),
            "gap_max_ms": max(gaps_ms),
            "attempt_duration_median_ms": round(
                statistics.median(durations_ms), 2
            ),
            "starts_per_second": round((len(starts) - 1) / duration, 3),
            "overlapping_same_channel": overlaps,
        }
        closed = _close_resources(session, service, simulator)
        session = service = None
        _settle(app, None, 80)
        _record(
            "S2b",
            "Медленные сбои: частота повторов и отсутствие наложения запросов",
            {
                "target_failures": target_failures,
                "request_stats": request_stats,
                "max_direct_children": max_children,
                "max_channel_threads": max_channel_threads,
                "max_session_poll_ms": round(max_poll_ms, 2),
                "state": state,
                "close": closed,
                "heartbeat": heartbeat.summary(),
            },
            [
                "Fetch duration exceeds the configured 0.1 s refresh "
                "interval; the next attempt starts after the previous one "
                "ends without an additional backoff delay.",
            ],
        )
    finally:
        _quiet_close(session, service)


def _scenario_s4(
    app: QGuiApplication,
    root: Path,
    core_dir: Path,
    heartbeat: Heartbeat,
) -> None:
    base = root / "s4"
    simulator = Simulator(base / "sim")
    simulator.write(now=BASE_TIME, exchanges=DOWN_EXCHANGES)
    cache = base / "cache"
    service = _new_service(core_dir, cache, simulator, refresh=0.2)
    session = None
    heartbeat.reset()
    try:
        session = DisplaySession(
            core_dir,
            feeds=service,
            adapter_factory=lambda engine, screen, name: OffscreenAdapter(
                engine
            ),
            time_ms=BASE_TIME * 1000,
        )
        session.select_pair("w61-b", "ETH", "1H")
        session.select_pair("w61-c", "ETH", "1H")
        entry_a = session.attach_screen(FakeScreen("w61-a"))
        entry_b = session.attach_screen(FakeScreen("w61-b"))
        entry_c = session.attach_screen(FakeScreen("w61-c"))
        _require(
            service.active_channels() == [("BTC", "24H"), ("ETH", "1H")],
            f"S4 initial channels are invalid: {service.active_channels()}",
        )
        started = time.monotonic()
        max_children = 0
        max_sim_children = 0
        while time.monotonic() - started < 12.0:
            app.processEvents()
            session.poll()
            metrics = _resource_metrics()
            max_children = max(max_children, metrics["direct_children"])
            max_sim_children = max(
                max_sim_children, len(metrics["sim_child_pairs"])
            )
            btc = service.channel_state("BTC", "24H")
            eth = service.channel_state("ETH", "1H")
            if (
                btc
                and eth
                and btc["failure_count"] >= 4
                and eth["failure_count"] >= 4
                and _state(entry_a.engine)["data_state"] == "unavailable"
                and _state(entry_b.engine)["data_state"] == "unavailable"
                and _state(entry_c.engine)["data_state"] == "unavailable"
            ):
                break
            time.sleep(0.005)
        else:
            raise CheckError("S4 multi-channel outage did not reach 4 failures")
        initial_state = {
            "channels": service.active_channels(),
            "btc_channel": service.channel_state("BTC", "24H"),
            "eth_channel": service.channel_state("ETH", "1H"),
            "btc_engine": _state(entry_a.engine),
            "eth_engine_b": _state(entry_b.engine),
            "eth_engine_c": _state(entry_c.engine),
            "channel_threads": _channel_threads(),
            "reaper_alive": _reaper_alive(),
            "max_direct_children": max_children,
            "max_sim_children": max_sim_children,
        }
        btc_starts = len(simulator.starts("BTC", "24H"))
        eth_starts = len(simulator.starts("ETH", "1H"))
        _require(
            btc_starts >= 4
            and eth_starts >= 4
            and abs(btc_starts - eth_starts) <= 2,
            "S4 shared ETH channel fetch rate differs from BTC: "
            f"BTC={btc_starts}, ETH={eth_starts}",
        )
        _require(
            len(_channel_threads()) == 2
            and not _reaper_alive()
            and max_children <= 2
            and max_sim_children <= 2,
            f"S4 initial resource footprint is invalid: {initial_state}",
        )

        eth_channel_id = service.channel_state("ETH", "1H")["channel_id"]
        _timed(
            "s4_select_asset_ms",
            lambda: session.select_asset("w61-b", "SOL"),
        )
        after_asset_switch = _state(entry_b.engine)
        _require(
            after_asset_switch["data_state"] == "loading"
            and after_asset_switch["has_quote"] is False
            and service.active_channels()
            == [("BTC", "24H"), ("ETH", "1H"), ("SOL", "1H")]
            and service.channel_state("ETH", "1H")["channel_id"]
            == eth_channel_id,
            f"S4 asset switch state is invalid: {after_asset_switch}",
        )
        _pump(
            app,
            session,
            lambda: (
                state
                if (state := _state(entry_b.engine))["data_state"]
                == "unavailable"
                and (service.channel_state("SOL", "1H") or {}).get(
                    "failure_count", 0
                )
                >= 1
                else None
            ),
            8.0,
            "S4 SOL/1H unavailable after asset switch",
        )
        after_asset_channel = service.channel_state("SOL", "1H")

        old_eth_pids = simulator.pids("ETH", "1H")
        _timed(
            "s4_select_period_ms",
            lambda: session.select_period("w61-c", "7D"),
        )
        after_period_switch = _state(entry_c.engine)
        _require(
            after_period_switch["data_state"] == "loading"
            and service.active_channels()
            == [("BTC", "24H"), ("ETH", "7D"), ("SOL", "1H")]
            and service.channel_state("ETH", "1H") is None,
            f"S4 last ETH/1H owner switch state is invalid: "
            f"{after_period_switch}",
        )
        _wait_pids_gone(old_eth_pids, timeout=5.0)
        _wait_until(
            lambda: "coinpaper-quote-ETH-1H" not in _python_threads(),
            timeout=5.0,
            what="old ETH/1H worker thread exit",
        )
        _pump(
            app,
            session,
            lambda: (
                state
                if (state := _state(entry_c.engine))["data_state"]
                == "unavailable"
                and (service.channel_state("ETH", "7D") or {}).get(
                    "failure_count", 0
                )
                >= 1
                else None
            ),
            8.0,
            "S4 ETH/7D unavailable after period switch",
        )
        reaper_after_release = _reaper_alive()

        simulator.write(
            now=BASE_TIME, delay=0.6, exchanges=DOWN_EXCHANGES
        )
        in_flight_pid = None
        in_flight_deadline = time.monotonic() + 5.0
        while time.monotonic() < in_flight_deadline:
            app.processEvents()
            session.poll()
            for event in reversed(simulator.starts("SOL", "1H")):
                candidate = int(event["pid"])
                parts = _child_cmdline(candidate)
                if (
                    len(parts) >= 2
                    and parts[-2:] == ["SOL", "1H"]
                    and Path(f"/proc/{candidate}").exists()
                ):
                    in_flight_pid = candidate
                    break
            if in_flight_pid is not None:
                break
            time.sleep(0.005)
        _require(
            in_flight_pid is not None
            and Path(f"/proc/{in_flight_pid}").exists(),
            "S4 in-flight SOL/1H process was not running",
        )
        switch_started = time.monotonic()
        _timed(
            "s4_inflight_select_period_ms",
            lambda: session.select_period("w61-b", "7D"),
        )
        _wait_pids_gone({in_flight_pid}, timeout=5.0)
        stop_to_pid_gone_ms = (time.monotonic() - switch_started) * 1000.0
        _wait_until(
            lambda: "coinpaper-quote-SOL-1H" not in _python_threads(),
            timeout=5.0,
            what="in-flight SOL/1H worker exit",
        )
        _require(
            service.active_channels()
            == [("BTC", "24H"), ("ETH", "7D"), ("SOL", "7D")]
            and service.channel_state("SOL", "1H") is None,
            f"S4 in-flight channel release failed: "
            f"{service.active_channels()}",
        )
        _pump(
            app,
            session,
            lambda: (
                state
                if (state := _state(entry_b.engine))["data_state"]
                == "unavailable"
                and (service.channel_state("SOL", "7D") or {}).get(
                    "failure_count", 0
                )
                >= 1
                else None
            ),
            8.0,
            "S4 SOL/7D unavailable after in-flight switch",
        )

        simulator.write(now=BASE_TIME, delay=0.0, exchanges=OK_EXCHANGES)
        recovered = _pump(
            app,
            session,
            lambda: (
                (
                    _state(entry_a.engine)["data_state"] == "ready"
                    and _state(entry_b.engine)["data_state"] == "ready"
                    and _state(entry_c.engine)["data_state"] == "ready"
                    and _state(entry_a.engine)["symbol"] == "BTC"
                    and _state(entry_a.engine)["period"] == "24H"
                    and _state(entry_b.engine)["symbol"] == "SOL"
                    and _state(entry_b.engine)["period"] == "7D"
                    and _state(entry_c.engine)["symbol"] == "ETH"
                    and _state(entry_c.engine)["period"] == "7D"
                )
                and {
                    "a": _state(entry_a.engine),
                    "b": _state(entry_b.engine),
                    "c": _state(entry_c.engine),
                }
            ),
            10.0,
            "S4 multi-channel recovery after switches",
        )
        _settle(app, session, 120)
        recovered = {
            name: _state(entry.engine)
            for name, entry in (
                ("a", entry_a),
                ("b", entry_b),
                ("c", entry_c),
            )
        }
        _require(
            all(state["has_quote"] and not state["stale"]
                for state in recovered.values())
            and service.active_channels()
            == [("BTC", "24H"), ("ETH", "7D"), ("SOL", "7D")]
            and len(_channel_threads()) == 3
            and all(state["quote_end"] == BASE_TIME
                    for state in recovered.values()),
            f"S4 final recovery state is invalid: {recovered}",
        )
        after = _resource_metrics()
        closed = _close_resources(session, service, simulator)
        session = service = None
        _settle(app, None, 80)
        _record(
            "S4",
            "Несколько каналов, общий канал и переключение актива/периода без сети",
            {
                "initial": initial_state,
                "initial_starts": {
                    "BTC/24H": btc_starts,
                    "ETH/1H": eth_starts,
                },
                "after_asset_switch": {
                    "engine_b": after_asset_switch,
                    "SOL/1H": after_asset_channel,
                    "channels": ["BTC/24H", "ETH/1H", "SOL/1H"],
                },
                "after_period_switch": {
                    "engine_c": after_period_switch,
                    "old_eth_1h_removed": True,
                    "old_eth_pids_gone": len(old_eth_pids),
                    "reaper_alive_after_release": reaper_after_release,
                    "channels": ["BTC/24H", "ETH/7D", "SOL/1H"],
                },
                "in_flight_switch": {
                    "old_pid": in_flight_pid,
                    "stop_to_pid_gone_ms": round(stop_to_pid_gone_ms, 2),
                    "old_sol_1h_removed": True,
                    "channels": ["BTC/24H", "ETH/7D", "SOL/7D"],
                },
                "recovered": recovered,
                "resources_after": after,
                "close": closed,
                "heartbeat": heartbeat.summary(),
                "timings_ms": {
                    "select_asset": _TIMINGS.get("s4_select_asset_ms"),
                    "select_period": _TIMINGS.get("s4_select_period_ms"),
                    "inflight_select_period": _TIMINGS.get(
                        "s4_inflight_select_period_ms"
                    ),
                },
            },
            [
                "Two screens sharing ETH/1H do not create a second fetch "
                "channel or duplicate request stream.",
                "After release, one coinpaper-quote-reaper thread stays "
                "alive until QuoteService.close(); no worker threads or "
                "child processes accumulate.",
            ],
        )
    finally:
        _quiet_close(session, service)


def _scenario_s5(
    app: QGuiApplication,
    root: Path,
    core_dir: Path,
    heartbeat: Heartbeat,
) -> None:
    base = root / "s5"
    simulator = Simulator(base / "sim")
    simulator.write(now=BASE_TIME, delay=0.8, exchanges=DOWN_EXCHANGES)
    cache = base / "cache"
    service = _new_service(core_dir, cache, simulator, refresh=0.2)
    session = None
    heartbeat.reset()
    try:
        session = DisplaySession(
            core_dir,
            feeds=service,
            adapter_factory=lambda engine, screen, name: OffscreenAdapter(
                engine
            ),
            time_ms=BASE_TIME * 1000,
        )
        session.attach_screen(FakeScreen("w61-inflight"))
        pid = _wait_until(
            lambda: (
                next(
                    (
                        candidate
                        for candidate in simulator.pids("BTC", "24H")
                        if Path(f"/proc/{candidate}").exists()
                    ),
                    None,
                )
            ),
            timeout=5.0,
            what="S5 in-flight simulator process",
        )
        _require(
            Path(f"/proc/{pid}").exists(),
            "S5 in-flight child was not alive before close",
        )
        close_started = time.monotonic()
        closed = _close_resources(session, service, simulator)
        total_close_ms = (
            (time.monotonic() - close_started) * 1000.0
        )
        session = service = None
        _settle(app, None, 80)
        _require(
            not Path(f"/proc/{pid}").exists(),
            "S5 in-flight child survived application close",
        )
        _record(
            "S5",
            "Завершение при активном зависшем запросе",
            {
                "in_flight_pid": pid,
                "in_flight_pid_gone": True,
                "close": closed,
                "total_close_ms": round(total_close_ms, 2),
                "heartbeat": heartbeat.summary(),
            },
            ["Close terminates and reaps the in-flight simulator child."],
        )
    finally:
        _quiet_close(session, service)


def _worker_main(args: argparse.Namespace) -> int:
    _MESSAGES.clear()
    qInstallMessageHandler(_message_handler)
    app = QGuiApplication.instance() or QGuiApplication([])
    heartbeat = Heartbeat()
    heartbeat.start()
    core_dir = Path(args.core_dir).resolve()
    profile = Path(args.profile)
    simulator = Simulator(Path(args.sim_dir))
    service = QuoteService(
        core_dir,
        cache_dir=Path(args.cache_dir),
        refresh_interval=float(args.refresh),
        command_builder=_builder(core_dir, simulator),
        fetch_timeout=6.0,
        stop_grace=0.2,
        shutdown_timeout=1.5,
        python=sys.executable,
    )
    runtime_env = os.environ.copy()
    runtime: WallpaperRuntime | None = None
    pre: dict[str, Any] = {}
    try:
        runtime = WallpaperRuntime(
            core_dir,
            adapter_factory=lambda engine, screen, name: OffscreenAdapter(
                engine
            ),
            settings_path=profile / "config" / "coinpaper-wayland"
            / "settings.json",
            env=runtime_env,
            feeds=service,
            app=app,
            enable_tray=False,
        )
        poller = QTimer()
        poller.setInterval(20)
        poller.timeout.connect(lambda: runtime.session.poll())
        poller.start()
        done = {"value": False}
        guard = QTimer()
        guard.setInterval(20)

        def check_done() -> None:
            if done["value"]:
                return
            channel = service.channel_state("BTC", "24H")
            if channel is None or channel["failure_count"] < args.failures:
                return
            done["value"] = True
            guard.stop()
            poller.stop()
            status_line = runtime.handle_command("status")
            quit_line = runtime.handle_command("quit")
            pre.update(
                {
                    "failure_count": channel["failure_count"],
                    "channel": channel,
                    "status_line": status_line,
                    "quit_line": quit_line,
                    "resources_before_close": _resource_metrics(),
                    "heartbeat_before_close": heartbeat.summary(),
                }
            )

        guard.timeout.connect(check_done)
        guard.start()
        return_code = app.exec()
        heartbeat.stop()
        close_started = time.monotonic()
        runtime.close()
        close_ms = (time.monotonic() - close_started) * 1000.0
        runtime = None
        _wait_pids_gone(simulator.pids(), timeout=5.0)
        _wait_until(
            lambda: _channel_threads() == [] and not _reaper_alive(),
            timeout=5.0,
            what="worker thread cleanup",
        )
        _wait_until(
            lambda: not _direct_child_pids(),
            timeout=3.0,
            what="worker child cleanup",
        )
        status_json = None
        if pre.get("status_line", "").startswith("OK "):
            status_json = json.loads(pre["status_line"][3:])
        payload = {
            "return_code": return_code,
            "done": done["value"],
            "pre": {
                key: value
                for key, value in pre.items()
                if key != "status_line"
            },
            "status": status_json,
            "active_channels_after": service.active_channels(),
            "channel_threads_after": _channel_threads(),
            "reaper_alive_after": _reaper_alive(),
            "sim_pids_alive_after": sorted(simulator.alive_pids()),
            "direct_children_after": sorted(_direct_child_pids()),
            "close_ms": round(close_ms, 2),
            "resources_after": _resource_metrics(),
            "heartbeat": heartbeat.summary(),
            "messages": list(_MESSAGES),
        }
        print(
            "W6.1_WORKER_JSON "
            + json.dumps(payload, ensure_ascii=False, sort_keys=True),
            flush=True,
        )
        return 0 if done["value"] and return_code == 0 else 1
    finally:
        if runtime is not None:
            try:
                runtime.close()
            except Exception:
                pass
        qInstallMessageHandler(None)


def _scenario_s6(
    root: Path,
    core_dir: Path,
) -> None:
    base = root / "s6"
    profile = base / "profile"
    for name in ("home", "config", "cache", "state"):
        (profile / name).mkdir(parents=True, exist_ok=True)
    (profile / "run").mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(profile / "run", 0o700)
    simulator = Simulator(base / "sim")
    simulator.write(now=BASE_TIME, exchanges=DOWN_EXCHANGES)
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
            "unix:path=" + str(base / "no-session-bus")
        ),
    }
    command = [
        sys.executable,
        "-B",
        str(Path(__file__).resolve()),
        "--worker",
        "--core-dir",
        str(core_dir),
        "--sim-dir",
        str(simulator.directory),
        "--profile",
        str(profile),
        "--cache-dir",
        str(profile / "cache" / "coinpaper-wayland"),
        "--refresh",
        "0.2",
        "--failures",
        "20",
    ]
    started = time.monotonic()
    result = subprocess.run(
        command,
        cwd=PROJECT_ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=45,
    )
    wall_ms = (time.monotonic() - started) * 1000.0
    _require(
        result.returncode == 0,
        f"S6 application worker failed ({result.returncode}): "
        f"{result.stderr[-500:] or result.stdout[-500:]}",
    )
    payload = None
    for line in result.stdout.splitlines():
        if line.startswith("W6.1_WORKER_JSON "):
            payload = json.loads(line[len("W6.1_WORKER_JSON "):])
    _require(
        payload is not None,
        "S6 application worker did not emit summary JSON: "
        + result.stdout[-500:],
    )
    _wait_pids_gone(simulator.pids(), timeout=5.0)
    status = payload.get("status") or {}
    screens = status.get("screens") or {}
    _require(
        payload["done"] is True
        and payload["return_code"] == 0
        and payload["pre"]["failure_count"] >= 20
        and len(screens) >= 1
        and all(
            screen.get("data_state") == "unavailable"
            and screen.get("has_quote") is False
            for screen in screens.values()
        )
        and payload["active_channels_after"] == []
        and payload["channel_threads_after"] == []
        and payload["reaper_alive_after"] is False
        and payload["sim_pids_alive_after"] == []
        and payload["direct_children_after"] == []
        and payload["messages"] == [],
        f"S6 application worker summary is invalid: {payload}",
    )
    _record(
        "S6",
        "Штатное завершение процесса приложения после серии сбоев",
        {
            "worker_wall_ms": round(wall_ms, 2),
            "worker": payload,
            "sim_pids_gone_after_exit": True,
            "screens": screens,
        },
        [
            "A real separate process with WallpaperRuntime, QGuiApplication "
            "and the production close path exits cleanly with code 0.",
        ],
    )


def _run_checks(core_repo: Path, json_path: Path | None) -> int:
    _MESSAGES.clear()
    _RESULTS.clear()
    app = QGuiApplication.instance() or QGuiApplication([])
    qInstallMessageHandler(_message_handler)
    heartbeat = Heartbeat()
    heartbeat.start()
    baseline_threads = _python_threads()
    try:
        with tempfile.TemporaryDirectory(
            prefix="coinpaper-w61-"
        ) as temporary:
            root = Path(temporary)
            core_dir = export_core(core_repo, root / "core")
            environment = {
                "python": sys.version.split()[0],
                "pyside6": PySide6.__version__,
                "qt": qVersion(),
                "qpa": app.platformName(),
                "core_tag": CORE_TAG,
                "core_commit": CORE_COMMIT,
                "core_dir_verification": "export_core from Git objects",
                "python_threads_baseline": baseline_threads,
                "screen_size": [SCREEN_SIZE.width(), SCREEN_SIZE.height()],
                "base_time": BASE_TIME,
                "default_refresh_seconds": DEFAULT_REFRESH_SECONDS,
            }
            print(
                "W6.1 environment: "
                + json.dumps(environment, ensure_ascii=False),
                flush=True,
            )
            _scenario_s1a(app, root, core_dir, heartbeat)
            _scenario_s1b(app, root, core_dir, heartbeat)
            _scenario_s1c(app, root, core_dir, heartbeat)
            _scenario_s2(app, root, core_dir, heartbeat)
            _scenario_s2b(app, root, core_dir, heartbeat)
            _scenario_s3(app, root, core_dir, heartbeat)
            _scenario_s4(app, root, core_dir, heartbeat)
            _scenario_s5(app, root, core_dir, heartbeat)
            _scenario_s6(root, core_dir)
            _settle(app, None, 100)
            _check_qt_messages("W6.1 checks")
            _wait_until(
                lambda: _python_threads() == baseline_threads,
                timeout=5.0,
                what="all Python threads cleanup",
            )
            heartbeat.stop()
            final_metrics = _resource_metrics()
            output = {
                "status": "PASS",
                "environment": environment,
                "parameters": {
                    "accelerated_refresh_s": {
                        "startup": 0.2,
                        "cached": 0.2,
                        "clock_skew": 0.2,
                        "prolonged": 0.15,
                        "slow_failures": 0.1,
                        "slow_failure_delay": 0.35,
                        "periodic": 0.15,
                        "multi_channel": 0.2,
                    },
                    "prolonged_failure_target": 50,
                    "periodic_cycles": 3,
                    "worker_failures": 20,
                    "virtual_long_outage_seconds": 6 * 3600,
                    "note": (
                        "All quote/exchange inputs are simulated; refresh "
                        "intervals are accelerated; wall-clock resource "
                        "samples are actual /proc measurements of the test "
                        "processes."
                    ),
                },
                "scenarios": _RESULTS,
                "final_metrics": final_metrics,
                "timings_ms": _TIMINGS,
                "messages": list(_MESSAGES),
            }
            if json_path is not None:
                json_path.parent.mkdir(parents=True, exist_ok=True)
                json_path.write_text(
                    json.dumps(output, ensure_ascii=False, indent=2) + "\n",
                    encoding="utf-8",
                )
                print(f"W6.1 JSON: {json_path}", flush=True)
            print(
                "W6.1 SUMMARY "
                + json.dumps(
                    {
                        "status": output["status"],
                        "scenarios": [
                            result["id"] for result in _RESULTS
                        ],
                        "final_metrics": final_metrics,
                    },
                    ensure_ascii=False,
                ),
                flush=True,
            )
            return 0
    except (
        CheckError,
        CoreExportError,
        RuntimeError,
        ValueError,
        OSError,
        subprocess.SubprocessError,
    ) as error:
        print(f"W6.1 CHECK FAILED: {error}", flush=True)
        return 1
    finally:
        heartbeat.stop()
        qInstallMessageHandler(None)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--core-repo",
        type=Path,
        default=PROJECT_ROOT.parent / "coinpaper-core",
        help="path to the Core Git repository (default: ../coinpaper-core)",
    )
    parser.add_argument(
        "--json",
        type=Path,
        default=None,
        help="write structured results to this path",
    )
    parser.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--core-dir", type=Path, default=None)
    parser.add_argument("--sim-dir", type=Path, default=None)
    parser.add_argument("--profile", type=Path, default=None)
    parser.add_argument("--cache-dir", type=Path, default=None)
    parser.add_argument("--refresh", type=float, default=0.2)
    parser.add_argument("--failures", type=int, default=20)
    args = parser.parse_args(argv)
    if args.worker:
        return _worker_main(args)
    return _run_checks(args.core_repo.resolve(), args.json)


if __name__ == "__main__":
    sys.exit(main())
