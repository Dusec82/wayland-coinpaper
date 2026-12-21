"""User-level installation of a verified standalone Coinpaper Wayland kit."""

from __future__ import annotations

import argparse
import json
import os
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from .delivery import (
    CORE_DIR_NAME,
    CORE_LOCK_NAME,
    INSTALL_METADATA_NAME,
    KIT_NAME,
    KIT_VERSION,
    LAUNCHER_NAME,
    MANIFEST_NAME,
    DeliveryError,
    read_regular_file,
    sha256_bytes,
    verify_kit,
)

_PROBE_CODE = (
    "import PySide6, shiboken6\n"
    "from PySide6 import QtCore, QtGui, QtQml, QtQuick, QtWidgets\n"
    "print(PySide6.__version__, QtCore.qVersion())\n"
)


class InstallError(RuntimeError):
    """Raised when the standalone install cannot be completed safely."""


def _absolute_path(value: str | os.PathLike[str]) -> Path:
    path = Path(value).expanduser()
    if not path.is_absolute():
        path = Path.cwd() / path
    return Path(os.path.abspath(str(path)))


def _home(env: Mapping[str, str]) -> Path:
    value = env.get("HOME", "").strip()
    if value:
        return _absolute_path(value)
    return _absolute_path(Path.home())


def _data_base(env: Mapping[str, str]) -> Path:
    value = env.get("XDG_DATA_HOME", "").strip()
    if value and Path(value).is_absolute():
        return Path(value)
    return _home(env) / ".local" / "share"


def install_dir(env: Mapping[str, str]) -> Path:
    return _data_base(env) / KIT_NAME


def bin_dir(env: Mapping[str, str]) -> Path:
    return _home(env) / ".local" / "bin"


def launcher_path(env: Mapping[str, str]) -> Path:
    return bin_dir(env) / LAUNCHER_NAME


def _check_existing_components(path: Path, label: str) -> None:
    absolute = Path(os.path.abspath(path))
    anchor = Path(absolute.anchor) if absolute.anchor else Path(".")
    parts = absolute.parts[1:] if absolute.anchor else absolute.parts
    current = anchor
    for part in parts:
        current = current / part
        try:
            info = os.lstat(current)
        except FileNotFoundError:
            return
        except OSError as error:
            raise InstallError(
                f"cannot inspect {label} path {current}: {error}"
            ) from error
        if stat.S_ISLNK(info.st_mode):
            raise InstallError(
                f"{label} must not traverse a symbolic link: {current}"
            )
        if not stat.S_ISDIR(info.st_mode):
            raise InstallError(f"{label} path is not a directory: {current}")


def _path_exists(path: Path) -> bool:
    try:
        os.lstat(path)
        return True
    except FileNotFoundError:
        return False
    except OSError as error:
        raise InstallError(f"cannot inspect {path}: {error}") from error


def _check_targets(env: Mapping[str, str]) -> tuple[Path, Path, Path]:
    target_dir = install_dir(env)
    launcher_dir = bin_dir(env)
    launcher = launcher_path(env)
    _check_existing_components(target_dir.parent, "installation directory")
    if _path_exists(target_dir):
        raise InstallError(
            f"refusing to install over existing {target_dir}; "
            "this stage supports clean installation only"
        )
    _check_existing_components(launcher_dir, "launcher directory")
    if _path_exists(launcher):
        raise InstallError(
            f"refusing to overwrite existing {launcher}"
        )
    return target_dir, launcher_dir, launcher


