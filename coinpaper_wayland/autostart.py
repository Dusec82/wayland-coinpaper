"""Disabled-by-default login autostart for Hyprland, Sway and Niri."""

from __future__ import annotations

import hashlib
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
ALL_COMPOSITORS = "all"

CONF_BEGIN = "# >>> coinpaper-wayland autostart >>>"
CONF_END = "# <<< coinpaper-wayland autostart <<<"
LUA_BEGIN = "-- >>> coinpaper-wayland autostart >>>"
LUA_END = "-- <<< coinpaper-wayland autostart <<<"
NIRI_BEGIN = "// >>> coinpaper-wayland autostart >>>"
NIRI_END = "// <<< coinpaper-wayland autostart <<<"


class AutostartError(RuntimeError):
    """Raised when an autostart entry cannot be safely changed."""


class AutostartRollbackError(AutostartError):
    """Raised when restoring snapshots after a failure is incomplete."""

    def __init__(
        self,
        original_error: BaseException | None,
        rollback_errors: Sequence[str],
    ) -> None:
        self.original_error = original_error
        self.rollback_errors = list(rollback_errors)
        prefix = (
            f"{original_error}; " if original_error is not None else ""
        )
        super().__init__(
            prefix
            + "incomplete autostart rollback: "
            + "; ".join(self.rollback_errors)
        )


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
            raise AutostartError(
                "autostart command arguments must be strings"
            )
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
        "-B",
        "-m",
        "coinpaper_wayland.application",
        "run",
    ]
    if core_dir is not None:
        command += ["--core-dir", str(Path(core_dir).resolve())]
    elif core_repo is not None:
        command += ["--core-repo", str(Path(core_repo).resolve())]
    elif (
        (root / "core").is_dir()
        and not (root / "core").is_symlink()
    ):
        command += ["--core-dir", str((root / "core").resolve())]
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


@dataclass(frozen=True)
class _Plan:
    logical_path: Path
    resolved_path: Path
    content: str
    mode: int


@dataclass(frozen=True)
class FileSnapshot:
    path: Path
    existed: bool
    content: str | None
    mode: int | None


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


def _meta_prefix(format_name: str) -> str:
    if format_name == "lua":
        return "-- coinpaper-wayland-managed: sha256="
    if format_name == "niri":
        return "// coinpaper-wayland-managed: sha256="
    return "# coinpaper-wayland-managed: sha256="


def _directive_lines(
    format_name: str, command: tuple[str, ...]
) -> list[str]:
    if format_name == "lua":
        shell_command = shlex.join(command)
        return [
            'hl.on("hyprland.start", function()',
            f"    hl.exec_cmd({_lua_quote(shell_command)})",
            "end)",
        ]
    if format_name == "hypr":
        return ["exec-once = " + shlex.join(command)]
    if format_name == "sway":
        return ["exec " + shlex.join(command)]
    if format_name == "niri":
        return [
            "spawn-at-startup "
            + " ".join(_kdl_quote(arg) for arg in command)
        ]
    raise AutostartError(f"unknown autostart format: {format_name}")


