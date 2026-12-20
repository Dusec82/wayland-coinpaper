"""Isolated Sway acceptance check for W4.1 scenes and per-monitor selection."""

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
from PySide6.QtCore import qInstallMessageHandler, qVersion
from PySide6.QtGui import QGuiApplication, QImage, QScreen

from .adapters.layer_shell import LayerShellAdapter, build_helper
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
    _capture_grim,
    _get_outputs,
    _pump_events,
    _run,
    _stop_process,
    _swaymsg,
    _wait_until,
)
from .core import CORE_COMMIT, CORE_TAG, CoreExportError, export_core
from .engine import SCENES
from .session import DisplaySession

PROJECT_ROOT = Path(__file__).resolve().parents[1]
CITY_PATH = PROJECT_ROOT / "fixtures" / "moscow.json"
SCOPE = "coinpaper-w4"
OUTPUT_SIZE = (1280, 720)
BASELINE_COLOR = 0x000000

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


def _screen_by_name(name: str, timeout_ms: float = 5000) -> QScreen:
    app = QGuiApplication.instance()
    if app is None:
        raise RuntimeError("QGuiApplication is not running")

    def find():
        for screen in app.screens():
            if shiboken6.isValid(screen) and screen.name() == name:
                return screen
        return None

    return _wait_until(find, timeout_ms, f"QScreen {name}")


def _wait_new_output(
    ipc: Path, command_env: dict[str, str], known: set[str]
) -> dict[str, Any]:
    def find():
        for output in _get_outputs(ipc, command_env):
            if output["name"] not in known:
                return output
        return None

    return _wait_until(find, 5000, "new Sway output")


def _wait_sync(
    engine,
    screen: QScreen,
    scene: str,
    timeout_ms: float = 10000,
) -> dict[str, Any]:
    def ready():
        if not shiboken6.isValid(screen):
            return None
        state = engine.state()
        if state.get("released") or state.get("scene") != scene:
            return None
        if state.get("loaded") != 1 or state.get("changing"):
            return None
        width = screen.size().width()
        height = screen.size().height()
        if (
            state.get("logical_width") == width
            and state.get("logical_height") == height
            and state.get("surface_width") == width
            and state.get("surface_height") == height
            and state.get("output_scale") == 1.0
        ):
            return state
        return None

    return _wait_until(ready, timeout_ms, f"scene {scene} sync")


def _wait_aurora_shader(engine) -> None:
    _wait_until(
        lambda: engine.state().get("shader_ready")
        and engine.state().get("shader_opacity", 0) > 0.99,
        10000,
        "Aurora shader ready",
    )


def _internal_capture(engine, label: str):
    surface = engine.surface
    _require(
        surface is not None and shiboken6.isValid(surface),
        f"{label}: render surface is unavailable",
    )
    image = surface.grabWindow()
    _require(not image.isNull(), f"{label}: grabWindow returned an empty image")
    stats = _frame_statistics(image)
    _require(
        stats["colored_pct"] >= 70.0 and stats["colors"] >= 32,
        f"{label}: internal frame is visually empty ({stats})",
    )
    return image, stats


def _external_capture(
    capture_env: dict[str, str],
    output: str,
    label: str,
    expected: tuple[int, int] = OUTPUT_SIZE,
):
    image = _capture_grim(capture_env, output)
    _require(
        (image.width(), image.height()) == expected,
        f"{label}: captured {image.width()}x{image.height()}, expected "
        f"{expected[0]}x{expected[1]}",
    )
    stats = _frame_statistics(image)
    _require(
        stats["colored_pct"] >= 70.0 and stats["colors"] >= 32,
        f"{label}: output frame is visually empty ({stats})",
    )
    return image, stats


def _uniform_color(image) -> set[int]:
    colors = set()
    for y in range(0, image.height(), 8):
        for x in range(0, image.width(), 8):
            colors.add(image.pixelColor(x, y).rgb() & 0xFFFFFF)
    return colors


def _old_item_destroyed(old_item, label: str) -> None:
    _require(old_item is not None, f"{label}: previous scene item was not found")
    _pump_events(100)
    _require(
        not shiboken6.isValid(old_item),
        f"{label}: previous scene item was not destroyed after the switch",
    )


