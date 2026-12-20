"""Disabled-by-default login autostart for Hyprland, Sway and Niri."""

from __future__ import annotations

import os
import shlex
import shutil
import stat
import sys
import tempfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .settings import default_config_dir

COMPOSITORS = ("hyprland", "sway", "niri")

CONF_BEGIN = "# >>> coinpaper-wayland autostart >>>"
CONF_END = "# <<< coinpaper-wayland autostart <<<"
LUA_BEGIN = "-- >>> coinpaper-wayland autostart >>>"
LUA_END = "-- <<< coinpaper-wayland autostart <<<"
NIRI_BEGIN = "// >>> coinpaper-wayland autostart >>>"
NIRI_END = "// <<< coinpaper-wayland autostart <<<"


class AutostartError(RuntimeError):
    """Raised when an autostart entry cannot be safely changed."""


def _env_dict(env: Mapping[str, str] | None) -> dict[str, str]:
    if env is None:
        return dict(os.environ)
    return dict(env)


def detect_compositor(
    env: Mapping[str, str] | None = None,
) -> str | None:
    values = _env_dict(env)
    if values.get("HYPRLAND_INSTANCE_SIGNATURE"):
        return "hyprland"
    if values.get("SWAYSOCK"):
        return "sway"
    if values.get("NIRI_SOCKET"):
        return "niri"
    for key in ("XDG_CURRENT_DESKTOP", "XDG_SESSION_DESKTOP", "DESKTOP_SESSION"):
        raw = values.get(key, "").lower()
        for part in raw.replace(";", ":").split(":"):
            token = part.strip()
            if not token:
                continue
            if "hyprland" in token or token == "hypr":
                return "hyprland"
            if "sway" in token:
                return "sway"
            if "niri" in token:
                return "niri"
    return None


def _validate_command(command: Sequence[str]) -> tuple[str, ...]:
    args = tuple(command)
    if not args or not args[0]:
        raise AutostartError("autostart command must not be empty")
    for argument in args:
        if not isinstance(argument, str):
            raise AutostartError("autostart command arguments must be strings")
        if any(ord(char) < 32 or ord(char) == 127 for char in argument):
            raise AutostartError(
                "autostart command must not contain control characters"
            )
    return args


def default_launch_command(
    *,
    env: Mapping[str, str] | None = None,
    project_root: Path | None = None,
    core_dir: Path | None = None,
    core_repo: Path | None = None,
    settings_path: Path | None = None,
    socket_path: Path | None = None,
    adapter: str = "layer-shell",
    offline: bool = False,
    no_tray: bool = False,
) -> list[str]:
    """Build the normal single-instance application command."""
    values = _env_dict(env)
    root = (
        Path(project_root).resolve()
        if project_root is not None
        else Path(__file__).resolve().parents[1]
    )
    env_bin = shutil.which("env", path=values.get("PATH")) or "env"
    command = [
        env_bin,
        f"PYTHONPATH={root}",
        sys.executable,
        "-m",
        "coinpaper_wayland.application",
        "run",
    ]
    if core_dir is not None:
        command += ["--core-dir", str(Path(core_dir).resolve())]
    elif core_repo is not None:
        command += ["--core-repo", str(Path(core_repo).resolve())]
    else:
        command += [
            "--core-repo",
            str((root.parent / "coinpaper-core").resolve()),
        ]
    if settings_path is not None:
        command += ["--settings", str(Path(settings_path).resolve())]
    if socket_path is not None:
        command += ["--socket", str(Path(socket_path).resolve())]
    if adapter != "layer-shell":
        command += ["--adapter", adapter]
    if offline:
        command.append("--offline")
    if no_tray:
        command.append("--no-tray")
    return command


@dataclass(frozen=True)
class _Target:
    compositor: str
    path: Path
    format: str


def _lua_quote(value: str) -> str:
    escaped: list[str] = []
    for char in value:
        if char == "\\":
            escaped.append("\\\\")
        elif char == '"':
            escaped.append('\\"')
        elif char == "\n":
            escaped.append("\\n")
        elif char == "\r":
            escaped.append("\\r")
        elif char == "\t":
            escaped.append("\\t")
        elif ord(char) < 32 or ord(char) == 127:
            escaped.append(f"\\{ord(char):03d}")
        else:
            escaped.append(char)
    return '"' + "".join(escaped) + '"'


def _kdl_quote(value: str) -> str:
    escaped: list[str] = []
    for char in value:
        if char == "\\":
            escaped.append("\\\\")
        elif char == '"':
            escaped.append('\\"')
        elif char == "\n":
            escaped.append("\\n")
        elif char == "\r":
            escaped.append("\\r")
        elif char == "\t":
            escaped.append("\\t")
        elif ord(char) < 32 or ord(char) == 127:
            escaped.append(f"\\u{{{ord(char):x}}}")
        else:
            escaped.append(char)
    return '"' + "".join(escaped) + '"'


def _markers(format_name: str) -> tuple[str, str]:
    if format_name == "lua":
        return LUA_BEGIN, LUA_END
    if format_name == "niri":
        return NIRI_BEGIN, NIRI_END
    return CONF_BEGIN, CONF_END


