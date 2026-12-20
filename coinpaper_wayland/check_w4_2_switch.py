"""Focused check for pair switching while offline and pending indication."""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import time
from pathlib import Path

import shiboken6
from PySide6.QtCore import qInstallMessageHandler
from PySide6.QtGui import QGuiApplication, QImage

from .adapters.offscreen import OffscreenAdapter
from .check_w1 import (
    NOISE_FLOOR,
    CheckError,
    _diff_stats,
    _frame_statistics,
    _require,
)
from .core import CORE_COMMIT, CORE_TAG, CoreExportError, export_core
from .feeds import QuoteService
from .session import DisplaySession

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SIM_SCRIPT = PROJECT_ROOT / "tests" / "sim_quotes.py"
BASE_TIME = 1720774800
OK_EXCHANGES = {"Coinbase": "ok", "Kraken": "ok", "Bitstamp": "ok"}
DOWN_EXCHANGES = {
    "Coinbase": "error",
    "Kraken": "error",
    "Bitstamp": "error",
}
_MESSAGES: list[str] = []


def _message_handler(mode, context, message) -> None:
    line = f"{mode}: {message}"
    _MESSAGES.append(line)
    print(f"QT {line}", flush=True)


class FakeScreen:
    def __init__(self, size) -> None:
        self._size = size

    def name(self) -> str:
        return "switch-screen"

    def size(self):
        return self._size


class Simulator:
    def __init__(self, directory: Path) -> None:
        self.directory = directory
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


def _pump(
    app: QGuiApplication,
    session: DisplaySession,
    predicate,
    timeout_ms: float,
    what: str,
):
    deadline = time.monotonic() + timeout_ms / 1000.0
    while True:
        app.processEvents()
        session.poll()
        value = predicate()
        if value:
            return value
        if time.monotonic() >= deadline:
            raise CheckError(f"timeout waiting for {what}")
        time.sleep(0.01)


def _settle(
    app: QGuiApplication,
    session: DisplaySession,
    milliseconds: float = 150.0,
) -> None:
    deadline = time.monotonic() + milliseconds / 1000.0
    while True:
        app.processEvents()
        session.poll()
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        time.sleep(min(0.005, remaining))


def _frame(adapter: OffscreenAdapter, label: str) -> QImage:
    image = adapter.capture()
    stats = _frame_statistics(image)
    _require(
        stats["colored_pct"] >= 70.0 and stats["colors"] >= 4,
        f"{label}: frame is visually empty ({stats})",
    )
    return image.convertToFormat(QImage.Format_RGB32)


def _different(
    first: QImage,
    second: QImage,
    label: str,
    minimum: float = 20.0,
) -> None:
    diff = _diff_stats(first, second)
    _require(
        diff["changed_pct"] >= minimum
        and diff["max"] > NOISE_FLOOR,
        f"{label}: frames are too similar: {diff}",
    )


