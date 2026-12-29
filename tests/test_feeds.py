"""Unit tests for shared quote channels, cache startup and XDG paths."""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from coinpaper_wayland.core import (
    CORE_COMMIT,
    CORE_TAG,
    export_core,
)
from coinpaper_wayland.feeds import (
    DEFAULT_REFRESH_SECONDS,
    QuoteService,
    default_cache_dir,
)

PROJECT_ROOT = Path(__file__).resolve().parents[1]
CORE_REPO = PROJECT_ROOT.parent / "coinpaper-core"
SIM_SCRIPT = PROJECT_ROOT / "tests" / "sim_quotes.py"
BASE_TIME = 1720774800


def wait_until(predicate, timeout: float = 5.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(0.01)
    raise AssertionError("timeout waiting for condition")


def wait_pids_gone(pids: set[int], timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not any(Path(f"/proc/{pid}").exists() for pid in pids):
            return
        time.sleep(0.02)
    raise AssertionError(f"processes still alive: {sorted(pids)}")


class QuoteServiceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        if not CORE_REPO.is_dir():
            raise unittest.SkipTest("Coinpaper Core repository is unavailable")
        cls._temporary = tempfile.TemporaryDirectory(prefix="coinpaper-feed-test-")
        cls.root = Path(cls._temporary.name)
        cls.core_dir = export_core(
            CORE_REPO,
            cls.root / "core",
            tag=CORE_TAG,
            commit=CORE_COMMIT,
        )

    @classmethod
    def tearDownClass(cls) -> None:
        cls._temporary.cleanup()

    def make_service(self, name: str, *, refresh: float | None = None):
        workspace = self.root / name
        cache = workspace / "cache"
        sim = workspace / "sim"
        sim.mkdir(parents=True)
        control = sim / "control.json"
        control.write_text(
            json.dumps(
                {
                    "now": BASE_TIME,
                    "delay": 0.0,
                    "exchanges": {
                        "Coinbase": "ok",
                        "Kraken": "ok",
                        "Bitstamp": "ok",
                    },
                }
            ),
            encoding="utf-8",
        )

        def builder(symbol, period, cache_dir):
            return [
                sys.executable,
                str(SIM_SCRIPT),
                "--core-dir",
                str(self.core_dir),
                "--cache-dir",
                str(cache_dir),
                "--sim-dir",
                str(sim),
                symbol,
                period,
            ]

        options = {
            "cache_dir": cache,
            "command_builder": builder,
            "fetch_timeout": 10.0,
        }
        if refresh is not None:
            options["refresh_interval"] = refresh
        service = QuoteService(self.core_dir, **options)
        return service, sim, control

    @staticmethod
    def sim_pids(control: Path) -> set[int]:
        log = control.parent / "requests.jsonl"
        if not log.is_file():
            return set()
        pids = set()
        for line in log.read_text(encoding="utf-8").splitlines():
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if event.get("event") == "start":
                pids.add(int(event["pid"]))
        return pids

    def test_xdg_cache_directory_and_validation(self) -> None:
        self.assertEqual(
            default_cache_dir(
                {"XDG_CACHE_HOME": "/tmp/xdg", "HOME": "/home/user"}
            ),
            Path("/tmp/xdg/coinpaper-wayland"),
        )
        self.assertEqual(
            default_cache_dir({"HOME": "/home/user"}),
            Path("/home/user/.cache/coinpaper-wayland"),
        )
        self.assertEqual(
            default_cache_dir(
                {"XDG_CACHE_HOME": "relative", "HOME": "/home/user"}
            ),
            Path("/home/user/.cache/coinpaper-wayland"),
        )
        service, _, _ = self.make_service("validation")
        try:
            self.assertEqual(
                service.refresh_interval, DEFAULT_REFRESH_SECONDS
            )
            self.assertEqual(
                service.supported_symbols, ("BTC", "ETH", "SOL")
            )
            self.assertEqual(
                service.supported_periods, ("1H", "24H", "7D", "30D")
            )
            self.assertEqual(
                service.exchanges, ("Coinbase", "Kraken", "Bitstamp")
            )
            for bad in ("DOGE", "", None):
                with self.assertRaises(ValueError):
                    service.validate_symbol(bad)
            for bad in ("1M", "", None):
                with self.assertRaises(ValueError):
                    service.validate_period(bad)
        finally:
            service.close()

    def test_default_quote_subprocess_disables_bytecode(self) -> None:
        cache = self.root / "child-command-cache"
        service = QuoteService(
            self.core_dir,
            cache_dir=cache,
            refresh_interval=60.0,
            fetch_timeout=10.0,
        )
        try:
            command = service._default_command("BTC", "24H", cache)
            self.assertEqual(command[0], sys.executable)
            self.assertEqual(command[1], "-B")
            self.assertEqual(
                command[2],
                str(self.core_dir / "scripts" / "quotes.py"),
            )
            self.assertIn("BTC", command)
            self.assertIn("24H", command)
        finally:
            service.close()

    def test_channel_sharing_independence_and_release(self) -> None:
        service, sim, control = self.make_service("sharing", refresh=0.2)
        snapshots: dict[str, list[dict]] = {"A": [], "B": [], "C": []}
        try:
            service.subscribe(
                "A", "BTC", "24H", lambda snap: snapshots["A"].append(snap)
            )
            service.subscribe(
                "B", "BTC", "24H", lambda snap: snapshots["B"].append(snap)
            )
            service.subscribe(
                "C", "ETH", "1H", lambda snap: snapshots["C"].append(snap)
            )
            self.assertEqual(
                service.active_channels(),
                [("BTC", "24H"), ("ETH", "1H")],
            )
            btc = service.channel_state("BTC", "24H")
            eth = service.channel_state("ETH", "1H")
            self.assertNotEqual(btc["channel_id"], eth["channel_id"])
            wait_until(
                lambda: service.channel_state("BTC", "24H")[
                    "success_count"
                ]
                >= 1
                and service.channel_state("ETH", "1H")["success_count"]
                >= 1
            )
            wait_until(
                lambda: (
                    service.poll(),
                    snapshots["A"] and snapshots["B"] and snapshots["C"],
                )[1]
            )
            self.assertEqual(
                snapshots["A"][-1]["bars"], snapshots["B"][-1]["bars"]
            )
            btc_starts = [
                json.loads(line)
                for line in (sim / "requests.jsonl")
                .read_text(encoding="utf-8")
                .splitlines()
                if json.loads(line).get("event") == "start"
                and json.loads(line).get("symbol") == "BTC"
            ]
            self.assertGreaterEqual(len(btc_starts), 1)
            self.assertTrue(service.unsubscribe("A"))
            self.assertEqual(
                service.active_channels(),
                [("BTC", "24H"), ("ETH", "1H")],
            )
            self.assertTrue(service.unsubscribe("B"))
            self.assertEqual(service.active_channels(), [("ETH", "1H")])
            self.assertTrue(service.unsubscribe("C"))
            self.assertEqual(service.active_channels(), [])
            self.assertEqual(service.channel_state("ETH", "1H"), None)
        finally:
            service.close()
        wait_pids_gone(self.sim_pids(control))

    def test_cached_startup_and_corrupted_cache_repair(self) -> None:
        service, sim, control = self.make_service(
            "cache", refresh=0.15
        )
        try:
            updates: list[dict] = []
            service.subscribe(
                "A", "BTC", "24H", lambda snap: updates.append(snap)
            )
            wait_until(
                lambda: service.channel_state("BTC", "24H")[
                    "success_count"
                ]
                >= 1
            )
            wait_until(lambda: (service.poll(), updates)[1])
            self.assertIsNotNone(service.cached("BTC", "24H"))
        finally:
            service.close()
        wait_pids_gone(self.sim_pids(control))

        service2, sim2, control2 = self.make_service(
            "cache2", refresh=5.0
        )
        try:
            cache_path2 = service2.cache_path("BTC", "24H")
            cache_path2.parent.mkdir(parents=True, exist_ok=True)
            cache_path2.write_bytes(b'{"truncated":')
            self.assertIsNone(service2.cached("BTC", "24H"))
            seen: list[dict] = []
            service2.subscribe(
                "A", "BTC", "24H", lambda snap: seen.append(snap)
            )
            wait_until(
                lambda: service2.channel_state("BTC", "24H")[
                    "success_count"
                ]
                >= 1
            )
            wait_until(lambda: (service2.poll(), seen)[1])
            repaired = service2.cached("BTC", "24H")
            self.assertIsNotNone(repaired)
            self.assertEqual(repaired["symbol"], "BTC")
            self.assertEqual(seen[-1]["bars"], repaired["bars"])
        finally:
            service2.close()
        wait_pids_gone(self.sim_pids(control2))

    def test_channel_stop_is_nonblocking_and_escalates(self) -> None:
        workspace = self.root / "nonblocking"
        workspace.mkdir(parents=True)
        pidfile = workspace / "child.pid"
        script = (
            "import os, signal, time; "
            "signal.signal(signal.SIGTERM, signal.SIG_IGN); "
            f"open({str(pidfile)!r}, 'w').write(str(os.getpid())); "
            "time.sleep(30)"
        )

        def builder(symbol, period, cache_dir):
            return [sys.executable, "-c", script]

        service = QuoteService(
            self.core_dir,
            cache_dir=workspace / "cache",
            refresh_interval=3600.0,
            command_builder=builder,
            fetch_timeout=30.0,
            stop_grace=0.1,
        )
        pid = None
        try:
            service.subscribe("A", "BTC", "24H", lambda snap: None)
            wait_until(pidfile.is_file)
            pid = int(pidfile.read_text(encoding="utf-8"))
            self.assertTrue(Path(f"/proc/{pid}").exists())
            started = time.monotonic()
            self.assertTrue(service.unsubscribe("A"))
            elapsed = time.monotonic() - started
            self.assertLess(elapsed, 0.2)
            self.assertEqual(service.active_channels(), [])
            wait_pids_gone({pid}, timeout=3.0)
        finally:
            service.close()
            if pid is not None:
                wait_pids_gone({pid}, timeout=3.0)

    def test_close_terminates_stubborn_child_after_parent_exit(self) -> None:
        workspace = self.root / "observer"
        workspace.mkdir(parents=True)
        cache = workspace / "cache"
        ready = workspace / "ready"
        marker = workspace / "marker"
        parent_code = """
import sys
import threading
import time
from pathlib import Path

from coinpaper_wayland.feeds import QuoteService

core_dir, cache_dir, marker, ready = (Path(value) for value in sys.argv[1:5])
child = (
    "import os, signal, time; "
    "signal.signal(signal.SIGTERM, signal.SIG_IGN); "
    f"open({str(ready)!r}, 'w').write(str(os.getpid())); "
    "time.sleep(0.8); "
    f"open({str(marker)!r}, 'w').write('alive')"
)

def builder(symbol, period, cache_dir):
    return [sys.executable, "-c", child]

service = QuoteService(
    core_dir,
    cache_dir=cache_dir,
    refresh_interval=3600.0,
    command_builder=builder,
    fetch_timeout=30.0,
    stop_grace=0.2,
    shutdown_timeout=1.5,
)
try:
    service.subscribe("A", "BTC", "24H", lambda snap: None)
    deadline = time.monotonic() + 5.0
    while not ready.is_file() and time.monotonic() < deadline:
        time.sleep(0.01)
    if not ready.is_file():
        raise SystemExit(2)
    service.close()
    leftovers = [
        thread.name
        for thread in threading.enumerate()
        if thread is not threading.current_thread()
    ]
    if leftovers:
        raise SystemExit(3)
finally:
    service.close()
"""
        parent = subprocess.run(
            [
                sys.executable,
                "-c",
                parent_code,
                str(self.core_dir),
                str(cache),
                str(marker),
                str(ready),
            ],
            cwd=PROJECT_ROOT,
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        self.assertEqual(
            parent.returncode,
            0,
            parent.stderr or parent.stdout,
        )
        self.assertTrue(ready.is_file())
        pid = int(ready.read_text(encoding="utf-8"))
        self.assertFalse(marker.exists())
        self.assertFalse(Path(f"/proc/{pid}").exists())
        time.sleep(1.0)
        self.assertFalse(marker.exists())
        self.assertFalse(Path(f"/proc/{pid}").exists())

    def test_command_builder_errors_are_reported_and_thread_survives(
        self,
    ) -> None:
        workspace = self.root / "builder-error"
        workspace.mkdir(parents=True)

        def failing_builder(symbol, period, cache_dir):
            raise ValueError("bad builder command")

        service = QuoteService(
            self.core_dir,
            cache_dir=workspace / "cache",
            refresh_interval=3600.0,
            command_builder=failing_builder,
            fetch_timeout=5.0,
        )
        statuses: list[str] = []
        try:
            service.subscribe(
                "A",
                "BTC",
                "24H",
                lambda snap: None,
                status_callback=statuses.append,
            )
            wait_until(
                lambda: (
                    (state := service.channel_state("BTC", "24H"))
                    and state["failure_count"] >= 1
                    and state
                )
            )
            service.poll()
            state = service.channel_state("BTC", "24H")
            self.assertTrue(state["thread_alive"])
            self.assertIn("bad builder command", state["last_error"])
            self.assertEqual(statuses, ["unavailable"])
            self.assertEqual(service.active_channels(), [("BTC", "24H")])
        finally:
            service.close()

    def test_current_snapshot_is_targeted_and_resubscribe_refreshes(
        self,
    ) -> None:
        service, _sim, control = self.make_service("targeted", refresh=3600.0)
        a_old: list[dict] = []
        b_calls: list[dict] = []
        a_new: list[dict] = []
        c_calls: list[dict] = []
        try:
            service.subscribe("A", "BTC", "24H", a_old.append)
            service.subscribe("B", "BTC", "24H", b_calls.append)
            wait_until(
                lambda: service.channel_state("BTC", "24H")[
                    "success_count"
                ]
                >= 1
            )
            wait_until(lambda: (service.poll(), a_old and b_calls)[1])
            service.poll()
            initial = a_old[-1]
            a_old.clear()
            b_calls.clear()
            channel_id = service.channel_state("BTC", "24H")["channel_id"]

            service.subscribe("A", "BTC", "24H", a_new.append)
            self.assertEqual(
                service.channel_state("BTC", "24H")["channel_id"],
                channel_id,
            )
            service.subscribe("C", "BTC", "24H", c_calls.append)
            service.poll()
            self.assertEqual(a_new, [initial])
            self.assertEqual(c_calls, [initial])
            self.assertEqual(a_old, [])
            self.assertEqual(b_calls, [])
        finally:
            service.close()
            wait_pids_gone(self.sim_pids(control))

    def test_refresh_rejects_future_cache_like_core(self) -> None:
        future = int(time.time()) + 3600
        service, _sim, control = self.make_service(
            "clock-skew", refresh=3600.0
        )
        snapshots: list[dict] = []
        statuses: list[str] = []
        try:
            control.write_text(
                json.dumps(
                    {
                        "now": future,
                        "delay": 0.0,
                        "exchanges": {
                            "Coinbase": "ok",
                            "Kraken": "ok",
                            "Bitstamp": "ok",
                        },
                    }
                ),
                encoding="utf-8",
            )
            service.subscribe(
                "A",
                "BTC",
                "24H",
                snapshots.append,
                status_callback=statuses.append,
            )
            wait_until(
                lambda: service.channel_state("BTC", "24H")[
                    "failure_count"
                ]
                >= 1
            )
            service.poll()
            state = service.channel_state("BTC", "24H")
            self.assertEqual(state["success_count"], 0)
            self.assertIn("cache is missing or invalid", state["last_error"])
            self.assertEqual(statuses, ["unavailable"])
            self.assertEqual(snapshots, [])
            self.assertIsNone(service.cached("BTC", "24H"))
            self.assertTrue(state["thread_alive"])
        finally:
            service.close()
            wait_pids_gone(self.sim_pids(control))

    def test_refresh_uses_validated_cache_over_newer_stdout(self) -> None:
        first, _sim, control = self.make_service("divergence", refresh=3600.0)
        initial: list[dict] = []
        try:
            cache_dir = first.cache_path("BTC", "24H").parent
            first.subscribe("A", "BTC", "24H", initial.append)
            wait_until(
                lambda: first.channel_state("BTC", "24H")[
                    "success_count"
                ]
                >= 1
            )
            wait_until(lambda: (first.poll(), initial)[1])
            base_snapshot = initial[-1]
            self.assertEqual(base_snapshot["end"], BASE_TIME)
        finally:
            first.close()
        wait_pids_gone(self.sim_pids(control))

        future_snapshot = dict(base_snapshot)
        future_snapshot["end"] = BASE_TIME + 3600
        payload = json.dumps(future_snapshot, separators=(",", ":"))

        def divergent_builder(symbol, period, cache_dir):
            return [
                sys.executable,
                "-c",
                f"print({payload!r})",
            ]

        second = QuoteService(
            self.core_dir,
            cache_dir=cache_dir,
            refresh_interval=3600.0,
            command_builder=divergent_builder,
            fetch_timeout=10.0,
        )
        updates: list[dict] = []
        try:
            second.subscribe("A", "BTC", "24H", updates.append)
            second.poll()
            updates.clear()
            wait_until(
                lambda: second.channel_state("BTC", "24H")[
                    "success_count"
                ]
                >= 1
            )
            wait_until(lambda: second.poll() >= 1)
            state = second.channel_state("BTC", "24H")
            self.assertIsNone(state["last_error"])
            self.assertEqual(state["end"], BASE_TIME)
            self.assertEqual(updates[-1]["end"], BASE_TIME)
            self.assertEqual(second.snapshot("BTC", "24H")["end"], BASE_TIME)
        finally:
            second.close()

    def test_clock_skew_exit_code_status_and_replay(self) -> None:
        workspace = self.root / "clock-skew-exit"
        workspace.mkdir(parents=True)
        script = (
            "import sys; "
            "print('Coinpaper: Check the system date and time', "
            "file=sys.stderr); "
            "sys.exit(3)"
        )

        def builder(symbol, period, cache_dir):
            return [sys.executable, "-c", script]

        service = QuoteService(
            self.core_dir,
            cache_dir=workspace / "cache",
            refresh_interval=3600.0,
            command_builder=builder,
            fetch_timeout=10.0,
        )
        statuses: list[str] = []
        snapshots: list[dict] = []
        replay_statuses: list[str] = []
        try:
            service.subscribe(
                "A",
                "BTC",
                "24H",
                snapshots.append,
                status_callback=statuses.append,
            )
            wait_until(
                lambda: service.channel_state("BTC", "24H")[
                    "failure_count"
                ]
                >= 1
            )
            service.poll()
            state = service.channel_state("BTC", "24H")
            self.assertEqual(state["last_status"], "clock_skew")
            self.assertEqual(state["success_count"], 0)
            self.assertIn("clock skew", state["last_error"])
            self.assertIn(
                "Check the system date and time", state["last_error"]
            )
            self.assertEqual(statuses, ["clock_skew"])
            self.assertEqual(snapshots, [])
            self.assertIsNone(service.cached("BTC", "24H"))

            service.subscribe(
                "B",
                "BTC",
                "24H",
                lambda snapshot: None,
                status_callback=replay_statuses.append,
            )
            service.poll()
            self.assertEqual(replay_statuses, ["clock_skew"])
        finally:
            service.close()

    def test_clock_skew_exit_code_preserves_cache(self) -> None:
        seed, _sim, control = self.make_service(
            "clock-skew-cache", refresh=3600.0
        )
        try:
            seed.subscribe("A", "BTC", "24H", lambda snapshot: None)
            wait_until(
                lambda: seed.channel_state("BTC", "24H")[
                    "success_count"
                ]
                >= 1
            )
            cache_path = seed.cache_path("BTC", "24H")
            saved = cache_path.read_bytes()
        finally:
            seed.close()
            wait_pids_gone(self.sim_pids(control))

        script = (
            "import sys; "
            "print('Coinpaper: Check the system date and time', "
            "file=sys.stderr); "
            "sys.exit(3)"
        )

        def builder(symbol, period, cache_dir):
            return [sys.executable, "-c", script]

        service = QuoteService(
            self.core_dir,
            cache_dir=cache_path.parent,
            refresh_interval=3600.0,
            command_builder=builder,
            fetch_timeout=10.0,
        )
        statuses: list[str] = []
        snapshots: list[dict] = []
        try:
            service.subscribe(
                "A",
                "BTC",
                "24H",
                snapshots.append,
                status_callback=statuses.append,
            )
            wait_until(
                lambda: service.channel_state("BTC", "24H")[
                    "failure_count"
                ]
                >= 1
            )
            service.poll()
            self.assertEqual(statuses, ["clock_skew"])
            self.assertEqual(len(snapshots), 1)
            self.assertEqual(cache_path.read_bytes(), saved)
            cached = service.cached("BTC", "24H")
            self.assertIsNotNone(cached)
            self.assertEqual(cached["end"], snapshots[0]["end"])
        finally:
            service.close()

    def test_simulator_accepts_optional_core_offsets(self) -> None:
        spec = importlib.util.spec_from_file_location(
            "sim_quotes_offsets", SIM_SCRIPT
        )
        self.assertIsNotNone(spec)
        self.assertIsNotNone(spec.loader)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)

        class QuotesStub:
            @staticmethod
            def window(period, exchange):
                return 300, 288

        request = module.fake_request_json(
            QuotesStub(),
            {"exchanges": {"Coinbase": "ok"}},
            "BTC",
            "24H",
            BASE_TIME,
        )
        url = (
            "https://api.exchange.coinbase.com/products/BTC-USD/"
            "candles?granularity=300"
        )
        self.assertEqual(len(request(url, timeout=5)), 288)
        self.assertEqual(
            len(request(url, timeout=8, offsets=[])), 288
        )

if __name__ == "__main__":
    unittest.main()