def _format_block(
    format_name: str, command: tuple[str, ...]
) -> list[str]:
    if format_name == "lua":
        shell_command = shlex.join(command)
        return [
            LUA_BEGIN,
            'hl.on("hyprland.start", function()',
            f"    hl.exec_cmd({_lua_quote(shell_command)})",
            "end)",
            LUA_END,
        ]
    if format_name == "hypr":
        return [
            CONF_BEGIN,
            "exec-once = " + shlex.join(command),
            CONF_END,
        ]
    if format_name == "sway":
        return [
            CONF_BEGIN,
            "exec " + shlex.join(command),
            CONF_END,
        ]
    if format_name == "niri":
        return [
            NIRI_BEGIN,
            "spawn-at-startup "
            + " ".join(_kdl_quote(arg) for arg in command),
            NIRI_END,
        ]
    raise AutostartError(f"unknown autostart format: {format_name}")


def _find_managed_block(
    lines: list[str], begin: str, end: str, path: Path
) -> tuple[int, int] | None:
    begins: list[int] = []
    ends: list[int] = []
    for index, line in enumerate(lines):
        raw = line.rstrip("\r\n")
        if raw == begin:
            begins.append(index)
        elif raw == end:
            ends.append(index)
    if not begins and not ends:
        return None
    if len(begins) != 1 or len(ends) != 1 or begins[0] > ends[0]:
        raise AutostartError(
            f"malformed managed autostart block in {path}"
        )
    return begins[0], ends[0]


def _update_content(
    content: str,
    format_name: str,
    block_lines: list[str],
    path: Path,
    *,
    enabled: bool,
) -> tuple[str, bool]:
    newline = "\r\n" if "\r\n" in content else "\n"
    lines = content.splitlines(keepends=True)
    begin, end = _markers(format_name)
    found = _find_managed_block(lines, begin, end, path)
    if not enabled:
        if found is None:
            return content, False
        begin_index, end_index = found
        begin_start = sum(len(line) for line in lines[:begin_index])
        end_stop = sum(len(line) for line in lines[: end_index + 1])
        if (
            end_stop == len(content)
            and begin_start > 0
            and content[begin_start - 1] == "\n"
        ):
            start = begin_start - 1
            if start > 0 and content[start - 1] == "\r":
                start -= 1
            return content[:start], True
        return content[:begin_start] + content[end_stop:], True
    block = newline.join(block_lines) + newline
    if found is None:
        if content:
            return content + newline + block, True
        return block, True
    begin_index, end_index = found
    before = "".join(lines[:begin_index])
    after = "".join(lines[end_index + 1 :])
    updated = before + block + after
    return updated, updated != content


