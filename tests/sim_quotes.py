#!/usr/bin/env python3
"""Simulated exchange backend that still runs Core scripts/quotes.py."""

from __future__ import annotations

import argparse
import importlib.util
import json
import math
import os
import sys
import time
import types
from pathlib import Path
from urllib.parse import parse_qs, urlparse

REAL_TIME = time.time
BASE_PRICES = {"BTC": 48000.0, "ETH": 3500.0, "SOL": 140.0}


def load_quotes(core_dir: Path):
    path = core_dir / "scripts" / "quotes.py"
    spec = importlib.util.spec_from_file_location("core_sim_quotes", path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load Core quotes from {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def log_event(log_path: Path, payload: dict) -> None:
    line = (json.dumps(payload, separators=(",", ":")) + "\n").encode()
    fd = os.open(
        log_path,
        os.O_WRONLY | os.O_CREAT | os.O_APPEND,
        0o600,
    )
    try:
        os.write(fd, line)
    finally:
        os.close(fd)


def read_control(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def make_rows(
    symbol: str,
    step: int,
    count: int,
    now: int,
    *,
    volume: bool = True,
) -> list[list[float | int]]:
    last = (int(now) // step) * step
    base = BASE_PRICES.get(symbol, 100.0)
    rows: list[list[float | int]] = []
    previous = base
    for index in range(count):
        stamp = last - (count - 1 - index) * step
        phase = ((stamp // step) * 37 % 100) / 100.0
        close = base * (
            1.0
            + 0.02 * math.sin(phase * math.tau)
            + 0.0001 * index
        )
        opening = previous
        low = min(opening, close) * 0.999
        high = max(opening, close) * 1.001
        trade_volume = (
            1.0 + abs(close - opening) / base * 10.0 if volume else 0.0
        )
        rows.append(
            [
                stamp,
                round(low, 2),
                round(high, 2),
                round(opening, 2),
                round(close, 2),
                round(trade_volume, 4),
            ]
        )
        previous = close
    return rows


def fake_request_json(quotes, control: dict, symbol: str, period: str, now: int):
    exchanges = control.get("exchanges", {})
    clock_skew = bool(control.get("clock_skew"))
    clock_offset = float(control.get("clock_offset", -360.0))

    # Core 0.1.3+ may pass offsets for HTTP clock evidence. Normal simulated
    # responses carry no headers; the clock_skew control simulates agreeing
    # samples while all exchange requests still fail.
    def request(url: str, timeout: int = 5, offsets=None):
        if clock_skew:
            if offsets is not None:
                offsets.append(clock_offset)
            raise TimeoutError(
                "simulated exchange outage with clock skew sample"
            )
        if "api.exchange.coinbase.com" in url:
            exchange = "Coinbase"
            parsed = urlparse(url)
            granularity = parse_qs(parsed.query).get("granularity", [""])[0]
            step, _ = quotes.window(period, exchange)
            if granularity and int(granularity) != step:
                raise ValueError("simulated Coinbase granularity mismatch")
            status = exchanges.get(exchange, "ok")
            if status == "error":
                raise TimeoutError("simulated Coinbase outage")
            rows = make_rows(
                symbol,
                step,
                quotes.window(period, exchange)[1],
                now,
                volume=status != "halt",
            )
            return rows
        if "api.kraken.com" in url:
            exchange = "Kraken"
            status = exchanges.get(exchange, "ok")
            if status == "error":
                raise TimeoutError("simulated Kraken outage")
            parsed = urlparse(url)
            interval = int(parse_qs(parsed.query).get("interval", ["1"])[0])
            step = interval * 60
            expected_step, count = quotes.window(period, exchange)
            if step != expected_step:
                raise ValueError("simulated Kraken interval mismatch")
            rows = make_rows(
                symbol, step, count, now, volume=status != "halt"
            )
            key = quotes.KRAKEN_PAIRS[symbol][1]
            return {
                "error": [],
                "result": {
                    key: [
                        [
                            row[0],
                            f"{row[3]:.2f}",
                            f"{row[2]:.2f}",
                            f"{row[1]:.2f}",
                            f"{row[4]:.2f}",
                            "0.0",
                            f"{row[5]:.4f}",
                            1,
                        ]
                        for row in rows
                    ]
                },
            }
        if "www.bitstamp.net" in url:
            exchange = "Bitstamp"
            status = exchanges.get(exchange, "ok")
            if status == "error":
                raise TimeoutError("simulated Bitstamp outage")
            parsed = urlparse(url)
            query = parse_qs(parsed.query)
            step = int(query.get("step", ["300"])[0])
            count = int(query.get("limit", ["288"])[0])
            expected_step, expected_count = quotes.window(period, exchange)
            if step != expected_step or count != expected_count:
                raise ValueError("simulated Bitstamp window mismatch")
            rows = make_rows(
                symbol, step, count, now, volume=status != "halt"
            )
            return {
                "data": {
                    "pair": symbol + "/USD",
                    "ohlc": [
                        {
                            "timestamp": str(row[0]),
                            "low": f"{row[1]:.2f}",
                            "high": f"{row[2]:.2f}",
                            "open": f"{row[3]:.2f}",
                            "close": f"{row[4]:.2f}",
                            "volume": f"{row[5]:.4f}",
                        }
                        for row in rows
                    ],
                }
            }
        raise ValueError("unexpected simulated URL")

    return request


REAL_TIME_SLEEP = time.sleep


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--core-dir", required=True, type=Path)
    parser.add_argument("--cache-dir", required=True, type=Path)
    parser.add_argument("--sim-dir", required=True, type=Path)
    parser.add_argument("symbol")
    parser.add_argument("period")
    args = parser.parse_args()
    control = read_control(args.sim_dir / "control.json")
    log_path = args.sim_dir / "requests.jsonl"
    pid = os.getpid()
    started = REAL_TIME()
    log_event(
        log_path,
        {
            "event": "start",
            "pid": pid,
            "time": started,
            "symbol": args.symbol,
            "period": args.period,
            "delay": float(control.get("delay", 0.0) or 0.0),
            "exchanges": control.get("exchanges", {}),
        },
    )
    code = 0
    try:
        delay = float(control.get("delay", 0.0) or 0.0)
        if delay > 0:
            REAL_TIME_SLEEP(delay)
        quotes = load_quotes(args.core_dir)
        now_value = control.get("now")
        if isinstance(now_value, (int, float)):
            fixed_now = int(now_value)
            quotes.time = types.SimpleNamespace(time=lambda: fixed_now)
            now = fixed_now
        else:
            now = int(REAL_TIME())
        quotes.request_json = fake_request_json(
            quotes, control, args.symbol, args.period, now
        )
        try:
            output = quotes.refresh(args.cache_dir, args.symbol, args.period)
        except (OSError, ValueError, KeyError, OverflowError) as error:
            clock_error = getattr(quotes, "ClockSkewError", None)
            if clock_error is not None and isinstance(error, clock_error):
                print(f"Coinpaper: {error}", file=sys.stderr)
                code = getattr(quotes, "CLOCK_EXIT", 3)
            else:
                print(
                    "Coinpaper feed unavailable: " + type(error).__name__,
                    file=sys.stderr,
                )
                code = 1
        else:
            print(json.dumps(output, separators=(",", ":")))
    finally:
        log_event(
            log_path,
            {
                "event": "end",
                "pid": pid,
                "time": REAL_TIME(),
                "symbol": args.symbol,
                "period": args.period,
                "returncode": code,
            },
        )
    return code


if __name__ == "__main__":
    sys.exit(main())
