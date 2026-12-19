"""Reproducible acceptance check for W1 offscreen Aurora prototype."""

from __future__ import annotations

import argparse
import ctypes
import json
import sys
import tempfile
import time
from pathlib import Path

from PySide6.QtCore import QCoreApplication, qInstallMessageHandler, qVersion
from PySide6.QtGui import QGuiApplication, QImage, QOffscreenSurface, QOpenGLContext
from PySide6.QtQuick import QSGRendererInterface

from .adapters.offscreen import OffscreenAdapter
from .core import CORE_COMMIT, CORE_TAG, CoreExportError, export_core
from .engine import RenderEngine

PROJECT_ROOT = Path(__file__).resolve().parents[1]
FIXTURE_PATH = PROJECT_ROOT / "fixtures" / "btc_24h.json"
FIXED_TIME_MS = 1720774800 * 1000  # 2024-07-12T09:00:00Z
INITIAL_WIDTH = 480
INITIAL_HEIGHT = 270
RESIZED_WIDTH = 640
RESIZED_HEIGHT = 360
RESIZED_SCALE = 1.5
NOISE_FLOOR = 4  # Per-channel render noise allowed in comparisons.
ROI_TOP = 0.30  # Excludes clock, symbol, price, change and exchange labels.
ROI_BOTTOM = 0.92

_MESSAGES: list[str] = []


class CheckError(RuntimeError):
    """Raised when a W1 acceptance criterion fails."""


def _message_handler(mode, context, message) -> None:
    line = f"{mode}: {message}"
    _MESSAGES.append(line)
    print(f"QT {line}", flush=True)


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise CheckError(message)


def _wait_until(adapter: OffscreenAdapter, predicate, timeout_ms: float, what: str):
    deadline = time.monotonic() + timeout_ms / 1000.0
    while True:
        QCoreApplication.processEvents()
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


def _frame_statistics(image: QImage) -> dict[str, float | int]:
    converted = image.convertToFormat(QImage.Format_RGB32)
    width, height = converted.width(), converted.height()
    step = 4 if width > 640 else 2
    sampled = 0
    colored = 0
    colors = set()
    for y in range(0, height, step):
        for x in range(0, width, step):
            rgb = converted.pixel(x, y) & 0xFFFFFF
            r = (rgb >> 16) & 255
            g = (rgb >> 8) & 255
            b = rgb & 255
            sampled += 1
            colors.add(rgb)
            if not ((r == 0 and g == 0 and b == 0) or (r == 255 and g == 255 and b == 255)):
                colored += 1
    return {
        "sampled": sampled,
        "colored_pct": 100.0 * colored / max(1, sampled),
        "colors": len(colors),
    }


def _capture_checked(
    adapter: OffscreenAdapter, label: str, expected_size: tuple[int, int] | None = None
) -> tuple[QImage, dict[str, float | int]]:
    image = adapter.capture()
    if expected_size is not None:
        _require(
            (image.width(), image.height()) == expected_size,
            f"{label}: frame is {image.width()}x{image.height()}, expected "
            f"{expected_size[0]}x{expected_size[1]}",
        )
    stats = _frame_statistics(image)
    _require(
        stats["colored_pct"] >= 70.0 and stats["colors"] >= 32,
        f"{label}: frame is visually empty ({stats})",
    )
    return image, stats


def _animation_roi(image: QImage) -> QImage:
    width, height = image.width(), image.height()
    top = int(height * ROI_TOP)
    bottom = int(height * ROI_BOTTOM)
    return image.copy(0, top, width, bottom - top).convertToFormat(QImage.Format_RGB32)


def _diff_stats(first: QImage, second: QImage) -> dict[str, float | int]:
    _require(
        first.size() == second.size(),
        f"comparison frame sizes differ: {first.width()}x{first.height()} vs "
        f"{second.width()}x{second.height()}",
    )
    width, height = first.width(), first.height()
    step = 2 if width <= 640 else 4
    pixels = 0
    changed = 0
    total_abs = 0
    max_delta = 0
    for y in range(0, height, step):
        for x in range(0, width, step):
            a = first.pixel(x, y)
            b = second.pixel(x, y)
            dr = abs(((a >> 16) & 255) - ((b >> 16) & 255))
            dg = abs(((a >> 8) & 255) - ((b >> 8) & 255))
            db = abs((a & 255) - (b & 255))
            delta = max(dr, dg, db)
            pixels += 1
            total_abs += dr + dg + db
            if delta > NOISE_FLOOR:
                changed += 1
            if delta > max_delta:
                max_delta = delta
    return {
        "pixels": pixels,
        "changed_pct": 100.0 * changed / max(1, pixels),
        "mae": total_abs / max(1, pixels * 3),
        "max": max_delta,
    }