class AutostartManager:
    """Manage only the marked Coinpaper entry in each compositor config."""

    def __init__(
        self,
        *,
        env: Mapping[str, str] | None = None,
        launch_command: Sequence[str] | None = None,
    ) -> None:
        self.env = _env_dict(env)
        if launch_command is None:
            launch_command = default_launch_command(env=self.env)
        self.launch_command = _validate_command(launch_command)
        self.config_home = default_config_dir(self.env).parent

    def _hypr_targets(self) -> list[_Target]:
        hypr_dir = self.config_home / "hypr"
        candidates = [
            _Target(
                "hyprland",
                hypr_dir / "hyprland.lua",
                "lua",
            ),
            _Target(
                "hyprland",
                hypr_dir / "hyprland.conf",
                "hypr",
            ),
        ]
        existing = [
            target
            for target in candidates
            if target.path.exists() or target.path.is_symlink()
        ]
        if existing:
            return existing
        try:
            has_lua = hypr_dir.is_dir() and any(
                path.suffix == ".lua" for path in hypr_dir.iterdir()
            )
        except OSError:
            has_lua = False
        return [candidates[0] if has_lua else candidates[1]]

    def _targets(self, compositor: str) -> list[_Target]:
        if compositor == "hyprland":
            return self._hypr_targets()
        if compositor == "sway":
            return [
                _Target(
                    "sway",
                    self.config_home / "sway" / "config",
                    "sway",
                )
            ]
        if compositor == "niri":
            return [
                _Target(
                    "niri",
                    self.config_home / "niri" / "config.kdl",
                    "niri",
                )
            ]
        raise AutostartError(f"unsupported compositor: {compositor}")

    def target_path(self, compositor: str) -> Path:
        return self._targets(compositor)[0].path

    def _read_config(
        self, path: Path
    ) -> tuple[Path, str, bool, int]:
        original_info = None
        try:
            original_info = os.lstat(path)
        except FileNotFoundError:
            pass
        except OSError as error:
            raise AutostartError(
                f"cannot inspect autostart config {path}: {error}"
            ) from error
        if (
            original_info is not None
            and not stat.S_ISREG(original_info.st_mode)
            and not stat.S_ISLNK(original_info.st_mode)
        ):
            raise AutostartError(
                f"autostart config is not a regular file: {path}"
            )
        target = path.resolve(strict=False) if path.is_symlink() else path
        if not target.parent.is_dir() and path.exists():
            raise AutostartError(
                f"autostart config directory is missing: {target.parent}"
            )
        try:
            target_info = os.stat(target)
        except FileNotFoundError:
            return target, "", False, 0o600
        except OSError as error:
            raise AutostartError(
                f"cannot inspect autostart config {target}: {error}"
            ) from error
        if not stat.S_ISREG(target_info.st_mode):
            raise AutostartError(
                f"autostart config is not a regular file: {target}"
            )
        try:
            payload = target.read_bytes()
        except OSError as error:
            raise AutostartError(
                f"cannot read autostart config {target}: {error}"
            ) from error
        try:
            text = payload.decode("utf-8")
        except UnicodeDecodeError as error:
            raise AutostartError(
                f"autostart config is not UTF-8 text: {target}"
            ) from error
        return (
            target,
            text,
            True,
            stat.S_IMODE(target_info.st_mode),
        )

    def _write_config(
        self, target: Path, content: str, mode: int
    ) -> None:
        try:
            target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        except OSError as error:
            raise AutostartError(
                f"cannot create autostart directory {target.parent}: {error}"
            ) from error
        if not target.parent.is_dir():
            raise AutostartError(
                f"autostart directory is not a directory: {target.parent}"
            )
        try:
            descriptor, temporary_name = tempfile.mkstemp(
                prefix=".coinpaper-autostart-",
                suffix=".tmp",
                dir=target.parent,
            )
        except OSError as error:
            raise AutostartError(
                f"cannot create autostart temporary file: {error}"
            ) from error
        temporary = Path(temporary_name)
        try:
            with os.fdopen(
                descriptor, "w", encoding="utf-8", newline=""
            ) as stream:
                stream.write(content)
                stream.flush()
                os.fsync(stream.fileno())
            os.chmod(temporary, mode)
            os.replace(temporary, target)
        except OSError as error:
            raise AutostartError(
                f"cannot write autostart config {target}: {error}"
            ) from error
        finally:
            temporary.unlink(missing_ok=True)

    def _require_compositor(
        self, compositor: str | None
    ) -> str:
        name = compositor or detect_compositor(self.env)
        if name not in COMPOSITORS:
            raise AutostartError(
                "cannot determine supported compositor "
                "(Hyprland, Sway or Niri)"
            )
        return name

    def enable(self, compositor: str | None = None) -> Path:
        name = self._require_compositor(compositor)
        targets = self._targets(name)
        selected = targets[0]
        for target in targets:
            if not target.path.exists() and not target.path.is_symlink():
                continue
            _, content, _, _ = self._read_config(target.path)
            begin, end = _markers(target.format)
            if any(
                line.rstrip("\r\n") in (begin, end)
                for line in content.splitlines()
            ):
                selected = target
                break
        target_path, content, existed, mode = self._read_config(
            selected.path
        )
        block = _format_block(selected.format, self.launch_command)
        new_content, changed = _update_content(
            content,
            selected.format,
            block,
            selected.path,
            enabled=True,
        )
        if changed:
            self._write_config(target_path, new_content, mode)
        return selected.path

    def disable(
        self, compositor: str | None = None
    ) -> list[Path]:
        if compositor is not None and compositor not in COMPOSITORS:
            raise AutostartError(
                f"unsupported compositor: {compositor}"
            )
        names = (compositor,) if compositor else COMPOSITORS
        plans: list[tuple[Path, str, int]] = []
        for name in names:
            for target in self._targets(name):
                if not target.path.exists() and not target.path.is_symlink():
                    continue
                resolved, content, _, mode = self._read_config(target.path)
                updated, changed = _update_content(
                    content,
                    target.format,
                    [],
                    target.path,
                    enabled=False,
                )
                if changed:
                    plans.append((resolved, updated, mode))
        written: list[Path] = []
        for target, content, mode in plans:
            self._write_config(target, content, mode)
            written.append(target)
        return written

    def is_enabled(self, compositor: str | None = None) -> bool:
        if compositor is not None and compositor not in COMPOSITORS:
            raise AutostartError(
                f"unsupported compositor: {compositor}"
            )
        if compositor is None:
            detected = detect_compositor(self.env)
            names = (detected,) if detected else COMPOSITORS
        else:
            names = (compositor,)
        for name in names:
            for target in self._targets(name):
                if not target.path.exists() and not target.path.is_symlink():
                    continue
                try:
                    _, content, _, _ = self._read_config(target.path)
                except AutostartError:
                    continue
                begin, end = _markers(target.format)
                if any(
                    line.rstrip("\r\n") in (begin, end)
                    for line in content.splitlines()
                ):
                    return True
        return False

    def set_enabled(
        self, enabled: bool, compositor: str | None = None
    ) -> Path | list[Path]:
        if enabled:
            return self.enable(compositor)
        return self.disable(compositor)

    def status(self) -> dict[str, Any]:
        compositor = detect_compositor(self.env)
        config = (
            str(self.target_path(compositor))
            if compositor is not None
            else None
        )
        return {
            "compositor": compositor,
            "enabled": self.is_enabled(),
            "config": config,
        }
