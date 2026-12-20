"""Isolated Sway and simulated-exchange check for W4.2 quote channels."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

import shiboken6
from PySide6.QtCore import qInstallMessageHandler, qVersion
from PySide6.QtGui import QGuiApplication, QScreen

from .adapters.layer_shell import LayerShellAdapter, _build_helper
from .check_w1 import CheckError, _require
from .check_w2 import (
    _capture_grim,
    _pump_events,
    _run,
    _stop_process,
    _swaymsg,
)
from .check_w4 import (
    BASELINE_COLOR,
    OUTPUT_SIZE,
    _external_capture,
    _internal_capture,
    _screen_by_name,
    _uniform_color,
    _wait_new_output,
    _wait_sync,
)
from .core import CORE_COMMIT, CORE_TAG, CoreExportError, export_core
from .feeds import (
    DEFAULT_REFRESH_SECONDS,
    QuoteService,
    default_cache_dir,
)
from .session import DisplaySession

PROJECT_ROOT = Path(__file__).resolve().parents[1]
CITY_PATH = PROJECT_ROOT / "fixtures" / "moscow.json"
SIM_SCRIPT = PROJECT_ROOT / "tests" / "sim_quotes.py"
SCOPE = "coinpaper-w42"
BASE_TIME = 1720774800
REFRESH_INTERVAL = 0.25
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
PAIRS = [
    (symbol, period)
    for symbol in ("BTC", "ETH", "SOL")
    for period in ("1H", "24H", "7D", "30D")
]

_MESSAGES: list[str] = []


def _message_handler(mode, context, message) -> None:
    line = f"{mode}: {message}"
    _MESSAGES.append(line)
    print(f"QT {line}", flush=True)


def _check_messages(stage: str) -> None:
    if _MESSAGES:
        raise CheckError(
            f"Qt/QML messages during {stage}: " + " | ".join(_MESSAGES[:5])
        )


class Simulator:
    def __init__(self, directory: Path) -> None:
        self.directory = directory
        self.directory.mkdir(parents=True, exist_ok=True)
        self.control = self.directory / "control.json"
        self.log = self.directory / "requests.jsonl"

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

    def pids(self) -> set[int]:
        return {int(event["pid"]) for event in self.starts()}


def _builder(core_dir: Path, simulator: Simulator):
    def build(symbol: str, period: str, cache_dir: Path) -> list[str]:
        return [
            sys.executable,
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


def _pump_until(
    app: QGuiApplication,
    session: DisplaySession | None,
    predicate,
    timeout_ms: float,
    what: str,
):
    deadline = time.monotonic() + timeout_ms / 1000.0
    while True:
        app.processEvents()
        if session is not None:
            session.poll()
        value = predicate()
        if value:
            return value
        if time.monotonic() >= deadline:
            raise CheckError(f"timeout waiting for {what}")
        time.sleep(0.01)


def _settle(
    app: QGuiApplication,
    session: DisplaySession | None,
    milliseconds: float = 250,
) -> None:
    deadline = time.monotonic() + milliseconds / 1000.0
    while True:
        app.processEvents()
        if session is not None:
            session.poll()
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        time.sleep(min(0.005, remaining))


def _wait_quote(
    app: QGuiApplication,
    session: DisplaySession,
    engine,
    screen: QScreen,
    symbol: str,
    period: str,
    *,
    expected_end: int | None = None,
    timeout_ms: float = 10000,
    what: str | None = None,
) -> dict[str, Any]:
    def ready():
        if not shiboken6.isValid(screen):
            return None
        state = engine.state()
        if state.get("released"):
            return None
        if state.get("symbol") != symbol or state.get("period") != period:
            return None
        if state.get("price") is None or state.get("loaded") != 1:
            return None
        if expected_end is not None and state.get("quote_end") != expected_end:
            return None
        width = screen.size().width()
        height = screen.size().height()
        if (
            state.get("logical_width") != width
            or state.get("logical_height") != height
            or state.get("surface_width") != width
            or state.get("surface_height") != height
            or state.get("output_scale") != 1.0
        ):
            return None
        return state

    _pump_until(
        app,
        session,
        ready,
        timeout_ms,
        what or f"{symbol}/{period} quote",
    )
    _settle(app, session, 250)
    return engine.state()


def _channel_success(
    app: QGuiApplication,
    session: DisplaySession,
    service: QuoteService,
    symbol: str,
    period: str,
    previous: int,
) -> dict[str, Any]:
    def ready():
        state = service.channel_state(symbol, period)
        if state is None or state["success_count"] <= previous:
            return None
        return state

    return _pump_until(
        app,
        session,
        ready,
        10000,
        f"channel {symbol}/{period} refresh",
    )


def _wait_new_start(
    app: QGuiApplication,
    session: DisplaySession,
    simulator: Simulator,
    symbol: str,
    period: str,
    known_pids: set[int],
    *,
    min_delay: float,
    timeout_ms: float = 5000,
) -> dict[str, Any]:
    def find():
        for event in simulator.starts(symbol, period):
            if (
                int(event["pid"]) not in known_pids
                and float(event.get("delay", 0.0)) >= min_delay
            ):
                return event
        return None

    return _pump_until(
        app,
        session,
        find,
        timeout_ms,
        f"simulated delayed start {symbol}/{period}",
    )


def _wait_pids_gone(pids: set[int], timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while True:
        alive = sorted(pid for pid in pids if Path(f"/proc/{pid}").exists())
        if not alive:
            return
        if time.monotonic() >= deadline:
            raise CheckError(f"background quote processes still alive: {alive}")
        time.sleep(0.05)


def _run_check(core_repo: Path) -> None:
    _require(CITY_PATH.is_file(), f"city fixture missing: {CITY_PATH}")
    _require(SIM_SCRIPT.is_file(), f"simulation helper missing: {SIM_SCRIPT}")
    city = json.loads(CITY_PATH.read_text(encoding="utf-8"))
    for tool in ("sway", "swaymsg", "grim", "g++", "pkg-config"):
        _require(shutil.which(tool) is not None, f"required tool missing: {tool}")
    _require(not _MESSAGES, "Qt messages emitted before W4.2 check started")
    _require(
        math.isclose(DEFAULT_REFRESH_SECONDS, 60.0),
        "default quote refresh interval is not one minute",
    )

    qInstallMessageHandler(_message_handler)
    sway = None
    sway_log = None
    session: DisplaySession | None = None
    session2: DisplaySession | None = None
    session3: DisplaySession | None = None
    session4: DisplaySession | None = None
    service: QuoteService | None = None
    service2: QuoteService | None = None
    service3: QuoteService | None = None
    service4: QuoteService | None = None
    try:
        with tempfile.TemporaryDirectory(prefix="coinpaper-w42-") as temporary:
            root = Path(temporary)
            runtime = root / "runtime"
            runtime.mkdir(mode=0o700)
            config_home = root / "config"
            (config_home / "sway").mkdir(parents=True)
            cache_home = root / "cache"
            cache_home.mkdir(mode=0o700)
            data_home = root / "data"
            data_home.mkdir(mode=0o700)
            config_path = config_home / "sway" / "config"
            config_path.write_text(
                "output * resolution 1280x720 scale 1\n"
                "# Coinpaper W4.2 background settings sentinel\n",
                encoding="utf-8",
            )
            config_hash = hashlib.sha256(config_path.read_bytes()).hexdigest()

            sway_env = os.environ.copy()
            sway_env.update(
                {
                    "XDG_RUNTIME_DIR": str(runtime),
                    "XDG_CONFIG_HOME": str(config_home),
                    "XDG_CACHE_HOME": str(root / "xdg-cache"),
                    "XDG_DATA_HOME": str(data_home),
                    "XDG_SESSION_TYPE": "wayland",
                    "WLR_BACKENDS": "headless",
                    "WLR_RENDERER": "pixman",
                    "WLR_LIBINPUT_NO_DEVICES": "1",
                }
            )
            for key in (
                "WAYLAND_DISPLAY",
                "WAYLAND_DEBUG",
                "DISPLAY",
                "HYPRLAND_INSTANCE_SIGNATURE",
                "SWAYSOCK",
                "I3SOCK",
                "QT_QPA_PLATFORM",
                "QT_WAYLAND_SHELL_INTEGRATION",
                "QSG_RHI_BACKEND",
                "LIBGL_ALWAYS_SOFTWARE",
            ):
                sway_env.pop(key, None)
            sway_log_path = root / "sway.log"
            sway_log = sway_log_path.open("w")
            sway = subprocess.Popen(
                ["sway", "-c", str(config_path), "-d"],
                env=sway_env,
                stdout=sway_log,
                stderr=subprocess.STDOUT,
            )
            ipc = None
            wayland = None
            deadline = time.monotonic() + 10.0
            while time.monotonic() < deadline:
                if sway.poll() is not None:
                    raise CheckError(
                        "isolated Sway exited early: "
                        + sway_log_path.read_text(errors="replace")[-1200:]
                    )
                socks = sorted(runtime.glob("sway-ipc.*.sock"))
                ways = sorted(
                    path
                    for path in runtime.glob("wayland-*")
                    if not path.name.endswith(".lock")
                )
                if socks:
                    ipc = socks[0]
                if ways:
                    wayland = ways[0]
                if ipc and wayland:
                    break
                time.sleep(0.05)
            _require(
                ipc is not None and wayland is not None,
                "timed out waiting for isolated Sway sockets",
            )
            command_env = sway_env.copy()
            command_env.update(
                {"SWAYSOCK": str(ipc), "WAYLAND_DISPLAY": wayland.name}
            )
            deadline = time.monotonic() + 5.0
            outputs = None
            while time.monotonic() < deadline:
                result = _run(
                    ["swaymsg", "-s", str(ipc), "-t", "get_outputs"],
                    command_env,
                )
                if result.returncode == 0:
                    outputs = json.loads(result.stdout)
                    break
                time.sleep(0.05)
            _require(
                outputs is not None and len(outputs) == 1,
                f"expected one Sway output, got {outputs!r}",
            )
            output1_name = outputs[0]["name"]
            capture_env = sway_env.copy()
            capture_env["WAYLAND_DISPLAY"] = wayland.name
            capture_env.pop("WAYLAND_DEBUG", None)

            for key, value in sway_env.items():
                os.environ[key] = value
            os.environ.update(
                {
                    "WAYLAND_DISPLAY": wayland.name,
                    "QT_QPA_PLATFORM": "wayland",
                    "QT_WAYLAND_SHELL_INTEGRATION": "layer-shell",
                    "QSG_RHI_BACKEND": "opengl",
                    "LIBGL_ALWAYS_SOFTWARE": "1",
                }
            )
            for key in (
                "DISPLAY",
                "HYPRLAND_INSTANCE_SIGNATURE",
                "SWAYSOCK",
                "I3SOCK",
            ):
                os.environ.pop(key, None)
            os.environ.pop("WAYLAND_DEBUG", None)

            app = QGuiApplication([])
            _require(
                app.platformName() == "wayland",
                f"Qt platform is {app.platformName()}, expected wayland",
            )
            print(
                f"Environment: Qt {qVersion()}, QPA wayland, isolated Sway "
                f"headless/pixman, Core {CORE_TAG} {CORE_COMMIT}",
                flush=True,
            )
            core_dir = export_core(core_repo, root / "core")
            _build_helper()
            expected_cache = root / "xdg-cache" / "coinpaper-wayland"
            simulator = Simulator(root / "sim")
            simulator.write(now=BASE_TIME, delay=0.0)
            builder = _builder(core_dir, simulator)

            def adapter_factory(engine, screen, name: str):
                return LayerShellAdapter(
                    engine, scope=f"{SCOPE}-{name}", screen=screen
                )

            service = QuoteService(
                core_dir,
                refresh_interval=REFRESH_INTERVAL,
                command_builder=builder,
                fetch_timeout=10.0,
            )
            _require(
                service.cache_dir == expected_cache,
                f"XDG cache directory mismatch: {service.cache_dir}",
            )
            _require(
                service.supported_symbols == ("BTC", "ETH", "SOL")
                and service.supported_periods
                == ("1H", "24H", "7D", "30D")
                and service.exchanges
                == ("Coinbase", "Kraken", "Bitstamp"),
                "Core quote capabilities differ from expected",
            )
            print(
                f"PASS core/cache: XDG cache {service.cache_dir}",
                flush=True,
            )

            current_now = BASE_TIME
            simulator.write(
                now=current_now, delay=1.0, exchanges=OK_EXCHANGES
            )
            known_pids = simulator.pids()
            session = DisplaySession(
                core_dir,
                feeds=service,
                city=city,
                adapter_factory=adapter_factory,
                time_ms=current_now * 1000,
            )
            screen1 = _screen_by_name(output1_name)
            entry1 = session.attach_screen(screen1)
            engine1 = entry1.engine
            adapter1 = entry1.adapter
            surface1 = engine1.surface
            cache_btc = service.cache_path("BTC", "24H")
            _wait_new_start(
                app,
                session,
                simulator,
                "BTC",
                "24H",
                known_pids,
                min_delay=1.0,
            )
            _require(
                engine1.state().get("symbol") is None
                and not cache_btc.exists()
                and service.channel_state("BTC", "24H")["in_flight"]
                and service.channel_state("BTC", "24H")["success_count"] == 0,
                "fresh cache unexpectedly produced a quote",
            )
            print(
                "PASS startup without cache: no cached quote, fetch pending",
                flush=True,
            )
            state = _wait_quote(
                app, session, engine1, screen1, "BTC", "24H"
            )
            _require(
                state.get("exchange") == "Coinbase"
                and state.get("quote_end") == current_now
                and not state.get("stale"),
                f"unexpected initial quote: {state}",
            )
            cached = service.cached("BTC", "24H")
            _require(
                cache_btc.is_file()
                and cached is not None
                and cached.get("exchange") == "Coinbase",
                "initial quote was not saved to the Wayland cache",
            )
            _, internal_stats = _internal_capture(
                engine1, "startup without cache internal"
            )
            _, external_stats = _external_capture(
                capture_env, output1_name, "startup without cache output"
            )
            print(
                "PASS startup without cache: fetched BTC/24H "
                f"${state['price']:.2f} Coinbase and wrote cache "
                f"({internal_stats['colors']}/{external_stats['colors']} colors)",
                flush=True,
            )
            simulator.write(now=current_now, delay=0.0, exchanges=OK_EXCHANGES)

            # All 12 asset/period combinations on one engine, adapter and surface.
            verified_pairs: list[str] = []
            for symbol, period in PAIRS:
                current = (
                    engine1.state().get("symbol"),
                    engine1.state().get("period"),
                )
                if current != (symbol, period):
                    previous = current
                    session.select_pair(output1_name, symbol, period)
                    if previous[0] is not None:
                        _require(
                            service.channel_state(previous[0], previous[1])
                            is None,
                            f"previous channel {previous} was not released",
                        )
                state = _wait_quote(
                    app, session, engine1, screen1, symbol, period
                )
                channel = _pump_until(
                    app,
                    session,
                    lambda symbol=symbol, period=period: (
                        (item := service.channel_state(symbol, period))
                        and item["success_count"] >= 1
                        and item
                    ),
                    10000,
                    f"network refresh {symbol}/{period}",
                )
                _require(
                    service.active_channels() == [(symbol, period)],
                    f"unexpected channels for {symbol}/{period}: "
                    f"{service.active_channels()}",
                )
                _require(
                    service.cached(symbol, period) is not None,
                    f"cache missing for {symbol}/{period}",
                )
                _require(
                    session.engine(output1_name) is engine1
                    and session.entry(output1_name).adapter is adapter1
                    and engine1.surface is surface1
                    and shiboken6.isValid(surface1),
                    f"{symbol}/{period}: engine or surface was recreated",
                )
                _require(
                    state.get("exchange") == "Coinbase"
                    and channel.get("end") == state.get("quote_end"),
                    f"{symbol}/{period}: quote and channel disagree",
                )
                _internal_capture(
                    engine1, f"{symbol}/{period} internal"
                )
                _external_capture(
                    capture_env,
                    output1_name,
                    f"{symbol}/{period} output",
                )
                verified_pairs.append(f"{symbol}/{period}")
            _check_messages("12 asset/period combinations")
            print(
                "PASS 12 combinations: "
                + ", ".join(verified_pairs)
                + " on the same engine/adapter/surface",
                flush=True,
            )

            session.select_pair(output1_name, "BTC", "24H")
            _wait_quote(app, session, engine1, screen1, "BTC", "24H")
            current_channel = service.channel_state("BTC", "24H")
            _channel_success(
                app,
                session,
                service,
                "BTC",
                "24H",
                (current_channel or {}).get("success_count", 0) - 1
                if current_channel is not None
                and current_channel.get("success_count", 0) >= 1
                else 0,
            )

            # Second virtual output joining the same BTC/24H channel.
            _swaymsg(ipc, command_env, "create_output")
            output2 = _wait_new_output(ipc, command_env, {output1_name})
            output2_name = output2["name"]
            _swaymsg(
                ipc,
                command_env,
                "output",
                output2_name,
                "resolution",
                f"{OUTPUT_SIZE[0]}x{OUTPUT_SIZE[1]}",
            )
            _swaymsg(
                ipc, command_env, "output", output2_name, "scale", "1.0"
            )
            _swaymsg(
                ipc,
                command_env,
                "output",
                output2_name,
                "position",
                "1280",
                "0",
            )
            screen2 = _screen_by_name(output2_name)
            entry2 = session.attach_screen(screen2)
            engine2 = entry2.engine
            adapter2 = entry2.adapter
            surface2 = engine2.surface
            _wait_quote(app, session, engine2, screen2, "BTC", "24H")
            session.select_scene(output2_name, "Landscape")
            _wait_sync(engine2, screen2, "Landscape")
            _pump_until(
                app,
                session,
                lambda: (
                    (channel := service.channel_state("BTC", "24H"))
                    and not channel["in_flight"]
                    and channel
                ),
                3000,
                "BTC/24H idle before shared-channel count",
            )
            _require(
                service.active_channels() == [("BTC", "24H")],
                f"two monitors with one pair used "
                f"{service.active_channels()}",
            )
            channel_before = service.channel_state("BTC", "24H")
            attempts_before = channel_before["fetch_attempts"]
            starts_before = len(simulator.starts("BTC", "24H"))
            current_now += 1200
            session.set_time(current_now * 1000)
            simulator.write(now=current_now, delay=0.0, exchanges=OK_EXCHANGES)

            def shared_ready():
                channel = service.channel_state("BTC", "24H")
                if channel is None:
                    return None
                attempts = channel["fetch_attempts"] - attempts_before
                starts = len(simulator.starts("BTC", "24H")) - starts_before
                if attempts < 2 or starts < attempts:
                    return None
                state1 = engine1.state()
                state2 = engine2.state()
                if (
                    state1.get("symbol") != "BTC"
                    or state1.get("period") != "24H"
                    or state2.get("symbol") != "BTC"
                    or state2.get("period") != "24H"
                    or state1.get("quote_end") != current_now
                    or state2.get("quote_end") != current_now
                ):
                    return None
                return attempts, starts

            attempts, starts = _pump_until(
                app,
                session,
                shared_ready,
                10000,
                "shared channel updates on two monitors",
            )
            _settle(app, session, 300)
            _require(
                starts == attempts,
                f"duplicate quote processes: {starts} starts for "
                f"{attempts} channel attempts",
            )
            state1 = engine1.state()
            state2 = engine2.state()
            _require(
                state1.get("price") == state2.get("price")
                and state1.get("exchange") == "Coinbase"
                and state2.get("exchange") == "Coinbase"
                and not state1.get("stale")
                and not state2.get("stale"),
                f"shared quote differs between monitors: "
                f"{state1.get('price')} vs {state2.get('price')}",
            )
            _require(
                channel_before["channel_id"]
                == service.channel_state("BTC", "24H")["channel_id"],
                "shared channel was recreated",
            )
            _internal_capture(engine1, "shared monitor1")
            _internal_capture(engine2, "shared monitor2")
            _external_capture(
                capture_env, output1_name, "shared monitor1 output"
            )
            _external_capture(
                capture_env, output2_name, "shared monitor2 output"
            )
            print(
                "PASS two monitors shared channel: one BTC/24H channel, "
                f"{attempts} refreshes -> {starts} processes, both show "
                f"${state1['price']:.2f}",
                flush=True,
            )

            # Different channels on two monitors, then independent release.
            current_now += 1200
            session.set_time(current_now * 1000)
            simulator.write(now=current_now, delay=0.0, exchanges=OK_EXCHANGES)
            session.select_asset(output2_name, "ETH")
            _wait_quote(
                app,
                session,
                engine2,
                screen2,
                "ETH",
                "24H",
                expected_end=current_now,
            )
            session.select_period(output2_name, "1H")
            _wait_quote(
                app,
                session,
                engine2,
                screen2,
                "ETH",
                "1H",
                expected_end=current_now,
            )
            _wait_quote(
                app,
                session,
                engine1,
                screen1,
                "BTC",
                "24H",
                expected_end=current_now,
            )
            _require(
                service.channel_state("ETH", "24H") is None,
                "ETH/24H channel was not released after period change",
            )
            _require(
                service.active_channels()
                == [("BTC", "24H"), ("ETH", "1H")],
                f"unexpected independent channels: "
                f"{service.active_channels()}",
            )
            channel1 = service.channel_state("BTC", "24H")
            channel2 = service.channel_state("ETH", "1H")
            _require(
                channel1 is not None
                and channel2 is not None
                and channel1["channel_id"] != channel2["channel_id"]
                and channel1["thread_alive"]
                and channel2["thread_alive"],
                "different pairs do not have independent channels",
            )
            state1 = engine1.state()
            state2 = engine2.state()
            _require(
                state1.get("symbol") == "BTC"
                and state1.get("period") == "24H"
                and state2.get("symbol") == "ETH"
                and state2.get("period") == "1H"
                and state1.get("price") != state2.get("price"),
                "monitors do not show independent pairs",
            )
            _internal_capture(engine1, "independent monitor1")
            _internal_capture(engine2, "independent monitor2")
            _external_capture(
                capture_env, output1_name, "independent monitor1 output"
            )
            _external_capture(
                capture_env, output2_name, "independent monitor2 output"
            )
            print(
                "PASS two monitors different channels: BTC/24H and ETH/1H "
                f"on separate channels; ETH/24H released after switch",
                flush=True,
            )

            session.select_pair(output2_name, "BTC", "24H")
            _wait_quote(
                app,
                session,
                engine2,
                screen2,
                "BTC",
                "24H",
                expected_end=current_now,
            )
            _require(
                service.active_channels() == [("BTC", "24H")]
                and service.channel_state("ETH", "1H") is None,
                "unused ETH/1H channel survived after monitor changed pair",
            )
            print(
                "PASS channel release: unused ETH/1H channel stopped; "
                "both monitors share BTC/24H again",
                flush=True,
            )

            # Network loss keeps the graph and shows stale data; recovery is automatic.
            quote_before = engine1.state()
            simulator.write(
                now=current_now, delay=0.0, exchanges=DOWN_EXCHANGES
            )
            failure_before = service.channel_state("BTC", "24H")[
                "failure_count"
            ]
            _pump_until(
                app,
                session,
                lambda: (
                    (channel := service.channel_state("BTC", "24H"))
                    and channel["failure_count"] > failure_before
                    and channel
                ),
                10000,
                "network failure observation",
            )
            _settle(app, session, 300)
            _require(
                engine1.state().get("price") == quote_before.get("price")
                and engine1.state().get("quote_end")
                == quote_before.get("quote_end")
                and engine2.state().get("price") == quote_before.get("price")
                and not engine1.state().get("stale"),
                "network loss cleared or changed the displayed quote",
            )
            _internal_capture(engine1, "offline graph")
            _external_capture(
                capture_env, output1_name, "offline graph output"
            )
            session.set_time((current_now + 901) * 1000)
            _pump_until(
                app,
                session,
                lambda: engine1.state().get("stale")
                and engine2.state().get("stale"),
                5000,
                "stale marker after network loss",
            )
            _settle(app, session, 300)
            _require(
                engine1.state().get("price") == quote_before.get("price")
                and engine1.state().get("quote_end")
                == quote_before.get("quote_end"),
                "stale state lost the last quote",
            )
            _internal_capture(engine1, "stale graph")
            _external_capture(
                capture_env, output1_name, "stale graph output"
            )
            print(
                "PASS network loss: graph kept, quote stale after 15 minutes",
                flush=True,
            )

            current_now += 1200
            session.set_time(current_now * 1000)
            success_before = service.channel_state("BTC", "24H")[
                "success_count"
            ]
            simulator.write(
                now=current_now, delay=0.0, exchanges=OK_EXCHANGES
            )
            _channel_success(
                app,
                session,
                service,
                "BTC",
                "24H",
                success_before,
            )
            _pump_until(
                app,
                session,
                lambda: engine1.state().get("quote_end") == current_now
                and engine2.state().get("quote_end") == current_now
                and not engine1.state().get("stale")
                and not engine2.state().get("stale"),
                10000,
                "automatic recovery after network restoration",
            )
            _settle(app, session, 300)
            _require(
                engine1.state().get("exchange") == "Coinbase"
                and session.engine(output1_name) is engine1
                and engine1.surface is surface1,
                "recovery recreated the engine or changed exchange",
            )
            _internal_capture(engine1, "recovered graph")
            _external_capture(
                capture_env, output1_name, "recovered graph output"
            )
            print(
                "PASS network recovery: refreshes resumed automatically, "
                f"quote fresh at ${engine1.state()['price']:.2f}",
                flush=True,
            )

            # Failover to Kraken and Bitstamp, then return to Coinbase.
            def wait_exchange(
                exchange: str, now_value: int, previous: int
            ):
                def ready():
                    channel = service.channel_state("BTC", "24H")
                    if channel is None or channel["success_count"] <= previous:
                        return None
                    state1 = engine1.state()
                    state2 = engine2.state()
                    if (
                        state1.get("exchange") == exchange
                        and state2.get("exchange") == exchange
                        and state1.get("quote_end") == now_value
                        and state2.get("quote_end") == now_value
                        and state1.get("symbol") == "BTC"
                        and state1.get("period") == "24H"
                    ):
                        return state1
                    return None

                _pump_until(
                    app, session, ready, 10000, f"exchange {exchange}"
                )
                _settle(app, session, 300)
                return engine1.state()

            current_now += 1200
            session.set_time(current_now * 1000)
            previous_success = service.channel_state("BTC", "24H")[
                "success_count"
            ]
            simulator.write(
                now=current_now,
                delay=0.0,
                exchanges={
                    "Coinbase": "halt",
                    "Kraken": "ok",
                    "Bitstamp": "ok",
                },
            )
            state = wait_exchange("Kraken", current_now, previous_success)
            _require(
                service.cached("BTC", "24H")["exchange"] == "Kraken",
                "cache was not updated to Kraken",
            )
            _external_capture(
                capture_env, output1_name, "Kraken failover output"
            )
            print(
                "PASS failover: Coinbase without trading volume -> Kraken "
                f"(${state['price']:.2f})",
                flush=True,
            )

            current_now += 1200
            session.set_time(current_now * 1000)
            previous_success = service.channel_state("BTC", "24H")[
                "success_count"
            ]
            simulator.write(
                now=current_now,
                delay=0.0,
                exchanges={
                    "Coinbase": "error",
                    "Kraken": "error",
                    "Bitstamp": "ok",
                },
            )
            state = wait_exchange("Bitstamp", current_now, previous_success)
            _require(
                service.cached("BTC", "24H")["exchange"] == "Bitstamp",
                "cache was not updated to Bitstamp",
            )
            _external_capture(
                capture_env, output1_name, "Bitstamp failover output"
            )
            print(
                "PASS failover: Coinbase and Kraken unavailable -> Bitstamp "
                f"(${state['price']:.2f})",
                flush=True,
            )

            current_now += 1200
            session.set_time(current_now * 1000)
            previous_success = service.channel_state("BTC", "24H")[
                "success_count"
            ]
            simulator.write(
                now=current_now, delay=0.0, exchanges=OK_EXCHANGES
            )
            state = wait_exchange("Coinbase", current_now, previous_success)
            _require(
                service.cached("BTC", "24H")["exchange"] == "Coinbase",
                "cache did not return to Coinbase",
            )
            _external_capture(
                capture_env, output1_name, "Coinbase recovery output"
            )
            print(
                "PASS failover recovery: returned to Coinbase "
                f"(${state['price']:.2f})",
                flush=True,
            )

            # Delayed BTC/24H response must not apply after asset switch.
            _pump_until(
                app,
                session,
                lambda: (
                    (channel := service.channel_state("BTC", "24H"))
                    and not channel["in_flight"]
                    and channel
                ),
                3000,
                "BTC/24H idle before delayed asset switch",
            )
            known_pids = simulator.pids()
            current_now += 1200
            session.set_time(current_now * 1000)
            simulator.write(now=current_now, delay=0.6, exchanges=OK_EXCHANGES)
            _wait_new_start(
                app,
                session,
                simulator,
                "BTC",
                "24H",
                known_pids,
                min_delay=0.5,
            )
            simulator.write(now=current_now, delay=0.0, exchanges=OK_EXCHANGES)
            session.select_pair(output1_name, "ETH", "24H")
            state1 = _wait_quote(
                app,
                session,
                engine1,
                screen1,
                "ETH",
                "24H",
                expected_end=current_now,
            )
            eth_price = state1["price"]
            state2 = _wait_quote(
                app,
                session,
                engine2,
                screen2,
                "BTC",
                "24H",
                expected_end=current_now,
            )
            state1_after = engine1.state()
            _require(
                state1_after.get("symbol") == "ETH"
                and state1_after.get("period") == "24H"
                and state1_after.get("price") == eth_price
                and state1_after.get("quote_end") == current_now
                and engine1.surface is surface1
                and engine1 is session.engine(output1_name),
                "late BTC response overwrote the switched asset",
            )
            _require(
                state2.get("symbol") == "BTC"
                and state2.get("quote_end") == current_now
                and state2.get("price") != eth_price,
                "subscribed monitor did not receive the delayed BTC quote",
            )
            _require(
                service.active_channels()
                == [("BTC", "24H"), ("ETH", "24H")],
                f"unexpected channels after delayed asset switch: "
                f"{service.active_channels()}",
            )
            _internal_capture(engine1, "late asset switch ETH")
            _external_capture(
                capture_env, output1_name, "late asset switch output"
            )
            print(
                "PASS late response: delayed BTC/24H ignored after switch "
                "to ETH/24H",
                flush=True,
            )

            # Delayed ETH/24H response must not apply after period switch.
            session.select_pair(output2_name, "ETH", "24H")
            _wait_quote(
                app,
                session,
                engine2,
                screen2,
                "ETH",
                "24H",
                expected_end=current_now,
            )
            _require(
                service.active_channels() == [("ETH", "24H")],
                f"ETH/24H should be the only active channel: "
                f"{service.active_channels()}",
            )
            _pump_until(
                app,
                session,
                lambda: (
                    (channel := service.channel_state("ETH", "24H"))
                    and not channel["in_flight"]
                    and channel
                ),
                3000,
                "ETH/24H idle before delayed period switch",
            )
            known_pids = simulator.pids()
            current_now += 1200
            session.set_time(current_now * 1000)
            simulator.write(now=current_now, delay=0.6, exchanges=OK_EXCHANGES)
            _wait_new_start(
                app,
                session,
                simulator,
                "ETH",
                "24H",
                known_pids,
                min_delay=0.5,
            )
            simulator.write(now=current_now, delay=0.0, exchanges=OK_EXCHANGES)
            session.select_period(output1_name, "1H")
            state1 = _wait_quote(
                app,
                session,
                engine1,
                screen1,
                "ETH",
                "1H",
                expected_end=current_now,
            )
            hour_price = state1["price"]
            state2 = _wait_quote(
                app,
                session,
                engine2,
                screen2,
                "ETH",
                "24H",
                expected_end=current_now,
            )
            state1_after = engine1.state()
            _require(
                state1_after.get("symbol") == "ETH"
                and state1_after.get("period") == "1H"
                and state1_after.get("price") == hour_price
                and state1_after.get("quote_end") == current_now
                and engine1.surface is surface1,
                "late ETH/24H response overwrote the switched period",
            )
            _require(
                state2.get("symbol") == "ETH"
                and state2.get("period") == "24H"
                and state2.get("quote_end") == current_now
                and state2.get("price") != hour_price,
                "subscribed monitor did not receive delayed ETH/24H quote",
            )
            _require(
                service.active_channels()
                == [("ETH", "1H"), ("ETH", "24H")],
                f"unexpected channels after delayed period switch: "
                f"{service.active_channels()}",
            )
            _internal_capture(engine1, "late period switch ETH/1H")
            _external_capture(
                capture_env, output1_name, "late period switch output"
            )
            print(
                "PASS late response: delayed ETH/24H ignored after switch "
                "to ETH/1H",
                flush=True,
            )

            # Clean release of both monitors, then startup from the saved cache.
            final_surface1 = engine1.surface
            final_surface2 = engine2.surface
            reports = session.close()
            _require(
                len(reports) == 2
                and all(
                    item.get("detached") is True
                    and item.get("surface_destroyed") is True
                    and item.get("engine_released") is True
                    and item.get("adapter_closed") is True
                    and item.get("signals_cleared") is True
                    and item.get("unsubscribed") is True
                    for item in reports
                ),
                f"final release is incomplete: {reports}",
            )
            _pump_events(300)
            _require(
                not shiboken6.isValid(final_surface1)
                and not shiboken6.isValid(final_surface2)
                and engine1.state().get("released") is True
                and engine2.state().get("released") is True
                and not session.active_names()
                and service.active_channels() == [],
                "session release left engines, surfaces or channels",
            )
            for output_name in (output1_name, output2_name):
                frame = _capture_grim(capture_env, output_name)
                _require(
                    (frame.width(), frame.height()) == OUTPUT_SIZE
                    and _uniform_color(frame) == {BASELINE_COLOR},
                    f"{output_name}: baseline was not restored after release",
                )
            eth_cache_path = service.cache_path("ETH", "24H")
            eth_cache_before = eth_cache_path.read_bytes()
            service.close()
            service = None
            session = None
            _wait_pids_gone(simulator.pids())
            print(
                "PASS release: both monitors, channels and background "
                "processes ended; black baseline restored",
                flush=True,
            )

            # Fresh service must show the saved cache before the network reply.
            known_pids = simulator.pids()
            simulator.write(
                now=current_now, delay=2.0, exchanges=OK_EXCHANGES
            )
            service2 = QuoteService(
                core_dir,
                refresh_interval=5.0,
                command_builder=builder,
                fetch_timeout=10.0,
            )
            _require(
                service2.cache_dir == expected_cache,
                "second service used another cache directory",
            )
            cached_expected = service2.cached("ETH", "24H")
            _require(
                cached_expected is not None
                and cached_expected["exchange"] == "Coinbase",
                "saved ETH/24H cache is missing before startup",
            )
            session2 = DisplaySession(
                core_dir,
                feeds=service2,
                city=city,
                adapter_factory=adapter_factory,
                symbol="ETH",
                period="24H",
                time_ms=current_now * 1000,
            )
            screen1_cached = _screen_by_name(output1_name)
            entry_cached = session2.attach_screen(screen1_cached)
            engine_cached = entry_cached.engine
            surface_cached = engine_cached.surface
            cached_state = _pump_until(
                app,
                session2,
                lambda: (
                    engine_cached.state()
                    if engine_cached.state().get("symbol") == "ETH"
                    and engine_cached.state().get("period") == "24H"
                    and engine_cached.state().get("price") is not None
                    and engine_cached.state().get("loaded") == 1
                    else None
                ),
                1000,
                "cached quote displayed before network",
            )
            _require(
                cached_state.get("quote_end") == cached_expected["end"]
                and cached_state.get("exchange")
                == cached_expected["exchange"]
                and not cached_state.get("stale")
                and service2.channel_state("ETH", "24H")["in_flight"]
                and service2.channel_state("ETH", "24H")["success_count"]
                == 0
                and eth_cache_path.read_bytes() == eth_cache_before,
                "startup with cache did not show cache before slow network",
            )
            delay_start = _wait_new_start(
                app,
                session2,
                simulator,
                "ETH",
                "24H",
                known_pids,
                min_delay=2.0,
                timeout_ms=2000,
            )
            _require(
                service2.channel_state("ETH", "24H")["in_flight"]
                and service2.channel_state("ETH", "24H")["success_count"]
                == 0,
                "delayed network reply completed before cache assertion",
            )
            _settle(app, session2, 250)
            _internal_capture(engine_cached, "startup cache internal")
            _external_capture(
                capture_env, output1_name, "startup cache output"
            )
            print(
                "PASS startup with cache: showed saved ETH/24H "
                f"${cached_state['price']:.2f} before delayed refresh",
                flush=True,
            )

            reports2 = session2.close()
            _require(
                len(reports2) == 1
                and reports2[0].get("detached") is True
                and reports2[0].get("surface_destroyed") is True
                and reports2[0].get("engine_released") is True
                and reports2[0].get("unsubscribed") is True,
                f"cached startup release failed: {reports2}",
            )
            _pump_events(200)
            _require(
                not shiboken6.isValid(surface_cached)
                and engine_cached.state().get("released") is True
                and service2.active_channels() == [],
                "cached startup left surfaces or channels",
            )
            _require(
                eth_cache_path.read_bytes() == eth_cache_before,
                "interrupted in-flight refresh damaged the cache",
            )
            service2.close()
            _wait_pids_gone(simulator.pids() | {int(delay_start["pid"])})
            for symbol, period in PAIRS:
                _require(
                    service2.cached(symbol, period) is not None,
                    f"cache for {symbol}/{period} is invalid after tests",
                )
            _require(
                not Path(f"/proc/{int(delay_start['pid'])}").exists(),
                "delayed quote process survived session close",
            )
            service2 = None
            session2 = None
            print(
                "PASS termination/cache: in-flight process stopped, cache "
                "untouched, all 12 cached pairs valid",
                flush=True,
            )

            # A fresh cached quote must load with the default wall clock.
            cache_now = int(time.time()) - 30
            sol_cache = expected_cache / "sol-7d.json"
            _require(sol_cache.is_file(), "SOL/7D cache is missing")
            sol_cache.unlink()
            simulator.write(
                now=cache_now, delay=0.0, exchanges=OK_EXCHANGES
            )
            service3 = QuoteService(
                core_dir,
                refresh_interval=5.0,
                command_builder=builder,
                fetch_timeout=10.0,
            )
            session3 = DisplaySession(
                core_dir,
                feeds=service3,
                city=city,
                adapter_factory=adapter_factory,
                symbol="SOL",
                period="7D",
                time_ms=cache_now * 1000,
            )
            screen1_cache = _screen_by_name(output1_name)
            entry3 = session3.attach_screen(screen1_cache)
            _wait_quote(
                app,
                session3,
                entry3.engine,
                screen1_cache,
                "SOL",
                "7D",
                expected_end=cache_now,
            )
            reports3 = session3.close()
            _require(
                len(reports3) == 1 and reports3[0]["detached"]
                and reports3[0]["surface_destroyed"],
                "default-clock cache setup release failed",
            )
            service3.close()
            _wait_pids_gone(simulator.pids())
            service3 = None
            session3 = None

            sol_before = sol_cache.read_bytes()
            simulator.write(
                now=cache_now, delay=4.0, exchanges=OK_EXCHANGES
            )
            service4 = QuoteService(
                core_dir,
                refresh_interval=5.0,
                command_builder=builder,
                fetch_timeout=10.0,
            )
            session4 = DisplaySession(
                core_dir,
                feeds=service4,
                city=city,
                adapter_factory=adapter_factory,
                symbol="SOL",
                period="7D",
            )
            screen1_default = _screen_by_name(output1_name)
            entry4 = session4.attach_screen(screen1_default)
            engine4 = entry4.engine
            default_state = _pump_until(
                app,
                session4,
                lambda: (
                    engine4.state()
                    if engine4.state().get("symbol") == "SOL"
                    and engine4.state().get("period") == "7D"
                    and engine4.state().get("price") is not None
                    and engine4.state().get("loaded") == 1
                    else None
                ),
                1000,
                "cached quote with default engine clock",
            )
            _require(
                default_state.get("quote_end") == cache_now
                and not default_state.get("stale")
                and default_state.get("now") > cache_now * 1000
                and service4.channel_state("SOL", "7D")["in_flight"]
                and service4.channel_state("SOL", "7D")["success_count"]
                == 0
                and sol_cache.read_bytes() == sol_before,
                f"default clock rejected fresh cache: {default_state}",
            )
            _settle(app, session4, 250)
            _internal_capture(engine4, "default clock cache")
            _external_capture(
                capture_env, output1_name, "default clock cache output"
            )
            reports4 = session4.close()
            _require(
                len(reports4) == 1 and reports4[0]["surface_destroyed"],
                "default-clock cache session release failed",
            )
            _require(
                sol_cache.read_bytes() == sol_before,
                "default-clock network process changed cache before close",
            )
            for symbol, period in PAIRS:
                _require(
                    service4.cached(symbol, period) is not None,
                    f"cache for {symbol}/{period} invalid after clock test",
                )
            service4.close()
            _wait_pids_gone(simulator.pids())
            service4 = None
            session4 = None
            print(
                "PASS default clock/cache: fresh SOL/7D cache accepted "
                f"without explicit time (now={int(default_state['now'])})",
                flush=True,
            )

            _pump_events(300)
            for output_name in (output1_name, output2_name):
                frame = _capture_grim(capture_env, output_name)
                _require(
                    (frame.width(), frame.height()) == OUTPUT_SIZE
                    and _uniform_color(frame) == {BASELINE_COLOR},
                    f"{output_name}: baseline changed after final release",
                )
            _require(
                hashlib.sha256(config_path.read_bytes()).hexdigest()
                == config_hash,
                "isolated Sway background settings sentinel changed",
            )
            _require(
                sorted(
                    path.name for path in (config_home / "sway").iterdir()
                )
                == ["config"],
                "isolated Sway configuration directory was modified",
            )
            _check_messages("W4.2 Sway checks")
            print(
                "PASS environment: Sway config sentinel unchanged, "
                "no Qt/QML messages",
                flush=True,
            )
    finally:
        for active_session in (session4, session3, session2, session):
            if active_session is not None:
                try:
                    active_session.close()
                except Exception:
                    pass
        for active_service in (service4, service3, service2, service):
            if active_service is not None:
                try:
                    active_service.close()
                except Exception:
                    pass
        _stop_process(sway)
        if sway_log is not None:
            sway_log.close()
        qInstallMessageHandler(None)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--core-repo",
        type=Path,
        default=PROJECT_ROOT.parent / "coinpaper-core",
        help="path to the Core Git repository (default: ../coinpaper-core)",
    )
    args = parser.parse_args(argv)
    try:
        _run_check(args.core_repo)
    except (CheckError, CoreExportError, RuntimeError, ValueError, OSError) as error:
        print(f"W4.2 CHECK FAILED: {error}", flush=True)
        return 1
    print("W4.2 CHECK PASSED", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
