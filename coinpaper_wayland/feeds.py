"""Shared background quote channels backed by Core quote logic and cache."""

from __future__ import annotations

import json
import math
import os
import queue
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .core import load_core_quotes

CACHE_DIR_NAME = "coinpaper-wayland"
DEFAULT_REFRESH_SECONDS = 60.0
DEFAULT_FETCH_TIMEOUT = 30.0
DEFAULT_STOP_GRACE = 0.5
DEFAULT_SHUTDOWN_TIMEOUT = 2.0
EVENT_QUEUE_LIMIT = 512
QuoteCommandBuilder = Callable[[str, str, Path], list[str]]


def default_cache_dir(env: Mapping[str, str] | None = None) -> Path:
    """Return the Wayland edition cache directory according to XDG."""
    env = os.environ if env is None else env
    cache_home = env.get("XDG_CACHE_HOME", "").strip()
    if cache_home and Path(cache_home).is_absolute():
        base = Path(cache_home)
    else:
        home = env.get("HOME", "").strip()
        base = Path(home) / ".cache" if home else Path.home() / ".cache"
    return base / CACHE_DIR_NAME


@dataclass(frozen=True)
class QuoteKey:
    symbol: str
    period: str


@dataclass(frozen=True)
class Subscription:
    owner: str
    symbol: str
    period: str
    token: int


@dataclass
class _SubscriptionState:
    owner: str
    symbol: str
    period: str
    token: int
    channel_id: int
    callback: Callable[[dict[str, Any]], None]
    status_callback: Callable[[str], None] | None = None

    @property
    def key(self) -> QuoteKey:
        return QuoteKey(self.symbol, self.period)


@dataclass
class _QuoteEvent:
    channel_id: int
    symbol: str
    period: str
    snapshot: dict[str, Any] | None = None
    source: str = ""
    status: str | None = None
    target_token: int | None = None


class _QuoteChannel:
    def __init__(
        self,
        service: "QuoteService",
        key: QuoteKey,
        channel_id: int,
        cached: dict[str, Any] | None = None,
    ):
        self.service = service
        self.key = key
        self.channel_id = channel_id
        self.snapshot: dict[str, Any] | None = None
        self.last_error: str | None = None
        self.last_status: str | None = None
        self.fetch_attempts = 0
        self.success_count = 0
        self.failure_count = 0
        self.in_flight = False
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._process: subprocess.Popen[str] | None = None
        self._thread = threading.Thread(
            target=self._run,
            name=f"coinpaper-quote-{key.symbol}-{key.period}",
            daemon=True,
        )
        if cached is not None:
            self.snapshot = cached
            service._enqueue(self, cached, "cache")

    def start(self) -> None:
        self.service._register_worker(self._thread)
        self._thread.start()

    def stop(self) -> None:
        """Request non-blocking stop; a reaper escalates if needed."""
        self._stop.set()
        with self._lock:
            process = self._process
        if process is not None and process.poll() is None:
            try:
                process.terminate()
            except OSError:
                pass
        if (
            self._thread is not threading.current_thread()
            and (self._thread.is_alive() or process is not None)
        ):
            self.service._schedule_reap(self)

    def alive(self) -> bool:
        return self._thread.is_alive()

    def state(self) -> dict[str, Any]:
        with self._lock:
            snapshot = self.snapshot
            return {
                "symbol": self.key.symbol,
                "period": self.key.period,
                "channel_id": self.channel_id,
                "thread_alive": self._thread.is_alive(),
                "in_flight": self.in_flight,
                "fetch_attempts": self.fetch_attempts,
                "success_count": self.success_count,
                "failure_count": self.failure_count,
                "last_error": self.last_error,
                "last_status": self.last_status,
                "exchange": snapshot.get("exchange") if snapshot else None,
                "end": snapshot.get("end") if snapshot else None,
            }

    def _run(self) -> None:
        try:
            interval = self.service.refresh_interval
            while not self._stop.is_set():
                started = time.monotonic()
                self.service._fetch_channel(self)
                if self._stop.is_set():
                    break
                elapsed = time.monotonic() - started
                self._stop.wait(max(0.0, interval - elapsed))
        finally:
            self.service._channel_finished(self)


