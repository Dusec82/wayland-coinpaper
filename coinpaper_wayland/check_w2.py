"""Acceptance check for W2 Layer Shell output with the unchanged engine."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

import shiboken6
from PySide6.QtCore import QCoreApplication, QEvent, qInstallMessageHandler, qVersion
from PySide6.QtGui import QGuiApplication, QImage

from .adapters.layer_shell import DEFAULT_SCOPE, LayerShellAdapter, build_helper
from .adapters.offscreen import OffscreenAdapter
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
from .core import CORE_COMMIT, CORE_TAG, CoreExportError, export_core
from .engine import RenderEngine

PROJECT_ROOT = Path(__file__).resolve().parents[1]
ENGINE_PATH = Path(__file__).resolve().parent / "engine.py"
INITIAL_LOGICAL = (640, 360)
INITIAL_PHYSICAL = (1280, 720)
INITIAL_SCALE = 2.0
RESIZED_PHYSICAL = (960, 540)
RESIZED_LOGICAL_AT_SCALE_2 = (480, 270)
RESIZED_LOGICAL_AT_SCALE_1 = (960, 540)
SCOPE = DEFAULT_SCOPE
SWAY_CONFIG_TEXT = (
    f"output * resolution {INITIAL_PHYSICAL[0]}x{INITIAL_PHYSICAL[1]} "
    f"scale {int(INITIAL_SCALE)}\n"
    "# Coinpaper W2 background settings sentinel\n"
)

_MESSAGES: list[str] = []
_PROBE_MESSAGES: list[str] = []


def _message_handler(mode, context, message) -> None:
    line = f"{mode}: {message}"
    _MESSAGES.append(line)
    print(f"QT {line}", flush=True)


def _probe_message_handler(mode, context, message) -> None:
    _PROBE_MESSAGES.append(f"{mode}: {message}")


def _engine_sha256() -> str:
    return hashlib.sha256(ENGINE_PATH.read_bytes()).hexdigest()


def _pump_events(milliseconds: float) -> None:
    app = QGuiApplication.instance()
    if app is None:
        raise RuntimeError("QGuiApplication is not running")
    deadline = time.monotonic() + milliseconds / 1000.0
    while True:
        app.processEvents()
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        time.sleep(min(0.005, remaining))


def _wait_until(predicate, timeout_ms: float, what: str):
    app = QGuiApplication.instance()
    if app is None:
        raise RuntimeError("QGuiApplication is not running")
    deadline = time.monotonic() + timeout_ms / 1000.0
    while True:
        app.processEvents()
        value = predicate()
        if value:
            return value
        if time.monotonic() >= deadline:
            raise CheckError(f"timeout waiting for {what}")
        time.sleep(0.005)


def _check_messages(stage: str) -> None:
    if _MESSAGES:
        raise CheckError(
            f"Qt/QML messages during {stage}: " + " | ".join(_MESSAGES[:5])
        )


def _run(command: list[str], env: dict[str, str], timeout: float = 10) -> subprocess.CompletedProcess:
    return subprocess.run(
        command,
        env=env,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


def _swaymsg(ipc: Path, env: dict[str, str], *args: str) -> str:
    result = _run(["swaymsg", "-s", str(ipc), *args], env)
    if result.returncode != 0:
        raise CheckError(
            f"swaymsg {' '.join(args)} failed: "
            + (result.stderr or result.stdout).strip()
        )
    return result.stdout


def _get_outputs(ipc: Path, env: dict[str, str]) -> list[dict[str, Any]]:
    return json.loads(_swaymsg(ipc, env, "-t", "get_outputs"))


def _focused_node(node: dict[str, Any]) -> dict[str, Any] | None:
    if node.get("focused"):
        return node
    for child in node.get("nodes", []) + node.get("floating_nodes", []):
        found = _focused_node(child)
        if found:
            return found
    return None


def _get_focus(ipc: Path, env: dict[str, str]) -> tuple[int | None, int | None]:
    tree = json.loads(_swaymsg(ipc, env, "-t", "get_tree"))
    focused = _focused_node(tree)
    seats = json.loads(_swaymsg(ipc, env, "-t", "get_seats"))
    seat_focus = seats[0].get("focus") if seats else None
    focused_id = focused.get("id") if focused and focused.get("type") == "con" else None
    return focused_id, seat_focus


def _wait_for_sway(
    runtime: Path, sway: subprocess.Popen, log_path: Path
) -> tuple[Path, Path]:
    deadline = time.monotonic() + 10.0
    ipc = None
    wayland = None
    while time.monotonic() < deadline:
        if sway.poll() is not None:
            raise CheckError(
                "isolated Sway exited early:\n"
                + log_path.read_text(errors="replace")[-2000:]
            )
        sockets = sorted(runtime.glob("sway-ipc.*.sock"))
        if sockets:
            ipc = sockets[0]
        sockets = sorted(
            path for path in runtime.glob("wayland-*")
            if not path.name.endswith(".lock")
        )
        if sockets:
            wayland = sockets[0]
        if ipc and wayland:
            return ipc, wayland
        time.sleep(0.05)
    raise CheckError("timed out waiting for isolated Sway sockets")


def _capture_grim(env: dict[str, str], output: str) -> QImage:
    result = subprocess.run(
        ["grim", "-o", output, "-"],
        env=env,
        capture_output=True,
        timeout=10,
        check=False,
    )
    if result.returncode != 0:
        raise CheckError(
            "grim capture failed: "
            + result.stderr.decode("utf-8", "replace").strip()
        )
    image = QImage.fromData(result.stdout, "PNG")
    if image.isNull():
        raise CheckError("grim returned an empty or invalid image")
    return image


def _capture_checked(
    env: dict[str, str],
    output: str,
    label: str,
    expected_size: tuple[int, int],
) -> tuple[QImage, dict[str, float | int]]:
    image = _capture_grim(env, output)
    _require(
        (image.width(), image.height()) == expected_size,
        f"{label}: captured {image.width()}x{image.height()}, "
        f"expected {expected_size[0]}x{expected_size[1]}",
    )
    stats = _frame_statistics(image)
    _require(
        stats["colored_pct"] >= 70.0 and stats["colors"] >= 32,
        f"{label}: layer frame is visually empty ({stats})",
    )
    return image, stats


def _start_foot(
    env: dict[str, str],
    capture_file: Path,
    log_path: Path,
) -> subprocess.Popen:
    script = (
        f"IFS= read -r line; printf '%s\\n' \"$line\" > {shlex.quote(str(capture_file))}"
    )
    log = log_path.open("w")
    process = subprocess.Popen(
        ["foot", "sh", "-c", script],
        env=env,
        stdout=log,
        stderr=subprocess.STDOUT,
    )
    process._coinpaper_log = log  # type: ignore[attr-defined]
    return process


def _stop_process(process: subprocess.Popen | None) -> None:
    if process is None:
        return
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)
    log = getattr(process, "_coinpaper_log", None)
    if log is not None:
        log.close()


def _run_offscreen_probe(core_repo: Path) -> dict[str, Any]:
    app = QGuiApplication.instance()
    if app is None:
        app = QGuiApplication([])
    qInstallMessageHandler(_probe_message_handler)
    fixture = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
    engine = None
    adapter = None
    try:
        with tempfile.TemporaryDirectory(prefix="coinpaper-w2-offscreen-") as temporary:
            core_dir = export_core(core_repo, Path(temporary) / "core")
            engine = RenderEngine(
                core_dir,
                scene="Aurora",
                width=INITIAL_LOGICAL[0],
                height=INITIAL_LOGICAL[1],
                scale=INITIAL_SCALE,
                time_ms=FIXED_TIME_MS,
            )
            adapter = OffscreenAdapter(engine)
            engine.set_data(fixture, symbol="BTC", period="24H")
            adapter.show()
            _wait_until(
                lambda: engine.state().get("loaded") == 1
                and engine.state().get("scene") == "Aurora"
                and engine.state().get("shader_ready")
                and engine.state().get("shader_opacity", 0) > 0.99,
                10000,
                "offscreen Aurora scene",
            )
            _pump_events(400)
            surface = engine.surface
            _require(surface is not None, "offscreen surface disappeared")
            renderer = surface.rendererInterface()
            _require(renderer is not None, "offscreen renderer unavailable")
            api = str(renderer.graphicsApi())
            _require("OpenGL" in api, f"offscreen probe requires OpenGL, got {api}")

            def capture(label: str, expected: tuple[int, int]) -> QImage:
                image = adapter.capture()
                _require(
                    (image.width(), image.height()) == expected,
                    f"offscreen {label}: {image.width()}x{image.height()} != "
                    f"{expected[0]}x{expected[1]}",
                )
                stats = _frame_statistics(image)
                _require(
                    stats["colored_pct"] >= 70.0 and stats["colors"] >= 32,
                    f"offscreen {label}: empty frame ({stats})",
                )
                return image

            first = capture("initial", INITIAL_PHYSICAL)
            initial_stats = _frame_statistics(first)
            _pump_events(800)
            second = capture("moving", INITIAL_PHYSICAL)
            moving = _diff_stats(_animation_roi(first), _animation_roi(second))
            _require(moving["changed_pct"] >= 0.5, f"offscreen movement: {moving}")

            engine.pause()
            _wait_until(
                lambda: engine.state().get("paused")
                and not engine.state().get("animate"),
                2000,
                "offscreen pause",
            )
            _pump_events(250)
            paused_a = capture("paused-a", INITIAL_PHYSICAL)
            _pump_events(600)
            paused_b = capture("paused-b", INITIAL_PHYSICAL)
            paused = _diff_stats(
                _animation_roi(paused_a), _animation_roi(paused_b)
            )
            _require(paused["changed_pct"] <= 0.1, f"offscreen pause: {paused}")

            engine.resume()
            _wait_until(
                lambda: not engine.state().get("paused")
                and engine.state().get("animate"),
                2000,
                "offscreen resume",
            )
            _pump_events(800)
            resumed = capture("resumed", INITIAL_PHYSICAL)
            resumed_diff = _diff_stats(
                _animation_roi(paused_b), _animation_roi(resumed)
            )
            _require(
                resumed_diff["changed_pct"] >= 0.25,
                f"offscreen resume: {resumed_diff}",
            )

            engine.resize(
                RESIZED_LOGICAL_AT_SCALE_2[0],
                RESIZED_LOGICAL_AT_SCALE_2[1],
                INITIAL_SCALE,
            )
            _wait_until(
                lambda: engine.state().get("logical_width")
                == RESIZED_LOGICAL_AT_SCALE_2[0]
                and engine.state().get("logical_height")
                == RESIZED_LOGICAL_AT_SCALE_2[1]
                and engine.state().get("surface_width") == RESIZED_PHYSICAL[0]
                and engine.state().get("surface_height") == RESIZED_PHYSICAL[1],
                3000,
                "offscreen resized geometry",
            )
            _pump_events(300)
            resized = capture("resized", RESIZED_PHYSICAL)

            engine.resize(
                RESIZED_LOGICAL_AT_SCALE_1[0],
                RESIZED_LOGICAL_AT_SCALE_1[1],
                1.0,
            )
            _wait_until(
                lambda: engine.state().get("logical_width")
                == RESIZED_LOGICAL_AT_SCALE_1[0]
                and engine.state().get("logical_height")
                == RESIZED_LOGICAL_AT_SCALE_1[1]
                and engine.state().get("surface_width") == RESIZED_PHYSICAL[0]
                and engine.state().get("surface_height") == RESIZED_PHYSICAL[1],
                3000,
                "offscreen rescaled geometry",
            )
            _pump_events(300)
            rescaled = capture("rescaled", RESIZED_PHYSICAL)

            engine.release()
            adapter.close()
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            _pump_events(100)
            _require(not _PROBE_MESSAGES, "offscreen messages: " + str(_PROBE_MESSAGES[:3]))
            return {
                "engine_sha256": _engine_sha256(),
                "nonempty_pct": initial_stats["colored_pct"],
                "movement": moving,
                "pause": paused,
                "resume": resumed_diff,
                "initial": {
                    "logical": list(INITIAL_LOGICAL),
                    "scale": INITIAL_SCALE,
                    "frame": [first.width(), first.height()],
                },
                "resized": {
                    "logical": list(RESIZED_LOGICAL_AT_SCALE_2),
                    "scale": INITIAL_SCALE,
                    "frame": [resized.width(), resized.height()],
                },
                "rescaled": {
                    "logical": list(RESIZED_LOGICAL_AT_SCALE_1),
                    "scale": 1.0,
                    "frame": [rescaled.width(), rescaled.height()],
                },
            }
    finally:
        if engine is not None and not engine.state().get("released"):
            engine.release()
        qInstallMessageHandler(None)


def _compare_with_offscreen(
    core_repo: Path,
    layer: dict[str, Any],
    child_env: dict[str, str],
) -> None:
    clean = child_env.copy()
    for key in (
        "WAYLAND_DISPLAY",
        "WAYLAND_DEBUG",
        "DISPLAY",
        "SWAYSOCK",
        "I3SOCK",
        "QT_QPA_PLATFORM",
        "QT_WAYLAND_SHELL_INTEGRATION",
        "QSG_RHI_BACKEND",
        "LIBGL_ALWAYS_SOFTWARE",
        "HYPRLAND_INSTANCE_SIGNATURE",
    ):
        clean.pop(key, None)
    result = subprocess.run(
        [
            "xvfb-run",
            "-a",
            "-s",
            "-screen 0 1280x720x24",
            "env",
            "QT_QPA_PLATFORM=xcb",
            "QSG_RHI_BACKEND=opengl",
            "LIBGL_ALWAYS_SOFTWARE=1",
            sys.executable,
            "-m",
            "coinpaper_wayland.check_w2",
            "--offscreen-probe",
            "--core-repo",
            str(core_repo),
        ],
        cwd=PROJECT_ROOT,
        env=clean,
        capture_output=True,
        text=True,
        timeout=90,
        check=False,
    )
    if result.returncode != 0:
        raise CheckError(
            "offscreen comparison probe failed: "
            + (result.stderr or result.stdout).strip()[-1500:]
        )
    lines = [line for line in result.stdout.splitlines() if line.strip()]
    if not lines:
        raise CheckError("offscreen comparison probe returned no JSON")
    try:
        offscreen = json.loads(lines[-1])
    except json.JSONDecodeError as error:
        raise CheckError(f"offscreen comparison probe JSON error: {error}") from error
    _require(
        layer["engine_sha256"] == offscreen["engine_sha256"],
        "layer-shell and offscreen checks used different engine.py",
    )
    _require(
        offscreen["movement"]["changed_pct"] >= 0.5
        and offscreen["pause"]["changed_pct"] <= 0.1
        and offscreen["resume"]["changed_pct"] >= 0.25,
        f"offscreen criteria mismatch: {offscreen}",
    )
    for key in ("initial", "resized", "rescaled"):
        _require(
            layer[key]["logical"] == offscreen[key]["logical"],
            f"{key}: logical geometry differs: {layer[key]} vs {offscreen[key]}",
        )
        _require(
            layer[key]["frame"] == offscreen[key]["frame"],
            f"{key}: output frame differs: {layer[key]} vs {offscreen[key]}",
        )
    print(
        "PASS comparison with offscreen adapter (engine.py sha256 "
        f"{offscreen['engine_sha256'][:12]}):\n"
        f"  movement ROI: layer-shell {layer['movement']['changed_pct']:.2f}% vs "
        f"offscreen {offscreen['movement']['changed_pct']:.2f}%\n"
        f"  pause ROI: layer-shell {layer['pause']['changed_pct']:.3f}% vs "
        f"offscreen {offscreen['pause']['changed_pct']:.3f}%\n"
        f"  resume ROI: layer-shell {layer['resume']['changed_pct']:.2f}% vs "
        f"offscreen {offscreen['resume']['changed_pct']:.2f}%\n"
        f"  frames initial/resized/rescaled: "
        f"{layer['initial']['frame']} / {layer['resized']['frame']} / "
        f"{layer['rescaled']['frame']} in both adapters",
        flush=True,
    )


def _parse_wayland_log(log_path: Path) -> dict[str, int]:
    text = log_path.read_text(encoding="utf-8", errors="replace")
    layer_match = re.search(
        r"get_layer_surface\(new id zwlr_layer_surface_v1#(\d+), "
        r"wl_surface#(\d+), wl_output#(\d+), (\d+), \"([^\"]+)\"\)",
        text,
    )
    _require(layer_match is not None, "layer surface request not found in Wayland log")
    layer_id = int(layer_match.group(1))
    surface_id = int(layer_match.group(2))
    layer_number = int(layer_match.group(4))
    scope = layer_match.group(5)
    _require(
        layer_number == 1,
        f"layer surface uses layer {layer_number}, expected 1 (bottom)",
    )
    _require(scope == SCOPE, f"layer scope is {scope!r}, expected {SCOPE!r}")
    _require(
        re.search(rf"zwlr_layer_surface_v1#{layer_id}\.set_anchor\(15\)", text)
        is not None,
        "layer surface is not anchored to all four edges",
    )
    _require(
        re.search(rf"zwlr_layer_surface_v1#{layer_id}\.set_exclusive_zone\(-1\)", text)
        is not None,
        "layer exclusive zone is not -1",
    )
    _require(
        re.search(
            rf"zwlr_layer_surface_v1#{layer_id}\.set_keyboard_interactivity\(0\)",
            text,
        )
        is not None,
        "layer keyboard interactivity is not none",
    )
    input_match = re.search(
        rf"wl_surface#{surface_id}\.set_input_region\(wl_region#(\d+)\)", text
    )
    _require(input_match is not None, "empty input region was not sent")
    region_id = int(input_match.group(1))
    _require(
        re.search(rf"wl_region#{region_id}\.add\(", text) is None,
        "layer input region is not empty",
    )
    _require(
        re.search(rf"zwlr_layer_surface_v1#{layer_id}\.destroy\(\)", text)
        is not None,
        "layer surface destroy request not observed",
    )
    _require(
        re.search(rf"wl_surface#{surface_id}\.destroy\(\)", text) is not None,
        "wl_surface destroy request not observed",
    )
    return {"layer": layer_id, "surface": surface_id}


def _run_child_exit_probe(
    core_dir: Path,
    ready_file: Path,
    stop_file: Path,
) -> None:
    """Map a layer in a child process, let it exit abruptly, then verify cleanup."""
    app = QGuiApplication.instance()
    if app is None:
        raise RuntimeError("QGuiApplication is not running")
    fixture = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
    engine = RenderEngine(
        core_dir,
        scene="Aurora",
        width=320,
        height=180,
        scale=1.0,
        time_ms=FIXED_TIME_MS,
    )
    engine.set_data(fixture, symbol="BTC", period="24H")
    adapter = LayerShellAdapter(engine, scope=f"{SCOPE}-exit")
    adapter.show()
    _wait_until(
        lambda: engine.state().get("loaded") == 1
        and engine.state().get("scene") == "Aurora"
        and engine.state().get("shader_ready")
        and engine.state().get("shader_opacity", 0) > 0.99,
        10000,
        "child exit-probe Aurora scene",
    )
    _pump_events(300)
    ready_file.write_text("ready\n", encoding="utf-8")
    deadline = time.monotonic() + 15.0
    while time.monotonic() < deadline:
        app.processEvents()
        if stop_file.exists():
            break
        time.sleep(0.01)
    # Deliberately skip engine.release(): process exit must remove the layer.
    os._exit(0)


def _check_process_exit_cleanup(
    core_dir: Path,
    root: Path,
    capture_env: dict[str, str],
    output_name: str,
    baseline_color: int,
) -> None:
    ready_file = root / "exit-ready"
    stop_file = root / "exit-stop"
    child_env = capture_env.copy()
    child_env.update(
        {
            "QT_QPA_PLATFORM": "wayland",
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
        "QT_WAYLAND_SHELL_INTEGRATION",
    ):
        child_env.pop(key, None)
    log_path = root / "exit-child.log"
    log = log_path.open("w")
    child = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "coinpaper_wayland.check_w2",
            "--layer-child-probe",
            "--core-dir",
            str(core_dir),
            "--ready-file",
            str(ready_file),
            "--stop-file",
            str(stop_file),
        ],
        cwd=PROJECT_ROOT,
        env=child_env,
        stdout=log,
        stderr=subprocess.STDOUT,
    )
    try:
        deadline = time.monotonic() + 10.0
        while time.monotonic() < deadline:
            _pump_events(20)
            if ready_file.exists():
                break
            if child.poll() is not None:
                log.flush()
                raise CheckError(
                    "child layer process exited before mapping: "
                    + log_path.read_text(errors="replace")[-1500:]
                )
        _require(ready_file.exists(), "child layer process did not map in time")
        _pump_events(300)
        child_frame, child_stats = _capture_checked(
            capture_env, output_name, "child layer", RESIZED_PHYSICAL
        )
        stop_file.write_text("stop\n", encoding="utf-8")
        try:
            child.wait(timeout=5)
        except subprocess.TimeoutExpired:
            child.kill()
            child.wait(timeout=5)
            raise CheckError("child layer process did not exit")
        _pump_events(400)
        after = _capture_grim(capture_env, output_name)
        _require(
            (after.width(), after.height()) == RESIZED_PHYSICAL,
            f"post-exit frame {after.width()}x{after.height()}",
        )
        after_stats = _frame_statistics(after)
        _require(
            after_stats["colors"] <= 2
            and after_stats["colored_pct"] == 0.0
            and after.pixelColor(0, 0).rgb() == baseline_color,
            f"child layer did not disappear after process exit: {after_stats}",
        )
        print(
            f"PASS process exit: abrupt child exit removed the layer "
            f"(visible frame {child_frame.width()}x{child_frame.height()}, "
            f"colored={child_stats['colored_pct']:.1f}%), baseline restored",
            flush=True,
        )
    finally:
        if child.poll() is None:
            child.terminate()
            try:
                child.wait(timeout=5)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait(timeout=5)
        log.close()


def _run_layer_shell_check(core_repo: Path) -> None:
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
    for name in ("sway", "swaymsg", "grim", "foot", "wtype", "g++", "pkg-config", "xvfb-run"):
        _require(shutil.which(name) is not None, f"required tool missing: {name}")
    build_helper()
    _require(not _MESSAGES, "Qt messages emitted before W2 check started")

    qInstallMessageHandler(_message_handler)
    sway = None
    foot = None
    engine = None
    adapter = None
    saved_stderr = None
    sway_log = None
    try:
        with tempfile.TemporaryDirectory(prefix="coinpaper-w2-") as temporary:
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
            config_path.write_text(SWAY_CONFIG_TEXT, encoding="utf-8")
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
            ipc, wayland = _wait_for_sway(runtime, sway, sway_log_path)
            command_env = sway_env.copy()
            command_env.update(
                {"SWAYSOCK": str(ipc), "WAYLAND_DISPLAY": wayland.name}
            )
            # Wait until Sway IPC answers, then verify one headless output.
            deadline = time.monotonic() + 5.0
            outputs = None
            while time.monotonic() < deadline:
                result = _run(
                    ["swaymsg", "-s", str(ipc), "-t", "get_outputs"], command_env
                )
                if result.returncode == 0:
                    outputs = json.loads(result.stdout)
                    break
                time.sleep(0.05)
            _require(outputs is not None and len(outputs) == 1,
                     f"expected one Wayland output, got {outputs!r}")
            output = outputs[0]
            output_name = output["name"]
            _require(
                output["current_mode"]["width"] == INITIAL_PHYSICAL[0]
                and output["current_mode"]["height"] == INITIAL_PHYSICAL[1]
                and output["scale"] == INITIAL_SCALE
                and output["rect"]["width"] == INITIAL_LOGICAL[0]
                and output["rect"]["height"] == INITIAL_LOGICAL[1],
                f"unexpected isolated output: {output}",
            )
            capture_env = sway_env.copy()
            capture_env["WAYLAND_DISPLAY"] = wayland.name
            capture_env.pop("WAYLAND_DEBUG", None)

            # Qt connects to the isolated Wayland display before QGuiApplication.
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
            ways = root / "wayland.log"
            saved_stderr = os.dup(2)
            wl_fd = os.open(ways, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            os.dup2(wl_fd, 2)
            os.close(wl_fd)
            os.environ["WAYLAND_DEBUG"] = "1"

            app = QGuiApplication([])
            _require(app.platformName() == "wayland",
                     f"Qt platform is {app.platformName()}, expected wayland")
            screen = app.primaryScreen()
            _require(screen is not None, "Wayland profile has no primary screen")
            _require(
                screen.name() == output_name
                and screen.size().width() == INITIAL_LOGICAL[0]
                and screen.size().height() == INITIAL_LOGICAL[1]
                and screen.devicePixelRatio() == INITIAL_SCALE,
                f"QScreen mismatch: {screen.name()} "
                f"{screen.size().width()}x{screen.size().height()} "
                f"dpr={screen.devicePixelRatio()}",
            )
            print(
                f"Environment: Qt {qVersion()}, QPA wayland, isolated Sway "
                f"headless/pixman, output {output_name} "
                f"{INITIAL_PHYSICAL[0]}x{INITIAL_PHYSICAL[1]} @{INITIAL_SCALE} "
                f"(logical {INITIAL_LOGICAL[0]}x{INITIAL_LOGICAL[1]}), "
                f"Core {CORE_TAG} {CORE_COMMIT}",
                flush=True,
            )

            baseline = _capture_grim(capture_env, output_name)
            _require(
                (baseline.width(), baseline.height()) == INITIAL_PHYSICAL,
                f"baseline frame {baseline.width()}x{baseline.height()}",
            )
            baseline_color = baseline.pixelColor(0, 0).rgb()

            # Focused regular window must keep focus and input when the layer maps.
            foot_capture = root / "foot-input.txt"
            foot_env = command_env.copy()
            for key in (
                "WAYLAND_DEBUG",
                "QT_QPA_PLATFORM",
                "QT_WAYLAND_SHELL_INTEGRATION",
                "QSG_RHI_BACKEND",
                "LIBGL_ALWAYS_SOFTWARE",
            ):
                foot_env.pop(key, None)
            foot_env["TERM"] = "xterm-256color"
            foot = _start_foot(foot_env, foot_capture, root / "foot.log")
            focus_before = None
            seat_before = None
            deadline = time.monotonic() + 6.0
            while time.monotonic() < deadline:
                _pump_events(20)
                result = _run(["swaymsg", "-s", str(ipc), "-t", "get_tree"], command_env)
                if result.returncode != 0:
                    continue
                tree = json.loads(result.stdout)
                focused = _focused_node(tree)
                if focused and focused.get("type") == "con" and focused.get("app_id") == "foot":
                    focus_before, seat_before = _get_focus(ipc, command_env)
                    break
            _require(
                focus_before is not None and seat_before is not None,
                "foot window did not become focused",
            )
            _pump_events(300)

            core_dir = export_core(core_repo, root / "core")
            engine = RenderEngine(
                core_dir,
                scene="Aurora",
                width=INITIAL_LOGICAL[0] - 160,
                height=INITIAL_LOGICAL[1] - 90,
                scale=1.0,
                time_ms=FIXED_TIME_MS,
            )
            engine.set_data(fixture, symbol="BTC", period="24H")
            adapter = LayerShellAdapter(engine, scope=SCOPE)
            adapter.show()
            state = _wait_until(
                lambda: (
                    engine.state()
                    if engine.state().get("loaded") == 1
                    and engine.state().get("scene") == "Aurora"
                    and engine.state().get("shader_ready")
                    and engine.state().get("shader_opacity", 0) > 0.99
                    else None
                ),
                10000,
                "Layer Shell Aurora scene",
            )
            surface = engine.surface
            _require(surface is not None, "Layer Shell surface disappeared")
            _require(
                not surface.errors(),
                "QML errors: " + "; ".join(error.toString() for error in surface.errors()),
            )
            renderer = surface.rendererInterface()
            _require(renderer is not None, "renderer interface unavailable")
            api_name = str(renderer.graphicsApi())
            _require("OpenGL" in api_name, f"OpenGL backend required, got {api_name}")
            _require(
                state["logical_width"] == INITIAL_LOGICAL[0]
                and state["logical_height"] == INITIAL_LOGICAL[1]
                and state["output_scale"] == 1.0
                and state["surface_width"] == INITIAL_LOGICAL[0]
                and state["surface_height"] == INITIAL_LOGICAL[1],
                f"adapter geometry mismatch: {state}",
            )
            expected_price = float(fixture["bars"][-1][4])
            _require(
                state["symbol"] == "BTC"
                and state["period"] == "24H"
                and abs(float(state["price"]) - expected_price) < 1e-6,
                f"quote mismatch: {state}",
            )
            _check_messages("Layer Shell scene load")
            focus_after, seat_after = _get_focus(ipc, command_env)
            _require(
                focus_after == focus_before and seat_after == seat_before,
                f"layer stole focus: before {(focus_before, seat_before)}, "
                f"after {(focus_after, seat_after)}",
            )
            for args in (
                ["wtype", "-d", "5", "XXcoinpaper-kbd"],
                ["wtype", "-k", "Return"],
            ):
                result = _run(args, foot_env, timeout=5)
                _require(result.returncode == 0,
                         f"{' '.join(args)} failed: {result.stderr.strip()}")
            deadline = time.monotonic() + 3.0
            typed = b""
            while time.monotonic() < deadline:
                _pump_events(20)
                if foot_capture.exists():
                    typed = foot_capture.read_bytes()
                    if b"coinpaper-kbd" in typed:
                        break
            _require(
                b"coinpaper-kbd" in typed,
                f"keyboard input did not reach focused foot: {typed!r}",
            )
            print(
                f"PASS focus/input: focused window {focus_before} kept focus and "
                "received keyboard input while Layer Shell mapped",
                flush=True,
            )
            _stop_process(foot)
            foot = None
            _pump_events(400)

            sway_log.flush()
            sway_log_text = sway_log_path.read_text(encoding="utf-8", errors="replace")
            _require(
                f"new layer surface: namespace {SCOPE} layer 1" in sway_log_text,
                "Sway log has no bottom layer surface for this scope",
            )

            # W1 criteria on the Layer Shell adapter.
            _require(
                state["now"] == FIXED_TIME_MS
                and state["scene_time"] == FIXED_TIME_MS,
                f"fixed time not applied: {state}",
            )
            engine.set_time(FIXED_TIME_MS + 5000)
            _wait_until(
                lambda: engine.state()["now"] == FIXED_TIME_MS + 5000
                and engine.state()["scene_time"] == FIXED_TIME_MS + 5000,
                2000,
                "advanced engine time",
            )
            engine.set_time(FIXED_TIME_MS)
            _wait_until(
                lambda: engine.state()["now"] == FIXED_TIME_MS
                and engine.state()["scene_time"] == FIXED_TIME_MS,
                2000,
                "restored engine time",
            )

            first, stats = _capture_checked(
                capture_env, output_name, "layer initial", INITIAL_PHYSICAL
            )
            print(
                f"PASS scene/frame: Aurora shaders ready, BTC/USD/24H "
                f"${state['price']:.2f}, frame {first.width()}x{first.height()}, "
                f"colored={stats['colored_pct']:.1f}%, colors={stats['colors']}",
                flush=True,
            )
            price_before = engine.state()["price"]
            _pump_events(800)
            second, _ = _capture_checked(
                capture_env, output_name, "layer moving", INITIAL_PHYSICAL
            )
            _require(
                engine.state()["price"] == price_before,
                "price changed during Layer Shell movement check",
            )
            moving = _diff_stats(_animation_roi(first), _animation_roi(second))
            _require(
                moving["changed_pct"] >= 0.5 and moving["max"] > NOISE_FLOOR,
                f"layer animation did not move: {moving}",
            )
            print(
                f"PASS movement: same price ${price_before:.2f}, animation ROI "
                f"changed={moving['changed_pct']:.2f}% mae={moving['mae']:.3f} "
                f"max={moving['max']}",
                flush=True,
            )

            engine.pause()
            _wait_until(
                lambda: engine.state()["paused"] and not engine.state()["animate"],
                2000,
                "layer pause",
            )
            _pump_events(250)
            paused_a, _ = _capture_checked(
                capture_env, output_name, "layer paused-a", INITIAL_PHYSICAL
            )
            _pump_events(600)
            paused_b, _ = _capture_checked(
                capture_env, output_name, "layer paused-b", INITIAL_PHYSICAL
            )
            paused = _diff_stats(_animation_roi(paused_a), _animation_roi(paused_b))
            _require(paused["changed_pct"] <= 0.1, f"layer pause changed: {paused}")
            print(
                f"PASS pause: animation ROI changed={paused['changed_pct']:.3f}% "
                f"mae={paused['mae']:.3f} max={paused['max']}",
                flush=True,
            )

            engine.resume()
            _wait_until(
                lambda: not engine.state()["paused"] and engine.state()["animate"],
                2000,
                "layer resume",
            )
            _pump_events(800)
            resumed, _ = _capture_checked(
                capture_env, output_name, "layer resumed", INITIAL_PHYSICAL
            )
            resumed_diff = _diff_stats(
                _animation_roi(paused_b), _animation_roi(resumed)
            )
            _require(
                resumed_diff["changed_pct"] >= 0.25
                and resumed_diff["max"] > NOISE_FLOOR,
                f"layer animation did not resume: {resumed_diff}",
            )
            print(
                f"PASS resume: animation ROI changed={resumed_diff['changed_pct']:.2f}% "
                f"mae={resumed_diff['mae']:.3f} max={resumed_diff['max']}",
                flush=True,
            )

            # Changing Sway output geometry and scale must not double-scale Qt.
            _swaymsg(
                ipc,
                command_env,
                "output",
                output_name,
                "resolution",
                f"{RESIZED_PHYSICAL[0]}x{RESIZED_PHYSICAL[1]}",
            )
            _wait_until(
                lambda: (
                    engine.state()
                    if screen.size().width() == RESIZED_LOGICAL_AT_SCALE_2[0]
                    and screen.size().height() == RESIZED_LOGICAL_AT_SCALE_2[1]
                    and screen.devicePixelRatio() == INITIAL_SCALE
                    and engine.state()["logical_width"]
                    == RESIZED_LOGICAL_AT_SCALE_2[0]
                    and engine.state()["logical_height"]
                    == RESIZED_LOGICAL_AT_SCALE_2[1]
                    and engine.state()["surface_width"]
                    == RESIZED_LOGICAL_AT_SCALE_2[0]
                    and engine.state()["surface_height"]
                    == RESIZED_LOGICAL_AT_SCALE_2[1]
                    and engine.state()["output_scale"] == 1.0
                    else None
                ),
                5000,
                "Wayland output resolution change",
            )
            _pump_events(400)
            resized, resized_stats = _capture_checked(
                capture_env, output_name, "layer resized", RESIZED_PHYSICAL
            )
            print(
                f"PASS geometry: logical {RESIZED_LOGICAL_AT_SCALE_2[0]}x"
                f"{RESIZED_LOGICAL_AT_SCALE_2[1]} @{INITIAL_SCALE} -> physical "
                f"{resized.width()}x{resized.height()} without engine double scale "
                f"(colored={resized_stats['colored_pct']:.1f}%)",
                flush=True,
            )
            _swaymsg(
                ipc, command_env, "output", output_name, "scale", "1"
            )
            _wait_until(
                lambda: (
                    engine.state()
                    if screen.size().width() == RESIZED_LOGICAL_AT_SCALE_1[0]
                    and screen.size().height() == RESIZED_LOGICAL_AT_SCALE_1[1]
                    and screen.devicePixelRatio() == 1.0
                    and engine.state()["logical_width"]
                    == RESIZED_LOGICAL_AT_SCALE_1[0]
                    and engine.state()["logical_height"]
                    == RESIZED_LOGICAL_AT_SCALE_1[1]
                    and engine.state()["surface_width"]
                    == RESIZED_LOGICAL_AT_SCALE_1[0]
                    and engine.state()["surface_height"]
                    == RESIZED_LOGICAL_AT_SCALE_1[1]
                    and engine.state()["output_scale"] == 1.0
                    else None
                ),
                5000,
                "Wayland output scale change",
            )
            _pump_events(400)
            rescaled, rescaled_stats = _capture_checked(
                capture_env, output_name, "layer scale1", RESIZED_PHYSICAL
            )
            print(
                f"PASS scale: logical {RESIZED_LOGICAL_AT_SCALE_1[0]}x"
                f"{RESIZED_LOGICAL_AT_SCALE_1[1]} @1 -> physical "
                f"{rescaled.width()}x{rescaled.height()} without engine double scale "
                f"(colored={rescaled_stats['colored_pct']:.1f}%)",
                flush=True,
            )
            _check_messages("Layer Shell render checks")

            layer_metrics = {
                "engine_sha256": _engine_sha256(),
                "movement": moving,
                "pause": paused,
                "resume": resumed_diff,
                "initial": {
                    "logical": list(INITIAL_LOGICAL),
                    "frame": [first.width(), first.height()],
                },
                "resized": {
                    "logical": list(RESIZED_LOGICAL_AT_SCALE_2),
                    "frame": [resized.width(), resized.height()],
                },
                "rescaled": {
                    "logical": list(RESIZED_LOGICAL_AT_SCALE_1),
                    "frame": [rescaled.width(), rescaled.height()],
                },
            }

            # Release resources, process deferred deletion and verify the layer is gone.
            engine.release()
            adapter.close()
            adapter = None
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            _pump_events(200)
            _require(
                not shiboken6.isValid(surface),
                "QQuickView C++ object still alive after deferred deletion",
            )
            _require(engine.surface is None, "surface still exposed after release")
            _require(engine.state().get("released") is True, "engine did not release")
            _pump_events(150)
            after = _capture_grim(capture_env, output_name)
            _require(
                (after.width(), after.height()) == RESIZED_PHYSICAL,
                f"post-release frame {after.width()}x{after.height()}",
            )
            after_stats = _frame_statistics(after)
            _require(
                after_stats["colors"] <= 2
                and after_stats["colored_pct"] == 0.0
                and after.pixelColor(0, 0).rgb() == baseline_color,
                f"output did not return to the isolated baseline: {after_stats}",
            )
            protocol = _parse_wayland_log(ways)
            _require(
                hashlib.sha256(config_path.read_bytes()).hexdigest() == config_hash,
                "isolated Sway background settings sentinel changed",
            )
            _require(
                sorted(path.name for path in (config_home / "sway").iterdir())
                == ["config"],
                "isolated Sway configuration directory was modified",
            )
            _check_messages("Layer Shell release")
            print(
                "PASS input/focus/protocol: bottom layer 1, anchors=15, "
                "exclusive=-1, keyboard=none, empty input region",
                flush=True,
            )
            print(
                f"PASS release/cleanup: layer and wl_surface destroyed "
                f"(#{protocol['layer']}/#{protocol['surface']}), QQuickView "
                "destroyed after deferred delete, baseline restored, "
                "background config unchanged",
                flush=True,
            )
            _check_process_exit_cleanup(
                core_dir,
                root,
                capture_env,
                output_name,
                baseline_color,
            )
            _compare_with_offscreen(core_repo, layer_metrics, sway_env)
    finally:
        if adapter is not None:
            adapter.close()
        if engine is not None and not engine.state().get("released"):
            engine.release()
        _stop_process(foot)
        _stop_process(sway)
        if sway_log is not None:
            sway_log.close()
        if saved_stderr is not None:
            os.dup2(saved_stderr, 2)
            os.close(saved_stderr)
        os.environ.pop("WAYLAND_DEBUG", None)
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
        "--offscreen-probe",
        action="store_true",
        help=argparse.SUPPRESS,
    )
    parser.add_argument("--layer-child-probe", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--core-dir", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--ready-file", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--stop-file", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    try:
        if args.offscreen_probe:
            metrics = _run_offscreen_probe(args.core_repo)
            print(json.dumps(metrics, separators=(",", ":")), flush=True)
            return 0
        if args.layer_child_probe:
            _require(
                args.core_dir is not None
                and args.ready_file is not None
                and args.stop_file is not None,
                "layer child probe arguments are incomplete",
            )
            qInstallMessageHandler(_probe_message_handler)
            app = QGuiApplication.instance()
            if app is None:
                app = QGuiApplication([])
            _run_child_exit_probe(
                args.core_dir, args.ready_file, args.stop_file
            )
            return 0
        _run_layer_shell_check(args.core_repo)
    except (CheckError, CoreExportError, RuntimeError, ValueError, OSError) as error:
        print(f"W2 CHECK FAILED: {error}", flush=True)
        return 1
    print("W2 CHECK PASSED", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