def _run_sway_check(core_repo: Path) -> None:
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
    for tool in ("sway", "swaymsg", "grim", "g++", "pkg-config"):
        _require(shutil.which(tool) is not None, f"required tool missing: {tool}")
    build_helper()
    _require(not _MESSAGES, "Qt messages emitted before W4 check started")

    qInstallMessageHandler(_message_handler)
    sway = None
    sway_log = None
    session: DisplaySession | None = None
    try:
        with tempfile.TemporaryDirectory(prefix="coinpaper-w4-") as temporary:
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
                "# Coinpaper W4 background settings sentinel\n",
                encoding="utf-8",
            )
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
            stage_text = (core_dir / "Stage.qml").read_text(encoding="utf-8")
            _require(
                "exchangeBottomMargin" in stage_text
                and (core_dir / "data" / "cities.db").is_file(),
                f"exported Core does not have the {CORE_TAG} runtime layout",
            )
            print(
                f"PASS core: {CORE_TAG} {CORE_COMMIT} verified, "
                f"{len([p for p in core_dir.rglob('*') if p.is_file()])} runtime files",
                flush=True,
            )

            def adapter_factory(engine, screen, name: str):
                return LayerShellAdapter(
                    engine, scope=f"{SCOPE}-{name}", screen=screen
                )

            session = DisplaySession(
                core_dir,
                fixture=fixture,
                city=city,
                adapter_factory=adapter_factory,
                time_ms=FIXED_TIME_MS,
            )
            screen1 = _screen_by_name(output1_name)
            entry1 = session.attach_screen(screen1)
            engine1 = entry1.engine
            adapter1 = entry1.adapter
            surface1 = engine1.surface
            state = _wait_sync(engine1, screen1, "Aurora")
            _wait_aurora_shader(engine1)
            _pump_events(250)
            _require(
                state.get("city") == "Moscow",
                f"city was not applied to the engine: {state.get('city')}",
            )
            print(
                "PASS attach: initial output "
                f"{output1_name} {OUTPUT_SIZE[0]}x{OUTPUT_SIZE[1]}, Aurora",
                flush=True,
            )

            # All five scenes sequentially in one running engine/adapter.
            scene_results: list[str] = []
            for scene in SCENES:
                current = engine1.state().get("scene")
                if current != scene:
                    old_item = engine1.current_scene_item()
                    session.select_scene(output1_name, scene)
                    state = _wait_sync(engine1, screen1, scene)
                    _old_item_destroyed(
                        old_item, f"{current}->{scene} switch"
                    )
                else:
                    state = _wait_sync(engine1, screen1, scene)
                if scene == "Aurora":
                    _wait_aurora_shader(engine1)
                _pump_events(200)
                current_item = engine1.current_scene_item()
                _require(
                    current_item is not None
                    and shiboken6.isValid(current_item),
                    f"{scene}: scene item is not loaded",
                )
                _require(
                    session.engine(output1_name) is engine1
                    and session.entry(output1_name).adapter is adapter1
                    and engine1.surface is surface1
                    and shiboken6.isValid(surface1),
                    f"{scene}: switching recreated the engine or surface",
                )
                _, internal_stats = _internal_capture(
                    engine1, f"scene {scene} internal"
                )
                _, external_stats = _external_capture(
                    capture_env, output1_name, f"scene {scene} output"
                )
                _require(
                    state.get("loaded") == 1 and not state.get("changing"),
                    f"{scene}: scene transition did not settle: {state}",
                )
                scene_results.append(
                    f"{scene} internal={internal_stats['colors']} colors "
                    f"external={external_stats['colors']} colors"
                )
            _check_messages("all scenes")
            print(
                "PASS scenes: all five sequentially without engine/adapter "
                "recreation (" + "; ".join(scene_results) + ")",
                flush=True,
            )

            # Second virtual monitor with an independent scene.
            _swaymsg(ipc, command_env, "create_output")
            output2 = _wait_new_output(ipc, command_env, {output1_name})
            output2_name = output2["name"]
            _swaymsg(
                ipc, command_env, "output", output2_name, "resolution",
                f"{OUTPUT_SIZE[0]}x{OUTPUT_SIZE[1]}",
            )
            _swaymsg(
                ipc, command_env, "output", output2_name, "scale", "1.0"
            )
            _swaymsg(
                ipc, command_env, "output", output2_name, "position", "1280", "0"
            )
            screen2 = _screen_by_name(output2_name)
            entry2 = session.attach_screen(screen2)
            engine2 = entry2.engine
            state2 = _wait_sync(engine2, screen2, "Aurora")
            _wait_aurora_shader(engine2)
            _require(
                engine2 is not engine1
                and engine2.surface is not engine1.surface,
                "second monitor shares the first monitor's engine or surface",
            )

            session.select_scene(output1_name, "Aurora")
            _wait_sync(engine1, screen1, "Aurora")
            _wait_aurora_shader(engine1)
            session.select_scene(output2_name, "Landscape")
            state2 = _wait_sync(engine2, screen2, "Landscape")
            _pump_events(250)
            frame1, stats1 = _internal_capture(engine1, "monitor1 Aurora")
            frame2, stats2 = _internal_capture(engine2, "monitor2 Landscape")
            ext1, ext_stats1 = _external_capture(
                capture_env, output1_name, "monitor1 output"
            )
            ext2, ext_stats2 = _external_capture(
                capture_env, output2_name, "monitor2 output"
            )
            _require(
                engine1.state().get("scene") == "Aurora"
                and state2.get("scene") == "Landscape"
                and state2.get("city") == "Moscow",
                "per-monitor scenes were not applied independently",
            )
            if frame1.size() == frame2.size():
                difference = _diff_stats(
                    frame1.convertToFormat(QImage.Format_RGB32),
                    frame2.convertToFormat(QImage.Format_RGB32),
                )
                _require(
                    difference["changed_pct"] >= 20.0,
                    f"two monitors render the same scene: {difference}",
                )
            print(
                "PASS two monitors: "
                f"{output1_name}=Aurora ({stats1['colors']} colors, output "
                f"{ext_stats1['colors']}), "
                f"{output2_name}=Landscape ({stats2['colors']} colors, output "
                f"{ext_stats2['colors']})",
                flush=True,
            )

            # Independent switching on each monitor.
            surface2 = engine2.surface
            adapter2 = session.entry(output2_name).adapter
            old_item2 = engine2.current_scene_item()
            session.select_scene(output2_name, "Blueprint")
            _wait_sync(engine2, screen2, "Blueprint")
            _old_item_destroyed(old_item2, "second monitor Landscape->Blueprint")
            _require(
                session.engine(output1_name) is engine1
                and engine1.state().get("scene") == "Aurora"
                and engine1.state().get("animate") is True,
                "first monitor changed while second monitor switched",
            )
            _pump_events(200)
            _require(
                session.engine(output2_name) is engine2
                and engine2.surface is surface2
                and session.entry(output2_name).adapter is adapter2,
                "second monitor switching recreated the engine or surface",
            )
            motion_a, _ = _internal_capture(engine1, "monitor1 motion a")
            _pump_events(800)
            motion_b, _ = _internal_capture(engine1, "monitor1 motion b")
            motion = _diff_stats(
                _animation_roi(motion_a), _animation_roi(motion_b)
            )
            _require(
                motion["changed_pct"] >= 0.5 and motion["max"] > NOISE_FLOOR,
                f"first monitor stopped animating after second switch: {motion}",
            )
            _, blueprint_stats = _external_capture(
                capture_env, output2_name, "monitor2 Blueprint output"
            )

            old_item1 = engine1.current_scene_item()
            session.select_scene(output1_name, "Terminal")
            _wait_sync(engine1, screen1, "Terminal")
            _old_item_destroyed(old_item1, "first monitor Aurora->Terminal")
            _require(
                session.engine(output2_name) is engine2
                and engine2.state().get("scene") == "Blueprint",
                "second monitor changed while first monitor switched",
            )
            _, terminal_stats = _external_capture(
                capture_env, output1_name, "monitor1 Terminal output"
            )
            _, blueprint_again = _external_capture(
                capture_env, output2_name, "monitor2 Blueprint again"
            )
            print(
                "PASS independent switching: monitor1 Aurora->Terminal "
                f"({terminal_stats['colors']} colors), monitor2 "
                f"Landscape->Blueprint ({blueprint_stats['colors']} colors), "
                f"first motion {motion['changed_pct']:.2f}%, "
                f"second kept {blueprint_again['colors']} colors",
                flush=True,
            )

            # Disconnect and reconnect the second output with the same name.
            session.select_scene(output2_name, "Landscape")
            _wait_sync(engine2, screen2, "Landscape")
            _pump_events(200)
            old_engine2 = engine2
            old_surface2 = engine2.surface
            _swaymsg(
                ipc, command_env, "output", output2_name, "disable"
            )
            _wait_until(
                lambda: all(
                    screen.name() != output2_name for screen in app.screens()
                ),
                5000,
                "second QScreen removal",
            )
            report = session.detach_screen(output2_name, "disconnect")
            _require(
                report.get("detached") is True
                and report.get("surface_destroyed") is True
                and report.get("engine_released") is True
                and report.get("adapter_closed") is True
                and report.get("signals_cleared") is True,
                f"disconnect did not release all resources: {report}",
            )
            _require(
                session.selection(output2_name) == "Landscape"
                and report.get("scene") == "Landscape"
                and session.engine(output2_name) is None,
                "disconnect lost the selected scene for the output",
            )
            _require(
                session.selection(output1_name) == "Terminal"
                and session.engine(output1_name) is engine1,
                "disconnect affected the remaining output",
            )
            _require(
                not shiboken6.isValid(old_surface2)
                and old_engine2.surface is None,
                "disconnected QQuickView was not destroyed",
            )
            _pump_events(200)
            _, surviving_stats = _external_capture(
                capture_env, output1_name, "monitor1 after disconnect"
            )

            _swaymsg(ipc, command_env, "output", output2_name, "enable")
            _swaymsg(
                ipc, command_env, "output", output2_name, "resolution",
                f"{OUTPUT_SIZE[0]}x{OUTPUT_SIZE[1]}",
            )
            _swaymsg(
                ipc, command_env, "output", output2_name, "scale", "1.0"
            )
            _swaymsg(
                ipc, command_env, "output", output2_name, "position", "1280", "0"
            )
            screen2b = _screen_by_name(output2_name)
            entry2b = session.attach_screen(screen2b)
            engine2b = entry2b.engine
            state2b = _wait_sync(engine2b, screen2b, "Landscape")
            _pump_events(250)
            _, restored_stats = _internal_capture(
                engine2b, "reconnected monitor internal"
            )
            _, restored_external = _external_capture(
                capture_env, output2_name, "reconnected monitor output"
            )
            _require(
                engine2b is not old_engine2
                and state2b.get("scene") == "Landscape"
                and state2b.get("city") == "Moscow"
                and session.selection(output2_name) == "Landscape",
                f"reconnected output did not restore Landscape: {state2b}",
            )
            _require(
                engine1.state().get("scene") == "Terminal"
                and session.engine(output1_name) is engine1,
                "reconnecting the second output affected the first",
            )
            print(
                "PASS reconnect: "
                f"{output2_name} disconnected and detached, selection kept, "
                f"reconnected at {OUTPUT_SIZE[0]}x{OUTPUT_SIZE[1]} restored "
                f"Landscape ({restored_stats['colors']} colors, output "
                f"{restored_external['colors']} colors); monitor1 Terminal "
                f"intact ({surviving_stats['colors']} colors)",
                flush=True,
            )

            # Clean release of both monitors and baseline restoration.
            final_surface1 = engine1.surface
            final_surface2 = engine2b.surface
            reports = session.close()
            _require(
                len(reports) == 2
                and all(
                    item.get("detached") is True
                    and item.get("surface_destroyed") is True
                    and item.get("engine_released") is True
                    and item.get("adapter_closed") is True
                    and item.get("signals_cleared") is True
                    for item in reports
                ),
                f"final release is incomplete: {reports}",
            )
            _pump_events(300)
            _require(
                not shiboken6.isValid(final_surface1)
                and not shiboken6.isValid(final_surface2)
                and engine1.state().get("released") is True
                and engine2b.state().get("released") is True
                and engine1.surface is None
                and engine2b.surface is None
                and not session.active_names(),
                "engines or QQuickViews survived final release",
            )
            for output_name in (output1_name, output2_name):
                frame = _capture_grim(capture_env, output_name)
                _require(
                    (frame.width(), frame.height()) == OUTPUT_SIZE
                    and _uniform_color(frame) == {BASELINE_COLOR},
                    f"{output_name}: baseline was not restored after release",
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
            _check_messages("W4 Sway checks")
            print(
                "PASS release: both adapters and QQuickViews destroyed, "
                "engines released, signals cleared, black baseline restored",
                flush=True,
            )
            session = None
    finally:
        if session is not None:
            try:
                session.close()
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
        _run_sway_check(args.core_repo)
    except (CheckError, CoreExportError, RuntimeError, ValueError, OSError) as error:
        print(f"W4 CHECK FAILED: {error}", flush=True)
        return 1
    print("W4 CHECK PASSED", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
