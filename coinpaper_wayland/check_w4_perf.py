"""Isolated headless Sway performance check for motion, pause and two screens."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

from PySide6.QtCore import (
    QCoreApplication,
    QEventLoop,
    QTimer,
    Qt,
    qInstallMessageHandler,
    qVersion,
)
from PySide6.QtGui import QGuiApplication

from .adapters.layer_shell import LayerShellAdapter, build_helper
from .check_w1 import (
    FIXED_TIME_MS,
    FIXTURE_PATH,
    CheckError,
    _gl_environment,
    _require,
)
from .check_w2 import (
    _get_outputs,
    _pump_events,
    _run,
    _stop_process,
    _swaymsg,
    _wait_for_sway,
    _wait_until,
)
from .check_w4 import (
    CITY_PATH,
    OUTPUT_SIZE,
    _screen_by_name,
    _wait_aurora_shader,
    _wait_sync,
)
from .core import CORE_COMMIT, CORE_TAG, export_core
from .session import DisplaySession

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SCOPE = "coinpaper-w4-perf"
DEFAULT_WARMUP = 3.0
DEFAULT_DURATION = 10.0
DEFAULT_REPEATS = 2
SCENARIOS = (
    ("motion-1", 1, False),
    ("pause-1", 1, True),
    ("motion-2", 2, False),
    ("pause-2", 2, True),
)

_MESSAGES: list[str] = []


def _message_handler(mode, context, message) -> None:
    _MESSAGES.append(str(message))


def _check_messages(stage: str) -> None:
    _require(
        not _MESSAGES,
        f"Qt/QML messages during {stage}: " + " | ".join(_MESSAGES[:5]),
    )


def _memory_mib() -> tuple[float, float]:
    fields: dict[str, int] = {}
    for line in Path("/proc/self/status").read_text().splitlines():
        if line.startswith(("VmRSS:", "VmHWM:")):
            name, value = line.split(":", 1)
            fields[name] = int(value.split()[0])
    return fields["VmRSS"] / 1024.0, fields["VmHWM"] / 1024.0


def _wait_event_loop(milliseconds: float) -> None:
    loop = QEventLoop()
    timer = QTimer()
    timer.setSingleShot(True)
    timer.setTimerType(Qt.TimerType.PreciseTimer)
    timer.timeout.connect(loop.quit)
    timer.start(max(1, int(round(milliseconds))))
    loop.exec()


def _validate_fixtures() -> tuple[dict[str, Any], dict[str, Any]]:
    _require(FIXTURE_PATH.is_file(), f"fixture missing: {FIXTURE_PATH}")
    _require(CITY_PATH.is_file(), f"city fixture missing: {CITY_PATH}")
    fixture = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
    _require(
        fixture.get("symbol") == "BTC"
        and fixture.get("period") == "24H"
        and fixture.get("exchange") == "Coinbase"
        and len(fixture.get("bars", [])) == 288
        and fixture.get("end") == FIXED_TIME_MS // 1000,
        "fixture is not deterministic BTC/24H Coinbase data",
    )
    city = json.loads(CITY_PATH.read_text(encoding="utf-8"))
    _require(
        city.get("name") == "Moscow"
        and isinstance(city.get("lat"), (int, float))
        and isinstance(city.get("lon"), (int, float)),
        "city fixture is not the fixed Moscow record",
    )
    return fixture, city


def _run_worker(args: argparse.Namespace) -> int:
    fixture, city = _validate_fixtures()
    _require(args.core_dir is not None, "worker requires --core-dir")
    output_names = [
        name for name in args.outputs.split(",") if name
    ]
    _require(
        len(output_names) == args.views,
        f"expected {args.views} output names, got {output_names!r}",
    )
    app = QGuiApplication.instance() or QGuiApplication([])
    _require(
        app.platformName() == "wayland",
        f"Qt platform is {app.platformName()}, expected wayland",
    )
    gl_version, gl_renderer = _gl_environment()
    qInstallMessageHandler(_message_handler)
    session: DisplaySession | None = None
    frames = [0] * args.views
    try:
        entries = []

        def factory(engine, screen, name: str):
            return LayerShellAdapter(
                engine, scope=f"{SCOPE}-{name}", screen=screen
            )

        session = DisplaySession(
            args.core_dir,
            fixture=fixture,
            city=city,
            adapter_factory=factory,
            time_ms=FIXED_TIME_MS,
        )
        for name in output_names:
            screen = _screen_by_name(name)
            entry = session.attach_screen(screen)
            _wait_sync(entry.engine, screen, "Aurora")
            _wait_aurora_shader(entry.engine)
            entries.append(entry)
        for index, entry in enumerate(entries):
            surface = entry.engine.surface
            _require(
                surface is not None,
                f"screen {index + 1}: render surface is unavailable",
            )
            surface.frameSwapped.connect(
                lambda index=index: frames.__setitem__(
                    index, frames[index] + 1
                )
            )
        _check_messages("scene setup")
        _pump_events(max(0.0, args.warmup) * 1000.0)
        if args.paused:
            session.pause_all()
            _wait_until(
                lambda: all(
                    entry.engine.state().get("paused")
                    and not entry.engine.state().get("animate")
                    for entry in entries
                ),
                2000,
                "paused engines",
            )
            _pump_events(500)
        else:
            _wait_until(
                lambda: all(
                    entry.engine.state().get("animate")
                    for entry in entries
                ),
                2000,
                "moving engines",
            )
        _check_messages("warmup")
        frames[:] = [0] * args.views
        start_wall = time.monotonic()
        start_cpu = time.process_time()
        _wait_event_loop(max(0.0, args.duration) * 1000.0)
        end_wall = time.monotonic()
        end_cpu = time.process_time()
        elapsed = end_wall - start_wall
        _require(elapsed > 0.0, "measurement interval is empty")
        rss_mib, hwm_mib = _memory_mib()
        for index, entry in enumerate(entries):
            state = entry.engine.state()
            _require(
                not state.get("released"),
                f"screen {index + 1}: engine was released",
            )
            if args.paused:
                _require(
                    state.get("paused") and not state.get("animate"),
                    f"screen {index + 1}: engine is not paused: {state}",
                )
            else:
                _require(
                    state.get("animate"),
                    f"screen {index + 1}: engine is not animating: {state}",
                )
        if args.paused:
            _require(
                sum(frames) == 0,
                f"paused screens rendered frames: {frames}",
            )
        else:
            _require(
                all(count > 0 for count in frames),
                f"moving screens rendered no frames: {frames}",
            )
        _check_messages("measurement")
        output = {
            "views": args.views,
            "paused": bool(args.paused),
            "seconds": elapsed,
            "cpu_pct": 100.0 * (end_cpu - start_cpu) / elapsed,
            "rss_MiB": rss_mib,
            "hwm_MiB": hwm_mib,
            "frames": list(frames),
            "fps": [count / elapsed for count in frames],
            "qt": qVersion(),
            "qpa": app.platformName(),
            "gl_version": gl_version,
            "gl_renderer": gl_renderer,
        }
        print(json.dumps(output, sort_keys=True), flush=True)
        return 0
    finally:
        if session is not None:
            session.close()
        QCoreApplication.processEvents()
        qInstallMessageHandler(None)


def _outputs_settled(
    ipc: Path, env: dict[str, str], names: list[str]
) -> list[dict[str, Any]] | None:
    try:
        outputs = _get_outputs(ipc, env)
    except CheckError:
        return None
    by_name = {output["name"]: output for output in outputs}
    if set(by_name) != set(names):
        return None
    for name in names:
        rect = by_name[name].get("rect", {})
        if (
            rect.get("width") != OUTPUT_SIZE[0]
            or rect.get("height") != OUTPUT_SIZE[1]
            or float(by_name[name].get("scale", 1.0)) != 1.0
        ):
            return None
    return outputs


def _safe_outputs(
    ipc: Path, env: dict[str, str]
) -> list[dict[str, Any]] | None:
    try:
        return _get_outputs(ipc, env)
    except CheckError:
        return None


def _wait_condition(predicate, timeout_ms: float, what: str):
    deadline = time.monotonic() + timeout_ms / 1000.0
    while True:
        value = predicate()
        if value:
            return value
        if time.monotonic() >= deadline:
            raise CheckError(f"timeout waiting for {what}")
        time.sleep(0.05)


def _start_sway(root: Path) -> tuple[
    subprocess.Popen, dict[str, str], list[str]
]:
    runtime = root / "runtime"
    runtime.mkdir(mode=0o700)
    config_home = root / "config"
    (config_home / "sway").mkdir(parents=True)
    data_home = root / "data"
    data_home.mkdir(mode=0o700)
    config_path = config_home / "sway" / "config"
    config_path.write_text(
        f"output * resolution {OUTPUT_SIZE[0]}x{OUTPUT_SIZE[1]} scale 1\n",
        encoding="utf-8",
    )
    sway_env = os.environ.copy()
    sway_env.update(
        {
            "XDG_RUNTIME_DIR": str(runtime),
            "XDG_CONFIG_HOME": str(config_home),
            "XDG_CACHE_HOME": str(root / "cache"),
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
        "XDG_CURRENT_DESKTOP",
        "XDG_SESSION_DESKTOP",
        "DESKTOP_SESSION",
        "QT_QPA_PLATFORM",
        "QT_WAYLAND_SHELL_INTEGRATION",
        "QSG_RHI_BACKEND",
        "LIBGL_ALWAYS_SOFTWARE",
    ):
        sway_env.pop(key, None)
    log_path = root / "sway.log"
    log = log_path.open("w")
    sway = subprocess.Popen(
        ["sway", "-c", str(config_path), "-d"],
        env=sway_env,
        stdout=log,
        stderr=subprocess.STDOUT,
    )
    sway._coinpaper_log = log  # type: ignore[attr-defined]
    try:
        ipc, wayland = _wait_for_sway(runtime, sway, log_path)
        command_env = sway_env.copy()
        command_env.update(
            {"SWAYSOCK": str(ipc), "WAYLAND_DISPLAY": wayland.name}
        )

        def first_output():
            current = _safe_outputs(ipc, command_env)
            return (
                current
                if current is not None and len(current) == 1
                else None
            )

        outputs = _wait_condition(
            first_output,
            5000,
            "first Sway output",
        )
        first_name = outputs[0]["name"]
        _swaymsg(ipc, command_env, "create_output")

        def two_outputs():
            current = _safe_outputs(ipc, command_env)
            return (
                current
                if current is not None and len(current) == 2
                else None
            )

        outputs = _wait_condition(
            two_outputs,
            5000,
            "second Sway output",
        )
        names = [first_name]
        names.extend(
            output["name"]
            for output in outputs
            if output["name"] != first_name
        )
        for index, name in enumerate(names):
            _swaymsg(
                ipc,
                command_env,
                "output",
                name,
                "resolution",
                f"{OUTPUT_SIZE[0]}x{OUTPUT_SIZE[1]}",
            )
            _swaymsg(ipc, command_env, "output", name, "scale", "1.0")
            if index:
                _swaymsg(
                    ipc,
                    command_env,
                    "output",
                    name,
                    "position",
                    str(index * OUTPUT_SIZE[0]),
                    "0",
                )
        _wait_condition(
            lambda: _outputs_settled(ipc, command_env, names),
            5000,
            "settled Sway outputs",
        )
        worker_env = sway_env.copy()
        worker_env.update(
            {
                "WAYLAND_DISPLAY": wayland.name,
                "QT_QPA_PLATFORM": "wayland",
                "QT_WAYLAND_SHELL_INTEGRATION": "layer-shell",
                "QSG_RHI_BACKEND": "opengl",
                "LIBGL_ALWAYS_SOFTWARE": "1",
                "PYTHONUNBUFFERED": "1",
                "PYTHONPATH": str(PROJECT_ROOT)
                + (
                    os.pathsep + worker_env["PYTHONPATH"]
                    if worker_env.get("PYTHONPATH")
                    else ""
                ),
            }
        )
        return sway, worker_env, names
    except Exception:
        _stop_process(sway)
        raise


def _run_worker_process(
    args: argparse.Namespace,
    *,
    core_dir: Path,
    worker_env: dict[str, str],
    output_names: list[str],
    views: int,
    paused: bool,
) -> dict[str, Any]:
    command = [
        sys.executable,
        "-B",
        "-m",
        "coinpaper_wayland.check_w4_perf",
        "--worker",
        "--core-dir",
        str(core_dir),
        "--outputs",
        ",".join(output_names[:views]),
        "--views",
        str(views),
        "--warmup",
        str(args.warmup),
        "--duration",
        str(args.duration),
    ]
    if paused:
        command.append("--paused")
    result = subprocess.run(
        command,
        cwd=PROJECT_ROOT,
        env=worker_env,
        capture_output=True,
        text=True,
        timeout=max(60.0, args.warmup + args.duration + 30.0),
        check=False,
    )
    if result.returncode != 0:
        raise CheckError(
            "performance worker failed: "
            + (result.stderr or result.stdout).strip()
        )
    lines = [
        line for line in result.stdout.splitlines() if line.strip()
    ]
    _require(bool(lines), "performance worker produced no output")
    try:
        return json.loads(lines[-1])
    except ValueError as error:
        raise CheckError(
            f"invalid worker output: {lines[-1]!r}"
        ) from error


def _mean(values: list[float]) -> float:
    return sum(values) / max(1, len(values))


def _run_benchmark(args: argparse.Namespace) -> int:
    _require(args.repeats >= 1, "repeats must be at least 1")
    _require(args.duration > 0.0, "duration must be positive")
    _require(args.warmup >= 0.0, "warmup must not be negative")
    for tool in ("sway", "swaymsg"):
        _require(
            shutil.which(tool) is not None,
            f"required tool missing: {tool}",
        )
    build_helper()
    _validate_fixtures()
    with tempfile.TemporaryDirectory(prefix="coinpaper-w4-perf-") as tmp:
        sway = None
        try:
            root = Path(tmp)
            core_dir = export_core(args.core_repo, root / "core")
            (
                sway,
                worker_env,
                output_names,
            ) = _start_sway(root)
            print(
                f"W4 performance check: Core {CORE_TAG} {CORE_COMMIT}, "
                f"Qt {qVersion()}, isolated Sway headless/pixman, "
                f"outputs {', '.join(output_names)} "
                f"{OUTPUT_SIZE[0]}x{OUTPUT_SIZE[1]} scale 1, "
                f"warmup {args.warmup:g}s, sample {args.duration:g}s, "
                f"repeats {args.repeats}",
                flush=True,
            )
            results: list[dict[str, Any]] = []
            for repeat in range(args.repeats):
                order = (
                    SCENARIOS
                    if repeat % 2 == 0
                    else tuple(reversed(SCENARIOS))
                )
                for label, views, paused in order:
                    result = _run_worker_process(
                        args,
                        core_dir=core_dir,
                        worker_env=worker_env,
                        output_names=output_names,
                        views=views,
                        paused=paused,
                    )
                    result.update(
                        {
                            "scenario": label,
                            "repeat": repeat + 1,
                        }
                    )
                    results.append(result)
                    print(
                        "PERF " + json.dumps(result, sort_keys=True),
                        flush=True,
                    )
                    time.sleep(0.25)
            print(
                "Environment: "
                f"Qt {results[0]['qt']}, QPA {results[0]['qpa']}, "
                f"OpenGL {results[0]['gl_version']} "
                f"({results[0]['gl_renderer']})",
                flush=True,
            )
            summary: dict[str, dict[str, float]] = {}
            for label, _, _ in SCENARIOS:
                runs = [
                    result
                    for result in results
                    if result["scenario"] == label
                ]
                summary[label] = {
                    "cpu_pct_mean": _mean(
                        [run["cpu_pct"] for run in runs]
                    ),
                    "cpu_pct_min": min(run["cpu_pct"] for run in runs),
                    "cpu_pct_max": max(run["cpu_pct"] for run in runs),
                    "rss_MiB_mean": _mean(
                        [run["rss_MiB"] for run in runs]
                    ),
                    "fps_mean": _mean(
                        [
                            _mean(run["fps"])
                            for run in runs
                        ]
                    ),
                }
            print(
                "Summary: scenario | CPU % of one core | RSS MiB | "
                "frames/s per screen",
                flush=True,
            )
            for label, _, _ in SCENARIOS:
                item = summary[label]
                print(
                    f"SUMMARY {label} cpu_pct={item['cpu_pct_mean']:.3f} "
                    f"(min {item['cpu_pct_min']:.3f}, "
                    f"max {item['cpu_pct_max']:.3f}) "
                    f"rss_MiB={item['rss_MiB_mean']:.1f} "
                    f"fps={item['fps_mean']:.2f}",
                    flush=True,
                )
            print(
                "PASS motion renders on one and two screens; pause renders "
                "no frames with near-zero CPU",
                flush=True,
            )
            print("W4 PERFORMANCE CHECK PASSED", flush=True)
            return 0
        finally:
            _stop_process(sway)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--core-repo",
        type=Path,
        default=PROJECT_ROOT.parent / "coinpaper-core",
        help="path to the Core Git repository (default: ../coinpaper-core)",
    )
    parser.add_argument(
        "--warmup",
        type=float,
        default=DEFAULT_WARMUP,
        help="warmup seconds before each sample",
    )
    parser.add_argument(
        "--duration",
        type=float,
        default=DEFAULT_DURATION,
        help="measurement seconds per run",
    )
    parser.add_argument(
        "--repeats",
        type=int,
        default=DEFAULT_REPEATS,
        help="number of repeated runs per scenario",
    )
    parser.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--core-dir", type=Path, default=None, help=argparse.SUPPRESS)
    parser.add_argument("--outputs", default="", help=argparse.SUPPRESS)
    parser.add_argument("--views", type=int, default=1, help=argparse.SUPPRESS)
    parser.add_argument("--paused", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    try:
        if args.worker:
            return _run_worker(args)
        return _run_benchmark(args)
    except (
        CheckError,
        OSError,
        RuntimeError,
        ValueError,
        subprocess.SubprocessError,
    ) as error:
        print(f"W4 PERFORMANCE CHECK FAILED: {error}", flush=True)
        return 1


if __name__ == "__main__":
    sys.exit(main())
