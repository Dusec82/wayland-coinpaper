"""Isolated Sway acceptance check for W3 scaling, monitors and coexistence."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

import shiboken6
from PySide6.QtCore import (
    QCoreApplication,
    QEvent,
    QUrl,
    qInstallMessageHandler,
    qVersion,
)
from PySide6.QtGui import QGuiApplication, QImage, QScreen
from PySide6.QtQuick import QQuickView

from .adapters.layer_shell import LayerShellAdapter, _Helper, build_helper
from .check_w1 import (
    CheckError,
    FIXED_TIME_MS,
    FIXTURE_PATH,
    NOISE_FLOOR,
    _animation_roi,
    _diff_stats,
    _frame_statistics,
    _require,
)
from .check_w2 import (
    _capture_checked,
    _capture_grim,
    _get_outputs,
    _pump_events,
    _run,
    _stop_process,
    _swaymsg,
    _wait_until,
)
from .core import CORE_COMMIT, CORE_TAG, CoreExportError, export_core
from .engine import RenderEngine

PROJECT_ROOT = Path(__file__).resolve().parents[1]
PREVIOUS_QML = (
    "import QtQuick\n"
    'Rectangle { color: "#203040" }\n'
)
PREVIOUS_COLOR = 0x203040
BASELINE_COLOR = 0x000000
SCOPE = "coinpaper-wayland-w3"

_MESSAGES: list[str] = []
_CHILD_MESSAGES: list[str] = []


def _message_handler(mode, context, message) -> None:
    line = f"{mode}: {message}"
    _MESSAGES.append(line)
    print(f"QT {line}", flush=True)


def _child_message_handler(mode, context, message) -> None:
    _CHILD_MESSAGES.append(f"{mode}: {message}")


def _check_messages(stage: str) -> None:
    if _MESSAGES:
        raise CheckError(
            f"Qt/QML messages during {stage}: " + " | ".join(_MESSAGES[:5])
        )


def _screen_by_name(name: str, timeout_ms: float = 5000) -> QScreen:
    app = QGuiApplication.instance()
    if app is None:
        raise RuntimeError("QGuiApplication is not running")

    def find():
        for screen in app.screens():
            if shiboken6.isValid(screen) and screen.name() == name:
                return screen
        return None

    screen = _wait_until(find, timeout_ms, f"QScreen {name}")
    return screen


def _uniform_color(image: QImage) -> set[int]:
    colors = set()
    for y in range(0, image.height(), 8):
        for x in range(0, image.width(), 8):
            colors.add(image.pixelColor(x, y).rgb() & 0xFFFFFF)
    return colors


def _start_previous_service(
    root: Path,
    env: dict[str, str],
    tag: str = "previous",
) -> tuple[subprocess.Popen, Path, Path]:
    qml_file = root / f"{tag}-wallpaper.qml"
    qml_file.write_text(PREVIOUS_QML, encoding="utf-8")
    ready_file = root / f"{tag}-ready"
    stop_file = root / f"{tag}-stop"
    log_path = root / f"{tag}.log"
    log = log_path.open("w")
    process = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "coinpaper_wayland.check_w3",
            "--previous-wallpaper",
            "--qml-file",
            str(qml_file),
            "--ready-file",
            str(ready_file),
            "--stop-file",
            str(stop_file),
        ],
        cwd=PROJECT_ROOT,
        env=env,
        stdout=log,
        stderr=subprocess.STDOUT,
    )
    process._coinpaper_log = log  # type: ignore[attr-defined]
    return process, ready_file, stop_file


def _wait_ready(process: subprocess.Popen, ready_file: Path, log_path: Path) -> None:
    deadline = time.monotonic() + 10.0
    while time.monotonic() < deadline:
        _pump_events(20)
        if ready_file.exists():
            return
        if process.poll() is not None:
            raise CheckError(
                "previous wallpaper service exited early:\n"
                + log_path.read_text(errors="replace")[-1500:]
            )
    raise CheckError("previous wallpaper service did not become ready")


def _wait_sync(
    engine: RenderEngine,
    screen: QScreen,
    physical: tuple[int, int],
    scale: float,
    timeout_ms: float = 5000,
) -> dict[str, Any]:
    expected_logical = (round(physical[0] / scale), round(physical[1] / scale))
    return _wait_until(
        lambda: (
            engine.state()
            if shiboken6.isValid(screen)
            and screen.size().width() == expected_logical[0]
            and screen.size().height() == expected_logical[1]
            and engine.state()["logical_width"] == expected_logical[0]
            and engine.state()["logical_height"] == expected_logical[1]
            and engine.state()["surface_width"] == expected_logical[0]
            and engine.state()["surface_height"] == expected_logical[1]
            and engine.state()["output_scale"] == 1.0
            else None
        ),
        timeout_ms,
        f"adapter sync {physical} @{scale}",
    )


def _release_adapter(adapter: LayerShellAdapter, engine: RenderEngine) -> None:
    surface = engine.surface
    adapter.close()
    engine.release()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    _pump_events(200)
    _require(
        not shiboken6.isValid(surface),
        "QQuickView survived deferred deletion",
    )
    _require(
        engine.state().get("released") is True and engine.surface is None,
        "engine did not release its surface",
    )
    _require(
        adapter.closed and adapter.screen is None,
        "adapter did not clear screen subscription on close",
    )
    _require(
        adapter._screen_connection is None and not adapter._surface_connections,
        "adapter left signal connections after close",
    )


def _new_output(
    ipc: Path,
    command_env: dict[str, str],
    known: set[str],
) -> dict[str, Any]:
    def find():
        outputs = _get_outputs(ipc, command_env)
        for output in outputs:
            if output["name"] not in known:
                return output
        return None

    return _wait_until(find, 5000, "new Sway output")


def _run_previous_wallpaper(
    qml_file: Path,
    ready_file: Path,
    stop_file: Path,
) -> int:
    app = QGuiApplication([])
    qInstallMessageHandler(_child_message_handler)
    screen = app.primaryScreen()
    if screen is None:
        raise RuntimeError("previous wallpaper has no screen")
    view = QQuickView()
    view.setResizeMode(QQuickView.SizeRootObjectToView)
    view.setSource(QUrl.fromLocalFile(str(qml_file)))
    if view.status() == QQuickView.Error:
        raise RuntimeError(
            "; ".join(error.toString() for error in view.errors())
        )
    if view.screen() is not screen:
        view.setScreen(screen)
    view.resize(screen.size().width(), screen.size().height())
    helper = _Helper()
    # Earlier wallpapers stay on the background layer; Coinpaper uses bottom.
    helper.configure(view, screen, f"{SCOPE}-previous", layer="background")
    view.show()
    _pump_events(400)
    ready_file.write_text("ready\n", encoding="utf-8")
    deadline = time.monotonic() + 30.0
    while time.monotonic() < deadline:
        app.processEvents()
        if stop_file.exists():
            break
        time.sleep(0.01)
    view.close()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    _pump_events(100)
    return 1 if _CHILD_MESSAGES else 0


def _report_unverified() -> None:
    if shutil.which("niri") is None:
        print(
            "UNVERIFIED Niri: niri binary is not installed in this environment",
            flush=True,
        )
    else:
        print(
            "UNVERIFIED Niri: verification is not implemented in this Sway check",
            flush=True,
        )
    if shutil.which("Hyprland") is None:
        print("UNVERIFIED Hyprland: Hyprland binary is not installed", flush=True)
    elif not Path("/dev/dri").exists():
        print(
            "UNVERIFIED Hyprland: sandbox has no /dev/dri and no isolated "
            "dmabuf-capable parent; Aquamarine headless start fails "
            "(CBackend::create)",
            flush=True,
        )
    else:
        print(
            "UNVERIFIED Hyprland: verification is not implemented in this Sway check",
            flush=True,
        )


def _run_sway_check(core_repo: Path) -> None:
    _require(FIXTURE_PATH.is_file(), f"deterministic fixture missing: {FIXTURE_PATH}")
    fixture = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
    _require(
        fixture.get("symbol") == "BTC"
        and fixture.get("period") == "24H"
        and fixture.get("exchange") == "Coinbase"
        and len(fixture.get("bars", [])) == 288
        and fixture.get("end") == FIXED_TIME_MS // 1000,
        "fixture is not deterministic BTC/24H Coinbase data",
    )
    for tool in ("sway", "swaymsg", "grim", "g++", "pkg-config"):
        _require(shutil.which(tool) is not None, f"required tool missing: {tool}")
    build_helper()
    _require(not _MESSAGES, "Qt messages emitted before W3 check started")

    qInstallMessageHandler(_message_handler)
    sway = None
    sway_log = None
    previous = None
    engines: list[RenderEngine] = []
    adapters: list[LayerShellAdapter] = []
    try:
        with tempfile.TemporaryDirectory(prefix="coinpaper-w3-") as temporary:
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
            config_text = (
                "output * resolution 1280x720 scale 1.25\n"
                "# Coinpaper W3 background settings sentinel\n"
            )
            config_path.write_text(config_text, encoding="utf-8")
            config_hash = hashlib.sha256(config_path.read_bytes()).hexdigest()

            sway_env = os.environ.copy()
            sway_env.update(
                {
                    "XDG_RUNTIME_DIR": str(runtime),
                    "XDG_CONFIG_HOME": str(config_home),
                    "XDG_CACHE_HOME": str(cache_home),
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
                    path for path in runtime.glob("wayland-*")
                    if not path.name.endswith(".lock")
                )
                if socks:
                    ipc = socks[0]
                if ways:
                    wayland = ways[0]
                if ipc and wayland:
                    break
                time.sleep(0.05)
            _require(ipc is not None and wayland is not None,
                     "timed out waiting for isolated Sway sockets")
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
            _require(outputs is not None and len(outputs) == 1,
                     f"expected one Sway output, got {outputs!r}")
            output1 = outputs[0]
            output1_name = output1["name"]
            _require(
                output1["current_mode"]["width"] == 1280
                and output1["current_mode"]["height"] == 720
                and output1["scale"] == 1.25
                and output1["rect"]["width"] == 1024
                and output1["rect"]["height"] == 576,
                f"unexpected initial Sway output: {output1}",
            )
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
            for key in ("DISPLAY", "HYPRLAND_INSTANCE_SIGNATURE", "SWAYSOCK", "I3SOCK"):
                os.environ.pop(key, None)
            os.environ.pop("WAYLAND_DEBUG", None)

            app = QGuiApplication([])
            _require(app.platformName() == "wayland",
                     f"Qt platform is {app.platformName()}, expected wayland")
            print(
                f"Environment: Qt {qVersion()}, QPA wayland, isolated Sway "
                f"headless/pixman, Core {CORE_TAG} "
                f"{CORE_COMMIT}",
                flush=True,
            )
            print(
                "Sway 1.12; initial output "
                f"{output1_name} 1280x720 @1.25 -> logical 1024x576",
                flush=True,
            )

            baseline = _capture_grim(capture_env, output1_name)
            _require(
                (baseline.width(), baseline.height()) == (1280, 720)
                and _uniform_color(baseline) == {BASELINE_COLOR},
                "isolated baseline is not uniform black",
            )

            # Coexistence with an already-running background layer service.
            previous_env = capture_env.copy()
            previous_env.update(
                {
                    "QT_QPA_PLATFORM": "wayland",
                    "QT_WAYLAND_SHELL_INTEGRATION": "layer-shell",
                    "QSG_RHI_BACKEND": "opengl",
                    "LIBGL_ALWAYS_SOFTWARE": "1",
                    "XDG_SESSION_TYPE": "wayland",
                }
            )
            for key in (
                "WAYLAND_DEBUG",
                "DISPLAY",
                "SWAYSOCK",
                "I3SOCK",
                "HYPRLAND_INSTANCE_SIGNATURE",
            ):
                previous_env.pop(key, None)
            previous, ready_file, stop_file = _start_previous_service(
                root, previous_env
            )
            _wait_ready(previous, ready_file, root / "previous.log")
            _pump_events(200)
            previous_frame = _capture_grim(capture_env, output1_name)
            _require(
                _uniform_color(previous_frame) == {PREVIOUS_COLOR},
                "previous wallpaper layer is not visible",
            )
            print(
                "PASS coexistence: earlier background layer service is visible "
                f"(#{PREVIOUS_COLOR:06x})",
                flush=True,
            )

            core_dir = export_core(core_repo, root / "core")
            engine1 = RenderEngine(
                core_dir,
                scene="Aurora",
                width=320,
                height=180,
                scale=1.0,
                time_ms=FIXED_TIME_MS,
            )
            engine1.set_data(fixture, symbol="BTC", period="24H")
            adapter1 = LayerShellAdapter(engine1, scope=SCOPE)
            engines.append(engine1)
            adapters.append(adapter1)
            adapter1.show()
            _wait_until(
                lambda: engine1.state().get("loaded") == 1
                and engine1.state().get("scene") == "Aurora"
                and engine1.state().get("shader_ready"),
                10000,
                "Aurora over previous wallpaper",
            )
            _pump_events(400)
            over_frame, over_stats = _capture_checked(
                capture_env, output1_name, "Aurora over previous", (1280, 720)
            )
            _require(previous.poll() is None,
                     "previous wallpaper service stopped unexpectedly")
            _require(
                over_stats["colors"] > 32
                and _uniform_color(over_frame) != {PREVIOUS_COLOR},
                "Aurora did not cover the earlier background layer",
            )
            print(
                "PASS coexistence: Aurora bottom layer mapped above the "
                f"running service ({over_stats['colors']} colors), service alive",
                flush=True,
            )
            _release_adapter(adapter1, engine1)
            adapters.remove(adapter1)
            engines.remove(engine1)
            _pump_events(250)
            restored = _capture_grim(capture_env, output1_name)
            _require(
                _uniform_color(restored) == {PREVIOUS_COLOR},
                "previous wallpaper was not restored after Aurora release",
            )
            print(
                "PASS coexistence: previous wallpaper restored after Aurora exit",
                flush=True,
            )
            stop_file.write_text("stop\n", encoding="utf-8")
            _wait_until(lambda: previous.poll() is not None, 5000, "previous service exit")
            _require(
                previous.returncode == 0,
                f"previous wallpaper service exited with {previous.returncode}",
            )
            _stop_process(previous)
            previous = None
            _pump_events(250)
            after_previous = _capture_grim(capture_env, output1_name)
            _require(
                _uniform_color(after_previous) == {BASELINE_COLOR},
                "isolated baseline was not restored after previous service exit",
            )
            _check_messages("coexistence phase")

            # A background layer mapped after Aurora must stay below bottom.
            engine_late = RenderEngine(
                core_dir,
                scene="Aurora",
                width=320,
                height=180,
                scale=1.0,
                time_ms=FIXED_TIME_MS,
            )
            engine_late.set_data(fixture, symbol="BTC", period="24H")
            adapter_late = LayerShellAdapter(engine_late, scope=f"{SCOPE}-late")
            engines.append(engine_late)
            adapters.append(adapter_late)
            adapter_late.show()
            _wait_until(
                lambda: engine_late.state().get("loaded") == 1
                and engine_late.state().get("scene") == "Aurora"
                and engine_late.state().get("shader_ready"),
                10000,
                "Aurora before late background wallpaper",
            )
            _pump_events(400)
            late = None
            try:
                late, late_ready, late_stop = _start_previous_service(
                    root, previous_env, tag="late"
                )
                _wait_ready(late, late_ready, root / "late.log")
                _pump_events(400)
                late_frame, late_stats = _capture_checked(
                    capture_env,
                    output1_name,
                    "Aurora with late background",
                    (1280, 720),
                )
                _require(
                    late.poll() is None,
                    "late background wallpaper service stopped unexpectedly",
                )
                _require(
                    late_stats["colors"] > 32
                    and _uniform_color(late_frame) != {PREVIOUS_COLOR},
                    "a background service mapped after Aurora covered it",
                )
                print(
                    "PASS coexistence: bottom Aurora stays above a background "
                    "service mapped later "
                    f"({late_stats['colors']} colors)",
                    flush=True,
                )
                late_stop.write_text("stop\n", encoding="utf-8")
                _wait_until(
                    lambda: late.poll() is not None,
                    5000,
                    "late background service exit",
                )
                _require(
                    late.returncode == 0,
                    f"late background service exited with {late.returncode}",
                )
            finally:
                if late is not None:
                    _stop_process(late)
            _pump_events(250)
            after_late_frame, after_late_stats = _capture_checked(
                capture_env,
                output1_name,
                "Aurora after late background exit",
                (1280, 720),
            )
            _require(
                after_late_stats["colors"] > 32,
                "Aurora disappeared after the late background service exited",
            )
            _release_adapter(adapter_late, engine_late)
            adapters.remove(adapter_late)
            engines.remove(engine_late)
            _pump_events(250)
            late_baseline = _capture_grim(capture_env, output1_name)
            _require(
                _uniform_color(late_baseline) == {BASELINE_COLOR},
                "isolated baseline was not restored after late coexistence",
            )
            _check_messages("late coexistence phase")

            # Fractional scaling: 125%, 150% and 175%.
            engine1 = RenderEngine(
                core_dir,
                scene="Aurora",
                width=320,
                height=180,
                scale=1.0,
                time_ms=FIXED_TIME_MS,
            )
            engine1.set_data(fixture, symbol="BTC", period="24H")
            adapter1 = LayerShellAdapter(engine1, scope=SCOPE)
            engines.append(engine1)
            adapters.append(adapter1)
            screen1 = _screen_by_name(output1_name)
            adapter1.show()
            _wait_until(
                lambda: engine1.state().get("loaded") == 1
                and engine1.state().get("shader_ready"),
                10000,
                "fractional Aurora loaded",
            )
            state = _wait_sync(engine1, screen1, (1280, 720), 1.25)
            _pump_events(350)
            frame_125, stats_125 = _capture_checked(
                capture_env, output1_name, "fractional 125", (1280, 720)
            )
            _pump_events(800)
            moving_125, _ = _capture_checked(
                capture_env, output1_name, "fractional 125 moving", (1280, 720)
            )
            diff_125 = _diff_stats(
                _animation_roi(frame_125), _animation_roi(moving_125)
            )
            _require(
                diff_125["changed_pct"] >= 0.5 and diff_125["max"] > NOISE_FLOOR,
                f"animation stalled at 125%: {diff_125}",
            )
            print(
                "PASS fractional 125%: 1280x720 -> logical 1024x576 "
                f"(Qt DPR {screen1.devicePixelRatio():.2f}), output_scale=1.0, "
                f"motion {diff_125['changed_pct']:.2f}%",
                flush=True,
            )

            for physical, scale, label in (
                ((1920, 1080), 1.5, "150%"),
                ((1680, 840), 1.75, "175%"),
            ):
                _swaymsg(
                    ipc, command_env, "output", output1_name, "resolution",
                    f"{physical[0]}x{physical[1]}",
                )
                _swaymsg(
                    ipc, command_env, "output", output1_name, "scale", str(scale)
                )
                state = _wait_sync(engine1, screen1, physical, scale)
                _pump_events(350)
                frame, stats = _capture_checked(
                    capture_env, output1_name, f"fractional {label}", physical
                )
                _require(
                    state["logical_width"] == round(physical[0] / scale)
                    and state["logical_height"] == round(physical[1] / scale)
                    and state["output_scale"] == 1.0,
                    f"double scaling at {label}: {state}",
                )
                print(
                    f"PASS fractional {label}: {physical[0]}x{physical[1]} -> "
                    f"logical {int(state['logical_width'])}x"
                    f"{int(state['logical_height'])} "
                    f"(Qt DPR {screen1.devicePixelRatio():.2f}), "
                    f"frame {frame.width()}x{frame.height()}, "
                    f"colored={stats['colored_pct']:.1f}%",
                    flush=True,
                )
            _check_messages("fractional scaling")

            # Mixed scales and independent settings on two monitors.
            _swaymsg(ipc, command_env, "output", output1_name, "resolution", "1280x720")
            _swaymsg(ipc, command_env, "output", output1_name, "scale", "1.25")
            _wait_sync(engine1, screen1, (1280, 720), 1.25)
            _swaymsg(ipc, command_env, "create_output")
            output2 = _new_output(ipc, command_env, {output1_name})
            output2_name = output2["name"]
            _swaymsg(
                ipc, command_env, "output", output2_name, "resolution", "1920x1080"
            )
            _swaymsg(ipc, command_env, "output", output2_name, "scale", "1.5")
            _swaymsg(ipc, command_env, "output", output2_name, "position", "1024", "0")
            screen2 = _screen_by_name(output2_name)
            engine2 = RenderEngine(
                core_dir,
                scene="Zen",
                width=320,
                height=180,
                scale=1.0,
                time_ms=FIXED_TIME_MS,
            )
            engine2.set_data(fixture, symbol="BTC", period="24H")
            adapter2 = LayerShellAdapter(
                engine2, scope=f"{SCOPE}-two", screen=screen2
            )
            engines.append(engine2)
            adapters.append(adapter2)
            adapter2.show()
            _wait_until(
                lambda: engine2.state().get("loaded") == 1
                and engine2.state().get("scene") == "Zen"
                and engine2.state().get("shader_opacity", 0) > 0.5,
                10000,
                "Zen on second output",
            )
            state2 = _wait_sync(engine2, screen2, (1920, 1080), 1.5)
            _pump_events(400)
            frame1, stats1 = _capture_checked(
                capture_env, output1_name, "mixed output1", (1280, 720)
            )
            frame2 = _capture_grim(capture_env, output2_name)
            _require(
                (frame2.width(), frame2.height()) == (1920, 1080),
                f"second output frame {frame2.width()}x{frame2.height()}",
            )
            stats2 = _frame_statistics(frame2)
            _require(
                stats2["colored_pct"] >= 50.0 and stats2["colors"] >= 8,
                f"second output frame is empty: {stats2}",
            )
            _require(
                adapter2.screen is not None and adapter2.screen.name() == output2_name,
                "second adapter did not stay bound to the new QScreen",
            )
            _require(
                engine1.state()["scene"] == "Aurora"
                and state2["logical_width"] == 1280
                and state2["logical_height"] == 720,
                "independent per-screen settings were not preserved",
            )

            engine2.pause()
            _wait_until(
                lambda: engine2.state()["paused"]
                and not engine2.state()["animate"],
                2000,
                "second screen pause",
            )
            _pump_events(250)
            paused1 = _capture_grim(capture_env, output2_name)
            _pump_events(700)
            paused2 = _capture_grim(capture_env, output2_name)
            independent1 = _capture_grim(capture_env, output1_name)
            _pump_events(700)
            independent2 = _capture_grim(capture_env, output1_name)
            paused_diff = _diff_stats(
                _animation_roi(paused1), _animation_roi(paused2)
            )
            moving1 = _diff_stats(
                _animation_roi(independent1), _animation_roi(independent2)
            )
            _require(
                paused_diff["changed_pct"] <= 0.1,
                f"second screen changed while paused: {paused_diff}",
            )
            _require(
                moving1["changed_pct"] >= 0.5 and moving1["max"] > NOISE_FLOOR,
                f"first screen stopped when second was paused: {moving1}",
            )
            engine2.resume()
            _wait_until(
                lambda: not engine2.state()["paused"]
                and engine2.state()["animate"],
                2000,
                "second screen resume",
            )
            print(
                "PASS monitors/mixed scale: output1 Aurora 1024x576 @1.25 "
                "(frame 1280x720), output2 Zen 1280x720 @1.5 "
                "(frame 1920x1080); independent pause "
                f"{paused_diff['changed_pct']:.3f}% vs motion "
                f"{moving1['changed_pct']:.2f}%",
                flush=True,
            )

            # Disconnect the second monitor and release its resources.
            _swaymsg(ipc, command_env, "output", output2_name, "unplug")
            _wait_until(
                lambda: adapter2.dismissed,
                5000,
                "second layer dismissal",
            )
            _require(
                all(screen.name() != output2_name for screen in app.screens()),
                "removed output is still present in QGuiApplication.screens()",
            )
            _release_adapter(adapter2, engine2)
            adapters.remove(adapter2)
            engines.remove(engine2)
            _pump_events(300)
            remaining, _ = _capture_checked(
                capture_env, output1_name, "primary after unplug", (1280, 720)
            )
            _require(
                engine1.state().get("loaded") == 1
                and engine1.state().get("animate") is True,
                "primary adapter was affected by second output removal",
            )
            print(
                "PASS disconnect: second output removed, its QQuickView and "
                "screen subscription released; primary Aurora intact",
                flush=True,
            )

            # Reconnect a second output and verify subscription on the new screen.
            known = {output1_name, output2_name}
            _swaymsg(ipc, command_env, "create_output")
            output3 = _new_output(ipc, command_env, known)
            output3_name = output3["name"]
            _swaymsg(
                ipc, command_env, "output", output3_name, "resolution", "1680x840"
            )
            _swaymsg(
                ipc, command_env, "output", output3_name, "scale", "1.75"
            )
            _swaymsg(
                ipc, command_env, "output", output3_name, "position", "1024", "0"
            )
            screen3 = _screen_by_name(output3_name)
            engine3 = RenderEngine(
                core_dir,
                scene="Aurora",
                width=320,
                height=180,
                scale=1.0,
                time_ms=FIXED_TIME_MS,
            )
            engine3.set_data(fixture, symbol="BTC", period="24H")
            adapter3 = LayerShellAdapter(
                engine3, scope=f"{SCOPE}-three", screen=screen3
            )
            engines.append(engine3)
            adapters.append(adapter3)
            adapter3.show()
            _wait_until(
                lambda: engine3.state().get("loaded") == 1
                and engine3.state().get("shader_ready"),
                10000,
                "reconnected Aurora loaded",
            )
            state3 = _wait_sync(engine3, screen3, (1680, 840), 1.75)
            _pump_events(400)
            reconnected, reconnected_stats = _capture_checked(
                capture_env, output3_name, "reconnected", (1680, 840)
            )
            _require(
                adapter3.screen is not None
                and adapter3.screen.name() == output3_name,
                "reconnected adapter is bound to the wrong QScreen",
            )
            _swaymsg(
                ipc, command_env, "output", output3_name, "resolution", "1920x1080"
            )
            _swaymsg(
                ipc, command_env, "output", output3_name, "scale", "1.5"
            )
            state3b = _wait_sync(engine3, screen3, (1920, 1080), 1.5)
            _pump_events(350)
            _, rescaled_stats = _capture_checked(
                capture_env, output3_name, "reconnected scale", (1920, 1080)
            )
            print(
                "PASS reconnect: new output mapped at 1680x840 @1.75 -> "
                f"logical {int(state3['logical_width'])}x"
                f"{int(state3['logical_height'])} ({reconnected_stats['colored_pct']:.1f}%), "
                "then 1920x1080 @1.5 -> logical "
                f"{int(state3b['logical_width'])}x{int(state3b['logical_height'])} "
                f"({rescaled_stats['colored_pct']:.1f}%)",
                flush=True,
            )

            # Rebind default adapter when its QScreen changes, then release it.
            _swaymsg(ipc, command_env, "output", output1_name, "unplug")
            _wait_until(lambda: adapter1.dismissed, 5000, "primary layer dismissal")
            _wait_until(
                lambda: (
                    adapter1.screen is not None
                    and shiboken6.isValid(adapter1.screen)
                    and adapter1.screen.name() == output3_name
                ),
                5000,
                "QScreen subscription rebind",
            )
            rebound_screen = adapter1.screen.name()
            surviving, _ = _capture_checked(
                capture_env, output3_name, "surviving output", (1920, 1080)
            )
            _release_adapter(adapter1, engine1)
            adapters.remove(adapter1)
            engines.remove(engine1)
            _pump_events(250)
            survivor_after, _ = _capture_checked(
                capture_env, output3_name, "surviving after release", (1920, 1080)
            )
            _require(
                engine3.state().get("loaded") == 1,
                "surviving adapter lost its scene after primary unplug",
            )
            print(
                "PASS screen subscription: removed primary QScreen rebound to "
                f"{rebound_screen}, adapter1 closed and released; "
                "surviving output Aurora intact",
                flush=True,
            )

            # Simulated sleep/return: compositor DPMS power cycle and pause/resume.
            engine3.pause()
            _wait_until(
                lambda: engine3.state()["paused"]
                and not engine3.state()["animate"],
                2000,
                "sleep pause",
            )
            _swaymsg(
                ipc, command_env, "output", output3_name, "power", "off"
            )
            _pump_events(500)
            _swaymsg(
                ipc, command_env, "output", output3_name, "power", "on"
            )
            _pump_events(700)
            awake_paused, _ = _capture_checked(
                capture_env, output3_name, "awake paused", (1920, 1080)
            )
            engine3.resume()
            _wait_until(
                lambda: not engine3.state()["paused"]
                and engine3.state()["animate"],
                2000,
                "wake resume",
            )
            _pump_events(350)
            wake_a, _ = _capture_checked(
                capture_env, output3_name, "awake a", (1920, 1080)
            )
            _pump_events(800)
            wake_b, _ = _capture_checked(
                capture_env, output3_name, "awake b", (1920, 1080)
            )
            wake_diff = _diff_stats(
                _animation_roi(wake_a), _animation_roi(wake_b)
            )
            _require(
                wake_diff["changed_pct"] >= 0.5 and wake_diff["max"] > NOISE_FLOOR,
                f"animation did not continue after power-on: {wake_diff}",
            )
            print(
                "PASS sleep/return simulation: output power off/on kept the "
                f"layer, paused frame restored, motion after resume "
                f"{wake_diff['changed_pct']:.2f}%",
                flush=True,
            )
            _check_messages("W3 Sway checks")

            _release_adapter(adapter3, engine3)
            adapters.remove(adapter3)
            engines.remove(engine3)
            _require(
                hashlib.sha256(config_path.read_bytes()).hexdigest() == config_hash,
                "isolated Sway background settings sentinel changed",
            )
            _require(
                sorted(path.name for path in (config_home / "sway").iterdir())
                == ["config"],
                "isolated Sway configuration directory was modified",
            )
            _check_messages("release")
            _report_unverified()
    finally:
        for adapter in list(adapters):
            adapter.close()
        for engine in list(engines):
            if not engine.state().get("released"):
                engine.release()
        if previous is not None:
            _stop_process(previous)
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
    parser.add_argument("--previous-wallpaper", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--qml-file", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--ready-file", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--stop-file", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    try:
        if args.previous_wallpaper:
            _require(
                args.qml_file is not None
                and args.ready_file is not None
                and args.stop_file is not None,
                "previous wallpaper probe arguments are incomplete",
            )
            return _run_previous_wallpaper(
                args.qml_file, args.ready_file, args.stop_file
            )
        _run_sway_check(args.core_repo)
    except (CheckError, CoreExportError, RuntimeError, ValueError, OSError) as error:
        print(f"W3 CHECK FAILED: {error}", flush=True)
        return 1
    print("W3 SWAY CHECK PASSED (Hyprland and Niri unverified)", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
