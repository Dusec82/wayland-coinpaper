"""User-level installation of a verified standalone Coinpaper Wayland kit."""

from __future__ import annotations

import argparse
import ctypes
import errno
import json
import os
import shlex
import stat
import subprocess
import sys
import tempfile
from collections.abc import Callable, Mapping
from pathlib import Path, PurePosixPath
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
_AT_FDCWD = -100
_RENAME_NOREPLACE = 1


class InstallError(RuntimeError):
    """Raised when the standalone install cannot be completed safely."""


def _absolute_path(
    value: str | os.PathLike[str], label: str = "path"
) -> Path:
    path = _reject_dotdot(value, label)
    if not path.is_absolute():
        path = Path.cwd() / path
    return Path(os.path.abspath(str(path)))


def _reject_dotdot(
    value: str | os.PathLike[str], label: str
) -> Path:
    path = Path(value).expanduser()
    if ".." in path.parts:
        raise InstallError(
            f"{label} must not contain '..': {value}"
        )
    return path


def _home(env: Mapping[str, str]) -> Path:
    value = env.get("HOME", "").strip()
    if value:
        return _absolute_path(value, "HOME")
    return _absolute_path(Path.home())


def _data_base(env: Mapping[str, str]) -> Path:
    value = env.get("XDG_DATA_HOME", "").strip()
    if value:
        data_home = _reject_dotdot(value, "XDG_DATA_HOME")
        if data_home.is_absolute():
            return data_home
    return _home(env) / ".local" / "share"


def install_dir(env: Mapping[str, str]) -> Path:
    return _data_base(env) / KIT_NAME


def bin_dir(env: Mapping[str, str]) -> Path:
    return _home(env) / ".local" / "bin"


def launcher_path(env: Mapping[str, str]) -> Path:
    return bin_dir(env) / LAUNCHER_NAME


def _check_existing_components(path: Path, label: str) -> None:
    absolute = Path(
        os.path.abspath(str(_reject_dotdot(path, label)))
    )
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


def _directory_identity(path: Path) -> tuple[int, int]:
    try:
        info = os.lstat(path)
    except OSError as error:
        raise InstallError(
            f"cannot inspect directory {path}: {error}"
        ) from error
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
        raise InstallError(f"not a real directory: {path}")
    return info.st_dev, info.st_ino


def _rename_no_replace(source: Path, destination: Path) -> None:
    libc = ctypes.CDLL(None, use_errno=True)
    renameat2 = getattr(libc, "renameat2", None)
    if renameat2 is None:
        raise RuntimeError(
            "atomic rename without replacement requires renameat2"
        )
    renameat2.argtypes = [
        ctypes.c_int,
        ctypes.c_char_p,
        ctypes.c_int,
        ctypes.c_char_p,
        ctypes.c_uint,
    ]
    renameat2.restype = ctypes.c_int
    result = renameat2(
        _AT_FDCWD,
        os.fsencode(source),
        _AT_FDCWD,
        os.fsencode(destination),
        _RENAME_NOREPLACE,
    )
    if result != 0:
        error_number = ctypes.get_errno()
        raise OSError(
            error_number,
            os.strerror(error_number),
            str(source),
            None,
            str(destination),
        )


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


def _expected_directories(files: Mapping[str, str]) -> set[str]:
    directories: set[str] = set()
    for name in files:
        parent = PurePosixPath(name).parent
        while parent != PurePosixPath("."):
            directories.add(parent.as_posix())
            parent = parent.parent
    return directories


def _remove_owned_tree(
    root: Path,
    expected_files: Mapping[str, str],
    expected_dirs: set[str],
    identity: tuple[int, int] | None,
) -> list[str]:
    """Remove only verified files from this installation and preserve others."""
    errors: list[str] = []
    root = Path(root)
    if not _path_exists(root):
        return errors
    try:
        root_info = os.lstat(root)
    except OSError as error:
        return [f"{root}: {error}"]
    if stat.S_ISLNK(root_info.st_mode) or not stat.S_ISDIR(root_info.st_mode):
        return [f"{root}: unexpected path preserved"]
    if (
        identity is not None
        and (root_info.st_dev, root_info.st_ino) != identity
    ):
        return [f"{root}: directory was replaced; preserved"]
    actual_files: dict[str, Path] = {}
    actual_dirs: set[str] = set()

    def walk(directory: Path, prefix: str) -> None:
        try:
            with os.scandir(directory) as iterator:
                entries = sorted(iterator, key=lambda item: item.name)
        except OSError as error:
            errors.append(f"{directory}: {error}")
            return
        for entry in entries:
            path = Path(entry.path)
            relative = f"{prefix}/{entry.name}" if prefix else entry.name
            try:
                info = os.lstat(path)
            except OSError as error:
                errors.append(f"{path}: {error}")
                continue
            if stat.S_ISLNK(info.st_mode):
                errors.append(f"{path}: symbolic link preserved")
            elif stat.S_ISDIR(info.st_mode):
                if relative in expected_dirs:
                    actual_dirs.add(relative)
                    walk(path, relative)
                else:
                    errors.append(
                        f"{path}: unexpected directory preserved"
                    )
            elif stat.S_ISREG(info.st_mode):
                actual_files[relative] = path
            else:
                errors.append(f"{path}: special file preserved")

    walk(root, "")
    removable: list[Path] = []
    for relative, path in sorted(actual_files.items()):
        expected_hash = expected_files.get(relative)
        if expected_hash is None:
            errors.append(f"{path}: unexpected file preserved")
            continue
        try:
            data = read_regular_file(path, f"installed file {relative}")
        except DeliveryError as error:
            errors.append(f"{path}: preserved ({error})")
            continue
        if sha256_bytes(data) != expected_hash:
            errors.append(f"{path}: modified file preserved")
            continue
        removable.append(path)
    for path in removable:
        try:
            os.unlink(path)
        except FileNotFoundError:
            pass
        except OSError as error:
            errors.append(f"{path}: {error}")
    for relative in sorted(
        actual_dirs,
        key=lambda item: (len(PurePosixPath(item).parts), item),
        reverse=True,
    ):
        path = root / relative
        try:
            os.rmdir(path)
        except FileNotFoundError:
            pass
        except OSError as error:
            errors.append(f"{path}: directory retained ({error})")
    try:
        os.rmdir(root)
    except FileNotFoundError:
        pass
    except OSError as error:
        errors.append(f"{root}: directory retained ({error})")
    return errors


