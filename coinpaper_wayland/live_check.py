"""Autonomous live W3 kit runner for Hyprland and Niri test sessions."""

from __future__ import annotations

import argparse
import json
import math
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

from .adapters.layer_shell import LayerShellAdapter, build_helper
from .check_w1 import (
    FIXED_TIME_MS,
    NOISE_FLOOR,
    _animation_roi,
    _diff_stats,
    _frame_statistics,
)
from .engine import RenderEngine
from .core import W3_CORE_COMMIT, W3_CORE_TAG
from .live_kit import (
    CORE_LOCK_NAME,
    KIT_METADATA_NAME,
    KIT_PROFILES,
    W3_KIT_VERSION,
    KitProfile,
    LiveKitError,
    load_profile,
    verify_core_export,
    verify_live_kit_tree,
)

KIT_VERSION = W3_KIT_VERSION
CORE_TAG = W3_CORE_TAG
CORE_COMMIT = W3_CORE_COMMIT
SCENE = "Aurora"
DEFAULT_DURATION = 180.0
FRACTIONAL_TARGETS = (1.25, 1.5, 1.75)
ANALYSIS_WIDTH = 960
COMPOSITORS = ("hyprland", "sway", "niri")
LAYER_NAMES = {0: "background", 1: "bottom", 2: "top", 3: "overlay"}
LAYER_TRANSPARENT_ALPHA = 0.01
LAYER_OPAQUE_ALPHA = 0.99
LAYER_FULL_COVERAGE_TOLERANCE = 1.0
LAYER_FULL_COVERAGE_RATIO = 0.99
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
        kit_profile: KitProfile | None = None,
    ) -> None:
        results_root = Path(results_root).expanduser().resolve()
        results_root.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime())
        self.run_dir = results_root / f"run-{stamp}-{os.getpid()}"
        self.run_dir.mkdir(parents=True, exist_ok=False)
        self.screenshot_counter = 0
        self.layer_order_counter = 0
        self.failed = False
        self.finished = False
        self._log_file = (self.run_dir / "run.log").open(
            "a", encoding="utf-8", buffering=1
        )
        self._events_file = (self.run_dir / "events.jsonl").open(
            "a", encoding="utf-8", buffering=1
        )
        self.external_screenshots = bool(external_screenshots)
        self.kit_profile = kit_profile or load_profile(KIT_VERSION)
        self.summary: dict[str, Any] = {
            "kit": {
                "target": target,
                "version": self.kit_profile.name,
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
            "core": {
                "tag": self.kit_profile.core_tag,
                "commit": self.kit_profile.core_commit,
            },
            "environment": {},
            "screens": {},
            "visibility": {},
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
                "visibility_verified": False,
                "visibility_unverified_observed": False,
                "visibility_confirmed": False,
            },
            "artifacts": {
                "run_dir": str(self.run_dir),
                "screenshots": [],
                "layer_order": [],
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
        passed: bool | None,
        detail: str = "",
        data: dict[str, Any] | None = None,
        *,
        status: str | None = None,
    ) -> bool:
        if status is None:
            status = "PASS" if passed else "FAIL"
        if status == "UNVERIFIED":
            passed_value: bool | None = None
            is_failure = False
        else:
            passed_value = bool(passed)
            is_failure = not passed_value
        record: dict[str, Any] = {
            "name": name,
            "passed": passed_value,
            "status": status,
            "time": _iso_now(),
            "detail": detail,
        }
        if data is not None:
            record["data"] = data
        self.summary["checks"].append(record)
        if is_failure:
            self.failed = True
        self.log(f"{status} {name}: {detail}")
        self._write_summary()
        return status == "PASS"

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

    def add_layer_order(self, payload: Any, label: str) -> str | None:
        self.layer_order_counter += 1
        safe = "".join(
            char if char.isalnum() or char in ("-", "_") else "_"
            for char in label
        )
        path = self.run_dir / "layers" / f"{self.layer_order_counter:03d}-{safe}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            path.write_text(
                json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
        except OSError as error:
            self.note(f"не удалось сохранить диагностику слоёв {label}: {error}")
            return None
        relative = str(path.relative_to(self.run_dir))
        self.summary["artifacts"]["layer_order"].append(
            {"label": label, "path": relative}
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
            f"# Coinpaper Wayland · живая проверка {s['kit']['version']} · "
            f"{s['kit']['target']}",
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
            mark = check.get("status") or ("PASS" if check.get("passed") else "FAIL")
            lines.append(
                f"- **{mark}** `{check['name']}` — {check['detail']}"
            )
        lines += ["", "## Экраны", ""]
        for name, screen in s["screens"].items():
            lines.append(
                f"- `{name}`: {json.dumps(screen, ensure_ascii=False)}"
            )
        if s.get("visibility"):
            lines += ["", "## Видимость", ""]
            for name, item in s["visibility"].items():
                lines.append(
                    f"- `{name}` ({item.get('label')}): **{item.get('status')}** — "
                    f"{item.get('detail')}"
                )
        if s["artifacts"].get("layer_order"):
            lines += ["", "## Диагностика слоёв", ""]
            for item in s["artifacts"]["layer_order"]:
                lines.append(f"- `{item['path']}` ({item['label']})")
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
        visibility = self.summary.get("visibility", {})
        screens = self.summary.get("screens", {})
        coverage["visibility_confirmed"] = bool(
            screens
            and coverage["visibility_verified"]
            and all(
                visibility.get(name, {}).get("status") == "verified"
                for name in screens
            )
        )
        complete = bool(
            fractional_ok
            and coverage["multi_monitor_observed"]
            and coverage["monitor_remove_observed"]
            and coverage["reconnect_observed"]
            and coverage["sleep_wake_observed"]
            and coverage["release_on_disconnect_observed"]
            and coverage["resource_release_checked"]
            and coverage["visibility_confirmed"]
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


def _kit_root() -> Path:
    return Path(__file__).resolve().parents[1]


def _resolve_kit_profile(
    requested: str | None,
    target: str,
) -> KitProfile:
    kit_root = _kit_root()
    metadata_path = kit_root / KIT_METADATA_NAME
    detected: str | None = None
    if metadata_path.is_file():
        try:
            document = json.loads(metadata_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
            raise LiveFailure(f"не удалось прочитать kit.json: {error}") from error
        if isinstance(document, dict) and isinstance(
            document.get("kit_version"), str
        ):
            detected = document["kit_version"]
        if detected is None:
            raise LiveFailure("kit.json не содержит kit_version")
    name = requested or detected or W3_KIT_VERSION
    try:
        profile = load_profile(name)
        if metadata_path.is_file():
            verify_live_kit_tree(
                kit_root,
                profile,
                target=target,
                allow_runtime_paths=True,
            )
        elif profile.require_manifest:
            raise LiveKitError(
                "для профиля W6.5 нужны kit.json и manifest.json комплекта"
            )
    except LiveKitError as error:
        raise LiveFailure(f"проверка комплекта не пройдена: {error}") from error
    return profile


def _verify_core_manifest(
    core_dir: Path,
    *,
    profile: KitProfile | None = None,
    lock_path: Path | None = None,
) -> tuple[dict[str, Any], list[str]]:
    active = profile or load_profile(KIT_VERSION)
    lock_file: Path | None = None
    if active.require_manifest:
        lock_file = (
            Path(lock_path)
            if lock_path is not None
            else _kit_root() / CORE_LOCK_NAME
        )
    try:
        manifest = verify_core_export(
            core_dir,
            active,
            lock_path=lock_file,
        )
    except LiveKitError as error:
        raise LiveFailure(str(error)) from error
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


def _layer_rank(key: Any) -> int | None:
    if isinstance(key, bool):
        return None
    if isinstance(key, int):
        return key if key in LAYER_NAMES else None
    if not isinstance(key, str):
        return None
    name = key.strip().lower()
    for rank, label in LAYER_NAMES.items():
        if name == label:
            return rank
    try:
        rank = int(name)
    except ValueError:
        return None
    return rank if rank in LAYER_NAMES else None


def parse_hyprland_layers(data: Any) -> dict[str, list[dict[str, Any]]]:
    """Parse ``hyprctl -j layers`` into bottom-to-top lists per output."""
    outputs: dict[str, list[dict[str, Any]]] = {}
    if not isinstance(data, dict):
        return outputs

    def malformed_entry(
        *,
        namespace: Any,
        level: int | None,
        level_name: str | None,
        level_key: Any,
        order: int | None,
        item: Any,
        missing: list[str],
        reason: str,
    ) -> dict[str, Any]:
        entry: dict[str, Any] = {
            "namespace": namespace if isinstance(namespace, str) else None,
            "level": level,
            "level_name": level_name,
            "level_key": str(level_key),
            "order": order,
            "parse_incomplete": list(missing),
            "reason": reason,
        }
        if isinstance(item, dict):
            for field in ("address", "x", "y", "w", "h", "alpha", "pid"):
                if field in item:
                    entry[field] = item[field]
        return entry

    def level_items(value: Any) -> tuple[list[Any] | None, bool]:
        if isinstance(value, dict):
            value = value.get("layers", value.get("surfaces", []))
        if not isinstance(value, list):
            return None, False
        return value, True

    for output, info in data.items():
        if not isinstance(output, str):
            continue
        if not isinstance(info, dict):
            outputs[output] = [
                malformed_entry(
                    namespace=None,
                    level=None,
                    level_name=None,
                    level_key=None,
                    order=None,
                    item=info,
                    missing=["levels"],
                    reason="некорректная структура выхода в hyprctl layers",
                )
            ]
            continue
        levels = info.get("levels", info)
        if not isinstance(levels, dict):
            outputs[output] = [
                malformed_entry(
                    namespace=None,
                    level=None,
                    level_name=None,
                    level_key=None,
                    order=None,
                    item=info,
                    missing=["levels"],
                    reason="некорректная структура levels в hyprctl layers",
                )
            ]
            continue
        entries: list[dict[str, Any]] = []
        for key, value in levels.items():
            rank = _layer_rank(key)
            items, valid_list = level_items(value)
            if rank is None:
                if items:
                    for order, item in enumerate(items):
                        namespace = (
                            item.get("namespace")
                            if isinstance(item, dict)
                            else None
                        )
                        entries.append(
                            malformed_entry(
                                namespace=namespace,
                                level=None,
                                level_name=None,
                                level_key=key,
                                order=order,
                                item=item,
                                missing=["level"],
                                reason="неизвестный уровень слоя",
                            )
                        )
                else:
                    entries.append(
                        malformed_entry(
                            namespace=None,
                            level=None,
                            level_name=None,
                            level_key=key,
                            order=None,
                            item=value,
                            missing=["level"],
                            reason="неизвестный уровень слоя",
                        )
                    )
                continue
            if not valid_list or items is None:
                entries.append(
                    malformed_entry(
                        namespace=None,
                        level=rank,
                        level_name=LAYER_NAMES[rank],
                        level_key=key,
                        order=None,
                        item=value,
                        missing=["layers"],
                        reason="некорректный список слоёв",
                    )
                )
                continue
            for order, item in enumerate(items):
                if not isinstance(item, dict):
                    entries.append(
                        malformed_entry(
                            namespace=None,
                            level=rank,
                            level_name=LAYER_NAMES[rank],
                            level_key=key,
                            order=order,
                            item=item,
                            missing=["entry"],
                            reason="некорректная запись слоя",
                        )
                    )
                    continue
                namespace = item.get("namespace")
                if not isinstance(namespace, str) or not namespace:
                    entries.append(
                        malformed_entry(
                            namespace=namespace,
                            level=rank,
                            level_name=LAYER_NAMES[rank],
                            level_key=key,
                            order=order,
                            item=item,
                            missing=["namespace"],
                            reason="отсутствует или невалиден namespace",
                        )
                    )
                    continue
                entry: dict[str, Any] = {
                    "namespace": namespace,
                    "level": rank,
                    "level_name": LAYER_NAMES[rank],
                    "level_key": str(key),
                    "order": order,
                }
                for field in ("address", "x", "y", "w", "h", "alpha", "pid"):
                    if field in item:
                        entry[field] = item[field]
                entries.append(entry)

        def sort_key(entry: dict[str, Any]) -> tuple[int, int]:
            level = entry.get("level")
            order = entry.get("order")
            level_rank = (
                level
                if isinstance(level, int) and not isinstance(level, bool)
                else 4
            )
            sort_order = (
                order
                if isinstance(order, int) and not isinstance(order, bool)
                else 10**9
            )
            return level_rank, sort_order

        entries.sort(key=sort_key)
        outputs[output] = entries
    return outputs


def _layer_covers_output(
    entry: dict[str, Any],
    logical_size: tuple[int, int] | None,
) -> bool:
    output_size = _layer_logical_size(logical_size)
    alpha = _layer_alpha(entry)
    if (
        output_size is None
        or alpha is None
        or alpha < LAYER_OPAQUE_ALPHA
    ):
        return False
    intersection = _layer_intersection(
        entry, (0.0, 0.0, output_size[0], output_size[1])
    )
    return bool(intersection and intersection["full"])


def _layer_number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    if not math.isfinite(number):
        return None
    return number


def _layer_level(entry: dict[str, Any]) -> int | None:
    level = entry.get("level")
    if isinstance(level, bool) or not isinstance(level, int):
        return None
    return level if level in LAYER_NAMES else None


def _layer_order(entry: dict[str, Any]) -> int | None:
    order = entry.get("order")
    if (
        isinstance(order, bool)
        or not isinstance(order, int)
        or order < 0
    ):
        return None
    return order


def _layer_alpha(entry: dict[str, Any]) -> float | None:
    alpha = _layer_number(entry.get("alpha"))
    if alpha is None or alpha < 0.0 or alpha > 1.0:
        return None
    return alpha


def _layer_logical_size(
    logical_size: tuple[int, int] | None,
) -> tuple[float, float] | None:
    if not isinstance(logical_size, (tuple, list)) or len(logical_size) != 2:
        return None
    width = _layer_number(logical_size[0])
    height = _layer_number(logical_size[1])
    if width is None or height is None or width <= 0 or height <= 0:
        return None
    return width, height


def _layer_output_geometry(
    value: Any,
) -> tuple[float, float, float, float] | None:
    if not isinstance(value, (tuple, list)) or len(value) != 4:
        return None
    numbers = [_layer_number(item) for item in value]
    if any(number is None for number in numbers):
        return None
    x, y, width, height = (float(number) for number in numbers if number is not None)
    if width <= 0 or height <= 0:
        return None
    return x, y, width, height


def _hyprland_output_geometry(
    monitors: Any,
    output_name: str,
) -> tuple[float, float, float, float] | None:
    if not isinstance(monitors, list):
        return None
    matches = [
        monitor
        for monitor in monitors
        if isinstance(monitor, dict) and monitor.get("name") == output_name
    ]
    if len(matches) != 1:
        return None
    monitor = matches[0]
    if monitor.get("disabled") is True:
        return None
    x = _layer_number(monitor.get("x"))
    y = _layer_number(monitor.get("y"))
    width = _layer_number(monitor.get("width"))
    height = _layer_number(monitor.get("height"))
    scale = _layer_number(monitor.get("scale"))
    transform = monitor.get("transform")
    if (
        x is None
        or y is None
        or width is None
        or height is None
        or scale is None
        or width <= 0
        or height <= 0
        or scale <= 0
        or isinstance(transform, bool)
        or not isinstance(transform, int)
        or transform < 0
        or transform > 7
    ):
        return None
    if transform % 2 == 1:
        logical_width = height / scale
        logical_height = width / scale
    else:
        logical_width = width / scale
        logical_height = height / scale
    if logical_width <= 0 or logical_height <= 0:
        return None
    return x, y, logical_width, logical_height


def _missing_geometry_fields(entry: dict[str, Any]) -> list[str]:
    missing: list[str] = []
    for field in ("x", "y", "w", "h"):
        if _layer_number(entry.get(field)) is None:
            missing.append(field)
    if not missing:
        width = _layer_number(entry.get("w"))
        height = _layer_number(entry.get("h"))
        if width is not None and width <= 0:
            missing.append("w")
        if height is not None and height <= 0:
            missing.append("h")
    return missing


def _layer_intersection(
    entry: dict[str, Any],
    output_geometry: tuple[float, float, float, float],
) -> dict[str, Any] | None:
    x = _layer_number(entry.get("x"))
    y = _layer_number(entry.get("y"))
    width = _layer_number(entry.get("w"))
    height = _layer_number(entry.get("h"))
    if (
        x is None
        or y is None
        or width is None
        or height is None
        or width <= 0
        or height <= 0
    ):
        return None
    output_x, output_y, output_width, output_height = output_geometry
    left = max(output_x, x)
    top = max(output_y, y)
    right = min(output_x + output_width, x + width)
    bottom = min(output_y + output_height, y + height)
    intersection_width = max(0.0, right - left)
    intersection_height = max(0.0, bottom - top)
    area = intersection_width * intersection_height
    coverage = area / (output_width * output_height)
    tolerance = LAYER_FULL_COVERAGE_TOLERANCE
    full = (
        left <= output_x + tolerance
        and top <= output_y + tolerance
        and right >= output_x + output_width - tolerance
        and bottom >= output_y + output_height - tolerance
        and coverage >= LAYER_FULL_COVERAGE_RATIO
    )
    return {
        "x": round(left, 3),
        "y": round(top, 3),
        "w": round(intersection_width, 3),
        "h": round(intersection_height, 3),
        "area": round(area, 3),
        "coverage": round(coverage, 6),
        "full": full,
    }


def evaluate_layer_visibility(
    layers: list[dict[str, Any]],
    namespace: str,
    logical_size: tuple[int, int] | None = None,
    output_geometry: tuple[int, int, int, int] | None = None,
) -> dict[str, Any]:
    """Classify Hyprland layer visibility without overclaiming occlusion."""
    matches = [
        entry
        for entry in layers
        if isinstance(entry, dict)
        and entry.get("namespace") == namespace
    ]
    if not matches:
        return {
            "status": "unverified",
            "reason": f"слой {namespace} не найден в hyprctl layers",
            "namespace": namespace,
            "blockers": [],
            "confirmed_overlaps": [],
            "potential_conflicts": [],
            "incomplete": [],
            "layers": layers,
        }
    if len(matches) != 1:
        return {
            "status": "unverified",
            "reason": (
                f"несколько поверхностей с namespace {namespace} "
                "делают выбор собственной поверхности неоднозначным"
            ),
            "namespace": namespace,
            "blockers": [],
            "confirmed_overlaps": [],
            "potential_conflicts": [],
            "incomplete": [
                {
                    "reason": "несколько совпадений namespace",
                    "matches": len(matches),
                }
            ],
            "layers": layers,
        }
    ours = matches[0]
    own_level = _layer_level(ours)
    if own_level is None:
        return {
            "status": "unverified",
            "reason": "неизвестен уровень собственной поверхности",
            "namespace": namespace,
            "ours": ours,
            "blockers": [],
            "confirmed_overlaps": [],
            "potential_conflicts": [],
            "incomplete": [
                {
                    "namespace": namespace,
                    "reason": "неизвестный уровень",
                    "missing": ["level"],
                }
            ],
            "layers": layers,
        }
    def unverified(
        reason: str,
        missing: list[str],
        detail: str,
    ) -> dict[str, Any]:
        return {
            "status": "unverified",
            "reason": reason,
            "namespace": namespace,
            "layer": LAYER_NAMES.get(own_level, str(own_level)),
            "level": own_level,
            "ours": ours,
            "blockers": [],
            "confirmed_overlaps": [],
            "potential_conflicts": [],
            "incomplete": [
                {
                    "namespace": namespace,
                    "reason": detail,
                    "missing": missing,
                }
            ],
            "layers": layers,
        }

    logical = (
        _layer_logical_size(logical_size)
        if logical_size is not None
        else None
    )
    explicit_output: tuple[float, float, float, float] | None = None
    if output_geometry is not None:
        explicit_output = _layer_output_geometry(output_geometry)
        if explicit_output is None:
            return unverified(
                "некорректная геометрия выхода; проверить перекрытие нельзя",
                ["output_geometry"],
                "некорректная геометрия выхода",
            )
        if logical_size is not None:
            if logical is None:
                return unverified(
                    "некорректный логический размер выхода",
                    ["logical_size"],
                    "некорректный логический размер выхода",
                )
            if (
                abs(explicit_output[2] - logical[0])
                > LAYER_FULL_COVERAGE_TOLERANCE
                or abs(explicit_output[3] - logical[1])
                > LAYER_FULL_COVERAGE_TOLERANCE
            ):
                return unverified(
                    "логический размер выхода не совпадает с геометрией "
                    "монитора; координаты неоднозначны",
                    ["output_geometry"],
                    "размер выхода не совпадает с монитором",
                )
        output_rect = explicit_output
    elif logical is None:
        return unverified(
            "неизвестен корректный логический размер выхода; "
            "геометрию перекрытия проверить нельзя",
            ["logical_size"],
            "неизвестный логический размер выхода",
        )
    else:
        # Hyprland reports layer geometry in global logical coordinates.
        # Legacy direct callers without monitor geometry use the (0,0)
        # rectangle only after own-surface validation confirms it below.
        output_rect = (0.0, 0.0, logical[0], logical[1])
    own_missing = _missing_geometry_fields(ours)
    if own_missing:
        return unverified(
            "геометрия собственной поверхности отсутствует или невалидна; "
            "видимость не подтверждена",
            own_missing,
            "отсутствует или невалидна геометрия собственной поверхности",
        )
    own_alpha = _layer_alpha(ours)
    if own_alpha is None:
        return unverified(
            "у собственной поверхности отсутствует или невалидна "
            "прозрачность alpha; видимость не подтверждена",
            ["alpha"],
            "отсутствует или невалидна прозрачность alpha "
            "собственной поверхности",
        )
    if own_alpha <= LAYER_TRANSPARENT_ALPHA:
        return {
            "status": "unverified",
            "reason": (
                "собственная поверхность полностью прозрачна "
                "(alpha <= 0.01); видимость не подтверждена"
            ),
            "namespace": namespace,
            "layer": LAYER_NAMES.get(own_level, str(own_level)),
            "level": own_level,
            "ours": ours,
            "blockers": [],
            "confirmed_overlaps": [],
            "potential_conflicts": [],
            "incomplete": [
                {
                    "namespace": namespace,
                    "reason": "собственная поверхность полностью прозрачна",
                    "missing": [],
                    "alpha": own_alpha,
                }
            ],
            "layers": layers,
        }
    own_intersection = _layer_intersection(ours, output_rect)
    if (
        own_intersection is None
        or not own_intersection.get("full")
    ):
        return unverified(
            "собственная поверхность не покрывает выход в проверяемой "
            "системе координат; начало координат Hyprland не определено "
            "однозначно",
            ["output_geometry"],
            "геометрия собственной поверхности не покрывает выход "
            "при выбранном начале координат",
        )
    own_order = _layer_order(ours)
    blockers: list[dict[str, Any]] = []
    confirmed_overlaps: list[dict[str, Any]] = []
    potential_conflicts: list[dict[str, Any]] = []
    incomplete: list[dict[str, Any]] = []
    for entry in layers:
        if not isinstance(entry, dict):
            incomplete.append(
                {
                    "reason": "некорректная запись слоя",
                    "missing": ["entry"],
                }
            )
            continue
        entry_namespace = entry.get("namespace")
        if entry is ours or entry_namespace == namespace:
            # Own surface (and all duplicate own-namespace entries) is never
            # an occluder candidate.
            continue
        if not isinstance(entry_namespace, str) or not entry_namespace:
            incomplete.append(
                {
                    **entry,
                    "namespace": (
                        entry_namespace
                        if isinstance(entry_namespace, str)
                        else None
                    ),
                    "reason": "отсутствует или невалиден namespace",
                    "missing": ["namespace"],
                }
            )
            continue
        parse_incomplete = entry.get("parse_incomplete")
        if isinstance(parse_incomplete, list) and parse_incomplete:
            incomplete.append(
                {
                    **entry,
                    "reason": str(
                        entry.get("reason")
                        or "некорректная запись hyprctl layers"
                    ),
                    "missing": list(parse_incomplete),
                }
            )
            continue
        foreign_level = _layer_level(entry)
        if foreign_level is None:
            incomplete.append(
                {
                    **entry,
                    "reason": "неизвестный уровень слоя",
                    "missing": ["level"],
                }
            )
            continue
        if foreign_level < own_level:
            continue
        alpha = _layer_alpha(entry)
        if alpha is None:
            incomplete.append(
                {
                    **entry,
                    "reason": "отсутствует или невалидна прозрачность alpha",
                    "missing": ["alpha"],
                }
            )
            continue
        if alpha <= LAYER_TRANSPARENT_ALPHA:
            # Known fully transparent surface cannot visually cover anything.
            continue
        missing_geometry = _missing_geometry_fields(entry)
        if missing_geometry:
            incomplete.append(
                {
                    **entry,
                    "reason": "отсутствуют или невалидны координаты/размеры",
                    "missing": missing_geometry,
                }
            )
            continue
        intersection = _layer_intersection(entry, output_rect)
        if intersection is None:
            incomplete.append(
                {
                    **entry,
                    "reason": "не удалось вычислить пересечение с выходом",
                    "missing": ["x", "y", "w", "h"],
                }
            )
            continue
        if intersection["area"] <= 0:
            continue
        if foreign_level > own_level:
            full = bool(intersection["full"])
            opaque = alpha >= LAYER_OPAQUE_ALPHA
            if not full:
                reason = (
                    "частичное полупрозрачное перекрытие слоем выше обоев"
                    if not opaque
                    else "частичное перекрытие слоем выше обоев"
                )
            elif not opaque:
                reason = "полупрозрачное перекрытие слоем выше обоев"
            else:
                reason = "непрозрачный полноэкранный слой выше обоев"
            evidence = {
                **entry,
                "reason": reason,
                "z_relation": "above_protocol",
                "intersection": intersection,
                "coverage": intersection["coverage"],
                "alpha": alpha,
                "opaque": opaque,
            }
            if full and opaque:
                blockers.append(evidence)
                confirmed_overlaps.append({**evidence, "kind": "full"})
            else:
                confirmed_overlaps.append({**evidence, "kind": "partial"})
            continue
        foreign_order = _layer_order(entry)
        if foreign_order is None:
            incomplete.append(
                {
                    **entry,
                    "reason": "отсутствует или невалиден порядок слоя того же уровня",
                    "missing": ["order"],
                }
            )
            continue
        if own_order is None:
            incomplete.append(
                {
                    **entry,
                    "reason": (
                        "у собственной поверхности отсутствует "
                        "валидный порядок слоя"
                    ),
                    "missing": ["order"],
                }
            )
            continue
        if foreign_order == own_order:
            incomplete.append(
                {
                    **entry,
                    "reason": "неоднозначный порядок слоя того же уровня",
                    "missing": ["order"],
                }
            )
            continue
        above = foreign_order > own_order
        potential_conflicts.append(
            {
                **entry,
                "reason": (
                    "слой того же уровня расположен выше в снимке; "
                    "порядок внутри уровня не гарантирован"
                    if above
                    else "слой того же уровня расположен ниже в снимке; "
                    "порядок внутри уровня не гарантирован"
                ),
                "z_relation": (
                    "same_level_after_snapshot"
                    if above
                    else "same_level_before_snapshot"
                ),
                "priority": "high" if above else "low",
                "intersection": intersection,
                "coverage": intersection["coverage"],
                "alpha": alpha,
            }
        )
    if blockers:
        status = "blocked"
    elif incomplete:
        status = "unverified"
    elif confirmed_overlaps:
        status = "confirmed_partial_overlap"
    elif potential_conflicts:
        status = "potential_conflict"
    else:
        status = "verified"
    result: dict[str, Any] = {
        "status": status,
        "namespace": namespace,
        "layer": LAYER_NAMES.get(own_level, str(own_level)),
        "level": own_level,
        "ours": ours,
        "blockers": blockers,
        "confirmed_overlaps": confirmed_overlaps,
        "potential_conflicts": potential_conflicts,
        "incomplete": incomplete,
        "coordinate_space": "global_logical",
        "output_geometry": [
            round(output_rect[0], 3),
            round(output_rect[1], 3),
            round(output_rect[2], 3),
            round(output_rect[3], 3),
        ],
        "layers": layers,
    }
    if status == "unverified":
        details: list[str] = []
        for item in incomplete:
            if not isinstance(item, dict):
                details.append("некорректная запись")
                continue
            name = item.get("namespace", "?")
            missing = item.get("missing")
            if isinstance(missing, list) and missing:
                details.append(
                    f"{name}: отсутствуют/невалидны {', '.join(map(str, missing))}"
                )
            else:
                details.append(f"{name}: {item.get('reason', 'неполные данные')}")
        result["reason"] = (
            "недостаточно данных для подтверждения видимости: "
            + ("; ".join(details[:5]) if details else "нет данных")
        )
    elif status == "confirmed_partial_overlap":
        names = ", ".join(
            str(item.get("namespace")) for item in confirmed_overlaps
        )
        result["reason"] = (
            "подтверждено частичное или полупрозрачное перекрытие: " + names
        )
    elif status == "potential_conflict":
        names = ", ".join(
            str(item.get("namespace")) for item in potential_conflicts
        )
        result["reason"] = (
            "обнаружен потенциальный конфликт слоёв (без подтверждения "
            "визуального перекрытия): " + names
        )
    return result


def _hyprland_layer_visibility(
    output_name: str,
    namespace: str,
    logical_size: tuple[int, int] | None,
    runner=None,
) -> dict[str, Any]:
    query = _run_readonly if runner is None else runner
    result = query(["hyprctl", "-j", "layers"])
    base: dict[str, Any] = {
        "source": "hyprctl -j layers",
        "output": output_name,
        "namespace": namespace,
    }
    if not isinstance(result, subprocess.CompletedProcess):
        return {
            **base,
            "status": "unverified",
            "reason": f"hyprctl недоступен: {result}",
        }
    if result.returncode != 0:
        return {
            **base,
            "status": "unverified",
            "reason": f"hyprctl rc={result.returncode}: "
            f"{result.stderr.strip()[:300]}",
            "raw_stdout": result.stdout[:20000],
        }
    try:
        payload = json.loads(result.stdout)
    except (TypeError, ValueError) as error:
        return {
            **base,
            "status": "unverified",
            "reason": f"некорректный JSON hyprctl layers: {error}",
            "raw_stdout": result.stdout[:20000],
        }
    outputs = parse_hyprland_layers(payload)
    layers = outputs.get(output_name)
    if layers is None:
        return {
            **base,
            "status": "unverified",
            "reason": f"выход {output_name} отсутствует в hyprctl layers",
            "outputs": sorted(outputs),
            "raw": payload,
        }
    monitors_result = query(["hyprctl", "-j", "monitors"])
    if not isinstance(monitors_result, subprocess.CompletedProcess):
        return {
            **base,
            "status": "unverified",
            "reason": f"hyprctl monitors недоступен: {monitors_result}",
        }
    if monitors_result.returncode != 0:
        return {
            **base,
            "status": "unverified",
            "reason": f"hyprctl monitors rc={monitors_result.returncode}: "
            f"{monitors_result.stderr.strip()[:300]}",
        }
    try:
        monitors_payload = json.loads(monitors_result.stdout)
    except (TypeError, ValueError) as error:
        return {
            **base,
            "status": "unverified",
            "reason": f"некорректный JSON hyprctl monitors: {error}",
            "raw_monitors_stdout": monitors_result.stdout[:20000],
        }
    output_geometry = _hyprland_output_geometry(
        monitors_payload, output_name
    )
    if output_geometry is None:
        return {
            **base,
            "status": "unverified",
            "reason": (
                f"не удалось однозначно определить глобальную геометрию "
                f"выхода {output_name} в hyprctl monitors"
            ),
            "raw_monitors": monitors_payload,
        }
    evaluation = evaluate_layer_visibility(
        layers,
        namespace,
        logical_size,
        output_geometry=output_geometry,
    )
    return {**base, **evaluation, "raw": payload}


def visibility_decision(
    failures: list[str],
    verified_methods: list[dict[str, Any]],
    unverified_reasons: list[str],
) -> tuple[str, str, str]:
    if failures:
        return (
            "blocked",
            "FAIL",
            "видимость не подтверждена: " + "; ".join(failures),
        )
    if verified_methods:
        names = ", ".join(str(item["method"]) for item in verified_methods)
        return "verified", "PASS", f"видимость подтверждена: {names}"
    reason = "; ".join(unverified_reasons) or "нет доступного способа проверки"
    return "unverified", "UNVERIFIED", "видимость не проверена: " + reason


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


def _check_binding_visibility(
    recorder: Recorder,
    binding: ScreenBinding,
    label: str,
    *,
    target: str,
    detected: str,
) -> tuple[bool, list[int] | None]:
    """Verify compositor-visible wallpaper separately from internal rendering."""
    prefix = f"{binding.name}:{label}"
    failures: list[str] = []
    verified: list[dict[str, Any]] = []
    unverified: list[str] = []
    data: dict[str, Any] = {
        "external_enabled": recorder.external_screenshots,
    }
    external_dimensions: list[int] | None = None
    if recorder.external_screenshots:
        first, external_error = _external_capture(binding.name)
        external_data: dict[str, Any] = {"enabled": True}
        if first is None:
            external_data["error"] = external_error
            unverified.append(f"внешний снимок недоступен: {external_error}")
        else:
            external_dimensions = [first.width(), first.height()]
            stats, image_ok = _nonempty_stats(first)
            screenshot = recorder.add_screenshot(
                first, f"{binding.name}-{label}-visible-grim"
            )
            external_data.update(
                {
                    "dimensions": [first.width(), first.height()],
                    "stats": stats,
                    "screenshot": screenshot,
                }
            )
            _pump_events(800)
            _require_binding_alive(binding)
            second, second_error = _external_capture(binding.name)
            if second is None:
                external_data["second_error"] = second_error
                if not image_ok:
                    failures.append(f"внешний снимок пуст: {stats}")
                else:
                    unverified.append(
                        f"повторный внешний снимок недоступен: {second_error}"
                    )
            elif first.size() != second.size():
                external_data["motion"] = {"error": "frame size changed"}
                failures.append("внешний снимок изменил размер между кадрами")
            else:
                diff = _diff_stats(
                    _animation_roi(_analysis_image(first)),
                    _animation_roi(_analysis_image(second)),
                )
                motion_ok = (
                    diff["changed_pct"] >= 0.5 and diff["max"] > NOISE_FLOOR
                )
                external_data["motion"] = {"source": "grim", **diff}
                if not image_ok:
                    failures.append(f"внешний снимок пуст: {stats}")
                elif not motion_ok:
                    failures.append(
                        "внешний снимок не показывает движение обоев: "
                        + json.dumps(diff, ensure_ascii=False)
                    )
                else:
                    verified.append(
                        {
                            "method": "external-screenshot",
                            "status": "verified",
                            "stats": stats,
                            "motion": diff,
                        }
                    )
        data["external"] = external_data
    else:
        data["external"] = {
            "enabled": False,
            "error": "внешние снимки отключены (--external-screenshots)",
        }
        unverified.append("внешние снимки отключены (--external-screenshots)")

    logical_size = None
    if shiboken6.isValid(binding.screen):
        width = binding.screen.size().width()
        height = binding.screen.size().height()
        if width > 0 and height > 0:
            logical_size = (width, height)
    if target == "hyprland" or detected == "hyprland":
        layer_result = _hyprland_layer_visibility(
            binding.name, binding.scope, logical_size
        )
        artifact = recorder.add_layer_order(
            {
                "screen": binding.name,
                "label": label,
                "result": layer_result,
            },
            f"{binding.name}-{label}",
        )
        layer_data = dict(layer_result)
        layer_data["artifact"] = artifact
        data["layer_order"] = layer_data
        layer_status = layer_result.get("status")
        if layer_status == "blocked":
            names = ", ".join(
                str(item.get("namespace"))
                for item in layer_result.get("blockers", [])
            )
            failures.append(
                f"порядок слоёв Hyprland перекрывает обои: {names}"
            )
        elif layer_status == "verified":
            verified.append(
                {
                    "method": "hyprland-layer-order",
                    "status": "verified",
                    "layer": layer_result.get("layer"),
                }
            )
        elif layer_status == "confirmed_partial_overlap":
            names = ", ".join(
                str(item.get("namespace"))
                for item in layer_result.get("confirmed_overlaps", [])
            )
            unverified.append(
                "подтверждено частичное/полупрозрачное перекрытие "
                "Hyprland"
                + (f": {names}" if names else "")
                + ": "
                + str(layer_result.get("reason", "нет данных"))
            )
        elif layer_status == "potential_conflict":
            names = ", ".join(
                str(item.get("namespace"))
                for item in layer_result.get("potential_conflicts", [])
            )
            unverified.append(
                "потенциальный конфликт слоёв Hyprland"
                + (f": {names}" if names else "")
                + ": "
                + str(layer_result.get("reason", "нет данных"))
            )
        else:
            unverified.append(
                "порядок слоёв Hyprland не подтверждён: "
                + str(layer_result.get("reason", "нет данных"))
            )
    else:
        data["layer_order"] = {
            "source": "hyprctl -j layers",
            "status": "unverified",
            "reason": f"диагностика порядка слоёв Hyprland недоступна для {target}",
        }
        unverified.append(f"порядок слоёв не проверяется для {target}")

    status, check_status, detail = visibility_decision(
        failures, verified, unverified
    )
    data.update(
        {
            "status": status,
            "verified_methods": verified,
            "unverified_methods": unverified,
            "failures": failures,
        }
    )
    recorder.summary["visibility"][binding.name] = {
        "label": label,
        "status": status,
        "detail": detail,
        "methods": verified,
        "time": _iso_now(),
    }
    coverage = recorder.summary["coverage"]
    if status == "verified":
        coverage["visibility_verified"] = True
    elif status == "unverified":
        coverage["visibility_unverified_observed"] = True
    recorder.check(
        f"{prefix}:visibility",
        check_status == "PASS",
        detail,
        data,
        status=check_status,
    )
    recorder._write_summary()
    return check_status != "FAIL", external_dimensions


def _motion_diff(binding: ScreenBinding) -> tuple[dict[str, Any], bool, str]:
    _require_binding_alive(binding)

    def capture():
        _require_binding_alive(binding)
        image, internal_error = _internal_capture(binding)
        if image is not None:
            return image, "qt-grab", None
        return None, "none", f"qt-grab: {internal_error}"

    first, source, error = capture()
    if first is None:
        return {"error": error}, False, "qt-grab"
    _pump_events(800)
    _require_binding_alive(binding)
    second, source2, error2 = capture()
    if second is None:
        return {"error": error2}, False, "qt-grab"
    if first.size() != second.size():
        return {"error": "frame size changed"}, False, "qt-grab"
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
    target: str,
    detected: str,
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
        image, capture_error = _internal_capture(binding)
        if image is not None:
            source = "qt-grab"
            capture_data = {
                "dimensions": [image.width(), image.height()],
                "external_enabled": binding.recorder.external_screenshots,
            }
            stats, image_ok = _nonempty_stats(image)
            if image_ok:
                break
        if attempt < 2:
            _pump_events(450)
            _require_binding_alive(binding)
    if image is None:
        source = "none"
        capture_data = {
            "internal_error": capture_error,
            "external_enabled": binding.recorder.external_screenshots,
        }
        all_ok &= recorder.check(
            f"{prefix}:render",
            False,
            f"внутренний кадр не получен: {capture_error}",
            capture_data,
        )
    else:
        screenshot = recorder.add_screenshot(
            image,
            f"{binding.name}-{label}-{source}",
        )
        capture_data["screenshot"] = screenshot
        all_ok &= recorder.check(
            f"{prefix}:render",
            image_ok,
            f"внутренний рендер, source={source}, size={image.width()}x{image.height()}, "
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
            f"{prefix}:render:motion",
            motion_ok,
            f"source={motion_source}, " + json.dumps(motion_data, ensure_ascii=False),
            motion_data,
        )
    visibility_ok, external_dimensions = _check_binding_visibility(
        recorder,
        binding,
        label,
        target=target,
        detected=detected,
    )
    all_ok &= visibility_ok
    # Estimate actual output scale from external screenshot / compositor info.
    _require_binding_alive(binding)
    candidates: dict[str, float | None] = {
        "qt_dpr": round(float(binding.screen.devicePixelRatio()), 4),
        "compositor": _output_scale_for(binding.name, compositor_outputs),
        "screenshot": None,
    }
    if (
        external_dimensions is not None
        and width > 0
        and height > 0
    ):
        sx = external_dimensions[0] / width
        sy = external_dimensions[1] / height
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
            "last_visibility": recorder.summary["visibility"].get(
                binding.name, {}
            ).get("status"),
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
        visibility=recorder.summary["visibility"].get(
            binding.name, {}
        ).get("status"),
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
    try:
        kit_profile = _resolve_kit_profile(
            getattr(args, "kit_profile", None),
            args.target,
        )
    except LiveFailure as error:
        print(f"LiveFailure: {error}", file=sys.stderr, flush=True)
        return 1
    recorder = Recorder(
        results_root,
        args.target,
        args.duration,
        args.require_full,
        args.external_screenshots,
        kit_profile=kit_profile,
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
        lock_path = _kit_root() / CORE_LOCK_NAME
        core_manifest, _ = _verify_core_manifest(
            core_dir,
            profile=kit_profile,
            lock_path=lock_path if lock_path.is_file() else None,
        )
        fixture = _verify_fixture(fixture_path)
        recorder.check(
            "kit:core",
            True,
            f"Core {kit_profile.core_tag} {kit_profile.core_commit}, "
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
        try:
            helper = build_helper()
            recorder.note(f"Layer Shell helper подготовлен: {helper}")
        except (OSError, RuntimeError) as error:
            raise LiveFailure(
                f"не удалось подготовить Layer Shell helper: {error}"
            ) from error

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
                        target=args.target,
                        detected=detected,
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
                            target=args.target,
                            detected=detected,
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
                            target=args.target,
                            detected=detected,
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
                "переподключение, сон/возврат, освобождение ресурсов и "
                "подтверждённая видимость обоев.",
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
                "переподключение, сон/возврат, освобождение ресурсов и "
                "подтверждённая видимость обоев.",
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
        "--kit-profile",
        choices=tuple(sorted(KIT_PROFILES)),
        default=None,
        help=(
            "live kit profile (default: kit.json version, or "
            f"{W3_KIT_VERSION} without kit.json)"
        ),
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