class QuoteService:
    """Create one shared QuoteChannel per asset/period pair."""

    def __init__(
        self,
        core_dir: Path,
        *,
        cache_dir: Path | None = None,
        refresh_interval: float = DEFAULT_REFRESH_SECONDS,
        command_builder: QuoteCommandBuilder | None = None,
        fetch_timeout: float = DEFAULT_FETCH_TIMEOUT,
        stop_grace: float = DEFAULT_STOP_GRACE,
        shutdown_timeout: float = DEFAULT_SHUTDOWN_TIMEOUT,
        python: str = sys.executable,
    ) -> None:
        self._core_dir = Path(core_dir)
        self._quotes = load_core_quotes(self._core_dir)
        interval = float(refresh_interval)
        if not math.isfinite(interval) or interval <= 0:
            raise ValueError("refresh_interval must be positive and finite")
        timeout = float(fetch_timeout)
        if not math.isfinite(timeout) or timeout <= 0:
            raise ValueError("fetch_timeout must be positive and finite")
        grace = float(stop_grace)
        if not math.isfinite(grace) or grace < 0:
            raise ValueError("stop_grace must be a non-negative finite number")
        shutdown = float(shutdown_timeout)
        if not math.isfinite(shutdown) or shutdown <= 0:
            raise ValueError("shutdown_timeout must be positive and finite")
        self.refresh_interval = interval
        self.fetch_timeout = timeout
        self.stop_grace = grace
        self.shutdown_timeout = shutdown
        self._python = python
        self._cache_dir = (
            Path(cache_dir) if cache_dir is not None else default_cache_dir()
        )
        self._cache_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        self._command_builder = command_builder
        self._lock = threading.RLock()
        self._retire_cond = threading.Condition()
        self._retired: dict[_QuoteChannel, float] = {}
        self._reaper_thread: threading.Thread | None = None
        self._shutdown_complete = False
        self._threads: set[threading.Thread] = set()
        self._events: queue.Queue[_QuoteEvent] = queue.Queue(
            maxsize=EVENT_QUEUE_LIMIT
        )
        self._channels: dict[QuoteKey, _QuoteChannel] = {}
        self._subscriptions: dict[str, _SubscriptionState] = {}
        self._next_channel_id = 0
        self._next_token = 0
        self._closed = False

    @property
    def cache_dir(self) -> Path:
        return self._cache_dir

    @property
    def supported_symbols(self) -> tuple[str, ...]:
        return tuple(self._quotes.ASSETS)

    @property
    def supported_periods(self) -> tuple[str, ...]:
        return tuple(self._quotes.WINDOWS)

    @property
    def exchanges(self) -> tuple[str, ...]:
        return tuple(self._quotes.EXCHANGES)

    def validate_symbol(self, symbol: str) -> str:
        if not isinstance(symbol, str) or symbol not in self._quotes.ASSETS:
            raise ValueError(f"unsupported symbol: {symbol!r}")
        return symbol

    def validate_period(self, period: str) -> str:
        if not isinstance(period, str) or period not in self._quotes.WINDOWS:
            raise ValueError(f"unsupported period: {period!r}")
        return period

    def cache_path(self, symbol: str, period: str) -> Path:
        self.validate_symbol(symbol)
        self.validate_period(period)
        return self._quotes.cache_path(self._cache_dir, symbol, period)

    def _read_cache(self, key: QuoteKey) -> dict[str, Any] | None:
        target = self._quotes.cache_path(
            self._cache_dir, key.symbol, key.period
        )
        return self._quotes.read_cache(target, key.symbol, key.period)

    def cached(self, symbol: str, period: str) -> dict[str, Any] | None:
        """Read a validated snapshot from the Wayland cache without network."""
        key = QuoteKey(
            self.validate_symbol(symbol), self.validate_period(period)
        )
        return self._read_cache(key)

    def _default_command(
        self, symbol: str, period: str, cache_dir: Path
    ) -> list[str]:
        return [
            self._python,
            "-B",
            str(self._core_dir / "scripts" / "quotes.py"),
            "--cache-dir",
            str(cache_dir),
            symbol,
            period,
        ]

    def _put_event(self, event: _QuoteEvent) -> None:
        while True:
            try:
                self._events.put_nowait(event)
                return
            except queue.Full:
                try:
                    self._events.get_nowait()
                except queue.Empty:
                    pass

    def _enqueue(
        self,
        channel: _QuoteChannel,
        snapshot: dict[str, Any],
        source: str,
        *,
        target_token: int | None = None,
    ) -> None:
        self._put_event(
            _QuoteEvent(
                channel_id=channel.channel_id,
                symbol=channel.key.symbol,
                period=channel.key.period,
                snapshot=snapshot,
                source=source,
                target_token=target_token,
            )
        )

    def _enqueue_status(
        self,
        channel: _QuoteChannel,
        status: str,
        *,
        target_token: int | None = None,
    ) -> None:
        self._put_event(
            _QuoteEvent(
                channel_id=channel.channel_id,
                symbol=channel.key.symbol,
                period=channel.key.period,
                status=status,
                target_token=target_token,
            )
        )

    def _register_worker(self, thread: threading.Thread) -> None:
        with self._lock:
            self._threads = {
                item for item in self._threads if item.is_alive()
            }
            self._threads.add(thread)

    def _channel_finished(self, channel: _QuoteChannel) -> None:
        with self._retire_cond:
            if self._retired.pop(channel, None) is not None:
                self._retire_cond.notify_all()

    def _schedule_reap(self, channel: _QuoteChannel) -> None:
        """Schedule non-blocking kill/escalation for a stopping channel."""
        with self._retire_cond:
            self._retired[channel] = time.monotonic() + self.stop_grace
            if (
                self._reaper_thread is None
                or not self._reaper_thread.is_alive()
            ):
                self._reaper_thread = threading.Thread(
                    target=self._reap_loop,
                    name="coinpaper-quote-reaper",
                    daemon=True,
                )
                self._reaper_thread.start()
            self._retire_cond.notify()

    def _reap_loop(self) -> None:
        while True:
            due: list[_QuoteChannel] = []
            with self._retire_cond:
                while not self._retired:
                    if self._shutdown_complete:
                        return
                    self._retire_cond.wait()
                now = time.monotonic()
                earliest = min(self._retired.values())
                if earliest > now:
                    self._retire_cond.wait(earliest - now)
                    continue
                due = [
                    channel
                    for channel, deadline in self._retired.items()
                    if deadline <= now
                ]
            for channel in due:
                with channel._lock:
                    process = channel._process
                if process is not None and process.poll() is None:
                    try:
                        process.kill()
                    except OSError:
                        pass
                alive = channel.alive() or (
                    process is not None and process.poll() is None
                )
                with self._retire_cond:
                    if channel in self._retired:
                        if alive:
                            self._retired[channel] = time.monotonic() + 0.2
                        else:
                            del self._retired[channel]
                            self._retire_cond.notify_all()

    def _fetch_channel(self, channel: _QuoteChannel) -> None:
        key = channel.key
        with channel._lock:
            channel.fetch_attempts += 1
            channel.in_flight = True
        process: subprocess.Popen[str] | None = None
        clock_skew = False
        try:
            if channel._stop.is_set():
                return
            builder = self._command_builder or self._default_command
            command = builder(key.symbol, key.period, self._cache_dir)
            process = subprocess.Popen(
                command,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            with channel._lock:
                channel._process = process
            if channel._stop.is_set():
                process.terminate()
            try:
                stdout, stderr = process.communicate(timeout=self.fetch_timeout)
            except subprocess.TimeoutExpired:
                process.kill()
                process.communicate()
                raise RuntimeError("quote refresh timed out")
            if channel._stop.is_set():
                return
            if process.returncode != 0:
                detail = (stderr or stdout).strip()[:300]
                if process.returncode == getattr(
                    self._quotes, "CLOCK_EXIT", 3
                ):
                    clock_skew = True
                    raise RuntimeError(
                        "Core quote refresh reported clock skew "
                        f"({process.returncode}): {detail}"
                    )
                raise RuntimeError(
                    f"Core quote refresh failed ({process.returncode}): {detail}"
                )
            data = json.loads(stdout)
            if not isinstance(data, dict):
                raise ValueError("Core quote refresh returned invalid JSON")
            if (
                data.get("symbol") != key.symbol
                or data.get("period") != key.period
            ):
                raise ValueError("Core quote refresh returned another pair")
            stored = self._read_cache(key)
            if stored is None:
                raise ValueError("Core cache is missing or invalid after refresh")
            snapshot = stored
            with channel._lock:
                channel.snapshot = snapshot
                channel.success_count += 1
                channel.last_error = None
                channel.last_status = None
            self._enqueue(channel, snapshot, "network")
        except Exception as error:
            if channel._stop.is_set():
                return
            status = "clock_skew" if clock_skew else "unavailable"
            with channel._lock:
                channel.failure_count += 1
                channel.last_error = f"{type(error).__name__}: {error}"
                channel.last_status = status
            self._enqueue_status(channel, status)
        finally:
            with channel._lock:
                channel._process = None
                channel.in_flight = False

    def subscribe(
        self,
        owner: str,
        symbol: str,
        period: str,
        callback: Callable[[dict[str, Any]], None],
        *,
        status_callback: Callable[[str], None] | None = None,
    ) -> Subscription:
        """Bind an owner to a shared pair channel and start it if needed."""
        if not isinstance(owner, str) or not owner:
            raise ValueError("subscription owner must be a non-empty string")
        symbol = self.validate_symbol(symbol)
        period = self.validate_period(period)
        key = QuoteKey(symbol, period)
        to_stop: list[_QuoteChannel] = []
        created: _QuoteChannel | None = None
        channel: _QuoteChannel | None = None
        send_current_token: int | None = None
        with self._lock:
            existing_channel = self._channels.get(key)
        cached = (
            self._read_cache(key) if existing_channel is None else None
        )
        with self._lock:
            if self._closed:
                raise RuntimeError("QuoteService is closed")
            old = self._subscriptions.get(owner)
            if (
                old is not None
                and old.key == key
                and (
                    existing := self._channels.get(key)
                ) is not None
                and existing.channel_id == old.channel_id
            ):
                self._next_token += 1
                token = self._next_token
                state = _SubscriptionState(
                    owner=owner,
                    symbol=symbol,
                    period=period,
                    token=token,
                    channel_id=old.channel_id,
                    callback=callback,
                    status_callback=status_callback,
                )
                self._subscriptions[owner] = state
                channel = existing
                send_current_token = token
            else:
                if old is not None:
                    del self._subscriptions[owner]
                    old_channel = self._channels.get(old.key)
                    if old_channel is not None and not any(
                        item.channel_id == old_channel.channel_id
                        for item in self._subscriptions.values()
                    ):
                        self._channels.pop(old.key, None)
                        to_stop.append(old_channel)
                channel = self._channels.get(key)
                if channel is None:
                    if cached is None:
                        cached = self._read_cache(key)
                    self._next_channel_id += 1
                    channel = _QuoteChannel(
                        self, key, self._next_channel_id, cached
                    )
                    self._channels[key] = channel
                    created = channel
                self._next_token += 1
                token = self._next_token
                self._subscriptions[owner] = _SubscriptionState(
                    owner=owner,
                    symbol=symbol,
                    period=period,
                    token=token,
                    channel_id=channel.channel_id,
                    callback=callback,
                    status_callback=status_callback,
                )
                if created is None:
                    send_current_token = token
        for stopped in to_stop:
            stopped.stop()
        if created is not None:
            created.start()
        elif channel is not None and send_current_token is not None:
            with channel._lock:
                current = channel.snapshot
                last_error = channel.last_error
                last_status = channel.last_status or "unavailable"
            if current is not None:
                self._enqueue(
                    channel,
                    current,
                    "current",
                    target_token=send_current_token,
                )
            elif last_error is not None:
                self._enqueue_status(
                    channel,
                    last_status,
                    target_token=send_current_token,
                )
        return Subscription(owner, symbol, period, token)

    def unsubscribe(self, owner: str) -> bool:
        """Detach an owner and stop the channel when it has no consumers."""
        to_stop: list[_QuoteChannel] = []
        with self._lock:
            old = self._subscriptions.pop(owner, None)
            if old is None:
                return False
            channel = self._channels.get(old.key)
            if channel is not None and not any(
                item.channel_id == old.channel_id
                for item in self._subscriptions.values()
            ):
                self._channels.pop(old.key, None)
                to_stop.append(channel)
        for stopped in to_stop:
            stopped.stop()
        return True

    def poll(self) -> int:
        """Deliver queued quote updates to current subscribers on this thread."""
        delivered = 0
        while True:
            try:
                event = self._events.get_nowait()
            except queue.Empty:
                break
            with self._lock:
                recipients = [
                    state
                    for state in self._subscriptions.values()
                    if state.channel_id == event.channel_id
                    and state.symbol == event.symbol
                    and state.period == event.period
                    and (
                        event.target_token is None
                        or state.token == event.target_token
                    )
                ]
            for state in recipients:
                with self._lock:
                    current = self._subscriptions.get(state.owner)
                    if current is not state:
                        continue
                if event.snapshot is not None:
                    state.callback(event.snapshot)
                    delivered += 1
                elif (
                    event.status is not None
                    and state.status_callback is not None
                ):
                    state.status_callback(event.status)
                    delivered += 1
        return delivered

    def active_channels(self) -> list[tuple[str, str]]:
        with self._lock:
            return sorted(
                (key.symbol, key.period) for key in self._channels
            )

    def channel_state(
        self, symbol: str, period: str
    ) -> dict[str, Any] | None:
        key = QuoteKey(
            self.validate_symbol(symbol), self.validate_period(period)
        )
        with self._lock:
            channel = self._channels.get(key)
        return channel.state() if channel is not None else None

    def snapshot(self, symbol: str, period: str) -> dict[str, Any] | None:
        key = QuoteKey(
            self.validate_symbol(symbol), self.validate_period(period)
        )
        with self._lock:
            channel = self._channels.get(key)
        if channel is None:
            return None
        with channel._lock:
            return channel.snapshot

    def subscription(self, owner: str) -> Subscription | None:
        with self._lock:
            state = self._subscriptions.get(owner)
        if state is None:
            return None
        return Subscription(
            state.owner, state.symbol, state.period, state.token
        )

    def _wait_retired(self, timeout: float) -> bool:
        deadline = time.monotonic() + timeout
        with self._retire_cond:
            while self._retired:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return False
                self._retire_cond.wait(remaining)
        return True

    def _force_kill_channel(self, channel: _QuoteChannel) -> None:
        with channel._lock:
            process = channel._process
        if process is not None and process.poll() is None:
            try:
                process.kill()
            except OSError:
                pass

    def close(self) -> None:
        """Stop channels and blockedly reap processes and worker threads."""
        with self._lock:
            if self._closed:
                return
            self._closed = True
            channels = list(self._channels.values())
            self._channels.clear()
            self._subscriptions.clear()
        for channel in channels:
            channel.stop()
        with self._retire_cond:
            self._retire_cond.notify_all()
        retired = not self._wait_retired(self.shutdown_timeout)
        if retired:
            with self._retire_cond:
                remaining = list(self._retired)
            for channel in remaining:
                self._force_kill_channel(channel)
            self._wait_retired(0.5)
        worker_deadline = time.monotonic() + 0.5
        current = threading.current_thread()
        for thread in list(self._threads):
            if thread is current:
                continue
            thread.join(max(0.0, worker_deadline - time.monotonic()))
        with self._lock:
            self._threads = {
                item for item in self._threads if item.is_alive()
            }
        with self._retire_cond:
            self._shutdown_complete = True
            self._retire_cond.notify_all()
        reaper = self._reaper_thread
        if reaper is not None and reaper is not current:
            reaper.join(max(0.0, worker_deadline - time.monotonic()))
        while True:
            try:
                self._events.get_nowait()
            except queue.Empty:
                break