def _remove_launcher(
    launcher: Path, expected_target: str
) -> list[str]:
    try:
        info = os.lstat(launcher)
    except FileNotFoundError:
        return []
    except OSError as error:
        return [f"{launcher}: {error}"]
    if not stat.S_ISLNK(info.st_mode):
        return [f"{launcher}: unexpected non-symlink preserved"]
    try:
        target = os.readlink(launcher)
    except OSError as error:
        return [f"{launcher}: {error}"]
    if target != expected_target:
        return [f"{launcher}: changed symbolic link preserved"]
    try:
        os.unlink(launcher)
    except FileNotFoundError:
        pass
    except OSError as error:
        return [f"{launcher}: {error}"]
    return []


def _remove_install_artifacts(
    launcher: Path,
    expected_launcher_target: str,
    launcher_created: bool,
    installed_dir: Path | None,
    installed_identity: tuple[int, int] | None,
    staging: Path | None,
    staging_identity: tuple[int, int] | None,
    created_dirs: list[Path],
    expected_files: Mapping[str, str],
    expected_dirs: set[str],
) -> list[str]:
    errors: list[str] = []
    if launcher_created:
        errors.extend(
            _remove_launcher(launcher, expected_launcher_target)
        )
    if installed_dir is not None and _path_exists(installed_dir):
        errors.extend(
            _remove_owned_tree(
                installed_dir,
                expected_files,
                expected_dirs,
                installed_identity,
            )
        )
    if staging is not None and _path_exists(staging):
        errors.extend(
            _remove_owned_tree(
                staging,
                expected_files,
                expected_dirs,
                staging_identity,
            )
        )
    for directory in reversed(created_dirs):
        try:
            os.rmdir(directory)
        except FileNotFoundError:
            pass
        except OSError as error:
            if _path_exists(directory):
                errors.append(
                    f"{directory}: created directory retained ({error})"
                )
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
    selected_python = _absolute_path(
        python or sys.executable, "Python path"
    )
    if not selected_python.is_file():
        raise InstallError(
            f"selected Python interpreter not found: {selected_python}"
        )
    versions = _probe_python(selected_python, values)
    manifest_bytes = read_regular_file(
        root / MANIFEST_NAME, "kit manifest"
    )
    wrapper_bytes = _wrapper_script(selected_python).encode("utf-8")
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
        "manifest_sha256": sha256_bytes(manifest_bytes),
    }
    metadata_bytes = (
        json.dumps(
            metadata,
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
        )
        + "\n"
    ).encode("utf-8")
    expected_files = {
        entry["path"]: entry["sha256"]
        for entry in manifest["files"]
    }
    expected_files[MANIFEST_NAME] = sha256_bytes(manifest_bytes)
    expected_files[LAUNCHER_NAME] = sha256_bytes(wrapper_bytes)
    expected_files[INSTALL_METADATA_NAME] = sha256_bytes(metadata_bytes)
    expected_dirs = _expected_directories(expected_files)
    expected_launcher_target = str(target_dir / LAUNCHER_NAME)

    created_dirs: list[Path] = []
    staging: Path | None = None
    staging_identity: tuple[int, int] | None = None
    installed_dir: Path | None = None
    installed_identity: tuple[int, int] | None = None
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
        staging_identity = _directory_identity(staging)
        _copy_verified_kit(root, staging, manifest)
        wrapper = staging / LAUNCHER_NAME
        wrapper.write_bytes(wrapper_bytes)
        os.chmod(wrapper, 0o755)
        metadata_path = staging / INSTALL_METADATA_NAME
        metadata_path.write_bytes(metadata_bytes)
        os.chmod(metadata_path, 0o644)
        from .core import verify_exported_runtime

        verify_exported_runtime(
            staging / CORE_DIR_NAME,
            lock_path=staging / CORE_LOCK_NAME,
        )
        try:
            _rename_no_replace(staging, target_dir)
        except OSError as error:
            if error.errno == errno.EEXIST:
                raise InstallError(
                    f"refusing to replace existing {target_dir}"
                ) from error
            raise
        staging = None
        installed_dir = target_dir
        installed_identity = staging_identity
        _mkdir_tracked(launcher_dir, created_dirs, "launcher")
        if _path_exists(launcher):
            raise InstallError(
                f"refusing to overwrite existing {launcher}"
            )
        try:
            os.symlink(
                expected_launcher_target, str(launcher)
            )
        except OSError as error:
            raise InstallError(
                f"cannot create launcher {launcher}: {error}"
            ) from error
        launcher_created = True
    except BaseException as error:
        rollback_errors = _remove_install_artifacts(
            launcher,
            expected_launcher_target,
            launcher_created,
            installed_dir,
            installed_identity,
            staging,
            staging_identity,
            created_dirs,
            expected_files,
            expected_dirs,
        )
        if rollback_errors:
            raise InstallError(
                f"installation failed: {error}; incomplete rollback: "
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
