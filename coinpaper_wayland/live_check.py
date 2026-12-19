"""Autonomous live W3 kit runner for Hyprland and Niri test sessions."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import shutil
import signal
import subprocess
import sys
import time
import traceback
from collections.abc import Mapping
from datetime import datetime
from pathlib import Path
from typing import Any

import shiboken6
from PySide6.QtCore import QCoreApplication, QEvent, Qt, qInstallMessageHandler, qVersion
from PySide6.QtGui import QGuiApplication, QImage, QScreen

from .adapters.layer_shell import LayerShellAdapter
from .check_w1 import (
    FIXED_TIME_MS,
    NOISE_FLOOR,
    _animation_roi,
    _diff_stats,
    _frame_statistics,
)
from .core import CORE_COMMIT, CORE_TAG
from .engine import RenderEngine

KIT_VERSION = "w3-live-3"
SCENE = "Aurora"
DEFAULT_DURATION = 180.0
FRACTIONAL_TARGETS = (1.25, 1.5, 1.75)
ANALYSIS_WIDTH = 960
COMPOSITORS = ("hyprland", "sway", "niri")
RUNTIME_MARKERS = {
    "hyprland": "HYPRLAND_INSTANCE_SIGNATURE",
    "sway": "SWAYSOCK",
    "niri": "NIRI_SOCKET",
}

_STOP_REQUESTED = False
_RECORDER: "Recorder | None" = None
_QT_MESSAGES: list[str] = []
_CRITICAL_MARKERS = (
    "aurora field",
    "aurora sky",
    "typeerror",
    "referenceerror",
    "syntaxerror",
    "is not defined",
    "unable to assign",
    "shadereffect",
)


class LiveFailure(RuntimeError):
    """Raised when a live-kit check cannot continue."""


class ScreenGone(LiveFailure):
    """Raised when the bound QScreen disappears during a validation."""


def _iso_now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _stop_handler(signum, frame) -> None:
    global _STOP_REQUESTED
    _STOP_REQUESTED = True


def _qt_message_handler(mode, context, message) -> None:
    line = f"{mode}: {message}"
    _QT_MESSAGES.append(line)
    if _RECORDER is not None:
        _RECORDER.log(f"QT {line}")
        _RECORDER.summary["qt_messages"].append(line)
    else:
        print(f"QT {line}", flush=True)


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
            raise LiveFailure(f"timeout waiting for {what}")
        time.sleep(0.005)


def _analysis_image(image: QImage) -> QImage:
    if image.width() > ANALYSIS_WIDTH:
        return image.scaledToWidth(
            ANALYSIS_WIDTH, Qt.TransformationMode.SmoothTransformation
        )
    return image


def _nonempty_stats(image: QImage) -> tuple[dict[str, float | int], bool]:
    stats = _frame_statistics(_analysis_image(image))
    return stats, stats["colored_pct"] >= 70.0 and stats["colors"] >= 32


class Recorder:
    """Persist logs, events, screenshots, JSON summary and a Markdown report."""

    def __init__(
        self,
        results_root: Path,
        target: str,
        duration: float,
        require_full: bool,
        external_screenshots: bool,
    ) -> None:
        results_root = Path(results_root).expanduser().resolve()
        results_root.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime())
        self.run_dir = results_root / f"run-{stamp}-{os.getpid()}"
        self.run_dir.mkdir(parents=True, exist_ok=False)
        self.screenshot_counter = 0
        self.failed = False
        self.finished = False
        self._log_file = (self.run_dir / "run.log").open(
            "a", encoding="utf-8", buffering=1
        )
        self._events_file = (self.run_dir / "events.jsonl").open(
            "a", encoding="utf-8", buffering=1
        )
        self.external_screenshots = bool(external_screenshots)
        self.summary: dict[str, Any] = {
            "kit": {
                "target": target,
                "version": KIT_VERSION,
                "require_full": require_full,
                "external_screenshots": self.external_screenshots,
            },
            "started_at": _iso_now(),
            "finished_at": None,
            "status": "running",
            "result": None,
            "complete": False,
            "interrupted": False,
            "error": None,
            "duration_seconds": duration,
            "core": {"tag": CORE_TAG, "commit": CORE_COMMIT},
            "environment": {},
            "screens": {},
            "checks": [],
            "events": [],
            "notes": [],
            "qt_messages": [],
            "coverage": {
                "fractional_scales_required": list(FRACTIONAL_TARGETS),
                "fractional_scales_observed": [],
                "multi_monitor_observed": False,
                "monitor_add_observed": False,
                "monitor_remove_observed": False,
                "reconnect_observed": False,
                "sleep_wake_observed": False,
                "release_on_disconnect_observed": False,
                "resource_release_checked": False,
            },
            "artifacts": {
                "run_dir": str(self.run_dir),
                "screenshots": [],
            },
        }
        self._write_summary()
        print(f"Результаты проверки: {self.run_dir}", flush=True)

    def log(self, message: str) -> None:
        line = f"[{_iso_now()}] {message}"
        print(line, flush=True)
        self._log_file.write(line + "\n")

    def event(self, kind: str, **data: Any) -> None:
        record = {"time": _iso_now(), "kind": kind, **data}
        self._events_file.write(
            json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n"
        )
        self.summary["events"].append(record)
        self.log(f"EVENT {kind}: {json.dumps(data, ensure_ascii=False)}")
        self._write_summary()

    def note(self, text: str) -> None:
        self.summary["notes"].append({"time": _iso_now(), "text": text})
        self.log(f"NOTE {text}")
        self._write_summary()

    def check(
        self,
        name: str,
        passed: bool,
        detail: str = "",
        data: dict[str, Any] | None = None,
    ) -> bool:
        record: dict[str, Any] = {
            "name": name,
            "passed": bool(passed),
            "time": _iso_now(),
            "detail": detail,
        }
        if data is not None:
            record["data"] = data
        self.summary["checks"].append(record)
        if not passed:
            self.failed = True
        self.log(f"{'PASS' if passed else 'FAIL'} {name}: {detail}")
        self._write_summary()
        return bool(passed)

    def add_screenshot(self, image: QImage, label: str) -> str | None:
        self.screenshot_counter += 1
        safe = "".join(
            char if char.isalnum() or char in ("-", "_") else "_"
            for char in label
        )
        filename = f"{self.screenshot_counter:03d}-{safe}.png"
        path = self.run_dir / "screenshots" / filename
        path.parent.mkdir(parents=True, exist_ok=True)
        if not image.save(str(path), "PNG"):
            self.note(f"не удалось сохранить снимок {filename}")
            return None
        relative = str(path.relative_to(self.run_dir))
        self.summary["artifacts"]["screenshots"].append(
            {"label": label, "path": relative, "size": [image.width(), image.height()]}
        )
        self._write_summary()
        return relative

    def update_screen(self, name: str, data: dict[str, Any]) -> None:
        self.summary["screens"][name] = data
        self._write_summary()

    def _write_summary(self) -> None:
        temporary = self.run_dir / "summary.json.tmp"
        temporary.write_text(
            json.dumps(self.summary, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        os.replace(temporary, self.run_dir / "summary.json")

    def _write_report(self) -> None:
        s = self.summary
        lines = [
            f"# Coinpaper Wayland · живая проверка W3 · {s['kit']['target']}",
            "",
            f"- **Результат:** {s['result']}",
            f"- **Полное покрытие:** {'да' if s['complete'] else 'нет'}",
            f"- **Начало:** {s['started_at']}",
            f"- **Окончание:** {s['finished_at']}",
            f"- **Прервано:** {'да' if s['interrupted'] else 'нет'}",
            f"- **Каталог результатов:** `{self.run_dir}`",
            "",
            "## Окружение",
            "",
            "```json",
            json.dumps(s["environment"], ensure_ascii=False, indent=2),
            "```",
            "",
            "## Покрытие",
            "",
            "```json",
            json.dumps(s["coverage"], ensure_ascii=False, indent=2),
            "```",
            "",
            "## Проверки",
            "",
        ]
        for check in s["checks"]:
            mark = "PASS" if check["passed"] else "FAIL"
            lines.append(
                f"- **{mark}** `{check['name']}` — {check['detail']}"
            )
        lines += ["", "## Экраны", ""]
        for name, screen in s["screens"].items():
            lines.append(
                f"- `{name}`: {json.dumps(screen, ensure_ascii=False)}"
            )
        lines += ["", "## События", ""]
        for event in s["events"]:
            lines.append(
                f"- {event['time']} `{event['kind']}`: "
                f"{json.dumps({k: v for k, v in event.items() if k not in ('time', 'kind')}, ensure_ascii=False)}"
            )
        lines += ["", "## Снимки", ""]
        for shot in s["artifacts"]["screenshots"]:
            lines.append(f"- `{shot['path']}` ({shot['label']}, {shot['size']})")
        if s["notes"]:
            lines += ["", "## Примечания", ""]
            lines += [f"- {note['text']}" for note in s["notes"]]
        if s["error"]:
            lines += ["", "## Ошибка", "", "```", str(s["error"]), "```"]
        lines += [
            "",
            "Снимки и журналы относятся к локальному тестовому сеансу. "
            "Не публиковать при наличии личных данных на экране.",
            "",
        ]
        (self.run_dir / "report.md").write_text(
            "\n".join(lines), encoding="utf-8"
        )

    def finish(
        self,
        error: str | None = None,
        interrupted: bool = False,
    ) -> None:
        if self.finished:
            return
        self.finished = True
        coverage = self.summary["coverage"]
        observed = coverage["fractional_scales_observed"]
        fractional_ok = all(
            any(abs(float(value) - target) <= 0.02 for value in observed)
            for target in FRACTIONAL_TARGETS
        )
        complete = bool(
            fractional_ok
            and coverage["multi_monitor_observed"]
            and coverage["monitor_remove_observed"]
            and coverage["reconnect_observed"]
            and coverage["sleep_wake_observed"]
            and coverage["release_on_disconnect_observed"]
            and coverage["resource_release_checked"]
        )
        self.summary["complete"] = complete
        self.summary["finished_at"] = _iso_now()
        self.summary["interrupted"] = interrupted
        self.summary["error"] = error
        self.summary["status"] = "finished"
        self.summary["result"] = "FAIL" if (self.failed or error) else "PASS"
        self._write_summary()
        self._write_report()
        self._events_file.close()
        self._log_file.close()
        print(
            f"RESULT: {self.summary['result']} | complete: {complete} | "
            f"{self.run_dir}",
            flush=True,
        )


def _read_os_release() -> str:
    try:
        for line in Path("/etc/os-release").read_text(encoding="utf-8").splitlines():
            if line.startswith("PRETTY_NAME="):
                return line.split("=", 1)[1].strip().strip('"')
    except OSError:
        pass
    return "unknown"


def _compositor_environment(
    env: Mapping[str, str] | None = None,
) -> tuple[set[str], set[str]]:
    env = os.environ if env is None else env
    desktop = set()
    for part in env.get("XDG_CURRENT_DESKTOP", "").replace(";", ":").split(":"):
        value = part.strip().lower()
        if not value:
            continue
        for compositor in COMPOSITORS:
            if compositor in value:
                desktop.add(compositor)
    markers = {
        compositor
        for compositor, variable in RUNTIME_MARKERS.items()
        if env.get(variable, "").strip()
    }
    return desktop, markers


def _detect_compositor(env: Mapping[str, str] | None = None) -> str:
    """Detect the active compositor, rejecting ambiguous nested environments."""
    env = os.environ if env is None else env
    raw_desktop = env.get("XDG_CURRENT_DESKTOP", "").strip()
    desktop, markers = _compositor_environment(env)
    if len(desktop) == 1:
        active = next(iter(desktop))
        # An inherited marker from an outer nested session is ignored only when
        # the desktop identifies the active compositor and its marker is present.
        return active if active in markers else "unknown"
    if not raw_desktop and len(markers) == 1:
        return next(iter(markers))
    return "unknown"


def compositor_matches(target: str, detected: str) -> bool:
    """Return True only when the live compositor matches the kit target."""
    return target == detected


def register_screen_added(
    coverage: dict[str, Any],
    removed_names: set[str],
    name: str,
) -> bool:
    """Update hotplug coverage; reconnect requires the same output name."""
    reconnected = name in removed_names
    coverage["monitor_add_observed"] = True
    if reconnected:
        coverage["reconnect_observed"] = True
    removed_names.discard(name)
    return reconnected


def exit_code_for_result(
    result: str,
    complete: bool,
    require_full: bool,
) -> int:
    """Map the finished summary to the kit process exit code."""
    if result != "PASS":
        return 1
    if require_full and not complete:
        return 2
    return 0


def _run_readonly(command: list[str], timeout: float = 4.0):
    if shutil.which(command[0]) is None:
        return None
    try:
        return subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        return error


def _query_compositor(target: str, detected: str) -> dict[str, Any]:
    result: dict[str, Any] = {
        "detected": detected,
        "tools": {},
        "version": None,
        "outputs": {},
        "raw": {},
    }
    use_hypr = target == "hyprland" or detected == "hyprland"
    use_niri = target == "niri" or detected == "niri"
    if use_hypr and shutil.which("hyprctl"):
        result["tools"]["hyprctl"] = shutil.which("hyprctl")
        monitors = _run_readonly(["hyprctl", "-j", "monitors"])
        if isinstance(monitors, subprocess.CompletedProcess):
            result["raw"]["monitors"] = {
                "returncode": monitors.returncode,
                "stdout": monitors.stdout[:20000],
                "stderr": monitors.stderr[:2000],
            }
            if monitors.returncode == 0:
                try:
                    data = json.loads(monitors.stdout)
                    for monitor in data if isinstance(data, list) else []:
                        name = monitor.get("name")
                        if not isinstance(name, str):
                            continue
                        scale = monitor.get("scale")
                        try:
                            numeric_scale = float(scale)
                        except (TypeError, ValueError):
                            numeric_scale = None
                        result["outputs"][name] = {
                            "source": "hyprctl",
                            "scale": numeric_scale,
                            "width": monitor.get("width"),
                            "height": monitor.get("height"),
                            "refreshRate": monitor.get("refreshRate"),
                            "description": monitor.get("description"),
                        }
                except (ValueError, TypeError) as error:
                    result["raw"]["monitors"]["parse_error"] = str(error)
        version = _run_readonly(["hyprctl", "-j", "version"])
        if isinstance(version, subprocess.CompletedProcess):
            result["raw"]["version"] = {
                "returncode": version.returncode,
                "stdout": version.stdout[:8000],
                "stderr": version.stderr[:1000],
            }
            if version.returncode == 0:
                try:
                    data = json.loads(version.stdout)
                    result["version"] = data.get("tag") or data.get("branch") or data
                except ValueError:
                    result["version"] = version.stdout.strip()[:500]
    if use_niri:
        niri_tool = shutil.which("niri")
        if niri_tool:
            result["tools"]["niri"] = niri_tool
            version = _run_readonly(["niri", "--version"])
            if isinstance(version, subprocess.CompletedProcess):
                result["version"] = (version.stdout or version.stderr).strip()[:500]
                result["raw"]["version"] = {
                    "returncode": version.returncode,
                    "stdout": version.stdout[:4000],
                    "stderr": version.stderr[:1000],
                }
            outputs = _run_readonly(["niri", "msg", "--json", "outputs"])
            if isinstance(outputs, subprocess.CompletedProcess):
                result["raw"]["outputs"] = {
                    "returncode": outputs.returncode,
                    "stdout": outputs.stdout[:40000],
                    "stderr": outputs.stderr[:2000],
                }
                if outputs.returncode == 0:
                    try:
                        data = json.loads(outputs.stdout)
                        if isinstance(data, dict):
                            for name, info in data.items():
                                if not isinstance(info, dict):
                                    continue
                                scale = info.get("scale")
                                try:
                                    numeric_scale = float(scale)
                                except (TypeError, ValueError):
                                    numeric_scale = None
                                result["outputs"][str(name)] = {
                                    "source": "niri",
                                    "scale": numeric_scale,
                                    "logical": info.get("logical"),
                                    "current_mode": info.get("current_mode"),
                                }
                    except (ValueError, TypeError) as error:
                        result["raw"]["outputs"]["parse_error"] = str(error)
    return result


def _verify_core_manifest(core_dir: Path) -> tuple[dict[str, Any], list[str]]:
    manifest_path = core_dir / "core-manifest.json"
    if not manifest_path.is_file():
        raise LiveFailure(f"в комплекте нет core/core-manifest.json: {core_dir}")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest.get("tag") != CORE_TAG or manifest.get("commit") != CORE_COMMIT:
        raise LiveFailure(
            f"манифест Core не совпадает: {manifest.get('tag')} "
            f"{manifest.get('commit')}"
        )
    files = manifest.get("files")
    if not isinstance(files, dict) or not files:
        raise LiveFailure("манифест Core не содержит списка файлов")
    for name, expected in files.items():
        path_part = Path(name)
        if path_part.is_absolute() or ".." in path_part.parts:
            raise LiveFailure(f"недопустимый путь в манифесте Core: {name}")
        target = core_dir / name
        if not target.is_file():
            raise LiveFailure(f"в экспорте Core отсутствует файл: {name}")
        digest = hashlib.sha256(target.read_bytes()).hexdigest()
        if digest != expected:
            raise LiveFailure(f"файл Core повреждён: {name}")
    actual = {
        str(path.relative_to(core_dir))
        for path in core_dir.rglob("*")
        if path.is_file() and path.name != "core-manifest.json"
    }
    extra = sorted(actual - set(files))
    if extra:
        raise LiveFailure(f"в экспорте Core есть лишние файлы: {extra[:5]}")
    return manifest, []


def _verify_fixture(fixture_path: Path) -> dict[str, Any]:
    if not fixture_path.is_file():
        raise LiveFailure(f"фикстура не найдена: {fixture_path}")
    fixture = json.loads(fixture_path.read_text(encoding="utf-8"))
    if not (
        fixture.get("symbol") == "BTC"
        and fixture.get("period") == "24H"
        and fixture.get("exchange") == "Coinbase"
        and len(fixture.get("bars", [])) == 288
        and fixture.get("end") == FIXED_TIME_MS // 1000
    ):
        raise LiveFailure("фикстура не соответствует BTC/USD 24H Coinbase")
    return fixture


def _screen_info(screen: QScreen) -> dict[str, Any]:
    geometry = screen.geometry()
    return {
        "name": screen.name(),
        "logical_size": [screen.size().width(), screen.size().height()],
        "geometry": [geometry.x(), geometry.y(), geometry.width(), geometry.height()],
        "qt_dpr": round(float(screen.devicePixelRatio()), 4),
    }


def _output_scale_for(name: str, outputs: dict[str, Any]) -> float | None:
    info = outputs.get(name)
    if isinstance(info, dict):
        scale = info.get("scale")
        if isinstance(scale, (int, float)) and scale > 0:
            return float(scale)
    return None


class ScreenBinding:
    """One engine and one Layer Shell adapter bound to a live QScreen."""

    def __init__(
        self,
        recorder: Recorder,
        core_dir: Path,
        fixture: dict[str, Any],
        screen: QScreen,
        scope: str,
    ) -> None:
        self.recorder = recorder
        self.core_dir = core_dir
        self.fixture = fixture
        self.screen = screen
        self.scope = scope
        self.name = screen.name()
        self.engine: RenderEngine | None = None
        self.adapter: LayerShellAdapter | None = None
        self.last_key: tuple[Any, ...] | None = None
        self.last_scale: float | None = None
        self.released = False

    def create(self) -> None:
        width = float(self.screen.size().width())
        height = float(self.screen.size().height())
        if width <= 0 or height <= 0:
            raise LiveFailure(f"экран {self.name} имеет нулевой размер")
        self.engine = RenderEngine(
            self.core_dir,
            scene=SCENE,
            width=width,
            height=height,
            scale=1.0,
            time_ms=FIXED_TIME_MS,
        )
        self.engine.set_data(self.fixture, symbol="BTC", period="24H")
        self.adapter = LayerShellAdapter(self.engine, scope=self.scope, screen=self.screen)
        self.adapter.show()
        state = _wait_until(
            lambda: (
                self.engine.state()
                if self.engine is not None
                and self.engine.state().get("loaded") == 1
                and self.engine.state().get("scene") == SCENE
                and self.engine.state().get("shader_ready")
                and self.engine.state().get("shader_opacity", 0) > 0.99
                else None
            ),
            15000,
            f"загрузка слоя Aurora на {self.name}",
        )
        if self.engine.surface is not None and self.engine.surface.errors():
            raise LiveFailure(
                "ошибки QML: "
                + "; ".join(error.toString() for error in self.engine.surface.errors())
            )
        self.last_key = self._key(state)

    def _key(self, state: dict[str, Any] | None = None) -> tuple[Any, ...]:
        state = state or self.engine.state() if self.engine is not None else {}
        return (
            self.screen.size().width(),
            self.screen.size().height(),
            round(float(self.screen.devicePixelRatio()), 4),
            int(state.get("surface_width", 0)),
            int(state.get("surface_height", 0)),
        )

    def sync_wait(self, timeout_ms: float = 6000) -> dict[str, Any]:
        if self.engine is None or self.adapter is None or self.released:
            raise LiveFailure(f"экран {self.name} не активен")

        def ready():
            if self.adapter is not None and self.adapter.dismissed:
                return None
            state = self.engine.state()
            width = self.screen.size().width()
            height = self.screen.size().height()
            if (
                state.get("logical_width") == width
                and state.get("logical_height") == height
                and state.get("surface_width") == width
                and state.get("surface_height") == height
                and state.get("output_scale") == 1.0
            ):
                return state
            return None

        return _wait_until(ready, timeout_ms, f"синхронизация геометрии {self.name}")

    def release(self, reason: str) -> tuple[bool, str, dict[str, Any]]:
        self.released = True
        surface = self.engine.surface if self.engine is not None else None
        adapter = self.adapter
        engine = self.engine
        data: dict[str, Any] = {"screen": self.name, "reason": reason}
        if adapter is not None:
            adapter.close()
        if engine is not None and not engine.state().get("released"):
            engine.release()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        _pump_events(200)
        surface_destroyed = surface is not None and not shiboken6.isValid(surface)
        engine_released = engine is not None and (
            engine.state().get("released") is True and engine.surface is None
        )
        connections_cleared = (
            adapter is None
            or (
                adapter.closed
                and adapter.screen is None
                and adapter._screen_connection is None
                and not adapter._surface_connections
            )
        )
        data.update(
            {
                "surface_destroyed": surface_destroyed,
                "engine_released": engine_released,
                "connections_cleared": connections_cleared,
            }
        )
        ok = surface_destroyed and engine_released and connections_cleared
        detail = (
            f"QQuickView destroyed={surface_destroyed}, "
            f"engine released={engine_released}, "
            f"signals cleared={connections_cleared}"
        )
        self.engine = None
        self.adapter = None
        return ok, detail, data


def _external_capture(screen_name: str) -> tuple[QImage | None, str | None]:
    grim = shutil.which("grim")
    if grim is None:
        return None, "grim не установлен"
    try:
        result = subprocess.run(
            [grim, "-o", screen_name, "-"],
            capture_output=True,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        return None, str(error)
    if result.returncode != 0:
        message = result.stderr.decode("utf-8", "replace").strip()
        return None, f"grim rc={result.returncode}: {message[:300]}"
    image = QImage.fromData(result.stdout, "PNG")
    if image.isNull():
        return None, "grim вернул некорректный PNG"
    return image, None


def _internal_capture(binding: ScreenBinding) -> tuple[QImage | None, str | None]:
    if binding.engine is None or binding.engine.surface is None:
        return None, "поверхность движка недоступна"
    if not shiboken6.isValid(binding.engine.surface):
        return None, "поверхность движка уже удалена"
    try:
        image = binding.engine.surface.grabWindow()
    except (RuntimeError, ValueError) as error:
        return None, str(error)
    if image.isNull():
        return None, "grabWindow вернул пустой кадр"
    return image, None


def _capture_for_check(
    binding: ScreenBinding,
) -> tuple[QImage | None, str, str | None, dict[str, Any]]:
    external = None
    if binding.recorder.external_screenshots:
        external, external_error = _external_capture(binding.name)
    else:
        external_error = "внешние снимки отключены (--external-screenshots)"
    if external is not None:
        return external, "grim", None, {
            "external_error": None,
            "external_enabled": True,
            "dimensions": [external.width(), external.height()],
        }
    internal, internal_error = _internal_capture(binding)
    if internal is not None:
        return internal, "qt-grab", internal_error, {
            "external_error": external_error,
            "external_enabled": binding.recorder.external_screenshots,
            "dimensions": [internal.width(), internal.height()],
        }
    return None, "none", (
        f"grim: {external_error}; qt-grab: {internal_error}"
    ), {
        "external_error": external_error,
        "internal_error": internal_error,
        "external_enabled": binding.recorder.external_screenshots,
    }


def _motion_diff(binding: ScreenBinding) -> tuple[dict[str, Any], bool, str]:
    _require_binding_alive(binding)

    def capture():
        _require_binding_alive(binding)
        image, internal_error = _internal_capture(binding)
        if image is not None:
            return image, "qt-grab", None
        if not binding.recorder.external_screenshots:
            return None, "none", (
                f"qt-grab: {internal_error}; "
                "внешние снимки отключены (--external-screenshots)"
            )
        image, external_error = _external_capture(binding.name)
        if image is not None:
            return image, "grim", None
        return None, "none", (
            f"qt-grab: {internal_error}; grim: {external_error}"
        )

    first, source, error = capture()
    if first is None:
        return {"error": error}, False, "none"
    _pump_events(800)
    _require_binding_alive(binding)
    second, source2, error2 = capture()
    if second is None or source2 != source:
        return {"error": error2 or "capture source changed"}, False, source
    if first.size() != second.size():
        return {"error": "frame size changed"}, False, source
    diff = _diff_stats(
        _animation_roi(_analysis_image(first)),
        _animation_roi(_analysis_image(second)),
    )
    ok = diff["changed_pct"] >= 0.5 and diff["max"] > NOISE_FLOOR
    return {"source": source, **diff}, ok, source


def _require_binding_alive(binding: ScreenBinding) -> None:
    if binding.released or binding.engine is None or binding.adapter is None:
        raise ScreenGone(f"экран {binding.name} освобождён")
    if not shiboken6.isValid(binding.screen):
        raise ScreenGone(f"QScreen {binding.name} удалён")
    if binding.adapter.dismissed:
        raise ScreenGone(f"слой {binding.name} отклонён композитором")
    if binding.engine.surface is None or not shiboken6.isValid(binding.engine.surface):
        raise ScreenGone(f"поверхность {binding.name} удалена")


def _validate_binding(
    recorder: Recorder,
    binding: ScreenBinding,
    label: str,
    *,
    motion: bool,
    compositor_outputs: dict[str, Any],
) -> bool:
    prefix = f"{binding.name}:{label}"
    all_ok = True
    _require_binding_alive(binding)
    try:
        state = binding.sync_wait()
    except LiveFailure as error:
        if not shiboken6.isValid(binding.screen) or (
            binding.adapter is not None and binding.adapter.dismissed
        ):
            raise ScreenGone(str(error)) from error
        recorder.check(f"{prefix}:geometry", False, str(error), _screen_info(binding.screen))
        return False
    _require_binding_alive(binding)
    _pump_events(400)
    _require_binding_alive(binding)
    state = binding.sync_wait()
    width = binding.screen.size().width()
    height = binding.screen.size().height()
    state_ok = (
        state.get("loaded") == 1
        and state.get("scene") == SCENE
        and state.get("shader_ready")
        and state.get("shader_opacity", 0) > 0.99
        and state.get("logical_width") == width
        and state.get("logical_height") == height
        and state.get("surface_width") == width
        and state.get("surface_height") == height
        and state.get("output_scale") == 1.0
    )
    all_ok &= recorder.check(
        f"{prefix}:state",
        state_ok,
        f"screen={width}x{height}, qt_dpr={binding.screen.devicePixelRatio():.2f}, "
        f"engine logical={state.get('logical_width')}x{state.get('logical_height')}, "
        f"surface={state.get('surface_width')}x{state.get('surface_height')}, "
        f"output_scale={state.get('output_scale')}",
        {
            "screen": _screen_info(binding.screen),
            "engine_state": {
                key: state.get(key)
                for key in (
                    "loaded",
                    "scene",
                    "shader_ready",
                    "shader_opacity",
                    "logical_width",
                    "logical_height",
                    "surface_width",
                    "surface_height",
                    "output_scale",
                )
            },
        },
    )
    image = None
    source = "none"
    capture_error = None
    capture_data: dict[str, Any] = {}
    stats: dict[str, Any] = {}
    image_ok = False
    for attempt in range(3):
        _require_binding_alive(binding)
        image, source, capture_error, capture_data = _capture_for_check(binding)
        if image is not None:
            stats, image_ok = _nonempty_stats(image)
            if image_ok:
                break
        if attempt < 2:
            _pump_events(450)
            _require_binding_alive(binding)
    if image is None:
        all_ok &= recorder.check(
            f"{prefix}:frame", False, f"кадр не получен: {capture_error}", capture_data
        )
    else:
        screenshot = recorder.add_screenshot(
            image,
            f"{binding.name}-{label}-{source}",
        )
        capture_data["screenshot"] = screenshot
        all_ok &= recorder.check(
            f"{prefix}:frame",
            image_ok,
            f"source={source}, size={image.width()}x{image.height()}, "
            f"colored={stats['colored_pct']:.1f}%, colors={stats['colors']}",
            {**capture_data, "stats": stats, "source": source},
        )
    motion_ok = None
    motion_data: dict[str, Any] = {}
    if motion:
        motion_source = "none"
        for attempt in range(2):
            _require_binding_alive(binding)
            motion_data, motion_ok, motion_source = _motion_diff(binding)
            if motion_ok:
                break
            if attempt == 0:
                _pump_events(450)
                _require_binding_alive(binding)
                try:
                    binding.sync_wait()
                except LiveFailure:
                    _require_binding_alive(binding)
        _require_binding_alive(binding)
        all_ok &= recorder.check(
            f"{prefix}:motion",
            motion_ok,
            f"source={motion_source}, " + json.dumps(motion_data, ensure_ascii=False),
            motion_data,
        )
    # Estimate actual output scale from external screenshot / compositor info.
    _require_binding_alive(binding)
    candidates: dict[str, float | None] = {
        "qt_dpr": round(float(binding.screen.devicePixelRatio()), 4),
        "compositor": _output_scale_for(binding.name, compositor_outputs),
        "screenshot": None,
    }
    if source == "grim" and image is not None and width > 0 and height > 0:
        sx = image.width() / width
        sy = image.height() / height
        if abs(sx - sy) <= 0.03:
            candidates["screenshot"] = round((sx + sy) / 2.0, 3)
    for candidate in (
        candidates["compositor"],
        candidates["screenshot"],
    ):
        if candidate is not None:
            rounded = round(float(candidate), 2)
            observed = recorder.summary["coverage"]["fractional_scales_observed"]
            if rounded in FRACTIONAL_TARGETS and rounded not in observed:
                observed.append(rounded)
                observed.sort()
    recorder.update_screen(
        binding.name,
        {
            **_screen_info(binding.screen),
            "scene": SCENE,
            "capture_source": source,
            "capture_dimensions": capture_data.get("dimensions"),
            "observed_scale_candidates": candidates,
            "last_check": _iso_now(),
            "last_label": label,
            "last_stats": stats,
            "last_motion": motion_data,
            "last_motion_passed": motion_ok,
            "last_state": state_ok,
        },
    )
    recorder.event(
        "screen_validated",
        screen=binding.name,
        label=label,
        logical=[width, height],
        qt_dpr=round(float(binding.screen.devicePixelRatio()), 4),
        observed_scales=candidates,
        capture_source=source,
        image_ok=image_ok,
        motion_ok=motion_ok,
    )
    return all_ok


def _check_qt_messages(recorder: Recorder, stage: str) -> bool:
    critical = []
    for line in _QT_MESSAGES:
        low = line.lower()
        if any(marker in low for marker in _CRITICAL_MARKERS):
            critical.append(line)
        if ": qcritical" in low or ": qfatal" in low or "qtfatalmsg" in low:
            critical.append(line)
    if critical:
        return recorder.check(
            f"qt_messages:{stage}",
            False,
            " | ".join(critical[:3]),
            {"messages": critical[:20]},
        )
    return True


def _collect_environment(
    target: str,
    detected: str,
    compositor: dict[str, Any],
    core_manifest: dict[str, Any],
    libraries: dict[str, str | None],
) -> dict[str, Any]:
    return {
        "target": target,
        "detected_compositor": detected,
        "qt": qVersion(),
        "python": sys.version.split()[0],
        "platform": sys.platform,
        "kernel": platform.release(),
        "os_release": _read_os_release(),
        "xdg_session_type": os.environ.get("XDG_SESSION_TYPE"),
        "xdg_current_desktop": os.environ.get("XDG_CURRENT_DESKTOP"),
        "wayland_display": os.environ.get("WAYLAND_DISPLAY"),
        "qt_qpa_platform": os.environ.get("QT_QPA_PLATFORM"),
        "qsgrhi_backend": os.environ.get("QSG_RHI_BACKEND"),
        "tools": libraries,
        "compositor": compositor,
        "core": {
            "tag": core_manifest.get("tag"),
            "commit": core_manifest.get("commit"),
            "files": len(core_manifest.get("files", {})),
        },
    }


def _run_live(args: argparse.Namespace) -> int:
    global _RECORDER
    results_root = args.results_dir
    if results_root is None:
        results_root = Path(__file__).resolve().parents[1] / "results"
    recorder = Recorder(
        results_root,
        args.target,
        args.duration,
        args.require_full,
        args.external_screenshots,
    )
    _RECORDER = recorder

    signal.signal(signal.SIGINT, _stop_handler)
    signal.signal(signal.SIGTERM, _stop_handler)
    core_dir = Path(args.core_dir).expanduser().resolve()
    fixture_path = Path(args.fixture).expanduser().resolve()
    fixture: dict[str, Any] | None = None
    compositor: dict[str, Any] = {}
    bindings: dict[str, ScreenBinding] = {}
    detected = _detect_compositor()
    app = None

    try:
        if not os.environ.get("WAYLAND_DISPLAY"):
            raise LiveFailure("WAYLAND_DISPLAY не задан; запустите комплект в тестовом Wayland-сеансе")
        core_manifest, _ = _verify_core_manifest(core_dir)
        fixture = _verify_fixture(fixture_path)
        recorder.check(
            "kit:core",
            True,
            f"Core {CORE_TAG} {CORE_COMMIT}, "
            f"{len(core_manifest['files'])} файлов проверено по манифесту",
        )
        recorder.check("kit:fixture", True, f"{fixture['symbol']}/{fixture['period']} {fixture['exchange']}")
        tools = {
            "grim": shutil.which("grim"),
            "g++": shutil.which("g++"),
            "pkg-config": shutil.which("pkg-config"),
            "hyprctl": shutil.which("hyprctl"),
            "niri": shutil.which("niri"),
        }
        compositor = _query_compositor(args.target, detected)
        recorder.summary["environment"] = _collect_environment(
            args.target,
            detected,
            compositor,
            core_manifest,
            tools,
        )
        if not compositor_matches(args.target, detected):
            desktop_tokens, runtime_markers = _compositor_environment()
            detail = f"комплект предназначен для {args.target}, обнаружен {detected}"
            if detected == "unknown":
                detail += " (противоречивые или недостаточные данные окружения)"
            recorder.check(
                "compositor:target",
                False,
                detail,
                {
                    "target": args.target,
                    "detected": detected,
                    "desktop_tokens": sorted(desktop_tokens),
                    "runtime_markers": sorted(runtime_markers),
                },
            )
            raise LiveFailure(
                f"запуск в другом или неопределённом композиторе запрещён: "
                f"ожидался {args.target}, обнаружен {detected}"
            )
        recorder.check(
            "compositor:target",
            True,
            f"подтверждён композитор {detected}",
            {"target": args.target, "detected": detected},
        )
        recorder.log(
            "Проверка выполняется в текущем тестовом сеансе. "
            "Комплект не меняет настройки композитора и системы."
        )
        recorder.log(
            "Сценарий: 1) убедитесь, что Aurora видна на всех мониторах; "
            "2) меняйте масштаб вывода 125%, 150%, 175% с паузами 3-4 с; "
            "3) подключайте/отключайте второй монитор; "
            "4) переведите систему в сон и верните; "
            "5) завершите по таймеру или Ctrl+C."
        )

        qInstallMessageHandler(_qt_message_handler)
        app = QGuiApplication([])
        if app.platformName() != "wayland":
            raise LiveFailure(
                f"платформа Qt {app.platformName()!r}, требуется Wayland"
            )
        recorder.check(
            "kit:qt",
            True,
            f"Qt {qVersion()}, QPA wayland, QSG_RHI_BACKEND="
            f"{os.environ.get('QSG_RHI_BACKEND', 'default')}",
        )
        _check_qt_messages(recorder, "startup")

        stop_screens = _initial_screens(app)
        recorder.check(
            "kit:screens",
            bool(stop_screens),
            f"найдено экранов: {len(stop_screens)}",
            {"screens": [_screen_info(screen) for screen in stop_screens]},
        )
        max_simultaneous = 0
        seen_names: set[str] = set()
        removed_names: set[str] = set()
        pending_wake_check = False
        last_compositor_query = 0.0
        last_wall = time.time()
        last_mono = time.monotonic()
        started_mono = time.monotonic()
        deadline = (
            started_mono + args.duration if args.duration and args.duration > 0 else None
        )
        scope_prefix = f"coinpaper-w3-live-{args.target}"

        def create_binding(screen: QScreen, label: str, motion: bool) -> None:
            if not shiboken6.isValid(screen):
                recorder.event(
                    "validation_aborted",
                    screen="unknown",
                    label=label,
                    reason="QScreen удалён до создания адаптера",
                )
                recorder.note(
                    f"создание адаптера {label} пропущено: QScreen уже удалён"
                )
                return
            name = screen.name()
            binding: ScreenBinding | None = None
            try:
                binding = ScreenBinding(
                    recorder, core_dir, fixture, screen, f"{scope_prefix}-{name}"
                )
                binding.create()
                bindings[name] = binding
                recorder.check(
                    f"{name}:{label}:create",
                    True,
                    f"слой Aurora создан, logical={screen.size().width()}x"
                    f"{screen.size().height()}, qt_dpr={screen.devicePixelRatio():.2f}",
                )
                surface = binding.engine.surface if binding.engine is not None else None
                renderer = surface.rendererInterface() if surface is not None else None
                api = str(renderer.graphicsApi()) if renderer is not None else "unknown"
                recorder.summary["environment"]["graphics_api"] = api
                recorder.check(
                    f"{name}:{label}:backend",
                    "OpenGL" in api,
                    f"Qt Quick graphics API: {api}",
                )
                try:
                    _validate_binding(
                        recorder,
                        binding,
                        label,
                        motion=motion,
                        compositor_outputs=compositor.get("outputs", {}),
                    )
                except ScreenGone as error:
                    recorder.event(
                        "validation_aborted",
                        screen=name,
                        label=label,
                        reason=str(error),
                    )
                    recorder.note(
                        f"проверка {name}:{label} прервана исчезновением экрана: {error}"
                    )
            except ScreenGone as error:
                recorder.event(
                    "validation_aborted",
                    screen=name,
                    label=label,
                    reason=str(error),
                )
                recorder.note(
                    f"создание {name}:{label} прервано исчезновением экрана: {error}"
                )
                if binding is not None:
                    try:
                        binding.release("screen_gone")
                    except Exception:
                        pass
            except (LiveFailure, RuntimeError, ValueError) as error:
                recorder.check(f"{name}:{label}:create", False, str(error))
                if binding is not None:
                    try:
                        binding.release("create_failed")
                    except Exception:
                        pass

        for screen in stop_screens:
            seen_names.add(screen.name())
            create_binding(screen, "initial", motion=True)
        max_simultaneous = max(max_simultaneous, len(bindings))
        if len(bindings) >= 2:
            recorder.summary["coverage"]["multi_monitor_observed"] = True
        recorder._write_summary()

        while not _STOP_REQUESTED:
            now_mono = time.monotonic()
            now_wall = time.time()
            if deadline is not None and now_mono >= deadline:
                recorder.event("duration_finished", duration=args.duration)
                break

            wall_gap = now_wall - last_wall
            mono_gap = now_mono - last_mono
            if wall_gap - mono_gap > 2.0 and wall_gap > 5.0:
                recorder.event(
                    "sleep_wake_detected",
                    wall_seconds=round(wall_gap, 2),
                    monotonic_seconds=round(mono_gap, 2),
                )
                pending_wake_check = True
                _pump_events(800)
                last_compositor_query = 0.0
            last_wall = now_wall
            last_mono = now_mono

            if now_mono - last_compositor_query >= 1.0:
                last_compositor_query = now_mono
                fresh = _query_compositor(args.target, detected)
                previous_outputs = compositor.get("outputs", {})
                if fresh.get("outputs") != previous_outputs:
                    changed = {
                        name: info
                        for name, info in fresh.get("outputs", {}).items()
                        if previous_outputs.get(name) != info
                    }
                    if changed:
                        recorder.event("compositor_outputs_changed", outputs=changed)
                    compositor = fresh
                    recorder.summary["environment"]["compositor"] = compositor

            app.processEvents()
            current_screens: dict[str, QScreen] = {}
            for screen in app.screens():
                if shiboken6.isValid(screen):
                    current_screens[screen.name()] = screen
            if len(current_screens) >= 2:
                recorder.summary["coverage"]["multi_monitor_observed"] = True
            max_simultaneous = max(max_simultaneous, len(current_screens))
            recorder.summary["environment"]["max_screens"] = max_simultaneous

            for name in list(bindings):
                if name not in current_screens:
                    binding = bindings.pop(name)
                    recorder.event(
                        "screen_removed",
                        screen=name,
                        remaining=sorted(current_screens),
                    )
                    ok, detail, data = binding.release("remove")
                    recorder.check(f"{name}:remove:release", ok, detail, data)
                    removed_names.add(name)
                    recorder.summary["coverage"]["monitor_remove_observed"] = True
                    if ok:
                        recorder.summary["coverage"][
                            "release_on_disconnect_observed"
                        ] = True
                    recorder._write_summary()

            for name, screen in current_screens.items():
                if name not in bindings:
                    if not shiboken6.isValid(screen):
                        continue
                    reconnect_event = register_screen_added(
                        recorder.summary["coverage"],
                        removed_names,
                        name,
                    )
                    recorder.event(
                        "screen_added",
                        screen=name,
                        reconnected=reconnect_event,
                        geometry=_screen_info(screen),
                    )
                    seen_names.add(name)
                    create_binding(screen, "connected", motion=True)
                    if name in bindings:
                        recorder._write_summary()

            for name, binding in list(bindings.items()):
                screen = current_screens.get(name)
                if screen is None or not shiboken6.isValid(screen):
                    continue
                if screen is not binding.screen:
                    recorder.event("screen_object_changed", screen=name)
                    ok, detail, data = binding.release("screen_object_changed")
                    recorder.check(f"{name}:recreate:release", ok, detail, data)
                    bindings.pop(name, None)
                    create_binding(screen, "recreated", motion=True)
                    continue
                if binding.adapter is not None and binding.adapter.dismissed:
                    recorder.event("layer_dismissed", screen=name)
                    ok, detail, data = binding.release("dismissed")
                    recorder.check(f"{name}:dismissed:release", ok, detail, data)
                    bindings.pop(name, None)
                    create_binding(screen, "recreated_after_dismiss", motion=True)
                    continue
                scale = _output_scale_for(name, compositor.get("outputs", {}))
                key = binding._key()
                if key != binding.last_key or scale != binding.last_scale:
                    old_key = binding.last_key
                    old_scale = binding.last_scale
                    binding.last_key = key
                    binding.last_scale = scale
                    recorder.event(
                        "screen_changed",
                        screen=name,
                        old={
                            "geometry_key": old_key,
                            "output_scale": old_scale,
                        },
                        new={
                            "geometry_key": key,
                            "output_scale": scale,
                            "screen": _screen_info(screen),
                        },
                    )
                    try:
                        _validate_binding(
                            recorder,
                            binding,
                            "changed",
                            motion=True,
                            compositor_outputs=compositor.get("outputs", {}),
                        )
                    except ScreenGone as error:
                        recorder.event(
                            "validation_aborted",
                            screen=name,
                            label="changed",
                            reason=str(error),
                        )
                        recorder.note(
                            f"проверка {name}:changed прервана: {error}"
                        )

            if pending_wake_check and bindings:
                recorder.log("Проверка после возврата из сна")
                wake_ok = True
                wake_checked = 0
                for binding in list(bindings.values()):
                    try:
                        wake_ok &= _validate_binding(
                            recorder,
                            binding,
                            "after_wake",
                            motion=True,
                            compositor_outputs=compositor.get("outputs", {}),
                        )
                        wake_checked += 1
                    except ScreenGone as error:
                        recorder.event(
                            "validation_aborted",
                            screen=binding.name,
                            label="after_wake",
                            reason=str(error),
                        )
                        recorder.note(
                            f"проверка после сна {binding.name} прервана: {error}"
                        )
                if wake_checked:
                    recorder.check(
                        "sleep_wake:resume",
                        wake_ok,
                        "после возврата из сна слой сохранён, кадры непустые, "
                        "движение продолжается"
                        if wake_ok
                        else "проверка после сна не прошла",
                    )
                    if wake_ok:
                        recorder.summary["coverage"]["sleep_wake_observed"] = True
                pending_wake_check = False
                recorder._write_summary()

            _check_qt_messages(recorder, "run")
            if _STOP_REQUESTED:
                break
            time.sleep(0.05)

        if _STOP_REQUESTED:
            recorder.event("stop_requested")
            recorder.summary["interrupted"] = True

        release_ok = True
        final_release_count = 0
        for name in list(bindings):
            binding = bindings.pop(name)
            recorder.event("screen_released_final", screen=name)
            ok, detail, data = binding.release("final")
            recorder.check(f"{name}:final:release", ok, detail, data)
            release_ok &= ok
            final_release_count += 1
        recorder.summary["coverage"]["resource_release_checked"] = bool(
            release_ok and final_release_count > 0 and recorder.summary["checks"]
        )
        _check_qt_messages(recorder, "final")
        recorder._write_summary()
        recorder.finish(
            interrupted=bool(recorder.summary["interrupted"]),
        )
        code = exit_code_for_result(
            recorder.summary["result"],
            recorder.summary["complete"],
            args.require_full,
        )
        if code == 2:
            print(
                "Неполное покрытие: нужны масштабы 125/150/175%, второй монитор, "
                "переподключение, сон/возврат и освобождение ресурсов.",
                flush=True,
            )
        return code
    except KeyboardInterrupt:
        recorder.summary["interrupted"] = True
        release_ok = True
        release_count = 0
        for name in list(bindings):
            binding = bindings.pop(name)
            try:
                ok, detail, data = binding.release("interrupt")
                recorder.check(f"{name}:interrupt:release", ok, detail, data)
                release_ok &= ok
                release_count += 1
            except Exception as error:
                recorder.check(f"{name}:interrupt:release", False, str(error))
                release_ok = False
        recorder.summary["coverage"]["resource_release_checked"] = bool(
            release_ok and release_count > 0 and recorder.summary["checks"]
        )
        recorder.finish(interrupted=True)
        code = exit_code_for_result(
            recorder.summary["result"],
            recorder.summary["complete"],
            args.require_full,
        )
        if code == 2:
            print(
                "Неполное покрытие: нужны масштабы 125/150/175%, второй монитор, "
                "переподключение, сон/возврат и освобождение ресурсов.",
                flush=True,
            )
        return code
    except (LiveFailure, RuntimeError, ValueError, OSError) as error:
        recorder.log(f"ERROR {error}")
        for name in list(bindings):
            binding = bindings.pop(name)
            try:
                ok, detail, data = binding.release("error")
                recorder.check(f"{name}:error:release", ok, detail, data)
            except Exception:
                pass
        recorder.finish(error=str(error))
        return 1
    except Exception as error:  # pragma: no cover - defensive path
        recorder.log("UNEXPECTED " + traceback.format_exc())
        for name in list(bindings):
            binding = bindings.pop(name)
            try:
                binding.release("unexpected")
            except Exception:
                pass
        recorder.finish(error=f"{type(error).__name__}: {error}")
        return 1
    finally:
        _RECORDER = None
        qInstallMessageHandler(None)


def _initial_screens(app: QGuiApplication) -> list[QScreen]:
    return [
        screen for screen in app.screens()
        if shiboken6.isValid(screen)
    ]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--target",
        choices=("hyprland", "niri"),
        default="hyprland",
        help="compositor kit target (default: hyprland)",
    )
    parser.add_argument(
        "--core-dir",
        type=Path,
        default=Path(__file__).resolve().parents[1] / "core",
        help="path to the exported Core runtime directory",
    )
    parser.add_argument(
        "--fixture",
        type=Path,
        default=Path(__file__).resolve().parents[1] / "fixtures" / "btc_24h.json",
        help="deterministic BTC/USD 24H fixture",
    )
    parser.add_argument(
        "--results-dir",
        type=Path,
        default=None,
        help="results directory (default: <kit>/results)",
    )
    parser.add_argument(
        "--duration",
        type=float,
        default=DEFAULT_DURATION,
        help=f"observation duration in seconds, 0 = until Ctrl+C (default: {int(DEFAULT_DURATION)})",
    )
    parser.add_argument(
        "--require-full",
        action="store_true",
        help="return exit code 2 unless fractional scaling, multi-monitor, reconnect, sleep/wake and release coverage are all observed",
    )
    parser.add_argument(
        "--external-screenshots",
        action="store_true",
        help="allow grim captures of compositor outputs (may include other windows); default uses internal QQuickView grabs",
    )
    args = parser.parse_args(argv)
    return _run_live(args)


if __name__ == "__main__":
    sys.exit(main())