def _block_digest(
    format_name: str, directives: Sequence[str]
) -> str:
    payload = (
        format_name + "\n" + "\n".join(directives)
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _format_block(
    format_name: str, command: tuple[str, ...]
) -> list[str]:
    directives = _directive_lines(format_name, command)
    digest = _block_digest(format_name, directives)
    begin, end = _markers(format_name)
    return [
        begin,
        _meta_prefix(format_name) + digest,
        *directives,
        end,
    ]


def _valid_directive_structure(
    format_name: str, directives: list[str]
) -> bool:
    if format_name == "lua":
        return (
            len(directives) == 3
            and directives[0] == 'hl.on("hyprland.start", function()'
            and directives[1].startswith("    hl.exec_cmd(")
            and directives[1].endswith(")")
            and directives[2] == "end)"
        )
    if format_name == "hypr":
        return (
            len(directives) == 1
            and directives[0].startswith("exec-once = ")
            and len(directives[0]) > len("exec-once = ")
        )
    if format_name == "sway":
        return (
            len(directives) == 1
            and directives[0].startswith("exec ")
            and len(directives[0]) > len("exec ")
        )
    if format_name == "niri":
        return (
            len(directives) == 1
            and directives[0].startswith("spawn-at-startup ")
            and len(directives[0]) > len("spawn-at-startup ")
        )
    return False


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


def _validate_managed_block(
    lines: list[str],
    begin_index: int,
    end_index: int,
    format_name: str,
    path: Path,
) -> None:
    middle = [
        line.rstrip("\r\n")
        for line in lines[begin_index + 1 : end_index]
    ]
    prefix = _meta_prefix(format_name)
    if len(middle) < 2 or not middle[0].startswith(prefix):
        raise AutostartError(
            "managed autostart block was modified; "
            f"refusing to change or remove it: {path}"
        )
    digest = middle[0][len(prefix) :]
    directives = middle[1:]
    if (
        len(digest) != 64
        or any(char not in "0123456789abcdef" for char in digest)
        or _block_digest(format_name, directives) != digest
        or not _valid_directive_structure(format_name, directives)
    ):
        raise AutostartError(
            "managed autostart block was modified; "
            f"refusing to change or remove it: {path}"
        )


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
    if found is not None:
        _validate_managed_block(
            lines, found[0], found[1], format_name, path
        )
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


class AutostartChange:
    """Snapshots of files touched by one autostart operation."""

    def __init__(
        self,
        manager: "AutostartManager",
        snapshots: list[FileSnapshot],
        paths: list[Path],
    ) -> None:
        self.manager = manager
        self.snapshots = snapshots
        self.paths = paths
        self._restored = False

    def restore(self) -> None:
        if self._restored:
            return
        errors: list[str] = []
        for snapshot in reversed(self.snapshots):
            try:
                self.manager._restore_snapshot(snapshot)
            except Exception as error:
                errors.append(f"{snapshot.path}: {error}")
        if errors:
            raise AutostartRollbackError(None, errors)
        self._restored = True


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
        home = self.env.get("HOME", "").strip()
        self.home = Path(home) if home else Path.home()

    def _candidate_targets(self, compositor: str) -> list[_Target]:
        if compositor == "hyprland":
            configured = self.env.get("HYPRLAND_CONFIG", "").strip()
            if configured and not configured.startswith("$"):
                path = Path(configured)
                if configured.startswith("~/"):
                    path = self.home / configured[2:]
                elif not path.is_absolute():
                    path = self.home / path
                return [
                    _Target(
                        "hyprland",
                        path,
                        "lua"
                        if path.suffix.lower() == ".lua"
                        else "hypr",
                    )
                ]
            hypr_dir = self.config_home / "hypr"
            return [
                _Target(
                    "hyprland", hypr_dir / "hyprland.lua", "lua"
                ),
                _Target(
                    "hyprland", hypr_dir / "hyprland.conf", "hypr"
                ),
            ]
        if compositor == "sway":
            return [
                _Target(
                    "sway",
                    self.config_home / "sway" / "config",
                    "sway",
                ),
                _Target(
                    "sway",
                    self.home / ".sway" / "config",
                    "sway",
                ),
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

    def _existing_targets(self, compositor: str) -> list[_Target]:
        return [
            target
            for target in self._candidate_targets(compositor)
            if target.path.exists()
        ]

    def _require_active_target(self, compositor: str) -> _Target:
        existing = self._existing_targets(compositor)
        if len(existing) == 1:
            return existing[0]
        candidates = ", ".join(
            str(target.path)
            for target in self._candidate_targets(compositor)
        )
        if not existing:
            raise AutostartError(
                f"cannot determine active {compositor} config: "
                f"no user config exists ({candidates}); "
                "refusing to create a new main config"
            )
        paths = ", ".join(str(target.path) for target in existing)
        raise AutostartError(
            f"cannot determine active {compositor} config: "
            f"multiple config files exist ({paths}); "
            "refusing to modify them"
        )

    def target_path(self, compositor: str) -> Path:
        return self._require_active_target(compositor).path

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

    def _snapshot_file(self, path: Path) -> FileSnapshot:
        target = path.resolve(strict=False) if path.is_symlink() else path
        try:
            info = os.stat(target)
        except FileNotFoundError:
            return FileSnapshot(target, False, None, None)
        except OSError as error:
            raise AutostartError(
                f"cannot snapshot autostart config {target}: {error}"
            ) from error
        if not stat.S_ISREG(info.st_mode):
            raise AutostartError(
                f"autostart config is not a regular file: {target}"
            )
        try:
            payload = target.read_bytes()
        except OSError as error:
            raise AutostartError(
                f"cannot snapshot autostart config {target}: {error}"
            ) from error
        try:
            text = payload.decode("utf-8")
        except UnicodeDecodeError as error:
            raise AutostartError(
                f"autostart config is not UTF-8 text: {target}"
            ) from error
        return FileSnapshot(
            target, True, text, stat.S_IMODE(info.st_mode)
        )

    def _write_config(
        self, target: Path, content: str, mode: int
    ) -> None:
        if not target.parent.is_dir():
            raise AutostartError(
                f"autostart directory is missing: {target.parent}"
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

    def _restore_snapshot(self, snapshot: FileSnapshot) -> None:
        if snapshot.existed:
            if snapshot.content is None or snapshot.mode is None:
                raise AutostartError(
                    f"incomplete snapshot for {snapshot.path}"
                )
            try:
                info = os.stat(snapshot.path)
                current = snapshot.path.read_bytes().decode("utf-8")
            except (OSError, UnicodeDecodeError):
                info = None
                current = None
            if (
                info is not None
                and stat.S_ISREG(info.st_mode)
                and stat.S_IMODE(info.st_mode) == snapshot.mode
                and current == snapshot.content
            ):
                return
            self._write_config(
                snapshot.path, snapshot.content, snapshot.mode
            )
            return
        try:
            info = os.lstat(snapshot.path)
        except FileNotFoundError:
            return
        except OSError as error:
            raise AutostartError(
                f"cannot remove created autostart config "
                f"{snapshot.path}: {error}"
            ) from error
        if stat.S_ISDIR(info.st_mode):
            raise AutostartError(
                f"cannot remove autostart directory: {snapshot.path}"
            )
        try:
            os.unlink(snapshot.path)
        except FileNotFoundError:
            return
        except OSError as error:
            raise AutostartError(
                f"cannot remove created autostart config "
                f"{snapshot.path}: {error}"
            ) from error

    def _apply_plans(
        self, plans: list[_Plan], output_paths: list[Path]
    ) -> AutostartChange:
        snapshots: list[FileSnapshot] = []
        seen: set[Path] = set()
        for plan in plans:
            if plan.resolved_path in seen:
                continue
            seen.add(plan.resolved_path)
            snapshots.append(
                self._snapshot_file(plan.resolved_path)
            )
        change = AutostartChange(self, snapshots, output_paths)
        try:
            for plan in plans:
                self._write_config(
                    plan.resolved_path, plan.content, plan.mode
                )
        except Exception as error:
            try:
                change.restore()
            except AutostartRollbackError as rollback_error:
                raise AutostartRollbackError(
                    error, rollback_error.rollback_errors
                ) from error
            raise
        return change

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

    def enable_change(
        self, compositor: str | None = None
    ) -> AutostartChange:
        name = self._require_compositor(compositor)
        target = self._require_active_target(name)
        resolved, content, existed, mode = self._read_config(
            target.path
        )
        if not existed:
            raise AutostartError(
                f"cannot determine active {name} config: "
                f"{target.path} is not a readable regular file"
            )
        block = _format_block(target.format, self.launch_command)
        new_content, changed = _update_content(
            content,
            target.format,
            block,
            target.path,
            enabled=True,
        )
        plans = []
        if changed:
            plans.append(
                _Plan(target.path, resolved, new_content, mode)
            )
        return self._apply_plans(plans, [target.path])

    def enable(self, compositor: str | None = None) -> Path:
        change = self.enable_change(compositor)
        return change.paths[0]

    def disable_change(
        self,
        compositor: str | None = None,
        *,
        all_compositors: bool = False,
    ) -> AutostartChange:
        if all_compositors:
            if compositor not in (None, ALL_COMPOSITORS):
                raise AutostartError(
                    "all_compositors conflicts with an explicit compositor"
                )
            names: tuple[str, ...] = COMPOSITORS
        elif compositor == ALL_COMPOSITORS:
            names = COMPOSITORS
        elif compositor is not None:
            if compositor not in COMPOSITORS:
                raise AutostartError(
                    f"unsupported compositor: {compositor}"
                )
            names = (compositor,)
        else:
            detected = detect_compositor(self.env)
            names = (detected,) if detected is not None else ()
        plans: list[_Plan] = []
        output_paths: list[Path] = []
        for name in names:
            for target in self._existing_targets(name):
                resolved, content, existed, mode = self._read_config(
                    target.path
                )
                if not existed:
                    continue
                updated, changed = _update_content(
                    content,
                    target.format,
                    [],
                    target.path,
                    enabled=False,
                )
                if changed:
                    plans.append(
                        _Plan(target.path, resolved, updated, mode)
                    )
                    output_paths.append(resolved)
        return self._apply_plans(plans, output_paths)

    def disable_all_change(self) -> AutostartChange:
        return self.disable_change(all_compositors=True)

    def disable_all(self) -> list[Path]:
        return list(self.disable_all_change().paths)

    def remove_all_entries_change(
        self,
    ) -> tuple[AutostartChange, list[str]]:
        """Remove every valid managed entry, preserving modified configs."""
        plans: list[_Plan] = []
        output_paths: list[Path] = []
        preserved: list[str] = []
        for name in COMPOSITORS:
            for target in self._existing_targets(name):
                try:
                    resolved, content, existed, mode = self._read_config(
                        target.path
                    )
                    if not existed:
                        continue
                    updated, changed = _update_content(
                        content,
                        target.format,
                        [],
                        target.path,
                        enabled=False,
                    )
                except AutostartError as error:
                    preserved.append(f"{target.path}: {error}")
                    continue
                if changed:
                    plans.append(
                        _Plan(target.path, resolved, updated, mode)
                    )
                    output_paths.append(resolved)
        return self._apply_plans(plans, output_paths), preserved

    def disable(
        self,
        compositor: str | None = None,
        *,
        all_compositors: bool = False,
    ) -> list[Path]:
        return list(
            self.disable_change(
                compositor, all_compositors=all_compositors
            ).paths
        )

    def is_enabled(self, compositor: str | None = None) -> bool:
        if compositor is not None and compositor not in COMPOSITORS:
            raise AutostartError(
                f"unsupported compositor: {compositor}"
            )
        if compositor is None:
            detected = detect_compositor(self.env)
            names = (detected,) if detected is not None else ()
        else:
            names = (compositor,)
        for name in names:
            for target in self._existing_targets(name):
                try:
                    _, content, existed, _ = self._read_config(
                        target.path
                    )
                except AutostartError:
                    continue
                if not existed:
                    continue
                begin, end = _markers(target.format)
                if any(
                    line.rstrip("\r\n") in (begin, end)
                    for line in content.splitlines()
                ):
                    return True
        return False

    def set_enabled_change(
        self,
        enabled: bool,
        compositor: str | None = None,
        *,
        all_compositors: bool = False,
    ) -> AutostartChange:
        if enabled:
            if all_compositors or compositor == ALL_COMPOSITORS:
                raise AutostartError(
                    "cannot enable all compositors at once"
                )
            return self.enable_change(compositor)
        return self.disable_change(
            compositor, all_compositors=all_compositors
        )

    def set_enabled(
        self,
        enabled: bool,
        compositor: str | None = None,
        *,
        all_compositors: bool = False,
    ) -> Path | list[Path]:
        change = self.set_enabled_change(
            enabled, compositor, all_compositors=all_compositors
        )
        if enabled:
            return change.paths[0]
        return list(change.paths)

    def status(self) -> dict[str, Any]:
        compositor = detect_compositor(self.env)
        config = None
        if compositor is not None:
            try:
                config = str(self.target_path(compositor))
            except AutostartError:
                config = None
        return {
            "compositor": compositor,
            "enabled": self.is_enabled(),
            "config": config,
        }
