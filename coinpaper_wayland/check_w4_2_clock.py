"""Focused regression check for automatic wall-clock progression in W4.2."""

from __future__ import annotations

import argparse
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

import shiboken6
from PySide6.QtCore import QCoreApplication, QEvent, qInstallMessageHandler
from PySide6.QtGui import QGuiApplication, QScreen

from .adapters.offscreen import OffscreenAdapter
from .check_w1 import CheckError, _frame_statistics, _require
from .core import CORE_COMMIT, CORE_TAG, CoreExportError, export_core
from .feeds import QuoteService
from .session import DisplaySession

PROJECT_ROOT = Path(__file__).resolve().parents[1]
FIXED_TIME = 1720774800
STEP = 300
COUNT = 288
NOISE_START = 47500.0
_MESSAGES: list[str] = []


def _message_handler(mode, context, message) -> None:
    line = f"{mode}: {message}"
    _MESSAGES.append(line)
    print(f"QT {line}", flush=True)


class FakeScreen:
    def __init__(self, name: str, size) -> None:
        self._name = name
        self._size = size

    def name(self) -> str:
        return self._name

    def size(self):
        return self._size


def _failing_builder(*_args):
    return [sys.executable, "-c", "import sys; sys.exit(1)"]


def _pump(
    app: QGuiApplication,
    session: DisplaySession | None,
    predicate,
    timeout_ms: float = 5000,
    what: str = "condition",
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


def _publish(
    feeds: QuoteService,
    target: Path,
    now: int,
    price: float,
) -> dict:
    last = (now // STEP) * STEP
    rows = [
        [last - index * STEP, 46000.0, 49000.0, 47000.0, price, 8.0]
        for index in reversed(range(COUNT))
    ]
    published = feeds._quotes.publish(
        target,
        {
            "exchange": "Kraken",
            "period": "24H",
            "symbol": "BTC",
            "bars": rows,
            "end": now,
        },
    )
    _require(
        published.get("end") == now,
        f"published snapshot end is {published.get('end')}, expected {now}",
    )
    _require(
        feeds.cached("BTC", "24H") == published,
        "published snapshot did not validate through Core cache",
    )
    return published


def _nonempty(adapter: OffscreenAdapter, label: str) -> None:
    image = adapter.capture()
    stats = _frame_statistics(image)
    _require(
        stats["colored_pct"] >= 70.0 and stats["colors"] >= 32,
        f"{label}: frame is visually empty ({stats})",
    )


def _run_check(core_repo: Path) -> None:
    _require(not _MESSAGES, "Qt messages emitted before clock check")
    app = QGuiApplication.instance()
    if app is None:
        app = QGuiApplication([])
    screen_size = app.primaryScreen().size()
    qInstallMessageHandler(_message_handler)
    feeds = None
    feeds_fixed = None
    feeds_timer = None
    session = None
    session_fixed = None
    session_timer = None
    try:
        with tempfile.TemporaryDirectory(prefix="coinpaper-clock-") as temporary:
            root = Path(temporary)
            core_dir = export_core(core_repo, root / "core")
            print(
                f"Environment: Core {CORE_TAG} {CORE_COMMIT}, QPA "
                f"{app.platformName()}",
                flush=True,
            )
            feeds = QuoteService(
                core_dir,
                cache_dir=root / "cache",
                refresh_interval=3600.0,
                command_builder=_failing_builder,
                fetch_timeout=5.0,
            )
            target = feeds.cache_path("BTC", "24H")
            with patch("time.time", return_value=float(FIXED_TIME)) as clock:
                _publish(feeds, target, FIXED_TIME, NOISE_START)
                session = DisplaySession(
                    core_dir,
                    feeds=feeds,
                    adapter_factory=lambda engine, screen, name: OffscreenAdapter(
                        engine
                    ),
                )
                entry = session.attach_screen(
                    FakeScreen("clock-main", screen_size)
                )
                engine = entry.engine
                adapter = entry.adapter
                state = _pump(
                    app,
                    session,
                    lambda: (
                        engine.state()
                        if engine.state().get("symbol") == "BTC"
                        and engine.state().get("quote_end") == FIXED_TIME
                        else None
                    ),
                    what="initial cached quote",
                )
                _require(
                    entry.last_data_error is None
                    and not state.get("stale")
                    and state.get("now") >= FIXED_TIME * 1000.0,
                    f"initial automatic clock state is invalid: {state}",
                )
                print(
                    "PASS initial: cached BTC/24H accepted with automatic "
                    f"clock (end={state['quote_end']})",
                    flush=True,
                )
                _nonempty(adapter, "initial")

                channel = next(iter(feeds._channels.values()))
                for offset in (60, 120, 180):
                    now = FIXED_TIME + offset
                    clock.return_value = float(now)
                    price = NOISE_START + offset
                    snapshot = _publish(feeds, target, now, price)
                    feeds._enqueue(channel, snapshot, "network")
                    delivered = session.poll()
                    state = _pump(
                        app,
                        session,
                        lambda now=now: (
                            engine.state()
                            if engine.state().get("quote_end") == now
                            and engine.state().get("price") == price
                            else None
                        ),
                        what=f"quote at offset {offset}",
                    )
                    _require(
                        delivered >= 1
                        and entry.last_data_error is None
                        and not state.get("stale")
                        and state.get("now") >= now * 1000.0,
                        f"offset {offset}: automatic clock rejected quote: "
                        f"state={state}, error={entry.last_data_error}",
                    )
                    _nonempty(adapter, f"offset {offset}")
                    print(
                        f"PASS auto quote +{offset}s: no set_time, accepted "
                        f"end={state['quote_end']} price={state['price']}",
                        flush=True,
                    )

                last_end = FIXED_TIME + 180
                last_price = NOISE_START + 180
                for offline in (60, 300, 899):
                    clock.return_value = float(last_end + offline)
                    session.poll()
                    state = engine.state()
                    _require(
                        state.get("now") >= (last_end + offline) * 1000.0
                        and state.get("quote_end") == last_end
                        and state.get("price") == last_price
                        and not state.get("stale"),
                        f"offline clock did not advance at +{offline}s: {state}",
                    )
                clock.return_value = float(last_end + 901)
                session.poll()
                state = _pump(
                    app,
                    session,
                    lambda: (
                        engine.state() if engine.state().get("stale") else None
                    ),
                    what="stale marker during offline period",
                )
                _require(
                    state.get("quote_end") == last_end
                    and state.get("price") == last_price
                    and state.get("now") >= (last_end + 901) * 1000.0
                    and entry.last_data_error is None,
                    f"offline stale state is invalid: {state}",
                )
                _nonempty(adapter, "offline stale")
                print(
                    "PASS offline: clock advanced without feed events and "
                    "stale marker appeared, graph kept",
                    flush=True,
                )

                recovered = last_end + 1000
                clock.return_value = float(recovered)
                recovered_price = NOISE_START + 500
                snapshot = _publish(
                    feeds, target, recovered, recovered_price
                )
                feeds._enqueue(channel, snapshot, "network")
                session.poll()
                state = _pump(
                    app,
                    session,
                    lambda: (
                        engine.state()
                        if engine.state().get("quote_end") == recovered
                        and not engine.state().get("stale")
                        else None
                    ),
                    what="recovery after reconnect",
                )
                _require(
                    state.get("price") == recovered_price
                    and entry.last_data_error is None
                    and state.get("now") >= recovered * 1000.0,
                    f"recovery state is invalid: {state}",
                )
                _nonempty(adapter, "recovered")
                print(
                    "PASS recovery: fresh quote accepted after reconnect, "
                    "stale marker cleared",
                    flush=True,
                )
            final_surface = engine.surface
            reports = session.close()
            _require(
                len(reports) == 1
                and reports[0]["surface_destroyed"]
                and reports[0]["engine_released"]
                and not shiboken6.isValid(final_surface)
                and feeds.active_channels() == [],
                "automatic-clock session release failed",
            )
            feeds.close()
            feeds = None
            session = None

            # The session's single automatic timer must advance time and
            # deliver quotes without external poll() calls.
            feeds_timer = QuoteService(
                core_dir,
                cache_dir=root / "timer-cache",
                refresh_interval=3600.0,
                command_builder=_failing_builder,
                fetch_timeout=5.0,
            )
            timer_target = feeds_timer.cache_path("BTC", "24H")
            with patch("time.time", return_value=float(FIXED_TIME)) as timer_clock:
                _publish(feeds_timer, timer_target, FIXED_TIME, NOISE_START)
                session_timer = DisplaySession(
                    core_dir,
                    feeds=feeds_timer,
                    adapter_factory=lambda engine, screen, name: OffscreenAdapter(
                        engine
                    ),
                )
                timer_entry = session_timer.attach_screen(
                    FakeScreen("clock-timer", screen_size)
                )
                timer_engine = timer_entry.engine
                _pump(
                    app,
                    session_timer,
                    lambda: (
                        timer_engine.state()
                        if timer_engine.state().get("quote_end")
                        == FIXED_TIME
                        else None
                    ),
                    what="initial timer quote",
                )
                timer_channel = next(
                    iter(feeds_timer._channels.values())
                )
                timer_clock.return_value = float(FIXED_TIME + 901)
                deadline = time.monotonic() + 2.5
                while time.monotonic() < deadline:
                    app.processEvents()
                    if timer_engine.state().get("stale"):
                        break
                    time.sleep(0.01)
                timer_state = timer_engine.state()
                _require(
                    timer_state.get("stale") is True
                    and timer_state.get("now") >= (FIXED_TIME + 901) * 1000.0,
                    f"automatic timer did not advance clock/stale: "
                    f"{timer_state}",
                )
                recovered_timer = FIXED_TIME + 1000
                timer_clock.return_value = float(recovered_timer)
                snapshot = _publish(
                    feeds_timer,
                    timer_target,
                    recovered_timer,
                    NOISE_START + 700,
                )
                feeds_timer._enqueue(timer_channel, snapshot, "network")
                deadline = time.monotonic() + 2.5
                while time.monotonic() < deadline:
                    app.processEvents()
                    current = timer_engine.state()
                    if (
                        current.get("quote_end") == recovered_timer
                        and not current.get("stale")
                    ):
                        break
                    time.sleep(0.01)
                timer_state = timer_engine.state()
                _require(
                    timer_state.get("quote_end") == recovered_timer
                    and timer_state.get("price") == NOISE_START + 700
                    and not timer_state.get("stale"),
                    f"automatic timer did not deliver quote update: "
                    f"{timer_state}",
                )
                timer_reports = session_timer.close()
                _require(
                    len(timer_reports) == 1
                    and timer_reports[0]["surface_destroyed"]
                    and timer_reports[0]["engine_released"],
                    "timer session release failed",
                )
                feeds_timer.close()
                feeds_timer = None
                session_timer = None
            print(
                "PASS automatic timer: clock/stale and quote delivery "
                "without external poll()",
                flush=True,
            )

            # Explicit fixed time must stay fixed until set_time is called.
            feeds_fixed = QuoteService(
                core_dir,
                cache_dir=root / "fixed-cache",
                refresh_interval=3600.0,
                command_builder=_failing_builder,
                fetch_timeout=5.0,
            )
            fixed_target = feeds_fixed.cache_path("BTC", "24H")
            with patch("time.time", return_value=float(FIXED_TIME)) as clock:
                _publish(feeds_fixed, fixed_target, FIXED_TIME, NOISE_START)
                session_fixed = DisplaySession(
                    core_dir,
                    feeds=feeds_fixed,
                    adapter_factory=lambda engine, screen, name: OffscreenAdapter(
                        engine
                    ),
                    time_ms=FIXED_TIME * 1000,
                )
                fixed_entry = session_fixed.attach_screen(
                    FakeScreen("clock-fixed", screen_size)
                )
                _require(
                    session_fixed._timer is None,
                    "fixed clock session created an automatic timer",
                )
                fixed_engine = fixed_entry.engine
                fixed_channel = next(
                    iter(feeds_fixed._channels.values())
                )
                _pump(
                    app,
                    session_fixed,
                    lambda: (
                        fixed_engine.state()
                        if fixed_engine.state().get("quote_end")
                        == FIXED_TIME
                        else None
                    ),
                    what="initial fixed-clock quote",
                )
                clock.return_value = float(FIXED_TIME + 300)
                session_fixed.poll()
                fixed_state = fixed_engine.state()
                _require(
                    fixed_state.get("now") == FIXED_TIME * 1000.0,
                    f"fixed clock advanced unexpectedly: {fixed_state}",
                )
                snapshot = _publish(
                    feeds_fixed,
                    fixed_target,
                    FIXED_TIME + 120,
                    NOISE_START + 120,
                )
                feeds_fixed._enqueue(fixed_channel, snapshot, "network")
                session_fixed.poll()
                fixed_state = fixed_engine.state()
                _require(
                    fixed_state.get("quote_end") == FIXED_TIME
                    and fixed_entry.last_data_error is not None,
                    "fixed clock accepted a future quote without set_time",
                )
                session_fixed.set_time((FIXED_TIME + 120) * 1000)
                feeds_fixed._enqueue(fixed_channel, snapshot, "network")
                session_fixed.poll()
                fixed_state = _pump(
                    app,
                    session_fixed,
                    lambda: (
                        fixed_engine.state()
                        if fixed_engine.state().get("quote_end")
                        == FIXED_TIME + 120
                        else None
                    ),
                    what="fixed-clock quote after set_time",
                )
                _require(
                    fixed_state.get("now") == (FIXED_TIME + 120) * 1000.0
                    and fixed_entry.last_data_error is None,
                    f"fixed clock set_time failed: {fixed_state}",
                )
                clock.return_value = float(FIXED_TIME + 10000)
                session_fixed.poll()
                _require(
                    fixed_engine.state().get("now")
                    == (FIXED_TIME + 120) * 1000.0,
                    "fixed clock changed after set_time",
                )
            reports = session_fixed.close()
            _require(
                len(reports) == 1 and reports[0]["surface_destroyed"],
                "fixed-clock session release failed",
            )
            feeds_fixed.close()
            feeds_fixed = None
            session_fixed = None
            print(
                "PASS fixed clock: explicit time stays fixed until set_time, "
                "future quote rejected before manual update",
                flush=True,
            )
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            _pump(app, None, lambda: True, timeout_ms=100)
            _require(not _MESSAGES, "Qt/QML messages: " + " | ".join(_MESSAGES[:3]))
    finally:
        for active_session in (session_fixed, session_timer, session):
            if active_session is not None:
                try:
                    active_session.close()
                except Exception:
                    pass
        for active_service in (feeds_fixed, feeds_timer, feeds):
            if active_service is not None:
                try:
                    active_service.close()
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
        print(f"W4.2 CLOCK CHECK FAILED: {error}", flush=True)
        return 1
    print("W4.2 CLOCK CHECK PASSED", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