def _gl_environment() -> tuple[str, str]:
    context = QOpenGLContext()
    if not context.create():
        return "unknown", "unknown"
    surface = QOffscreenSurface()
    surface.setFormat(context.format())
    surface.create()
    if not surface.isValid() or not context.makeCurrent(surface):
        return "unknown", "unknown"
    try:
        libgl = ctypes.CDLL("libGL.so.1")
        libgl.glGetString.argtypes = [ctypes.c_uint]
        libgl.glGetString.restype = ctypes.c_char_p
        renderer = libgl.glGetString(0x1F01)
        version = libgl.glGetString(0x1F02)
        return (
            version.decode("utf-8", "replace") if version else "unknown",
            renderer.decode("utf-8", "replace") if renderer else "unknown",
        )
    except OSError:
        return "unknown", "unknown"
    finally:
        context.doneCurrent()
        surface.destroy()


def _api_name(api) -> str:
    name = getattr(api, "name", None)
    return str(name) if name else str(api)


def run_check(core_repo: Path) -> None:
    _require(
        FIXTURE_PATH.is_file(),
        f"deterministic fixture missing: {FIXTURE_PATH}",
    )
    fixture = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
    _require(
        fixture.get("symbol") == "BTC" and fixture.get("period") == "24H"
        and fixture.get("exchange") == "Coinbase"
        and len(fixture.get("bars", [])) == 288
        and fixture.get("end") == FIXED_TIME_MS // 1000,
        "fixture is not deterministic BTC/24H Coinbase data",
    )
    _require(
        len(_MESSAGES) == 0,
        "Qt messages emitted before the check started",
    )

    app = QGuiApplication.instance()
    if app is None:
        app = QGuiApplication([])
    qInstallMessageHandler(_message_handler)
    engine = None
    adapter = None
    try:
        with tempfile.TemporaryDirectory(prefix="coinpaper-w1-") as temporary:
            core_dir = export_core(core_repo, Path(temporary) / "core")
            print(
                f"Core {CORE_TAG} {CORE_COMMIT} exported from Git objects "
                f"({fixture['symbol']}/{fixture['period']}, {fixture['exchange']})",
                flush=True,
            )
            engine = RenderEngine(
                core_dir,
                scene="Aurora",
                width=INITIAL_WIDTH,
                height=INITIAL_HEIGHT,
                scale=1.0,
                time_ms=FIXED_TIME_MS,
            )
            adapter = OffscreenAdapter(engine)
            engine.set_data(fixture, symbol="BTC", period="24H")
            adapter.show()

            state = _wait_until(
                adapter,
                lambda: (
                    engine.state()
                    if engine.state().get("loaded") == 1
                    and engine.state().get("scene") == "Aurora"
                    and engine.state().get("shader_ready")
                    and engine.state().get("shader_opacity", 0) > 0.99
                    else None
                ),
                10000,
                "Aurora scene and shader-ready state",
            )
            adapter.wait(400)
            surface = engine.surface
            _require(surface is not None, "render surface disappeared")
            _require(
                not surface.errors(),
                "QML errors: " + "; ".join(error.toString() for error in surface.errors()),
            )
            renderer = surface.rendererInterface()
            _require(renderer is not None, "renderer interface is unavailable")
            api = renderer.graphicsApi()
            api_name = _api_name(api)
            gl_version, gl_renderer = _gl_environment()
            print(
                f"Environment: Qt {qVersion()}, QPA {app.platformName()}, "
                f"graphics API {api_name}, OpenGL {gl_version} ({gl_renderer})",
                flush=True,
            )
            _require(
                "OpenGL" in api_name,
                f"OpenGL backend required for ShaderEffect animation; got {api_name}. "
                "Run tools/check-w1.sh for the isolated Xvfb software OpenGL stand.",
            )

            # 1. Scene loads without QML/shader errors and accepts Core quote.
            expected_price = float(fixture["bars"][-1][4])
            _require(state["symbol"] == "BTC" and state["period"] == "24H",
                     f"unexpected quote: {state['symbol']}/{state['period']}")
            _require(
                abs(float(state["price"]) - expected_price) < 1e-6,
                f"quote price {state['price']} != fixture price {expected_price}",
            )
            _check_messages("scene load")
            print(
                f"PASS scene: Aurora loaded, shaders ready, BTC/USD/24H "
                f"price ${state['price']:.2f}",
                flush=True,
            )

            # 2. Controlled time is supplied by the engine and accepted by Stage.
            _require(
                state["now"] == FIXED_TIME_MS and state["scene_time"] == FIXED_TIME_MS,
                f"fixed time not applied: now={state['now']} scene_time={state['scene_time']}",
            )
            engine.set_time(FIXED_TIME_MS + 5000)
            _wait_until(
                adapter,
                lambda: engine.state()["now"] == FIXED_TIME_MS + 5000
                and engine.state()["scene_time"] == FIXED_TIME_MS + 5000,
                2000,
                "advanced engine time",
            )
            engine.set_time(FIXED_TIME_MS)
            _wait_until(
                adapter,
                lambda: engine.state()["now"] == FIXED_TIME_MS
                and engine.state()["scene_time"] == FIXED_TIME_MS,
                2000,
                "restored fixed engine time",
            )
            print(f"PASS time: controlled now={FIXED_TIME_MS}", flush=True)

            # 3. Non-empty frame and animation movement at the same quote price.
            first, stats = _capture_checked(
                adapter, "initial", (INITIAL_WIDTH, INITIAL_HEIGHT)
            )
            print(
                f"PASS non-empty frame: {stats['colored_pct']:.1f}% colored, "
                f"{stats['colors']} colors",
                flush=True,
            )
            price_before = engine.state()["price"]
            adapter.wait(800)
            second, _ = _capture_checked(
                adapter, "moving", (INITIAL_WIDTH, INITIAL_HEIGHT)
            )
            _require(
                engine.state()["price"] == price_before,
                "price changed during movement check",
            )
            moving = _diff_stats(_animation_roi(first), _animation_roi(second))
            _require(
                moving["changed_pct"] >= 0.5 and moving["max"] > NOISE_FLOOR,
                f"animation did not move at constant price: {moving}",
            )
            print(
                f"PASS movement: same price ${price_before:.2f}, animation ROI "
                f"changed={moving['changed_pct']:.2f}% mae={moving['mae']:.3f} "
                f"max={moving['max']}",
                flush=True,
            )

            # 4. Pause freezes animation within render-noise tolerance.
            engine.pause()
            _wait_until(
                adapter,
                lambda: engine.state()["paused"] and not engine.state()["animate"],
                2000,
                "paused state",
            )
            adapter.wait(250)
            paused_a, _ = _capture_checked(
                adapter, "paused-a", (INITIAL_WIDTH, INITIAL_HEIGHT)
            )
            adapter.wait(600)
            paused_b, _ = _capture_checked(
                adapter, "paused-b", (INITIAL_WIDTH, INITIAL_HEIGHT)
            )
            paused = _diff_stats(_animation_roi(paused_a), _animation_roi(paused_b))
            _require(
                paused["changed_pct"] <= 0.1,
                f"animation changed while paused: {paused}",
            )
            print(
                f"PASS pause: animation ROI changed={paused['changed_pct']:.3f}% "
                f"mae={paused['mae']:.3f} max={paused['max']} "
                f"(noise floor {NOISE_FLOOR})",
                flush=True,
            )

            # 5. Resume continues animation from the paused frame.
            engine.resume()
            _wait_until(
                adapter,
                lambda: not engine.state()["paused"] and engine.state()["animate"],
                2000,
                "resumed state",
            )
            adapter.wait(800)
            resumed, _ = _capture_checked(
                adapter, "resumed", (INITIAL_WIDTH, INITIAL_HEIGHT)
            )
            resumed_diff = _diff_stats(
                _animation_roi(paused_b), _animation_roi(resumed)
            )
            _require(
                resumed_diff["changed_pct"] >= 0.25
                and resumed_diff["max"] > NOISE_FLOOR,
                f"animation did not resume: {resumed_diff}",
            )
            print(
                f"PASS resume: animation ROI changed={resumed_diff['changed_pct']:.2f}% "
                f"mae={resumed_diff['mae']:.3f} max={resumed_diff['max']}",
                flush=True,
            )

            # 6. Geometry and scale changes produce the expected output frame.
            engine.resize(RESIZED_WIDTH, RESIZED_HEIGHT, RESIZED_SCALE)
            expected_size = (
                round(RESIZED_WIDTH * RESIZED_SCALE),
                round(RESIZED_HEIGHT * RESIZED_SCALE),
            )
            state = _wait_until(
                adapter,
                lambda: (
                    engine.state()
                    if engine.state()["logical_width"] == RESIZED_WIDTH
                    and engine.state()["logical_height"] == RESIZED_HEIGHT
                    and engine.state()["output_scale"] == RESIZED_SCALE
                    and engine.state()["surface_width"] == expected_size[0]
                    and engine.state()["surface_height"] == expected_size[1]
                    else None
                ),
                3000,
                "resized logical and physical surface",
            )
            adapter.wait(400)
            resized, resized_stats = _capture_checked(
                adapter, "resized", expected_size
            )
            _require(
                state["scene"] == "Aurora" and state["loaded"] == 1,
                f"scene state after resize is invalid: {state}",
            )
            _require(
                resized.width() == expected_size[0]
                and resized.height() == expected_size[1],
                "resized frame dimensions do not match logical size * scale",
            )
            print(
                f"PASS geometry/scale: logical {RESIZED_WIDTH}x{RESIZED_HEIGHT} @ "
                f"{RESIZED_SCALE} -> frame {resized.width()}x{resized.height()}, "
                f"colored={resized_stats['colored_pct']:.1f}%",
                flush=True,
            )
            _check_messages("render checks")

            # 7. Normal release and shutdown without Qt/QML errors.
            engine.release()
            adapter.close()
            adapter.wait(150)
            _require(engine.state().get("released") is True, "engine did not release")
            _require(engine.surface is None, "surface still exposed after release")
            _check_messages("release")
            print("PASS release: surface closed and scene resources released", flush=True)
    finally:
        if engine is not None and not engine.state().get("released"):
            engine.release()
        if adapter is not None:
            adapter.close()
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
        run_check(args.core_repo)
    except (CheckError, CoreExportError, RuntimeError, ValueError, OSError) as error:
        print(f"W1 CHECK FAILED: {error}", flush=True)
        return 1
    print("W1 CHECK PASSED", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