def _probe_python(
    python: Path, env: Mapping[str, str]
) -> dict[str, str]:
    try:
        result = subprocess.run(
            [str(python), "-B", "-c", _PROBE_CODE],
            env=dict(env),
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise InstallError(
            f"cannot run selected Python {python}: {error}"
        ) from error
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip()
        raise InstallError(
            f"selected Python {python} cannot import PySide6/Qt: {detail}"
        )
    lines = [line for line in result.stdout.splitlines() if line.strip()]
    if not lines:
        raise InstallError(f"selected Python {python} produced no version info")
    parts = lines[-1].split()
    if len(parts) < 2:
        raise InstallError(
            f"unexpected interpreter version output: {lines[-1]}"
        )
    pyside, qt = parts[0], parts[1]
    if not pyside.startswith("6.") or not qt.startswith("6."):
        raise InstallError(
            f"PySide6/Qt 6 is required; got PySide6 {pyside}, Qt {qt}"
        )
    return {"pyside6": pyside, "qt": qt}


def _mkdir_tracked(path: Path, created: list[Path], label: str) -> None:
    missing: list[Path] = []
    current = Path(path)
    while not _path_exists(current):
        missing.append(current)
        if current.parent == current:
            break
        current = current.parent
    for directory in reversed(missing):
        try:
            os.mkdir(directory, 0o755)
        except OSError as error:
            raise InstallError(
                f"cannot create {label} directory {directory}: {error}"
            ) from error
        created.append(directory)


def _wrapper_script(python: Path) -> str:
    quoted_python = shlex.quote(str(python))
    return (
        "#!/bin/sh\n"
        "set -eu\n"
        "self=$(readlink -f -- \"$0\" 2>/dev/null || printf '%s\\n' \"$0\")\n"
        "here=$(CDPATH= cd -- \"$(dirname -- \"$self\")\" && pwd -P)\n"
        f"exec {quoted_python} -B \"$here/launch.py\" \"$@\"\n"
    )


def _copy_verified_kit(
    kit_root: Path,
    staging: Path,
    manifest: dict[str, Any],
) -> None:
    for entry in sorted(manifest["files"], key=lambda item: item["path"]):
        relative = entry["path"]
        data = read_regular_file(
            kit_root / relative, f"kit file {relative}"
        )
        if (
            len(data) != entry["size"]
            or sha256_bytes(data) != entry["sha256"]
        ):
            raise DeliveryError(
                f"kit integrity mismatch: content differs for {relative}"
            )
        target = staging / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("xb") as stream:
            stream.write(data)
        os.chmod(
            target, 0o755 if entry["mode"] == "100755" else 0o644
        )
    manifest_bytes = read_regular_file(
        kit_root / MANIFEST_NAME, "kit manifest"
    )
    target = staging / MANIFEST_NAME
    with target.open("xb") as stream:
        stream.write(manifest_bytes)
    os.chmod(target, 0o644)


def _remove_install_artifacts(
    launcher: Path,
    launcher_created: bool,
    installed_dir: Path | None,
    staging: Path | None,
    created_dirs: list[Path],
) -> list[str]:
    errors: list[str] = []
    if launcher_created:
        try:
            os.unlink(launcher)
        except FileNotFoundError:
            pass
        except OSError as error:
            errors.append(f"{launcher}: {error}")
    if installed_dir is not None and _path_exists(installed_dir):
        if installed_dir.is_symlink() or not installed_dir.is_dir():
            errors.append(
                f"{installed_dir}: unexpected path during rollback"
            )
        else:
            try:
                shutil.rmtree(installed_dir)
            except OSError as error:
                errors.append(f"{installed_dir}: {error}")
    if staging is not None and _path_exists(staging):
        if staging.is_symlink() or not staging.is_dir():
            errors.append(f"{staging}: unexpected staging path")
        else:
            try:
                shutil.rmtree(staging)
            except OSError as error:
                errors.append(f"{staging}: {error}")
    for directory in reversed(created_dirs):
        try:
            os.rmdir(directory)
        except OSError:
            pass
    return errors


def install_kit(
    kit_root: Path,
    *,
    env: Mapping[str, str] | None = None,
    python: str | None = None,
    output: Callable[[str], None] = print,
) -> Path:
    values = dict(os.environ if env is None else env)
    root = Path(kit_root)
    manifest = verify_kit(root)
    target_dir, launcher_dir, launcher = _check_targets(values)
    selected_python = _absolute_path(python or sys.executable)
    if not selected_python.is_file():
        raise InstallError(
            f"selected Python interpreter not found: {selected_python}"
        )
    versions = _probe_python(selected_python, values)

    created_dirs: list[Path] = []
    staging: Path | None = None
    installed_dir: Path | None = None
    launcher_created = False
    try:
        _mkdir_tracked(
            target_dir.parent, created_dirs, "installation"
        )
        try:
            staging = Path(
                tempfile.mkdtemp(
                    prefix=f".{target_dir.name}.install-",
                    dir=str(target_dir.parent),
                )
            )
        except OSError as error:
            raise InstallError(
                f"cannot create staging directory: {error}"
            ) from error
        _copy_verified_kit(root, staging, manifest)
        wrapper = staging / LAUNCHER_NAME
        wrapper.write_text(
            _wrapper_script(selected_python),
            encoding="utf-8",
        )
        os.chmod(wrapper, 0o755)
        metadata = {
            "schema": 1,
            "kit": KIT_NAME,
            "kit_version": manifest["kit_version"],
            "python": str(selected_python),
            "pyside6": versions["pyside6"],
            "qt": versions["qt"],
            "core": {
                "tag": manifest["core"]["tag"],
                "commit": manifest["core"]["commit"],
            },
            "manifest_sha256": sha256_bytes(
                read_regular_file(root / MANIFEST_NAME, "kit manifest")
            ),
        }
        metadata_path = staging / INSTALL_METADATA_NAME
        metadata_path.write_text(
            json.dumps(
                metadata,
                ensure_ascii=False,
                indent=2,
                sort_keys=True,
            )
            + "\n",
            encoding="utf-8",
        )
        os.chmod(metadata_path, 0o644)
        from .core import verify_exported_runtime

        verify_exported_runtime(
            staging / CORE_DIR_NAME,
            lock_path=staging / CORE_LOCK_NAME,
        )
        os.rename(staging, target_dir)
        staging = None
        installed_dir = target_dir
        _mkdir_tracked(launcher_dir, created_dirs, "launcher")
        if _path_exists(launcher):
            raise InstallError(
                f"refusing to overwrite existing {launcher}"
            )
        try:
            os.symlink(
                str(target_dir / LAUNCHER_NAME), str(launcher)
            )
        except OSError as error:
            raise InstallError(
                f"cannot create launcher {launcher}: {error}"
            ) from error
        launcher_created = True
    except BaseException as error:
        rollback_errors = _remove_install_artifacts(
            launcher,
            launcher_created,
            installed_dir,
            staging,
            created_dirs,
        )
        if rollback_errors:
            raise InstallError(
                f"installation failed: {error}; rollback failed: "
                + "; ".join(rollback_errors)
            ) from error
        raise

    output(
        f"Installed {KIT_NAME} {manifest['kit_version']} to {target_dir}"
    )
    output(
        "Bundled Core "
        f"{manifest['core']['tag']} {manifest['core']['commit']} verified "
        f"({manifest['core']['files']} files, "
        f"{len(manifest['core']['licenses'])} licenses/attribution)"
    )
    output(
        f"Python {selected_python} "
        f"(PySide6 {versions['pyside6']}, Qt {versions['qt']})"
    )
    output(f"Launcher {launcher}")
    on_path = str(launcher_dir) in values.get("PATH", "").split(os.pathsep)
    if on_path:
        output("Command: coinpaper-wayland")
    else:
        output(
            f"Command not on PATH; run {launcher} or add "
            f"{launcher_dir} to PATH"
        )
    output(
        "Compositor configuration was not modified; "
        "autostart remains opt-in in the settings window."
    )
    return target_dir


def main(
    kit_root: Path,
    argv: list[str] | None = None,
) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--version",
        action="store_true",
        help="print the kit version and exit",
    )
    parser.add_argument(
        "--python",
        metavar="PATH",
        help="Python interpreter with PySide6 used by the launcher",
    )
    args = parser.parse_args(argv)
    if args.version:
        print(f"{KIT_NAME} {KIT_VERSION}")
        return 0
    try:
        install_kit(kit_root, python=args.python)
    except (DeliveryError, InstallError, OSError, ValueError) as error:
        print(f"{KIT_NAME} installer: error: {error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
    return 0