def _run_check(core_repo: Path) -> None:
    _require(not _MESSAGES, "Qt messages emitted before switch check")
    app = QGuiApplication.instance()
    if app is None:
        app = QGuiApplication([])
    screen = FakeScreen(app.primaryScreen().size())
    qInstallMessageHandler(_message_handler)
    service = None
    session = None
    try:
        with tempfile.TemporaryDirectory(prefix="coinpaper-switch-") as temporary:
            root = Path(temporary)
            core_dir = export_core(core_repo, root / "core")
            simulator = Simulator(root / "sim")
            simulator.write(now=BASE_TIME, delay=0.0, exchanges=OK_EXCHANGES)
            service = QuoteService(
                core_dir,
                cache_dir=root / "cache",
                refresh_interval=0.2,
                command_builder=_builder(core_dir, simulator),
                fetch_timeout=10.0,
                stop_grace=0.2,
                shutdown_timeout=1.5,
            )
            session = DisplaySession(
                core_dir,
                feeds=service,
                adapter_factory=lambda engine, screen, name: OffscreenAdapter(
                    engine
                ),
                time_ms=BASE_TIME * 1000,
            )
            entry = session.attach_screen(screen)
            engine = entry.engine
            adapter = entry.adapter
            state = _pump(
                app,
                session,
                lambda: (
                    engine.state()
                    if engine.state().get("data_state") == "ready"
                    and engine.state().get("symbol") == "BTC"
                    and engine.state().get("price") is not None
                    else None
                ),
                10000,
                "initial BTC/24H quote",
            )
            btc_price = state["price"]
            _settle(app, session, 250)
            frame_btc = _frame(adapter, "initial BTC graph")
            _require(
                engine.state().get("loaded") == 1,
                "initial render scene is not loaded",
            )

            # Network loss on the current pair keeps the last graph and state.
            baseline_failure = service.channel_state("BTC", "24H")[
                "failure_count"
            ]
            simulator.write(
                now=BASE_TIME, delay=0.0, exchanges=DOWN_EXCHANGES
            )
            _pump(
                app,
                session,
                lambda: (
                    service.channel_state("BTC", "24H")["failure_count"]
                    > baseline_failure
                ),
                10000,
                "current pair network failure",
            )
            state = engine.state()
            _require(
                state.get("symbol") == "BTC"
                and state.get("price") == btc_price
                and state.get("data_state") == "ready"
                and state.get("has_quote") is True,
                f"current pair graph was not preserved: {state}",
            )
            _settle(app, session, 200)
            frame_btc_offline = _frame(adapter, "current pair offline graph")
            print(
                "PASS offline current pair: graph and ready state preserved",
                flush=True,
            )

            # Switch to an uncached pair while offline: show loading, then no data.
            simulator.write(
                now=BASE_TIME, delay=0.6, exchanges=DOWN_EXCHANGES
            )
            session.select_pair("switch-screen", "ETH", "1H")
            state = engine.state()
            _require(
                state.get("symbol") is None
                and state.get("price") is None
                and state.get("data_state") == "loading"
                and state.get("has_quote") is False,
                f"new pair did not enter loading state: {state}",
            )
            _settle(app, session, 120)
            _require(
                engine.state().get("data_state") == "loading",
                "loading state ended before the simulated reply",
            )
            frame_loading = _frame(adapter, "loading overlay")
            _different(
                frame_btc_offline,
                frame_loading,
                "old graph vs loading overlay",
            )
            state = _pump(
                app,
                session,
                lambda: (
                    engine.state()
                    if engine.state().get("data_state") == "unavailable"
                    else None
                ),
                5000,
                "unavailable state after failed fetch",
            )
            _require(
                state.get("symbol") is None
                and state.get("has_quote") is False,
                f"unavailable state still exposes a quote: {state}",
            )
            _settle(app, session, 150)
            frame_unavailable = _frame(adapter, "unavailable overlay")
            _different(
                frame_btc_offline,
                frame_unavailable,
                "old graph vs unavailable overlay",
            )
            _different(
                frame_loading,
                frame_unavailable,
                "loading vs unavailable overlay",
                minimum=0.05,
            )
            print(
                "PASS pair switch offline: loading and unavailable overlays "
                "replace the old graph",
                flush=True,
            )

            # Network returns: the new pair recovers automatically.
            recovered_now = BASE_TIME + 60
            simulator.write(
                now=recovered_now, delay=0.0, exchanges=OK_EXCHANGES
            )
            session.set_time(recovered_now * 1000)
            state = _pump(
                app,
                session,
                lambda: (
                    engine.state()
                    if engine.state().get("data_state") == "ready"
                    and engine.state().get("symbol") == "ETH"
                    and engine.state().get("period") == "1H"
                    and engine.state().get("price") is not None
                    else None
                ),
                10000,
                "automatic ETH/1H recovery",
            )
            _require(
                state.get("quote_end") == recovered_now
                and entry.last_data_error is None
                and engine.state().get("loaded") == 1,
                f"recovered pair state is invalid: {state}",
            )
            _settle(app, session, 250)
            frame_eth = _frame(adapter, "recovered ETH graph")
            _different(
                frame_unavailable,
                frame_eth,
                "unavailable overlay vs recovered graph",
            )
            _different(
                frame_btc,
                frame_eth,
                "old BTC graph vs recovered ETH graph",
                minimum=0.05,
            )
            print(
                "PASS recovery: ETH/1H loaded automatically after network "
                "restore",
                flush=True,
            )

            # Switching to a cached pair applies immediately without pending frames.
            simulator.write(
                now=recovered_now, delay=0.5, exchanges=OK_EXCHANGES
            )
            session.select_pair("switch-screen", "BTC", "24H")
            state = engine.state()
            _require(
                state.get("data_state") == "ready"
                and state.get("symbol") == "BTC"
                and state.get("period") == "24H"
                and state.get("quote_end") == BASE_TIME
                and state.get("price") == btc_price,
                f"cached pair did not apply synchronously: {state}",
            )
            _settle(app, session, 150)
            _require(
                engine.state().get("data_state") == "ready"
                and engine.state().get("symbol") == "BTC",
                "cached switch entered pending state",
            )
            frame_cached = _frame(adapter, "cached BTC graph")
            _different(
                frame_unavailable,
                frame_cached,
                "unavailable overlay vs cached BTC graph",
            )
            _different(
                frame_loading,
                frame_cached,
                "loading overlay vs cached BTC graph",
            )
            print(
                "PASS cached switch: BTC/24H applied synchronously without "
                "loading flash",
                flush=True,
            )

            final_surface = engine.surface
            reports = session.close()
            _require(
                len(reports) == 1
                and reports[0]["surface_destroyed"]
                and reports[0]["engine_released"]
                and not shiboken6.isValid(final_surface)
                and service.active_channels() == [],
                "switch check session release failed",
            )
            service.close()
            service = None
            session = None
            _require(not _MESSAGES, "Qt/QML messages: " + " | ".join(_MESSAGES[:3]))
    finally:
        for active in (session,):
            if active is not None:
                try:
                    active.close()
                except Exception:
                    pass
        if service is not None:
            try:
                service.close()
            except Exception:
                pass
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
        print(f"W4.2 SWITCH CHECK FAILED: {error}", flush=True)
        return 1
    print("W4.2 SWITCH CHECK PASSED", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
